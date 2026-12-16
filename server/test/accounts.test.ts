import assert from "node:assert/strict";
import { test } from "node:test";
import { POLICY_VERSIONS } from "../../web/src/legal/policies.ts";
import { Readable } from "node:stream";
import { DynamoDBClient } from "@aws-sdk/client-dynamodb";
import {
  createAccountApi,
  EMAIL_LIMIT,
  GOOGLE_TRIP_TTL_MS,
  NETWORK_LIMIT,
  SESSION_TTL_MS,
  USERNAME_CHECK_LIMIT,
  type UserRecord,
} from "../src/accounts.ts";
import { accountStorage } from "../src/accountStorage.ts";
import { createGoogle } from "../src/google.ts";
import { hash } from "../src/http.ts";
import { checkPassword, hashPassword } from "../src/passwords.ts";
import type { UploadRecord } from "../src/uploads.ts";
import { memory } from "./fake-accounts.ts";

const PASSWORD = ["correct", "horse", "battery"].join(" ");
const AGREED = {
  usageAgreementVersion: POLICY_VERSIONS.usageAgreement,
  privacyPolicyVersion: POLICY_VERSIONS.privacyPolicy,
  sellerLicensingVersion: POLICY_VERSIONS.sellerLicensing,
};

/** A username that follows the rules, made from the email so each test account gets its own. */
const usernameFor = (email: string) =>
  email
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 20) || "someone";

function setup(options: { google?: boolean } = {}) {
  const store = memory();
  const clock = { now: new Date("2026-12-10T12:00:00Z") };
  const lines: Record<string, unknown>[] = [];
  /** What the pretend Google says about whoever signs in. */
  const claims: Record<string, unknown> = { sub: "g-1", email: "sam@gmail.com", email_verified: true };
  const sentToGoogle: URLSearchParams[] = [];
  let nonce = "";
  const google = createGoogle({
    clientId: "client-1",
    clientSecret: async () => "made-up",
    redirectUri: "https://app.test/auth/google/callback",
    now: () => clock.now,
    fetch: async (_url, init) => {
      sentToGoogle.push(init!.body as URLSearchParams);
      const payload = {
        iss: "https://accounts.google.com",
        aud: "client-1",
        exp: clock.now.getTime() / 1000 + 60,
        nonce,
        ...claims,
      };
      return Response.json({ id_token: `h.${Buffer.from(JSON.stringify(payload)).toString("base64url")}.s` });
    },
  });
  const retired: Array<[string, string]> = [];
  const api = createAccountApi({
    storage: store.storage,
    retireUpload: async (upload, by) => void retired.push([upload.id, by]),
    google: options.google === false ? null : google,
    now: () => clock.now,
    log: (line) => lines.push(line),
    passwordCost: 4,
  });
  const call = (method: string, path: string, body?: unknown, token?: string, ip = "203.0.113.7") =>
    api({
      method,
      path,
      body: body === undefined ? undefined : JSON.stringify(body),
      authorization: token ? `Bearer ${token}` : undefined,
      ip,
    }) as Promise<{ status: number; body: any }>;
  const register = (email = "sam@gmail.com", password: unknown = PASSWORD, username: unknown = usernameFor(email)) =>
    call("POST", "/v1/auth/register", { username, email, password });
  const login = (email = "sam@gmail.com", password = PASSWORD, ip?: string) =>
    call("POST", "/v1/auth/login", { email, password }, undefined, ip);
  const me = (token: string) => call("GET", "/v1/auth/me", undefined, token);
  async function leave() {
    const { body } = await call("POST", "/v1/auth/google/url");
    const url = new URL(body.url);
    nonce = url.searchParams.get("nonce")!;
    return { url, state: url.searchParams.get("state")! };
  }
  async function withGoogle() {
    const { state } = await leave();
    return call("POST", "/v1/auth/google", { code: "abc", state });
  }
  function upload(n: number, tasks?: string[]): string {
    const token = `clm_${"x".repeat(20)}${n}`;
    store.uploads.set(`upl_${n}`, {
      id: `upl_${n}`,
      listingId: `lst_${n}`,
      claimTokenHash: hash(token),
      createdAt: clock.now.toISOString(),
      summary: {
        sessionCount: 4,
        agents: ["codex"],
        projects: [
          {
            id: "p1",
            name: "widgets",
            remote: "github.com/acme/widgets",
            onGitHub: true,
            sessionCount: 3,
            tokenCount: 70,
          },
          { id: "p2", name: "notes", remote: null, onGitHub: false, sessionCount: 1, tokenCount: 5 },
        ],
        ...(tasks && { tasks: tasks.map((id) => ({ id, commitCount: 1, pullRequestCount: null, history: true })) }),
      },
    } as UploadRecord);
    return token;
  }
  return {
    ...store,
    clock,
    lines,
    claims,
    sentToGoogle,
    retired,
    call,
    register,
    login,
    me,
    leave,
    withGoogle,
    upload,
  };
}

test("a password can be checked but not read back", async () => {
  const stored = await hashPassword(PASSWORD, 4);
  assert.doesNotMatch(stored, /horse/);
  assert.notEqual(stored, await hashPassword(PASSWORD, 4));
  assert.equal(await checkPassword(PASSWORD, stored), true);
  assert.equal(await checkPassword(`${PASSWORD}!`, stored), false);
  // "é" typed as one character or as two is the same password.
  assert.equal(await checkPassword("café-au-lait", await hashPassword("café-au-lait", 4)), true);
});

test("passwords use the full cost unless a test says otherwise", async () => {
  assert.match(await hashPassword(PASSWORD), /^scrypt\$17\$/);
});

test("signs up, signs out and signs back in", async () => {
  const t = setup();
  const { status, body } = await t.register(" Sam@Gmail.com ");
  assert.equal(status, 200);
  assert.deepEqual(body.user, {
    id: body.user.id,
    profileId: body.user.profileId,
    email: "sam@gmail.com",
    name: "sam-gmail-com",
    username: "sam-gmail-com",
    createdAt: "2026-12-10T12:00:00.000Z",
    policiesAccepted: null,
    tutorialCompletedAt: null,
    quoteRequestedAt: null,
    emailConfirmed: false,
    deletionRequestedAt: null,
  });
  assert.deepEqual((await t.me(body.accessToken)).body, body.user);

  assert.equal((await t.call("POST", "/v1/auth/logout", undefined, body.accessToken)).status, 200);
  assert.equal((await t.me(body.accessToken)).status, 401);

  const again = await t.login("SAM@gmail.com");
  assert.equal(again.status, 200);
  assert.equal(again.body.user.id, body.user.id);
});

test("every account has a public profile id, and one from before profiles gets its own once", async () => {
  const t = setup();
  const { body } = await t.register();
  assert.match(body.user.profileId, /^prf_[\w-]{22}$/);
  assert.ok(!body.user.profileId.includes(body.user.id.slice(4)));

  const user = t.users.get(body.user.id)!;
  t.users.set(user.id, { ...user, profileId: undefined });
  const given = (await t.me(body.accessToken)).body.profileId;
  assert.match(given, /^prf_/);
  assert.notEqual(given, body.user.profileId);
  assert.equal((await t.me(body.accessToken)).body.profileId, given);
  assert.equal((await t.login()).body.user.profileId, given);

  // Signing in is enough to get one, too.
  t.users.set(user.id, { ...user, profileId: undefined });
  assert.match((await t.login()).body.user.profileId, /^prf_/);
});

test("keeps no password or token where the table could show it, and logs no email", async () => {
  const t = setup();
  const { body } = await t.register();
  const kept = JSON.stringify([[...t.users], [...t.sessions]]);
  assert.ok(!kept.includes(PASSWORD) && !kept.includes(body.accessToken));
  assert.doesNotMatch(JSON.stringify(t.lines), /sam@|battery/);
});

test("refuses bad emails, bad passwords and a second account for one email", async () => {
  const t = setup();
  for (const email of ["", "sam", "sam@x", "a b@x.com", `${"a".repeat(250)}@x.com`]) {
    assert.equal((await t.register(email)).status, 400, email);
  }
  assert.equal((await t.register("a@x.com", "seven77")).status, 400);
  assert.equal((await t.register("a@x.com", "x".repeat(257))).status, 400);
  assert.equal((await t.register("a@x.com", 12345678)).status, 400);
  assert.equal((await t.register()).status, 200);
  assert.equal((await t.register("SAM@gmail.com")).status, 409);
});

test("a wrong password and an unknown email get the same answer", async () => {
  const t = setup();
  await t.register();
  const wrong = await t.login("sam@gmail.com", "not the password");
  assert.equal(wrong.status, 401);
  assert.deepEqual(await t.login("nobody@x.com"), wrong);
});

test("stops guessing from one network, and at one email from many", async () => {
  const t = setup();
  await t.register("a@x.com");
  for (let i = 1; i < NETWORK_LIMIT.tries; i++) assert.equal((await t.login("a@x.com", "wrong")).status, 401);
  // Even the right password has to wait.
  assert.equal((await t.login("a@x.com")).status, 429);
  assert.equal((await t.login("a@x.com", PASSWORD, "198.51.100.1")).status, 200);
  for (let i = 0; i < EMAIL_LIMIT.tries; i++) await t.login("a@x.com", "wrong", `198.51.100.${i + 2}`);
  assert.equal((await t.login("a@x.com", PASSWORD, "192.0.2.1")).status, 429);
  t.clock.now = new Date(t.clock.now.getTime() + EMAIL_LIMIT.windowMs);
  assert.equal((await t.login("a@x.com")).status, 200);
});

test("a blocked network can't use up someone's email limit", async () => {
  const t = setup();
  await t.register("a@x.com");
  for (let i = 0; i < NETWORK_LIMIT.tries + EMAIL_LIMIT.tries; i++) await t.login("a@x.com", "wrong");
  assert.equal((await t.login("a@x.com", PASSWORD, "198.51.100.1")).status, 200);
});

test("a session ends after 30 days", async () => {
  const t = setup();
  const { body } = await t.register();
  t.clock.now = new Date(t.clock.now.getTime() + SESSION_TTL_MS - 1000);
  assert.equal((await t.me(body.accessToken)).status, 200);
  t.clock.now = new Date(t.clock.now.getTime() + 1000);
  assert.equal((await t.me(body.accessToken)).status, 401);
  assert.equal((await t.me("ses_made-up")).status, 401);
});

test("signs in with Google, making the account once", async () => {
  const t = setup();
  const { url } = await t.leave();
  assert.equal(url.origin, "https://accounts.google.com");
  assert.equal(url.searchParams.get("scope"), "openid email");
  assert.equal(url.searchParams.get("redirect_uri"), "https://app.test/auth/google/callback");

  const first = await t.withGoogle();
  assert.equal(first.status, 200);
  assert.equal(first.body.user.email, "sam@gmail.com");
  // Google gets the value behind the challenge it was shown, which never went through the browser.
  assert.ok(t.sentToGoogle[0].get("code_verifier"));

  t.claims.email = "renamed@gmail.com";
  assert.equal((await t.withGoogle()).body.user.id, first.body.user.id);
  assert.equal(t.users.size, 1);

  const byPassword = await t.login();
  assert.equal(byPassword.status, 401);
  assert.match(byPassword.body.error, /Google/);
});

test("a trip to Google works once, for ten minutes, and only with its own state", async () => {
  const t = setup();
  const back = (state: string) => t.call("POST", "/v1/auth/google", { code: "abc", state });
  const { state } = await t.leave();
  assert.equal((await back(state)).status, 200);
  assert.equal((await back(state)).status, 400);
  assert.equal((await back("st_made-up")).status, 400);
  const late = await t.leave();
  t.clock.now = new Date(t.clock.now.getTime() + GOOGLE_TRIP_TTL_MS);
  assert.equal((await back(late.state)).status, 400);
});

test("refuses an identity that isn't for this app, this trip or a verified address", async () => {
  const t = setup();
  const bad = [
    { aud: "client-2" },
    { iss: "https://accounts.example.com" },
    { nonce: "other" },
    { exp: 1 },
    { sub: undefined },
    { email_verified: false },
  ];
  for (const over of bad) {
    const before = { ...t.claims };
    Object.assign(t.claims, over);
    assert.equal((await t.withGoogle()).status, 400, JSON.stringify(over));
    for (const key of Object.keys(over)) delete t.claims[key];
    Object.assign(t.claims, before);
  }
  assert.equal(t.users.size, 0);
});

test("the owner of a Gmail address takes over an account someone made with it", async () => {
  const t = setup();
  const squatter = await t.register();
  const owner = await t.withGoogle();
  assert.equal(owner.status, 200);
  assert.equal(owner.body.user.id, squatter.body.user.id);
  assert.equal((await t.me(squatter.body.accessToken)).status, 401);
  assert.equal((await t.login()).status, 401);
  assert.equal((await t.me(owner.body.accessToken)).status, 200);
});

test("Google can't take over an account at an address it doesn't run", async () => {
  const t = setup();
  const { body } = await t.register("sam@x.com");
  t.claims.email = "sam@x.com";
  assert.equal((await t.withGoogle()).status, 409);
  assert.equal((await t.me(body.accessToken)).status, 200);
  // Google runs the mail of a Workspace domain, and says so.
  t.claims.hd = "x.com";
  assert.equal((await t.withGoogle()).status, 200);
});

test("says so when Google isn't set up", async () => {
  const t = setup({ google: false });
  assert.equal((await t.call("POST", "/v1/auth/google/url")).status, 503);
});

test("keeps the tutorial and agreements, and asks again when an agreement changes", async () => {
  const t = setup();
  const { body } = await t.register();
  const accept = (over = {}) => t.call("POST", "/v1/account/policies/accept", { ...AGREED, ...over }, body.accessToken);
  const tutorial = () => t.call("POST", "/v1/account/tutorial/complete", undefined, body.accessToken);

  const first = (await tutorial()).body.tutorialCompletedAt;
  t.clock.now = new Date(t.clock.now.getTime() + 60_000);
  assert.equal((await tutorial()).body.tutorialCompletedAt, first);

  // Nothing asks whether they have the right to share the work: the terms of use cover it.
  assert.equal((await accept({ sellerLicensingVersion: "2020-01-01" })).status, 409);
  const accepted = (await accept({ ownershipAttestation: true })).body.policiesAccepted;
  assert.equal(accepted.acceptedAt, t.clock.now.toISOString());
  assert.ok(!("ownershipAttestation" in accepted));

  const user = t.users.get(body.user.id)!;
  t.users.set(user.id, {
    ...user,
    policiesAccepted: { ...user.policiesAccepted!, privacyPolicyVersion: "2020-01-01" },
  });
  assert.equal((await t.me(body.accessToken)).body.policiesAccepted, null);
});

test("a claim link shows the upload, then ties it to one account", async () => {
  const t = setup();
  const link = `/v1/claim/${t.upload(1)}`;
  const seen = await t.call("GET", link);
  assert.equal(seen.body.status, "unclaimed");
  assert.equal(seen.body.sessionCount, 4);
  assert.equal(seen.body.tokenCount, 70); // only the project with a GitHub repo
  assert.equal((await t.call("POST", `${link}/attach`)).status, 401);

  const sam = (await t.register()).body.accessToken;
  const kim = (await t.register("kim@x.com")).body.accessToken;
  const mine = await t.call("POST", `${link}/attach`, undefined, sam);
  assert.equal(mine.body.status, "pending_repos");
  assert.equal((await t.call("POST", `${link}/attach`, undefined, sam)).status, 200);
  assert.equal((await t.call("POST", `${link}/attach`, undefined, kim)).status, 409);

  const old = await t.call("GET", link);
  assert.equal(old.body.projects.length, 2);
  assert.doesNotMatch(JSON.stringify(old.body), /widgets|acme|usr_/);

  assert.equal((await t.call("GET", "/v1/listings", undefined, sam)).body.length, 1);
  assert.deepEqual((await t.call("GET", "/v1/listings", undefined, kim)).body, []);
  assert.equal((await t.call("GET", "/v1/listings/lst_1", undefined, sam)).body.id, "lst_1");
  assert.equal((await t.call("GET", "/v1/listings/lst_1", undefined, kim)).status, 404);
  assert.equal((await t.call("GET", "/v1/claim/clm_made-up")).status, 404);
});

test("everything about an account needs its session", async () => {
  const t = setup();
  for (const [method, path] of [
    ["GET", "/v1/auth/me"],
    ["GET", "/v1/listings"],
    ["GET", "/v1/listings/lst_1"],
    ["POST", "/v1/account/tutorial/complete"],
    ["POST", "/v1/account/policies/accept"],
  ]) {
    assert.equal((await t.call(method, path, method === "POST" ? AGREED : undefined)).status, 401, path);
  }
});

test("a username is 3 to 20 lowercase letters, digits and hyphens, and ignores case", async () => {
  const t = setup();
  let n = 0;
  const withName = (username: unknown) => t.register(`u${n++}@x.com`, PASSWORD, username);
  for (const username of ["ab", "x".repeat(21), "-sam", "sam lee", "sam_lee", "sam.lee", "sám", "", 7, null]) {
    assert.equal((await withName(username)).status, 400, String(username));
  }
  // The name an account used to sign up with doesn't stand in for one.
  const none = await t.call("POST", "/v1/auth/register", { name: "Sam Lee", email: "none@x.com", password: PASSWORD });
  assert.equal(none.status, 400);
  for (const username of ["sam", "9-lives", "a".repeat(20), "sam-lee-2"]) {
    assert.equal((await withName(username)).body.user.username, username);
  }
  // Kept and compared in lowercase, so "Kim" and "kim" are one name.
  assert.equal((await withName(" Kim ")).body.user.username, "kim");
  const taken = await withName("KIM");
  assert.equal(taken.status, 409);
  assert.equal(taken.body.error, "That username is taken.");
  assert.equal(t.users.size, 5);
});

test("says whether a username is free, to anyone", async () => {
  const t = setup();
  const free = async (username: string, ip?: string) =>
    (await t.call("GET", `/v1/usernames/${encodeURIComponent(username)}`, undefined, undefined, ip)).body.available;
  assert.equal(await free("sam"), true);
  await t.register("sam@x.com", PASSWORD, "sam");
  assert.equal(await free("sam"), false);
  assert.equal(await free("SAM"), false);
  assert.equal(await free("kim"), true);
  // One nobody could have is never free.
  for (const username of ["ab", "-sam", "sam lee", "x".repeat(21), "%E0%A4%A"])
    assert.equal(await free(username), false);

  for (let i = 0; i < USERNAME_CHECK_LIMIT.tries; i++) await free("kim", "198.51.100.9");
  assert.equal((await t.call("GET", "/v1/usernames/kim", undefined, undefined, "198.51.100.9")).status, 429);
  // Asking doesn't use up anyone's tries at signing in.
  assert.equal((await t.login("sam@x.com", PASSWORD, "198.51.100.9")).status, 200);
});

test("two sign-ups can't both get one username", async () => {
  const t = setup();
  // Both pass the first look. The write decides.
  t.storage.findByUsername = async () => null;
  assert.equal((await t.register("sam@x.com", PASSWORD, "sam")).status, 200);
  const second = await t.register("kim@x.com", PASSWORD, "sam");
  assert.equal(second.status, 409);
  assert.equal(second.body.error, "That username is taken.");
  assert.equal(t.users.size, 1);
});

test("an account with no username picks one, once", async () => {
  const t = setup();
  await t.register("kim@x.com", PASSWORD, "kim");
  // Google gives no username.
  const { body } = await t.withGoogle();
  assert.equal(body.user.username, null);
  const choose = (username: unknown, token = body.accessToken) =>
    t.call("POST", "/v1/account/username", { username }, token);

  assert.equal((await choose("sam", "ses_wrong")).status, 401);
  assert.equal((await choose("s")).status, 400);
  assert.equal((await choose("Kim")).status, 409);
  const chosen = await choose(" Sam ");
  assert.equal(chosen.status, 200);
  assert.equal(chosen.body.username, "sam");
  assert.equal((await t.me(body.accessToken)).body.username, "sam");
  // It can't be changed afterward.
  const again = await choose("sammy");
  assert.equal(again.status, 409);
  assert.equal((await t.me(body.accessToken)).body.username, "sam");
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
  /** Makes the next transaction fail the way DynamoDB says a write's own condition refused it. */
  const refuse = (...codes: string[]) => {
    state.status = 400;
    state.reply = {
      __type: "com.amazonaws.dynamodb.v20120810#TransactionCanceledException",
      CancellationReasons: codes.map((Code) => ({ Code })),
    };
  };
  return { storage: accountStorage({ table: "records", dynamo: client }), sent, state, refuse };
}

const SAM: UserRecord = {
  id: "usr_1",
  profileId: "prf_1",
  email: "sam@x.com",
  name: "sam",
  username: "sam",
  createdAt: "2026-12-14T12:00:00.000Z",
  sessionVersion: 1,
};

test("in DynamoDB, an account and its username are written in one step", async () => {
  const t = dynamo();
  assert.equal(await t.storage.createUser(SAM), "created");
  assert.equal(t.sent.length, 1);
  assert.equal(t.sent[0].call, "TransactWriteItems");
  const items = t.sent[0].body.TransactItems.map((item: any) => item.Put);
  assert.deepEqual(
    items.map((put: any) => put.Item.id.S),
    ["username#sam", "usr_1", "email#sam@x.com", "profile#prf_1"],
  );
  // Each write only goes through if nothing is there yet. A deleted account's emptied pointers count as nothing.
  assert.deepEqual(
    items.map((put: any) => put.ConditionExpression),
    ["attribute_not_exists(userId)", "attribute_not_exists(id)", "attribute_not_exists(userId)", "attribute_not_exists(userId)"],
  );
  assert.equal(items[0].Item.userId.S, "usr_1");
});

test("in DynamoDB, tells a taken username from an email that already has an account", async () => {
  const t = dynamo();
  t.refuse("ConditionalCheckFailed", "None", "None", "None");
  assert.equal(await t.storage.createUser(SAM), "username-taken");
  t.refuse("None", "None", "ConditionalCheckFailed", "None");
  assert.equal(await t.storage.createUser(SAM), "account-exists");
  // An account made with Google has no username, so its first write is the account itself.
  t.refuse("ConditionalCheckFailed", "None", "None", "None");
  assert.equal(await t.storage.createUser({ ...SAM, username: undefined, googleSub: "g-1" }), "account-exists");
  // Anything else is a fault, not an answer.
  t.refuse("None", "TransactionConflict", "None", "None");
  await assert.rejects(t.storage.createUser(SAM), { name: "TransactionCanceledException" });
});

test("in DynamoDB, a username is set only on an account with none, and only if it is free", async () => {
  const t = dynamo();
  t.state.reply = { Item: { id: { S: "usr_1" }, email: { S: "sam@x.com" }, username: { S: "sam" } } };
  assert.equal((await t.storage.setUsername("usr_1", "sam"))!.username, "sam");
  const [account, pointer] = t.sent[0].body.TransactItems;
  assert.equal(account.Update.ConditionExpression, "attribute_exists(id) AND attribute_not_exists(username)");
  assert.equal(pointer.Put.Item.id.S, "username#sam");
  assert.equal(pointer.Put.ConditionExpression, "attribute_not_exists(userId)");
  t.refuse("None", "ConditionalCheckFailed");
  assert.equal(await t.storage.setUsername("usr_1", "sam"), null);
});

test("uploading a task definition again replaces the older upload of it", async () => {
  const t = setup();
  const sam = (await t.register()).body.accessToken;
  const attach = (token: string) => t.call("POST", `/v1/claim/${token}/attach`, undefined, sam);
  const held = async () =>
    Object.fromEntries(
      (await t.call("GET", "/v1/listings", undefined, sam)).body.map(
        (l: { id: string; taskDefinitions: { id: string }[] }) => [l.id, l.taskDefinitions.map((d) => d.id)],
      ),
    );

  await attach(t.upload(1, ["tc_a", "tc_b"]));
  t.clock.now = new Date("2026-12-11T12:00:00Z");
  const second = await attach(t.upload(2, ["tc_a"]));
  assert.deepEqual(
    second.body.taskDefinitions.map((d: { id: string }) => d.id),
    ["tc_a"],
  );
  assert.deepEqual(await held(), { lst_1: ["tc_b"], lst_2: ["tc_a"] });
  assert.deepEqual(t.retired, []);

  // Once a newer upload holds the rest, the first one goes.
  t.clock.now = new Date("2026-12-12T12:00:00Z");
  await attach(t.upload(3, ["tc_b"]));
  assert.deepEqual(t.retired, [["upl_1", "upl_3"]]);
  assert.deepEqual(await held(), { lst_2: ["tc_a"], lst_3: ["tc_b"] });
  assert.equal((await t.call("GET", "/v1/listings/lst_1", undefined, sam)).status, 404);

  // An older link opened late doesn't take the place of what came after it.
  t.clock.now = new Date("2026-12-09T12:00:00Z");
  await attach(t.upload(4, ["tc_a"]));
  assert.deepEqual(t.retired.at(-1), ["upl_4", "upl_2"]);
  assert.deepEqual(await held(), { lst_2: ["tc_a"], lst_3: ["tc_b"] });
});

test("in DynamoDB, a deleted account is emptied at once, reads as gone, and frees its email and username", async () => {
  const t = dynamo();
  await t.storage.deleteUser(SAM, new Date("2026-12-15T12:00:00Z"));
  const items = t.sent[0].body.TransactItems.map((item: any) => item.Put.Item);
  assert.deepEqual(
    items.map((item: any) => item.id.S),
    ["usr_1", "email#sam@x.com", "username#sam", "profile#prf_1"],
  );
  // Nothing but the id and the moment DynamoDB may clear it away.
  for (const item of items) assert.deepEqual(Object.keys(item).sort(), ["expiresAt", "id"]);

  t.state.reply = { Item: items[0] };
  assert.equal(await t.storage.getUser("usr_1"), null);
  assert.equal(await t.storage.findByEmail("sam@x.com"), null);
});

test("in DynamoDB, an email link works once and before it expires, and the founder's lists are sets of ids", async () => {
  const t = dynamo();
  t.state.reply = { Attributes: { userId: { S: "usr_1" } } };
  assert.equal(await t.storage.takeEmailConfirmation("abc", new Date("2026-12-15T12:00:00Z")), "usr_1");
  assert.equal(t.sent[0].body.Key.id.S, "emailconfirm#abc");
  assert.equal(
    t.sent[0].body.ConditionExpression,
    "attribute_exists(id) AND attribute_not_exists(used) AND expiresAt > :now",
  );

  await t.storage.queueAdd("paid", "rq_1");
  assert.deepEqual([t.sent[1].body.Key.id.S, t.sent[1].body.UpdateExpression], ["queue#paid", "ADD ids :id"]);
  assert.deepEqual(t.sent[1].body.ExpressionAttributeValues[":id"], { SS: ["rq_1"] });
  await t.storage.queueRemove("paid", "rq_1");
  assert.equal(t.sent[2].body.UpdateExpression, "DELETE ids :id");
  t.state.reply = { Item: { id: { S: "queue#paid" }, ids: { SS: ["rq_2", "rq_1"] } } };
  assert.deepEqual(await t.storage.queueList("paid"), ["rq_1", "rq_2"]);
});
