import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { Readable } from "node:stream";
import { test } from "node:test";
import { DynamoDBClient } from "@aws-sdk/client-dynamodb";
import { compose, letters, resend } from "../src/email.ts";
import { signedByStripe, stripe } from "../src/payments.ts";
import { ADDRESS_LIMIT, type BuyRequest, CONFIRM_TTL_MS, MAX_REQUESTS_PER_CARD, REQUEST_LIMIT } from "../src/requests.ts";
import { requestStorage } from "../src/requestStorage.ts";
import { CARD } from "./a-card.ts";
import { ADMIN, TEAM, world } from "./world.ts";

const SAM = "sam@seller.test";
const KIM = "kim@buyer.test";

/** A seller with the sample task, ready for requests. */
async function selling(options?: Parameters<typeof world>[0]) {
  const t = world(options);
  const sam = await t.signUp(SAM);
  await t.give(sam);
  return { ...t, sam };
}

/** A request the seller has uploaded for and Pittari has checked. */
async function checked(options?: Parameters<typeof world>[0]) {
  const t = await selling(options);
  const request = await t.requested();
  const { uploadId } = await t.upload(request.id);
  await t.verified(uploadId, [true, false]);
  return { ...t, ...request, uploadId };
}

test("a request reaches the seller only after the buyer confirms it by email", async () => {
  const t = await selling();
  const sent = await t.ask();
  assert.equal(sent.status, 201);
  assert.deepEqual(sent.body, {});

  // So far only the buyer has heard anything, and the task shows no request.
  const { email, token } = t.mailTo(KIM);
  assert.equal(email!.subject, "Confirm your request");
  assert.match(email!.text, /You offered \$1,200 for "Add offline sync to a mobile notes app"/);
  assert.equal(t.mailTo(SAM).email!.subject, "Confirm your email");
  assert.deepEqual((await t.call("GET", `/v1/cards/${CARD.id}/requests`, undefined, t.sam)).body, []);
  assert.equal((await t.call("GET", `/v1/public/requests/${token}`)).body.status, "unconfirmed");

  const confirmed = await t.call("POST", `/v1/public/requests/${token}/confirm`);
  assert.equal(confirmed.status, 200);
  assert.deepEqual(confirmed.body, {
    title: CARD.task.title,
    cardId: CARD.id,
    seller: "sam",
    message: "We'd like to license this.",
    criteria: [
      { text: "Has tests for the sync conflict path", met: null },
      { text: "Runs on iOS and Android", met: null },
    ],
    offerUsd: 1200,
    status: "open",
    verified: false,
    canPay: false,
    createdAt: "2026-12-15T12:00:00.000Z",
  });

  const toSeller = t.mailTo(SAM).email!;
  assert.equal(toSeller.subject, 'New request: $1,200 for "Add offline sync to a mobile notes app"');
  const [request] = (await t.call("GET", `/v1/cards/${CARD.id}/requests`, undefined, t.sam)).body;
  assert.match(toSeller.text, new RegExp(`pittari check ${request.id}`));
  assert.match(toSeller.text, /- Runs on iOS and Android/);
  assert.match(toSeller.text, /stay private. We share them with this buyer only if you accept their offer and they pay/);
  // The seller's email names the buyer, not their address.
  assert.doesNotMatch(toSeller.text + toSeller.html, /kim@buyer/);
  assert.deepEqual(request, {
    id: request.id,
    cardId: CARD.id,
    buyer: { name: "Kim Lee", email: KIM },
    message: "We'd like to license this.",
    criteria: [
      { text: "Has tests for the sync conflict path", met: null },
      { text: "Runs on iOS and Android", met: null },
    ],
    offerUsd: 1200,
    status: "open",
    createdAt: "2026-12-15T12:00:00.000Z",
    checkedAt: null,
    acceptedAt: null,
    declinedAt: null,
    paidAt: null,
    paidOutAt: null,
  });
  assert.match(request.id, /^rq_/);
  assert.equal((await t.call("GET", "/v1/cards", undefined, t.sam)).body[0].requestCount, 1);

  // Opening the link again changes nothing and sends nothing.
  const count = t.outbox.length;
  assert.equal((await t.call("POST", `/v1/public/requests/${token}/confirm`)).body.status, "open");
  assert.equal(t.outbox.length, count);
  assert.equal((await t.call("GET", "/v1/cards", undefined, t.sam)).body[0].requestCount, 1);
});

test("a seller whose address isn't confirmed gets no email, and still sees the request", async () => {
  const t = world();
  const sam = await t.signUp(SAM, false);
  await t.give(sam);
  await t.requested();
  assert.deepEqual(t.outbox.filter((e) => e.to === SAM).map((e) => e.subject), ["Confirm your email"]);
  assert.equal((await t.call("GET", `/v1/cards/${CARD.id}/requests`, undefined, sam)).body.length, 1);
});

test("checks a buyer's request before keeping it", async () => {
  const t = await selling();
  const before = t.outbox.length;
  for (const over of [
    { name: "" },
    { name: 7 },
    { name: "x".repeat(101) },
    { name: "Kim\nLee" },
    { email: "kim" },
    { email: `${"k".repeat(250)}@x.com` },
    { criteria: [] },
    { criteria: "tests" },
    { criteria: Array(13).fill("One more") },
    { criteria: ["ok", ""] },
    { criteria: ["x".repeat(161)] },
    { criteria: ["Reads ‮ backwards"] },
    { offerUsd: 0 },
    { offerUsd: 12.5 },
    { offerUsd: "1200" },
    { offerUsd: 100_001 },
    { offerUsd: undefined },
    { message: "x".repeat(1001) },
    { message: ["hello"] },
    { message: "Bell \u0007" },
  ]) {
    assert.equal((await t.ask(CARD.id, over)).status, 400, JSON.stringify(over));
  }
  assert.equal(t.requests.size, 0);
  assert.equal(t.outbox.length, before);

  const kept = await t.ask(CARD.id, {
    name: " Kim Lee ",
    email: " Kim@Buyer.test ",
    criteria: ["  Has tests  "],
    offerUsd: 1,
    message: "",
    extra: "not kept",
  });
  assert.equal(kept.status, 201);
  const [request] = [...t.requests.values()];
  assert.deepEqual(request, {
    id: request.id,
    cardId: CARD.id,
    ownerId: request.ownerId,
    title: CARD.task.title,
    buyer: { name: "Kim Lee", email: KIM },
    criteria: ["Has tests"],
    offerUsd: 1,
    buyerToken: request.buyerToken,
    createdAt: "2026-12-15T12:00:00.000Z",
    expiresAt: (t.clock.now.getTime() + CONFIRM_TTL_MS) / 1000,
  });
  assert.equal((await t.ask("tc_000000000000000000000404")).status, 404);
});

test("a request nobody confirmed is gone after two days, and one that couldn't be emailed is never kept", async () => {
  const t = await selling();
  await t.ask();
  const { token } = t.mailTo(KIM);
  t.pass(CONFIRM_TTL_MS);
  assert.equal((await t.call("GET", `/v1/public/requests/${token}`)).status, 404);
  assert.equal((await t.call("POST", `/v1/public/requests/${token}/confirm`)).status, 404);
  assert.equal((await t.call("GET", "/v1/public/requests/rqt_nope")).status, 404);

  t.mail.down = true;
  const failed = await t.ask(CARD.id, { email: "lee@buyer.test" });
  assert.equal(failed.status, 502);
  assert.equal([...t.requests.values()].filter((r) => r.buyer.email === "lee@buyer.test").length, 0);
});

test("limits requests by network, by address and for each task", async () => {
  const t = await selling();
  for (let i = 0; i < ADDRESS_LIMIT.tries; i++) assert.equal((await t.ask(CARD.id, {}, `198.51.100.${i}`)).status, 201);
  // One address gets only a few of these emails a day, whoever asks.
  assert.equal((await t.ask(CARD.id, {}, "198.51.100.99")).status, 429);

  for (let i = 0; i < REQUEST_LIMIT.tries; i++) {
    assert.equal((await t.ask(CARD.id, { email: `b${i}@buyer.test` }, "192.0.2.1")).status, 201);
  }
  assert.equal((await t.ask(CARD.id, { email: "more@buyer.test" }, "192.0.2.1")).status, 429);
  // A request that fails its checks doesn't count.
  assert.equal((await t.ask(CARD.id, { email: "nope" }, "192.0.2.2")).status, 400);

  t.cards.set(CARD.id, { ...t.cards.get(CARD.id)!, requestCount: MAX_REQUESTS_PER_CARD });
  assert.equal((await t.ask(CARD.id, { email: "late@buyer.test" }, "192.0.2.3")).status, 429);
  // One confirmed after the task filled up doesn't get in either.
  const { token } = t.mailTo("b0@buyer.test");
  assert.equal((await t.call("POST", `/v1/public/requests/${token}/confirm`)).status, 429);
});

test("only the task's owner reads its requests, and only they answer one", async () => {
  const t = await selling();
  const lee = await t.signUp("lee@other.test");
  const { id } = await t.requested();
  const list = `/v1/cards/${CARD.id}/requests`;
  assert.equal((await t.call("GET", list)).status, 401);
  assert.equal((await t.call("GET", list, undefined, lee)).status, 404);
  for (const answer of ["accept", "decline"]) {
    assert.equal((await t.call("POST", `/v1/requests/${id}/${answer}`)).status, 401);
    assert.equal((await t.call("POST", `/v1/requests/${id}/${answer}`, undefined, lee)).status, 404);
  }
  assert.equal(t.requests.get(id)!.declinedAt, undefined);
});

test("the CLI reads what a request asks for, and never who asked", async () => {
  const t = await selling();
  await t.ask();
  const unconfirmed = [...t.requests.values()][0].id;
  assert.equal((await t.call("GET", `/v1/requests/${unconfirmed}`)).status, 404);
  const { id } = await t.requested({ email: "lee@buyer.test" });
  const { status, body } = await t.call("GET", `/v1/requests/${id}`);
  assert.equal(status, 200);
  assert.deepEqual(body, {
    id,
    cardId: CARD.id,
    fingerprint: CARD.fingerprint,
    title: CARD.task.title,
    criteria: t.REQUEST.criteria,
    offerUsd: 1200,
    status: "open",
  });
  assert.doesNotMatch(JSON.stringify(body), /Kim|buyer\.test|license/);
  assert.equal((await t.call("GET", "/v1/requests/rq_nope")).status, 404);
});

test("an upload for a request goes to the task's owner and is checked, with no claim link to open", async () => {
  const t = await selling();
  const { id, token } = await t.requested();
  assert.equal((await t.upload("rq_nope")).started.status, 404);
  assert.equal((await t.upload(id, ["tc_000000000000000000000002"])).started.status, 400);

  const { uploadId, uploadToken } = await t.upload(id);
  const owner = [...t.users.values()].find((u) => u.email === SAM)!;
  assert.equal(t.records.get(uploadId)!.ownerId, owner.id);
  assert.deepEqual(t.jobs, [
    {
      uploadId,
      bundleSha256: "a".repeat(64),
      sizeBytes: 100,
      tasks: [{ cardId: CARD.id, fingerprint: CARD.fingerprint }],
      request: { cardId: CARD.id, criteria: t.REQUEST.criteria },
    },
  ]);
  const waiting = await t.call("GET", `/v1/uploads/${uploadId}`, undefined, uploadToken);
  assert.deepEqual(waiting.body.verification, { status: "running", startedAt: "2026-12-15T12:00:00.000Z" });
  assert.equal((await t.call("GET", `/v1/public/cards/${CARD.id}`)).body.card.verified, false);
  // Accepting has to wait for the check.
  assert.equal((await t.call("POST", `/v1/requests/${id}/accept`, undefined, t.sam)).status, 409);

  t.pass(60_000);
  await t.verified(uploadId, [true, false]);
  const done = await t.call("GET", `/v1/uploads/${uploadId}`, undefined, uploadToken);
  assert.deepEqual(done.body.verification, {
    status: "done",
    startedAt: "2026-12-15T12:00:00.000Z",
    finishedAt: "2026-12-15T12:01:00.000Z",
    tasks: [{ id: CARD.id, verified: true }],
    criteria: [true, false],
  });

  // The task now carries Pittari's numbers and the mark. What the seller wrote about it stays.
  const { card } = (await t.call("GET", `/v1/public/cards/${CARD.id}`)).body;
  assert.equal(card.verified, true);
  assert.equal(card.scores.frontierScore, 61);
  assert.deepEqual(card.estimate, { lowUsd: 300, highUsd: 900 });
  assert.equal(card.work.linesAdded, 412);
  assert.equal(card.reviewedBy, "pittari");
  assert.deepEqual(card.task, CARD.task);

  const [mine] = (await t.call("GET", `/v1/cards/${CARD.id}/requests`, undefined, t.sam)).body;
  assert.equal(mine.status, "checked");
  assert.deepEqual(mine.criteria.map((c: any) => c.met), [true, false]);
  // The buyer learns nothing about the work until the seller accepts.
  const theirs = (await t.call("GET", `/v1/public/requests/${token}`)).body;
  assert.deepEqual([theirs.status, theirs.verified, theirs.criteria.map((c: any) => c.met)], ["open", false, [null, null]]);
});

test("a report changes only what its upload holds, once, and never on anyone's say-so but the verifier's", async () => {
  const t = await selling();
  const { id } = await t.requested();
  const { uploadId } = await t.upload(id);

  // Nothing on the internet reaches the report: it is not a path.
  assert.equal((await t.call("POST", "/v1/verifications", { uploadId })).status, 404);
  // A report for an upload that isn't being checked is dropped.
  await t.verified("upl_nope", [true, true]);
  // One whose findings no card could carry marks nothing.
  await t.verified(uploadId, [true, true], {
    tasks: [{ cardId: CARD.id, fingerprint: CARD.fingerprint, findings: t.findings({ scores: { ...CARD.scores, difficulty: 900 } }) }],
  });
  assert.equal(t.cards.get(CARD.id)!.card.verified, false);
  assert.deepEqual(t.records.get(uploadId)!.verification!.tasks, [
    { id: CARD.id, verified: false, problem: "Pittari couldn't score this session." },
  ]);
  assert.equal(t.requests.get(id)!.checks, undefined);
  // And the upload's one check is over: a second report is not listened to.
  await t.verified(uploadId, [true, true]);
  assert.equal(t.cards.get(CARD.id)!.card.verified, false);

  // A session that doesn't match, a bundle that can't be read, and answers of the wrong length.
  const second = await t.upload(id);
  await t.verified(second.uploadId, [true, true], {
    tasks: [{ cardId: CARD.id, fingerprint: CARD.fingerprint, problem: "This isn't the session the task scorecard came from." }],
  });
  assert.equal(t.records.get(second.uploadId)!.verification!.tasks![0].verified, false);
  const third = await t.upload(id);
  await t.verified(third.uploadId, undefined, { tasks: undefined, problem: "The upload doesn't match its checksum." });
  assert.deepEqual(
    [t.records.get(third.uploadId)!.verification!.status, t.records.get(third.uploadId)!.verification!.problem],
    ["failed", "The upload doesn't match its checksum."],
  );
  const fourth = await t.upload(id);
  await t.verified(fourth.uploadId, [true]);
  assert.equal(t.cards.get(CARD.id)!.card.verified, true);
  assert.equal(t.requests.get(id)!.checks, undefined);
});

test("a claimed upload is checked too, and sending the task scorecard again takes the mark off", async () => {
  const t = await selling();
  const { uploadId, started } = await t.upload();
  assert.equal(t.jobs.length, 0);
  await t.call("POST", `/v1/claim/${started.body.claimToken}/attach`, undefined, t.sam);
  assert.equal(t.jobs.length, 1);
  assert.equal(t.jobs[0].request, undefined);
  await t.verified(uploadId);
  assert.equal(t.cards.get(CARD.id)!.card.verified, true);

  // Someone else's upload of the same task checks nothing of this account's.
  const lee = await t.signUp("lee@other.test");
  const theirs = await t.upload();
  await t.call("POST", `/v1/claim/${theirs.started.body.claimToken}/attach`, undefined, lee);
  assert.equal(t.records.get(theirs.uploadId)!.verification!.status, "failed");
  assert.equal(t.jobs.length, 1);

  await t.give(t.sam, [{ ...CARD, verified: true }]);
  assert.equal(t.cards.get(CARD.id)!.card.verified, false);
});

test("accepting shares the results with that buyer, who can then pay", async () => {
  const t = await checked();
  const accepted = await t.call("POST", `/v1/requests/${t.id}/accept`, undefined, t.sam);
  assert.equal(accepted.status, 200);
  assert.equal(accepted.body.status, "accepted");
  assert.equal(accepted.body.acceptedAt, "2026-12-15T12:00:00.000Z");

  const { email, link } = t.mailTo(KIM);
  assert.equal(email!.subject, "sam accepted your request");
  assert.equal(link, `https://app.test/r/${t.token}`);
  const page = (await t.call("GET", `/v1/public/requests/${t.token}`)).body;
  assert.deepEqual(
    [page.status, page.verified, page.canPay, page.criteria.map((c: any) => c.met)],
    ["accepted", true, true, [true, false]],
  );
  // Accepting twice is the same as once. Declining afterwards still works until the buyer pays.
  const count = t.outbox.length;
  assert.equal((await t.call("POST", `/v1/requests/${t.id}/accept`, undefined, t.sam)).status, 200);
  assert.equal(t.outbox.length, count);

  const pay = await t.call("POST", `/v1/public/requests/${t.token}/checkout`);
  assert.deepEqual(pay.body, { url: "https://pay.test/cs_test_1" });
  assert.deepEqual(t.checkouts, [
    { id: "cs_test_1", requestId: t.id, amountUsd: 1200, returnUrl: `https://app.test/r/${t.token}` },
  ]);
});

test("nobody pays for a request the seller hasn't accepted, or twice, or without Stripe", async () => {
  const t = await checked();
  assert.equal((await t.call("POST", `/v1/public/requests/${t.token}/checkout`)).status, 409);
  await t.call("POST", `/v1/requests/${t.id}/decline`, undefined, t.sam);
  assert.equal((await t.call("POST", `/v1/public/requests/${t.token}/checkout`)).status, 409);
  assert.equal(t.mailTo(KIM).email!.subject, "Your request was declined");
  assert.equal((await t.call("GET", `/v1/public/requests/${t.token}`)).body.status, "declined");
  assert.equal((await t.call("POST", `/v1/requests/${t.id}/accept`, undefined, t.sam)).status, 409);
  assert.equal(t.checkouts.length, 0);

  const off = await checked({ payments: false });
  await off.call("POST", `/v1/requests/${off.id}/accept`, undefined, off.sam);
  assert.equal((await off.call("GET", `/v1/public/requests/${off.token}`)).body.canPay, false);
  assert.equal((await off.call("POST", `/v1/public/requests/${off.token}/checkout`)).status, 503);
  assert.equal((await off.stripeSays({})).status, 404);
});

test("a payment counts once Stripe says so, and then the founder and both sides hear of it", async () => {
  const t = await checked();
  await t.call("POST", `/v1/requests/${t.id}/accept`, undefined, t.sam);
  await t.call("POST", `/v1/public/requests/${t.token}/checkout`);
  const payment = { requestId: t.id, checkoutId: "cs_test_1", amountUsd: 1200 };

  // Unsigned, for another amount, or for a request that doesn't exist: nothing happens.
  assert.equal((await t.stripeSays(payment, "forged")).status, 400);
  assert.equal((await t.stripeSays({ ...payment, amountUsd: 12 })).status, 200);
  assert.equal((await t.stripeSays({ ...payment, requestId: "rq_nope" })).status, 200);
  assert.equal(t.requests.get(t.id)!.paidAt, undefined);

  const before = t.outbox.length;
  assert.equal((await t.stripeSays(payment)).status, 200);
  assert.equal(t.requests.get(t.id)!.paidAt, "2026-12-15T12:00:00.000Z");
  assert.deepEqual(
    t.outbox.slice(before).map((e) => [e.to, e.subject]),
    [
      [TEAM, 'Paid: $1,200 for "Add offline sync to a mobile notes app"'],
      [SAM, "Kim Lee paid $1,200"],
      [KIM, "Payment received"],
    ],
  );
  // Stripe repeats itself. Nothing is sent or counted twice.
  await t.stripeSays(payment);
  assert.equal(t.outbox.length, before + 3);
  assert.deepEqual([...t.queues.get("paid")!], [t.id]);

  const page = (await t.call("GET", `/v1/public/requests/${t.token}`)).body;
  assert.deepEqual([page.status, page.canPay], ["paid", false]);
  assert.equal((await t.call("POST", `/v1/public/requests/${t.token}/checkout`)).status, 409);
  // A paid request can't be declined, and a later check can't change what the buyer paid on.
  assert.equal((await t.call("POST", `/v1/requests/${t.id}/decline`, undefined, t.sam)).status, 409);
  const again = await t.upload(t.id);
  await t.verified(again.uploadId, [false, false]);
  assert.deepEqual(t.requests.get(t.id)!.checks!.results, [true, false]);
  // Nor can the task be deleted while the seller is owed for it.
  assert.equal((await t.call("DELETE", `/v1/cards/${CARD.id}`, undefined, t.sam)).status, 409);
  assert.equal((await t.call("DELETE", "/v1/account", undefined, t.sam)).status, 409);
});

/** A sale that is paid, and the founder signed in. */
async function sold() {
  const t = await checked();
  await t.call("POST", `/v1/requests/${t.id}/accept`, undefined, t.sam);
  await t.stripeSays({ requestId: t.id, checkoutId: "cs_test_1", amountUsd: 1200 });
  return { ...t, founder: await t.signUp(ADMIN) };
}

test("the founder sees paid sales, marks them delivered and paid out, and the seller is told", async () => {
  const t = await sold();
  const queue = await t.call("GET", "/v1/admin/queue", undefined, t.founder);
  assert.equal(queue.status, 200);
  assert.deepEqual(queue.body, {
    sales: [
      {
        id: t.id,
        cardId: CARD.id,
        title: CARD.task.title,
        offerUsd: 1200,
        buyer: { name: "Kim Lee", email: KIM },
        seller: { email: SAM, name: "sam" },
        uploadId: t.uploadId,
        paidAt: "2026-12-15T12:00:00.000Z",
        deliveredAt: null,
        paidOutAt: null,
      },
    ],
    deletions: [],
  });

  const delivered = await t.call("POST", `/v1/admin/requests/${t.id}/delivered`, undefined, t.founder);
  assert.equal(delivered.body.deliveredAt, "2026-12-15T12:00:00.000Z");
  assert.equal((await t.call("GET", `/v1/public/requests/${t.token}`)).body.status, "delivered");
  const paidOut = await t.call("POST", `/v1/admin/requests/${t.id}/paid-out`, undefined, t.founder);
  assert.equal(paidOut.body.paidOutAt, "2026-12-15T12:00:00.000Z");
  assert.equal(t.mailTo(SAM).email!.subject, `Payout sent for "${CARD.task.title}"`);
  const [mine] = (await t.call("GET", `/v1/cards/${CARD.id}/requests`, undefined, t.sam)).body;
  assert.equal(mine.status, "paid_out");
  // Done on both counts, it leaves the queue. Doing a step twice sends nothing more.
  assert.deepEqual((await t.call("GET", "/v1/admin/queue", undefined, t.founder)).body.sales, []);
  const count = t.outbox.length;
  await t.call("POST", `/v1/admin/requests/${t.id}/paid-out`, undefined, t.founder);
  assert.equal(t.outbox.length, count);
});

test("the admin page is there only for a listed address its owner has confirmed", async () => {
  const t = await sold();
  const unconfirmed = world();
  const fake = await unconfirmed.signUp(ADMIN, false);
  assert.equal((await unconfirmed.call("GET", "/v1/admin/queue", undefined, fake)).status, 404);
  for (const token of [undefined, t.sam]) {
    const status = token ? 404 : 401;
    assert.equal((await t.call("GET", "/v1/admin/queue", undefined, token)).status, status);
    assert.equal((await t.call("POST", `/v1/admin/requests/${t.id}/paid-out`, undefined, token)).status, status);
  }
  assert.equal(t.requests.get(t.id)!.paidOutAt, undefined);
  assert.equal((await t.call("POST", "/v1/admin/requests/rq_nope/delivered", undefined, t.founder)).status, 404);
});

test("asking for data deletion files one request, which the founder carries out", async () => {
  const t = await checked();
  const founder = await t.signUp(ADMIN);
  assert.equal((await t.call("POST", "/v1/account/deletion-requests")).status, 401);
  const asked = await t.call("POST", "/v1/account/deletion-requests", undefined, t.sam);
  assert.equal(asked.body.deletionRequestedAt, "2026-12-15T12:00:00.000Z");
  assert.equal(t.mailTo(TEAM).email!.subject, "Data deletion request");
  assert.doesNotMatch(t.mailTo(TEAM).email!.text, /sam@/);

  // Asking again keeps the first date, which the 30 days count from, and sends nothing.
  t.pass(86_400_000);
  const count = t.outbox.length;
  const again = await t.call("POST", "/v1/account/deletion-requests", undefined, t.sam);
  assert.equal(again.body.deletionRequestedAt, "2026-12-15T12:00:00.000Z");
  assert.equal(t.outbox.length, count);

  const owner = [...t.users.values()].find((u) => u.email === SAM)!;
  const { deletions } = (await t.call("GET", "/v1/admin/queue", undefined, founder)).body;
  assert.deepEqual(deletions, [{ userId: owner.id, email: SAM, requestedAt: "2026-12-15T12:00:00.000Z", uploads: 1 }]);
  assert.equal((await t.call("POST", `/v1/admin/deletions/${owner.id}/done`, undefined, t.sam)).status, 404);
  assert.equal((await t.call("POST", `/v1/admin/deletions/${owner.id}/done`, undefined, founder)).status, 200);

  // The files are marked for deletion, the mark they earned is gone, and the task scorecard stays.
  assert.deepEqual(t.retired, [t.uploadId]);
  assert.equal(t.cards.get(CARD.id)!.card.verified, false);
  assert.equal(t.mailTo(SAM).email!.subject, "Your uploaded sessions and code were deleted");
  assert.equal((await t.call("GET", "/v1/auth/me", undefined, t.sam)).body.deletionRequestedAt, null);
  assert.deepEqual((await t.call("GET", "/v1/admin/queue", undefined, founder)).body.deletions, []);
  assert.deepEqual((await t.call("GET", "/v1/listings", undefined, t.sam)).body, []);
});

test("deleting an account takes its tasks, requests and uploads with it, and frees its email", async () => {
  const t = await checked();
  assert.equal((await t.call("DELETE", "/v1/account")).status, 401);
  const gone = await t.call("DELETE", "/v1/account", undefined, t.sam);
  assert.equal(gone.status, 200);
  assert.equal(t.cards.size, 0);
  assert.equal(t.requests.size, 0);
  assert.deepEqual(t.retired, [t.uploadId]);
  assert.equal((await t.call("GET", "/v1/auth/me", undefined, t.sam)).status, 401);
  assert.equal((await t.call("GET", `/v1/public/cards/${CARD.id}`)).status, 404);
  assert.equal((await t.call("GET", `/v1/public/requests/${t.token}`)).status, 404);
  // The same person can sign up again.
  assert.ok(await t.signUp(SAM));
});

test("an address is confirmed by the link sent to it, once, within a day", async () => {
  const t = world();
  const sam = await t.signUp(SAM, false);
  const first = t.mailTo(SAM);
  assert.equal(first.link, `https://app.test/confirm-email/${first.token}`);
  assert.equal((await t.call("GET", "/v1/auth/me", undefined, sam)).body.emailConfirmed, false);
  assert.equal((await t.call("POST", "/v1/auth/confirm-email", { token: "eml_nope" })).status, 400);

  // A new link, on request. The old one expires on its own.
  assert.equal((await t.call("POST", "/v1/account/email-confirmation")).status, 401);
  assert.equal((await t.call("POST", "/v1/account/email-confirmation", undefined, sam)).status, 200);
  const second = t.mailTo(SAM);
  assert.notEqual(second.token, first.token);
  t.pass(24 * 60 * 60 * 1000);
  assert.equal((await t.call("POST", "/v1/auth/confirm-email", { token: first.token })).status, 400);

  await t.call("POST", "/v1/account/email-confirmation", undefined, sam);
  const third = t.mailTo(SAM);
  assert.equal((await t.call("POST", "/v1/auth/confirm-email", { token: third.token })).status, 200);
  assert.equal((await t.call("GET", "/v1/auth/me", undefined, sam)).body.emailConfirmed, true);
  assert.equal((await t.call("POST", "/v1/auth/confirm-email", { token: third.token })).status, 400);
  // Confirmed accounts are sent nothing more.
  const count = t.outbox.length;
  await t.call("POST", "/v1/account/email-confirmation", undefined, sam);
  assert.equal(t.outbox.length, count);
});

test("logs ids, amounts and kinds of failure, never who asked or what they wrote", async () => {
  const t = await sold();
  t.mail.down = true;
  await t.ask(CARD.id, { email: "lee@buyer.test" });
  const events = t.lines.map((line) => line.event);
  for (const event of ["request.created", "request.confirmed", "verify.done", "request.accepted", "request.paid", "email.failed"]) {
    assert.ok(events.includes(event), event);
  }
  assert.doesNotMatch(JSON.stringify(t.lines), /Kim Lee|buyer\.test|seller\.test|license this|sync conflict|rqt_|offline sync/);
});

test("an email is a few lines and one button, and nothing a buyer typed can become markup", () => {
  const email = compose(
    "sam@seller.test",
    letters.newRequest({
      title: "<b>Sync</b>",
      offerUsd: 1200,
      buyer: 'Kim "<script>"',
      criteria: ["Has <tests>"],
      requestId: "rq_1",
      url: "https://app.test/c/tc_1",
    }),
  );
  assert.doesNotMatch(email.html, /<script>|<b>Sync|<tests>/);
  assert.match(email.html, /Kim &quot;&lt;script&gt;&quot;/);
  assert.match(email.html, /href="https:\/\/app\.test\/c\/tc_1"/);
  assert.match(email.text, /Open request: https:\/\/app\.test\/c\/tc_1/);
});

test("Resend gets the email with the key, and a refusal names no address", async () => {
  const sent: { url: string; init: RequestInit }[] = [];
  const state = { status: 200 };
  const mailer = resend({
    key: async () => "re_test",
    from: "Pittari <requests@pittari.test>",
    replyTo: TEAM,
    fetch: (async (url: string, init: RequestInit) => {
      sent.push({ url, init });
      return new Response("{}", { status: state.status });
    }) as never,
  });
  await mailer.send(compose(KIM, letters.declined({ title: "Sync" })));
  assert.equal(sent[0].url, "https://api.resend.com/emails");
  assert.equal((sent[0].init.headers as Record<string, string>).authorization, "Bearer re_test");
  const body = JSON.parse(sent[0].init.body as string);
  assert.deepEqual([body.from, body.to, body.subject, body.reply_to], [
    "Pittari <requests@pittari.test>",
    [KIM],
    "Your request was declined",
    TEAM,
  ]);
  state.status = 422;
  await assert.rejects(mailer.send(compose(KIM, letters.declined({ title: "Sync" }))), (err: Error) => {
    assert.doesNotMatch(err.message, /kim@/);
    return /422/.test(err.message);
  });
});

test("Stripe's call is believed only with its signature, and only while it is fresh", async () => {
  const secret = "whsec_test";
  const now = new Date("2026-12-15T12:00:00Z");
  const time = now.getTime() / 1000;
  const sign = (body: string, at = time, key = secret) =>
    `t=${at},v1=${createHmac("sha256", key).update(`${at}.${body}`).digest("hex")}`;
  const event = JSON.stringify({
    type: "checkout.session.completed",
    data: { object: { id: "cs_1", payment_status: "paid", amount_total: 120000, metadata: { requestId: "rq_1" } } },
  });
  assert.equal(signedByStripe(event, sign(event), secret, now), true);
  assert.equal(signedByStripe(event, `${sign(event)},v0=old`, secret, now), true);
  assert.equal(signedByStripe(`${event} `, sign(event), secret, now), false);
  assert.equal(signedByStripe(event, sign(event, time, "whsec_other"), secret, now), false);
  assert.equal(signedByStripe(event, sign(event, time - 301), secret, now), false);
  assert.equal(signedByStripe(event, undefined, secret, now), false);
  assert.equal(signedByStripe(event, "t=now,v1=zz", secret, now), false);

  const sent: { url: string; init: RequestInit }[] = [];
  const payments = stripe({
    key: async () => "sk_test_1",
    webhookSecret: async () => secret,
    fetch: (async (url: string, init: RequestInit) => {
      sent.push({ url, init });
      return new Response(JSON.stringify({ id: "cs_1", url: "https://checkout.stripe.test/cs_1" }));
    }) as never,
  });
  assert.deepEqual(await payments.read(event, sign(event), now), { requestId: "rq_1", checkoutId: "cs_1", amountUsd: 1200 });
  const unpaid = event.replace('"paid"', '"unpaid"');
  assert.equal(await payments.read(unpaid, sign(unpaid), now), null);
  const other = JSON.stringify({ type: "charge.refunded", data: { object: {} } });
  assert.equal(await payments.read(other, sign(other), now), null);
  await assert.rejects(payments.read(event, "t=1,v1=00", now), { status: 400 });

  const page = await payments.checkout({
    requestId: "rq_1",
    amountUsd: 1200,
    title: "Sync",
    buyerEmail: KIM,
    returnUrl: "https://app.test/r/rqt_1",
  });
  assert.deepEqual(page, { id: "cs_1", url: "https://checkout.stripe.test/cs_1" });
  const form = new URLSearchParams(sent[0].init.body as string);
  assert.equal(sent[0].url, "https://api.stripe.com/v1/checkout/sessions");
  assert.equal(form.get("line_items[0][price_data][unit_amount]"), "120000");
  assert.equal(form.get("metadata[requestId]"), "rq_1");
  assert.equal(form.get("mode"), "payment");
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
        sent.push({ call: request.headers["x-amz-target"].split(".")[1], body: JSON.parse(new TextDecoder().decode(request.body)) });
        return {
          response: {
            statusCode: state.status,
            headers: { "content-type": "application/x-amz-json-1.0" },
            body: Readable.from([Buffer.from(JSON.stringify(state.reply))]),
          },
        };
      },
    } as never,
  });
  const refuse = (type: string, ...codes: string[]) => {
    state.status = 400;
    state.reply = { __type: `com.amazonaws.dynamodb.v20120810#${type}`, CancellationReasons: codes.map((Code) => ({ Code })) };
  };
  return { storage: requestStorage({ table: "records", dynamo: client }), sent, state, refuse };
}

const REQUEST: BuyRequest = {
  id: "rq_1",
  cardId: CARD.id,
  ownerId: "usr_1",
  title: "Sync",
  buyer: { name: "Kim Lee", email: KIM },
  criteria: ["Has tests"],
  offerUsd: 1200,
  buyerToken: "rqt_secret",
  createdAt: "2026-12-15T12:00:00.000Z",
};

test("in DynamoDB, a new request expires unless confirmed, and its link is found by a hash", async () => {
  const t = dynamo();
  await t.storage.create(REQUEST, new Date("2026-12-17T12:00:00Z"));
  const [request, pointer] = t.sent[0].body.TransactItems.map((item: any) => item.Put);
  assert.equal(request.Item.id.S, "request#rq_1");
  assert.equal(request.Item.expiresAt.N, "1797508800");
  assert.equal(request.ConditionExpression, "attribute_not_exists(id)");
  assert.match(pointer.Item.id.S, /^requesttoken#[0-9a-f]{64}$/);
  assert.doesNotMatch(pointer.Item.id.S, /rqt_secret/);
  assert.equal(pointer.Item.requestId.S, "rq_1");
});

test("in DynamoDB, confirming counts the request on its task in the same step, up to the cap", async () => {
  const t = dynamo();
  assert.equal(await t.storage.confirm(REQUEST, new Date("2026-12-15T12:00:00Z"), 50), "confirmed");
  const [request, card, list, pointer] = t.sent[0].body.TransactItems.map((item: any) => item.Update);
  assert.equal(request.UpdateExpression, "SET confirmedAt = :at REMOVE expiresAt");
  assert.equal(request.ConditionExpression, "attribute_exists(#buyer) AND attribute_not_exists(confirmedAt)");
  assert.equal(card.Key.id.S, `card#${CARD.id}`);
  assert.match(card.ConditionExpression, /^ownerId = :owner AND .*requestCount < :most/);
  assert.deepEqual(card.ExpressionAttributeValues[":most"], { N: "50" });
  assert.equal(list.Key.id.S, `cardrequests#${CARD.id}`);
  assert.deepEqual(list.ExpressionAttributeValues[":new"], { L: [{ S: "rq_1" }] });
  assert.equal(pointer.UpdateExpression, "REMOVE expiresAt");

  t.refuse("TransactionCanceledException", "ConditionalCheckFailed", "None", "None", "None");
  assert.equal(await t.storage.confirm(REQUEST, new Date(), 50), "already");
  t.refuse("TransactionCanceledException", "None", "ConditionalCheckFailed", "None", "None");
  assert.equal(await t.storage.confirm(REQUEST, new Date(), 50), "full");
  t.refuse("TransactionCanceledException", "None", "TransactionConflict", "None", "None");
  await assert.rejects(t.storage.confirm(REQUEST, new Date(), 50), { name: "TransactionCanceledException" });
});

test("in DynamoDB, a change goes through only while its conditions hold", async () => {
  const t = dynamo();
  t.state.reply = { Attributes: { id: { S: "request#rq_1" }, buyer: { M: {} }, paidAt: { S: "now" } } };
  const changed = await t.storage.change("rq_1", { paidAt: "now" }, { given: ["acceptedAt"], unless: ["paidAt"] });
  assert.deepEqual([changed!.id, changed!.paidAt], ["rq_1", "now"]);
  const { UpdateExpression, ConditionExpression, ExpressionAttributeNames, Key } = t.sent[0].body;
  assert.equal(Key.id.S, "request#rq_1");
  assert.equal(UpdateExpression, "SET #paidAt = :paidAt");
  assert.equal(
    ConditionExpression,
    "attribute_exists(#buyer) AND attribute_exists(#acceptedAt) AND attribute_not_exists(#paidAt)",
  );
  assert.deepEqual(ExpressionAttributeNames, { "#buyer": "buyer", "#paidAt": "paidAt", "#acceptedAt": "acceptedAt" });
  t.refuse("ConditionalCheckFailedException");
  assert.equal(await t.storage.change("rq_1", { paidAt: "now" }, { unless: ["paidAt"] }), null);
});

test("in DynamoDB, a dropped request is emptied at once and reads as gone", async () => {
  const t = dynamo();
  await t.storage.drop(REQUEST, new Date("2026-12-15T12:00:00Z"));
  const [request, pointer] = t.sent[0].body.TransactItems.map((item: any) => item.Update);
  assert.match(request.UpdateExpression, /^SET expiresAt = :now REMOVE #buyer, #message, #criteria, #token/);
  assert.equal(pointer.UpdateExpression, "SET expiresAt = :now REMOVE requestId");
  t.state.reply = { Item: { id: { S: "request#rq_1" }, expiresAt: { N: "1797336000" } } };
  assert.equal(await t.storage.get("rq_1"), null);
  assert.equal(await t.storage.findByToken("rqt_secret"), null);
  // And the messages kept from before requests had criteria are still read.
  t.state.reply = { Item: { id: { S: "x" }, ids: { L: [{ S: "rq_1" }] }, requests: { L: [{ M: { id: { S: "req_1" } } }] } } };
  assert.deepEqual(await t.storage.forCard(CARD.id), { ids: ["rq_1"], old: [{ id: "req_1" } as never] });
});
