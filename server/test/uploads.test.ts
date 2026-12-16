import assert from "node:assert/strict";
import { test } from "node:test";
import { S3Client } from "@aws-sdk/client-s3";
import { awsStorage, S3_DEFAULTS } from "../src/storage.ts";
import {
  createUploadApi,
  MAX_UPLOAD_TASKS,
  PART_SIZE_BYTES,
  type Storage,
  type StoredPart,
  UPLOAD_TTL_MS,
  type UploadRecord,
} from "../src/uploads.ts";
import { networkOf } from "../src/http.ts";

const SHA = "a".repeat(64);
const SIZE = PART_SIZE_BYTES * 2 + 100; // three parts, the last one short
const GB = 1024 ** 3;

/** S3 and DynamoDB in memory. */
function memory(limit = Infinity) {
  const records = new Map<string, UploadRecord>();
  const parts = new Map<number, StoredPart>();
  const state = { used: 0, joined: null as StoredPart[] | null, failComplete: false, gone: false };
  const storage: Storage = {
    async reserve(_network, bytes) {
      if (state.used + bytes > limit) return false;
      state.used += bytes;
      return true;
    },
    startBundle: async () => "s3-upload",
    saveManifest: async () => {},
    createRecord: async (r) => void records.set(r.id, r),
    getRecord: async (id) => records.get(id) ?? null,
    markJoining: async (id) => void records.set(id, { ...records.get(id)!, status: "completing" }),
    async markComplete({ id }, at) {
      if (state.failComplete) throw new Error("DynamoDB is down");
      records.set(id, { ...records.get(id)!, status: "complete", completedAt: at.toISOString() });
    },
    partUrl: async (r, n, size) => `https://s3.test/${r.id}/${n}?length=${size}`,
    listParts: async () => (state.joined || state.gone ? null : [...parts.values()]),
    joinParts: async (_r, list) => void (state.joined = list),
    retire: async () => {},
    saveVerification: async (id, verification) => void records.set(id, { ...records.get(id)!, verification }),
  };
  return { storage, records, parts, state };
}

function setup(options: { limit?: number; maxUploadBytes?: number } = {}) {
  const store = memory(options.limit);
  const clock = { now: new Date("2026-12-10T12:00:00Z") };
  const lines: Record<string, unknown>[] = [];
  const api = createUploadApi({
    storage: store.storage,
    webUrl: "https://app.test",
    maxUploadBytes: options.maxUploadBytes ?? 5 * GB,
    now: () => clock.now,
    log: (line) => lines.push(line),
  });
  const call = (method: string, path: string, body?: unknown, token?: string) =>
    api({
      method,
      path,
      body: body === undefined ? undefined : JSON.stringify(body),
      authorization: token ? `Bearer ${token}` : undefined,
      ip: "203.0.113.7",
    }) as Promise<{ status: number; body: Record<string, any> }>;
  const start = (over: object = {}) =>
    call("POST", "/v1/uploads", {
      bundleSha256: SHA,
      sizeBytes: SIZE,
      cliVersion: "0.1.0",
      manifest: { sessionCount: 1, projects: [{ name: "acme/widgets" }] },
      ...over,
    });
  /** Everything the CLI would do before it finishes. */
  async function sent() {
    const { body } = await start();
    for (const [n, size] of [PART_SIZE_BYTES, PART_SIZE_BYTES, 100].entries()) {
      store.parts.set(n + 1, { partNumber: n + 1, etag: `"e${n + 1}"`, sizeBytes: size });
    }
    const path = `/v1/uploads/${body.uploadId}`;
    const token = body.uploadToken as string;
    const finish = (over: object = {}) =>
      call(
        "POST",
        `${path}/complete`,
        {
          bundleSha256: SHA,
          sizeBytes: SIZE,
          parts: [1, 2, 3].map((n) => ({ partNumber: n, etag: `"e${n}"` })),
          ...over,
        },
        token,
      );
    return { path, token, finish };
  }
  return { ...store, clock, lines, call, start, sent };
}

test("starts an upload with everything the CLI reads, and keeps only hashes of its tokens", async () => {
  const { start, records } = setup();
  const { status, body } = await start();
  assert.equal(status, 201);
  assert.match(body.uploadId as string, /^upl_/);
  assert.match(body.listingId as string, /^lst_/);
  assert.equal(body.partSizeBytes, PART_SIZE_BYTES);
  assert.equal(body.claimUrl, `https://app.test/claim/${body.claimToken}`);

  const kept = JSON.stringify([...records.values()]);
  assert.ok(!kept.includes(body.uploadToken as string));
  assert.ok(!kept.includes(body.claimToken as string));
});

test("refuses a bad request before anything is stored", async () => {
  const { start, records, state } = setup();
  for (const over of [
    { bundleSha256: "nope" },
    { sizeBytes: 0 },
    { sizeBytes: 1.5 },
    { sizeBytes: "100" },
    { cliVersion: "" },
    { manifest: null },
    { manifest: [] },
  ]) {
    assert.equal((await start(over)).status, 400, JSON.stringify(over));
  }
  assert.equal(records.size, 0);
  assert.equal(state.used, 0);
});

test("says how large an upload may be", async () => {
  const { start } = setup({ maxUploadBytes: 5 * GB });
  const { status, body } = await start({ sizeBytes: 6 * GB });
  assert.equal(status, 413);
  assert.match(body.error as string, /6\.0 GB.*5\.0 GB/);
});

test("stops at the daily limit", async () => {
  const { start } = setup({ limit: SIZE * 2 });
  assert.equal((await start()).status, 201);
  assert.equal((await start()).status, 201);
  assert.equal((await start()).status, 429);
});

test("an upload answers only to its own token", async () => {
  const { sent, start, call } = setup();
  const { path } = await sent();
  const other = (await start()).body.uploadToken as string;
  assert.equal((await call("GET", path)).status, 401);
  const wrong = await call("GET", path, undefined, other);
  const missing = await call("GET", "/v1/uploads/upl_missing", undefined, other);
  assert.equal(wrong.status, 404);
  assert.deepEqual(wrong, missing);
  assert.equal((await call("POST", `${path}/parts`, { partNumbers: [1] }, other)).status, 404);
  assert.equal((await call("POST", `${path}/complete`, {}, other)).status, 404);
});

test("gives each part an address for exactly its own length", async () => {
  const { sent, call } = setup();
  const { path, token } = await sent();
  const { status, body } = await call("POST", `${path}/parts`, { partNumbers: [1, 3] }, token);
  assert.equal(status, 200);
  const urls = body.urls as Record<string, string>;
  assert.deepEqual(Object.keys(urls), ["1", "3"]);
  assert.match(urls["1"], new RegExp(`length=${PART_SIZE_BYTES}$`));
  assert.match(urls["3"], /length=100$/);
  for (const partNumbers of [[], [0], [4], [1.5], ["1"], "1", undefined, Array(101).fill(1)]) {
    assert.equal((await call("POST", `${path}/parts`, { partNumbers }, token)).status, 400);
  }
});

test("a resumed upload learns which parts arrived whole", async () => {
  const { sent, call, parts } = setup();
  const { path, token } = await sent();
  parts.delete(2);
  parts.set(3, { partNumber: 3, etag: '"e3"', sizeBytes: 40 });
  const { body } = await call("GET", path, undefined, token);
  assert.equal(body.status, "uploading");
  assert.deepEqual(body.completedParts, [{ partNumber: 1, etag: '"e1"' }]);
});

test("finishes once every part is there, and can be asked twice", async () => {
  const { sent, state, records } = setup();
  const { finish } = await sent();
  assert.deepEqual(await finish(), { status: 200, body: { status: "complete" } });
  assert.deepEqual(
    state.joined?.map((p) => p.partNumber),
    [1, 2, 3],
  );
  assert.equal([...records.values()][0].status, "complete");
  assert.deepEqual(await finish(), { status: 200, body: { status: "complete" } });
});

test("doesn't finish with a part missing, short or different", async () => {
  const { sent, parts, state } = setup();
  const { finish } = await sent();
  assert.equal((await finish({ bundleSha256: "b".repeat(64) })).status, 400);
  assert.equal((await finish({ sizeBytes: 1 })).status, 400);
  assert.equal((await finish({ parts: "all" })).status, 400);
  assert.equal((await finish({ parts: [null] })).status, 409);
  assert.equal((await finish({ parts: [1, 2, 3].map((n) => ({ partNumber: n, etag: "other" })) })).status, 409);
  parts.set(2, { partNumber: 2, etag: '"e2"', sizeBytes: 5 });
  assert.equal((await finish()).status, 409);
  parts.delete(2);
  assert.equal((await finish()).status, 409);
  assert.equal(state.joined, null);
});

test("recovers when the parts were joined but the reply was lost", async () => {
  const first = setup();
  const a = await first.sent();
  first.state.failComplete = true;
  assert.equal((await a.finish()).status, 500);
  first.state.failComplete = false;
  assert.equal((await a.finish()).status, 200);

  // The same, when the CLI was closed and started again: it asks for the status first.
  const second = setup();
  const b = await second.sent();
  second.state.failComplete = true;
  await b.finish();
  second.state.failComplete = false;
  const { body } = await second.call("GET", b.path, undefined, b.token);
  assert.equal(body.status, "complete");
  assert.deepEqual(
    (body.completedParts as StoredPart[]).map((p) => p.partNumber),
    [1, 2, 3],
  );
});

test("an upload left for a week has expired, and a finished one never does", async () => {
  const { sent, call, clock } = setup();
  const { path, token, finish } = await sent();
  clock.now = new Date(clock.now.getTime() + UPLOAD_TTL_MS);
  assert.equal((await call("GET", path, undefined, token)).body.status, "expired");
  assert.equal((await call("POST", `${path}/parts`, { partNumbers: [1] }, token)).status, 410);
  assert.equal((await finish()).status, 410);

  const done = setup();
  const d = await done.sent();
  await d.finish();
  done.clock.now = new Date(done.clock.now.getTime() + UPLOAD_TTL_MS * 10);
  assert.equal((await done.call("GET", d.path, undefined, d.token)).body.status, "complete");
});

test("logs sizes and ids only", async () => {
  const { sent, lines, state } = setup();
  const { token, finish } = await sent();
  state.failComplete = true;
  await finish();
  state.failComplete = false;
  await finish();
  const text = JSON.stringify(lines);
  assert.match(text, /upload\.started.*error.*upload\.complete/);
  for (const secret of [token, "clm_", "acme/widgets", "203.0.113.7", "DynamoDB is down"]) {
    assert.ok(!text.includes(secret), secret);
  }
});

test("answers nothing else", async () => {
  const { call } = setup();
  assert.equal((await call("GET", "/health")).status, 200);
  assert.equal((await call("GET", "/v1/uploads")).status, 404);
  assert.equal((await call("DELETE", "/v1/uploads/upl_x")).status, 404);
  assert.equal((await call("GET", "/v1/uploads/limit%232026")).status, 404);
});

test("counts an IPv6 /64 as one network", () => {
  assert.equal(networkOf("203.0.113.7"), "203.0.113.7");
  assert.equal(networkOf("2001:db8:1:2:aaaa::1"), networkOf("2001:0db8:0001:0002:bbbb:0:0:9"));
  assert.notEqual(networkOf("2001:db8:1:2::1"), networkOf("2001:db8:1:3::1"));
  assert.equal(networkOf("2001:db8::1"), "2001:db8:0:0");
});

test("a part's S3 address is signed for its length and asks for no checksum", async () => {
  const s3 = new S3Client({
    ...S3_DEFAULTS,
    region: "us-east-1",
    credentials: { accessKeyId: "test", secretAccessKey: "test" },
  });
  const storage = awsStorage({ bucket: "test-bucket", table: "t", dailyBytesPerNetwork: 1, dailyBytesTotal: 1, s3 });
  const url = new URL(await storage.partUrl({ id: "upl_1", s3UploadId: "x" } as UploadRecord, 2, 100));
  assert.equal(url.protocol, "https:");
  assert.equal(url.pathname, "/uploads/upl_1/bundle.tar.zst");
  assert.equal(url.searchParams.get("partNumber"), "2");
  assert.equal(url.searchParams.get("X-Amz-SignedHeaders"), "content-length;host");
  assert.ok(![...url.searchParams.keys()].some((k) => /checksum/i.test(k)), url.search);
});

test("reads every page of parts, then stops", async () => {
  const markers: unknown[] = [];
  const page = (n: number, IsTruncated: boolean) => ({
    Parts: [{ PartNumber: n, ETag: `"e${n}"`, Size: 5 }],
    IsTruncated,
    NextPartNumberMarker: String(n), // S3 sends this on the last page too
  });
  const s3 = {
    async send(command: { input: { PartNumberMarker?: string } }) {
      markers.push(command.input.PartNumberMarker);
      return markers.length === 1 ? page(1, true) : page(2, false);
    },
  } as unknown as S3Client;
  const storage = awsStorage({ bucket: "test-bucket", table: "t", dailyBytesPerNetwork: 1, dailyBytesTotal: 1, s3 });
  const parts = await storage.listParts({ id: "upl_1", s3UploadId: "x" } as UploadRecord);
  assert.deepEqual(
    parts?.map((p) => p.partNumber),
    [1, 2],
  );
  assert.deepEqual(markers, [undefined, "1"]);
});

test("keeps only a checked summary of the manifest for the claim page", async () => {
  const { start, records } = setup();
  await start({
    manifest: {
      sessionCount: 3,
      agents: ["codex", 7],
      secret: "not kept",
      projects: [
        {
          id: "a",
          name: "widgets",
          remote: "github.com/Acme/Widgets",
          onGitHub: true,
          sessionCount: 2,
          tokenCount: 90,
          path: "/Users/x",
        },
        { id: "b", name: "notes", remote: null, onGitHub: true, sessionCount: -1, tokenCount: "9", fileCount: 12 },
      ],
    },
  });
  await start({
    manifest: { projects: [{ id: "other", name: "w", remote: "github.com/acme/widgets", onGitHub: true }] },
  });
  const [first, second] = [...records.values()].map((r) => r.summary);
  assert.deepEqual(first.agents, ["codex"]);
  assert.deepEqual(first.projects[1], {
    id: "b",
    name: "notes",
    remote: null,
    onGitHub: false,
    sessionCount: 0,
    tokenCount: 0,
    fileCount: 12,
  });
  // Files come only with a project that has no repo.
  assert.equal(first.projects[0].fileCount, 0);
  assert.doesNotMatch(JSON.stringify(first), /not kept|Users/);
  // The same repo is the same project, whatever id the CLI gave it.
  assert.equal(first.projects[0].id, second.projects[0].id);
});

test("keeps which task definitions an upload holds, and how much came with each", async () => {
  const { start, records } = setup();
  const id = (n: number) => `tc_${String(n).padStart(24, "0")}`;
  await start({
    manifest: {
      tasks: [
        { id: id(1), repoFingerprint: "r1", commitCount: 4, pullRequestCount: 2, sessionId: "kept out" },
        { id: id(2), repoFingerprint: "r2", commitCount: -3, pullRequestCount: null },
        { id: id(1), commitCount: 9 },
        { id: "tc_../../etc", commitCount: 1 },
        "not a task",
      ],
      code: [
        { repoFingerprint: "r1", history: "code/r1/history.bundle" },
        { repoFingerprint: "r2", history: null },
      ],
    },
  });
  const [summary] = [...records.values()].map((r) => r.summary);
  assert.deepEqual(summary.tasks, [
    { id: id(1), commitCount: 4, pullRequestCount: 2, history: true },
    { id: id(2), commitCount: 0, pullRequestCount: null, history: false },
  ]);
  assert.doesNotMatch(JSON.stringify(summary), /kept out/);

  const tasks = Array.from({ length: MAX_UPLOAD_TASKS + 1 }, (_, i) => ({ id: id(i) }));
  const reply = await start({ manifest: { tasks } });
  assert.equal(reply.status, 413);
});

test("refuses a summary too big to keep", async () => {
  const { start } = setup();
  const projects = Array.from({ length: 4000 }, (_, i) => ({ id: `p${i}`, name: "x".repeat(60) }));
  assert.equal((await start({ manifest: { projects } })).status, 413);
});
