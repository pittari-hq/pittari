import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AwsHttpBackend } from "../api/awsHttpBackend";
import type { PittariApi } from "../api/types";
import { DEMO_CARDS } from "../data/demoCards";

interface Sent {
  method: string;
  path: string;
  headers: Record<string, string>;
  body?: unknown;
}

const requests: Sent[] = [];
let status = 200;
/** What the server answers for a path, when a test cares. Null is an empty body. */
let answers: Record<string, unknown> = {};

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  requests.length = 0;
  status = 200;
  answers = {};
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const path = new URL(url).pathname;
    requests.push({
      method: init.method ?? "GET",
      path,
      headers: init.headers as Record<string, string>,
      ...(init.body ? { body: JSON.parse(init.body as string) } : {}),
    });
    if (path in answers) {
      const answer = answers[path];
      return answer === null
        ? new Response(null, { status: 204 })
        : Response.json(answer, { status });
    }
    const body = path.endsWith("/google/url")
      ? { url: "https://accounts.google.com/o/oauth2/v2/auth?state=st_1" }
      : { user: { id: "usr_1" }, accessToken: "ses_1" };
    return Response.json(body, { status });
  });
});
afterEach(() => vi.unstubAllGlobals());

// As the app holds it: through the interface both backends share.
const backend: PittariApi = new AwsHttpBackend("https://api.test");
const [CARD] = DEMO_CARDS;
const SIGNED_IN = { Authorization: "Bearer ses_1" };

it("finishes a Google sign-in that this tab started, once", async () => {
  await backend.getGoogleSignInUrl();
  const back = () => backend.completeGoogleSignIn({ code: "c", state: "st_1" });
  expect((await back()).id).toBe("usr_1");
  await expect(back()).rejects.toThrow("started somewhere else");
});

it("refuses a Google sign-in that came from a link", async () => {
  const back = (state: string | null) =>
    backend.completeGoogleSignIn({ code: "c", state });
  await expect(back("st_2")).rejects.toThrow("started somewhere else");
  await expect(back(null)).rejects.toThrow("started somewhere else");
  await backend.getGoogleSignInUrl();
  await expect(back("st_2")).rejects.toThrow("started somewhere else");
  expect(requests.map((r) => r.path)).toEqual(["/v1/auth/google/url"]);
});

it("signs out on the server, and in this browser even when that fails", async () => {
  await backend.login({ email: "sam@x.com", password: "made up" });
  status = 500;
  await backend.logout();
  expect(requests.at(-1)).toMatchObject({
    path: "/v1/auth/logout",
    headers: SIGNED_IN,
  });
  expect(await backend.getCurrentUser()).toBeNull();
});

it("reads a card claim without an account, and attaches it with one", async () => {
  answers["/v1/card-claims/ccl_abc123"] = { cards: [CARD] };
  answers["/v1/card-claims/ccl_abc123/attach"] = { cards: [CARD] };
  // The `#cards=` fragment is for the demo only: it is never sent to the server.
  expect(await backend.getCardClaim("ccl_abc123", "eyJjYXJkcyI6W119")).toEqual({
    cards: [CARD],
  });
  expect(requests).toEqual([
    {
      method: "GET",
      path: "/v1/card-claims/ccl_abc123",
      headers: { Accept: "application/json" },
    },
  ]);

  await backend.login({ email: "sam@x.com", password: "made up" });
  expect(await backend.attachCardClaim("ccl_abc123")).toEqual([CARD]);
  expect(requests.at(-1)).toEqual({
    method: "POST",
    path: "/v1/card-claims/ccl_abc123/attach",
    headers: { Accept: "application/json", ...SIGNED_IN },
  });

  // Another account already has them.
  status = 409;
  answers["/v1/card-claims/ccl_abc123/attach"] = {
    error: "These tasks are already on another profile.",
  };
  await expect(backend.attachCardClaim("ccl_abc123")).rejects.toThrow(
    "These tasks are already on another profile.",
  );
});

it("reads a used or week-old claim link as expired", async () => {
  const expired = { error: "This link has expired." };
  answers["/v1/card-claims/ccl_used"] = expired;
  for (const gone of [410, 404]) {
    status = gone;
    expect(await backend.getCardClaim("ccl_used")).toBeNull();
  }
  // Anything else is a failure, not an expired link.
  status = 500;
  await expect(backend.getCardClaim("ccl_used")).rejects.toThrow();

  // A server from before links expired still answers for a used link.
  status = 200;
  answers["/v1/card-claims/ccl_used"] = { cards: [CARD], claimed: true };
  expect(await backend.getCardClaim("ccl_used")).toBeNull();
  answers["/v1/card-claims/ccl_used"] = { cards: [CARD], claimed: false };
  expect(await backend.getCardClaim("ccl_used")).toEqual({ cards: [CARD] });

  await backend.login({ email: "sam@x.com", password: "made up" });
  status = 410;
  answers["/v1/card-claims/ccl_used/attach"] = expired;
  await expect(backend.attachCardClaim("ccl_used")).rejects.toThrow(
    "This link has expired.",
  );
});

it("lists, reads the requests of, and deletes the account's own cards", async () => {
  const mine = [
    { ...CARD, uploadedAt: "2026-12-14T10:00:00Z", requestCount: 1 },
  ];
  const sent = [
    {
      id: "req_1",
      name: "Ada",
      email: "ada@lab.example",
      message: "Hello",
      createdAt: "2026-12-14T11:00:00Z",
    },
  ];
  answers["/v1/cards"] = mine;
  answers[`/v1/cards/${CARD.id}/requests`] = sent;
  // Deleting answers with no body.
  answers[`/v1/cards/${CARD.id}`] = null;
  await backend.login({ email: "sam@x.com", password: "made up" });
  requests.length = 0;

  expect(await backend.listMyCards()).toEqual(mine);
  expect(await backend.listCardRequests(CARD.id)).toEqual(sent);
  expect(await backend.deleteCard(CARD.id)).toBeUndefined();
  expect(requests.map((r) => [r.method, r.path])).toEqual([
    ["GET", "/v1/cards"],
    ["GET", `/v1/cards/${CARD.id}/requests`],
    ["DELETE", `/v1/cards/${CARD.id}`],
  ]);
  for (const request of requests) {
    expect(request.headers).toMatchObject(SIGNED_IN);
    expect(request.body).toBeUndefined();
  }
});

it("asks whether a username is free, signs up with one, and sets one on an account without", async () => {
  answers["/v1/usernames/sam-rivera"] = { available: false };
  answers["/v1/usernames/a%2Fb"] = { available: false };
  expect(await backend.checkUsername("sam-rivera")).toEqual({
    available: false,
  });
  // Whatever is typed stays one part of the path.
  await backend.checkUsername("a/b");
  expect(requests.map((r) => [r.method, r.path])).toEqual([
    ["GET", "/v1/usernames/sam-rivera"],
    ["GET", "/v1/usernames/a%2Fb"],
  ]);

  await backend.register({
    username: "sam-rivera",
    email: "sam@x.com",
    password: "made up",
  });
  expect(requests.at(-1)).toMatchObject({
    method: "POST",
    path: "/v1/auth/register",
    body: { username: "sam-rivera", email: "sam@x.com", password: "made up" },
  });

  answers["/v1/account/username"] = { id: "usr_1", username: "sam-rivera" };
  expect((await backend.setUsername("sam-rivera")).username).toBe("sam-rivera");
  expect(requests.at(-1)).toEqual({
    method: "POST",
    path: "/v1/account/username",
    headers: expect.objectContaining(SIGNED_IN),
    body: { username: "sam-rivera" },
  });

  // The server's own words are what the form shows.
  status = 409;
  answers["/v1/account/username"] = { error: "That username is taken." };
  await expect(backend.setUsername("kim")).rejects.toThrow(
    "That username is taken.",
  );
});

it("reads a public card and profile, and sends a request, with no account", async () => {
  const owner = { profileId: "p_1", username: "sam-rivera" };
  answers[`/v1/public/cards/${CARD.id}`] = { card: CARD, owner };
  answers["/v1/public/profiles/p_1"] = { ...owner, cards: [CARD] };
  answers[`/v1/public/cards/${CARD.id}/requests`] = {};
  const input = {
    name: "Ada",
    email: "ada@lab.example",
    message: "We'd like this one.",
  };

  expect(await backend.getPublicCard(CARD.id)).toEqual({ card: CARD, owner });
  expect(await backend.getPublicProfile("p_1")).toEqual({
    ...owner,
    cards: [CARD],
  });
  status = 201;
  expect(await backend.sendCardRequest(CARD.id, input)).toBeUndefined();
  expect(requests).toEqual([
    {
      method: "GET",
      path: `/v1/public/cards/${CARD.id}`,
      headers: { Accept: "application/json" },
    },
    {
      method: "GET",
      path: "/v1/public/profiles/p_1",
      headers: { Accept: "application/json" },
    },
    {
      method: "POST",
      path: `/v1/public/cards/${CARD.id}/requests`,
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
      },
      body: input,
    },
  ]);
  // Nothing personal rides in an address.
  expect(requests.map((r) => r.path).join(" ")).not.toMatch(/Ada|@/);

  status = 404;
  answers[`/v1/public/cards/${CARD.id}`] = { error: "Task not found." };
  await expect(backend.getPublicCard(CARD.id)).rejects.toThrow(
    "Task not found.",
  );
});

it("keeps an id from changing the address it is sent to", async () => {
  answers["/v1/public/cards/..%2F..%2Fauth%2Fme"] = {};
  await backend.getPublicCard("../../auth/me").catch(() => {});
  await backend.getPublicProfile("p 1?x=1").catch(() => {});
  expect(requests.map((r) => r.path)).toEqual([
    "/v1/public/cards/..%2F..%2Fauth%2Fme",
    "/v1/public/profiles/p%201%3Fx%3D1",
  ]);
});
