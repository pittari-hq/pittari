import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import {
  CLAIM_TTL_MS,
  CONFIRM_TTL_MS,
  DEMO_GOOGLE_EMAIL,
  MockBackend,
  resetMockState,
  STATE_KEY,
} from "../api/mockBackend";
import { readTaskCard, readTaskCards, servedCard } from "../api/taskCard";
import type { CardRequestInput, TaskCard as Card } from "../api/types";
import { AppRoutes } from "../App";
import { criteriaCount, TaskCard } from "../components/TaskCard";
import { BOUNTIES } from "../data/bounties";
import { DEMO_CARDS } from "../data/demoCards";
import { DATA_TYPES, INDUSTRIES } from "../data/quoteRequest";
import { POLICY_DOCUMENTS, POLICY_VERSIONS } from "../legal/policies";
import { downloadCardPngs, pngName, wrapLines } from "../lib/cardImage";
import { AGENT_PROMPT, INSTALL_COMMAND } from "../lib/cli";
import { formatUsd } from "../lib/money";
import { SCORE_LABELS } from "../lib/scores";
import { FAQS } from "../pages/FaqPage";
import { formatUsdRange } from "../lib/money";
import { QUOTE_REQUESTED } from "../pages/HowItWorksPage";

const POLICIES = {
  usageAgreementVersion: POLICY_VERSIONS.usageAgreement,
  privacyPolicyVersion: POLICY_VERSIONS.privacyPolicy,
  sellerLicensingVersion: POLICY_VERSIONS.sellerLicensing,
};

// jsdom has no canvas, so the drawing itself is checked in a browser. Its parts that only work on text run here.
vi.mock("../lib/cardImage", async (original) => ({
  ...(await original<typeof import("../lib/cardImage")>()),
  downloadCardPngs: vi.fn(async () => {}),
}));

const PASSWORD = "password123";
const [OFFLINE_SYNC, RATE_LIMITER] = DEMO_CARDS;

/** The JSON a `pittari continue --local-preview` link carries after `#cards=`. */
const fragment = (body: unknown) =>
  btoa(String.fromCharCode(...new TextEncoder().encode(JSON.stringify(body))))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");

/** A signed-in account that has seen how it works and accepted the agreements. */
async function account(
  backend: MockBackend,
  email = "sam@example.com",
  username = "sam-rivera",
) {
  await backend.register({ username, email, password: PASSWORD });
  await backend.completeTutorial();
  return backend.acceptPolicies(POLICIES);
}

/** What the CLI and a claim link do: upload cards, then add them to the signed-in account. */
async function addCards(backend: MockBackend, cards: Card[] = DEMO_CARDS) {
  const { claimToken } = await backend.uploadCards({ cards });
  await backend.attachCardClaim(claimToken);
  return claimToken;
}

const titles = (cards: Card[]) => cards.map((card) => card.task.title);

/** What a made-up buyer asks for. */
const ASK: CardRequestInput = {
  name: "Kim Lee",
  email: "kim@lab.example",
  criteria: ["Syncs after a week offline", "Has tests for merge conflicts"],
  offerUsd: 1200,
  message: "We'd like this one.",
};

/**
 * What a buyer does: send a request, then open the link in the email, which confirms it.
 * Gives back that link's token, and the id the seller's commands take.
 */
async function ask(
  backend: MockBackend,
  cardId: string,
  input: Partial<CardRequestInput> = {},
) {
  await backend.sendCardRequest(cardId, { ...ASK, ...input });
  const token = backend.latestRequestPath(cardId)!.split("/").pop()!;
  await backend.confirmBuyerRequest(token);
  const saved = JSON.parse(localStorage.getItem(STATE_KEY)!) as {
    buyRequests: Record<string, { id: string; token: string }>;
  };
  const { id } = Object.values(saved.buyRequests).find(
    (r) => r.token === token,
  )!;
  return { token, id };
}

/** The demo's one admin: its made-up Google account. */
async function adminAccount(backend: MockBackend) {
  await backend.completeGoogleSignIn({ code: "demo", state: null });
}

describe("task cards", () => {
  it("fits a picture's text to its lines and names its file after the title", () => {
    // Every character 10 wide: 12 fit on a line.
    const measure = (text: string) => text.length * 10;
    expect(wrapLines(measure, "Add offline sync to notes", 120, 3)).toEqual([
      "Add offline",
      "sync to",
      "notes",
    ]);
    // Past the last line it ends in an ellipsis, still inside the width.
    const cut = wrapLines(measure, "Add offline sync to the notes app", 120, 2);
    expect(cut).toEqual(["Add offline", "sync to the…"]);
    expect(cut.every((line) => measure(line) <= 120)).toBe(true);
    // One word wider than the line still gets a line of its own.
    expect(wrapLines(measure, "internationalization", 120, 3)).toEqual([
      "internationalization",
    ]);
    expect(wrapLines(measure, "", 120, 3)).toEqual([]);

    expect(pngName(OFFLINE_SYNC)).toMatch(
      /^pittari-[a-z0-9]+(-[a-z0-9]+)*\.png$/,
    );
    expect(
      pngName({
        ...OFFLINE_SYNC,
        task: { ...OFFLINE_SYNC.task, title: "Fix: rate limiter (v2)!" },
      }),
    ).toBe("pittari-fix-rate-limiter-v2.png");
    expect(
      pngName({
        ...OFFLINE_SYNC,
        task: { ...OFFLINE_SYNC.task, title: "日本語" },
      }),
    ).toBe(`pittari-${OFFLINE_SYNC.id}.png`);
  });

  it("has 4 to 6 demo cards that follow every rule, from several agents", () => {
    expect(DEMO_CARDS.length).toBeGreaterThanOrEqual(4);
    expect(DEMO_CARDS.length).toBeLessThanOrEqual(6);
    for (const card of DEMO_CARDS) expect(readTaskCard(card)).toEqual(card);
    expect(new Set(DEMO_CARDS.map((card) => card.id)).size).toBe(
      DEMO_CARDS.length,
    );
    expect(new Set(DEMO_CARDS.map((card) => card.agent.harnessName))).toEqual(
      new Set(["Claude Code", "Codex", "hermes"]),
    );
    expect(new Set(DEMO_CARDS.map((card) => card.agent.modelName))).toEqual(
      new Set(["Opus 5.5", "GPT-6.2 Astra", "GLM-5.4"]),
    );
    expect(DEMO_CARDS.every((card) => card.verified === false)).toBe(true);
  });

  it("refuses a card that breaks a rule", () => {
    const broken: Array<(card: Card) => unknown> = [
      (card) => ({ ...card, schema: "pittari.task-definition/1" }),
      // The format from before it was renamed.
      (card) => ({ ...card, schema: "pittari.task-card/1" }),
      (card) => ({ ...card, id: "tc_123" }),
      (card) => ({ ...card, id: card.id.toUpperCase() }),
      (card) => ({ ...card, createdAt: "yesterday" }),
      (card) => ({ ...card, task: { ...card.task, title: "" } }),
      (card) => ({ ...card, task: { ...card.task, title: "x".repeat(81) } }),
      (card) => ({ ...card, task: { ...card.task, summary: "x".repeat(241) } }),
      (card) => ({ ...card, task: { ...card.task, category: "chore" } }),
      (card) => ({
        ...card,
        task: { ...card.task, languages: ["Go", "Rust", "C", "Zig"] },
      }),
      (card) => ({ ...card, task: { ...card.task, completed: "yes" } }),
      (card) => ({
        ...card,
        task: { ...card.task, acceptanceCriteria: undefined },
      }),
      (card) => ({
        ...card,
        task: { ...card.task, acceptanceCriteria: "It works" },
      }),
      (card) => ({
        ...card,
        task: { ...card.task, acceptanceCriteria: Array(13).fill("It works") },
      }),
      (card) => ({
        ...card,
        task: { ...card.task, acceptanceCriteria: ["It works", ""] },
      }),
      (card) => ({
        ...card,
        task: { ...card.task, acceptanceCriteria: ["x".repeat(161)] },
      }),
      (card) => ({ ...card, agent: { ...card.agent, harnessName: "" } }),
      (card) => ({ ...card, work: { ...card.work, linesAdded: -1 } }),
      (card) => ({ ...card, work: { ...card.work, commits: 1.5 } }),
      (card) => ({ ...card, work: { ...card.work, month: "2026-13" } }),
      (card) => ({ ...card, scores: { ...card.scores, frontierScore: 101 } }),
      (card) => ({ ...card, scores: { ...card.scores, difficulty: "60" } }),
      (card) => ({ ...card, scores: { ...card.scores, hours: -1 } }),
      (card) => ({ ...card, scores: { ...card.scores, hours: "8" } }),
      (card) => ({ ...card, scores: { ...card.scores, completeness: 101 } }),
      (card) => ({
        ...card,
        scores: { ...card.scores, verifiability: undefined },
      }),
      (card) => ({ ...card, rubric: undefined }),
      (card) => ({
        ...card,
        rubric: { ...card.rubric, version: "has spaces" },
      }),
      (card) => ({
        ...card,
        rubric: { ...card.rubric, answers: { "Not An Id": true } },
      }),
      (card) => ({
        ...card,
        rubric: { ...card.rubric, answers: { solved: "yes" } },
      }),
      // A score under the name it had before the rename doesn't count.
      (card) => ({
        ...card,
        scores: { ...card.scores, frontier: 68, frontierScore: undefined },
      }),
      (card) => ({ ...card, counts: { ...card.counts, missedBugs: -2 } }),
      (card) => ({ ...card, estimate: { lowUsd: 300, highUsd: 270 } }),
      (card) => ({ ...card, estimate: { lowUsd: 75.5, highUsd: 270 } }),
      (card) => ({ ...card, fingerprint: card.fingerprint.slice(1) }),
      (card) => ({ ...card, fingerprint: "g".repeat(64) }),
      (card) => ({ ...card, scores: undefined }),
      () => null,
      () => "card",
    ];
    for (const [i, breakIt] of broken.entries())
      expect(() => readTaskCard(breakIt(OFFLINE_SYNC)), String(i)).toThrow();
  });

  it("keeps only the listed fields, and never takes the CLI's word that a card is verified", () => {
    const sent = {
      ...OFFLINE_SYNC,
      verified: true,
      sessionText: "user: fix it",
      task: { ...OFFLINE_SYNC.task, approach: "Used a CRDT" },
    };
    expect(readTaskCard(sent)).toEqual(OFFLINE_SYNC);
    // Pittari's own server is the one place that can say so, and only with a plain `true`.
    expect(servedCard({ ...OFFLINE_SYNC, verified: true }).verified).toBe(true);
    for (const not of [false, undefined, null, "true", 1])
      expect(
        servedCard({ ...OFFLINE_SYNC, verified: not as boolean }).verified,
      ).toBe(false);
    // With no summary, no criteria and nothing known about completion it still counts.
    const bare = {
      ...OFFLINE_SYNC,
      task: {
        ...OFFLINE_SYNC.task,
        summary: "",
        languages: [],
        completed: null,
        acceptanceCriteria: [],
      },
    };
    expect(readTaskCard(bare)).toEqual(bare);
    // The bounty a task matched is kept by id and title, and nothing else of it.
    const matched = {
      ...OFFLINE_SYNC,
      bounty: { id: "embedded_firmware", title: "Embedded firmware" },
    };
    expect(
      readTaskCard({ ...matched, bounty: { ...matched.bounty, ask: "x" } }),
    ).toEqual(matched);
    for (const bounty of [
      "firmware",
      { id: "Not An Id", title: "x" },
      { id: "firmware" },
    ])
      expect(() => readTaskCard({ ...OFFLINE_SYNC, bounty })).toThrow();
    const most = {
      ...OFFLINE_SYNC,
      task: {
        ...OFFLINE_SYNC.task,
        acceptanceCriteria: Array(12).fill("x".repeat(160)),
      },
    };
    expect(readTaskCard(most)).toEqual(most);
  });

  it("takes 1 to 20 cards at a time", () => {
    const many = (count: number) => ({
      cards: Array.from({ length: count }, () => OFFLINE_SYNC),
    });
    expect(() => readTaskCards(many(0))).toThrow(
      "Send 1 to 20 task scorecards.",
    );
    expect(() => readTaskCards(many(21))).toThrow(
      "Send 1 to 20 task scorecards.",
    );
    expect(() => readTaskCards({})).toThrow();
    expect(() => readTaskCards(null)).toThrow();
    expect(readTaskCards(many(20))).toHaveLength(20);
  });

  it("draws the full card as the contract lays it out", () => {
    render(<TaskCard card={OFFLINE_SYNC} />);
    const card = screen.getByRole("article", {
      name: "Add offline sync to a mobile notes app",
    });
    // Exactly as the contract writes it, spacing included.
    expect(card.textContent).toContain(
      "+1,840  −312  ·  27 files  ·  6 commits",
    );
    // Lines added are green and lines removed are red.
    expect(within(card).getByText("+1,840")).toHaveClass("text-ok");
    expect(within(card).getByText("−312")).toHaveClass("text-bad");
    // Only the languages: the category stays in the data.
    expect(
      within(card).getByText("TypeScript").parentElement,
    ).toHaveTextContent(/^TypeScript · Swift$/);
    expect(OFFLINE_SYNC.task.category).toBe("feature");
    expect(card.textContent).not.toMatch(/feature/i);
    const lines = [
      "Claude Code · Opus 5.5",
      "Self-reported",
      "Add offline sync to a mobile notes app",
      OFFLINE_SYNC.task.summary,
      "68",
      "FrontierScore",
      "Estimated value",
      "$80 - $280",
      "pittari.com",
    ];
    for (const line of lines)
      expect(within(card).getByText(line)).toBeInTheDocument();
    expect(
      within(card).getByRole("img", { name: "Pittari" }),
    ).toBeInTheDocument();
    for (const [label, value] of [
      ["Difficulty", "72"],
      ["Spec clarity", "64"],
      ["Expert time", "25 h"],
      ["Verifiability", "88"],
      ["Completeness", "75"],
    ]) {
      const bar = within(card).getByText(label).parentElement!;
      expect(bar).toHaveTextContent(`${label}${value}`);
    }
    // It never shows the fingerprint, how the task went, or the rubric behind the scores.
    expect(card.textContent).not.toContain(OFFLINE_SYNC.fingerprint);
    expect(card.textContent).not.toMatch(
      /correction|interruption|missed|scope|rubric|2026-12-15/i,
    );
    expect(within(card).queryByText("87")).not.toBeInTheDocument();
    // The criteria are listed under it on its page, not drawn on it.
    expect(card.textContent).not.toMatch(/acceptance/i);
    // Every score has one name, kept in one place.
    expect(SCORE_LABELS).toEqual({
      frontierScore: "FrontierScore",
      difficulty: "Difficulty",
      specClarity: "Spec clarity",
      hours: "Expert time",
      verifiability: "Verifiability",
      completeness: "Completeness",
    });
  });

  it("marks a verified card, counts one file as one file, and always shows a range", () => {
    const card: Card = {
      ...OFFLINE_SYNC,
      verified: true,
      work: { ...OFFLINE_SYNC.work, filesTouched: 1, commits: 1 },
      estimate: { lowUsd: 50, highUsd: 50 },
    };
    render(<TaskCard card={card} size="compact" note="2 requests" />);
    expect(screen.getByText("Verified")).toBeInTheDocument();
    expect(screen.queryByText("Self-reported")).not.toBeInTheDocument();
    // A row in a list only counts the acceptance criteria.
    expect(screen.getByRole("article").textContent).toContain(
      "+1,840  −312  ·  1 file  ·  1 commit  ·  5 acceptance criteria",
    );
    expect(screen.getByText("+1,840")).toHaveClass("text-ok");
    expect(screen.getByText("−312")).toHaveClass("text-bad");
    expect(
      screen.queryByText(card.task.acceptanceCriteria[0]),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("article").textContent).not.toMatch(/feature/i);
    expect(criteriaCount(1)).toBe("1 acceptance criterion");
    expect(screen.getByText("$50 - $50")).toBeInTheDocument();
    expect(screen.getByText("Estimated value")).toBeInTheDocument();
    expect(screen.getByText("2 requests")).toBeInTheDocument();
    // A row in a list leaves out the summary and the footer.
    expect(screen.queryByText(card.task.summary)).not.toBeInTheDocument();
    expect(screen.queryByText("pittari.com")).not.toBeInTheDocument();

    // With no criteria, the row says nothing about them.
    cleanup();
    const none = { ...card, task: { ...card.task, acceptanceCriteria: [] } };
    render(<TaskCard card={none} size="compact" />);
    expect(screen.getByRole("article").textContent).not.toMatch(/acceptance/i);
  });
});

describe("mock backend", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("gives uploaded cards to the account that claims them, newest first", async () => {
    const backend = new MockBackend();
    const { claimToken, claimUrl, cardIds } = await backend.uploadCards({
      cards: DEMO_CARDS,
    });
    expect(claimToken).toMatch(/^ccl_/);
    expect(claimUrl).toBe(`${window.location.origin}/claim/${claimToken}`);
    expect(cardIds).toEqual(DEMO_CARDS.map((card) => card.id));
    // Anyone with the link can look before anyone has signed in.
    expect(await backend.getCardClaim(claimToken)).toEqual({
      cards: DEMO_CARDS,
    });
    await expect(backend.attachCardClaim(claimToken)).rejects.toThrow(
      "Sign in first.",
    );
    // Nobody owns them yet, so they have no public page.
    await expect(backend.getPublicCard(cardIds[0])).rejects.toThrow(
      "Task scorecard not found.",
    );

    const sam = await account(backend);
    expect(sam.profileId).toBeTruthy();
    expect(sam.profileId).not.toContain("sam");
    expect(await backend.listMyCards()).toEqual([]);
    expect(await backend.attachCardClaim(claimToken)).toEqual(DEMO_CARDS);
    const mine = await backend.listMyCards();
    expect(titles(mine)).toEqual(titles(DEMO_CARDS));
    for (const card of mine) {
      expect(card.requestCount).toBe(0);
      expect(Date.parse(card.uploadedAt)).not.toBeNaN();
    }
    // A link works once: from here on it has expired, for the account that used it too.
    expect(await backend.getCardClaim(claimToken)).toBeNull();
    // The same account sending it again (a retry) changes nothing.
    await backend.attachCardClaim(claimToken);
    expect(await backend.listMyCards()).toHaveLength(DEMO_CARDS.length);

    // Another account can't take them, by this link or by uploading the same card.
    await backend.logout();
    expect(await backend.getCardClaim(claimToken)).toBeNull();
    await account(backend, "jordan@example.com", "jordan-kim");
    await expect(backend.attachCardClaim(claimToken)).rejects.toThrow(
      "This link has expired.",
    );
    const again = await backend.uploadCards({ cards: [OFFLINE_SYNC] });
    await expect(backend.attachCardClaim(again.claimToken)).rejects.toThrow(
      "These task scorecards are already on another profile.",
    );
    expect(await backend.listMyCards()).toEqual([]);
    await expect(backend.attachCardClaim("ccl_nobody_made")).rejects.toThrow(
      "This link doesn't work.",
    );
  });

  it("starts over with no demo data when reset", async () => {
    const backend = new MockBackend();
    await account(backend);
    await addCards(backend, [OFFLINE_SYNC]);
    sessionStorage.setItem("pittari_after_sign_in", "/claim/ccl_made_up");
    resetMockState();
    expect(localStorage.getItem(STATE_KEY)).toBeNull();
    expect(sessionStorage.getItem("pittari_after_sign_in")).toBeNull();
    expect(await new MockBackend().getCurrentUser()).toBeNull();
  });

  it("keeps a link nobody has used for 7 days, then expires it", async () => {
    const backend = new MockBackend();
    const { claimToken } = await backend.uploadCards({ cards: [OFFLINE_SYNC] });
    const age = (ms: number) => {
      const saved = JSON.parse(localStorage.getItem(STATE_KEY)!);
      saved.claims[claimToken].createdAt = new Date(
        Date.now() - ms,
      ).toISOString();
      localStorage.setItem(STATE_KEY, JSON.stringify(saved));
    };
    await account(backend);

    // Opened any number of times without an account, it stays good until the 7 days are up.
    age(CLAIM_TTL_MS - 60_000);
    expect(await backend.getCardClaim(claimToken)).toEqual({
      cards: [OFFLINE_SYNC],
    });
    expect(await backend.getCardClaim(claimToken)).not.toBeNull();

    age(CLAIM_TTL_MS + 1000);
    expect(await backend.getCardClaim(claimToken)).toBeNull();
    await expect(backend.attachCardClaim(claimToken)).rejects.toThrow(
      "This link has expired.",
    );
    expect(await backend.listMyCards()).toEqual([]);
  });

  it("replaces a card the account already has, and keeps its requests", async () => {
    const backend = new MockBackend();
    await account(backend);
    await addCards(backend, [OFFLINE_SYNC, RATE_LIMITER]);
    await ask(backend, OFFLINE_SYNC.id);
    const retitled = {
      ...OFFLINE_SYNC,
      task: { ...OFFLINE_SYNC.task, title: "Add offline sync" },
    };
    await addCards(backend, [retitled]);
    const mine = await backend.listMyCards();
    expect(titles(mine)).toEqual(["Add offline sync", RATE_LIMITER.task.title]);
    expect(mine[0].requestCount).toBe(1);
  });

  it("shows a card and a profile to anyone, and a card's requests only to its owner", async () => {
    const backend = new MockBackend();
    const sam = await account(backend);
    await addCards(backend);
    await backend.logout();

    const owner = { profileId: sam.profileId, username: "sam-rivera" };
    expect(await backend.getPublicCard(RATE_LIMITER.id)).toEqual({
      card: RATE_LIMITER,
      owner,
    });
    expect(await backend.getPublicProfile(sam.profileId)).toEqual({
      ...owner,
      cards: DEMO_CARDS,
    });
    // Nothing public carries an email address.
    expect(
      JSON.stringify(await backend.getPublicProfile(sam.profileId)),
    ).not.toContain("@");
    await expect(backend.getPublicProfile("p_nobody")).rejects.toThrow(
      "Profile not found.",
    );
    await expect(backend.getPublicProfile(sam.id)).rejects.toThrow();

    const request = { ...ASK, name: " Ada Park ", message: " Hello\nthere " };
    // What the server refuses, in the server's words.
    const refused: [Partial<CardRequestInput>, string][] = [
      [{ name: " " }, "Enter your name, in up to 100 characters."],
      [{ email: "ada" }, "Enter a valid email address."],
      [{ criteria: [] }, "List 1 to 12 things the work has to meet."],
      [
        { criteria: Array.from({ length: 13 }, (_, i) => `Criterion ${i}`) },
        "List 1 to 12 things the work has to meet.",
      ],
      [
        { criteria: ["Fine", " "] },
        "criteria[1] must be 1 to 160 characters of text on one line.",
      ],
      [
        { criteria: ["x".repeat(161)] },
        "criteria[0] must be 1 to 160 characters of text on one line.",
      ],
      [
        { offerUsd: 0 },
        "offerUsd must be a whole number of dollars from 1 to 100000.",
      ],
      [
        { offerUsd: 12.5 },
        "offerUsd must be a whole number of dollars from 1 to 100000.",
      ],
      [
        { offerUsd: 100_001 },
        "offerUsd must be a whole number of dollars from 1 to 100000.",
      ],
      [
        { message: "x".repeat(1001) },
        "Write a message of up to 1000 characters.",
      ],
    ];
    for (const [bad, sentence] of refused)
      await expect(
        backend.sendCardRequest(RATE_LIMITER.id, { ...request, ...bad }),
      ).rejects.toThrow(sentence);
    await expect(
      backend.sendCardRequest("tc_000000000000000000000000", request),
    ).rejects.toThrow("Task scorecard not found.");
    // A message is optional, and 12 criteria and $100,000 are the most.
    await backend.sendCardRequest(RATE_LIMITER.id, {
      ...request,
      name: "Never Confirmed",
      criteria: Array.from({ length: 12 }, (_, i) => `Criterion ${i}`),
      offerUsd: 100_000,
      message: undefined,
    });
    const ada = await ask(backend, RATE_LIMITER.id, request);
    await ask(backend, RATE_LIMITER.id, { name: "Bo" });

    // Signed out, and signed in as someone else, the requests can't be read or answered.
    await expect(backend.listCardRequests(RATE_LIMITER.id)).rejects.toThrow();
    await expect(backend.acceptRequest(ada.id)).rejects.toThrow();
    await account(backend, "jordan@example.com", "jordan-kim");
    await expect(backend.listCardRequests(RATE_LIMITER.id)).rejects.toThrow(
      "Task scorecard not found.",
    );
    for (const answer of [backend.acceptRequest, backend.declineRequest])
      await expect(answer.call(backend, ada.id)).rejects.toThrow(
        "Request not found.",
      );
    await expect(backend.deleteCard(RATE_LIMITER.id)).rejects.toThrow(
      "Task scorecard not found.",
    );
    await backend.logout();

    // The owner gets the confirmed ones, oldest first. One nobody confirmed never shows.
    await backend.login({ email: "sam@example.com", password: PASSWORD });
    const requests = await backend.listCardRequests(RATE_LIMITER.id);
    expect(requests.map((r) => r.buyer.name)).toEqual(["Ada Park", "Bo"]);
    expect(requests[0]).toEqual({
      id: ada.id,
      cardId: RATE_LIMITER.id,
      buyer: { name: "Ada Park", email: "kim@lab.example" },
      message: "Hello\nthere",
      criteria: ASK.criteria.map((text) => ({ text, met: null })),
      offerUsd: 1200,
      status: "open",
      createdAt: expect.any(String),
      checkedAt: null,
      acceptedAt: null,
      declinedAt: null,
      paidAt: null,
      paidOutAt: null,
    });
    expect(ada.id).toMatch(/^rq_/);
    expect(ada.token).toMatch(/^rqt_/);
    const counts = (await backend.listMyCards()).map((c) => c.requestCount);
    expect(counts).toEqual([0, 2, 0, 0, 0]);
  });

  it("deletes a card with its requests and its bounty submission", async () => {
    const backend = new MockBackend();
    await account(backend);
    await addCards(backend);
    const bountyId = BOUNTIES[0].id;
    const { token } = await ask(backend, OFFLINE_SYNC.id);
    await backend.submitBountyCard(bountyId, OFFLINE_SYNC.id);

    await backend.deleteCard(OFFLINE_SYNC.id);
    expect(titles(await backend.listMyCards())).toEqual(
      titles(DEMO_CARDS.slice(1)),
    );
    await expect(backend.getPublicCard(OFFLINE_SYNC.id)).rejects.toThrow();
    await expect(backend.listCardRequests(OFFLINE_SYNC.id)).rejects.toThrow();
    expect((await backend.getBounty(bountyId)).submission).toBeNull();
    const saved = JSON.parse(localStorage.getItem(STATE_KEY)!);
    expect(saved.requests).toEqual({});
    expect(saved.buyRequests).toEqual({});
    // The buyer's link leads nowhere now.
    expect(await backend.getBuyerRequest(token)).toBeNull();
  });

  it("deletes an account and everything in it, and nobody else's", async () => {
    const backend = new MockBackend();
    const jordan = await account(backend, "jordan@example.com", "jordan-kim");
    await addCards(backend, [RATE_LIMITER]);
    await backend.logout();
    const sam = await account(backend);
    await addCards(backend, [OFFLINE_SYNC]);
    await backend.submitBountyCard(BOUNTIES[0].id, OFFLINE_SYNC.id);

    const receipt = await backend.deleteAccount();
    expect(receipt.receiptId).toMatch(/^del_/);
    expect(await backend.getCurrentUser()).toBeNull();
    await expect(
      backend.login({ email: "sam@example.com", password: PASSWORD }),
    ).rejects.toThrow();
    await expect(backend.getPublicProfile(sam.profileId)).rejects.toThrow();
    await expect(backend.getPublicCard(OFFLINE_SYNC.id)).rejects.toThrow();
    expect(
      (await backend.getPublicProfile(jordan.profileId)).cards,
    ).toHaveLength(1);
    const saved = localStorage.getItem(STATE_KEY)!;
    expect(saved).not.toContain("sam@example.com");
    expect(saved).not.toContain(OFFLINE_SYNC.id);
  });

  it("carries demo data saved under the app's old name over once", async () => {
    const before = new MockBackend();
    const sam = await account(before);
    const saved = localStorage.getItem(STATE_KEY)!;
    localStorage.clear();
    localStorage.setItem("surrender_mock_state_v3", saved);

    const backend = new MockBackend();
    expect((await backend.getCurrentUser())?.id).toBe(sam.id);
    expect(localStorage.getItem("surrender_mock_state_v3")).toBeNull();
    expect(localStorage.getItem(STATE_KEY)).toContain("sam@example.com");
  });

  it("only takes a bounty submission of the person's own card", async () => {
    const backend = new MockBackend();
    const bountyId = BOUNTIES[0].id;
    await account(backend, "jordan@example.com", "jordan-kim");
    await addCards(backend, [OFFLINE_SYNC]);
    await backend.logout();
    await account(backend);
    const mine = DEMO_CARDS.slice(1);
    await addCards(backend, mine);

    await expect(
      backend.submitBountyCard(bountyId, OFFLINE_SYNC.id),
    ).rejects.toThrow("Choose one of your task scorecards.");
    await expect(
      backend.submitBountyCard("no-such-bounty", mine[0].id),
    ).rejects.toThrow("Bounty not found.");

    const submitted = await backend.submitBountyCard(bountyId, mine[1].id);
    expect(submitted.submission?.cardTitle).toBe(mine[1].task.title);
    // A second pick replaces the first while it is in review.
    await backend.submitBountyCard(bountyId, mine[2].id);
    expect((await backend.getBounty(bountyId)).submission).toEqual({
      cardId: mine[2].id,
      cardTitle: mine[2].task.title,
      status: "in_review",
      submittedAt: expect.any(String),
    });
    // Other bounties, and other people, see nothing of it.
    expect((await backend.getBounty(BOUNTIES[1].id)).submission).toBeNull();
    await backend.logout();
    await backend.login({ email: "jordan@example.com", password: PASSWORD });
    expect((await backend.getBounty(bountyId)).submission).toBeNull();
    await backend.logout();
    await backend.login({ email: "sam@example.com", password: PASSWORD });
    await backend.withdrawBountySubmission(bountyId);
    expect(
      (await backend.listBounties()).every((b) => b.submission === null),
    ).toBe(true);
  });

  it("gives each account a username nobody else has", async () => {
    const backend = new MockBackend();
    expect(await backend.checkUsername("sam")).toEqual({ available: true });
    const sam = await backend.register({
      username: " Sam ",
      email: "sam@example.com",
      password: PASSWORD,
    });
    // Kept in lowercase, and compared that way.
    expect(sam.username).toBe("sam");
    for (const taken of ["sam", "SAM", " sam "])
      expect(await backend.checkUsername(taken)).toEqual({ available: false });
    // One that breaks the rules is never free.
    for (const bad of ["ab", "-sam", "sam lee", "sam_lee", "x".repeat(21), ""])
      expect(await backend.checkUsername(bad)).toEqual({ available: false });
    for (const fine of ["kim", "9-lives", "a".repeat(20)])
      expect(await backend.checkUsername(fine)).toEqual({ available: true });
    await backend.logout();

    const signUp = (username: string) =>
      backend.register({
        username,
        email: "kim@example.com",
        password: PASSWORD,
      });
    await expect(signUp("Sam")).rejects.toThrow("That username is taken.");
    await expect(signUp("k")).rejects.toThrow(
      "Use 3 to 20 lowercase letters, numbers or hyphens for your username.",
    );
    expect(await backend.getCurrentUser()).toBeNull();
    expect((await signUp("kim")).username).toBe("kim");
  });

  it("lets an account with no username choose one, once", async () => {
    const backend = new MockBackend();
    await account(backend, "sam@example.com", "sam");
    await backend.logout();
    await expect(backend.setUsername("kim")).rejects.toThrow("Sign in first.");
    // Google gives no username.
    const google = await backend.completeGoogleSignIn({
      code: "demo",
      state: null,
    });
    expect(google.username).toBeNull();
    await expect(backend.setUsername("Sam")).rejects.toThrow(
      "That username is taken.",
    );
    await expect(backend.setUsername("no")).rejects.toThrow();
    expect((await backend.setUsername(" Demo-1 ")).username).toBe("demo-1");
    expect((await backend.getCurrentUser())!.username).toBe("demo-1");
    await expect(backend.setUsername("demo-2")).rejects.toThrow(
      "This account already has a username.",
    );
  });

  it("still opens demo data saved before usernames and the new format", async () => {
    const backend = new MockBackend();
    const sam = await account(backend);
    await addCards(backend, [OFFLINE_SYNC]);
    const { claimToken } = await backend.uploadCards({ cards: [RATE_LIMITER] });

    // The same data as this browser would have saved it before.
    const before = (card: Card) => {
      const { acceptanceCriteria: _dropped, ...task } = card.task;
      const { rubric: _r, ...rest } = card;
      return {
        ...rest,
        schema: "pittari.task-card/1",
        task,
        scores: {
          frontier: card.scores.frontierScore,
          oneShot: 40,
          bugFree: 36,
          independence: 32,
          recovery: 60,
          scope: 74,
        },
      };
    };
    // Scores from before the rubric, read as the closest new ones.
    const upgraded = (card: Card): Card => ({
      ...card,
      task: { ...card.task, acceptanceCriteria: [] },
      scores: {
        frontierScore: card.scores.frontierScore,
        difficulty: 64,
        specClarity: 32,
        verifiability: 0,
        completeness: Math.round(
          (100 *
            ((card.task.completed ? 5 : 0) + (card.work.commits > 0 ? 1 : 0))) /
            8,
        ),
        hours: Math.round((card.work.minutes / 60) * 10) / 10,
      },
      rubric: { version: "before-rubric", answers: {} },
    });
    const saved = JSON.parse(localStorage.getItem(STATE_KEY)!);
    const entry = saved.users[sam.id];
    delete entry.user.username;
    entry.user.name = "Sam Rivera";
    entry.user.policiesAccepted.ownershipAttestation = true;
    saved.cards[OFFLINE_SYNC.id].card = before(OFFLINE_SYNC);
    saved.claims[claimToken].cards = [before(RATE_LIMITER)];
    localStorage.setItem(STATE_KEY, JSON.stringify(saved));

    // Still signed in, with nothing lost, and asked for a username next.
    const user = (await backend.getCurrentUser())!;
    expect(user.username).toBeNull();
    expect(user.policiesAccepted).toEqual({
      ...POLICIES,
      acceptedAt: expect.any(String),
    });
    const [mine] = await backend.listMyCards();
    expect(readTaskCard(mine)).toEqual(upgraded(OFFLINE_SYNC));
    expect(
      readTaskCard((await backend.getCardClaim(claimToken))!.cards[0]),
    ).toEqual(upgraded(RATE_LIMITER));
    // Public pages keep the old name until a username is chosen.
    expect((await backend.getPublicCard(OFFLINE_SYNC.id)).owner.username).toBe(
      "Sam Rivera",
    );
    await backend.setUsername("sam-rivera");
    expect((await backend.getPublicProfile(sam.profileId)).username).toBe(
      "sam-rivera",
    );
  });

  it("hands out the demo cards behind a link nobody uploaded", async () => {
    const backend = new MockBackend();
    const first = (await backend.getCardClaim("ccl_demo_one"))!;
    expect(titles(first.cards)).toEqual(titles(DEMO_CARDS));
    for (const card of first.cards) expect(readTaskCard(card)).toEqual(card);
    // The same link always holds the same cards, and two links never share one.
    expect(await backend.getCardClaim("ccl_demo_one")).toEqual(first);
    const second = (await backend.getCardClaim("ccl_demo_two"))!;
    const ids = [...first.cards, ...second.cards].map((card) => card.id);
    expect(new Set(ids).size).toBe(2 * DEMO_CARDS.length);

    // Anything that isn't a card claim link is refused, the old upload links included.
    for (const token of ["clm_old_upload", "ccl_x", "ccl_has spaces", ""])
      await expect(backend.getCardClaim(token)).rejects.toThrow(
        "This link doesn't work.",
      );
  });

  it("reads the cards in a `pittari continue --local-preview` link", async () => {
    const backend = new MockBackend();
    // A title outside Latin-1 survives the trip.
    const card = {
      ...RATE_LIMITER,
      task: {
        ...RATE_LIMITER.task,
        title: "Prove a rate limiter stays fair ✓",
      },
    };
    const encoded = fragment({
      cards: [card, { ...OFFLINE_SYNC, verified: true }],
    });
    expect(encoded).not.toMatch(/[+/=]/);
    const claim = await backend.getCardClaim("ccl_from_link", encoded);
    expect(claim).toEqual({ cards: [card, OFFLINE_SYNC] });
    // The cards are kept, so the link works again without its fragment.
    expect(await backend.getCardClaim("ccl_from_link")).toEqual(claim);

    // Cards that break a rule are refused, never swapped for the demo's.
    for (const bad of [
      fragment({ cards: [{ ...OFFLINE_SYNC, id: "tc_1" }] }),
      fragment({ cards: [] }),
      fragment({ sessions: 3 }),
      "not-base64-json",
    ])
      await expect(backend.getCardClaim("ccl_bad_link", bad)).rejects.toThrow(
        "This link doesn't work.",
      );
  });
});

describe("mock backend with the dev server's hand-off", () => {
  const kept: Record<string, unknown> = {};
  const asked: string[] = [];

  beforeEach(() => {
    localStorage.clear();
    asked.length = 0;
    for (const key of Object.keys(kept)) delete kept[key];
    vi.stubGlobal("fetch", async (url: string) => {
      asked.push(url);
      const token = url.split("/").pop()!;
      return token in kept
        ? Response.json(kept[token])
        : new Response(null, { status: 404 });
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("reads the cards the CLI left with the dev server", async () => {
    kept.ccl_handed_over = { cards: [RATE_LIMITER, OFFLINE_SYNC] };
    const backend = new MockBackend("/__pittari/preview");
    expect(await backend.getCardClaim("ccl_handed_over")).toEqual({
      cards: [RATE_LIMITER, OFFLINE_SYNC],
    });
    expect(asked).toEqual(["/__pittari/preview/ccl_handed_over"]);
    // Asked for once: after that the claim is kept in this browser.
    await backend.getCardClaim("ccl_handed_over");
    expect(asked).toHaveLength(1);

    await account(backend);
    await backend.attachCardClaim("ccl_handed_over");
    expect(titles(await backend.listMyCards())).toEqual(
      titles([OFFLINE_SYNC, RATE_LIMITER]),
    );
  });

  it("falls back to demo cards when the dev server has nothing, and refuses cards that break a rule", async () => {
    const backend = new MockBackend("/__pittari/preview");
    const claim = (await backend.getCardClaim("ccl_nothing_kept"))!;
    expect(titles(claim.cards)).toEqual(titles(DEMO_CARDS));

    kept.ccl_broken = { cards: [{ ...OFFLINE_SYNC, scores: {} }] };
    await expect(backend.getCardClaim("ccl_broken")).rejects.toThrow(
      "This link doesn't work.",
    );
    // A token that can't be a claim never reaches the dev server.
    await expect(backend.getCardClaim("../secrets")).rejects.toThrow();
    expect(asked.some((url) => url.includes("secrets"))).toBe(false);
  });
});

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

const HOW_IT_WORKS = "How Pittari works";

/** How it works, then the agreements: the two steps every new account does before its profile. */
async function seeHowItWorksAndAgree() {
  expect(
    await screen.findByRole("heading", { name: HOW_IT_WORKS }),
  ).toBeInTheDocument();
  expect(screen.getByRole("list", { name: "Step 2 of 3" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Review agreements" }));

  // Agreements: the button stays off until every box is ticked
  expect(
    await screen.findByRole("heading", { name: "Review agreements" }),
  ).toBeInTheDocument();
  expect(screen.getByRole("list", { name: "Step 3 of 3" })).toBeInTheDocument();
  const accept = screen.getByRole("button", { name: "Accept agreements" });
  expect(accept).toBeDisabled();
  // One box per agreement, and nothing else to tick.
  const boxes = screen.getAllByRole("checkbox");
  expect(boxes).toHaveLength(POLICY_DOCUMENTS.length);
  expect(screen.queryByLabelText(/right to share/i)).not.toBeInTheDocument();
  for (const box of boxes) {
    expect(box).not.toBeChecked();
    fireEvent.click(box);
  }
  expect(accept).toBeEnabled();
  fireEvent.click(accept);
}

function createAccount(username = "dev-patel", email = "dev@example.com") {
  fireEvent.change(screen.getByLabelText("Username"), {
    target: { value: username },
  });
  fireEvent.change(screen.getByLabelText("Email"), {
    target: { value: email },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: "correct-horse-battery" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Create account" }));
}

/** The titles of the cards on the page, top to bottom. */
const cardsShown = () =>
  screen.getAllByRole("article").map((card) => card.getAttribute("aria-label"));

describe("portal", () => {
  const copied: string[] = [];

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    copied.length = 0;
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: async (text: string) => void copied.push(text) },
    });
  });

  it("opens on the landing page, with something to copy and a way to sign in", async () => {
    renderAt("/");
    expect(
      await screen.findByRole("heading", {
        name: /Get paid for teaching\s*AI how to work\./,
      }),
    ).toBeInTheDocument();
    // The command is the button. The same thing as a prompt for an agent is a link under it.
    const main = within(screen.getByRole("main"));
    fireEvent.click(
      main.getByRole("button", { name: `${INSTALL_COMMAND} Copy` }),
    );
    await waitFor(() => expect(copied).toEqual([INSTALL_COMMAND]));
    expect(
      main.getByRole("button", { name: `${INSTALL_COMMAND} Copied` }),
    ).toBeInTheDocument();
    expect(AGENT_PROMPT).toContain("pittari quote --no-upload");
    fireEvent.click(main.getByRole("button", { name: "Copy agent prompt" }));
    await waitFor(() =>
      expect(copied).toEqual([INSTALL_COMMAND, AGENT_PROMPT]),
    );
    expect(main.getByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute(
      "href",
      "/start",
    );
    expect(screen.getByRole("main")).not.toHaveTextContent("paid out");
    expect(screen.getByRole("link", { name: "Jason Fan" })).toHaveAttribute(
      "href",
      "https://x.com/thejasonfan",
    );
    expect(screen.getByRole("contentinfo")).toHaveTextContent(
      "Created by Jason Fan.",
    );

    const links = screen.getByRole("navigation", { name: "Links" });
    const toggle = within(links).getByRole("button", { name: "Links" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(
      within(links)
        .getAllByRole("link")
        .map((link) => [link.textContent, link.getAttribute("href")]),
    ).toEqual([
      ["</>GitHub", "https://github.com/pittari-hq/pittari"],
      ["[?]FAQs", "/faq"],
      [
        "[=]Machines of Loving Grace",
        "https://darioamodei.com/essay/machines-of-loving-grace",
      ],
      [
        "[=]The Adolescence of Technology",
        "https://darioamodei.com/essay/the-adolescence-of-technology",
      ],
      ["[=]AI 2027", "https://ai-2027.com/"],
      [
        "[=]What comes after AGI?",
        "https://institute.deepmind.com/essays/what-comes-after-agi/",
      ],
      ["[=]Gradual Disempowerment", "https://arxiv.org/abs/2501.16946"],
    ]);
    // GitHub and FAQs are always shown: they sit outside the list the button opens
    const behindButton = document.getElementById("landing-links")!;
    expect(
      within(behindButton)
        .getAllByRole("link")
        .map((link) => link.textContent),
    ).not.toEqual(expect.arrayContaining(["</>GitHub", "[?]FAQs"]));
    expect(within(behindButton).getAllByRole("link")).toHaveLength(5);
    // The privacy policy opens without an account
    fireEvent.click(screen.getByRole("link", { name: "Privacy policy" }));
    expect(
      await screen.findByRole("heading", { name: "Privacy policy" }),
    ).toBeInTheDocument();
    const policy = POLICY_DOCUMENTS.find((doc) => doc.id === "privacy")!;
    for (const paragraph of policy.fullText)
      expect(screen.getByText(paragraph)).toBeInTheDocument();
  });

  it("answers common questions without an account", async () => {
    renderAt("/");
    fireEvent.click(await screen.findByRole("link", { name: "FAQs" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "FAQs" }),
    ).toBeInTheDocument();
    expect(
      screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent),
    ).toEqual(FAQS.map((faq) => faq.question));
    expect(screen.getByRole("link", { name: "open source" })).toHaveAttribute(
      "href",
      "https://github.com/pittari-hq/pittari",
    );
    // Nothing of the old upload product is promised any more.
    expect(screen.getByRole("article").textContent).not.toMatch(
      /advance|payout to your bank|GitHub repo\b|\u2014/i,
    );
    expect(FAQS).toHaveLength(8);
    expect(
      screen.getByRole("link", { name: "supported countries" }),
    ).toHaveAttribute(
      "href",
      "https://docs.stripe.com/global-payouts/recipient-countries",
    );
    expect(
      within(screen.getByRole("article")).getByRole("link", {
        name: "Jason Fan",
      }),
    ).toHaveAttribute("href", "https://x.com/thejasonfan");
  });

  it("goes from account to how it works to agreements to an empty profile", async () => {
    renderAt("/start");
    expect(
      await screen.findByRole("heading", { name: "Create your account" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("list", { name: "Step 1 of 3" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Continue with Google" }),
    ).toBeInTheDocument();
    // The username is theirs to choose: anyone with a link to their profile sees it.
    expect(screen.getByLabelText("Username")).toBeRequired();
    expect(screen.queryByLabelText("Name")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "Shown on your profile",
    );
    createAccount();
    await seeHowItWorksAndAgree();

    // The profile, with nothing on it but the command that makes cards.
    expect(
      await screen.findByRole("heading", { level: 1, name: "dev-patel" }),
    ).toBeInTheDocument();
    expect(INSTALL_COMMAND).toBe("npm install -g pittari && pittari");
    const main = screen.getByRole("main");
    expect(await within(main).findByText(INSTALL_COMMAND)).toBeInTheDocument();
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
    expect(main.querySelectorAll("p")).toHaveLength(0);
    fireEvent.click(within(main).getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(copied).toEqual([INSTALL_COMMAND]));

    const user = (await new MockBackend().getCurrentUser())!;
    expect(user.username).toBe("dev-patel");
    expect(user.policiesAccepted).toEqual({
      ...POLICIES,
      acceptedAt: expect.any(String),
    });
    // No page of the old upload product is left.
    for (const path of [
      "/onboarding/upload",
      "/onboarding/lst_1/repos",
      "/listings/lst_1/processing",
      "/projects",
      "/github/start/lst_1",
      "/github/demo/lst_1",
    ]) {
      cleanup();
      renderAt(path);
      expect(
        await screen.findByRole("heading", { level: 1, name: "dev-patel" }),
      ).toBeInTheDocument();
    }
  });

  it("says whether a username is free while it is typed, and holds back a taken one", async () => {
    const backend = new MockBackend();
    await account(backend, "sam@example.com", "sam");
    await backend.logout();
    renderAt("/start");
    const field = await screen.findByLabelText("Username");
    const says = (text: string) =>
      waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(text));
    const type = (value: string) =>
      fireEvent.change(field, { target: { value } });
    const create = () => screen.getByRole("button", { name: "Create account" });

    type("Sa");
    // Capitals are lowered as they are typed.
    expect(field).toHaveValue("sa");
    await says("3 to 20 lowercase letters, numbers or hyphens");
    type("Sam");
    await says("Checking");
    await says("Taken");
    expect(screen.getByRole("status")).toHaveClass("text-bad");
    expect(field).toBeInvalid();
    expect(create()).toBeDisabled();
    type("sam-2");
    await says("Available");
    expect(screen.getByRole("status")).toHaveClass("text-ok");
    expect(create()).toBeEnabled();

    // Someone else takes it before the form is sent: sign-up itself refuses.
    await backend.register({
      username: "sam-2",
      email: "other@example.com",
      password: PASSWORD,
    });
    await backend.logout();
    fireEvent.change(screen.getByLabelText("Email"), {
      target: { value: "new@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: PASSWORD },
    });
    fireEvent.click(create());
    expect(
      await screen.findByText("That username is taken."),
    ).toBeInTheDocument();
    expect(await backend.getCurrentUser()).toBeNull();
  });

  it("asks an account with no username to choose one before anything else", async () => {
    const backend = new MockBackend();
    await account(backend, "sam@example.com", "sam");
    await backend.logout();
    renderAt("/auth/google/callback?code=demo");
    expect(
      await screen.findByRole("heading", { name: "Choose a username" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("list", { name: "Step 1 of 3" }),
    ).toBeInTheDocument();
    const field = screen.getByLabelText("Username");
    const next = screen.getByRole("button", { name: "Continue" });
    fireEvent.change(field, { target: { value: "sam" } });
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("Taken"),
    );
    expect(next).toBeDisabled();
    fireEvent.change(field, { target: { value: "demo-person" } });
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("Available"),
    );
    fireEvent.click(next);
    await seeHowItWorksAndAgree();
    expect(
      await screen.findByRole("heading", { level: 1, name: "demo-person" }),
    ).toBeInTheDocument();

    // No page opens around it, and it isn't offered twice.
    const user = (await backend.getCurrentUser())!;
    const saved = JSON.parse(localStorage.getItem(STATE_KEY)!);
    saved.users[user.id].user.username = null;
    localStorage.setItem(STATE_KEY, JSON.stringify(saved));
    for (const path of [
      "/",
      "/bounties",
      "/onboarding/how-it-works",
      "/onboarding/agreements",
    ]) {
      cleanup();
      renderAt(path);
      expect(
        await screen.findByRole("heading", { name: "Choose a username" }),
      ).toBeInTheDocument();
    }
    await backend.setUsername("demo-person");
    cleanup();
    renderAt("/onboarding/username");
    expect(
      await screen.findByRole("heading", { level: 1, name: "demo-person" }),
    ).toBeInTheDocument();
  });

  it("explains how it works in three steps, and never asks for the right to share again", async () => {
    await new MockBackend().register({
      username: "jordan-kim",
      email: "jordan@example.com",
      password: PASSWORD,
    });
    renderAt("/");
    expect(
      await screen.findByRole("heading", { level: 1, name: HOW_IT_WORKS }),
    ).toBeInTheDocument();
    const steps = screen
      .getAllByRole("heading", { level: 2 })
      .map((heading) => heading.closest("li")!);
    expect(
      steps.map((step) => [
        within(step).getByRole("heading", { level: 2 }).textContent,
        step.querySelector("p")!.textContent,
      ]),
    ).toEqual([
      [
        "View your tasks",
        "Here's a shareable link to your profile and task scorecards.",
      ],
      [
        "Verify your tasks",
        "Upload your traces and code to get verified, making your listings visible to buyers.",
      ],
      [
        "Get buyer requests",
        "Get inbound requests from buyers. You stay in control of your data.",
      ],
    ]);
    // The first step's link is their own profile, and it can be copied.
    const profileLink = within(steps[0]).getByRole("link");
    expect(profileLink.getAttribute("href")).toMatch(/^\/u\/[^/]+$/);
    expect(profileLink).toHaveTextContent(profileLink.getAttribute("href")!);
    expect(
      within(steps[0]).getByRole("button", { name: "Copy profile link" }),
    ).toBeInTheDocument();
    // The CLI is how they got here, so nothing on the page explains it.
    const page = screen.getByRole("main").textContent!;
    expect(page).not.toContain(INSTALL_COMMAND);
    expect(page).not.toMatch(/pipx|install|CLI|\bcards?\b/i);
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
    // Nothing on it promises money.
    expect(screen.getByRole("main").textContent).not.toMatch(
      /you(’|')ll (earn|make)|guarantee/i,
    );
    expect(
      screen.getByRole("button", {
        name: "Request a quote for a custom dataset",
      }),
    ).toBeInTheDocument();

    // Agreements can't be reached around it, and the profile waits for both.
    cleanup();
    renderAt("/bounties");
    expect(
      await screen.findByRole("heading", { name: HOW_IT_WORKS }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Review agreements" }));
    expect(
      await screen.findByRole("heading", { name: "Review agreements" }),
    ).toBeInTheDocument();
    // The terms of use already cover the right to share, so no box asks for it.
    expect(
      screen
        .getAllByRole("checkbox")
        .map((box) => box.closest("label")!.textContent),
    ).toHaveLength(POLICY_DOCUMENTS.length);
    expect(screen.getByRole("main").textContent).not.toMatch(/right to share/i);
    fireEvent.click(screen.getByRole("link", { name: "Back" }));
    // Seen once, it is done: the profile now asks for the agreements.
    cleanup();
    renderAt("/");
    expect(
      await screen.findByRole("heading", { name: "Review agreements" }),
    ).toBeInTheDocument();
  });

  it("opens each agreement in full, at today's version", async () => {
    expect(new Set(Object.values(POLICY_VERSIONS))).toEqual(
      new Set(["2026-12-16"]),
    );
    const words = POLICY_DOCUMENTS.flatMap((doc) => doc.fullText).join(" ");
    // Nothing of the old upload product is promised any more.
    expect(words).not.toMatch(
      /\brepos?\b|GitHub|redact|listing|license tasks|Zendo|\u2014/i,
    );
    expect(words).toContain(
      "Your code and the text of your sessions aren't included.",
    );
    expect(words).toContain(
      "A task scorecard is uploaded only if you choose to upload it.",
    );
    // They name what is uploaded the way the rest of the product does. The one card is a buyer's own.
    expect(words).not.toMatch(
      /\bcards?\b(?! number)|account name|\bname on your account/i,
    );
    expect(words).toContain("up to 12 acceptance criteria");
    expect(words).toContain("the username on your account");
    expect(words).toContain(
      "A buyer gets your sessions and code only if you accept that buyer's offer and they pay.",
    );

    await new MockBackend().register({
      username: "jordan-kim",
      email: "jordan@example.com",
      password: PASSWORD,
    });
    await new MockBackend().completeTutorial();
    renderAt("/onboarding/agreements");
    for (const doc of POLICY_DOCUMENTS) {
      fireEvent.click(
        await screen.findByRole("button", { name: doc.linkLabel }),
      );
      const dialog = screen.getByRole("dialog", { name: doc.title });
      for (const paragraph of doc.fullText)
        expect(within(dialog).getByText(paragraph)).toBeInTheDocument();
      fireEvent.keyDown(document, { key: "Escape" });
      await waitFor(() =>
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
      );
    }
    fireEvent.click(screen.getByRole("button", { name: "Select all" }));
    for (const box of screen.getAllByRole("checkbox"))
      expect(box).toBeChecked();
    expect(
      screen.queryByRole("button", { name: "Select all" }),
    ).not.toBeInTheDocument();
  });

  it("signs in and creates accounts on the same page, one click apart", async () => {
    const switches = async (to: string, heading: string) => {
      fireEvent.click(await screen.findByRole("button", { name: to }));
      expect(
        screen.getByRole("heading", { name: heading }),
      ).toBeInTheDocument();
    };
    renderAt("/start");
    await switches("Already have an account? Sign in", "Sign in");
    // Signing in asks for no username.
    expect(screen.queryByLabelText("Username")).not.toBeInTheDocument();
    cleanup();

    // A page that needs an account opens it ready to create one, with signing in one click away
    renderAt("/settings");
    expect(
      await screen.findByRole("heading", { name: "Create your account" }),
    ).toBeInTheDocument();
    await switches("Already have an account? Sign in", "Sign in");
    await switches("New to Pittari? Create an account", "Create your account");
  });

  it("takes someone who signs in to their profile, or to the setup they left", async () => {
    const signIn = async (email: string) => {
      renderAt("/");
      fireEvent.click(await screen.findByRole("link", { name: "Sign in" }));
      // The link opens on creating an account; signing in is the link under the form.
      expect(
        await screen.findByRole("heading", { name: "Create your account" }),
      ).toBeInTheDocument();
      fireEvent.click(
        screen.getByRole("button", {
          name: "Already have an account? Sign in",
        }),
      );
      fireEvent.change(await screen.findByLabelText("Email"), {
        target: { value: email },
      });
      fireEvent.change(screen.getByLabelText("Password"), {
        target: { value: PASSWORD },
      });
      fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    };
    const backend = new MockBackend();
    await backend.register({
      username: "new-person",
      email: "new@example.com",
      password: PASSWORD,
    });
    await backend.logout();
    await account(backend, "set-up@example.com", "sam-rivera");
    await addCards(backend, [RATE_LIMITER]);
    await backend.logout();

    await signIn("set-up@example.com");
    expect(
      await screen.findByRole("heading", { level: 1, name: "sam-rivera" }),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("article", { name: RATE_LIMITER.task.title }),
    ).toBeInTheDocument();
    // Sign out is in the menu, and leaves nothing of the account on screen.
    fireEvent.click(screen.getByRole("button", { name: "Menu" }));
    expect(screen.getByRole("menu")).toHaveTextContent("set-up@example.com");
    fireEvent.click(screen.getByRole("menuitem", { name: "Sign out" }));
    expect(
      await screen.findByRole("heading", { name: "Sign in" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
    cleanup();

    await signIn("new@example.com");
    expect(
      await screen.findByRole("heading", { name: HOW_IT_WORKS }),
    ).toBeInTheDocument();
  });

  it("signs in with Google and returns to the page it started from", async () => {
    sessionStorage.setItem("pittari_after_sign_in", "/claim/ccl_google_1");
    renderAt("/auth/google/callback?code=demo");
    expect(
      await screen.findByRole("heading", { name: "Add 5 task scorecards" }),
    ).toBeInTheDocument();
    expect(sessionStorage.getItem("pittari_after_sign_in")).toBeNull();
    expect((await new MockBackend().getCurrentUser())?.email).toBe(
      DEMO_GOOGLE_EMAIL,
    );
    expect(screen.getByText(DEMO_GOOGLE_EMAIL)).toBeInTheDocument();
    // Adding them works before a username is chosen. The profile asks for one next.
    fireEvent.click(screen.getByRole("button", { name: "Add to my profile" }));
    expect(
      await screen.findByRole("heading", { name: "Choose a username" }),
    ).toBeInTheDocument();
    expect(await new MockBackend().listMyCards()).toHaveLength(5);
    // An account made through Google has no password to sign in with.
    await expect(
      new MockBackend().login({ email: DEMO_GOOGLE_EMAIL, password: "" }),
    ).rejects.toThrow();
  });

  it("never follows a return address that leaves the app", async () => {
    sessionStorage.setItem("pittari_after_sign_in", "//evil.example/steal");
    renderAt("/auth/google/callback?code=demo");
    // Google gives no username, so a new account starts by choosing one.
    expect(
      await screen.findByRole("heading", { name: "Choose a username" }),
    ).toBeInTheDocument();
  });

  it("says so when Google sends nobody back", async () => {
    renderAt("/auth/google/callback");
    expect(
      await screen.findByRole("heading", {
        name: "Couldn't sign in with Google",
      }),
    ).toBeInTheDocument();
    cleanup();
    renderAt("/auth/google/callback?code=wrong");
    expect(
      await screen.findByText("Google didn't finish signing you in."),
    ).toBeInTheDocument();
  });

  it("sends a signed-out visitor to create an account instead of showing anything of one", async () => {
    for (const path of [
      "/settings",
      "/bounties",
      `/bounties/${BOUNTIES[0].id}`,
      "/onboarding/how-it-works",
      "/onboarding/agreements",
      "/onboarding/quote",
    ]) {
      renderAt(path);
      expect(
        await screen.findByRole("heading", { name: "Create your account" }),
      ).toBeInTheDocument();
      cleanup();
    }
  });

  it("adds the cards behind a claim link to a new account, after how it works and the agreements", async () => {
    const backend = new MockBackend();
    const cards = [OFFLINE_SYNC, RATE_LIMITER];
    const { claimToken } = await backend.uploadCards({ cards });
    renderAt(`/claim/${claimToken}`);

    // Signed out: the cards being added, and the way in.
    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "Create an account",
      }),
    ).toBeInTheDocument();
    expect(cardsShown()).toEqual(titles(cards));
    expect(screen.getAllByText("Self-reported")).toHaveLength(2);
    expect(screen.queryByRole("link", { name: /Add offline/ })).toBeNull();
    // What they come to together, above the list: the low ends added up, and the high ends.
    const total = screen.getByText(
      "Total estimated value · 2 task scorecards",
    ).parentElement!;
    expect(total).toHaveTextContent(
      formatUsdRange({
        lowUsd: OFFLINE_SYNC.estimate.lowUsd + RATE_LIMITER.estimate.lowUsd,
        highUsd: OFFLINE_SYNC.estimate.highUsd + RATE_LIMITER.estimate.highUsd,
      }),
    );
    // Each one can be saved as a picture before there's an account.
    fireEvent.click(screen.getByRole("button", { name: "Download PNGs" }));
    await waitFor(() => expect(downloadCardPngs).toHaveBeenCalledTimes(1));
    expect(
      titles(vi.mocked(downloadCardPngs).mock.calls[0][0] as Card[]),
    ).toEqual(titles(cards));
    createAccount();
    await seeHowItWorksAndAgree();

    // The profile shows them, newest first, each a link to its own page.
    expect(
      await screen.findByRole("heading", { level: 1, name: "dev-patel" }),
    ).toBeInTheDocument();
    await screen.findAllByRole("article");
    expect(cardsShown()).toEqual(titles(cards));
    expect(
      screen.getByRole("link", { name: new RegExp(OFFLINE_SYNC.task.title) }),
    ).toHaveAttribute("href", `/c/${OFFLINE_SYNC.id}`);
    expect(
      screen.getByRole("link", { name: /^Task scorecards/ }),
    ).toHaveTextContent("Task scorecards2");
    expect(screen.queryByText(/request/i)).not.toBeInTheDocument();
    expect(screen.queryByText(INSTALL_COMMAND)).not.toBeInTheDocument();
    expect(titles(await backend.listMyCards())).toEqual(titles(cards));

    // The link works once. Opened again, even by the account that used it, it has expired.
    cleanup();
    renderAt(`/claim/${claimToken}`);
    expect(
      await screen.findByRole("heading", { name: "This link has expired" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Add to my profile" }),
    ).toBeNull();
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
    expect(screen.getByRole("main")).toHaveTextContent(
      "Run this again to get a new link.",
    );
  });

  it("adds cards to the account already signed in, with one button", async () => {
    const backend = new MockBackend();
    await account(backend);
    await addCards(backend, [RATE_LIMITER]);
    const { claimToken } = await backend.uploadCards({ cards: [OFFLINE_SYNC] });
    renderAt(`/claim/${claimToken}`);
    expect(
      await screen.findByRole("heading", { name: "Add 1 task scorecard" }),
    ).toBeInTheDocument();
    expect(screen.getByText("sam@example.com")).toBeInTheDocument();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add to my profile" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "sam-rivera" }),
    ).toBeInTheDocument();
    await screen.findAllByRole("article");
    expect(cardsShown()).toEqual(titles([OFFLINE_SYNC, RATE_LIMITER]));
  });

  it("signs in from a claim link, and says so when the cards are someone else's", async () => {
    const backend = new MockBackend();
    await account(backend);
    const token = await addCards(backend, [OFFLINE_SYNC]);
    await backend.logout();
    await account(backend, "jordan@example.com", "jordan-kim");
    await backend.logout();

    // A link someone already used has expired for a signed-out visitor: no task scorecards, no form.
    renderAt(`/claim/${token}`);
    expect(
      await screen.findByRole("heading", { name: "This link has expired" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Email")).not.toBeInTheDocument();
    cleanup();

    // The same card uploaded again, claimed by a different account.
    const again = await backend.uploadCards({ cards: [OFFLINE_SYNC] });
    renderAt(`/claim/${again.claimToken}`);
    fireEvent.click(
      await screen.findByRole("button", {
        name: "Already have an account? Sign in",
      }),
    );
    fireEvent.change(screen.getByLabelText("Email"), {
      target: { value: "jordan@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: PASSWORD },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(
      await screen.findByText(
        "These task scorecards are already on another profile.",
      ),
    ).toBeInTheDocument();
    expect(await backend.listMyCards()).toEqual([]);
  });

  it("reads cards from a `#cards=` link, and refuses a link that doesn't work", async () => {
    const encoded = fragment({ cards: [RATE_LIMITER] });
    renderAt(`/claim/ccl_local_preview#cards=${encoded}`);
    expect(
      await screen.findByRole("heading", { name: "Create an account" }),
    ).toBeInTheDocument();
    expect(cardsShown()).toEqual([RATE_LIMITER.task.title]);
    cleanup();

    // In the demo, a link nobody uploaded holds the demo cards.
    renderAt("/claim/ccl_demo_link");
    expect(
      await screen.findByRole("heading", { name: "Create an account" }),
    ).toBeInTheDocument();
    expect(cardsShown()).toHaveLength(5);
    cleanup();

    for (const path of [
      "/claim/clm_old_upload",
      `/claim/ccl_broken_cards#cards=${fragment({ cards: [{ id: "tc_1" }] })}`,
    ]) {
      renderAt(path);
      expect(
        await screen.findByRole("heading", { name: "This link doesn't work" }),
      ).toBeInTheDocument();
      expect(
        screen.getByText("Run this again to get a new link."),
      ).toBeInTheDocument();
      expect(screen.getByText("pittari")).toBeInTheDocument();
      expect(screen.queryByRole("article")).not.toBeInTheDocument();
      expect(screen.queryByLabelText("Email")).not.toBeInTheDocument();
      cleanup();
    }
  });

  it("opens a card full size for its owner: copy its link, read its requests, delete it", async () => {
    const backend = new MockBackend();
    const sam = await account(backend);
    await addCards(backend, [OFFLINE_SYNC, RATE_LIMITER]);
    await ask(backend, OFFLINE_SYNC.id, {
      name: "Ada Park",
      email: "ada@lab.example",
      message: "Can we buy this task?\nWe'd need it this month.",
    });
    renderAt("/");

    // The list says which card has a request.
    const row = await screen.findByRole("article", {
      name: OFFLINE_SYNC.task.title,
    });
    expect(within(row).getByText("1 request")).toBeInTheDocument();
    expect(
      within(
        screen.getByRole("article", { name: RATE_LIMITER.task.title }),
      ).queryByText(/request/),
    ).not.toBeInTheDocument();
    fireEvent.click(
      within(screen.getByRole("main")).getByRole("button", {
        name: "Copy profile link",
      }),
    );
    await waitFor(() =>
      expect(copied).toEqual([`${window.location.origin}/u/${sam.profileId}`]),
    );
    fireEvent.click(row);

    // Full size: the summary and the footer are back.
    expect(
      await screen.findByText(OFFLINE_SYNC.task.summary),
    ).toBeInTheDocument();
    // Under it, every acceptance criterion, in order.
    const criteria = screen.getByRole("region", {
      name: /^Acceptance criteria/,
    });
    expect(
      within(criteria).getByRole("heading", { level: 2 }),
    ).toHaveTextContent(/^Acceptance criteria\s*5$/);
    expect(
      within(criteria)
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual(OFFLINE_SYNC.task.acceptanceCriteria);
    expect(screen.getByText("pittari.com")).toBeInTheDocument();
    expect(cardsShown()).toEqual([OFFLINE_SYNC.task.title]);
    expect(
      screen.getByRole("link", { name: "Task scorecards" }),
    ).toHaveAttribute("href", "/");
    expect(
      screen.queryByRole("button", { name: "Ask to buy this task" }),
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Copy link" }));
    expect(
      await screen.findByRole("button", { name: "Copied" }),
    ).toBeInTheDocument();
    expect(copied[1]).toBe(`${window.location.origin}/c/${OFFLINE_SYNC.id}`);
    expect(copied[1]).not.toMatch(/sam|@/);

    const requests = await screen.findByRole("region", { name: /^Requests/ });
    // A row holds a list of its own: the buyer's criteria.
    const [request] = await within(requests).findAllByRole("listitem");
    expect(within(request).getByText("Ada Park")).toBeInTheDocument();
    expect(
      within(request).getByRole("link", { name: "ada@lab.example" }),
    ).toHaveAttribute("href", "mailto:ada@lab.example");
    expect(
      within(request).getByText(
        /Can we buy this task\?\s+We'd need it this month\./,
      ),
    ).toBeInTheDocument();
    expect(request.querySelector("time")).toHaveTextContent(
      /^[A-Z][a-z]{2} \d{1,2}, \d{4}$/,
    );

    // Delete asks first.
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    let dialog = screen.getByRole("dialog", {
      name: "Delete this task scorecard?",
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(await backend.listMyCards()).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    dialog = screen.getByRole("dialog", {
      name: "Delete this task scorecard?",
    });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Delete task scorecard" }),
    );

    // Back on the profile, without it.
    expect(
      await screen.findByRole("heading", { level: 1, name: "sam-rivera" }),
    ).toBeInTheDocument();
    await screen.findAllByRole("article");
    expect(cardsShown()).toEqual([RATE_LIMITER.task.title]);
    expect(titles(await backend.listMyCards())).toEqual([
      RATE_LIMITER.task.title,
    ]);
    cleanup();
    renderAt(`/c/${OFFLINE_SYNC.id}`);
    expect(
      await screen.findByRole("heading", { name: "Task scorecard not found" }),
    ).toBeInTheDocument();
  });

  it("says so when a card has no requests yet, and shows nothing for criteria it doesn't have", async () => {
    const backend = new MockBackend();
    await account(backend);
    const bare = {
      ...RATE_LIMITER,
      task: { ...RATE_LIMITER.task, acceptanceCriteria: [] },
    };
    await addCards(backend, [bare]);
    renderAt(`/c/${RATE_LIMITER.id}`);
    expect(await screen.findByText("No requests yet")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/acceptance criteria/i);
  });

  it("shows a card to anyone with its link, and sends its owner a request", async () => {
    const backend = new MockBackend();
    const sam = await account(backend);
    await addCards(backend);
    await backend.logout();
    renderAt(`/c/${RATE_LIMITER.id}`);

    const card = await screen.findByRole("article", {
      name: RATE_LIMITER.task.title,
    });
    expect(within(card).getByText("Codex · GPT-6.2 Astra")).toBeInTheDocument();
    expect(within(card).getByText("91")).toBeInTheDocument();
    expect(within(card).getByText("Estimated value")).toBeInTheDocument();
    for (const criterion of RATE_LIMITER.task.acceptanceCriteria)
      expect(screen.getByText(criterion)).toBeInTheDocument();
    // A visitor gets none of the owner's controls, and never the owner's email.
    for (const name of ["Copy link", "Delete"])
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: /Requests/ })).toBeNull();
    expect(document.body.textContent).not.toContain("sam@example.com");
    expect(screen.getByRole("link", { name: "sam-rivera" })).toHaveAttribute(
      "href",
      `/u/${sam.profileId}`,
    );
    // Signed out, the corner holds a small way in.
    expect(
      screen.getByRole("link", { name: "Get your own quote" }),
    ).toHaveAttribute("href", "/start");

    fireEvent.click(
      screen.getByRole("button", { name: "Ask to buy this task" }),
    );
    const dialog = screen.getByRole("dialog", { name: "Ask to buy this task" });
    const field = (label: string) =>
      within(dialog).getByLabelText(label) as HTMLInputElement;
    const rows = () =>
      within(dialog)
        .getAllByLabelText(/^Criterion \d+$/)
        .map((row) => (row as HTMLInputElement).value);
    const send = () =>
      fireEvent.click(
        within(dialog).getByRole("button", { name: "Send to sam-rivera" }),
      );
    for (const label of ["Name", "Email", "Offer"])
      expect(field(label)).toBeRequired();
    expect(field("Message (optional)")).not.toBeRequired();
    fireEvent.change(field("Name"), { target: { value: "Ada Park" } });
    fireEvent.change(field("Email"), { target: { value: "ada@lab.example" } });

    // The criteria start as the task's own. Rows can be removed down to one, and added up to 12.
    const own = RATE_LIMITER.task.acceptanceCriteria;
    expect(rows()).toEqual(own);
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Remove criterion 1" }),
    );
    expect(rows()).toEqual(own.slice(1));
    while (rows().length > 1)
      fireEvent.click(
        within(dialog).getByRole("button", { name: "Remove criterion 2" }),
      );
    expect(
      within(dialog).queryByRole("button", { name: /^Remove criterion/ }),
    ).not.toBeInTheDocument();
    const add = () =>
      within(dialog).queryByRole("button", { name: "Add a criterion" });
    while (add()) fireEvent.click(add()!);
    expect(rows()).toHaveLength(12);
    while (rows().length > 2)
      fireEvent.click(
        within(dialog).getByRole("button", { name: "Remove criterion 3" }),
      );

    // Nothing is sent without a criterion and an offer in whole dollars.
    fireEvent.change(field("Criterion 1"), { target: { value: "  " } });
    fireEvent.change(field("Criterion 2"), { target: { value: "" } });
    fireEvent.change(field("Offer"), { target: { value: "1,200" } });
    send();
    expect(
      await within(dialog).findByText("Add at least one criterion."),
    ).toBeInTheDocument();
    fireEvent.change(field("Criterion 2"), {
      target: { value: " Stays fair under 10,000 clients " },
    });
    for (const bad of ["0", "12.50", "free", "100001"]) {
      fireEvent.change(field("Offer"), { target: { value: bad } });
      send();
      expect(
        await within(dialog).findByText(
          "Enter an offer in whole dollars, from $1 to $100,000.",
        ),
      ).toBeInTheDocument();
    }
    expect(backend.latestRequestPath(RATE_LIMITER.id)).toBeNull();
    // The backend's answer is shown when it refuses.
    fireEvent.change(field("Offer"), { target: { value: "$1,200" } });
    fireEvent.change(field("Name"), { target: { value: "   " } });
    fireEvent.submit(field("Name").closest("form")!);
    expect(
      await within(dialog).findByText(
        "Enter your name, in up to 100 characters.",
      ),
    ).toBeInTheDocument();
    fireEvent.change(field("Name"), { target: { value: "Ada Park" } });
    fireEvent.change(field("Message (optional)"), {
      target: { value: "We'd like to buy this task." },
    });
    send();

    // The request waits for the buyer to open the link in their email.
    const status = await screen.findByRole("status");
    expect(within(status).getByText("Confirm by email")).toBeInTheDocument();
    expect(within(status).getByText("ada@lab.example")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Ask to buy this task" }),
    ).not.toBeInTheDocument();
    const link = backend.latestRequestPath(RATE_LIMITER.id)!;
    expect(link).toMatch(/^\/r\/rqt_/);
    // With no inbox in the demo, the page stands in for the email.
    expect(
      within(status).getByRole("link", { name: "Demo: open the emailed link" }),
    ).toHaveAttribute("href", link);
    cleanup();

    // Until then the owner hears nothing of it.
    await backend.login({ email: "sam@example.com", password: PASSWORD });
    expect(await backend.listCardRequests(RATE_LIMITER.id)).toEqual([]);
    await backend.logout();
    renderAt(link);
    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: RATE_LIMITER.task.title,
      }),
    ).toBeInTheDocument();
    cleanup();

    // Confirmed, the owner sees it on the profile and on the task's page.
    await backend.login({ email: "sam@example.com", password: PASSWORD });
    renderAt("/");
    const row = await screen.findByRole("article", {
      name: RATE_LIMITER.task.title,
    });
    expect(within(row).getByText("1 request")).toBeInTheDocument();
    fireEvent.click(row);
    const requests = await screen.findByRole("region", { name: /^Requests/ });
    expect(
      await within(requests).findByText("We'd like to buy this task."),
    ).toBeInTheDocument();
    expect(within(requests).getByText("Ada Park")).toBeInTheDocument();
    expect(within(requests).getByText("$1,200")).toBeInTheDocument();
    expect(
      within(requests).getByText("Stays fair under 10,000 clients"),
    ).toBeInTheDocument();
  });

  it("shows a profile to anyone with its link: the name and the cards", async () => {
    const backend = new MockBackend();
    const sam = await account(backend);
    await addCards(backend);
    await ask(backend, OFFLINE_SYNC.id);
    await backend.logout();
    renderAt(`/u/${sam.profileId}`);

    expect(
      await screen.findByRole("heading", { level: 1, name: "sam-rivera" }),
    ).toBeInTheDocument();
    expect(cardsShown()).toEqual(titles(DEMO_CARDS));
    // Nothing of the account but its name: no email, no requests, no tabs.
    expect(document.body.textContent).not.toMatch(/@|request/i);
    expect(screen.queryByRole("navigation", { name: "Profile" })).toBeNull();
    expect(
      screen.getByRole("link", { name: "Get your own quote" }),
    ).toHaveAttribute("href", "/start");
    fireEvent.click(
      screen.getByRole("link", { name: new RegExp(RATE_LIMITER.task.title) }),
    );
    expect(
      await screen.findByRole("button", { name: "Ask to buy this task" }),
    ).toBeInTheDocument();
    cleanup();

    renderAt("/u/p_nobody");
    expect(
      await screen.findByRole("heading", { name: "Profile not found" }),
    ).toBeInTheDocument();
    cleanup();

    // Another signed-in person sees the same page, with their own menu.
    await account(backend, "jordan@example.com", "jordan-kim");
    renderAt(`/u/${sam.profileId}`);
    expect(
      await screen.findByRole("heading", { level: 1, name: "sam-rivera" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Menu" })).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Get your own quote" }),
    ).toBeNull();
    cleanup();
    renderAt(`/c/${OFFLINE_SYNC.id}`);
    expect(
      await screen.findByRole("button", { name: "Ask to buy this task" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
  });

  it("lists the bounties on their own tab of the profile", async () => {
    await account(new MockBackend());
    renderAt("/");
    const tabs = await screen.findByRole("navigation", { name: "Profile" });
    expect(
      within(tabs)
        .getAllByRole("link")
        .map((tab) => [tab.textContent, tab.getAttribute("href")]),
    ).toEqual([
      ["Task scorecards", "/"],
      ["Bounties", "/bounties"],
    ]);
    expect(
      within(tabs).getByRole("link", { name: "Task scorecards" }),
    ).toHaveAttribute("aria-current", "page");
    fireEvent.click(within(tabs).getByRole("link", { name: "Bounties" }));

    const rows = await within(screen.getByRole("main")).findAllByRole(
      "listitem",
    );
    expect(rows).toHaveLength(BOUNTIES.length);
    BOUNTIES.forEach((bounty, i) => {
      expect(rows[i]).toHaveTextContent(bounty.title);
      expect(rows[i]).toHaveTextContent(bounty.field);
      expect(rows[i]).toHaveTextContent(formatUsd(bounty.rewardUsd));
      expect(within(rows[i]).getByRole("link")).toHaveAttribute(
        "href",
        `/bounties/${bounty.id}`,
      );
    });
    expect(
      within(tabs).getByRole("link", { name: "Bounties" }),
    ).toHaveAttribute("aria-current", "page");
    // The list explains itself: no paragraph above it.
    expect(screen.getByRole("main").querySelectorAll("p")).toHaveLength(0);
  });

  it("shows a bounty's task and every criterion a solution must meet", async () => {
    await account(new MockBackend());
    const bounty = BOUNTIES[0];
    renderAt(`/bounties/${bounty.id}`);
    expect(
      await screen.findByRole("heading", { name: bounty.title }),
    ).toBeInTheDocument();
    expect(screen.getByText(bounty.description)).toBeInTheDocument();
    expect(screen.getByText(formatUsd(bounty.rewardUsd))).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Acceptance criteria" }),
    ).toBeInTheDocument();
    for (const criterion of bounty.criteria)
      expect(screen.getByText(criterion)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Bounties" })).toHaveAttribute(
      "href",
      "/bounties",
    );

    cleanup();
    renderAt("/bounties/no-such-bounty");
    expect(
      await screen.findByRole("navigation", { name: "Profile" }),
    ).toBeInTheDocument();
  });

  it("submits one of your task cards to a bounty, and withdraws it", async () => {
    const backend = new MockBackend();
    await account(backend);
    await addCards(backend);
    const bounty = BOUNTIES[6];
    const card = DEMO_CARDS[2];
    renderAt(`/bounties/${bounty.id}`);

    expect(
      await screen.findByRole("heading", { name: "Choose a task scorecard" }),
    ).toBeInTheDocument();
    const submit = await screen.findByRole("button", {
      name: "Submit for review",
    });
    expect(submit).toBeDisabled();
    // A search box over the cards they already have
    const search = screen.getByRole("combobox", {
      name: "Choose a task scorecard",
    });
    expect(screen.queryByRole("option")).not.toBeInTheDocument();
    fireEvent.focus(search);
    expect(
      screen.getAllByRole("option").map((option) => option.textContent),
    ).toEqual(
      DEMO_CARDS.map(
        (c) => `${c.task.title}${c.agent.harnessName} · ${c.agent.modelName}`,
      ),
    );
    fireEvent.change(search, { target: { value: "no such card" } });
    expect(screen.getByText("No matching task scorecards")).toBeInTheDocument();
    // By agent as well as by title
    fireEvent.change(search, { target: { value: "hermes" } });
    expect(screen.getAllByRole("option")).toHaveLength(1);
    fireEvent.change(search, {
      target: { value: card.task.title.slice(5, 20).toUpperCase() },
    });
    expect(screen.getAllByRole("option")).toHaveLength(1);
    fireEvent.keyDown(search, { key: "Enter" });
    expect(search).toHaveValue(card.task.title);
    expect(screen.queryByRole("option")).not.toBeInTheDocument();
    fireEvent.click(submit);

    expect(
      await screen.findByRole("heading", { name: "Your submission" }),
    ).toBeInTheDocument();
    expect(screen.getByText(card.task.title)).toBeInTheDocument();
    expect(screen.getByText("In review")).toBeInTheDocument();
    expect((await new MockBackend().getBounty(bounty.id)).submission).toEqual(
      expect.objectContaining({ cardId: card.id, status: "in_review" }),
    );

    // The list shows where it stands.
    cleanup();
    renderAt("/bounties");
    const row = await screen.findByRole("link", {
      name: new RegExp(bounty.field),
    });
    expect(row.textContent).toContain("In review");

    cleanup();
    renderAt(`/bounties/${bounty.id}`);
    fireEvent.click(await screen.findByRole("button", { name: "Withdraw" }));
    expect(
      await screen.findByRole("button", { name: "Submit for review" }),
    ).toBeInTheDocument();
    expect(
      (await new MockBackend().getBounty(bounty.id)).submission,
    ).toBeNull();
  });

  it("only ever offers cards you already have", async () => {
    await account(new MockBackend());
    renderAt(`/bounties/${BOUNTIES[0].id}`);
    fireEvent.focus(
      await screen.findByRole("combobox", { name: "Choose a task scorecard" }),
    );
    expect(screen.getByText("No task scorecards yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Your profile" })).toHaveAttribute(
      "href",
      "/",
    );
    expect(screen.queryByRole("option")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Submit for review" }),
    ).toBeDisabled();
  });

  it("has one bounty per kind of codebase, each with a full checklist", () => {
    expect(BOUNTIES.map((b) => b.field)).toEqual([
      "Chip design",
      "Embedded firmware and PCB design",
      "RF, antennas and electromagnetics",
      "ML systems and kernels",
      "Guidance, navigation and control",
      "Applied cryptography",
      "Formal methods",
      "Licensed vulnerability research",
      "Robotics control and planning",
      "Structural analysis and FEM",
      "Advanced math and physics",
    ]);
    expect(new Set(BOUNTIES.map((b) => b.id)).size).toBe(BOUNTIES.length);
    for (const bounty of BOUNTIES) {
      expect(bounty.criteria.length).toBeGreaterThanOrEqual(9);
      expect(new Set(bounty.criteria).size).toBe(bounty.criteria.length);
      expect(bounty.rewardUsd).toBeGreaterThan(0);
      const words = [bounty.title, bounty.description, ...bounty.criteria];
      expect(words.join(" ")).not.toMatch(/—|\$/);
    }
  });

  it("keeps only the account in Settings, and deletes it only once you type it out", async () => {
    const backend = new MockBackend();
    const sam = await account(backend);
    await addCards(backend);
    renderAt("/settings");
    expect(
      await screen.findByRole("heading", { level: 1, name: "Settings" }),
    ).toBeInTheDocument();
    expect(screen.getByText("sam@example.com")).toBeInTheDocument();
    // Nothing about projects or uploads is left on it.
    expect(screen.getByRole("main").textContent).not.toMatch(
      /project|upload|listing|repo/i,
    );
    const zone = await screen.findByRole("region", { name: "Danger zone" });
    expect(zone.textContent).toContain(
      "Your account, task scorecards and requests will be deleted.",
    );
    fireEvent.click(
      within(zone).getByRole("button", { name: "Delete my account" }),
    );
    const dialog = screen.getByRole("dialog", { name: "Delete your account?" });
    const confirm = within(dialog).getByRole("button", {
      name: "Delete my account",
    });
    const typed = within(dialog).getByLabelText(
      'Type "delete my account" to confirm',
    );
    expect(confirm).toBeDisabled();
    fireEvent.change(typed, { target: { value: "delete my" } });
    expect(confirm).toBeDisabled();
    // Enter does not get around it either.
    fireEvent.submit(typed.closest("form")!);
    expect(await backend.getCurrentUser()).not.toBeNull();

    fireEvent.change(typed, { target: { value: "delete my account" } });
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);
    expect(
      await screen.findByRole("heading", { name: "Account deleted" }),
    ).toBeInTheDocument();
    expect(await backend.getCurrentUser()).toBeNull();

    // Its cards and its profile went with it.
    cleanup();
    renderAt(`/c/${OFFLINE_SYNC.id}`);
    expect(
      await screen.findByRole("heading", { name: "Task scorecard not found" }),
    ).toBeInTheDocument();
    cleanup();
    renderAt(`/u/${sam.profileId}`);
    expect(
      await screen.findByRole("heading", { name: "Profile not found" }),
    ).toBeInTheDocument();
    cleanup();
    renderAt("/settings");
    expect(
      await screen.findByRole("heading", { name: "Create your account" }),
    ).toBeInTheDocument();
  });

  it("takes a quote request for data that isn't code, then returns to how it works", async () => {
    await new MockBackend().register({
      username: "jordan",
      email: "jordan@example.com",
      password: PASSWORD,
    });
    renderAt("/onboarding/how-it-works");
    const howItWorks = () =>
      screen.findByRole("heading", { name: HOW_IT_WORKS });
    const notCode = () =>
      screen.queryByRole("button", {
        name: "Request a quote for a custom dataset",
      });
    await howItWorks();
    fireEvent.click(notCode()!);

    expect(
      await screen.findByRole("heading", { name: "Get a custom quote" }),
    ).toBeInTheDocument();
    const choices = (question: RegExp) =>
      within(screen.getByRole("group", { name: question }));
    expect(
      choices(/types of data/)
        .getAllByRole("checkbox")
        .map((box) => box.closest("label")!.textContent),
    ).toEqual([...DATA_TYPES]);
    expect(
      choices(/industries/)
        .getAllByRole("checkbox")
        .map((box) => box.closest("label")!.textContent),
    ).toEqual([...INDUSTRIES]);

    // Every question has to be answered.
    const send = () =>
      fireEvent.click(screen.getByRole("button", { name: "Request a quote" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    send();
    expect(screen.getAllByRole("alert")).toHaveLength(6);

    fireEvent.change(screen.getByLabelText("Full name"), {
      target: { value: " Jordan Kim " },
    });
    const pick = (question: RegExp, option: string) =>
      fireEvent.click(choices(question).getByLabelText(option));
    pick(/size/, "<1GB");
    pick(/size/, "10-100GB");
    pick(/types of data/, "Support tickets");
    pick(/types of data/, "Legal contracts");
    pick(/types of data/, "Other audio");
    pick(/types of data/, "Legal contracts");
    pick(/industries/, "Healthcare");
    pick(/language/, "Spanish");
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    send();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    pick(/permission/, "No");
    send();

    // Back where they were, with setup still open to them.
    await howItWorks();
    expect(screen.getByText(QUOTE_REQUESTED)).toBeInTheDocument();
    expect(notCode()).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Review agreements" }),
    ).toBeEnabled();
    const saved = JSON.parse(localStorage.getItem(STATE_KEY)!);
    expect(Object.values(saved.quoteRequests)).toEqual([
      {
        fullName: "Jordan Kim",
        datasetSize: "10-100GB",
        dataTypes: ["Support tickets", "Other audio"],
        industries: ["Healthcare"],
        primaryLanguage: "Spanish",
        canLicense: false,
      },
    ]);

    // Still there after a reload, and the form isn't offered twice.
    cleanup();
    renderAt("/onboarding/quote");
    await howItWorks();
    expect(screen.getByText(QUOTE_REQUESTED)).toBeInTheDocument();
  });

  it("lets someone who is set up read how it works again, and go straight back", async () => {
    await account(new MockBackend());
    renderAt("/onboarding/how-it-works");
    expect(
      await screen.findByRole("heading", { name: HOW_IT_WORKS }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "sam-rivera" }),
    ).toBeInTheDocument();
  });
});

describe("buying a task", () => {
  const copied: string[] = [];
  const ID = OFFLINE_SYNC.id;

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    copied.length = 0;
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: async (text: string) => void copied.push(text) },
    });
  });

  /** Sam, signed in, with one task scorecard on the profile. */
  async function seller(backend: MockBackend) {
    const sam = await account(backend);
    await addCards(backend, [OFFLINE_SYNC]);
    return sam;
  }
  const signInAsSam = (backend: MockBackend) =>
    backend.login({ email: "sam@example.com", password: PASSWORD });

  /** The step the buyer's page marks as where the request stands. */
  const currentStep = () =>
    within(screen.getByRole("list", { name: "Status" }))
      .getAllByRole("listitem")
      .filter((step) => step.getAttribute("aria-current") === "step")
      .map((step) => step.textContent);

  it("takes a request from sent to paid out, one step at a time", async () => {
    const backend = new MockBackend();
    const sam = await seller(backend);
    await backend.sendCardRequest(ID, ASK);
    const token = backend.latestRequestPath(ID)!.split("/").pop()!;
    const buyer = async () => (await backend.getBuyerRequest(token))!;
    const mine = async () => (await backend.listCardRequests(ID))[0];

    // Until the buyer opens their link, the seller hears nothing.
    expect((await buyer()).status).toBe("unconfirmed");
    expect(await backend.listCardRequests(ID)).toEqual([]);
    expect((await backend.listMyCards())[0].requestCount).toBe(0);
    const confirmed = (await backend.confirmBuyerRequest(token))!;
    expect(confirmed).toEqual({
      title: OFFLINE_SYNC.task.title,
      cardId: ID,
      seller: "sam-rivera",
      message: ASK.message,
      criteria: ASK.criteria.map((text) => ({ text, met: null })),
      offerUsd: 1200,
      status: "open",
      verified: false,
      canPay: false,
      createdAt: expect.any(String),
    });
    // Opening the link again changes nothing.
    expect(await backend.confirmBuyerRequest(token)).toEqual(confirmed);
    expect((await backend.listMyCards())[0].requestCount).toBe(1);
    const { id } = await mine();

    // Nothing can be accepted or paid for before Pittari has checked an upload.
    await expect(backend.acceptRequest(id)).rejects.toThrow(
      "Upload the task first, so Pittari can check it.",
    );
    await expect(backend.startCheckout(token)).rejects.toThrow(
      "The seller hasn't accepted this request.",
    );
    await backend.checkRequest(id, [true, null]);
    expect(await mine()).toMatchObject({
      status: "checked",
      checkedAt: expect.any(String),
      criteria: [
        { text: ASK.criteria[0], met: true },
        { text: ASK.criteria[1], met: null },
      ],
    });
    // The check is what makes a task scorecard verified, everywhere it is shown.
    expect((await backend.listMyCards())[0].verified).toBe(true);
    expect((await backend.getPublicCard(ID)).card.verified).toBe(true);
    expect(
      (await backend.getPublicProfile(sam.profileId)).cards[0].verified,
    ).toBe(true);
    // The buyer still sees only what they wrote.
    expect(await buyer()).toEqual(confirmed);

    // Accepting is the seller's approval to share: now the buyer sees the check, and can pay.
    expect((await backend.acceptRequest(id)).status).toBe("accepted");
    expect((await backend.acceptRequest(id)).status).toBe("accepted");
    expect(await buyer()).toMatchObject({
      status: "accepted",
      verified: true,
      canPay: true,
      criteria: [{ met: true }, { met: null }],
    });
    const { url } = await backend.startCheckout(token);
    expect(new URL(url).pathname).toBe(`/r/${token}`);
    expect(await buyer()).toMatchObject({ status: "paid", canPay: false });
    expect(await mine()).toMatchObject({
      status: "paid",
      paidAt: expect.any(String),
    });
    await expect(backend.startCheckout(token)).rejects.toThrow(
      "This request is already paid.",
    );
    await expect(backend.declineRequest(id)).rejects.toThrow(
      "This request is already paid.",
    );
    // While the seller is owed for it, the task and the account stay.
    await expect(backend.deleteCard(ID)).rejects.toThrow(
      "A buyer paid for this task. Delete it once you've been paid.",
    );
    await expect(backend.deleteAccount()).rejects.toThrow(
      "A buyer paid for one of your tasks. Delete your account once you've been paid.",
    );

    // The rest is done by hand, by the one admin. To everyone else there is nothing there.
    expect(await backend.getAdminQueue()).toBeNull();
    await expect(backend.markSaleDelivered(id)).rejects.toThrow();
    await backend.logout();
    await adminAccount(backend);
    const queue = (await backend.getAdminQueue())!;
    expect(queue.deletions).toEqual([]);
    expect(queue.sales).toEqual([
      {
        id,
        cardId: ID,
        title: OFFLINE_SYNC.task.title,
        offerUsd: 1200,
        buyer: { name: "Kim Lee", email: "kim@lab.example" },
        seller: { name: "sam-rivera", email: "sam@example.com" },
        uploadId: expect.stringMatching(/^up_/),
        paidAt: expect.any(String),
        deliveredAt: null,
        paidOutAt: null,
      },
    ]);
    const delivered = await backend.markSaleDelivered(id);
    expect(delivered.deliveredAt).not.toBeNull();
    expect((await backend.markSaleDelivered(id)).deliveredAt).toBe(
      delivered.deliveredAt,
    );
    expect((await buyer()).status).toBe("delivered");
    expect((await backend.getAdminQueue())!.sales).toHaveLength(1);
    expect((await backend.markSalePaidOut(id)).paidOutAt).not.toBeNull();
    // Delivered and paid out, a sale leaves the queue.
    expect((await backend.getAdminQueue())!.sales).toEqual([]);
    expect((await buyer()).status).toBe("delivered");
    await backend.logout();

    await signInAsSam(backend);
    expect(await mine()).toMatchObject({
      status: "paid_out",
      paidOutAt: expect.any(String),
    });
    // Paid, the seller may delete the task. The buyer keeps their page, without its link.
    await backend.deleteCard(ID);
    expect(await buyer()).toMatchObject({
      title: OFFLINE_SYNC.task.title,
      cardId: null,
      status: "delivered",
    });
  });

  it("forgets a request nobody confirmed in 48 hours, and never accepts one the seller declined", async () => {
    const backend = new MockBackend();
    await seller(backend);
    await backend.sendCardRequest(ID, ASK);
    const token = backend.latestRequestPath(ID)!.split("/").pop()!;
    const age = (ms: number) => {
      const saved = JSON.parse(localStorage.getItem(STATE_KEY)!);
      for (const request of Object.values<{ createdAt: string }>(
        saved.buyRequests,
      ))
        request.createdAt = new Date(Date.now() - ms).toISOString();
      localStorage.setItem(STATE_KEY, JSON.stringify(saved));
    };
    age(CONFIRM_TTL_MS - 60_000);
    expect(await backend.getBuyerRequest(token)).not.toBeNull();
    age(CONFIRM_TTL_MS + 1000);
    expect(await backend.getBuyerRequest(token)).toBeNull();
    expect(await backend.confirmBuyerRequest(token)).toBeNull();
    await expect(backend.startCheckout(token)).rejects.toThrow(
      "Request not found.",
    );
    expect(await backend.getBuyerRequest("rqt_nothing")).toBeNull();

    // A confirmed one never runs out.
    const kept = await ask(backend, ID);
    age(CONFIRM_TTL_MS * 10);
    expect((await backend.getBuyerRequest(kept.token))!.status).toBe("open");

    expect((await backend.declineRequest(kept.id)).status).toBe("declined");
    expect((await backend.declineRequest(kept.id)).declinedAt).not.toBeNull();
    await expect(backend.acceptRequest(kept.id)).rejects.toThrow(
      "You declined this request.",
    );
    await expect(backend.checkRequest(kept.id)).rejects.toThrow(
      "Request not found.",
    );
    expect(await backend.getBuyerRequest(kept.token)).toMatchObject({
      status: "declined",
      canPay: false,
      verified: false,
    });
  });

  it("still opens demo data saved before requests had an offer", async () => {
    const backend = new MockBackend();
    await seller(backend);
    // The same data as this browser would have saved it before.
    const saved = JSON.parse(localStorage.getItem(STATE_KEY)!);
    for (const key of ["buyRequests", "emailTokens", "uploads"])
      delete saved[key];
    for (const entry of Object.values<{ user: Record<string, unknown> }>(
      saved.users,
    )) {
      delete entry.user.emailConfirmed;
      delete entry.user.deletionRequestedAt;
    }
    saved.requests[ID] = [
      {
        id: "req_old1",
        name: "Ada Park",
        email: "ada@lab.example",
        message: "Can we buy this task?",
        createdAt: "2026-12-10T09:00:00.000Z",
      },
    ];
    localStorage.setItem(STATE_KEY, JSON.stringify(saved));

    expect(await backend.getCurrentUser()).toMatchObject({
      emailConfirmed: false,
      deletionRequestedAt: null,
    });
    const old = {
      id: "req_old1",
      cardId: null,
      buyer: { name: "Ada Park", email: "ada@lab.example" },
      message: "Can we buy this task?",
      criteria: [],
      offerUsd: null,
      status: "open",
      createdAt: "2026-12-10T09:00:00.000Z",
      checkedAt: null,
      acceptedAt: null,
      declinedAt: null,
      paidAt: null,
      paidOutAt: null,
    };
    expect(await backend.listCardRequests(ID)).toEqual([old]);
    // An old message can't be answered. A new request lines up after it.
    await expect(backend.acceptRequest("req_old1")).rejects.toThrow(
      "Request not found.",
    );
    const kim = await ask(backend, ID);
    expect((await backend.listCardRequests(ID)).map((r) => r.id)).toEqual([
      "req_old1",
      kim.id,
    ]);
    expect((await backend.listMyCards())[0].requestCount).toBe(2);

    // On the page it is a plain message: no offer, no status, nothing to press.
    renderAt(`/c/${ID}`);
    const row = (await screen.findByText("Ada Park")).closest("li")!;
    expect(within(row).getByText("Can we buy this task?")).toBeInTheDocument();
    expect(within(row).queryByRole("button")).not.toBeInTheDocument();
    expect(row.textContent).not.toMatch(/\$|New|Private|pittari/);
    // Newest first: the request sits above it.
    const names = [
      ...screen
        .getByRole("region", { name: /^Requests/ })
        .querySelectorAll(":scope > ul > li"),
    ].map((li) => li.querySelector("span")!.textContent);
    expect(names).toEqual(["Kim Lee", "Ada Park"]);
  });

  it("shows a buyer their request from sent to delivered, and the work only once the seller accepts", async () => {
    const backend = new MockBackend();
    await seller(backend);
    await backend.logout();
    await backend.sendCardRequest(ID, ASK);
    const link = backend.latestRequestPath(ID)!;
    const token = link.split("/").pop()!;
    const open = async () => {
      cleanup();
      renderAt(link);
      return screen.findByRole("heading", {
        level: 1,
        name: OFFLINE_SYNC.task.title,
      });
    };

    // Opening the link is what confirms the request. No account is needed.
    const heading = await open();
    expect(within(heading).getByRole("link")).toHaveAttribute(
      "href",
      `/c/${ID}`,
    );
    expect((await backend.getBuyerRequest(token))!.status).toBe("open");
    expect(currentStep()).toEqual(["Sent"]);
    expect(
      within(screen.getByRole("list", { name: "Status" }))
        .getAllByRole("listitem")
        .map((step) => step.textContent),
    ).toEqual(["Sent", "Accepted", "Paid", "Delivered"]);
    const main = screen.getByRole("main");
    expect(within(main).getByText("sam-rivera")).toBeInTheDocument();
    expect(within(main).getByText("$1,200")).toBeInTheDocument();
    expect(within(main).getByText(ASK.message!)).toBeInTheDocument();
    const criteria = () =>
      within(screen.getByRole("region", { name: "Your criteria" }))
        .getAllByRole("listitem")
        .map((item) => item.textContent);
    expect(criteria()).toEqual(ASK.criteria);
    // Nothing about the work yet, nothing to pay, and never the seller's email.
    expect(screen.queryByText("Verified")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Pay/ })).toBeNull();
    expect(document.body.textContent).not.toContain("sam@example.com");

    // Pittari's check alone changes nothing for the buyer.
    await signInAsSam(backend);
    const [{ id }] = await backend.listCardRequests(ID);
    await backend.checkRequest(id, [true, false]);
    await backend.logout();
    await open();
    expect(currentStep()).toEqual(["Sent"]);
    expect(criteria()).toEqual(ASK.criteria);
    expect(screen.queryByText("Verified")).not.toBeInTheDocument();

    // Accepted: each criterion is marked, the task is Verified, and there is one thing to do.
    await signInAsSam(backend);
    await backend.acceptRequest(id);
    await backend.logout();
    await open();
    expect(currentStep()).toEqual(["Accepted"]);
    expect(criteria()).toEqual([
      `Met${ASK.criteria[0]}`,
      `Not met${ASK.criteria[1]}`,
    ]);
    expect(screen.getByText("Verified")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Pay $1,200" }));
    await waitFor(() => expect(currentStep()).toEqual(["Paid"]));
    expect(screen.queryByRole("button", { name: /^Pay/ })).toBeNull();
    expect((await backend.getBuyerRequest(token))!.status).toBe("paid");

    await adminAccount(backend);
    await backend.markSaleDelivered(id);
    await backend.markSalePaidOut(id);
    await backend.logout();
    await open();
    expect(currentStep()).toEqual(["Delivered"]);

    // Once the task scorecard is gone, its title stays and links nowhere.
    await signInAsSam(backend);
    await backend.deleteCard(ID);
    await backend.logout();
    const plain = await open();
    expect(within(plain).queryByRole("link")).toBeNull();
    expect(currentStep()).toEqual(["Delivered"]);
  });

  it("checks on a payment for a moment after the buyer comes back from paying", async () => {
    const backend = new MockBackend();
    await seller(backend);
    const { id, token } = await ask(backend, ID);
    await backend.checkRequest(id);
    await backend.acceptRequest(id);
    await backend.logout();
    // What the page left behind when it sent this tab away to pay.
    sessionStorage.setItem("pittari_paying", token);
    renderAt(`/r/${token}`);
    await screen.findByRole("button", { name: "Pay $1,200" });
    expect(currentStep()).toEqual(["Accepted"]);

    // The payment lands a moment later, and the page finds out by itself.
    await backend.startCheckout(token);
    await waitFor(() => expect(currentStep()).toEqual(["Paid"]), {
      timeout: 4000,
    });
    expect(screen.queryByRole("button", { name: /^Pay/ })).toBeNull();
    expect(sessionStorage.getItem("pittari_paying")).toBeNull();
  });

  it("says so when a request was declined, and when a link leads nowhere", async () => {
    const backend = new MockBackend();
    await seller(backend);
    const { id, token } = await ask(backend, ID);
    await backend.declineRequest(id);
    await backend.logout();
    renderAt(`/r/${token}`);
    expect(await screen.findByText("Declined")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Status" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Pay/ })).toBeNull();
    expect(screen.getByText(ASK.criteria[0])).toBeInTheDocument();
    cleanup();

    renderAt("/r/rqt_nothing");
    expect(
      await screen.findByRole("heading", { name: "Request not found" }),
    ).toBeInTheDocument();
  });

  it("shows the owner each request: check it, upload it, then accept or decline", async () => {
    const backend = new MockBackend();
    await seller(backend);
    const kim = await ask(backend, ID);
    const bo = await ask(backend, ID, {
      name: "Bo Chen",
      email: "bo@lab.example",
      criteria: ["Runs on Linux", "Has a changelog", "Ships its docs"],
      offerUsd: 300,
      message: "",
    });
    renderAt(`/c/${ID}`);

    const row = (name: string) =>
      within(screen.getByRole("region", { name: /^Requests/ }))
        .getByText(name)
        .closest("li")!;
    await screen.findByText("Kim Lee");
    expect(
      within(screen.getByRole("region", { name: /^Requests/ })).getByRole(
        "heading",
        { level: 2 },
      ),
    ).toHaveTextContent(/^Requests\s*2$/);

    // New: the buyer, their offer and criteria, and the two commands to run.
    const kimRow = () => within(row("Kim Lee"));
    expect(kimRow().getByText("New")).toBeInTheDocument();
    expect(kimRow().getByText("$1,200")).toBeInTheDocument();
    expect(
      kimRow().getByRole("link", { name: "kim@lab.example" }),
    ).toHaveAttribute("href", "mailto:kim@lab.example");
    for (const criterion of ASK.criteria)
      expect(kimRow().getByText(criterion)).toBeInTheDocument();
    expect(kimRow().getByText(ASK.message!)).toBeInTheDocument();
    expect(kimRow().queryByText(/^(Met|Not met|Unclear)$/)).toBeNull();
    expect(kimRow().getByText(`pittari check ${kim.id}`)).toBeInTheDocument();
    expect(kimRow().getByText("Upload to accept")).toBeInTheDocument();
    expect(
      kimRow().getByText(`pittari upload --request ${kim.id}`),
    ).toBeInTheDocument();
    for (const copy of kimRow().getAllByRole("button", { name: "Copy" }))
      fireEvent.click(copy);
    await waitFor(() =>
      expect(copied).toEqual([
        `pittari check ${kim.id}`,
        `pittari upload --request ${kim.id}`,
      ]),
    );
    // Nothing of the seller's has gone anywhere, and it can't be accepted unchecked.
    expect(
      kimRow().getByText("Shared with Kim Lee only if you accept and they pay"),
    ).toBeInTheDocument();
    expect(
      kimRow().getByRole("button", {
        name: "Accept $1,200 · share with Kim Lee",
      }),
    ).toBeDisabled();
    expect(kimRow().getByRole("button", { name: "Decline" })).toBeEnabled();
    expect(
      within(screen.getByRole("article")).getByText("Self-reported"),
    ).toBeInTheDocument();

    // The demo stands in for the upload: once Pittari has checked it, the task is Verified.
    fireEvent.click(
      kimRow().getByRole("button", { name: "Demo: run Pittari's check" }),
    );
    expect(await kimRow().findByText("Checked")).toBeInTheDocument();
    expect(kimRow().getAllByText("Met")).toHaveLength(2);
    expect(kimRow().queryByText(/pittari upload/)).toBeNull();
    await waitFor(() =>
      expect(
        within(screen.getByRole("article")).getByText("Verified"),
      ).toBeInTheDocument(),
    );

    // Checked by Pittari after a real upload: met, not met, or it couldn't tell.
    cleanup();
    await backend.checkRequest(bo.id, [true, false, null]);
    renderAt(`/c/${ID}`);
    await screen.findByText("Bo Chen");
    const boRow = () => within(row("Bo Chen"));
    expect(boRow().getByText("Checked")).toBeInTheDocument();
    expect(
      boRow()
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual([
      "MetRuns on Linux",
      "Not metHas a changelog",
      "UnclearShips its docs",
    ]);
    expect(boRow().getByText(`pittari check ${bo.id}`)).toBeInTheDocument();
    expect(boRow().queryByText(/pittari upload/)).toBeNull();
    expect(boRow().queryByText("Upload to accept")).toBeNull();

    // Accept names the price and who gets the work, and asks first.
    const accept = "Accept $300 · share with Bo Chen";
    fireEvent.click(boRow().getByRole("button", { name: accept }));
    let dialog = screen.getByRole("dialog", {
      name: "Share this task with Bo Chen?",
    });
    expect(dialog.textContent).toContain(
      "If Bo Chen pays $300, Pittari sends them the sessions and code you uploaded for this task.",
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect((await backend.listCardRequests(ID))[1].status).toBe("checked");
    fireEvent.click(boRow().getByRole("button", { name: accept }));
    dialog = screen.getByRole("dialog", {
      name: "Share this task with Bo Chen?",
    });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Accept and share" }),
    );
    expect(await boRow().findByText("Accepted")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect((await backend.listCardRequests(ID))[1].status).toBe("accepted");
    // Answered, a request has nothing left to press or run.
    expect(boRow().queryByRole("button")).toBeNull();
    expect(boRow().queryByText(/only if you accept and they pay/)).toBeNull();
    expect(boRow().queryByText(/pittari/)).toBeNull();

    // What the server refuses is shown as it says it: here the request was declined elsewhere.
    await backend.declineRequest(kim.id);
    fireEvent.click(
      kimRow().getByRole("button", {
        name: "Accept $1,200 · share with Kim Lee",
      }),
    );
    dialog = screen.getByRole("dialog", {
      name: "Share this task with Kim Lee?",
    });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Accept and share" }),
    );
    expect(
      await within(dialog).findByText("You declined this request."),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    fireEvent.click(kimRow().getByRole("button", { name: "Decline" }));
    // Declining can't be undone, so it asks first.
    fireEvent.click(
      within(
        await screen.findByRole("dialog", { name: "Decline Kim Lee's offer?" }),
      ).getByRole("button", { name: "Decline" }),
    );
    expect(await kimRow().findByText("Declined")).toBeInTheDocument();
    expect(kimRow().queryByRole("button")).toBeNull();
    cleanup();

    // Anyone with the link sees the mark, and nothing of the requests.
    await backend.logout();
    renderAt(`/c/${ID}`);
    expect(
      within(await screen.findByRole("article")).getByText("Verified"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: /Requests/ })).toBeNull();
    expect(document.body.textContent).not.toMatch(/Kim Lee|Bo Chen|rq_/);
  });

  it("shows the owner a paid request, and why it can't be declined or deleted yet", async () => {
    const backend = new MockBackend();
    await seller(backend);
    const { id, token } = await ask(backend, ID);
    await backend.checkRequest(id);
    renderAt(`/c/${ID}`);
    const row = () => within(screen.getByText("Kim Lee").closest("li")!);
    await screen.findByText("Kim Lee");
    // Accepted and paid elsewhere since the page loaded.
    await backend.acceptRequest(id);
    await backend.startCheckout(token);
    fireEvent.click(row().getByRole("button", { name: "Decline" }));
    const declining = await screen.findByRole("dialog", {
      name: "Decline Kim Lee's offer?",
    });
    fireEvent.click(within(declining).getByRole("button", { name: "Decline" }));
    expect(
      await within(declining).findByText("This request is already paid."),
    ).toBeInTheDocument();
    cleanup();

    renderAt(`/c/${ID}`);
    await screen.findByText("Kim Lee");
    expect(row().getByText("Buyer paid")).toBeInTheDocument();
    expect(row().queryByRole("button")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    const dialog = screen.getByRole("dialog", {
      name: "Delete this task scorecard?",
    });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Delete task scorecard" }),
    );
    expect(
      await within(dialog).findByText(
        "A buyer paid for this task. Delete it once you've been paid.",
      ),
    ).toBeInTheDocument();
    cleanup();

    // Paid out by Pittari, the row says so.
    await backend.logout();
    await adminAccount(backend);
    await backend.markSalePaidOut(id);
    await backend.logout();
    await signInAsSam(backend);
    renderAt(`/c/${ID}`);
    await screen.findByText("Kim Lee");
    expect(row().getByText("Paid out")).toBeInTheDocument();
  });

  it("confirms an email from its link, once, and from Settings sends the link again", async () => {
    const backend = new MockBackend();
    await account(backend);
    expect((await backend.getCurrentUser())!.emailConfirmed).toBe(false);
    const first = backend.emailConfirmationPath()!;
    expect(first).toMatch(/^\/confirm-email\/eml_/);

    renderAt("/settings");
    const main = await screen.findByRole("main");
    expect(
      await within(main).findByText("Confirm your email"),
    ).toBeInTheDocument();
    fireEvent.click(within(main).getByRole("button", { name: "Send link" }));
    expect(await within(main).findByText("Link sent")).toBeInTheDocument();
    expect(
      within(main).queryByRole("button", { name: "Send link" }),
    ).toBeNull();
    // A new link replaces the old one. With no inbox in the demo, the page stands in for the email.
    const link = backend.emailConfirmationPath()!;
    expect(link).not.toBe(first);
    expect(
      within(main).getByRole("link", { name: "Demo: open the emailed link" }),
    ).toHaveAttribute("href", link);
    cleanup();

    renderAt(first);
    expect(
      await screen.findByRole("heading", {
        name: "Couldn't confirm your email",
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("This link expired. Send a new one from Settings."),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Settings" })).toHaveAttribute(
      "href",
      "/settings",
    );
    expect((await backend.getCurrentUser())!.emailConfirmed).toBe(false);
    cleanup();

    renderAt(link);
    expect(
      await screen.findByRole("heading", { name: "Email confirmed" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Pittari" })).toHaveAttribute(
      "href",
      "/",
    );
    expect((await backend.getCurrentUser())!.emailConfirmed).toBe(true);
    expect(backend.emailConfirmationPath()).toBeNull();
    cleanup();

    // Confirmed, Settings has nothing left to ask. Google accounts never see it.
    renderAt("/settings");
    await screen.findByText("sam@example.com");
    expect(screen.queryByText("Confirm your email")).toBeNull();
    cleanup();
    await backend.logout();
    await adminAccount(backend);
    expect((await backend.getCurrentUser())!.emailConfirmed).toBe(true);
    renderAt("/settings");
    await screen.findByText(DEMO_GOOGLE_EMAIL);
    expect(screen.queryByText("Confirm your email")).toBeNull();
  });

  it("takes a data deletion request in Settings, and keeps an account a buyer has paid for", async () => {
    const backend = new MockBackend();
    await seller(backend);
    const { id, token } = await ask(backend, ID);
    await backend.checkRequest(id);
    await backend.acceptRequest(id);
    await backend.startCheckout(token);
    renderAt("/settings");

    const ask30 = await screen.findByRole("button", {
      name: "Request data deletion",
    });
    // It sits below the danger zone, and asks first.
    const zone = screen.getByRole("region", { name: "Danger zone" });
    expect(
      zone.compareDocumentPosition(ask30) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    fireEvent.click(ask30);
    let dialog = screen.getByRole("dialog", { name: "Request data deletion?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect((await backend.getCurrentUser())!.deletionRequestedAt).toBeNull();
    fireEvent.click(
      screen.getByRole("button", { name: "Request data deletion" }),
    );
    dialog = screen.getByRole("dialog", { name: "Request data deletion?" });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Request deletion" }),
    );
    expect(
      await screen.findByText(
        /^Requested [A-Z][a-z]{2} \d{1,2} · within 30 days$/,
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Request data deletion" }),
    ).toBeNull();
    const asked = (await backend.getCurrentUser())!.deletionRequestedAt;
    expect(asked).not.toBeNull();
    // Asking twice keeps the first date.
    expect((await backend.requestDataDeletion()).deletionRequestedAt).toBe(
      asked,
    );
    // The page still says nothing of projects or uploads.
    expect(screen.getByRole("main").textContent).not.toMatch(
      /project|upload|listing|repo/i,
    );

    // The account can't go while a buyer's payment hasn't been passed on.
    fireEvent.click(
      within(zone).getByRole("button", { name: "Delete my account" }),
    );
    dialog = screen.getByRole("dialog", { name: "Delete your account?" });
    fireEvent.change(
      within(dialog).getByLabelText('Type "delete my account" to confirm'),
      { target: { value: "delete my account" } },
    );
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Delete my account" }),
    );
    expect(
      await within(dialog).findByText(
        "A buyer paid for one of your tasks. Delete your account once you've been paid.",
      ),
    ).toBeInTheDocument();
    expect(await backend.getCurrentUser()).not.toBeNull();
    cleanup();

    // Still asked for after a reload.
    renderAt("/settings");
    expect(
      await screen.findByText(/^Requested .+ · within 30 days$/),
    ).toBeInTheDocument();
  });

  it("gives the admin the sales to deliver and pay out, and the data to delete", async () => {
    const backend = new MockBackend();
    const sam = await seller(backend);
    const { id, token } = await ask(backend, ID);
    await backend.checkRequest(id);
    await backend.acceptRequest(id);
    await backend.startCheckout(token);
    await backend.requestDataDeletion();

    // To anyone but the admin the page doesn't exist. Signed out, it asks for an account.
    renderAt("/admin");
    expect(
      await screen.findByRole("heading", { name: "Page not found" }),
    ).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/Sales|Deletions|Kim Lee/);
    cleanup();
    await backend.logout();
    renderAt("/admin");
    expect(
      await screen.findByRole("heading", { name: "Create your account" }),
    ).toBeInTheDocument();
    cleanup();

    await adminAccount(backend);
    renderAt("/admin");
    const sales = await screen.findByRole("region", { name: /^Sales/ });
    expect(
      within(sales)
        .getAllByRole("columnheader")
        .map((th) => th.textContent),
    ).toEqual([
      "Task",
      "Buyer",
      "Seller",
      "Offer",
      "Upload",
      "Delivered",
      "Paid out",
    ]);
    const [, sale] = within(sales).getAllByRole("row");
    expect(
      within(sale).getByRole("link", { name: OFFLINE_SYNC.task.title }),
    ).toHaveAttribute("href", `/c/${ID}`);
    for (const shown of ["Kim Lee", "sam-rivera", "$1,200"])
      expect(within(sale).getByText(shown)).toBeInTheDocument();
    for (const email of ["kim@lab.example", "sam@example.com"])
      expect(within(sale).getByRole("link", { name: email })).toHaveAttribute(
        "href",
        `mailto:${email}`,
      );
    // The upload id is where the data is.
    const { uploadId } = (await backend.getAdminQueue())!.sales[0];
    expect(within(sale).getByText(uploadId!)).toBeInTheDocument();
    fireEvent.click(
      within(sale).getByRole("button", { name: "Copy upload ID" }),
    );
    await waitFor(() => expect(copied).toEqual([uploadId]));

    // Each step is a button until it is done, then its date.
    fireEvent.click(
      within(sale).getByRole("button", { name: "Mark delivered" }),
    );
    await waitFor(() =>
      expect(
        within(sale).queryByRole("button", { name: "Mark delivered" }),
      ).toBeNull(),
    );
    expect((await backend.getBuyerRequest(token))!.status).toBe("delivered");
    fireEvent.click(
      within(sale).getByRole("button", { name: "Mark paid out" }),
    );
    await waitFor(() =>
      expect(
        within(sale).queryByRole("button", { name: "Mark paid out" }),
      ).toBeNull(),
    );
    expect(
      [...sale.querySelectorAll("time")].map((time) => time.textContent),
    ).toEqual([
      expect.stringMatching(/^[A-Z][a-z]{2} \d{1,2}$/),
      expect.stringMatching(/^[A-Z][a-z]{2} \d{1,2}$/),
    ]);

    // Deleting someone's data asks first.
    const deletions = screen.getByRole("region", { name: /^Deletions/ });
    const [, asked] = within(deletions).getAllByRole("row");
    expect(within(asked).getByText("sam@example.com")).toBeInTheDocument();
    expect(
      within(asked)
        .getAllByRole("cell")
        .map((cell) => cell.textContent)
        .slice(1, 3),
    ).toEqual([expect.stringMatching(/^[A-Z][a-z]{2} \d{1,2}$/), "1"]);
    fireEvent.click(within(asked).getByRole("button", { name: "Delete data" }));
    let dialog = screen.getByRole("dialog", {
      name: "Delete this account's data?",
    });
    expect(dialog.textContent).toContain("sam@example.com");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect((await backend.getAdminQueue())!.deletions).toHaveLength(1);
    fireEvent.click(within(asked).getByRole("button", { name: "Delete data" }));
    dialog = screen.getByRole("dialog", {
      name: "Delete this account's data?",
    });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Delete data" }),
    );
    expect(
      await within(deletions).findByText("No deletion requests"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect((await backend.getAdminQueue())!.deletions).toEqual([]);
    // The mark stood for data Pittari no longer has, and the request is closed.
    expect((await backend.getPublicCard(ID)).card.verified).toBe(false);
    expect(
      (await backend.getPublicProfile(sam.profileId)).cards[0].verified,
    ).toBe(false);
    cleanup();

    // Delivered and paid out, the sale has left the queue.
    renderAt("/admin");
    expect(await screen.findByText("No sales waiting")).toBeInTheDocument();
    expect(screen.getByText("No deletion requests")).toBeInTheDocument();
    await backend.logout();
    await signInAsSam(backend);
    expect((await backend.getCurrentUser())!.deletionRequestedAt).toBeNull();
  });
});
