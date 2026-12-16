import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { after, before, test } from "node:test";
import { createHandler } from "../src/server.ts";
import { CARD } from "./a-card.ts";
import { FakeGitHub, STATE_SECRET, WEBHOOK_SECRET } from "./fake-github.ts";

const WEB = "http://localhost:5173";
const github = new FakeGitHub();
const log: string[] = [];
let server: Server;
let base = "";

before(async () => {
  github.installations.set(101, { login: "example-dev", repos: [{ full_name: "Example-Dev/Widget" }] });
  github.installations.set(202, { login: "someone-else", repos: [{ full_name: "someone-else/secret-plans" }] });
  server = createServer(
    createHandler({ app: github.app(), webOrigin: WEB, secret: STATE_SECRET, log: (l) => log.push(l), now: () => github.now }),
  );
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

after(() => new Promise<void>((resolve) => void server.close(() => resolve())));

function post(path: string, body: unknown, headers: Record<string, string> = {}) {
  return fetch(base + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", Origin: WEB, ...headers },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
}

async function installState(listingId = "lst_abc"): Promise<string> {
  const res = await post(`/v1/listings/${listingId}/github/install-url`, {});
  assert.equal(res.status, 200);
  const { url } = (await res.json()) as { url: string };
  assert.ok(url.startsWith("https://github.com/apps/pittari-test/installations/new?state="));
  return new URL(url).searchParams.get("state")!;
}

test("plays the whole round trip: install link, come back, repos connected", async () => {
  const state = await installState();
  github.codes.set("code-1", [101]);
  const res = await post("/v1/github/installations", { installationId: "101", setupAction: "install", state, code: "code-1" });
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("access-control-allow-origin"), WEB);
  const body = (await res.json()) as { listingId: string; connections: Array<Record<string, unknown>> };
  assert.equal(body.listingId, "lst_abc");
  assert.equal(body.connections.length, 1);
  const [connected] = body.connections;
  assert.equal(connected.accountLogin, "example-dev");
  assert.deepEqual(connected.repositories, ["github.com/example-dev/widget"]);

  // Later the seller adds a repo from GitHub's own settings: the browser asks again with what it kept.
  github.installations.get(101)!.repos.push({ full_name: "example-dev/docs" });
  const again = await post("/v1/github/installations/refresh", { connection: connected.connection });
  assert.equal(again.status, 200);
  assert.deepEqual(((await again.json()) as { repositories: string[] }).repositories, [
    "github.com/example-dev/widget",
    "github.com/example-dev/docs",
  ]);
});

test("connects accounts that already have the app, without an installation id", async () => {
  const res = await post("/v1/listings/lst_abc/github/install-url", { installed: true });
  const url = new URL(((await res.json()) as { url: string }).url);
  assert.equal(url.pathname, "/login/oauth/authorize");
  github.codes.set("code-known", [101]);
  const back = await post("/v1/github/installations", {
    installationId: null,
    setupAction: null,
    state: url.searchParams.get("state"),
    code: "code-known",
  });
  assert.equal(back.status, 200);
  type Found = { connections: Array<{ installationId: string }>; authorization: string };
  const { connections, authorization } = (await back.json()) as Found;
  assert.deepEqual(
    connections.map((c) => c.installationId),
    ["101"],
  );

  // What the browser kept finds the same accounts later. The GitHub token inside it can't be read.
  assert.ok(!Buffer.from(authorization, "base64url").toString("latin1").includes("user-token"));
  const later = await post("/v1/github/accounts", { authorization });
  assert.equal(later.status, 200);
  assert.deepEqual(
    ((await later.json()) as Found).connections.map((c) => c.installationId),
    ["101"],
  );
  assert.equal((await post("/v1/github/accounts", { authorization: "made-up" })).status, 401);
});

test("refuses someone else's installation, a used code and a made-up state", async () => {
  const state = await installState();
  github.codes.set("code-2", [101]);
  const stolen = await post("/v1/github/installations", { installationId: "202", state, code: "code-2" });
  assert.equal(stolen.status, 403);

  // The code was spent on that attempt
  const reused = await post("/v1/github/installations", { installationId: "101", state, code: "code-2" });
  assert.equal(reused.status, 400);

  github.codes.set("code-3", [101]);
  const forged = await post("/v1/github/installations", { installationId: "101", state: "abc.def", code: "code-3" });
  assert.equal(forged.status, 400);
  assert.match(((await forged.json()) as { error: string }).error, /expired/);
});

test("the value the browser keeps cannot be swapped for an install state, or made up", async () => {
  const state = await installState();
  const asConnection = await post("/v1/github/installations/refresh", { connection: state });
  assert.equal(asConnection.status, 401);
  const madeUp = await post("/v1/github/installations/refresh", { connection: "x.y" });
  assert.equal(madeUp.status, 401);
});

test("says so when the app was uninstalled", async () => {
  github.installations.set(303, { login: "gone-soon", repos: [{ full_name: "gone-soon/thing" }] });
  github.codes.set("code-4", [303]);
  const state = await installState("lst_gone");
  const connected = (await (await post("/v1/github/installations", { installationId: "303", state, code: "code-4" })).json()) as {
    connections: Array<{ connection: string }>;
  };
  github.installations.delete(303);
  const res = await post("/v1/github/installations/refresh", { connection: connected.connections[0].connection });
  assert.equal(res.status, 404);
});

test("answers only the Pittari web app, and only JSON", async () => {
  const elsewhere = await post("/v1/listings/lst_abc/github/install-url", {}, { Origin: "https://evil.example" });
  assert.equal(elsewhere.status, 403);
  assert.equal(elsewhere.headers.get("access-control-allow-origin"), null);

  // A form post is what another site could send without asking the browser first
  const form = await fetch(`${base}/v1/github/installations`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded", Origin: WEB },
    body: "installationId=101",
  });
  assert.equal(form.status, 415);

  const preflight = await fetch(`${base}/v1/github/installations`, { method: "OPTIONS", headers: { Origin: WEB } });
  assert.equal(preflight.status, 204);
  assert.equal(preflight.headers.get("access-control-allow-origin"), WEB);

  assert.equal((await post("/v1/listings/has spaces/github/install-url", {})).status, 404);
  assert.equal((await fetch(`${base}/nope`)).status, 404);
  assert.equal((await post("/v1/github/installations", "x".repeat(70_000))).status, 413);
});

test("takes a webhook only with GitHub's signature", async () => {
  const body = JSON.stringify({
    action: "removed",
    installation: { id: 101 },
    repositories_removed: [{ full_name: "Example-Dev/Widget" }],
  });
  const signature = `sha256=${createHmac("sha256", WEBHOOK_SECRET).update(body).digest("hex")}`;
  const send = (sig: string) =>
    fetch(`${base}/v1/github/webhook`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-GitHub-Event": "installation_repositories", "X-Hub-Signature-256": sig },
      body,
    });
  assert.equal((await send("sha256=" + "0".repeat(64))).status, 401);
  log.length = 0;
  assert.equal((await send(signature)).status, 204);
  assert.deepEqual(log, ["webhook: repositories +0 -1 on installation 101"]);
});

test("writes no repo name, token or code to its log", async () => {
  log.length = 0;
  github.codes.set("code-5", [101]);
  const state = await installState();
  await post("/v1/github/installations", { installationId: "101", state, code: "code-5" });
  const written = log.join("\n");
  assert.match(written, /connected installation 101: \d+ repos/);
  assert.doesNotMatch(written, /widget|code-5|token/i);
});

test("task definitions sent here go to the web app on this machine and nowhere else", async () => {
  const handed: { token: string; body: string }[] = [];
  let webAppRunning = true;
  const local = createServer(
    createHandler({
      app: github.app(),
      webOrigin: WEB,
      secret: STATE_SECRET,
      handOver: async (token, body) => {
        handed.push({ token, body });
        return webAppRunning;
      },
    }),
  );
  await new Promise<void>((resolve) => local.listen(0, "127.0.0.1", resolve));
  const send = (body: unknown) =>
    fetch(`http://127.0.0.1:${(local.address() as AddressInfo).port}/v1/cards`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  try {
    // The CLI gets back what the hosted API gives: a link that opens the claim page.
    const res = await send({ cards: [CARD] });
    assert.equal(res.status, 201);
    const made = (await res.json()) as { claimToken: string; claimUrl: string; cardIds: string[] };
    assert.match(made.claimToken, /^ccl_[A-Za-z0-9_-]{12}$/);
    assert.equal(made.claimUrl, `${WEB}/claim/${made.claimToken}`);
    assert.deepEqual(made.cardIds, [CARD.id]);
    assert.deepEqual(handed, [{ token: made.claimToken, body: JSON.stringify({ cards: [CARD] }) }]);

    // With no web app to take them, the link carries them itself.
    webAppRunning = false;
    const carried = (await (await send({ cards: [CARD] })).json()) as { claimUrl: string };
    const fragment = carried.claimUrl.split("#cards=")[1];
    assert.deepEqual(JSON.parse(Buffer.from(fragment, "base64url").toString("utf8")), { cards: [CARD] });

    // The same checks as the hosted API, so a quote that passes here passes there.
    handed.length = 0;
    assert.equal((await send({ cards: [] })).status, 400);
    assert.equal((await send({ cards: [{ ...CARD, id: "not-an-id" }] })).status, 400);
    assert.equal((await send({ cards: [CARD, CARD] })).status, 400);
    assert.deepEqual(handed, []);
  } finally {
    await new Promise<void>((resolve) => void local.close(() => resolve()));
  }
});
