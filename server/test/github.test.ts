import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHmac } from "node:crypto";
import { mkdtemp, readFile, rm, stat, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { GitHubError } from "../src/github.ts";
import { decrypt, encrypt, open, seal } from "../src/signed.ts";
import { FakeGitHub, STATE_SECRET, WEBHOOK_SECRET } from "./fake-github.ts";

function setUp() {
  const github = new FakeGitHub();
  github.installations.set(101, {
    login: "example-dev",
    repos: [{ full_name: "Example-Dev/Widget" }, { full_name: "example-dev/docs", private: false }],
  });
  github.installations.set(202, { login: "someone-else", repos: [{ full_name: "someone-else/secret-plans" }] });
  github.codes.set("good-code", [101]);
  return { github, app: github.app() };
}

const stateOf = (url: string) => new URL(url).searchParams.get("state");

async function refuses(run: () => Promise<unknown>, status: number, message: RegExp) {
  await assert.rejects(run, (err: unknown) => {
    assert.ok(err instanceof GitHubError);
    assert.equal(err.status, status);
    assert.match(err.message, message);
    return true;
  });
}

test("sends the seller to the app's own install page, where GitHub offers the repo choice", () => {
  const { app } = setUp();
  const url = new URL(app.installUrl("user-1", "lst_abc"));
  assert.equal(url.origin + url.pathname, "https://github.com/apps/surrender-test/installations/new");
  assert.equal(app.listingFor(url.searchParams.get("state"), "user-1"), "lst_abc");
});

test("connects the repos the seller picked, and nothing else", async () => {
  const { github, app } = setUp();
  const state = stateOf(app.installUrl("user-1", "lst_abc"));
  const { listingId, connections } = await app.connect({ userId: "user-1", installationId: "101", code: "good-code", state });

  assert.equal(listingId, "lst_abc");
  assert.deepEqual(
    connections.map((c) => c.accountLogin),
    ["example-dev"],
  );
  // Lower case, so it matches what the CLI recorded for the session's repo
  assert.deepEqual(
    connections[0].repositories.map((r) => [r.remote, r.private]),
    [
      ["github.com/example-dev/widget", true],
      ["github.com/example-dev/docs", false],
    ],
  );
  assert.deepEqual(github.calls, [
    "POST /login/oauth/access_token",
    "GET /user/installations",
    "POST /app/installations/101/access_tokens",
    "GET /installation/repositories",
  ]);
});

test("finds every account where the person already installed the app, and no one else's", async () => {
  const { github, app } = setUp();
  github.installations.set(303, { login: "example-org", repos: [{ full_name: "example-org/api" }] });
  github.installations.set(404, { login: "paused-org", repos: [{ full_name: "paused-org/api" }], suspended: true });
  github.codes.set("known-person", [101, 303, 404]);

  const url = new URL(app.authorizeUrl("user-1", "lst_abc"));
  assert.equal(url.origin + url.pathname, "https://github.com/login/oauth/authorize");
  assert.equal(url.searchParams.get("client_id"), "Iv1.test");

  const { listingId, connections } = await app.connect({
    userId: "user-1",
    installationId: null,
    code: "known-person",
    state: url.searchParams.get("state"),
  });
  assert.equal(listingId, "lst_abc");
  assert.deepEqual(
    connections.map((c) => [c.installationId, c.accountLogin, c.repositories.length]),
    [
      ["101", "example-dev", 2],
      ["303", "example-org", 1],
    ],
  );
});

test("finds an account connected later without another trip to GitHub, and renews the approval once", async () => {
  const { github, app } = setUp();
  const reach = [101];
  github.codes.set("person", reach);
  github.approvalLasts = 8 * 60 * 60;
  const state = stateOf(app.installUrl("user-1", "lst_abc"));
  const first = await app.connect({ userId: "user-1", installationId: "101", code: "person", state });

  github.installations.set(303, { login: "example-org", repos: [{ full_name: "example-org/api" }] });
  reach.push(303);
  const logins = (found: { connections: Array<{ accountLogin: string }> }) => found.connections.map((c) => c.accountLogin);
  const found = await app.accounts(first.authorization);
  assert.deepEqual(logins(found), ["example-dev", "example-org"]);
  assert.deepEqual(found.authorization, first.authorization);

  // It ran out, and two tabs ask at once. GitHub takes the refresh token only once.
  github.now += 9 * 60 * 60 * 1000;
  const [a, b] = await Promise.all([app.accounts(first.authorization), app.accounts(first.authorization)]);
  assert.deepEqual(logins(a), ["example-dev", "example-org"]);
  assert.deepEqual(a.authorization, b.authorization);
  assert.notEqual(a.authorization.token, first.authorization.token);

  github.withdrawApprovals();
  await refuses(() => app.accounts(a.authorization), 401, /again/);
});

test("an encrypted value shows nothing, and cannot be changed or used for another job", () => {
  const value = encrypt(STATE_SECRET, "one-job", { token: "made-up-token" });
  assert.deepEqual(decrypt(STATE_SECRET, "one-job", value), { token: "made-up-token" });
  assert.ok(!Buffer.from(value, "base64url").toString("latin1").includes("made-up-token"));
  assert.equal(decrypt(STATE_SECRET, "another-job", value), null);
  const changed = Buffer.from(value, "base64url");
  changed[changed.length - 1]! ^= 1;
  assert.equal(decrypt(STATE_SECRET, "one-job", changed.toString("base64url")), null);
  assert.equal(decrypt(STATE_SECRET, "one-job", "short"), null);
  assert.equal(decrypt(STATE_SECRET, "one-job", null), null);
});

test("refuses an installation id that the person who came back cannot reach", async () => {
  // GitHub warns the id on the redirect can be made up: here it names someone else's installation.
  const { github, app } = setUp();
  const state = stateOf(app.installUrl("user-1", "lst_abc"));
  await refuses(
    () => app.connect({ userId: "user-1", installationId: "202", code: "good-code", state }),
    403,
    /account that can access this installation/,
  );
  assert.ok(!github.calls.includes("POST /app/installations/202/access_tokens"));
});

test("refuses a state that was changed, is stale, or belongs to another user", async () => {
  const { github, app } = setUp();
  const state = stateOf(app.installUrl("user-1", "lst_abc"))!;
  const attempt = (s: string | null, userId = "user-1") =>
    app.connect({ userId, installationId: "101", code: "good-code", state: s });

  await refuses(() => attempt(null), 400, /expired/);
  await refuses(() => attempt(state, "user-2"), 400, /expired/);
  const [body, signature] = state.split(".");
  const forged = Buffer.from(JSON.stringify({ userId: "user-1", listingId: "lst_other", exp: 9e9 })).toString("base64url");
  await refuses(() => attempt(`${forged}.${signature}`), 400, /expired/);
  await refuses(() => attempt(`${body}.${"A".repeat(signature.length)}`), 400, /expired/);

  github.now += 61 * 60 * 1000;
  await refuses(() => attempt(state), 400, /expired/);
  // None of these got as far as talking to GitHub
  assert.deepEqual(github.calls, []);
});

test("refuses a missing or wrong code, and an id that is not a number", async () => {
  const { app } = setUp();
  const state = () => stateOf(app.installUrl("user-1", "lst_abc"));
  await refuses(() => app.connect({ userId: "user-1", installationId: "101", code: null, state: state() }), 400, /verify your GitHub account/);
  await refuses(() => app.connect({ userId: "user-1", installationId: "101", code: "nope", state: state() }), 400, /verify your GitHub account/);
  await refuses(() => app.connect({ userId: "user-1", installationId: "101/../202", code: "good-code", state: state() }), 400, /didn't confirm the connection/);
});

test("a signed value made for one job is not accepted for another", () => {
  const now = Date.parse("2026-12-09T12:00:00Z");
  const value = seal(STATE_SECRET, "github-connection", { userId: "user-1", listingId: "lst_abc" }, now + 1000);
  assert.equal(open(STATE_SECRET, "github-install", value, now), null);
  assert.deepEqual(open(STATE_SECRET, "github-connection", value, now)?.listingId, "lst_abc");
  assert.equal(open(STATE_SECRET, "github-connection", value, now + 2000), null);
  assert.equal(open("another secret", "github-connection", value, now), null);
});

test("reads every page of a long repo list", async () => {
  const { github, app } = setUp();
  github.installations.set(303, {
    login: "big-org",
    repos: Array.from({ length: 230 }, (_, i) => ({ full_name: `big-org/repo-${i}` })),
  });
  const repos = await app.repositories("303");
  assert.equal(repos.length, 230);
  assert.equal(new Set(repos.map((r) => r.remote)).size, 230);
  assert.equal(github.calls.filter((c) => c === "GET /installation/repositories").length, 3);
});

test("signs in as the app with a key GitHub can check, and reuses an installation token until it is nearly spent", async () => {
  const { github, app } = setUp();
  await app.repositories("101");
  await app.repositories("101");
  assert.equal(github.calls.filter((c) => c.endsWith("/access_tokens")).length, 1);

  github.now += 59.5 * 60 * 1000;
  await app.repositories("101");
  assert.equal(github.calls.filter((c) => c.endsWith("/access_tokens")).length, 2);
});

test("follows changes made on GitHub's side", async () => {
  const { github, app } = setUp();
  assert.equal((await app.refresh("101"))?.repositories.length, 2);

  github.installations.get(101)!.repos.pop();
  const after = await app.refresh("101");
  assert.deepEqual(after?.repositories.map((r) => r.remote), ["github.com/example-dev/widget"]);

  github.installations.get(101)!.suspended = true;
  assert.deepEqual((await app.refresh("101"))?.repositories, []);

  github.installations.delete(101);
  assert.equal(await app.refresh("101"), null);
  assert.equal(await app.refresh("not-a-number"), null);
});

test("copies a repo the seller picked with every commit, branch, tag and pull request, and only those repos", async (t) => {
  const { github } = setUp();
  const tmp = await mkdtemp(join(tmpdir(), "surrender-test-"));
  t.after(() => rm(tmp, { recursive: true, force: true }));
  const git = (...args: string[]) =>
    execFileSync("git", ["-c", "user.name=Test", "-c", "user.email=test@example.com", ...args], { encoding: "utf8" }).trim();

  // A made-up repo with two commits on main, a tag, another branch, and someone's pull request
  const work = join(tmp, "work");
  git("init", "--quiet", "-b", "main", work);
  for (const [text, message] of [["one", "First"], ["two", "Second"]]) {
    await writeFile(join(work, "file.txt"), text!);
    git("-C", work, "add", ".");
    git("-C", work, "commit", "--quiet", "-m", message!);
  }
  git("-C", work, "tag", "v1", "HEAD~1");
  git("-C", work, "branch", "other");
  git("-C", work, "update-ref", "refs/pull/1/head", "HEAD");
  const served = join(tmp, "served", "Example-Dev", "Widget.git");
  git("clone", "--quiet", "--mirror", work, served);
  git("-C", served, "update-server-info");

  // GitHub's side: the repo's files over HTTP, for a token it knows
  const asked: string[] = [];
  const server = createServer(async (req, res) => {
    const path = new URL(req.url!, "http://localhost").pathname;
    asked.push(path);
    if (!github.knowsGitLogin(req.headers.authorization)) return res.writeHead(401).end();
    const file = await readFile(join(tmp, "served", path)).catch(() => null);
    res.writeHead(file ? 200 : 404).end(file);
  });
  await new Promise<void>((ready) => server.listen(0, "127.0.0.1", ready));
  t.after(() => server.close());
  const app = github.app({ webUrl: `http://127.0.0.1:${(server.address() as AddressInfo).port}` });

  const copy = join(tmp, "copy.git");
  await app.clone("101", "example-dev/widget", copy);
  assert.equal(git("-C", copy, "log", "--format=%s", "main"), "Second\nFirst");
  assert.equal(git("-C", copy, "show", "v1:file.txt"), "one");
  assert.equal(git("-C", copy, "for-each-ref", "--format=%(refname)"), "refs/heads/main\nrefs/heads/other\nrefs/pull/1/head\nrefs/tags/v1");
  assert.doesNotMatch(await readFile(join(copy, "config"), "utf8"), /authorization|token/i);

  // A repo that wasn't picked is refused before Git runs, even a public one
  asked.length = 0;
  await refuses(() => app.clone("101", "someone-else/secret-plans", join(tmp, "no")), 404, /can't read this repo/);
  await refuses(() => app.clone("101", "../../app/installations", join(tmp, "no")), 404, /can't read this repo/);
  assert.deepEqual(asked, []);

  // Picked, but GitHub has nothing to send: the error says so without Git's wording, and no copy is left behind
  await refuses(() => app.clone("101", "example-dev/docs", join(tmp, "gone")), 502, /^surrender\.AI couldn't copy this repo from GitHub\. Try again in a minute\.$/);
  await assert.rejects(stat(join(tmp, "gone")));
});

test("reads everything people wrote about the code: issues, pull requests, comments and reviews", async () => {
  const { github } = setUp();
  const waited: number[] = [];
  const app = github.app({ sleep: async (ms) => void waited.push(ms) });
  const repo = "/repos/Example-Dev/Widget";
  const api = `https://api.github.com${repo}`;
  const by = (login: string, body: string, id: number) => ({
    id,
    body,
    user: { login, type: login.endsWith("[bot]") ? "Bot" : "User" },
    author_association: "MEMBER",
    created_at: "2026-11-02T09:00:00Z",
  });
  const pull = (number: number, merged: boolean) => ({
    ...by("ada", "Adds retries", 100 + number),
    number,
    title: `Change ${number}`,
    state: "closed",
    labels: [{ name: "bug" }],
    closed_at: "2026-11-03T09:00:00Z",
    merged_at: merged ? "2026-11-03T09:00:00Z" : null,
    merge_commit_sha: "c".repeat(40),
    base: { ref: "main", sha: "a".repeat(40) },
    head: { ref: "retries", sha: "b".repeat(40) },
  });
  github.lists.set(`${repo}/issues`, [
    { ...by("grace", "It drops requests", 1), number: 1, title: "Lost requests", state: "closed", state_reason: "completed", reactions: { "+1": 2, "-1": 0, total_count: 2 } },
    { ...pull(2, true), pull_request: {} },
  ]);
  github.lists.set(`${repo}/pulls`, [pull(2, true), pull(3, false)]);
  // More than a page, so the next page has to be followed
  github.lists.set(
    `${repo}/issues/comments`,
    Array.from({ length: 130 }, (_, i) => ({ ...by(i ? "ada" : "ci[bot]", `Comment ${i}`, 1000 + i), issue_url: `${api}/issues/${i ? 2 : 1}` })),
  );
  github.lists.set(`${repo}/pulls/comments`, [
    {
      ...by("grace", "This retries forever", 5000),
      pull_request_url: `${api}/pulls/2`,
      pull_request_review_id: 9000,
      path: "src/send.ts",
      line: null,
      original_line: 12,
      side: "RIGHT",
      commit_id: "b".repeat(40),
      original_commit_id: "d".repeat(40),
      diff_hunk: "@@ -10,2 +10,3 @@",
    },
  ]);
  github.lists.set(`${repo}/comments`, [{ ...by("ada", "Nice fix", 6000), commit_id: "e".repeat(40), path: null, line: null }]);
  github.lists.set(`${repo}/pulls/2/reviews`, [
    { ...by("grace", "Cap the retries", 9000), created_at: undefined, submitted_at: "2026-11-02T10:00:00Z", state: "CHANGES_REQUESTED", commit_id: "d".repeat(40) },
    { ...by("grace", "", 9001), user: null, state: "APPROVED", commit_id: "b".repeat(40) },
  ]);
  // GitHub asks for a pause twice, in both of the ways it does that
  github.interruptions.set(`${repo}/pulls/2/reviews`, [{ status: 429, headers: { "retry-after": "30" } }]);
  github.interruptions.set(`${repo}/pulls/comments`, [
    { status: 403, headers: { "x-ratelimit-remaining": "0", "x-ratelimit-reset": String(github.now / 1000 + 600) } },
  ]);

  const all = await Array.fromAsync(app.feedback("101", "example-dev/widget"));
  const of = (kind: string) => all.filter((f) => f.kind === kind) as unknown as Array<Record<string, unknown>>;
  assert.deepEqual(of("issue").map((i) => [i.number, i.body, i.stateReason, i.reactions]), [[1, "It drops requests", "completed", { "+1": 2 }]]);
  assert.deepEqual(of("pull_request").map((p) => [p.number, p.labels, p.baseCommit, p.mergeCommit]), [
    [2, ["bug"], "a".repeat(40), "c".repeat(40)],
    [3, ["bug"], "a".repeat(40), null],
  ]);
  assert.equal(new Set(of("comment").map((c) => c.id)).size, 130);
  assert.deepEqual(of("comment").slice(0, 2).map((c) => [c.number, c.isBot]), [[1, true], [2, false]]);
  // The line and commit it was written on, not where GitHub has since moved it
  assert.deepEqual(of("review_comment").map((c) => [c.number, c.path, c.line, c.commit, c.reviewId]), [[2, "src/send.ts", 12, "d".repeat(40), 9000]]);
  assert.deepEqual(of("commit_comment").map((c) => [c.commit, c.path]), [["e".repeat(40), null]]);
  assert.deepEqual(of("review").map((r) => [r.number, r.verdict, r.author, r.createdAt]), [
    [2, "changes_requested", "grace", "2026-11-02T10:00:00Z"],
    [2, "approved", null, "2026-11-02T09:00:00Z"],
  ]);
  assert.deepEqual(waited, [601_000, 30_000]);
});

test("reads feedback only from picked repos, with issues turned off, and gives up on an endless rate limit", async () => {
  const { github } = setUp();
  const app = github.app({ sleep: async () => {} });
  const read = (name: string) => Array.fromAsync(app.feedback("101", name));
  await refuses(() => read("someone-else/secret-plans"), 404, /can't read this repo/);
  assert.ok(!github.calls.some((c) => c.includes("/repos/")));

  github.interruptions.set("/repos/example-dev/docs/issues", [{ status: 410 }]);
  assert.deepEqual(await read("example-dev/docs"), []);

  github.interruptions.set("/repos/example-dev/docs/pulls", Array.from({ length: 50 }, () => ({ status: 429 })));
  await refuses(() => read("example-dev/docs"), 502, /not responding/);

  // A 403 that isn't about the limit means the seller hasn't allowed it
  github.interruptions.set("/repos/example-dev/docs/pulls", [{ status: 403 }]);
  await refuses(() => read("example-dev/docs"), 403, /GitHub refused/);
});

test("accepts a webhook only when GitHub signed that exact body", () => {
  const { app } = setUp();
  const body = JSON.stringify({ action: "removed", installation: { id: 101 } });
  const sign = (secret: string, text: string) => `sha256=${createHmac("sha256", secret).update(text).digest("hex")}`;
  assert.equal(app.verifyWebhook(body, sign(WEBHOOK_SECRET, body)), true);
  assert.equal(app.verifyWebhook(body + " ", sign(WEBHOOK_SECRET, body)), false);
  assert.equal(app.verifyWebhook(body, sign("another secret", body)), false);
  assert.equal(app.verifyWebhook(body, undefined), false);
  assert.equal(app.verifyWebhook(body, "sha256=zz"), false);
});

test("turns webhooks into what changed for a listing", () => {
  const { app } = setUp();
  assert.deepEqual(
    app.readWebhook("installation_repositories", {
      action: "removed",
      installation: { id: 101 },
      repositories_removed: [{ full_name: "Example-Dev/Widget" }],
    }),
    { kind: "repositories", installationId: "101", added: [], removed: ["github.com/example-dev/widget"] },
  );
  assert.deepEqual(app.readWebhook("installation", { action: "deleted", installation: { id: 101 } }), {
    kind: "uninstalled",
    installationId: "101",
  });
  assert.deepEqual(app.readWebhook("installation", { action: "suspend", installation: { id: 101 } }), {
    kind: "suspended",
    installationId: "101",
  });
  assert.equal(app.readWebhook("installation", { action: "new_permissions_accepted", installation: { id: 101 } }), null);
  assert.equal(app.readWebhook("push", { installation: { id: 101 } }), null);
  assert.equal(app.readWebhook("installation", null), null);
});

test("never puts a token or GitHub's own wording into an error", async () => {
  const { github, app } = setUp();
  github.installations.delete(101);
  const state = stateOf(app.installUrl("user-1", "lst_abc"));
  await assert.rejects(
    () => app.connect({ userId: "user-1", installationId: "101", code: "good-code", state }),
    (err: unknown) => {
      assert.ok(err instanceof GitHubError);
      assert.doesNotMatch(err.message, /token|Bearer|Not Found|Bad credentials/i);
      return true;
    },
  );
});
