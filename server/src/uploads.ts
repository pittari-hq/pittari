/**
 * The hosted upload API: the CLI calls it, and bundles end up in a private S3 bucket.
 *
 * A bundle never passes through this code. It hands the CLI short-lived S3 addresses, and the CLI
 * sends the bytes straight to S3. This file holds the rules; `storage.ts` does the talking to AWS.
 * The requests and replies are described in docs/AWS_INTEGRATION.md.
 */
import { timingSafeEqual } from "node:crypto";
import {
  answer,
  ApiError,
  type ApiRequest,
  bearer,
  hash,
  type Log,
  networkOf,
  newId,
  parseBody,
  type Reply,
} from "./http.ts";

const MB = 1024 * 1024;

/** S3 takes at most 10,000 parts, so this allows bundles far past `maxUploadBytes`. */
export const PART_SIZE_BYTES = 8 * MB;
/** The bucket deletes the parts of an upload that hasn't finished by then. */
export const UPLOAD_TTL_MS = 7 * 24 * 60 * 60 * 1000;
const MAX_MANIFEST_BYTES = 4 * MB;
/** A DynamoDB item holds at most 400 KB, and the summary shares one with the rest of the record. */
const MAX_SUMMARY_BYTES = 300 * 1024;
const MAX_PARTS_PER_REQUEST = 100;

export interface UploadRecord {
  id: string;
  listingId: string;
  /** `completing` means S3 was asked to join the parts, and may have done so. */
  status: "uploading" | "completing" | "complete";
  bundleSha256: string;
  sizeBytes: number;
  partSizeBytes: number;
  cliVersion: string;
  /** S3's own id for the multipart upload. */
  s3UploadId: string;
  // Only hashes are kept, so reading the table is not enough to add to an upload or claim one.
  uploadTokenHash: string;
  claimTokenHash: string;
  createdAt: string;
  completedAt?: string;
  summary: UploadSummary;
  /** The account that opened the claim link. Missing until then. */
  ownerId?: string;
  /** A newer upload from the same account holds all of its task definitions. Its files are then deleted. */
  replacedBy?: string;
  replacedAt?: string;
  /** The buyer's request this upload answers. Its task's owner then gets the upload with no claim link. */
  requestId?: string;
  /** The account whose signed-in CLI sent it. It gets the upload once it is whole, with no claim link. */
  senderId?: string;
  verification?: Verification;
}

/** How Pittari's own check of an upload stands. The CLI waits for it and prints it. */
export interface Verification {
  status: "running" | "done" | "failed";
  startedAt: string;
  finishedAt?: string;
  /** Each task definition that was checked: whether it now carries the Verified mark, and if not, why. */
  tasks?: { id: string; verified: boolean; problem?: string }[];
  /** The request's criteria, in order. Null where the check couldn't tell. */
  criteria?: (boolean | null)[];
  /** Why nothing could be checked. */
  problem?: string;
}

export interface StoredPart {
  partNumber: number;
  etag: string;
  sizeBytes: number;
}

export interface Storage {
  /** Counts `bytes` against today's limits. False when that would go over one. */
  reserve(network: string, bytes: number, now: Date): Promise<boolean>;
  startBundle(uploadId: string, bundleSha256: string): Promise<string>;
  saveManifest(uploadId: string, manifest: object): Promise<void>;
  createRecord(record: UploadRecord): Promise<void>;
  getRecord(uploadId: string): Promise<UploadRecord | null>;
  markJoining(uploadId: string): Promise<void>;
  /** Also makes it claimable, and keeps the record and manifest, which otherwise expire. */
  markComplete(record: UploadRecord, at: Date): Promise<void>;
  /** An address that accepts exactly `sizeBytes` bytes, for this part only. */
  partUrl(record: UploadRecord, partNumber: number, sizeBytes: number): Promise<string>;
  /** The parts S3 holds, or null once S3 no longer knows the upload. */
  listParts(record: UploadRecord): Promise<StoredPart[] | null>;
  joinParts(record: UploadRecord, parts: StoredPart[]): Promise<void>;
  /** Marks an upload replaced. A rule on the bucket deletes its files a day later. */
  retire(record: UploadRecord, replacedBy: string, at: Date): Promise<void>;
  saveVerification(uploadId: string, verification: Verification): Promise<void>;
}

export interface UploadOptions {
  storage: Storage;
  /** Where claim links open, for example https://app.pittari.com. */
  webUrl: string;
  maxUploadBytes: number;
  /** The task a request is for, or null when there is no such request to answer. */
  requestTask?: (requestId: string) => Promise<string | null>;
  /** The account a signed-in CLI's token is for, or null when the token isn't one that works. */
  sender?: (token: string) => Promise<string | null>;
  /** Runs once an upload is whole. A failure here never fails the upload. */
  completed?: (record: UploadRecord) => Promise<void>;
  log?: Log;
  now?: () => Date;
}

const bareEtag = (etag: string) => etag.replace(/^"|"$/g, "");

const partCount = (r: UploadRecord) => Math.ceil(r.sizeBytes / r.partSizeBytes);
const partLength = (r: UploadRecord, n: number) => Math.min(r.partSizeBytes, r.sizeBytes - (n - 1) * r.partSizeBytes);

/** What the claim page shows. The counts are the CLI's word, so nothing is ever paid on them. */
export interface UploadSummary {
  sessionCount: number;
  agents: string[];
  projects: Array<{
    id: string;
    name: string;
    remote: string | null;
    onGitHub: boolean;
    sessionCount: number;
    tokenCount: number;
    /** Working files uploaded with a project that has no repo. */
    fileCount: number;
  }>;
  /** The task definitions the upload holds the sessions and code of. Missing from uploads made before tasks were. */
  tasks?: UploadTask[];
}

export interface UploadTask {
  id: string;
  /** The session the task definition came from, as the CLI named it. Missing from older uploads. */
  fingerprint?: string;
  commitCount: number;
  /** Null when the CLI couldn't look them up. */
  pullRequestCount: number | null;
  /** The git history came with it. */
  history: boolean;
}

/** An upload holds the task definitions picked from one quote, so this is far more than one has. */
export const MAX_UPLOAD_TASKS = 100;
const TASK_ID = /^tc_[0-9a-f]{24}$/;

const text = (value: unknown, most: number) => (typeof value === "string" ? value.slice(0, most) : "");
const whole = (value: unknown) => (Number.isSafeInteger(value) && (value as number) > 0 ? (value as number) : 0);

function summarizeTasks(manifest: Record<string, unknown>): UploadTask[] {
  const rows = (Array.isArray(manifest.tasks) ? manifest.tasks : []) as Record<string, unknown>[];
  const code = (Array.isArray(manifest.code) ? manifest.code : []) as Record<string, unknown>[];
  const withHistory = new Set(code.filter((c) => c && typeof c.history === "string").map((c) => c.repoFingerprint));
  const seen = new Set<string>();
  const tasks: UploadTask[] = [];
  for (const t of rows) {
    if (!t || typeof t !== "object" || typeof t.id !== "string" || !TASK_ID.test(t.id) || seen.has(t.id)) continue;
    seen.add(t.id);
    tasks.push({
      id: t.id,
      ...(typeof t.fingerprint === "string" && /^[0-9a-f]{64}$/.test(t.fingerprint) && { fingerprint: t.fingerprint }),
      commitCount: whole(t.commitCount),
      pullRequestCount:
        t.pullRequestCount === null || t.pullRequestCount === undefined ? null : whole(t.pullRequestCount),
      history: typeof t.repoFingerprint === "string" && withHistory.has(t.repoFingerprint),
    });
  }
  if (tasks.length > MAX_UPLOAD_TASKS) {
    throw new ApiError(
      413,
      `One upload can hold up to ${MAX_UPLOAD_TASKS} task definitions. Upload the rest separately.`,
    );
  }
  return tasks;
}

function summarize(manifest: Record<string, unknown>): UploadSummary {
  const rows = (Array.isArray(manifest.projects) ? manifest.projects : []) as Record<string, unknown>[];
  return {
    tasks: summarizeTasks(manifest),
    sessionCount: whole(manifest.sessionCount),
    agents: (Array.isArray(manifest.agents) ? manifest.agents : [])
      .slice(0, 20)
      .map((a) => text(a, 40))
      .filter(Boolean),
    projects: rows
      .filter((p) => p && typeof p === "object")
      .map((p) => {
        const remote = text(p.remote, 300) || null;
        return {
          // The CLI's ids can differ between machines. A repo is the same project in every upload.
          id: remote ? `prj_${hash(remote.toLowerCase()).slice(0, 24)}` : text(p.id, 100) || text(p.name, 100),
          name: text(p.name, 200) || "project",
          remote,
          onGitHub: p.onGitHub === true && /^github\.com\//i.test(remote ?? ""),
          sessionCount: whole(p.sessionCount),
          tokenCount: whole(p.tokenCount),
          fileCount: remote ? 0 : whole(p.fileCount),
        };
      }),
  };
}

export function createUploadApi(options: UploadOptions) {
  const { storage, webUrl, maxUploadBytes } = options;
  const log = options.log ?? (() => {});
  const now = options.now ?? (() => new Date());

  async function start(req: ApiRequest): Promise<Reply> {
    // A CLI that isn't signed in sends no header at all. One that sends anything has to be signed in,
    // so it never takes an upload for its account's when it isn't.
    let senderId: string | null = null;
    if (req.authorization) {
      const token = bearer(req);
      senderId = token && options.sender ? await options.sender(token) : null;
      if (!senderId) throw new ApiError(401, "Sign in again.");
    }
    const { bundleSha256, sizeBytes, cliVersion, manifest, requestId } = parseBody(req.body);
    if (typeof bundleSha256 !== "string" || !/^[0-9a-f]{64}$/.test(bundleSha256)) {
      throw new ApiError(400, "bundleSha256 must be a SHA-256 in lowercase hex.");
    }
    if (typeof sizeBytes !== "number" || !Number.isSafeInteger(sizeBytes) || sizeBytes < 1) {
      throw new ApiError(400, "sizeBytes must be a whole number above 0.");
    }
    if (sizeBytes > maxUploadBytes) {
      const gb = (n: number) => `${(n / (1024 * MB)).toFixed(1)} GB`;
      throw new ApiError(
        413,
        `This upload is ${gb(sizeBytes)} and the most one can be is ${gb(maxUploadBytes)}. Upload fewer task definitions at a time.`,
      );
    }
    if (typeof cliVersion !== "string" || !/^[\w.+-]{1,32}$/.test(cliVersion)) {
      throw new ApiError(400, "cliVersion is missing.");
    }
    if (!manifest || typeof manifest !== "object" || Array.isArray(manifest)) {
      throw new ApiError(400, "manifest must be an object.");
    }
    const summary = summarize(manifest as Record<string, unknown>);
    if (
      Buffer.byteLength(JSON.stringify(manifest)) > MAX_MANIFEST_BYTES ||
      Buffer.byteLength(JSON.stringify(summary)) > MAX_SUMMARY_BYTES
    ) {
      throw new ApiError(413, "The manifest is too large. Upload fewer task definitions at a time.");
    }

    if (requestId !== undefined) {
      const taskId =
        typeof requestId === "string" && /^rq_[\w-]{1,64}$/.test(requestId) ? await options.requestTask?.(requestId) : null;
      if (!taskId) throw new ApiError(404, "Request not found.");
      if (!summary.tasks?.some((t) => t.id === taskId)) {
        throw new ApiError(400, "This upload doesn't hold the task the request is for.");
      }
    }

    const at = now();
    if (!(await storage.reserve(networkOf(req.ip), sizeBytes, at))) {
      throw new ApiError(429, "Today's upload limit has been reached. Try again tomorrow.");
    }

    const id = newId("upl");
    const uploadToken = newId("upt", 32);
    const claimToken = newId("clm", 24);
    const record: UploadRecord = {
      id,
      listingId: newId("lst"),
      status: "uploading",
      bundleSha256,
      sizeBytes,
      partSizeBytes: PART_SIZE_BYTES,
      cliVersion,
      s3UploadId: await storage.startBundle(id, bundleSha256),
      uploadTokenHash: hash(uploadToken),
      claimTokenHash: hash(claimToken),
      createdAt: at.toISOString(),
      summary,
      ...(typeof requestId === "string" && { requestId }),
      ...(senderId && { senderId }),
    };
    await storage.saveManifest(id, manifest);
    await storage.createRecord(record);
    log({ event: "upload.started", uploadId: id, sizeBytes, cliVersion });

    return {
      status: 201,
      body: {
        uploadId: id,
        uploadToken,
        partSizeBytes: record.partSizeBytes,
        listingId: record.listingId,
        claimToken,
        claimUrl: `${webUrl}/claim/${claimToken}`,
      },
    };
  }

  /** The upload, for whoever holds its token. A wrong token and a wrong id get the same answer. */
  async function find(req: ApiRequest, id: string): Promise<UploadRecord> {
    const token = bearer(req);
    if (!token) throw new ApiError(401, "Send the upload token.");
    const record = await storage.getRecord(id);
    const matches = record && timingSafeEqual(Buffer.from(hash(token)), Buffer.from(record.uploadTokenHash));
    if (!matches) throw new ApiError(404, "Upload not found.");
    return record;
  }

  const isExpired = (r: UploadRecord) =>
    r.status !== "complete" && now().getTime() - Date.parse(r.createdAt) >= UPLOAD_TTL_MS;

  async function status(record: UploadRecord): Promise<Reply> {
    const reply = (state: string, completedParts: object[]): Reply => ({
      status: 200,
      body: {
        status: state,
        partSizeBytes: record.partSizeBytes,
        completedParts,
        verification: record.verification ?? null,
      },
    });
    if (record.status === "complete") {
      // Every part counts as sent. A CLI that missed the last reply then has nothing left to
      // send, and its call to finish is answered without looking at these.
      return reply(
        "complete",
        Array.from({ length: partCount(record) }, (_, i) => ({ partNumber: i + 1, etag: "" })),
      );
    }
    if (isExpired(record)) return reply("expired", []);
    const parts = await storage.listParts(record);
    if (!parts) {
      if (record.status !== "completing") return reply("expired", []);
      await finished(record);
      return status({ ...record, status: "complete" });
    }
    const arrived = parts.filter((p) => p.sizeBytes === partLength(record, p.partNumber));
    return reply(
      "uploading",
      arrived.map(({ partNumber, etag }) => ({ partNumber, etag })),
    );
  }

  async function partUrls(record: UploadRecord, req: ApiRequest): Promise<Reply> {
    if (record.status !== "uploading") throw new ApiError(409, "This upload has already finished.");
    if (isExpired(record)) throw new ApiError(410, "This upload expired. Run pittari upload again.");
    const { partNumbers } = parseBody(req.body);
    const count = partCount(record);
    const valid =
      Array.isArray(partNumbers) &&
      partNumbers.length >= 1 &&
      partNumbers.length <= MAX_PARTS_PER_REQUEST &&
      partNumbers.every((n) => Number.isInteger(n) && n >= 1 && n <= count);
    if (!valid)
      throw new ApiError(400, `partNumbers must list 1 to ${MAX_PARTS_PER_REQUEST} parts, from 1 to ${count}.`);
    const urls = await Promise.all(
      [...new Set(partNumbers as number[])].map(async (n) => [
        String(n),
        await storage.partUrl(record, n, partLength(record, n)),
      ]),
    );
    return { status: 200, body: { urls: Object.fromEntries(urls) } };
  }

  async function finished(record: UploadRecord): Promise<Reply> {
    await storage.markComplete(record, now());
    log({ event: "upload.complete", uploadId: record.id, sizeBytes: record.sizeBytes });
    try {
      await options.completed?.({ ...record, status: "complete" });
    } catch (err) {
      log({ event: "upload.after_failed", uploadId: record.id, error: String(err) });
    }
    return { status: 200, body: { status: "complete" } };
  }

  async function complete(record: UploadRecord, req: ApiRequest): Promise<Reply> {
    if (record.status === "complete") return { status: 200, body: { status: "complete" } };
    if (isExpired(record)) throw new ApiError(410, "This upload expired. Run pittari upload again.");
    const { bundleSha256, sizeBytes, parts } = parseBody(req.body);
    if (bundleSha256 !== record.bundleSha256 || sizeBytes !== record.sizeBytes) {
      throw new ApiError(400, "The bundle changed after the upload started. Run pittari upload --fresh.");
    }
    if (!Array.isArray(parts)) throw new ApiError(400, "parts must be a list.");

    const stored = await storage.listParts(record);
    if (!stored) {
      // An earlier call joined the parts, then failed before it could say so.
      if (record.status === "completing") return finished(record);
      throw new ApiError(410, "This upload expired. Run pittari upload again.");
    }
    const sent = new Map(parts.map((p) => [p?.partNumber, bareEtag(String(p?.etag ?? ""))]));
    const held = new Map(stored.map((p) => [p.partNumber, p]));
    const joined: StoredPart[] = [];
    for (let n = 1; n <= partCount(record); n++) {
      const part = held.get(n);
      if (!part || part.sizeBytes !== partLength(record, n) || bareEtag(part.etag) !== sent.get(n)) {
        throw new ApiError(409, `Part ${n} is missing or changed. Run pittari upload again to continue.`);
      }
      joined.push(part);
    }
    await storage.markJoining(record.id);
    await storage.joinParts(record, joined);
    return finished(record);
  }

  async function route(req: ApiRequest): Promise<Reply> {
    const { path } = req;
    if (req.method === "GET" && path === "/health") return { status: 200, body: { ok: true } };
    if (req.method === "POST" && path === "/v1/uploads") return start(req);
    const match = /^\/v1\/uploads\/(upl_[\w-]{1,64})(?:\/(parts|complete))?$/.exec(path);
    if (match && req.method === (match[2] ? "POST" : "GET")) {
      const record = await find(req, match[1]);
      if (match[2] === "parts") return partUrls(record, req);
      if (match[2] === "complete") return complete(record, req);
      return status(record);
    }
    throw new ApiError(404, "Not found.");
  }

  return answer(route, log);
}
