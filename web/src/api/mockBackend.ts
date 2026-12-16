import { BOUNTIES } from "../data/bounties";
import { DEMO_CARDS } from "../data/demoCards";
import { readTaskCards, SCHEMA } from "./taskCard";
import { USERNAME_PATTERN } from "./types";
import type {
  Bounty,
  BountySubmission,
  CardClaim,
  CardRequest,
  CardRequestInput,
  DeletionReceipt,
  MyCard,
  PolicyAcceptance,
  PublicCard,
  PublicProfile,
  QuoteRequest,
  PittariApi,
  TaskCard,
  User,
} from "./types";

export const STATE_KEY = "pittari_mock_state_v3";
/** The same demo data under the name this app had until 2026-12-15. It carries over once. */
const RENAMED_STATE_KEY = "surrender_mock_state_v3";
/** Demo data from before task definitions. None of it carries over. */
const OLD_STATE_KEYS = ["surrender_mock_state_v2", "pittari_mock_state_v2"];

/** Whether saved demo data holds at least one account. Data without one is safe to replace. */
function hasAccounts(raw: string | null): boolean {
  if (raw === null) return false;
  try {
    return (
      Object.keys((JSON.parse(raw) as Partial<MockState>).users ?? {}).length >
      0
    );
  } catch {
    return false;
  }
}

const DEMO_GOOGLE_CODE = "demo";
export const DEMO_GOOGLE_EMAIL = "demo@example.com";

const CLAIM_TOKEN = /^ccl_[A-Za-z0-9_-]{6,64}$/;
/** How long a claim link waits for an account. The server uses the same 7 days. */
export const CLAIM_TTL_MS = 7 * 24 * 60 * 60 * 1000;
export const EXPIRED_LINK = "This link has expired.";

type MockClaim = {
  cards: TaskCard[];
  ownerId: string | null;
  /** When the CLI made the link. Missing on one saved before links expired, which counts as just made. */
  createdAt?: string;
};
/** Past its 7 days. A used link has expired too, but the account that used it may send its claim again. */
const ranOut = (claim: MockClaim) =>
  !!claim.createdAt && Date.now() - Date.parse(claim.createdAt) >= CLAIM_TTL_MS;

/** Wipes the demo data this browser holds: accounts, task definitions and claim links. */
export function resetMockState(): void {
  for (const key of [STATE_KEY, RENAMED_STATE_KEY])
    localStorage.removeItem(key);
  sessionStorage.removeItem("pittari_after_sign_in");
}

interface MockState {
  /** `password` is null for an account that signs in with Google. */
  users: Record<string, { user: User; password: string | null }>;
  currentUserId: string | null;
  /** Claim token -> the cards the CLI uploaded, and the account that took them. */
  claims: Record<string, MockClaim>;
  /** Card id -> a card on someone's profile. */
  cards: Record<
    string,
    { card: TaskCard; ownerId: string; uploadedAt: string }
  >;
  /** Card id -> the purchase requests sent for it. */
  requests: Record<string, CardRequest[]>;
  /** User id -> bounty id -> the card they submitted. */
  bountySubmissions: Record<string, Record<string, BountySubmission>>;
  /** User id -> what they told Pittari about their data. It stays in this browser. */
  quoteRequests: Record<string, QuoteRequest>;
}

const randomId = (prefix: string) =>
  `${prefix}_${Math.random().toString(36).slice(2, 10)}`;

/** Hex characters that are always the same for the same seed. */
function hexFrom(seed: string, length: number): string {
  let out = "";
  let hash = 2166136261;
  for (let round = 0; out.length < length; round++) {
    for (const char of `${seed}:${round}`) {
      hash ^= char.charCodeAt(0);
      hash = Math.imul(hash, 16777619);
    }
    out += (hash >>> 0).toString(16).padStart(8, "0");
  }
  return out.slice(0, length);
}

/** The demo cards under ids of their own, so two demo links never hold the same card. */
function demoCardsFor(claimToken: string): TaskCard[] {
  return DEMO_CARDS.map((card) => ({
    ...card,
    id: `tc_${hexFrom(claimToken + card.id, 24)}`,
    fingerprint: hexFrom(claimToken + card.fingerprint, 64),
  }));
}

const BAD_LINK = "This link doesn't work.";
const USERNAME_TAKEN = "That username is taken.";

/** Score names from before they were renamed, and what each is called now. */
const OLD_SCORES = {
  frontier: "frontierScore",
  oneShot: "firstTry",
  bugFree: "correctness",
  independence: "autonomy",
  recovery: "errorRecovery",
  scope: "size",
} as const;

/**
 * A task definition saved in this browser before the format changed, in today's format. Scores
 * from before the rubric are read as the closest new ones: how often the model fell short is its
 * difficulty, and the time the session took is its hours.
 */
function upgraded(card: TaskCard): TaskCard {
  if (card.schema === SCHEMA && "verifiability" in card.scores) return card;
  // What the CLI's rules give when no reviewer answered: nothing shows tests, and completion and a
  // commit count toward completeness.
  const ruled = {
    verifiability: 0,
    completeness: Math.round(
      (100 *
        ((card.task.completed ? 5 : 0) + (card.work.commits > 0 ? 1 : 0))) /
        8,
    ),
  };
  const { checks: _dropped, ...rest } = card as TaskCard & { checks?: unknown };
  if (card.schema === SCHEMA)
    return { ...rest, scores: { ...card.scores, ...ruled } };
  const sent = card.scores as unknown as Record<string, number>;
  const old = Object.fromEntries(
    Object.entries(OLD_SCORES).map(([was, now]) => [
      now,
      sent[now] ?? sent[was],
    ]),
  ) as Record<(typeof OLD_SCORES)[keyof typeof OLD_SCORES], number>;
  const fellShort = (old.firstTry + old.correctness + old.autonomy) / 3;
  return {
    ...rest,
    schema: SCHEMA,
    task: {
      ...card.task,
      acceptanceCriteria: card.task.acceptanceCriteria ?? [],
    },
    scores: {
      frontierScore: old.frontierScore,
      difficulty: Math.round(100 - fellShort),
      specClarity: old.autonomy,
      ...ruled,
      hours: Math.round((card.work.minutes / 60) * 10) / 10,
    },
    rubric: { version: "before-rubric", answers: {} },
  };
}

/** Demo data saved before usernames and before the format changed still opens. */
function upgradeState(state: MockState): MockState {
  for (const entry of Object.values(state.users)) {
    entry.user.username ??= null;
    delete (
      entry.user.policiesAccepted as { ownershipAttestation?: boolean } | null
    )?.ownershipAttestation;
  }
  for (const claim of Object.values(state.claims))
    claim.cards = claim.cards.map(upgraded);
  for (const stored of Object.values(state.cards))
    stored.card = upgraded(stored.card);
  return state;
}

/**
 * What public pages call an account. One with no username yet keeps the name it signed up
 * with, or the first part of its email if it never gave one: what the server does too.
 */
const shownAs = (user: User) =>
  user.username ?? (user as { name?: string }).name ?? user.email.split("@")[0];

/** The cards in a `#cards=` fragment: base64url of `{ "cards": [...] }`, without padding. */
function cardsFromFragment(encoded: string): TaskCard[] {
  try {
    const bytes = Uint8Array.from(
      atob(encoded.replace(/-/g, "+").replace(/_/g, "/")),
      (char) => char.charCodeAt(0),
    );
    return readTaskCards(JSON.parse(new TextDecoder().decode(bytes)));
  } catch {
    throw new Error(BAD_LINK);
  }
}

const newestFirst = <T extends { at: string; card: TaskCard }>(rows: T[]) =>
  rows.sort(
    (a, b) =>
      b.at.localeCompare(a.at) ||
      b.card.createdAt.localeCompare(a.card.createdAt),
  );

export class MockBackend implements PittariApi {
  private readonly previewUrl: string | null;

  /** `previewUrl` is where the dev server keeps what `pittari continue --local-preview` handed over. */
  constructor(previewUrl?: string) {
    this.previewUrl = previewUrl ?? null;
  }

  private loadState(): MockState {
    for (const key of OLD_STATE_KEYS) localStorage.removeItem(key);
    const renamed = localStorage.getItem(RENAMED_STATE_KEY);
    if (renamed !== null) {
      if (!hasAccounts(localStorage.getItem(STATE_KEY)))
        localStorage.setItem(STATE_KEY, renamed);
      localStorage.removeItem(RENAMED_STATE_KEY);
    }
    try {
      const raw = localStorage.getItem(STATE_KEY);
      if (raw) return upgradeState(JSON.parse(raw) as MockState);
    } catch {
      // fall through
    }
    return {
      users: {},
      currentUserId: null,
      claims: {},
      cards: {},
      requests: {},
      bountySubmissions: {},
      quoteRequests: {},
    };
  }

  private saveState(state: MockState): void {
    localStorage.setItem(STATE_KEY, JSON.stringify(state));
  }

  /** The signed-in account's own record, to change in place. */
  private me(state: MockState): User {
    const found = state.currentUserId && state.users[state.currentUserId];
    if (!found) throw new Error("Sign in first.");
    return found.user;
  }

  private newUser(username: string | null, email: string): User {
    return {
      id: randomId("usr"),
      profileId: randomId("p"),
      username,
      email,
      createdAt: new Date().toISOString(),
      policiesAccepted: null,
      tutorialCompletedAt: null,
      quoteRequestedAt: null,
    };
  }

  async getCurrentUser(): Promise<User | null> {
    const state = this.loadState();
    if (!state.currentUserId) return null;
    return state.users[state.currentUserId]?.user ?? null;
  }

  /** The username as it is kept, once it follows the rules and nobody else has it. */
  private freeUsername(state: MockState, typed: string): string {
    const username = typed.trim().toLowerCase();
    if (!USERNAME_PATTERN.test(username))
      throw new Error(
        "Use 3 to 20 lowercase letters, numbers or hyphens for your username.",
      );
    if (Object.values(state.users).some((u) => u.user.username === username))
      throw new Error(USERNAME_TAKEN);
    return username;
  }

  async checkUsername(username: string): Promise<{ available: boolean }> {
    try {
      this.freeUsername(this.loadState(), username);
      return { available: true };
    } catch {
      return { available: false };
    }
  }

  async setUsername(username: string): Promise<User> {
    const state = this.loadState();
    const user = this.me(state);
    if (user.username) throw new Error("This account already has a username.");
    user.username = this.freeUsername(state, username);
    this.saveState(state);
    return user;
  }

  async register(input: {
    username: string;
    email: string;
    password: string;
  }): Promise<User> {
    const state = this.loadState();
    const normalized = input.email.trim().toLowerCase();
    const username = this.freeUsername(state, input.username);
    const existing = Object.values(state.users).find(
      (u) => u.user.email === normalized,
    );
    if (existing) {
      throw new Error("Try signing in with this email.");
    }
    const user = this.newUser(username, normalized);
    state.users[user.id] = { user, password: input.password };
    state.currentUserId = user.id;
    this.saveState(state);
    return user;
  }

  async login(input: { email: string; password: string }): Promise<User> {
    const state = this.loadState();
    const normalized = input.email.trim().toLowerCase();
    const match = Object.values(state.users).find(
      (u) => u.user.email === normalized,
    );
    if (
      !match ||
      match.password === null ||
      match.password !== input.password
    ) {
      throw new Error("Check your email and password, then try again.");
    }
    state.currentUserId = match.user.id;
    this.saveState(state);
    return match.user;
  }

  async logout(): Promise<void> {
    const state = this.loadState();
    state.currentUserId = null;
    this.saveState(state);
  }

  /** The demo has no Google to visit, so it comes straight back as a made-up Google account. */
  async getGoogleSignInUrl(): Promise<{ url: string }> {
    return { url: `/auth/google/callback?code=${DEMO_GOOGLE_CODE}` };
  }

  async completeGoogleSignIn(result: {
    code: string;
    state: string | null;
  }): Promise<User> {
    if (result.code !== DEMO_GOOGLE_CODE)
      throw new Error("Google didn't finish signing you in.");
    const state = this.loadState();
    let match = Object.values(state.users).find(
      (u) => u.user.email === DEMO_GOOGLE_EMAIL,
    );
    if (!match) {
      // Google gives no username. The account picks one next.
      const user = this.newUser(null, DEMO_GOOGLE_EMAIL);
      // No password: this account can only be reached through Google.
      match = state.users[user.id] = { user, password: null };
    }
    state.currentUserId = match.user.id;
    this.saveState(state);
    return match.user;
  }

  /**
   * What the CLI does with `POST /v1/cards`: leaves 1 to 20 cards unclaimed and gets a link
   * to claim them with. Not part of PittariApi, because the web app never uploads a card.
   */
  async uploadCards(body: unknown): Promise<{
    claimToken: string;
    claimUrl: string;
    cardIds: string[];
  }> {
    const cards = readTaskCards(body);
    const state = this.loadState();
    const claimToken = randomId("ccl");
    state.claims[claimToken] = {
      cards,
      ownerId: null,
      createdAt: new Date().toISOString(),
    };
    this.saveState(state);
    return {
      claimToken,
      claimUrl: `${window.location.origin}/claim/${claimToken}`,
      cardIds: cards.map((card) => card.id),
    };
  }

  /** The cards the CLI left with the dev server for this claim, or null when it left none. */
  private async handedOver(claimToken: string): Promise<TaskCard[] | null> {
    if (!this.previewUrl) return null;
    let body: unknown;
    try {
      const res = await fetch(
        `${this.previewUrl}/${encodeURIComponent(claimToken)}`,
      );
      if (!res.ok) return null;
      body = await res.json();
    } catch {
      return null;
    }
    // Cards that break the rules are refused, not swapped for the demo's.
    try {
      return readTaskCards(body);
    } catch {
      throw new Error(BAD_LINK);
    }
  }

  async getCardClaim(
    claimToken: string,
    cardsFragment?: string | null,
  ): Promise<CardClaim | null> {
    // A link works once, and for 7 days at most.
    const view = (claim: MockClaim) =>
      claim.ownerId !== null || ranOut(claim) ? null : { cards: claim.cards };
    const known = this.loadState().claims[claimToken];
    if (known) return view(known);
    if (!CLAIM_TOKEN.test(claimToken)) throw new Error(BAD_LINK);

    // `pittari continue --local-preview` leaves its cards with the dev server, or puts
    // them in the link when no dev server took them. A link nobody uploaded gets the
    // demo cards, so the whole flow can be tried with no CLI.
    const cards = cardsFragment
      ? cardsFromFragment(cardsFragment)
      : ((await this.handedOver(claimToken)) ?? demoCardsFor(claimToken));
    // Read again: something else may have been saved while the dev server answered.
    const state = this.loadState();
    const claim = (state.claims[claimToken] ??= {
      cards,
      ownerId: null,
      createdAt: new Date().toISOString(),
    });
    this.saveState(state);
    return view(claim);
  }

  async attachCardClaim(claimToken: string): Promise<TaskCard[]> {
    const state = this.loadState();
    const userId = this.me(state).id;
    const claim = state.claims[claimToken];
    if (!claim) throw new Error(BAD_LINK);
    const taken = (ownerId: string | null | undefined) =>
      !!ownerId && ownerId !== userId;
    if (taken(claim.ownerId) || ranOut(claim)) throw new Error(EXPIRED_LINK);
    // The same account sending this again changes nothing, so a card deleted since doesn't come back.
    if (claim.ownerId)
      return claim.cards.filter(
        (card) => state.cards[card.id]?.ownerId === userId,
      );
    if (claim.cards.some((card) => taken(state.cards[card.id]?.ownerId)))
      throw new Error("These task definitions are already on another profile.");

    claim.ownerId = userId;
    const uploadedAt = new Date().toISOString();
    // A card this account already has is replaced, and keeps its requests.
    for (const card of claim.cards)
      state.cards[card.id] = { card, ownerId: userId, uploadedAt };
    this.saveState(state);
    return claim.cards;
  }

  private cardsOf(state: MockState, userId: string): TaskCard[] {
    return newestFirst(
      Object.values(state.cards)
        .filter((stored) => stored.ownerId === userId)
        .map(({ card, uploadedAt }) => ({ card, at: uploadedAt })),
    ).map(({ card }) => card);
  }

  async listMyCards(): Promise<MyCard[]> {
    const state = this.loadState();
    return this.cardsOf(state, this.me(state).id).map((card) => ({
      ...card,
      uploadedAt: state.cards[card.id].uploadedAt,
      requestCount: state.requests[card.id]?.length ?? 0,
    }));
  }

  /** A card the signed-in account owns. Anyone else gets "not found". */
  private owned(state: MockState, cardId: string): TaskCard {
    const stored = state.cards[cardId];
    if (!stored || stored.ownerId !== this.me(state).id)
      throw new Error("Task definition not found.");
    return stored.card;
  }

  private dropCard(state: MockState, cardId: string): void {
    const ownerId = state.cards[cardId].ownerId;
    delete state.cards[cardId];
    delete state.requests[cardId];
    const submissions = state.bountySubmissions[ownerId] ?? {};
    for (const [bountyId, submission] of Object.entries(submissions))
      if (submission.cardId === cardId) delete submissions[bountyId];
  }

  async deleteCard(cardId: string): Promise<void> {
    const state = this.loadState();
    this.owned(state, cardId);
    this.dropCard(state, cardId);
    this.saveState(state);
  }

  async listCardRequests(cardId: string): Promise<CardRequest[]> {
    const state = this.loadState();
    this.owned(state, cardId);
    return [...(state.requests[cardId] ?? [])].reverse();
  }

  async getPublicCard(cardId: string): Promise<PublicCard> {
    const state = this.loadState();
    const stored = state.cards[cardId];
    const owner = stored && state.users[stored.ownerId]?.user;
    if (!owner) throw new Error("Task definition not found.");
    return {
      card: stored.card,
      owner: { profileId: owner.profileId, username: shownAs(owner) },
    };
  }

  async getPublicProfile(profileId: string): Promise<PublicProfile> {
    const state = this.loadState();
    const owner = Object.values(state.users).find(
      (u) => u.user.profileId === profileId,
    )?.user;
    if (!owner) throw new Error("Profile not found.");
    return {
      profileId: owner.profileId,
      username: shownAs(owner),
      cards: this.cardsOf(state, owner.id),
    };
  }

  async sendCardRequest(
    cardId: string,
    input: CardRequestInput,
  ): Promise<void> {
    const state = this.loadState();
    if (!state.cards[cardId]) throw new Error("Task definition not found.");
    const name = input.name.trim();
    const email = input.email.trim();
    const message = input.message.trim();
    if (!name || !message || !/^\S+@\S+\.\S+$/.test(email))
      throw new Error("Enter your name, email and a message.");
    (state.requests[cardId] ??= []).push({
      id: randomId("req"),
      name,
      email,
      message,
      createdAt: new Date().toISOString(),
    });
    this.saveState(state);
  }

  async completeTutorial(): Promise<User> {
    const state = this.loadState();
    const user = this.me(state);
    user.tutorialCompletedAt ??= new Date().toISOString();
    this.saveState(state);
    return user;
  }

  async requestQuote(input: QuoteRequest): Promise<User> {
    const state = this.loadState();
    const user = this.me(state);
    if (
      !input.fullName.trim() ||
      !input.dataTypes.length ||
      !input.industries.length
    )
      throw new Error("Answer every question.");
    if (!user.quoteRequestedAt) {
      state.quoteRequests[user.id] = input;
      user.quoteRequestedAt = new Date().toISOString();
      this.saveState(state);
    }
    return user;
  }

  async acceptPolicies(
    input: Omit<PolicyAcceptance, "acceptedAt">,
  ): Promise<User> {
    const state = this.loadState();
    const user = this.me(state);
    user.policiesAccepted = { ...input, acceptedAt: new Date().toISOString() };
    this.saveState(state);
    return user;
  }

  async deleteAccount(): Promise<DeletionReceipt> {
    const state = this.loadState();
    const userId = this.me(state).id;
    for (const [cardId, stored] of Object.entries(state.cards))
      if (stored.ownerId === userId) this.dropCard(state, cardId);
    for (const [token, claim] of Object.entries(state.claims))
      if (claim.ownerId === userId) delete state.claims[token];
    delete state.bountySubmissions[userId];
    delete state.quoteRequests[userId];
    delete state.users[userId];
    state.currentUserId = null;
    this.saveState(state);
    return {
      deletedAt: new Date().toISOString(),
      receiptId: randomId("del"),
    };
  }

  /** The bounty as the signed-in person sees it: with their submission, if they made one. */
  private bountyFor(state: MockState, spec: (typeof BOUNTIES)[number]): Bounty {
    const mine = state.currentUserId
      ? state.bountySubmissions[state.currentUserId]?.[spec.id]
      : undefined;
    return { ...spec, submission: mine ?? null };
  }

  private bountySpec(bountyId: string): (typeof BOUNTIES)[number] {
    const spec = BOUNTIES.find((b) => b.id === bountyId);
    if (!spec) throw new Error("Bounty not found.");
    return spec;
  }

  async listBounties(): Promise<Bounty[]> {
    const state = this.loadState();
    return BOUNTIES.map((spec) => this.bountyFor(state, spec));
  }

  async getBounty(bountyId: string): Promise<Bounty> {
    return this.bountyFor(this.loadState(), this.bountySpec(bountyId));
  }

  async submitBountyCard(bountyId: string, cardId: string): Promise<Bounty> {
    const spec = this.bountySpec(bountyId);
    const state = this.loadState();
    const userId = state.currentUserId;
    if (!userId) throw new Error("Sign in to submit a task definition.");
    // Only a card on the person's own profile can be submitted.
    const stored = state.cards[cardId];
    if (!stored || stored.ownerId !== userId)
      throw new Error("Choose one of your task definitions.");
    const current = this.bountyFor(state, spec).submission;
    if (current && current.status !== "in_review")
      throw new Error("This submission has already been reviewed.");

    (state.bountySubmissions[userId] ??= {})[spec.id] = {
      cardId,
      cardTitle: stored.card.task.title,
      status: "in_review",
      submittedAt: new Date().toISOString(),
    };
    this.saveState(state);
    return this.bountyFor(state, spec);
  }

  async withdrawBountySubmission(bountyId: string): Promise<Bounty> {
    const spec = this.bountySpec(bountyId);
    const state = this.loadState();
    const mine = state.currentUserId
      ? state.bountySubmissions[state.currentUserId]
      : undefined;
    if (mine?.[spec.id] && mine[spec.id].status !== "in_review")
      throw new Error("This submission has already been reviewed.");
    if (mine) delete mine[spec.id];
    this.saveState(state);
    return this.bountyFor(state, spec);
  }
}
