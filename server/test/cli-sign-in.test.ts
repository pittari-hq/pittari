import assert from "node:assert/strict";
import { Readable } from "node:stream";
import { test } from "node:test";
import { DynamoDBClient } from "@aws-sdk/client-dynamodb";
import { accountStorage } from "../src/accountStorage.ts";
import { CLI_SIGN_IN_LIMIT, CLI_SIGN_IN_TTL_MS, CLI_TOKEN_TTL_MS } from "../src/cliSignIn.ts";
import { CARD } from "./a-card.ts";
import { world } from "./world.ts";

const SAM = "sam@seller.test";
const ALEX = "alex@seller.test";
const DAY_MS = 24 * 60 * 60 * 1000;
const OTHER_TASK = "tc_000000000000000000000002";

type World = ReturnType<typeof world>;

/** What `pittari upload` does first: asks for a sign-in, and shows its link. */
async function begin(t: World) {
  const { status, body } = await t.call("POST", "/v1/cli/sign-ins");
  assert.equal(status, 201);
  return body as { code: string; secret: string; url: string; expiresInSeconds: number };
}

const approve = (t: World, code: string, webToken?: string) =>
  t.call("POST", `/v1/cli/sign-ins/${code}/approve`, undefined, webToken);
const collect = (t: World, code: string, secret: unknown) =>
  t.call("POST", `/v1/cli/sign-ins/${code}/token`, { secret });

/** A CLI signed in to this account, as the token it keeps. */
async function signedInCli(t: World, webToken: string) {
  const { code, secret } = await begin(t);
  await approve(t, code, webToken);
  return (await collect(t, code, secret)).body.token as string;
}

const idOf = (t: World, email: string) => [...t.users.values()].find((u) => u.email === email)!.id;

test("the CLI shows a link, the person opens it signed in, and the CLI gets a token of its own", async () => {
  const t = world();
  const sam = await t.signUp(SAM);

  const started = await begin(t);
  assert.match(started.code, /^cli_[\w-]{22}$/);
  assert.match(started.secret, /^cls_[\w-]{43}$/);
  assert.deepEqual(started, {
    code: started.code,
    secret: started.secret,
    url: `https://app.test/cli/${started.code}`,
    expiresInSeconds: 600,
  });

  // Until someone approves, the CLI is told to keep waiting.
  assert.deepEqual((await collect(t, started.code, started.secret)).body, { status: "waiting" });
  // Approving takes a web session.
  assert.equal((await approve(t, started.code)).status, 401);
  assert.deepEqual((await collect(t, started.code, started.secret)).body, { status: "waiting" });

  const approved = await approve(t, started.code, sam);
  assert.deepEqual([approved.status, approved.body], [200, { name: "sam" }]);
  // The page may send it twice.
  assert.equal((await approve(t, started.code, sam)).status, 200);

  const { status, body } = await collect(t, started.code, started.secret);
  assert.equal(status, 200);
  assert.match(body.token, /^clt_[\w-]{43}$/);
  assert.deepEqual(body, { status: "approved", token: body.token, name: "sam" });

  const me = await t.call("GET", "/v1/cli/me", undefined, body.token);
  assert.deepEqual([me.status, me.body], [200, { name: "sam" }]);

  // Only hashes are kept, and no log line holds a code, a secret, a token, a name or an address.
  const kept = JSON.stringify([...t.cliSignIns], (_, v) => (v instanceof Date ? v.toISOString() : v)) + JSON.stringify([...t.cliTokens]);
  const logged = JSON.stringify(t.lines);
  for (const secret of [started.code, started.secret, body.token]) {
    assert.ok(!kept.includes(secret.slice(4)));
    assert.ok(!logged.includes(secret.slice(4)));
  }
  assert.doesNotMatch(logged, /sam@|"sam"/);
  assert.deepEqual(t.lines.filter((l) => l.event === "cli.signed-in"), [{ event: "cli.signed-in", userId: idOf(t, SAM) }]);
});

test("a sign-in gives one token, and only to whoever holds its secret", async () => {
  const t = world();
  const sam = await t.signUp(SAM);
  const { code, secret } = await begin(t);
  const other = await begin(t);
  await approve(t, code, sam);

  const refused = { error: "This link doesn't work." };
  for (const wrong of [other.secret, "cls_made_up", "", undefined, 7]) {
    const reply = await collect(t, code, wrong);
    assert.deepEqual([reply.status, reply.body], [404, refused]);
  }
  for (const unknown of ["cli_made_up", "nope", other.code]) {
    assert.equal((await collect(t, unknown, secret)).status, 404);
  }
  // None of that used it up.
  assert.equal((await collect(t, code, secret)).body.status, "approved");

  // Once the CLI has its token there is no second one.
  const again = await collect(t, code, secret);
  assert.deepEqual([again.status, again.body], [404, refused]);
  assert.equal(t.cliTokens.size, 1);
  // The page, opened again, still says who signed in.
  assert.equal((await approve(t, code, sam)).status, 200);
});

test("a sign-in lasts 10 minutes", async () => {
  const t = world();
  const sam = await t.signUp(SAM);
  const late = await begin(t);
  const approvedLate = await begin(t);
  await approve(t, approvedLate.code, sam);

  t.pass(CLI_SIGN_IN_TTL_MS - 1000);
  const inTime = await begin(t);
  assert.equal((await collect(t, late.code, late.secret)).body.status, "waiting");
  t.pass(1000);

  const gone = await approve(t, late.code, sam);
  assert.deepEqual([gone.status, gone.body], [404, { error: "This link doesn't work." }]);
  assert.equal((await collect(t, late.code, late.secret)).status, 404);
  // Approved in time, collected too late.
  assert.equal((await collect(t, approvedLate.code, approvedLate.secret)).status, 404);
  assert.equal(t.cliTokens.size, 0);
  // A code nobody made gets the same answer as one that ran out.
  assert.deepEqual((await approve(t, "cli_made_up", sam)).body, gone.body);
  assert.equal((await approve(t, "nope", sam)).status, 404);

  assert.equal((await approve(t, inTime.code, sam)).status, 200);
  assert.equal((await collect(t, inTime.code, inTime.secret)).body.status, "approved");
});

test("a sign-in belongs to the first account that approves it", async () => {
  const t = world();
  const sam = await t.signUp(SAM);
  const alex = await t.signUp(ALEX);
  const { code, secret } = await begin(t);

  assert.equal((await approve(t, code, sam)).status, 200);
  const second = await approve(t, code, alex);
  assert.deepEqual([second.status, second.body], [409, { error: "This link was used with another account." }]);
  assert.equal((await approve(t, code, sam)).status, 200);

  const { body } = await collect(t, code, secret);
  assert.equal(body.name, "sam");
  assert.equal((await approve(t, code, alex)).status, 409);
});

test("a CLI's token says who an upload is from, and opens nothing else", async () => {
  const t = world();
  const sam = await t.signUp(SAM);
  await t.give(sam);
  const cli = await signedInCli(t, sam);

  // Nothing the web app does takes it.
  const asWeb: [string, string][] = [
    ["GET", "/v1/auth/me"],
    ["GET", "/v1/listings"],
    ["GET", "/v1/cards"],
    ["GET", `/v1/cards/${CARD.id}/requests`],
    ["DELETE", `/v1/cards/${CARD.id}`],
    ["POST", "/v1/account/deletion-requests"],
    ["DELETE", "/v1/account"],
  ];
  for (const [method, path] of asWeb) {
    assert.equal((await t.call(method, path, undefined, cli)).status, 401, `${method} ${path}`);
  }
  // Not even approving another CLI.
  const next = await begin(t);
  assert.equal((await approve(t, next.code, cli)).status, 401);
  assert.equal((await t.call("GET", "/v1/public/cards/" + CARD.id)).status, 200);
  assert.ok(t.users.has(idOf(t, SAM)));

  // And a web session is not a CLI's token.
  const asCli = await t.call("GET", "/v1/cli/me", undefined, sam);
  assert.deepEqual([asCli.status, asCli.body], [401, { error: "Sign in again." }]);
  assert.equal((await t.upload(undefined, [CARD.id], sam)).started.status, 401);
});

test("a CLI's token lasts 90 days, or until it signs out, or until the account is gone", async () => {
  const t = world();
  const sam = await t.signUp(SAM);
  const first = await signedInCli(t, sam);
  const second = await signedInCli(t, sam);
  const me = async (token?: string) => (await t.call("GET", "/v1/cli/me", undefined, token)).status;

  assert.equal(await me(), 401);
  assert.equal(await me("clt_made_up"), 401);

  // Signing out ends that token and no other, and always says yes.
  assert.deepEqual((await t.call("POST", "/v1/cli/sign-out", undefined, first)).body, {});
  assert.deepEqual([await me(first), await me(second)], [401, 200]);
  for (const token of [first, "clt_made_up", undefined]) {
    const out = await t.call("POST", "/v1/cli/sign-out", undefined, token);
    assert.deepEqual([out.status, out.body], [200, {}]);
  }
  // Signing a CLI out leaves the web app signed in, and the other way round.
  assert.equal((await t.call("GET", "/v1/auth/me", undefined, sam)).status, 200);
  await t.call("POST", "/v1/cli/sign-out", undefined, sam);
  assert.equal((await t.call("GET", "/v1/auth/me", undefined, sam)).status, 200);
  await t.call("POST", "/v1/auth/logout", undefined, second);
  assert.equal(await me(second), 200);

  t.pass(CLI_TOKEN_TTL_MS - DAY_MS);
  assert.equal(await me(second), 200);
  t.pass(DAY_MS);
  assert.equal(await me(second), 401);
  assert.equal((await t.upload(undefined, [CARD.id], second)).started.status, 401);

  // Ending every session of an account, as moving it to Google does, ends its CLIs' tokens too.
  const alex = await t.signUp(ALEX);
  const third = await signedInCli(t, alex);
  const record = t.users.get(idOf(t, ALEX))!;
  t.users.set(record.id, { ...record, sessionVersion: record.sessionVersion + 1 });
  assert.equal(await me(third), 401);

  // And a deleted account's token stops at once.
  t.users.set(record.id, record);
  assert.equal(await me(third), 200);
  assert.equal((await t.call("DELETE", "/v1/account", undefined, alex)).status, 200);
  assert.equal(await me(third), 401);
});

test("an upload from a signed-in CLI is that account's as soon as it is whole, and is checked", async () => {
  const t = world();
  const sam = await t.signUp(SAM);
  await t.give(sam);
  const cli = await signedInCli(t, sam);
  const owner = idOf(t, SAM);

  const { started, done, uploadId, uploadToken } = await t.upload(undefined, [CARD.id], cli);
  assert.equal(started.status, 201);
  // Older CLIs read these, so they are still there.
  assert.match(started.body.claimToken, /^clm_/);
  assert.equal(started.body.claimUrl, `https://app.test/claim/${started.body.claimToken}`);
  // Until the bundle is whole the upload is nobody's.
  assert.equal(done!.status, 200);

  const record = t.records.get(uploadId)!;
  assert.deepEqual([record.senderId, record.ownerId], [owner, owner]);
  assert.ok(t.users.get(owner)!.uploads!.has(uploadId));
  assert.deepEqual(t.jobs, [
    { uploadId, bundleSha256: "a".repeat(64), sizeBytes: 100, tasks: [{ cardId: CARD.id, fingerprint: CARD.fingerprint }] },
  ]);
  assert.deepEqual(
    t.lines.filter((l) => l.event === "upload.claimed"),
    [{ event: "upload.claimed", uploadId, userId: owner }],
  );
  const waiting = await t.call("GET", `/v1/uploads/${uploadId}`, undefined, uploadToken);
  assert.deepEqual(waiting.body.verification, { status: "running", startedAt: "2026-12-15T12:00:00.000Z" });

  // It is on the account's list with nothing more to do.
  const listings = (await t.call("GET", "/v1/listings", undefined, sam)).body;
  assert.deepEqual(listings.map((l: any) => [l.ownerId, l.taskDefinitions.map((d: any) => d.id)]), [[owner, [CARD.id]]]);

  await t.verified(uploadId);
  assert.equal((await t.call("GET", `/v1/public/cards/${CARD.id}`)).body.card.verified, true);

  // The CLI's token only starts an upload. The rest still takes the upload's own token.
  assert.equal((await t.call("GET", `/v1/uploads/${uploadId}`, undefined, cli)).status, 404);
});

test("an upload is nobody's until it is whole", async () => {
  const t = world();
  const sam = await t.signUp(SAM);
  await t.give(sam);
  const cli = await signedInCli(t, sam);
  const started = await t.call(
    "POST",
    "/v1/uploads",
    { bundleSha256: "b".repeat(64), sizeBytes: 100, cliVersion: "0.4.0", manifest: { tasks: [{ id: CARD.id }] } },
    cli,
  );
  assert.equal(started.status, 201);
  const record = t.records.get(started.body.uploadId)!;
  assert.deepEqual([record.senderId, record.ownerId, record.status], [idOf(t, SAM), undefined, "uploading"]);
  assert.deepEqual(t.jobs, []);
});

test("uploading a task again from a signed-in CLI replaces the older upload of it", async () => {
  const t = world();
  const sam = await t.signUp(SAM);
  await t.give(sam);
  const cli = await signedInCli(t, sam);

  const first = await t.upload(undefined, [CARD.id], cli);
  t.pass(60_000);
  // Another account's upload of the same task replaces nothing of Sam's.
  const alexCli = await signedInCli(t, await t.signUp(ALEX));
  await t.upload(undefined, [CARD.id], alexCli);
  assert.deepEqual(t.retired, []);

  t.pass(60_000);
  const second = await t.upload(undefined, [CARD.id], cli);
  assert.deepEqual(t.retired, [first.uploadId]);
  assert.equal(t.records.get(first.uploadId)!.replacedBy, second.uploadId);
  assert.deepEqual(
    t.lines.filter((l) => l.event === "upload.replaced"),
    [{ event: "upload.replaced", uploadId: first.uploadId, replacedBy: second.uploadId }],
  );
  const listings = (await t.call("GET", "/v1/listings", undefined, sam)).body;
  assert.equal(listings.length, 1);
});

test("an upload with a token that doesn't work is refused before anything is kept", async () => {
  const t = world();
  const sam = await t.signUp(SAM);
  const cli = await signedInCli(t, sam);
  await t.call("POST", "/v1/cli/sign-out", undefined, cli);

  for (const token of [cli, "clt_made_up", "upt_made_up", sam]) {
    const { started } = await t.upload(undefined, [CARD.id], token);
    assert.deepEqual([started.status, started.body], [401, { error: "Sign in again." }]);
  }
  // A header that isn't a bearer token at all is refused too, not read as "not signed in".
  const odd = await t.app.handle({ method: "POST", path: "/v1/uploads", authorization: "Basic abc", body: "{}", ip: "203.0.113.7" });
  assert.equal(odd.status, 401);
  assert.equal(t.records.size, 0);
  assert.ok(!t.lines.some((l) => l.event === "upload.started"));
});

test("an upload with no token works as it always has, and is nobody's until claimed", async () => {
  const t = world();
  const sam = await t.signUp(SAM);
  await t.give(sam);

  const { started, done, uploadId } = await t.upload();
  assert.equal(started.status, 201);
  assert.deepEqual(Object.keys(started.body).sort(), ["claimToken", "claimUrl", "listingId", "partSizeBytes", "uploadId", "uploadToken"]);
  assert.deepEqual(done!.body, { status: "complete" });
  const record = t.records.get(uploadId)!;
  assert.ok(!("senderId" in record) && !("ownerId" in record));
  assert.deepEqual(t.jobs, []);
  assert.ok(!t.lines.some((l) => l.event === "upload.claimed"));

  // Its claim link still gives it to whoever opens it signed in.
  const attached = await t.call("POST", `/v1/claim/${started.body.claimToken}/attach`, undefined, sam);
  assert.equal(attached.status, 200);
  assert.equal(t.records.get(uploadId)!.ownerId, idOf(t, SAM));
  assert.equal(t.jobs.length, 1);
});

test("an upload for a request goes to the task's owner, whoever's CLI sent it", async () => {
  const t = world();
  const sam = await t.signUp(SAM);
  await t.give(sam);
  const { id } = await t.requested();
  const alexCli = await signedInCli(t, await t.signUp(ALEX));

  const { uploadId } = await t.upload(id, [CARD.id], alexCli);
  const record = t.records.get(uploadId)!;
  assert.deepEqual([record.senderId, record.ownerId], [idOf(t, ALEX), idOf(t, SAM)]);
  assert.equal(t.jobs[0].request!.cardId, CARD.id);
  assert.ok(!t.users.get(idOf(t, ALEX))!.uploads?.has(uploadId));

  // With no request, an upload of a task its sender doesn't hold is theirs, and fails its check.
  const stray = await t.upload(undefined, [OTHER_TASK], alexCli);
  assert.equal(t.records.get(stray.uploadId)!.ownerId, idOf(t, ALEX));
  assert.equal(t.records.get(stray.uploadId)!.verification!.status, "failed");
});

test("an upload stays nobody's when its sender's account is deleted before it is whole", async () => {
  const t = world();
  const sam = await t.signUp(SAM);
  const cli = await signedInCli(t, sam);
  const sha = "c".repeat(64);
  const started = await t.call("POST", "/v1/uploads", { bundleSha256: sha, sizeBytes: 100, cliVersion: "0.4.0", manifest: {} }, cli);
  const { uploadId, uploadToken } = started.body;
  await t.call("DELETE", "/v1/account", undefined, sam);

  t.parts.set(uploadId, [{ partNumber: 1, etag: '"e1"', sizeBytes: 100 }]);
  const finished = await t.call(
    "POST",
    `/v1/uploads/${uploadId}/complete`,
    { bundleSha256: sha, sizeBytes: 100, parts: [{ partNumber: 1, etag: "e1" }] },
    uploadToken,
  );
  assert.deepEqual(finished.body, { status: "complete" });
  assert.equal(t.records.get(uploadId)!.ownerId, undefined);
  assert.deepEqual(t.jobs, []);
});

test("starting sign-ins is limited for each network", async () => {
  const t = world();
  for (let i = 0; i < CLI_SIGN_IN_LIMIT.tries; i++) await begin(t);
  const refused = await t.call("POST", "/v1/cli/sign-ins");
  assert.deepEqual([refused.status, refused.body], [429, { error: "Too many tries. Wait a few minutes, then try again." }]);
  // Another network is not held back, and an hour later neither is this one.
  assert.equal((await t.call("POST", "/v1/cli/sign-ins", undefined, undefined, { ip: "198.51.100.9" })).status, 201);
  t.pass(CLI_SIGN_IN_LIMIT.windowMs);
  assert.equal((await t.call("POST", "/v1/cli/sign-ins")).status, 201);
});

test("the other /v1/cli paths don't exist", async () => {
  const t = world();
  const { code } = await begin(t);
  assert.equal((await t.call("GET", "/v1/cli/sign-ins")).status, 404);
  assert.equal((await t.call("GET", `/v1/cli/sign-ins/${code}`)).status, 404);
  assert.equal((await t.call("GET", `/v1/cli/sign-ins/${code}/token`)).status, 404);
  assert.equal((await t.call("POST", "/v1/cli/me")).status, 404);
  assert.equal((await t.call("POST", `/v1/cli/sign-ins/${code}/token`, "not json")).status, 400);
});

/** The real storage code, talking to a DynamoDB that only writes down what it was sent. */
function dynamo() {
  const sent: { call: string; body: any }[] = [];
  const state = { status: 200, reply: {} as object };
  const client = new DynamoDBClient({
    region: "us-west-2",
    credentials: { accessKeyId: "test", secretAccessKey: "test" },
    maxAttempts: 1,
    requestHandler: {
      async handle(request: { headers: Record<string, string>; body: Uint8Array }) {
        sent.push({
          call: request.headers["x-amz-target"].split(".")[1],
          body: JSON.parse(new TextDecoder().decode(request.body)),
        });
        const body = Readable.from([Buffer.from(JSON.stringify(state.reply))]);
        return {
          response: { statusCode: state.status, headers: { "content-type": "application/x-amz-json-1.0" }, body },
        };
      },
    } as never,
  });
  const refuse = () => {
    state.status = 400;
    state.reply = { __type: "com.amazonaws.dynamodb.v20120810#ConditionalCheckFailedException" };
  };
  const answer = (reply: object) => {
    state.status = 200;
    state.reply = reply;
  };
  return { storage: accountStorage({ table: "records", dynamo: client }), sent, refuse, answer };
}

const NOON = new Date("2026-12-15T12:00:00Z");
const NOON_S = String(NOON.getTime() / 1000);

test("in DynamoDB, a sign-in expires on its own, is approved by one account and gives one token", async () => {
  const t = dynamo();
  await t.storage.saveCliSignIn("code-hash", "secret-hash", new Date(NOON.getTime() + CLI_SIGN_IN_TTL_MS));
  assert.equal(t.sent[0].call, "PutItem");
  assert.deepEqual(t.sent[0].body.Item, {
    id: { S: "clisignin#code-hash" },
    secretHash: { S: "secret-hash" },
    expiresAt: { N: String(NOON.getTime() / 1000 + 600) },
  });

  // DynamoDB clears an expired item late, so the time is checked on every read too.
  const item = { id: { S: "clisignin#code-hash" }, secretHash: { S: "secret-hash" }, userId: { S: "usr_1" } };
  t.answer({ Item: { ...item, expiresAt: { N: String(NOON.getTime() / 1000 + 1) } } });
  assert.deepEqual(await t.storage.getCliSignIn("code-hash", NOON), { secretHash: "secret-hash", userId: "usr_1", used: undefined });
  t.answer({ Item: { ...item, expiresAt: { N: NOON_S } } });
  assert.equal(await t.storage.getCliSignIn("code-hash", NOON), null);
  t.answer({});
  assert.equal(await t.storage.getCliSignIn("code-hash", NOON), null);

  assert.equal(await t.storage.approveCliSignIn("code-hash", "usr_1", NOON), true);
  const approve = t.sent.at(-1)!.body;
  assert.equal(approve.Key.id.S, "clisignin#code-hash");
  assert.equal(approve.UpdateExpression, "SET userId = :user");
  assert.equal(
    approve.ConditionExpression,
    "attribute_exists(id) AND expiresAt > :now AND (attribute_not_exists(userId) OR userId = :user)",
  );
  assert.deepEqual(approve.ExpressionAttributeValues, { ":user": { S: "usr_1" }, ":now": { N: NOON_S } });
  t.refuse();
  assert.equal(await t.storage.approveCliSignIn("code-hash", "usr_2", NOON), false);

  t.answer({ Attributes: { userId: { S: "usr_1" } } });
  assert.equal(await t.storage.takeCliSignIn("code-hash", NOON), "usr_1");
  const take = t.sent.at(-1)!.body;
  assert.equal(take.UpdateExpression, "SET used = :yes");
  assert.equal(take.ConditionExpression, "attribute_exists(userId) AND attribute_not_exists(used) AND expiresAt > :now");
  t.refuse();
  assert.equal(await t.storage.takeCliSignIn("code-hash", NOON), null);
});

test("in DynamoDB, a CLI's token is kept apart from web sessions, and signing out ends it", async () => {
  const t = dynamo();
  const expiresAt = new Date(NOON.getTime() + CLI_TOKEN_TTL_MS);
  await t.storage.saveCliToken("token-hash", { userId: "usr_1", version: 2, expiresAt });
  assert.deepEqual(t.sent[0].body.Item, {
    id: { S: "clitoken#token-hash" },
    userId: { S: "usr_1" },
    version: { N: "2" },
    expiresAt: { N: String(NOON.getTime() / 1000 + 90 * 24 * 60 * 60) },
  });

  t.answer({ Item: t.sent[0].body.Item });
  assert.deepEqual(await t.storage.getCliToken("token-hash"), { userId: "usr_1", version: 2, expiresAt });
  assert.equal(t.sent.at(-1)!.body.Key.id.S, "clitoken#token-hash");
  // The same hash as a web session is looked for somewhere else.
  await t.storage.getSession("token-hash");
  assert.equal(t.sent.at(-1)!.body.Key.id.S, "session#token-hash");

  // The server can't delete, so the token is ended and DynamoDB clears it away.
  await t.storage.endCliToken("token-hash", NOON);
  const end = t.sent.at(-1)!.body;
  assert.deepEqual([end.Key.id.S, end.UpdateExpression, end.ConditionExpression], ["clitoken#token-hash", "SET expiresAt = :now", "attribute_exists(id)"]);
  assert.deepEqual(end.ExpressionAttributeValues, { ":now": { N: NOON_S } });
  // A token nobody has is nothing to end.
  t.refuse();
  await t.storage.endCliToken("made-up", NOON);
});
