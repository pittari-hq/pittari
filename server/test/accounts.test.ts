import assert from "node:assert/strict";
import { test } from "node:test";
import { POLICY_VERSIONS } from "../../web/src/legal/policies.ts";
import {
  type AccountStorage,
  createAccountApi,
  EMAIL_LIMIT,
  GOOGLE_TRIP_TTL_MS,
  NETWORK_LIMIT,
  SESSION_TTL_MS,
  type Session,
  type UserRecord,
} from "../src/accounts.ts";
import { createGoogle, type GoogleTrip } from "../src/google.ts";
import { hash } from "../src/http.ts";
import { checkPassword, hashPassword } from "../src/passwords.ts";
import type { UploadRecord } from "../src/uploads.ts";

const PASSWORD = ["correct", "horse", "battery"].join(" ");
const AGREED = {
  usageAgreementVersion: POLICY_VERSIONS.usageAgreement,
  privacyPolicyVersion: POLICY_VERSIONS.privacyPolicy,
  sellerLicensingVersion: POLICY_VERSIONS.sellerLicensing,
  ownershipAttestation: true,
};

/** The DynamoDB table in memory. */
function memory() {
  const users = new Map<string, UserRecord>();
  const sessions = new Map<string, Session>();
  const trips = new Map<string, GoogleTrip & { expiresAt: Date }>();
  const uploads = new Map<string, UploadRecord>();
  const tries = new Map<string, number>();
  const find = (match: (u: UserRecord) => boolean) => [...users.values()].find(match) ?? null;
  const change = (id: string, over: Partial<UserRecord>) => {
    const next = { ...users.get(id)!, ...over };
    users.set(id, next);
    return next;
  };
  const storage: AccountStorage = {
    async allow(key, limit, now) {
      const id = `${Math.floor(now.getTime() / limit.windowMs)} ${key}`;
      tries.set(id, (tries.get(id) ?? 0) + 1);
      return tries.get(id)! <= limit.tries;
    },
    async createUser(user) {
      if (find((u) => u.email === user.email || (!!user.googleSub && u.googleSub === user.googleSub))) return false;
      users.set(user.id, user);
      return true;
    },
    getUser: async (id) => users.get(id) ?? null,
    findByEmail: async (email) => find((u) => u.email === email),
    findByGoogle: async (sub) => find((u) => u.googleSub === sub),
    switchToGoogle: async (u, sub) =>
      change(u.id, { googleSub: sub, passwordHash: undefined, sessionVersion: u.sessionVersion + 1 }),
    completeTutorial: async (id, at) =>
      change(id, { tutorialCompletedAt: users.get(id)!.tutorialCompletedAt ?? at.toISOString() }),
    acceptPolicies: async (id, policiesAccepted) => change(id, { policiesAccepted }),
    saveSession: async (key, session) => void sessions.set(key, session),
    getSession: async (key) => sessions.get(key) ?? null,
    async endSession(key, now) {
      const session = sessions.get(key);
      if (session) sessions.set(key, { ...session, expiresAt: now });
    },
    saveGoogleTrip: async (key, trip, expiresAt) => void trips.set(key, { ...trip, expiresAt }),
    async takeGoogleTrip(key, now) {
      const trip = trips.get(key);
      trips.delete(key);
      return trip && trip.expiresAt > now ? trip : null;
    },
    findClaim: async (key) => [...uploads.values()].find((u) => u.claimTokenHash === key) ?? null,
    getUploads: async (ids) => ids.map((id) => uploads.get(id)!),
    async claim(uploadId, userId) {
      const upload = uploads.get(uploadId)!;
      if (upload.ownerId && upload.ownerId !== userId) return false;
      uploads.set(uploadId, { ...upload, ownerId: userId });
      change(userId, { uploads: new Set([...(users.get(userId)!.uploads ?? []), uploadId]) });
      return true;
    },
  };
  return { storage, users, sessions, uploads };
}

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
  const api = createAccountApi({
    storage: store.storage,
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
  const register = (email = "sam@gmail.com", password: unknown = PASSWORD) =>
    call("POST", "/v1/auth/register", { name: "", email, password });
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
  function upload(n: number): string {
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
          { id: "p1", name: "widgets", remote: "github.com/acme/widgets", onGitHub: true, sessionCount: 3, tokenCount: 70 },
          { id: "p2", name: "notes", remote: null, onGitHub: false, sessionCount: 1, tokenCount: 5 },
        ],
      },
    } as UploadRecord);
    return token;
  }
  return { ...store, clock, lines, claims, sentToGoogle, call, register, login, me, leave, withGoogle, upload };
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
    email: "sam@gmail.com",
    name: "sam",
    createdAt: "2026-12-10T12:00:00.000Z",
    policiesAccepted: null,
    tutorialCompletedAt: null,
    quoteRequestedAt: null,
  });
  assert.deepEqual((await t.me(body.accessToken)).body, body.user);

  assert.equal((await t.call("POST", "/v1/auth/logout", undefined, body.accessToken)).status, 200);
  assert.equal((await t.me(body.accessToken)).status, 401);

  const again = await t.login("SAM@gmail.com");
  assert.equal(again.status, 200);
  assert.equal(again.body.user.id, body.user.id);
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

  assert.equal((await accept({ ownershipAttestation: false })).status, 400);
  assert.equal((await accept({ sellerLicensingVersion: "2020-01-01" })).status, 409);
  assert.equal((await accept()).body.policiesAccepted.acceptedAt, t.clock.now.toISOString());

  const user = t.users.get(body.user.id)!;
  t.users.set(user.id, { ...user, policiesAccepted: { ...user.policiesAccepted!, privacyPolicyVersion: "2020-01-01" } });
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
