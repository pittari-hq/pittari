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

/** A request as the server sends it to the task's owner. */
const REQUEST = {
  id: "rq_1",
  cardId: CARD.id,
  buyer: { name: "Ada", email: "ada@lab.example" },
  message: "Hello",
  criteria: [{ text: "Syncs after a week offline", met: null }],
  offerUsd: 1200,
  status: "open",
  createdAt: "2026-12-14T11:00:00Z",
  checkedAt: null,
  acceptedAt: null,
  declinedAt: null,
  paidAt: null,
  paidOutAt: null,
};

it("lists, reads the requests of, and deletes the account's own cards", async () => {
  const mine = [
    { ...CARD, uploadedAt: "2026-12-14T10:00:00Z", requestCount: 1 },
  ];
  const sent = [REQUEST];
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
    criteria: ["Syncs after a week offline"],
    offerUsd: 1200,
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

it("takes the server's word that a card is verified, and only a plain true", async () => {
  const owner = { profileId: "p_1", username: "sam-rivera" };
  const checked = { ...CARD, verified: true };
  // An older server leaves the field out, and nothing but `true` counts.
  const { verified: _dropped, ...unmarked } = CARD;
  answers["/v1/cards"] = [
    { ...checked, uploadedAt: "2026-12-14T10:00:00Z", requestCount: 0 },
    { ...unmarked, uploadedAt: "2026-12-14T10:00:00Z", requestCount: 0 },
  ];
  answers[`/v1/public/cards/${CARD.id}`] = { card: checked, owner };
  answers["/v1/public/profiles/p_1"] = {
    ...owner,
    cards: [checked, { ...CARD, verified: "yes" }],
  };
  await backend.login({ email: "sam@x.com", password: "made up" });

  expect((await backend.listMyCards()).map((c) => c.verified)).toEqual([
    true,
    false,
  ]);
  expect((await backend.getPublicCard(CARD.id)).card.verified).toBe(true);
  expect(
    (await backend.getPublicProfile("p_1")).cards.map((c) => c.verified),
  ).toEqual([true, false]);
});

it("opens, confirms and pays for a buyer's request with nothing but its link", async () => {
  const view = { title: CARD.task.title, status: "open", canPay: false };
  answers["/v1/public/requests/rqt_abc"] = view;
  answers["/v1/public/requests/rqt_abc/confirm"] = view;
  answers["/v1/public/requests/rqt_abc/checkout"] = {
    url: "https://checkout.stripe.example/pay/cs_1",
  };
  expect(await backend.confirmBuyerRequest("rqt_abc")).toEqual(view);
  expect(await backend.getBuyerRequest("rqt_abc")).toEqual(view);
  expect(await backend.startCheckout("rqt_abc")).toEqual({
    url: "https://checkout.stripe.example/pay/cs_1",
  });
  expect(requests.map((r) => [r.method, r.path])).toEqual([
    ["POST", "/v1/public/requests/rqt_abc/confirm"],
    ["GET", "/v1/public/requests/rqt_abc"],
    ["POST", "/v1/public/requests/rqt_abc/checkout"],
  ]);
  for (const request of requests) {
    expect(request.headers).not.toHaveProperty("Authorization");
    expect(request.body).toBeUndefined();
  }

  // A link that leads nowhere is null, not a failure. A refusal keeps the server's words.
  status = 404;
  answers["/v1/public/requests/rqt_abc"] = { error: "Request not found." };
  answers["/v1/public/requests/rqt_abc/confirm"] = {
    error: "Request not found.",
  };
  expect(await backend.getBuyerRequest("rqt_abc")).toBeNull();
  expect(await backend.confirmBuyerRequest("rqt_abc")).toBeNull();
  status = 429;
  answers["/v1/public/requests/rqt_abc/confirm"] = {
    error: "You can't ask to buy this task right now.",
  };
  await expect(backend.confirmBuyerRequest("rqt_abc")).rejects.toThrow(
    "You can't ask to buy this task right now.",
  );
  status = 409;
  answers["/v1/public/requests/rqt_abc/checkout"] = {
    error: "The seller hasn't accepted this request.",
  };
  await expect(backend.startCheckout("rqt_abc")).rejects.toThrow(
    "The seller hasn't accepted this request.",
  );
});

it("accepts and declines a request as the signed-in owner, and shows why not", async () => {
  answers["/v1/requests/rq_1/accept"] = { ...REQUEST, status: "accepted" };
  answers["/v1/requests/rq_1/decline"] = { ...REQUEST, status: "declined" };
  await backend.login({ email: "sam@x.com", password: "made up" });
  requests.length = 0;

  expect((await backend.acceptRequest("rq_1")).status).toBe("accepted");
  expect((await backend.declineRequest("rq_1")).status).toBe("declined");
  expect(requests).toEqual([
    {
      method: "POST",
      path: "/v1/requests/rq_1/accept",
      headers: { Accept: "application/json", ...SIGNED_IN },
    },
    {
      method: "POST",
      path: "/v1/requests/rq_1/decline",
      headers: { Accept: "application/json", ...SIGNED_IN },
    },
  ]);

  status = 409;
  answers["/v1/requests/rq_1/accept"] = {
    error: "Upload the task first, so Pittari can check it.",
  };
  await expect(backend.acceptRequest("rq_1")).rejects.toThrow(
    "Upload the task first, so Pittari can check it.",
  );
});

it("confirms an email, sends the link again, and asks for data deletion", async () => {
  const user = { id: "usr_1", emailConfirmed: false };
  answers["/v1/auth/confirm-email"] = {};
  answers["/v1/account/email-confirmation"] = user;
  answers["/v1/account/deletion-requests"] = {
    ...user,
    deletionRequestedAt: "2026-12-15T09:00:00Z",
  };
  // The link works with no account signed in. Its token rides in the body, never the address.
  expect(await backend.confirmEmail("eml_abc")).toBeUndefined();
  expect(requests).toEqual([
    {
      method: "POST",
      path: "/v1/auth/confirm-email",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
      },
      body: { token: "eml_abc" },
    },
  ]);

  await backend.login({ email: "sam@x.com", password: "made up" });
  requests.length = 0;
  expect(await backend.sendEmailConfirmation()).toEqual(user);
  expect((await backend.requestDataDeletion()).deletionRequestedAt).toBe(
    "2026-12-15T09:00:00Z",
  );
  expect(requests.map((r) => [r.method, r.path, r.headers])).toEqual([
    [
      "POST",
      "/v1/account/email-confirmation",
      expect.objectContaining(SIGNED_IN),
    ],
    [
      "POST",
      "/v1/account/deletion-requests",
      expect.objectContaining(SIGNED_IN),
    ],
  ]);

  status = 400;
  answers["/v1/auth/confirm-email"] = {
    error: "This link expired. Send a new one from Settings.",
  };
  await expect(backend.confirmEmail("eml_old")).rejects.toThrow(
    "This link expired. Send a new one from Settings.",
  );
  // The server's reason for keeping an account is what the dialog shows.
  status = 409;
  answers["/v1/account"] = {
    error:
      "A buyer paid for one of your tasks. Delete your account once you've been paid.",
  };
  await expect(backend.deleteAccount()).rejects.toThrow(
    "A buyer paid for one of your tasks. Delete your account once you've been paid.",
  );
  // A refused deletion leaves this browser signed in.
  status = 200;
  expect(await backend.getCurrentUser()).not.toBeNull();
});

it("reads the admin queue, and tells everyone else there is nothing there", async () => {
  const sale = {
    id: "rq_1",
    cardId: CARD.id,
    title: CARD.task.title,
    offerUsd: 1200,
    buyer: { name: "Ada", email: "ada@lab.example" },
    seller: { name: "sam-rivera", email: "sam@x.com" },
    uploadId: "up_1",
    paidAt: "2026-12-15T09:00:00Z",
    deliveredAt: null,
    paidOutAt: null,
  };
  const queue = { sales: [sale], deletions: [] };
  answers["/v1/admin/queue"] = queue;
  answers["/v1/admin/requests/rq_1/delivered"] = {
    ...sale,
    deliveredAt: "2026-12-15T10:00:00Z",
  };
  answers["/v1/admin/requests/rq_1/paid-out"] = {
    ...sale,
    paidOutAt: "2026-12-15T11:00:00Z",
  };
  answers["/v1/admin/deletions/usr_2/done"] = {};
  await backend.login({ email: "sam@x.com", password: "made up" });
  requests.length = 0;

  expect(await backend.getAdminQueue()).toEqual(queue);
  expect((await backend.markSaleDelivered("rq_1")).deliveredAt).toBe(
    "2026-12-15T10:00:00Z",
  );
  expect((await backend.markSalePaidOut("rq_1")).paidOutAt).toBe(
    "2026-12-15T11:00:00Z",
  );
  expect(await backend.finishDataDeletion("usr_2")).toBeUndefined();
  expect(requests.map((r) => [r.method, r.path])).toEqual([
    ["GET", "/v1/admin/queue"],
    ["POST", "/v1/admin/requests/rq_1/delivered"],
    ["POST", "/v1/admin/requests/rq_1/paid-out"],
    ["POST", "/v1/admin/deletions/usr_2/done"],
  ]);
  for (const request of requests)
    expect(request.headers).toMatchObject(SIGNED_IN);

  status = 404;
  answers["/v1/admin/queue"] = { error: "Not found." };
  expect(await backend.getAdminQueue()).toBeNull();
  status = 500;
  await expect(backend.getAdminQueue()).rejects.toThrow();
});

it("approves a CLI sign-in as the signed-in account, and tells a link that doesn't work from a failure", async () => {
  const path = "/v1/cli/sign-ins/cli_abc123/approve";
  answers[path] = { name: "sam" };
  await backend.login({ email: "sam@x.com", password: "made up" });
  requests.length = 0;
  expect(await backend.approveCliSignIn("cli_abc123")).toEqual({ name: "sam" });
  // Nothing rides along but who is signed in: the code is in the address, and there is no body.
  expect(requests).toEqual([
    {
      method: "POST",
      path,
      headers: { Accept: "application/json", ...SIGNED_IN },
    },
  ]);

  // Never made or expired, and used with another account: both are a link that doesn't work.
  answers[path] = { error: "This link doesn't work." };
  status = 404;
  expect(await backend.approveCliSignIn("cli_abc123")).toBeNull();
  status = 409;
  expect(await backend.approveCliSignIn("cli_abc123")).toBeNull();
  // Anything else is a failure, in the server's words.
  status = 401;
  answers[path] = { error: "Sign in first." };
  await expect(backend.approveCliSignIn("cli_abc123")).rejects.toThrow(
    "Sign in first.",
  );
  status = 500;
  answers[path] = { error: "Something went wrong. Try again." };
  await expect(backend.approveCliSignIn("cli_abc123")).rejects.toThrow(
    "Something went wrong. Try again.",
  );
});
