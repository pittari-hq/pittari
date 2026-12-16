/**
 * A buyer's request for the work behind one task definition: what they need it to meet, and what
 * they offer.
 *
 * The buyer confirms by email, and only then does the seller hear of it. The seller checks the
 * task on their own machine, uploads it so Pittari can check it too, and accepts or declines.
 * Accepting is the seller's approval to share that task with that buyer, once the buyer has paid.
 * Until then a buyer sees only what they wrote. This file holds the rules; `requestStorage.ts`
 * does the talking to DynamoDB.
 */
import { type AccountStorage, isConfirmed, readEmail, shownAs, signedInUser, type UserRecord } from "./accounts.ts";
import { MAX_USD } from "./bounties.ts";
import { type CardStorage, MAX_CRITERIA, MAX_CRITERION_LENGTH, type StoredCard } from "./cards.ts";
import { compose, type Letter, letters, type Mailer } from "./email.ts";
import { bad, readMessage, readName, text } from "./fields.ts";
import { answer, ApiError, type ApiRequest, type Log, networkOf, newId, ok, parseBody, type Reply } from "./http.ts";
import type { Payments } from "./payments.ts";

const HOUR_MS = 60 * 60 * 1000;
/** The requests of one task share a list in one DynamoDB item. */
export const MAX_REQUESTS_PER_CARD = 50;
/** A request nobody confirmed is forgotten after this. */
export const CONFIRM_TTL_MS = 48 * HOUR_MS;
export const REQUEST_LIMIT = { tries: 10, windowMs: HOUR_MS };
/** Each request sends one email to an address nobody has checked yet, so one address gets only a few a day. */
export const ADDRESS_LIMIT = { tries: 5, windowMs: 24 * HOUR_MS };

export interface BuyRequest {
  id: string;
  cardId: string;
  /** The account that held the task when the request was made. */
  ownerId: string;
  /** The task's title that day. */
  title: string;
  buyer: { name: string; email: string };
  message?: string;
  /** What the buyer needs the work to meet. */
  criteria: string[];
  offerUsd: number;
  /**
   * What the buyer's link ends in. Kept as it is, unlike other tokens, so later emails can link to
   * the same page. All it lets its holder do is see this request and pay for it.
   */
  buyerToken: string;
  createdAt: string;
  /** In seconds. Only a request waiting to be confirmed has one. */
  expiresAt?: number;
  confirmedAt?: string;
  /** Pittari's own check of each criterion, in order, from the upload named. Null means it couldn't tell. */
  checks?: { at: string; uploadId: string; results: (boolean | null)[] };
  /** The seller's approval to share this task with this buyer once they have paid. */
  acceptedAt?: string;
  declinedAt?: string;
  checkoutId?: string;
  paidAt?: string;
  deliveredAt?: string;
  paidOutAt?: string;
}

/** A message from before requests had criteria and an offer. */
export interface OldRequest {
  id: string;
  name: string;
  email: string;
  message: string;
  createdAt: string;
}

type Field = keyof BuyRequest;

export interface RequestStorage {
  /** Keeps a request until `expiresAt`, findable by its id and by the buyer's token. */
  create(request: BuyRequest, expiresAt: Date): Promise<void>;
  get(id: string): Promise<BuyRequest | null>;
  findByToken(token: string): Promise<BuyRequest | null>;
  /** Counts it on its task and keeps it for good. `full` when the task has `most` already, or is gone. */
  confirm(request: BuyRequest, at: Date, most: number): Promise<"confirmed" | "already" | "full">;
  /** A task's confirmed requests, oldest first, and the old messages it still holds. */
  forCard(cardId: string): Promise<{ ids: string[]; old: OldRequest[] }>;
  /**
   * Sets these fields, but only while every `unless` field is missing and every `given` field is there.
   * Null when that isn't so, or the request is gone.
   */
  change(id: string, fields: Partial<BuyRequest>, rule?: { unless?: Field[]; given?: Field[] }): Promise<BuyRequest | null>;
  /** Empties a request. DynamoDB clears it away. */
  drop(request: BuyRequest, at: Date): Promise<void>;
}

export interface RequestOptions {
  storage: RequestStorage;
  cards: Pick<CardStorage, "getCard">;
  accounts: Pick<AccountStorage, "allow" | "getSession" | "getUser" | "addProfile" | "queueAdd">;
  mailer: Mailer;
  /** Null until Stripe is set up. Buyers then can't pay yet. */
  payments: Payments | null;
  /** Where the links in emails open, for example https://app.pittari.com. */
  webUrl: string;
  /** Hears about every payment. */
  teamEmail?: string;
  log?: Log;
  now?: () => Date;
}

export type RequestStatus = "unconfirmed" | "open" | "checked" | "accepted" | "declined" | "paid" | "delivered" | "paid_out";

export function statusOf(r: BuyRequest): RequestStatus {
  if (r.paidOutAt) return "paid_out";
  if (r.deliveredAt) return "delivered";
  if (r.paidAt) return "paid";
  if (r.declinedAt) return "declined";
  if (r.acceptedAt) return "accepted";
  if (r.checks) return "checked";
  return r.confirmedAt ? "open" : "unconfirmed";
}

/** Each criterion with what Pittari found, or null where it hasn't looked or couldn't tell. */
const checked = (r: BuyRequest) => r.criteria.map((line, i) => ({ text: line, met: r.checks?.results[i] ?? null }));

/** A request as the task's owner sees it. */
export function sellerView(r: BuyRequest) {
  return {
    id: r.id,
    cardId: r.cardId,
    buyer: r.buyer,
    message: r.message ?? "",
    criteria: checked(r),
    offerUsd: r.offerUsd,
    status: statusOf(r),
    createdAt: r.confirmedAt ?? r.createdAt,
    checkedAt: r.checks?.at ?? null,
    acceptedAt: r.acceptedAt ?? null,
    declinedAt: r.declinedAt ?? null,
    paidAt: r.paidAt ?? null,
    paidOutAt: r.paidOutAt ?? null,
  };
}

const oldView = (r: OldRequest) => ({
  id: r.id,
  cardId: null,
  buyer: { name: r.name, email: r.email },
  message: r.message,
  criteria: [],
  offerUsd: null,
  status: "open" as const,
  createdAt: r.createdAt,
  checkedAt: null,
  acceptedAt: null,
  declinedAt: null,
  paidAt: null,
  paidOutAt: null,
});

function readCriteria(value: unknown): string[] {
  if (!Array.isArray(value) || value.length < 1 || value.length > MAX_CRITERIA) {
    throw new ApiError(400, `List 1 to ${MAX_CRITERIA} things the work has to meet.`);
  }
  return value.map((line, i) => text(line, `criteria[${i}]`, 1, MAX_CRITERION_LENGTH));
}

function readOffer(value: unknown): number {
  if (typeof value !== "number" || !Number.isInteger(value) || value < 1 || value > MAX_USD) {
    throw bad("offerUsd", `a whole number of dollars from 1 to ${MAX_USD}`);
  }
  return value;
}

export function createRequestApi(options: RequestOptions) {
  const { storage, cards, accounts, mailer, payments } = options;
  const webUrl = options.webUrl.replace(/\/+$/, "");
  const log = options.log ?? (() => {});
  const now = options.now ?? (() => new Date());

  const buyerUrl = (token: string) => `${webUrl}/r/${token}`;
  const taskUrl = (cardId: string) => `${webUrl}/c/${cardId}`;

  /** Sends one email. A failure is logged by its kind alone and never stops what caused it. */
  async function send(to: string | undefined, kind: keyof typeof letters, letter: Letter): Promise<boolean> {
    if (!to) return false;
    try {
      await mailer.send(compose(to, letter));
      return true;
    } catch (err) {
      log({ event: "email.failed", kind, error: String(err) });
      return false;
    }
  }

  /** A task anyone may see: one an account holds. */
  async function shown(cardId: string): Promise<{ stored: StoredCard; owner: UserRecord }> {
    const stored = await cards.getCard(cardId);
    const owner = stored && (await accounts.getUser(stored.ownerId));
    if (!stored || !owner?.profileId) throw new ApiError(404, "Task definition not found.");
    return { stored, owner };
  }

  async function create(req: ApiRequest, cardId: string): Promise<Reply> {
    const body = parseBody(req.body);
    const buyer = { name: readName(body.name), email: readEmail(body.email) };
    const criteria = readCriteria(body.criteria);
    const offerUsd = readOffer(body.offerUsd);
    const message = body.message == null || body.message === "" ? "" : readMessage(body.message);
    const at = now();
    // In this order, so a network that is already blocked can't use up an address's emails.
    const allowed =
      (await accounts.allow(`card-requests network ${networkOf(req.ip)}`, REQUEST_LIMIT, at)) &&
      (await accounts.allow(`card-requests address ${buyer.email}`, ADDRESS_LIMIT, at));
    if (!allowed) throw new ApiError(429, "Too many requests sent. Wait an hour, then try again.");
    const { stored } = await shown(cardId);
    if (stored.requestCount >= MAX_REQUESTS_PER_CARD) throw new ApiError(429, "You can't ask to buy this task right now.");

    const token = newId("rqt", 32);
    const request: BuyRequest = {
      id: newId("rq"),
      cardId,
      ownerId: stored.ownerId,
      title: stored.card.task.title,
      buyer,
      ...(message && { message }),
      criteria,
      offerUsd,
      buyerToken: token,
      createdAt: at.toISOString(),
    };
    await storage.create(request, new Date(at.getTime() + CONFIRM_TTL_MS));
    const letter = letters.confirmRequest({ title: request.title, offerUsd, url: buyerUrl(token) });
    if (!(await send(buyer.email, "confirmRequest", letter))) {
      await storage.drop(request, at);
      throw new ApiError(502, "We couldn't email you. Try again in a minute.");
    }
    // Who asked and what they wrote stay out of the logs.
    log({ event: "request.created", requestId: request.id, cardId });
    return { status: 201, body: {} };
  }

  /** The request a buyer's link is for. A link nobody confirmed in time is the same as no link. */
  async function byToken(token: string): Promise<BuyRequest> {
    const request = await storage.findByToken(token);
    const expired = request && !request.confirmedAt && (request.expiresAt ?? 0) * 1000 <= now().getTime();
    if (!request || expired) throw new ApiError(404, "Request not found.");
    return request;
  }

  /** A request as its buyer sees it: what they wrote, and nothing about the work until the seller accepts. */
  async function buyerView(r: BuyRequest) {
    const open = Boolean(r.acceptedAt);
    const stored = await cards.getCard(r.cardId);
    const owner = await accounts.getUser(r.ownerId);
    const status = statusOf(r);
    return {
      title: r.title,
      cardId: stored ? r.cardId : null,
      seller: owner ? shownAs(owner) : "",
      message: r.message ?? "",
      criteria: r.criteria.map((line, i) => ({ text: line, met: open ? (r.checks?.results[i] ?? null) : null })),
      offerUsd: r.offerUsd,
      status: status === "checked" ? "open" : status === "paid_out" ? "delivered" : status,
      verified: open && stored?.card.verified === true,
      canPay: open && !r.paidAt && payments !== null,
      createdAt: r.createdAt,
    };
  }

  async function confirm(token: string): Promise<Reply> {
    const request = await byToken(token);
    if (request.confirmedAt) return ok(await buyerView(request));
    const at = now();
    const result = await storage.confirm(request, at, MAX_REQUESTS_PER_CARD);
    if (result === "full") throw new ApiError(429, "You can't ask to buy this task right now.");
    const confirmed = { ...request, confirmedAt: at.toISOString() };
    if (result === "confirmed") {
      log({ event: "request.confirmed", requestId: request.id, cardId: request.cardId });
      const owner = await accounts.getUser(request.ownerId);
      // Only an address its owner has proved is theirs gets mail. The request is in the app either way.
      if (owner && isConfirmed(owner)) {
        await send(
          owner.email,
          "newRequest",
          letters.newRequest({
            title: request.title,
            offerUsd: request.offerUsd,
            buyer: request.buyer.name,
            criteria: request.criteria,
            requestId: request.id,
            url: taskUrl(request.cardId),
          }),
        );
      }
    }
    return ok(await buyerView(confirmed));
  }

  async function checkout(token: string): Promise<Reply> {
    const request = await byToken(token);
    if (!request.acceptedAt || request.declinedAt) throw new ApiError(409, "The seller hasn't accepted this request.");
    if (request.paidAt) throw new ApiError(409, "This request is already paid.");
    if (!payments) throw new ApiError(503, "Payment isn't available yet. Pittari will email you.");
    const page = await payments.checkout({
      requestId: request.id,
      amountUsd: request.offerUsd,
      title: request.title,
      buyerEmail: request.buyer.email,
      returnUrl: buyerUrl(token),
    });
    await storage.change(request.id, { checkoutId: page.id }, { unless: ["paidAt"] });
    log({ event: "request.checkout", requestId: request.id });
    return ok({ url: page.url });
  }

  /** Stripe's own call. Anything it says is believed only after `payments.read` has checked who sent it. */
  async function paid(req: ApiRequest): Promise<Reply> {
    if (!payments) throw new ApiError(404, "Not found.");
    const payment = await payments.read(req.body ?? "", req.signature, now());
    if (!payment) return ok({});
    const request = await storage.get(payment.requestId);
    if (!request || payment.amountUsd !== request.offerUsd) {
      log({ event: "payment.unmatched", requestId: payment.requestId, checkoutId: payment.checkoutId });
      return ok({});
    }
    const at = now().toISOString();
    const changed = await storage.change(request.id, { paidAt: at, checkoutId: payment.checkoutId }, { given: ["acceptedAt"], unless: ["paidAt"] });
    if (!changed) {
      // Stripe repeats a call it isn't sure arrived. A second payment for one request is another matter.
      const again = request.paidAt && request.checkoutId !== payment.checkoutId;
      log({ event: again ? "payment.duplicate" : "payment.repeated", requestId: request.id, checkoutId: payment.checkoutId });
      return ok({});
    }
    await accounts.queueAdd("paid", request.id);
    log({ event: "request.paid", requestId: request.id, amountUsd: request.offerUsd });
    const about = { title: request.title, offerUsd: request.offerUsd };
    const owner = await accounts.getUser(request.ownerId);
    await send(options.teamEmail, "paidTeam", letters.paidTeam({ ...about, requestId: request.id, url: `${webUrl}/admin` }));
    await send(owner?.email, "paidSeller", letters.paidSeller({ ...about, buyer: request.buyer.name, url: taskUrl(request.cardId) }));
    await send(request.buyer.email, "paidBuyer", letters.paidBuyer({ ...about, url: buyerUrl(request.buyerToken) }));
    return ok({});
  }

  const currentUser = (req: ApiRequest) => signedInUser(accounts, req, now());

  async function listFor(req: ApiRequest, cardId: string): Promise<Reply> {
    const user = await currentUser(req);
    const card = await cards.getCard(cardId);
    // Someone else's task and one that doesn't exist get the same answer.
    if (!card || card.ownerId !== user.id) throw new ApiError(404, "Task definition not found.");
    const { ids, old } = await storage.forCard(cardId);
    const found = await Promise.all(ids.map((id) => storage.get(id)));
    return ok([...old.map(oldView), ...found.filter((r) => r?.confirmedAt).map((r) => sellerView(r!))]);
  }

  /** One of the signed-in account's own requests. */
  async function mine(req: ApiRequest, id: string): Promise<BuyRequest> {
    const user = await currentUser(req);
    const request = await storage.get(id);
    if (!request?.confirmedAt || request.ownerId !== user.id) throw new ApiError(404, "Request not found.");
    return request;
  }

  async function accept(req: ApiRequest, id: string): Promise<Reply> {
    const request = await mine(req, id);
    if (request.acceptedAt) return ok(sellerView(request));
    if (request.declinedAt) throw new ApiError(409, "You declined this request.");
    if (!request.checks) throw new ApiError(409, "Upload the task first, so Pittari can check it.");
    const changed = await storage.change(id, { acceptedAt: now().toISOString() }, { given: ["checks"], unless: ["acceptedAt", "declinedAt"] });
    if (!changed) throw new ApiError(409, "This request changed. Reload the page.");
    log({ event: "request.accepted", requestId: id, userId: request.ownerId });
    const owner = await accounts.getUser(request.ownerId);
    await send(
      request.buyer.email,
      "accepted",
      letters.accepted({
        title: request.title,
        offerUsd: request.offerUsd,
        seller: owner ? shownAs(owner) : "The seller",
        url: buyerUrl(request.buyerToken),
      }),
    );
    return ok(sellerView(changed));
  }

  async function decline(req: ApiRequest, id: string): Promise<Reply> {
    const request = await mine(req, id);
    if (request.declinedAt) return ok(sellerView(request));
    const changed = await storage.change(id, { declinedAt: now().toISOString() }, { unless: ["declinedAt", "paidAt"] });
    if (!changed) throw new ApiError(409, "This request is already paid.");
    log({ event: "request.declined", requestId: id, userId: request.ownerId });
    await send(request.buyer.email, "declined", letters.declined({ title: request.title }));
    return ok(sellerView(changed));
  }

  /** What the CLI reads to check a task against a request. It names no buyer. */
  async function forCli(id: string): Promise<Reply> {
    const request = await storage.get(id);
    const card = request?.confirmedAt ? await cards.getCard(request.cardId) : null;
    if (!request || !card || request.declinedAt) throw new ApiError(404, "Request not found.");
    return ok({
      id: request.id,
      cardId: request.cardId,
      fingerprint: card.card.fingerprint,
      title: request.title,
      criteria: request.criteria,
      offerUsd: request.offerUsd,
      status: statusOf(request),
    });
  }

  async function route(req: ApiRequest): Promise<Reply> {
    const { method, path } = req;
    if (path === "/v1/stripe/webhook" && method === "POST") return paid(req);

    const open = /^\/v1\/public\/cards\/(tc_[0-9a-f]{24})\/requests$/.exec(path);
    if (open && method === "POST") return create(req, open[1]);

    const buyer = /^\/v1\/public\/requests\/(rqt_[\w-]{1,64})(\/confirm|\/checkout)?$/.exec(path);
    if (buyer && method === "GET" && !buyer[2]) return ok(await buyerView(await byToken(buyer[1])));
    if (buyer && method === "POST" && buyer[2] === "/confirm") return confirm(buyer[1]);
    if (buyer && method === "POST" && buyer[2] === "/checkout") return checkout(buyer[1]);

    const card = /^\/v1\/cards\/(tc_[0-9a-f]{24})\/requests$/.exec(path);
    if (card && method === "GET") return listFor(req, card[1]);

    const one = /^\/v1\/requests\/(rq_[\w-]{1,64})(\/accept|\/decline)?$/.exec(path);
    if (one && method === "GET" && !one[2]) return forCli(one[1]);
    if (one && method === "POST" && one[2] === "/accept") return accept(req, one[1]);
    if (one && method === "POST" && one[2] === "/decline") return decline(req, one[1]);

    throw new ApiError(404, "Not found.");
  }

  return answer(route, log);
}
