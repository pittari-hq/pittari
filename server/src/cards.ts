/**
 * Task definitions: short public summaries of work someone did with an AI coding agent. In code
 * one is still called a card.
 *
 * The CLI makes the cards and sends them here with no account. Whoever opens the claim link and
 * signs in gets them, and from then on anyone can read them and ask to buy the work behind one.
 * Every card is checked field by field, because anyone can call this. This file holds the rules;
 * `cardStorage.ts` does the talking to DynamoDB. The card and the calls are in docs/TASK_DEFINITION.md.
 */
import { type AccountStorage, shownAs, signedInUser, type UserRecord } from "./accounts.ts";
import {
  answer,
  ApiError,
  type ApiRequest,
  hash,
  type Log,
  networkOf,
  newId,
  ok,
  parseBody,
  type Reply,
} from "./http.ts";
import { LATEST_RUBRIC, MAX_BOUNTY_TITLE } from "./bounties.ts";
import { bad, matching, part, text, whole } from "./fields.ts";
import type { RequestStorage } from "./requests.ts";

const HOUR_MS = 60 * 60 * 1000;
export const CARD_SCHEMA = "pittari.task-definition/2";
/** Printed on every card. Whatever a card arrives with, this is what is kept, so a card can't carry a link. */
export const CARD_URL = "https://pittari.com";
export const CLAIM_TTL_MS = 7 * 24 * HOUR_MS;
export const MAX_CARDS_PER_CALL = 20;
/** A full call of the longest cards allowed is well under this. */
export const MAX_BODY_BYTES = 100 * 1024;
/** Reading an account's cards takes one read each, so this also caps what a public page can cost. */
export const MAX_CARDS_PER_ACCOUNT = 100;
export const MAX_CRITERIA = 12;
export const MAX_CRITERION_LENGTH = 160;
/** The most questions a rubric has, and so the most answers a card carries. */
export const MAX_RUBRIC_ANSWERS = 64;
const MAX_HOURS = 10_000;
const SCORE_NAMES = ["frontierScore", "difficulty", "specClarity", "verifiability", "completeness"] as const;

/** Anyone can send cards, so each network gets a few calls an hour, and all of them together a daily total. */
export const UPLOAD_LIMIT = { tries: 30, windowMs: HOUR_MS };
export const TOTAL_UPLOAD_LIMIT = { tries: 50_000, windowMs: 24 * HOUR_MS };

const CATEGORIES = ["feature", "bug fix", "refactor", "infrastructure", "data", "research", "other"] as const;

export interface TaskCard {
  schema: typeof CARD_SCHEMA;
  id: string;
  createdAt: string;
  task: {
    title: string;
    summary: string;
    category: (typeof CATEGORIES)[number];
    languages: string[];
    completed: boolean | null;
    /** What the finished work has to do. May be empty. */
    acceptanceCriteria: string[];
  };
  agent: {
    harness: string;
    harnessName: string;
    model: string;
    modelName: string;
  };
  work: {
    linesAdded: number;
    linesRemoved: number;
    filesTouched: number;
    commits: number;
    prompts: number;
    minutes: number;
    month: string;
  };
  /** Each 0 to 100, except hours: how long the work would take a person. */
  scores: {
    frontierScore: number;
    difficulty: number;
    specClarity: number;
    verifiability: number;
    completeness: number;
    hours: number;
  };
  /** The rubric the scores came from, and its answers. */
  rubric: { version: string; answers: Record<string, boolean | null> };
  counts: { corrections: number; interruptions: number; missedBugs: number };
  estimate: { lowUsd: number; highUsd: number };
  /** The bounty the task matched, if any. The title is kept as it was that day: bounties come and go. */
  bounty?: { id: string; title: string };
  /** A SHA-256 of the session the card came from. */
  fingerprint: string;
  /** Nothing sent here can set it: only Pittari's own check of the uploaded work does. */
  verified: boolean;
  reviewedBy: string;
  cliVersion: string;
  url: string;
}

/** The cards from one call, waiting for an account. */
export interface CardClaim {
  // Only the hash is kept, so reading the table is not enough to claim the cards.
  tokenHash: string;
  cardIds: string[];
  /** Empty once an account has them. From then on each card is kept under its own id. */
  cards: TaskCard[];
  createdAt: string;
  expiresAt: Date;
  /** The account that opened the claim link. Missing until then. */
  ownerId?: string;
}

/** A card an account holds. Only these are public. */
export interface StoredCard {
  card: TaskCard;
  ownerId: string;
  uploadedAt: string;
  requestCount: number;
}

export interface CardStorage {
  saveClaim(claim: CardClaim): Promise<void>;
  findClaim(tokenHash: string): Promise<CardClaim | null>;
  /**
   * Gives the claim's cards to this account, all or none, replacing any it already holds with the same id.
   * `taken` when another account has the claim or one of the card ids, `full` when the account
   * already holds more than `room` cards.
   */
  attach(claim: CardClaim, userId: string, at: Date, room: number): Promise<"attached" | "taken" | "full">;
  getCard(id: string): Promise<StoredCard | null>;
  /** Leaves out the ones that are gone. */
  getCards(ids: string[]): Promise<StoredCard[]>;
  /** Deletes the card and its requests. False when this account doesn't hold it. */
  deleteCard(id: string, userId: string, at: Date): Promise<boolean>;
  /**
   * Replaces a card with what Pittari's own check found. False unless this account still holds it
   * and it still has this fingerprint: the session that was checked.
   */
  setVerified(card: TaskCard, userId: string): Promise<boolean>;
  /** Takes the mark off again, for when the data it stood for is deleted. */
  clearVerified(id: string, userId: string): Promise<void>;
}

export interface CardOptions {
  storage: CardStorage;
  /** Sessions, accounts and the counting of tries, shared with the account API. */
  accounts: Pick<AccountStorage, "allow" | "getSession" | "getUser" | "addProfile" | "findByProfile">;
  /** Where claim links open, for example https://app.pittari.com. */
  webUrl: string;
  /** A task's requests go when it does. Missing where nothing takes requests. */
  requests?: Pick<RequestStorage, "forCard" | "get" | "drop">;
  log?: Log;
  now?: () => Date;
}

function yesNo(value: unknown, field: string): boolean | null {
  if (value !== true && value !== false && value !== null) throw bad(field, "true, false or null");
  return value;
}

function readBounty(value: unknown, field: string): NonNullable<TaskCard["bounty"]> {
  const bounty = part(value, field);
  return {
    id: matching(bounty.id, `${field}.id`, /^[a-z][a-z0-9_]{0,39}$/, "a bounty id"),
    title: text(bounty.title, `${field}.title`, 1, MAX_BOUNTY_TITLE),
  };
}

function readRubric(value: unknown, field: string): TaskCard["rubric"] {
  const rubric = part(value, field);
  const answers = part(rubric.answers, `${field}.answers`);
  const keys = Object.keys(answers);
  if (keys.length > MAX_RUBRIC_ANSWERS) throw bad(`${field}.answers`, `up to ${MAX_RUBRIC_ANSWERS} answers`);
  return {
    version: matching(rubric.version, `${field}.version`, /^[\w.-]{1,40}$/, "a version like 2026-12-15"),
    answers: Object.fromEntries(
      keys.map((key) => [
        matching(key, `${field}.answers`, /^[a-z][a-z0-9_]{0,39}$/, "keyed by question ids"),
        yesNo(answers[key], `${field}.answers.${key}`),
      ]),
    ),
  };
}

function hours(value: unknown, field: string): number {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0 || value > MAX_HOURS) {
    throw bad(field, `a number of hours from 0 to ${MAX_HOURS}`);
  }
  return Math.round(value * 10) / 10;
}

/** Each named field of `from`, checked as a whole number, and nothing else from it. */
function wholes<K extends string>(from: Record<string, unknown>, field: string, names: readonly K[], most?: number) {
  return Object.fromEntries(names.map((name) => [name, whole(from[name], `${field}.${name}`, most)])) as Record<
    K,
    number
  >;
}

const TOOL = /^[a-z0-9][a-z0-9._-]{0,39}$/;
const TOOL_RULE = "a short name in lowercase letters, numbers, dots, dashes and underscores";
const TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,9})?(Z|[+-]\d{2}:\d{2})$/;

/**
 * A card with every field checked against docs/TASK_DEFINITION.md. It is built from nothing, so a field
 * that isn't in the contract is never kept.
 */
export function readCard(value: unknown, field: string): TaskCard {
  const card = part(value, field);
  if (card.schema !== CARD_SCHEMA) throw bad(`${field}.schema`, `"${CARD_SCHEMA}"`);
  const createdAt = matching(card.createdAt, `${field}.createdAt`, TIME, "a time like 2026-12-14T19:02:11Z");
  if (Number.isNaN(Date.parse(createdAt))) throw bad(`${field}.createdAt`, "a time like 2026-12-14T19:02:11Z");

  const task = part(card.task, `${field}.task`);
  const { languages, completed, acceptanceCriteria } = task;
  if (!Array.isArray(languages) || languages.length > 3)
    throw bad(`${field}.task.languages`, "a list of up to 3 languages");
  if (!Array.isArray(acceptanceCriteria) || acceptanceCriteria.length > MAX_CRITERIA) {
    throw bad(`${field}.task.acceptanceCriteria`, `a list of up to ${MAX_CRITERIA} criteria`);
  }
  if (completed !== true && completed !== false && completed !== null) {
    throw bad(`${field}.task.completed`, "true, false or null");
  }
  const category = CATEGORIES.find((c) => c === task.category);
  if (!category) throw bad(`${field}.task.category`, `one of: ${CATEGORIES.join(", ")}`);

  const agent = part(card.agent, `${field}.agent`);
  const work = part(card.work, `${field}.work`);
  const estimate = wholes(part(card.estimate, `${field}.estimate`), `${field}.estimate`, ["lowUsd", "highUsd"]);
  if (estimate.lowUsd > estimate.highUsd) throw bad(`${field}.estimate.lowUsd`, "no more than highUsd");

  return {
    schema: CARD_SCHEMA,
    id: matching(card.id, `${field}.id`, /^tc_[0-9a-f]{24}$/, '"tc_" and 24 lowercase hex characters'),
    createdAt,
    task: {
      title: text(task.title, `${field}.task.title`, 1, 80),
      summary: text(task.summary, `${field}.task.summary`, 0, 240),
      category,
      languages: languages.map((language, i) => text(language, `${field}.task.languages[${i}]`, 1, 30)),
      completed,
      acceptanceCriteria: acceptanceCriteria.map((criterion, i) =>
        text(criterion, `${field}.task.acceptanceCriteria[${i}]`, 1, MAX_CRITERION_LENGTH),
      ),
    },
    agent: {
      harness: matching(agent.harness, `${field}.agent.harness`, TOOL, TOOL_RULE),
      harnessName: text(agent.harnessName, `${field}.agent.harnessName`, 1, 40),
      model: text(agent.model, `${field}.agent.model`, 1, 100),
      modelName: text(agent.modelName, `${field}.agent.modelName`, 1, 60),
    },
    work: {
      ...wholes(work, `${field}.work`, ["linesAdded", "linesRemoved", "filesTouched", "commits", "prompts", "minutes"]),
      month: matching(work.month, `${field}.work.month`, /^\d{4}-(0[1-9]|1[0-2])$/, "a month like 2026-11"),
    },
    scores: {
      ...wholes(part(card.scores, `${field}.scores`), `${field}.scores`, SCORE_NAMES, 100),
      hours: hours(part(card.scores, `${field}.scores`).hours, `${field}.scores.hours`),
    },
    rubric: readRubric(card.rubric, `${field}.rubric`),
    counts: wholes(part(card.counts, `${field}.counts`), `${field}.counts`, [
      "corrections",
      "interruptions",
      "missedBugs",
    ]),
    estimate,
    ...(card.bounty == null ? {} : { bounty: readBounty(card.bounty, `${field}.bounty`) }),
    fingerprint: matching(card.fingerprint, `${field}.fingerprint`, /^[0-9a-f]{64}$/, "a SHA-256 in lowercase hex"),
    // Whatever was sent. A card is its sender's own word until Pittari has checked it.
    verified: false,
    reviewedBy: matching(card.reviewedBy, `${field}.reviewedBy`, TOOL, TOOL_RULE),
    cliVersion: matching(card.cliVersion, `${field}.cliVersion`, /^[\w.+-]{1,32}$/, "a version like 0.2.0"),
    url: CARD_URL,
  };
}

const newestFirst = (a: StoredCard, b: StoredCard) =>
  b.uploadedAt.localeCompare(a.uploadedAt) || Date.parse(b.card.createdAt) - Date.parse(a.card.createdAt);

export function createCardApi(options: CardOptions) {
  const { storage, accounts, webUrl } = options;
  const log = options.log ?? (() => {});
  const now = options.now ?? (() => new Date());

  const currentUser = (req: ApiRequest) => signedInUser(accounts, req, now());

  async function upload(req: ApiRequest): Promise<Reply> {
    // Checked before the body is read as JSON, so a huge one costs nothing more.
    if (Buffer.byteLength(req.body ?? "") > MAX_BODY_BYTES) {
      throw new ApiError(413, `Send at most ${MAX_CARDS_PER_CALL} task definitions in one call.`);
    }
    const sent = parseBody(req.body).cards;
    if (!Array.isArray(sent) || sent.length < 1 || sent.length > MAX_CARDS_PER_CALL) {
      throw new ApiError(400, `cards must be a list of 1 to ${MAX_CARDS_PER_CALL} task definitions.`);
    }
    const cards = sent.map((card, i) => readCard(card, `cards[${i}]`));
    const cardIds = cards.map((card) => card.id);
    if (new Set(cardIds).size !== cardIds.length) throw new ApiError(400, "Each task definition needs a unique ID.");

    const at = now();
    // In this order, so a network that is already blocked can't use up everyone's total.
    const allowed =
      (await accounts.allow(`cards network ${networkOf(req.ip)}`, UPLOAD_LIMIT, at)) &&
      (await accounts.allow("cards total", TOTAL_UPLOAD_LIMIT, at));
    if (!allowed) throw new ApiError(429, "Too many task definitions sent. Wait a while, then try again.");

    const claimToken = newId("ccl", 24);
    await storage.saveClaim({
      tokenHash: hash(claimToken),
      cardIds,
      cards,
      createdAt: at.toISOString(),
      expiresAt: new Date(at.getTime() + CLAIM_TTL_MS),
    });
    log({ event: "cards.uploaded", count: cards.length });
    return {
      status: 201,
      body: { claimToken, claimUrl: `${webUrl}/claim/${claimToken}`, cardIds },
    };
  }

  // A claim link works once, and for 7 days at most. A link that was used, one that ran out and one that
  // never existed all get the same words, since DynamoDB deletes a claim some time after it ends.
  const expired = (status: 404 | 410) => new ApiError(status, "This link has expired.");

  /** The claim behind a link that hasn't run out. An account may already have it. */
  async function live(token: string): Promise<CardClaim> {
    const claim = await storage.findClaim(hash(token));
    if (!claim) throw expired(404);
    if (claim.expiresAt <= now()) throw expired(410);
    return claim;
  }

  /** The cards with these ids that this account holds right now. */
  async function held(ids: string[], userId: string): Promise<StoredCard[]> {
    const found = await storage.getCards(ids);
    return found.filter((c) => c.ownerId === userId).sort(newestFirst);
  }

  /** Only while nobody has claimed it. After that the cards are on a profile, and the link shows nothing. */
  async function showClaim(token: string): Promise<Reply> {
    const claim = await live(token);
    if (claim.ownerId) throw expired(410);
    return ok({ cards: claim.cards });
  }

  async function attach(req: ApiRequest, token: string): Promise<Reply> {
    const user = await currentUser(req);
    const claim = await live(token);
    const taken = new ApiError(409, "These task definitions already belong to another account.");
    if (claim.ownerId && claim.ownerId !== user.id) throw expired(410);
    // The same account sending this again (a retry) changes nothing, so a card deleted since doesn't come back.
    if (claim.ownerId)
      return ok({
        cards: (await held(claim.cardIds, user.id)).map((c) => c.card),
      });

    const full = new ApiError(
      409,
      `An account can hold ${MAX_CARDS_PER_ACCOUNT} task definitions. Delete some, then open this link again.`,
    );
    // A card that replaces one the account holds takes no room.
    const room = MAX_CARDS_PER_ACCOUNT - claim.cardIds.filter((id) => !user.cards?.has(id)).length;
    if ((user.cards?.size ?? 0) > room) throw full;
    const result = await storage.attach(claim, user.id, now(), room);
    if (result === "taken") throw taken;
    if (result === "full") throw full;
    log({ event: "cards.claimed", userId: user.id, count: claim.cards.length });
    return ok({ cards: claim.cards });
  }

  /** One of this account's cards. Someone else's card and one that doesn't exist get the same answer. */
  async function mine(req: ApiRequest, id: string): Promise<StoredCard> {
    const user = await currentUser(req);
    const card = await storage.getCard(id);
    if (!card || card.ownerId !== user.id) throw new ApiError(404, "Task definition not found.");
    return card;
  }

  async function remove(req: ApiRequest, id: string): Promise<Reply> {
    const { ownerId } = await mine(req, id);
    const { ids } = (await options.requests?.forCard(id)) ?? { ids: [] };
    const requests = (await Promise.all(ids.map((rq) => options.requests!.get(rq)))).filter((r) => r !== null);
    if (requests.some((r) => r.paidAt && !r.paidOutAt)) {
      throw new ApiError(409, "A buyer paid for this task. Delete it once you've been paid.");
    }
    // A finished sale stays on record. Every other request goes with the task.
    for (const r of requests) if (!r.paidAt) await options.requests!.drop(r, now());
    if (!(await storage.deleteCard(id, ownerId, now()))) throw new ApiError(404, "Task definition not found.");
    log({ event: "card.deleted", cardId: id, userId: ownerId });
    return ok({});
  }

  /** A card anyone may see: one an account holds. */
  async function shown(id: string): Promise<{ stored: StoredCard; owner: UserRecord }> {
    const stored = await storage.getCard(id);
    const owner = stored && (await accounts.getUser(stored.ownerId));
    if (!stored || !owner?.profileId) throw new ApiError(404, "Task definition not found.");
    return { stored, owner };
  }

  async function showCard(id: string): Promise<Reply> {
    const { stored, owner } = await shown(id);
    return ok({
      card: stored.card,
      owner: { profileId: owner.profileId, username: shownAs(owner) },
    });
  }

  async function showProfile(profileId: string): Promise<Reply> {
    const user = await accounts.findByProfile(profileId);
    if (!user) throw new ApiError(404, "Profile not found.");
    const cards = await held([...(user.cards ?? [])], user.id);
    return ok({
      profileId,
      username: shownAs(user),
      cards: cards.map((c) => c.card),
    });
  }

  async function route(req: ApiRequest): Promise<Reply> {
    const { method, path } = req;
    // The questions the CLI scores with. Anyone may read them, and asking sends nothing.
    if (path === "/v1/rubric" && method === "GET") return ok(LATEST_RUBRIC);
    if (path === "/v1/cards" && method === "POST") return upload(req);
    if (path === "/v1/cards" && method === "GET") {
      const user = await currentUser(req);
      const cards = await held([...(user.cards ?? [])], user.id);
      return ok(
        cards.map((c) => ({
          ...c.card,
          uploadedAt: c.uploadedAt,
          requestCount: c.requestCount,
        })),
      );
    }

    const claim = /^\/v1\/card-claims\/(ccl_[\w-]{1,64})(\/attach)?$/.exec(path);
    if (claim && method === "GET" && !claim[2]) return showClaim(claim[1]);
    if (claim && method === "POST" && claim[2]) return attach(req, claim[1]);

    const card = /^\/v1\/cards\/(tc_[0-9a-f]{24})$/.exec(path);
    if (card && method === "DELETE") return remove(req, card[1]);

    const open = /^\/v1\/public\/cards\/(tc_[0-9a-f]{24})$/.exec(path);
    if (open && method === "GET") return showCard(open[1]);

    const profile = /^\/v1\/public\/profiles\/(prf_[\w-]{1,64})$/.exec(path);
    if (profile && method === "GET") return showProfile(profile[1]);

    throw new ApiError(404, "Not found.");
  }

  return answer(route, log);
}
