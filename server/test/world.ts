/**
 * The whole server in memory, for tests that follow something across its parts: a buyer's request
 * from the form to the payout. Email lands in `outbox`, payments are a stand-in for Stripe, and the
 * verifier is whatever the test says it found.
 */
import { createApp } from "../src/app.ts";
import type { Email } from "../src/email.ts";
import { ApiError } from "../src/http.ts";
import type { Payments } from "../src/payments.ts";
import type { VerifyJob } from "../src/verification.ts";
import { CARD } from "./a-card.ts";
import { memory } from "./fake-accounts.ts";
import { cardMemory } from "./fake-cards.ts";
import { requestMemory } from "./fake-requests.ts";
import { uploadMemory } from "./fake-uploads.ts";

const PASSWORD = ["correct", "horse", "battery"].join(" ");
export const ADMIN = "founder@pittari.test";
export const TEAM = "team@pittari.test";

export function world(options: { payments?: boolean; admins?: string[] } = {}) {
  const accounts = memory();
  const cards = cardMemory(accounts.users);
  const requests = requestMemory(cards.cards);
  const uploads = uploadMemory(accounts.uploads);
  const clock = { now: new Date("2026-12-15T12:00:00Z") };
  const lines: Record<string, unknown>[] = [];
  const outbox: Email[] = [];
  const mail = { down: false };
  const jobs: VerifyJob[] = [];
  const checkouts: { id: string; requestId: string; amountUsd: number; returnUrl: string }[] = [];

  const payments: Payments = {
    async checkout({ requestId, amountUsd, returnUrl }) {
      const id = `cs_test_${checkouts.length + 1}`;
      checkouts.push({ id, requestId, amountUsd, returnUrl });
      return { id, url: `https://pay.test/${id}` };
    },
    // Stands in for the signature: only a body this test signed is believed.
    async read(body, signature) {
      if (signature !== "signed") throw new ApiError(400, "Bad signature.");
      return JSON.parse(body);
    },
  };

  const app = createApp({
    accounts: accounts.storage,
    cards: cards.storage,
    requests: requests.storage,
    uploads: uploads.storage,
    google: null,
    mailer: {
      async send(email) {
        if (mail.down) throw new Error("Resend refused the email (500)");
        outbox.push(email);
      },
    },
    payments: options.payments === false ? null : payments,
    webUrl: "https://app.test",
    maxUploadBytes: 5 * 1024 ** 3,
    teamEmail: TEAM,
    admins: options.admins ?? [ADMIN],
    runVerifier: async (job) => void jobs.push(job),
    log: (line) => void lines.push(line),
    now: () => clock.now,
    passwordCost: 4,
  });

  const call = (method: string, path: string, body?: unknown, token?: string, extra: { ip?: string; signature?: string } = {}) =>
    app.handle({
      method,
      path,
      body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
      authorization: token ? `Bearer ${token}` : undefined,
      signature: extra.signature,
      ip: extra.ip ?? "203.0.113.7",
    }) as Promise<{ status: number; body: any }>;

  /** The newest email to an address, and the link its button opens. */
  function mailTo(to: string) {
    const email = outbox.findLast((e) => e.to === to);
    const link = email && /https:\/\/app\.test\/\S+/.exec(email.text)?.[0];
    return { email, link, token: link?.split("/").pop() };
  }

  /** A new account with a confirmed address, as the token that signs it in. */
  async function signUp(email: string, confirm = true) {
    const { body } = await call("POST", "/v1/auth/register", { username: email.split("@")[0], email, password: PASSWORD });
    if (confirm) await call("POST", "/v1/auth/confirm-email", { token: mailTo(email).token });
    return body.accessToken as string;
  }

  /** Sends task definitions and gives them to this account, the way the CLI and then the claim page would. */
  async function give(token: string, sent: unknown[] = [CARD]) {
    const { body } = await call("POST", "/v1/cards", { cards: sent });
    return call("POST", `/v1/card-claims/${body.claimToken}/attach`, undefined, token);
  }

  const REQUEST = {
    name: "Kim Lee",
    email: "kim@buyer.test",
    criteria: ["Has tests for the sync conflict path", "Runs on iOS and Android"],
    offerUsd: 1200,
    message: "We'd like to license this.",
  };
  const ask = (id: string = CARD.id, over: object = {}, ip?: string) =>
    call("POST", `/v1/public/cards/${id}/requests`, { ...REQUEST, ...over }, undefined, { ip });

  /** A confirmed request: the buyer's token and the id the seller knows it by. */
  async function requested(over: object = {}) {
    const email = (over as { email?: string }).email ?? REQUEST.email;
    await ask(CARD.id, over);
    const token = mailTo(email).token!;
    await call("POST", `/v1/public/requests/${token}/confirm`);
    const id = [...requests.requests.values()].find((r) => r.buyerToken === token)!.id;
    return { token, id };
  }

  /**
   * What the CLI does for `pittari upload`, with `--request` when there is a `requestId`: one whole
   * bundle holding the task. `cliToken` is what a signed-in CLI sends along.
   */
  async function upload(requestId?: string, taskIds: string[] = [CARD.id], cliToken?: string) {
    const sha = "a".repeat(64);
    const body = {
      bundleSha256: sha,
      sizeBytes: 100,
      cliVersion: "0.3.0",
      manifest: { sessionCount: taskIds.length, tasks: taskIds.map((id) => ({ id, fingerprint: CARD.fingerprint })) },
      ...(requestId && { requestId }),
    };
    const started = await call("POST", "/v1/uploads", body, cliToken);
    if (started.status !== 201) return { started, uploadId: "", uploadToken: "" };
    const { uploadId, uploadToken } = started.body;
    uploads.parts.set(uploadId, [{ partNumber: 1, etag: '"e1"', sizeBytes: 100 }]);
    const done = await call(
      "POST",
      `/v1/uploads/${uploadId}/complete`,
      { bundleSha256: sha, sizeBytes: 100, parts: [{ partNumber: 1, etag: "e1" }] },
      uploadToken,
    );
    return { started, done, uploadId: uploadId as string, uploadToken: uploadToken as string };
  }

  /** What the verifier would find for the sample task: its own scores, and an answer per criterion. */
  const findings = (over: object = {}) => ({
    work: { ...CARD.work, linesAdded: 412 },
    scores: { ...CARD.scores, frontierScore: 61 },
    rubric: CARD.rubric,
    counts: CARD.counts,
    estimate: { lowUsd: 300, highUsd: 900 },
    reviewedBy: "pittari",
    ...over,
  });
  const verified = (uploadId: string, criteria?: (boolean | null)[], over: object = {}) =>
    app.verified({
      uploadId,
      tasks: [{ cardId: CARD.id, fingerprint: CARD.fingerprint, findings: findings() }],
      ...(criteria && { criteria }),
      ...over,
    } as never);

  /** Stripe saying a checkout was paid. */
  const stripeSays = (payment: object, signature = "signed") =>
    call("POST", "/v1/stripe/webhook", payment, undefined, { signature });

  const pass = (ms: number) => void (clock.now = new Date(clock.now.getTime() + ms));
  return {
    app, call, signUp, give, ask, requested, upload, verified, findings, stripeSays, mailTo, pass,
    REQUEST, clock, lines, outbox, mail, jobs, checkouts,
    users: accounts.users, queues: accounts.queues, records: accounts.uploads,
    cards: cards.cards, requests: requests.requests, old: requests.old, retired: uploads.retired, parts: uploads.parts,
    cliSignIns: accounts.cliSignIns, cliTokens: accounts.cliTokens,
  };
}
