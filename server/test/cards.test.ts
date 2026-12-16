import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import { Readable } from "node:stream";
import { test } from "node:test";
import { DynamoDBClient } from "@aws-sdk/client-dynamodb";
import { createAccountApi, type UserRecord } from "../src/accounts.ts";
import {
  type CardClaim,
  type CardRequest,
  type CardStorage,
  CLAIM_TTL_MS,
  createCardApi,
  MAX_BODY_BYTES,
  MAX_CARDS_PER_ACCOUNT,
  MAX_CARDS_PER_CALL,
  MAX_REQUESTS_PER_CARD,
  REQUEST_LIMIT,
  type StoredCard,
  UPLOAD_LIMIT,
} from "../src/cards.ts";
import { BOUNTIES, MAX_BOUNTIES, checkBounties } from "../src/bounties.ts";
import { cardStorage } from "../src/cardStorage.ts";
import { hash } from "../src/http.ts";
import { memory } from "./fake-accounts.ts";
import { CARD } from "./a-card.ts";

const PASSWORD = ["correct", "horse", "battery"].join(" ");
const HOUR_MS = 60 * 60 * 1000;


/** The card above with one thing changed. */
function card(change: (c: any) => void = () => {}) {
  const copy = structuredClone(CARD);
  change(copy);
  return copy;
}

/** A good card with its own id. */
const numbered = (n: number) => card((c) => (c.id = `tc_${String(n).padStart(24, "0")}`));

/** The card side of the DynamoDB table in memory. It changes the same accounts the account API reads. */
function cardMemory(users: Map<string, UserRecord>) {
  const claims = new Map<string, CardClaim>();
  const cards = new Map<string, StoredCard>();
  const requests = new Map<string, CardRequest[]>();
  const storage: CardStorage = {
    saveClaim: async (claim) => void claims.set(claim.tokenHash, claim),
    findClaim: async (tokenHash) => claims.get(tokenHash) ?? null,
    async attach(claim, userId, at, room) {
      const user = users.get(userId)!;
      const others = claim.cards.some((c) => cards.has(c.id) && cards.get(c.id)!.ownerId !== userId);
      if (claims.get(claim.tokenHash)!.ownerId || others) return "taken";
      if ((user.cards?.size ?? 0) > room) return "full";
      claims.set(claim.tokenHash, { ...claim, ownerId: userId, cards: [] });
      for (const c of claim.cards) {
        const requestCount = cards.get(c.id)?.requestCount ?? 0;
        cards.set(c.id, {
          card: c,
          ownerId: userId,
          uploadedAt: at.toISOString(),
          requestCount,
        });
      }
      users.set(userId, {
        ...user,
        cards: new Set([...(user.cards ?? []), ...claim.cardIds]),
      });
      return "attached";
    },
    getCard: async (id) => cards.get(id) ?? null,
    getCards: async (ids) => ids.flatMap((id) => cards.get(id) ?? []),
    async deleteCard(id, userId) {
      if (cards.get(id)?.ownerId !== userId) return false;
      cards.delete(id);
      requests.delete(id);
      const user = users.get(userId)!;
      users.set(userId, {
        ...user,
        cards: new Set([...(user.cards ?? [])].filter((held) => held !== id)),
      });
      return true;
    },
    async addRequest(cardId, request, most) {
      const held = cards.get(cardId);
      if (!held || held.requestCount >= most) return false;
      cards.set(cardId, { ...held, requestCount: held.requestCount + 1 });
      requests.set(cardId, [...(requests.get(cardId) ?? []), request]);
      return true;
    },
    getRequests: async (cardId) => requests.get(cardId) ?? [],
  };
  return { storage, claims, cards, requests };
}

function setup() {
  const accounts = memory();
  const store = cardMemory(accounts.users);
  const clock = { now: new Date("2026-12-14T12:00:00Z") };
  const lines: Record<string, unknown>[] = [];
  /** Limits that have run out, by the name they are counted under. */
  const usedUp = new Set<string>();
  const counted: string[] = [];
  const log = (line: Record<string, unknown>) => void lines.push(line);
  const accountApi = createAccountApi({
    storage: accounts.storage,
    google: null,
    now: () => clock.now,
    log,
    passwordCost: 4,
  });
  const cardApi = createCardApi({
    storage: store.storage,
    accounts: {
      ...accounts.storage,
      async allow(key, limit, now) {
        counted.push(key);
        return !usedUp.has(key) && accounts.storage.allow(key, limit, now);
      },
    },
    webUrl: "https://app.test",
    now: () => clock.now,
    log,
  });
  const call = (method: string, path: string, body?: unknown, token?: string, ip = "203.0.113.7") =>
    (path.startsWith("/v1/auth/") ? accountApi : cardApi)({
      method,
      path,
      body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
      authorization: token ? `Bearer ${token}` : undefined,
      ip,
    }) as Promise<{ status: number; body: any }>;
  /** A new account, as the token that signs it in. */
  const signUp = async (email: string) =>
    (
      await call("POST", "/v1/auth/register", {
        username: email.split("@")[0],
        email,
        password: PASSWORD,
      })
    ).body.accessToken as string;
  const send = (cards: unknown[] = [CARD], ip?: string) => call("POST", "/v1/cards", { cards }, undefined, ip);
  /** Sends the cards and gives them to this account, the way the CLI and then the claim page would. */
  async function give(token: string, cards: unknown[] = [CARD]) {
    const { body } = await send(cards);
    return call("POST", `/v1/card-claims/${body.claimToken}/attach`, undefined, token);
  }
  const ask = (id = CARD.id, over: object = {}, ip?: string) =>
    call(
      "POST",
      `/v1/public/cards/${id}/requests`,
      {
        name: "Kim Lee",
        email: "kim@buyer.test",
        message: "We'd like to license this.",
        ...over,
      },
      undefined,
      ip,
    );
  const pass = (ms: number) => void (clock.now = new Date(clock.now.getTime() + ms));
  return {
    ...store,
    users: accounts.users,
    clock,
    lines,
    usedUp,
    counted,
    call,
    signUp,
    send,
    give,
    ask,
    pass,
  };
}

test("takes cards with no account and keeps only the hash of the claim token", async () => {
  const t = setup();
  const second = numbered(2);
  const { status, body } = await t.send([CARD, second]);
  assert.equal(status, 201);
  assert.match(body.claimToken, /^ccl_[\w-]{32}$/);
  assert.equal(body.claimUrl, `https://app.test/claim/${body.claimToken}`);
  assert.deepEqual(body.cardIds, [CARD.id, second.id]);

  const [claim] = [...t.claims.values()];
  assert.equal(claim.tokenHash, hash(body.claimToken));
  assert.ok(!JSON.stringify(claim).includes(body.claimToken));
  assert.equal(claim.expiresAt.getTime() - t.clock.now.getTime(), CLAIM_TTL_MS);
  assert.equal(claim.ownerId, undefined);
});

test("hands anyone the rubric the CLI scores with, the same file the CLI ships", async () => {
  const t = setup();
  const { status, body } = await t.call("GET", "/v1/rubric");
  assert.equal(status, 200);
  const shipped = JSON.parse(readFileSync(new URL("../../cli/src/pittari/rubric.json", import.meta.url), "utf8"));
  const { bounties, ...rubric } = body;
  assert.deepEqual(rubric, shipped);
  assert.equal(body.schema, "pittari.rubric/1");
  assert.equal((await t.call("POST", "/v1/rubric", {})).status, 404);

  // The bounties go out in the same reply: what buyers want now, and what a matching task is worth.
  assert.deepEqual(bounties, BOUNTIES);
  for (const bounty of bounties) {
    assert.deepEqual(Object.keys(bounty).sort(), ["ask", "estimate", "id", "minFrontierScore", "title"]);
    assert.ok(bounty.estimate.lowUsd <= bounty.estimate.highUsd);
    // A bounty's question is asked beside the rubric's, so the two never share an id.
    assert.ok(!shipped.questions.some((q: { id: string }) => q.id === bounty.id));
  }
});

test("refuses a bounty list that would mislead or break a review", () => {
  const good = { id: "firmware", title: "Embedded firmware", ask: "Is it firmware?", estimate: { lowUsd: 100, highUsd: 400 } };
  assert.deepEqual(checkBounties([good]), [{ ...good, minFrontierScore: 0 }]);
  assert.deepEqual(checkBounties([]), []);
  const wrong: Array<[RegExp, unknown]> = [
    [/list/, { bounties: [good] }],
    [/list/, Array.from({ length: MAX_BOUNTIES + 1 }, (_, i) => ({ ...good, id: `b${i}` }))],
    [/id/, [{ ...good, id: "Not An Id" }]],
    [/twice/, [good, good]],
    [/title/, [{ ...good, title: "" }]],
    [/title/, [{ ...good, title: "two\nlines" }]],
    [/ask/, [{ ...good, ask: 5 }]],
    [/lowUsd/, [{ ...good, estimate: { lowUsd: 0, highUsd: 400 } }]],
    [/highUsd/, [{ ...good, estimate: { lowUsd: 500, highUsd: 400 } }]],
    [/lowUsd/, [{ ...good, estimate: "100 - 400" }]],
    [/minFrontierScore/, [{ ...good, minFrontierScore: 101 }]],
  ];
  for (const [message, list] of wrong) assert.throws(() => checkBounties(list), message);
});

test("keeps the bounty a card says it matched, and nothing else about it", async () => {
  const t = setup();
  const sent = structuredClone(CARD) as any;
  sent.bounty = { id: "embedded_firmware", title: "Embedded firmware", estimate: { lowUsd: 1, highUsd: 2 }, ask: "not kept" };
  await t.send([sent]);
  const [claim] = [...t.claims.values()];
  assert.deepEqual(claim.cards, [{ ...CARD, bounty: { id: "embedded_firmware", title: "Embedded firmware" } }]);

  for (const bounty of [{ id: "Not An Id", title: "x" }, { id: "firmware", title: "" }, { id: "firmware" }, "firmware"]) {
    const bad = structuredClone(CARD) as any;
    bad.bounty = bounty;
    const { status, body } = await t.send([bad]);
    assert.equal(status, 400);
    assert.match(body.error, /bounty/);
  }
});

test("keeps a good card as it was sent", async () => {
  const t = setup();
  const { body } = await t.send();
  assert.deepEqual((await t.call("GET", `/v1/card-claims/${body.claimToken}`)).body, { cards: [CARD] });
});

test("takes the least and the most a card may hold", async () => {
  const t = setup();
  const least = card((c) => {
    c.task = {
      title: "x",
      summary: "",
      category: "other",
      languages: [],
      completed: null,
      acceptanceCriteria: [],
    };
    for (const group of [c.work, c.scores, c.counts, c.estimate]) {
      for (const name of Object.keys(group)) if (name !== "month") group[name] = 0;
    }
    c.reviewedBy = "rules";
  });
  const most = card((c) => {
    c.id = `tc_${"f".repeat(24)}`;
    // An emoji is one character, however many bytes it takes.
    c.task.title = "🚀".repeat(80);
    c.task.summary = "x".repeat(240);
    c.task.languages = ["C++", "Objective-C", "F#"];
    c.task.completed = false;
    c.task.acceptanceCriteria = Array(12).fill("🚀".repeat(160));
    for (const name of Object.keys(c.scores)) c.scores[name] = 100;
    c.estimate = { lowUsd: 500, highUsd: 500 };
    c.createdAt = "2026-12-14T11:02:11.123456-08:00";
  });
  const { status, body } = await t.send([least, most]);
  assert.equal(status, 201);
  assert.deepEqual((await t.call("GET", `/v1/card-claims/${body.claimToken}`)).body.cards, [least, most]);
});

test("refuses every kind of bad card, and says which field without repeating it", async () => {
  const t = setup();
  const bad: [field: string, change: (c: any) => void][] = [
    ["schema", (c) => (c.schema = "pittari.task-definition/1")],
    // The format from before it was renamed.
    ["schema", (c) => (c.schema = "pittari.task-card/1")],
    ["schema", (c) => delete c.schema],
    ["id", (c) => (c.id = "tc_123")],
    ["id", (c) => (c.id = `tc_${"A".repeat(24)}`)],
    ["id", (c) => (c.id = `${CARD.id}/../x`)],
    ["createdAt", (c) => (c.createdAt = "yesterday")],
    ["createdAt", (c) => (c.createdAt = "2026-13-45T00:00:00Z")],
    ["createdAt", (c) => (c.createdAt = 1797274931)],
    ["task", (c) => (c.task = null)],
    ["task", (c) => (c.task = [])],
    ["task.title", (c) => (c.task.title = "")],
    ["task.title", (c) => (c.task.title = "   ")],
    ["task.title", (c) => (c.task.title = "x".repeat(81))],
    ["task.title", (c) => (c.task.title = 7)],
    ["task.title", (c) => (c.task.title = "Two\nlines")],
    ["task.title", (c) => (c.task.title = "Backwards \u202e text")],
    ["task.title", (c) => (c.task.title = "Half a character \ud83d")],
    ["task.summary", (c) => (c.task.summary = "x".repeat(241))],
    ["task.summary", (c) => delete c.task.summary],
    ["task.category", (c) => (c.task.category = "bugfix")],
    ["task.category", (c) => (c.task.category = ["feature"])],
    ["task.languages", (c) => (c.task.languages = ["Go", "Rust", "Zig", "C"])],
    ["task.languages", (c) => (c.task.languages = "TypeScript")],
    ["task.languages[1]", (c) => (c.task.languages = ["Go", ""])],
    ["task.languages[0]", (c) => (c.task.languages = ["x".repeat(31)])],
    ["task.completed", (c) => (c.task.completed = "yes")],
    ["task.completed", (c) => delete c.task.completed],
    ["task.acceptanceCriteria", (c) => delete c.task.acceptanceCriteria],
    ["task.acceptanceCriteria", (c) => (c.task.acceptanceCriteria = "It works")],
    ["task.acceptanceCriteria", (c) => (c.task.acceptanceCriteria = Array(13).fill("It works"))],
    ["task.acceptanceCriteria[1]", (c) => (c.task.acceptanceCriteria = ["It works", ""])],
    ["task.acceptanceCriteria[0]", (c) => (c.task.acceptanceCriteria = ["x".repeat(161)])],
    ["task.acceptanceCriteria[0]", (c) => (c.task.acceptanceCriteria = ["Two\nlines"])],
    ["task.acceptanceCriteria[0]", (c) => (c.task.acceptanceCriteria = [7])],
    ["agent", (c) => delete c.agent],
    ["agent.harness", (c) => (c.agent.harness = "Claude Code")],
    ["agent.harness", (c) => (c.agent.harness = "x".repeat(41))],
    ["agent.harnessName", (c) => (c.agent.harnessName = "")],
    ["agent.model", (c) => (c.agent.model = "x".repeat(101))],
    ["agent.modelName", (c) => (c.agent.modelName = null)],
    ["work", (c) => (c.work = 5)],
    ["work.linesAdded", (c) => (c.work.linesAdded = -1)],
    ["work.linesRemoved", (c) => delete c.work.linesRemoved],
    ["work.commits", (c) => (c.work.commits = 1.5)],
    ["work.minutes", (c) => (c.work.minutes = "212")],
    ["work.prompts", (c) => (c.work.prompts = 1e12)],
    ["work.month", (c) => (c.work.month = "2026-13")],
    ["work.month", (c) => (c.work.month = "Nov 2026")],
    ["scores.frontierScore", (c) => (c.scores.frontierScore = 101)],
    ["scores.difficulty", (c) => (c.scores.difficulty = -1)],
    ["scores.specClarity", (c) => delete c.scores.specClarity],
    ["scores.hours", (c) => (c.scores.hours = -1)],
    ["scores.hours", (c) => (c.scores.hours = "8")],
    ["scores.hours", (c) => (c.scores.hours = 1e9)],
    ["scores.verifiability", (c) => delete c.scores.verifiability],
    ["scores.completeness", (c) => (c.scores.completeness = 100.5)],
    ["rubric", (c) => delete c.rubric],
    ["rubric.version", (c) => (c.rubric.version = "has spaces")],
    ["rubric.answers", (c) => (c.rubric.answers = [true])],
    ["rubric.answers", (c) => (c.rubric.answers = { "Not An Id": true })],
    [
      "rubric.answers",
      (c) => (c.rubric.answers = Object.fromEntries(Array.from({ length: 65 }, (_, i) => [`q${i}`, true]))),
    ],
    ["rubric.answers.solved", (c) => (c.rubric.answers.solved = "yes")],
    // A score under the name it had before the rename doesn't count.
    ["scores.frontierScore", (c) => (c.scores = { ...c.scores, frontier: 82, frontierScore: undefined })],
    ["counts.missedBugs", (c) => (c.counts.missedBugs = 2.5)],
    ["counts.corrections", (c) => (c.counts.corrections = true)],
    ["estimate.lowUsd", (c) => (c.estimate.lowUsd = 271)],
    ["estimate.highUsd", (c) => (c.estimate.highUsd = 270.5)],
    ["estimate", (c) => (c.estimate = "75 - 270")],
    ["fingerprint", (c) => delete c.fingerprint],
    ["fingerprint", (c) => (c.fingerprint = "abc")],
    ["fingerprint", (c) => (c.fingerprint = CARD.fingerprint.toUpperCase())],
    ["fingerprint", (c) => (c.fingerprint = `${CARD.fingerprint}0`)],
    ["reviewedBy", (c) => (c.reviewedBy = "")],
    ["reviewedBy", (c) => (c.reviewedBy = "Claude Code!")],
    ["cliVersion", (c) => (c.cliVersion = "v 1")],
    ["cliVersion", (c) => delete c.cliVersion],
  ];
  for (const [field, change] of bad) {
    const sent = card(change);
    // The good card first, so one bad card is seen to refuse the whole call.
    const { status, body } = await t.send([numbered(1), sent]);
    assert.equal(status, 400, `${field}: ${JSON.stringify(sent)}`);
    assert.ok(body.error.startsWith(`cards[1].${field} must be `), `${field}: ${body.error}`);
  }
  assert.equal((await t.send(["a card"])).status, 400);
  assert.equal((await t.send([null])).status, 400);

  const loud = await t.send([card((c) => (c.task.title = "<script>alert(1)</script>".repeat(4)))]);
  assert.equal(loud.status, 400);
  assert.doesNotMatch(loud.body.error, /script|alert/);
  assert.equal(t.claims.size, 0);
});

test("keeps only the fields in the contract", async () => {
  const t = setup();
  const sent = card((c) => {
    c.sessionPath = "/Users/sam/.claude/projects/acme";
    c.task.repo = "github.com/acme/widgets";
    c.agent.apiKey = "not kept";
    c.work.files = ["src/secret.ts"];
    c.scores.extra = 5;
    c.counts.extra = 5;
    c.estimate.currency = "EUR";
    c.ownerId = "usr_someone";
    c.requestCount = 40;
  });
  await t.send([sent]);
  const [claim] = [...t.claims.values()];
  assert.deepEqual(claim.cards, [CARD]);
  assert.doesNotMatch(JSON.stringify(claim), /acme|not kept|secret|EUR|usr_someone/);
});

test("never takes a card's word that it was verified", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  const { body } = await t.send([card((c) => (c.verified = true))]);
  const link = `/v1/card-claims/${body.claimToken}`;
  assert.equal((await t.call("GET", link)).body.cards[0].verified, false);
  assert.equal((await t.call("POST", `${link}/attach`, undefined, sam)).body.cards[0].verified, false);
  assert.equal(t.cards.get(CARD.id)!.card.verified, false);
  assert.equal((await t.call("GET", `/v1/public/cards/${CARD.id}`)).body.card.verified, false);
  assert.equal((await t.call("GET", "/v1/cards", undefined, sam)).body[0].verified, false);

  // Left out, or not even true or false: the card still says false.
  for (const verified of [undefined, "true", 1]) {
    await t.send([card((c) => (c.verified = verified))]);
  }
  const waiting = [...t.claims.values()].flatMap((claim) => claim.cards);
  assert.deepEqual(
    waiting.map((c) => c.verified),
    [false, false, false],
  );
});

test("puts its own link on every card, whatever was sent", async () => {
  const t = setup();
  for (const url of ["https://evil.test/login", "javascript:alert(1)", 7, undefined]) {
    assert.equal((await t.send([card((c) => (c.url = url))])).status, 201);
  }
  assert.deepEqual(
    [...t.claims.values()].map((claim) => claim.cards[0].url),
    Array(4).fill("https://pittari.com"),
  );
});

test("takes 1 to 20 cards a call, each with its own id, in a body of limited size", async () => {
  const t = setup();
  const many = (n: number) => Array.from({ length: n }, (_, i) => numbered(i));
  assert.equal((await t.send(many(MAX_CARDS_PER_CALL))).status, 201);
  assert.equal((await t.send(many(MAX_CARDS_PER_CALL + 1))).status, 400);
  assert.equal((await t.send([])).status, 400);
  assert.equal((await t.send([CARD, CARD])).status, 400);
  assert.equal((await t.call("POST", "/v1/cards", { cards: CARD })).status, 400);
  assert.equal((await t.call("POST", "/v1/cards", {})).status, 400);
  assert.equal((await t.call("POST", "/v1/cards", "not json")).status, 400);
  assert.equal((await t.call("POST", "/v1/cards", "[]")).status, 400);

  const padded = JSON.stringify({
    cards: [CARD],
    padding: "x".repeat(MAX_BODY_BYTES),
  });
  assert.equal((await t.call("POST", "/v1/cards", padded)).status, 413);
  assert.equal(t.claims.size, 1);
});

test("a full call of the longest cards fits in the body limit", async () => {
  const t = setup();
  const longest = Array.from({ length: MAX_CARDS_PER_CALL }, (_, i) =>
    card((c) => {
      c.id = numbered(i).id;
      c.task.title = "🚀".repeat(80);
      c.task.summary = "🚀".repeat(240);
      c.task.languages = Array(3).fill("🚀".repeat(30));
      c.agent = {
        harness: "x".repeat(40),
        harnessName: "🚀".repeat(40),
        model: "🚀".repeat(100),
        modelName: "🚀".repeat(60),
      };
    }),
  );
  assert.equal((await t.send(longest)).status, 201);
});

test("a claim link shows the cards, gives them to one account, and has expired from then on", async () => {
  const t = setup();
  const { body } = await t.send([CARD, numbered(2)]);
  const link = `/v1/card-claims/${body.claimToken}`;
  assert.equal((await t.call("POST", `${link}/attach`)).status, 401);
  assert.equal((await t.call("POST", `${link}/attach`, undefined, "ses_made-up")).status, 401);

  const sam = await t.signUp("sam@x.com");
  const kim = await t.signUp("kim@x.com");
  // Until an account takes them, anyone with the link sees them, as often as they like.
  assert.deepEqual((await t.call("GET", link)).body, { cards: [CARD, numbered(2)] });
  assert.deepEqual((await t.call("GET", link)).body, { cards: [CARD, numbered(2)] });
  const mine = await t.call("POST", `${link}/attach`, undefined, sam);
  assert.equal(mine.status, 200);
  assert.deepEqual(mine.body, { cards: [CARD, numbered(2)] });
  // The same account sending it again (a retry) changes nothing.
  assert.equal((await t.call("POST", `${link}/attach`, undefined, sam)).body.cards.length, 2);

  // From then on the link has expired: for another account, for a visitor, and for the account that used it.
  const EXPIRED = { error: "This link has expired." };
  const refused = await t.call("POST", `${link}/attach`, undefined, kim);
  assert.equal(refused.status, 410);
  assert.deepEqual(refused.body, EXPIRED);
  assert.deepEqual((await t.call("GET", "/v1/cards", undefined, kim)).body, []);
  for (const who of [undefined, sam, kim]) {
    const old = await t.call("GET", link, undefined, who);
    assert.equal(old.status, 410);
    // Nothing about the cards or who has them.
    assert.deepEqual(old.body, EXPIRED);
  }

  // A link nobody made reads the same.
  const unknown = await t.call("GET", "/v1/card-claims/ccl_made-up");
  assert.equal(unknown.status, 404);
  assert.deepEqual(unknown.body, EXPIRED);
  assert.equal((await t.call("POST", "/v1/card-claims/ccl_made-up/attach", undefined, sam)).status, 404);
  // The claim page's old link shape belongs to uploads, not cards.
  assert.equal((await t.call("GET", `/v1/card-claims/clm_${"x".repeat(32)}`)).status, 404);
});

test("lists an account's cards newest first, with when they arrived and how many asked", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  await t.give(sam, [numbered(1)]);
  t.pass(60_000);
  await t.give(sam, [numbered(2)]);
  await t.ask(numbered(1).id);

  const { status, body } = await t.call("GET", "/v1/cards", undefined, sam);
  assert.equal(status, 200);
  assert.deepEqual(body, [
    { ...numbered(2), uploadedAt: "2026-12-14T12:01:00.000Z", requestCount: 0 },
    { ...numbered(1), uploadedAt: "2026-12-14T12:00:00.000Z", requestCount: 1 },
  ]);
});

test("sending a card again replaces the one the account has", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  await t.give(sam);
  await t.ask();
  t.pass(60_000);

  const again = await t.give(sam, [card((c) => (c.task.title = "Add offline sync, second try"))]);
  assert.equal(again.status, 200);
  const { body } = await t.call("GET", "/v1/cards", undefined, sam);
  assert.equal(body.length, 1);
  assert.equal(body[0].task.title, "Add offline sync, second try");
  assert.equal(body[0].uploadedAt, "2026-12-14T12:01:00.000Z");
  // What buyers already asked about it stays.
  assert.equal(body[0].requestCount, 1);
  assert.equal((await t.call("GET", `/v1/cards/${CARD.id}/requests`, undefined, sam)).body.length, 1);
});

test("nobody can take over a card by sending one with its id", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  const kim = await t.signUp("kim@x.com");
  await t.give(sam);

  const forged = await t.give(kim, [numbered(5), card((c) => (c.task.title = "Mine now"))]);
  assert.equal(forged.status, 409);
  assert.equal(t.cards.get(CARD.id)!.ownerId, [...t.users.values()].find((u) => u.email === "sam@x.com")!.id);
  assert.equal((await t.call("GET", `/v1/public/cards/${CARD.id}`)).body.card.task.title, CARD.task.title);
  // All or nothing: the other card in that call didn't go through either.
  assert.deepEqual((await t.call("GET", "/v1/cards", undefined, kim)).body, []);
  assert.equal((await t.call("GET", `/v1/public/cards/${numbered(5).id}`)).status, 404);
});

test("only the owner can delete a card or read its requests", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  const kim = await t.signUp("kim@x.com");
  await t.give(sam);
  await t.ask();
  const path = `/v1/cards/${CARD.id}`;
  const missing = `/v1/cards/${numbered(404).id}`;

  for (const [method, suffix] of [
    ["DELETE", ""],
    ["GET", "/requests"],
  ]) {
    assert.equal((await t.call(method, path + suffix)).status, 401);
    const theirs = await t.call(method, path + suffix, undefined, kim);
    assert.equal(theirs.status, 404);
    // Someone else's card and one that doesn't exist get the same answer.
    assert.deepEqual(theirs, await t.call(method, missing + suffix, undefined, kim));
  }
  assert.equal((await t.call("GET", "/v1/cards")).status, 401);
  assert.equal(t.cards.size, 1);

  const requests = await t.call("GET", `${path}/requests`, undefined, sam);
  assert.equal(requests.status, 200);
  assert.deepEqual(requests.body, [
    {
      id: requests.body[0].id,
      name: "Kim Lee",
      email: "kim@buyer.test",
      message: "We'd like to license this.",
      createdAt: "2026-12-14T12:00:00.000Z",
    },
  ]);
  assert.match(requests.body[0].id, /^req_/);
});

test("deleting a card takes it and its requests away everywhere", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  const { body } = await t.send([CARD, numbered(2)]);
  const link = `/v1/card-claims/${body.claimToken}`;
  await t.call("POST", `${link}/attach`, undefined, sam);
  await t.ask();
  const profileId = (await t.call("GET", "/v1/auth/me", undefined, sam)).body.profileId;

  const gone = await t.call("DELETE", `/v1/cards/${CARD.id}`, undefined, sam);
  assert.equal(gone.status, 200);
  assert.deepEqual(gone.body, {});
  assert.equal(t.requests.size, 0);
  assert.equal((await t.call("DELETE", `/v1/cards/${CARD.id}`, undefined, sam)).status, 404);
  assert.equal((await t.call("GET", `/v1/cards/${CARD.id}/requests`, undefined, sam)).status, 404);
  assert.equal((await t.call("GET", `/v1/public/cards/${CARD.id}`)).status, 404);
  assert.equal((await t.ask()).status, 404);
  assert.deepEqual(
    (await t.call("GET", "/v1/cards", undefined, sam)).body.map((c: any) => c.id),
    [numbered(2).id],
  );
  assert.equal((await t.call("GET", `/v1/public/profiles/${profileId}`)).body.cards.length, 1);

  // The old link doesn't bring it back, for its owner or anyone else.
  assert.deepEqual((await t.call("POST", `${link}/attach`, undefined, sam)).body.cards, [numbered(2)]);
  assert.equal((await t.call("GET", link)).status, 410);
  assert.doesNotMatch(JSON.stringify([...t.claims.values()]), /offline sync/);

  // Sent again, it starts over with no requests.
  await t.give(sam);
  assert.equal((await t.call("GET", `/v1/cards/${CARD.id}/requests`, undefined, sam)).body.length, 0);
});

test("only a card an account holds is public", async () => {
  const t = setup();
  const { body } = await t.send();
  const page = `/v1/public/cards/${CARD.id}`;
  assert.equal((await t.call("GET", page)).status, 404);
  assert.equal((await t.ask()).status, 404);

  const sam = await t.signUp("sam@x.com");
  await t.call("POST", `/v1/card-claims/${body.claimToken}/attach`, undefined, sam);
  const me = (await t.call("GET", "/v1/auth/me", undefined, sam)).body;
  const shown = await t.call("GET", page);
  assert.equal(shown.status, 200);
  assert.deepEqual(shown.body, {
    card: CARD,
    owner: { profileId: me.profileId, username: "sam" },
  });
  // The page names the profile, never the account or its email.
  assert.ok(!JSON.stringify(shown.body).includes(me.id) && !JSON.stringify(shown.body).includes(me.email));

  assert.equal((await t.call("GET", `/v1/public/cards/${numbered(404).id}`)).status, 404);
  assert.equal((await t.call("GET", "/v1/public/cards/tc_nope")).status, 404);
  assert.equal((await t.call("DELETE", page, undefined, sam)).status, 404);
});

test("an account from before usernames is shown under the name it signed up with", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  await t.give(sam);
  const me = (await t.call("GET", "/v1/auth/me", undefined, sam)).body;
  t.users.set(me.id, {
    ...t.users.get(me.id)!,
    username: undefined,
    name: "Sam Lee",
  });
  assert.equal((await t.call("GET", `/v1/public/cards/${CARD.id}`)).body.owner.username, "Sam Lee");
  assert.equal((await t.call("GET", `/v1/public/profiles/${me.profileId}`)).body.username, "Sam Lee");
});

test("a profile shows its account's cards, newest first, and nothing else about it", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  const kim = await t.signUp("kim@x.com");
  await t.give(sam, [numbered(1)]);
  t.pass(60_000);
  await t.give(sam, [numbered(2)]);
  await t.give(kim, [numbered(3)]);
  await t.ask(numbered(1).id);
  const me = (await t.call("GET", "/v1/auth/me", undefined, sam)).body;

  const { status, body } = await t.call("GET", `/v1/public/profiles/${me.profileId}`);
  assert.equal(status, 200);
  assert.deepEqual(body, {
    profileId: me.profileId,
    username: "sam",
    cards: [numbered(2), numbered(1)],
  });
  assert.doesNotMatch(JSON.stringify(body), /sam@|requestCount|uploadedAt|buyer\.test/);
  assert.ok(!JSON.stringify(body).includes(me.id));

  assert.equal((await t.call("GET", "/v1/public/profiles/prf_made-up")).status, 404);
  // An account's own id doesn't open its profile.
  assert.equal((await t.call("GET", `/v1/public/profiles/${me.id}`)).status, 404);
});

test("checks a buyer's request before keeping it", async () => {
  const t = setup();
  await t.give(await t.signUp("sam@x.com"));
  for (const over of [
    { name: "" },
    { name: "   " },
    { name: 7 },
    { name: "x".repeat(101) },
    { name: "Kim\nLee" },
    { email: "kim" },
    { email: "" },
    { email: `${"k".repeat(250)}@x.com` },
    { message: "" },
    { message: "  \n " },
    { message: "x".repeat(1001) },
    { message: ["hello"] },
    { message: "Reads \u202e backwards" },
    { message: "Bell \u0007" },
  ]) {
    assert.equal((await t.ask(CARD.id, over)).status, 400, JSON.stringify(over));
  }
  assert.equal(t.requests.size, 0);

  const kept = await t.ask(CARD.id, {
    name: " Kim Lee ",
    email: " Kim@Buyer.test ",
    message: "Hello.\r\n\r\nCan we talk?  ",
    extra: "not kept",
  });
  assert.equal(kept.status, 201);
  assert.deepEqual(kept.body, {});
  const [request] = t.requests.get(CARD.id)!;
  assert.deepEqual(request, {
    id: request.id,
    name: "Kim Lee",
    email: "kim@buyer.test",
    message: "Hello.\n\nCan we talk?",
    createdAt: "2026-12-14T12:00:00.000Z",
  });
});

test("keeps at most 50 requests for a card", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  await t.give(sam);
  for (let i = 0; i < MAX_REQUESTS_PER_CARD; i++) {
    assert.equal((await t.ask(CARD.id, {}, `198.51.100.${i}`)).status, 201);
  }
  assert.equal((await t.ask(CARD.id, {}, "192.0.2.1")).status, 429);
  assert.equal(
    (await t.call("GET", `/v1/cards/${CARD.id}/requests`, undefined, sam)).body.length,
    MAX_REQUESTS_PER_CARD,
  );
  assert.equal((await t.call("GET", "/v1/cards", undefined, sam)).body[0].requestCount, MAX_REQUESTS_PER_CARD);
});

test("stops one network sending requests without end", async () => {
  const t = setup();
  await t.give(await t.signUp("sam@x.com"));
  for (let i = 0; i < REQUEST_LIMIT.tries; i++) assert.equal((await t.ask()).status, 201);
  assert.equal((await t.ask()).status, 429);
  // A request that fails its checks doesn't count, and another network isn't held up.
  assert.equal((await t.ask(CARD.id, { email: "nope" }, "198.51.100.1")).status, 400);
  assert.equal((await t.ask(CARD.id, {}, "198.51.100.1")).status, 201);
  t.pass(REQUEST_LIMIT.windowMs);
  assert.equal((await t.ask()).status, 201);
});

test("stops one network sending cards without end, and everyone together at a daily total", async () => {
  const t = setup();
  for (let i = 0; i < UPLOAD_LIMIT.tries; i++) assert.equal((await t.send()).status, 201);
  assert.equal((await t.send()).status, 429);
  // An IPv6 network is its /64, as everywhere else.
  assert.equal((await t.send([CARD], "2001:db8:1:2::1")).status, 201);
  t.pass(UPLOAD_LIMIT.windowMs);
  assert.equal((await t.send()).status, 201);

  // A bad card isn't counted.
  t.counted.length = 0;
  await t.send([card((c) => (c.id = "nope"))]);
  assert.deepEqual(t.counted, []);
  await t.send([CARD], "2001:db8:1:2::2");
  assert.deepEqual(t.counted, ["cards network 2001:db8:1:2", "cards total"]);

  t.usedUp.add("cards total");
  const before = t.claims.size;
  assert.equal((await t.send([CARD], "198.51.100.9")).status, 429);
  assert.equal(t.claims.size, before);
});

test("unclaimed cards are gone after 7 days", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  const first = (await t.send([numbered(1)])).body.claimToken;
  const second = (await t.send([numbered(2)])).body.claimToken;

  t.pass(CLAIM_TTL_MS - 1000);
  assert.equal((await t.call("GET", `/v1/card-claims/${first}`)).status, 200);
  assert.equal((await t.call("POST", `/v1/card-claims/${first}/attach`, undefined, sam)).status, 200);

  t.pass(1000);
  const late = await t.call("GET", `/v1/card-claims/${second}`);
  assert.equal(late.status, 410);
  assert.deepEqual(late.body, { error: "This link has expired." });
  assert.equal((await t.call("POST", `/v1/card-claims/${second}/attach`, undefined, sam)).status, 410);
  assert.equal((await t.call("GET", `/v1/public/cards/${numbered(2).id}`)).status, 404);
  // A card that was claimed in time stays.
  assert.equal((await t.call("GET", `/v1/public/cards/${numbered(1).id}`)).status, 200);
  assert.equal((await t.call("GET", "/v1/cards", undefined, sam)).body.length, 1);
});

test("an account holds at most 100 cards", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  for (let i = 0; i < MAX_CARDS_PER_ACCOUNT / MAX_CARDS_PER_CALL; i++) {
    const cards = Array.from({ length: MAX_CARDS_PER_CALL }, (_, n) => numbered(i * MAX_CARDS_PER_CALL + n));
    assert.equal((await t.give(sam, cards)).status, 200);
    t.pass(HOUR_MS);
  }
  const over = await t.give(sam, [numbered(1000)]);
  assert.equal(over.status, 409);
  assert.match(over.body.error, /100 task definitions/);
  // One that replaces a card takes no room.
  assert.equal((await t.give(sam, [numbered(0)])).status, 200);
  await t.call("DELETE", `/v1/cards/${numbered(1).id}`, undefined, sam);
  assert.equal((await t.give(sam, [numbered(1000)])).status, 200);
  assert.equal((await t.call("GET", "/v1/cards", undefined, sam)).body.length, MAX_CARDS_PER_ACCOUNT);
});

test("an account from before profiles can claim cards and gets a profile for them", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  const [user] = [...t.users.values()];
  t.users.set(user.id, { ...user, profileId: undefined });

  assert.equal((await t.give(sam)).status, 200);
  const { owner } = (await t.call("GET", `/v1/public/cards/${CARD.id}`)).body;
  assert.match(owner.profileId, /^prf_/);
  assert.equal((await t.call("GET", `/v1/public/profiles/${owner.profileId}`)).body.cards.length, 1);
});

test("logs ids and counts, never what a card or a request says", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  await t.give(sam, [CARD, numbered(2)]);
  await t.ask();
  await t.call("DELETE", `/v1/cards/${CARD.id}`, undefined, sam);
  await t.send([card((c) => (c.task.title = ""))]);

  const events = t.lines.map((line) => line.event);
  assert.deepEqual(events, ["account.created", "cards.uploaded", "cards.claimed", "card.requested", "card.deleted"]);
  assert.deepEqual(t.lines[1], { event: "cards.uploaded", count: 2 });
  assert.doesNotMatch(JSON.stringify(t.lines), /offline sync|Kim Lee|buyer\.test|license this|sam@|\/claim\//);
});

test("answers nothing else", async () => {
  const t = setup();
  const sam = await t.signUp("sam@x.com");
  for (const [method, path] of [
    ["PUT", "/v1/cards"],
    ["GET", `/v1/cards/${CARD.id}`],
    ["POST", `/v1/cards/${CARD.id}/requests`],
    ["GET", `/v1/public/cards/${CARD.id}/requests`],
    ["GET", "/v1/public/cards"],
    ["GET", "/v1/public/profiles"],
    ["POST", "/v1/card-claims"],
  ]) {
    assert.equal((await t.call(method, path, undefined, sam)).status, 404, `${method} ${path}`);
  }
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
          response: {
            statusCode: state.status,
            headers: { "content-type": "application/x-amz-json-1.0" },
            body,
          },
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
  return {
    storage: cardStorage({ table: "records", dynamo: client }),
    sent,
    state,
    refuse,
  };
}

const CLAIM: CardClaim = {
  tokenHash: "abc",
  cardIds: [CARD.id],
  cards: [CARD as unknown as CardClaim["cards"][number]],
  createdAt: "2026-12-14T12:00:00.000Z",
  expiresAt: new Date("2026-12-21T12:00:00Z"),
};

test("in DynamoDB, a claim's cards move to the account in one step", async () => {
  const t = dynamo();
  assert.equal(await t.storage.attach(CLAIM, "usr_1", new Date("2026-12-14T12:00:00Z"), 99), "attached");
  assert.equal(t.sent.length, 1);
  assert.equal(t.sent[0].call, "TransactWriteItems");
  const [claim, card, user] = t.sent[0].body.TransactItems.map((item: any) => item.Update);
  assert.deepEqual([claim.Key.id.S, card.Key.id.S, user.Key.id.S], ["cardclaim#abc", `card#${CARD.id}`, "usr_1"]);
  // Only an unclaimed claim, and only a card that nobody else holds.
  assert.equal(claim.ConditionExpression, "attribute_exists(id) AND attribute_not_exists(ownerId)");
  assert.equal(card.ConditionExpression, "attribute_not_exists(ownerId) OR ownerId = :user");
  assert.deepEqual(claim.ExpressionAttributeValues[":none"], { L: [] });
  assert.deepEqual(user.ExpressionAttributeValues, {
    ":ids": { SS: [CARD.id] },
    ":room": { N: "99" },
  });
  assert.equal(card.ExpressionAttributeValues[":card"].M.task.M.title.S, CARD.task.title);
});

test("in DynamoDB, tells a claim someone else has from an account that is full", async () => {
  const t = dynamo();
  const attach = () => t.storage.attach(CLAIM, "usr_1", new Date(), 99);
  t.refuse("ConditionalCheckFailed", "None", "None");
  assert.equal(await attach(), "taken");
  t.refuse("None", "ConditionalCheckFailed", "None");
  assert.equal(await attach(), "taken");
  t.refuse("None", "None", "ConditionalCheckFailed");
  assert.equal(await attach(), "full");
  // Anything else is a fault, not an answer.
  t.refuse("None", "TransactionConflict", "None");
  await assert.rejects(attach(), { name: "TransactionCanceledException" });
});

test("in DynamoDB, a deleted card is emptied at once and reads as gone", async () => {
  const t = dynamo();
  assert.equal(await t.storage.deleteCard(CARD.id, "usr_1", new Date("2026-12-14T12:00:00Z")), true);
  const [card, requests, user] = t.sent[0].body.TransactItems.map((item: any) => item.Update);
  assert.equal(card.ConditionExpression, "ownerId = :user");
  assert.match(card.UpdateExpression, /^SET expiresAt = :now REMOVE #card, ownerId/);
  assert.equal(requests.Key.id.S, `cardrequests#${CARD.id}`);
  assert.equal(requests.UpdateExpression, "SET expiresAt = :now REMOVE #requests");
  assert.deepEqual(user.ExpressionAttributeValues, {
    ":ids": { SS: [CARD.id] },
  });

  // What is left until DynamoDB clears it away.
  t.state.reply = {
    Item: { id: { S: `card#${CARD.id}` }, expiresAt: { N: "1797249600" } },
  };
  assert.equal(await t.storage.getCard(CARD.id), null);
  assert.deepEqual(await t.storage.getCards([CARD.id, numbered(2).id]), []);

  t.refuse("ConditionalCheckFailed", "None", "None");
  assert.equal(await t.storage.deleteCard(CARD.id, "usr_2", new Date()), false);
});

test("in DynamoDB, a request is counted on its card in the same step, up to the cap", async () => {
  const t = dynamo();
  const request = {
    id: "req_1",
    name: "Kim Lee",
    email: "kim@buyer.test",
    message: "Hello",
    createdAt: "2026-12-14T12:00:00.000Z",
  };
  assert.equal(await t.storage.addRequest(CARD.id, request, 50), true);
  const [card, requests] = t.sent[0].body.TransactItems.map((item: any) => item.Update);
  assert.equal(card.UpdateExpression, "ADD requestCount :one");
  assert.match(card.ConditionExpression, /^attribute_exists\(ownerId\) AND .*requestCount < :most/);
  assert.deepEqual(card.ExpressionAttributeValues[":most"], { N: "50" });
  assert.equal(requests.ExpressionAttributeValues[":new"].L[0].M.email.S, "kim@buyer.test");

  t.refuse("ConditionalCheckFailed", "None");
  assert.equal(await t.storage.addRequest(CARD.id, request, 50), false);
});

test("in DynamoDB, unclaimed cards carry the time they expire", async () => {
  const t = dynamo();
  await t.storage.saveClaim(CLAIM);
  const { Item, ConditionExpression } = t.sent[0].body;
  assert.equal(t.sent[0].call, "PutItem");
  assert.equal(Item.id.S, "cardclaim#abc");
  assert.deepEqual(Item.expiresAt, {
    N: String(CLAIM.expiresAt.getTime() / 1000),
  });
  assert.equal(ConditionExpression, "attribute_not_exists(id)");

  t.state.reply = { Item };
  const found = await t.storage.findClaim("abc");
  assert.deepEqual(found, CLAIM);
});
