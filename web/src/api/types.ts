import type {
  DATA_TYPES,
  DATASET_SIZES,
  INDUSTRIES,
  LANGUAGES,
} from "../data/quoteRequest";

/**
 * The API contract. MockBackend (dev and tests) and AwsHttpBackend (production) both
 * implement PittariApi. A task definition and the calls that carry it follow
 * docs/TASK_DEFINITION.md. In code a task definition is still called a card.
 */

/** 3 to 20 lowercase letters, digits and hyphens, starting with a letter or digit. */
export const USERNAME_PATTERN = /^[a-z0-9][a-z0-9-]{2,19}$/;

export interface User {
  id: string;
  /** Names the public profile at /u/<profileId>. Never made from the name or email. */
  profileId: string;
  email: string;
  /**
   * Shown on the profile and on every task definition. No two accounts share one. Null
   * until chosen: an account made with Google, or from before usernames, picks one next.
   */
  username: string | null;
  createdAt: string;
  /** Agreed once per account. Null until then, and again when a document's version changes. */
  policiesAccepted: PolicyAcceptance | null;
  /** When they finished "how it works". Shown before the agreements. */
  tutorialCompletedAt: string | null;
  /** When they asked for a custom quote for data that isn't code. */
  quoteRequestedAt: string | null;
}

/** What someone with data that isn't code tells Pittari. The reply goes to their account email. */
export interface QuoteRequest {
  fullName: string;
  datasetSize: (typeof DATASET_SIZES)[number];
  /** At least one. */
  dataTypes: (typeof DATA_TYPES)[number][];
  /** At least one. */
  industries: (typeof INDUSTRIES)[number][];
  primaryLanguage: (typeof LANGUAGES)[number];
  /** Their own answer to whether they have permission to license the data. */
  canLicense: boolean;
}

/** A value estimate, always shown as a range and never a promise. Whole dollars. */
export interface EstimateRange {
  lowUsd: number;
  highUsd: number;
}

export const TASK_CATEGORIES = [
  "feature",
  "bug fix",
  "refactor",
  "infrastructure",
  "data",
  "research",
  "other",
] as const;

/**
 * A short public summary of one piece of work done with an AI coding agent, made by the
 * CLI on the person's computer. It holds no code and no session text.
 */
export interface TaskCard {
  schema: "pittari.task-definition/2";
  /** `tc_` plus 24 hex characters. */
  id: string;
  createdAt: string;
  task: {
    title: string;
    summary: string;
    category: (typeof TASK_CATEGORIES)[number];
    /** Up to 3, most lines first. */
    languages: string[];
    /** Null when it can't be told. */
    completed: boolean | null;
    /** What the finished work has to do. Up to 12, each 1 to 160 characters. May be empty. */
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
    /** YYYY-MM */
    month: string;
  };
  /**
   * Each 0 to 100, except `hours`: how long the work would take a person. `frontierScore` is the
   * headline. Their labels are in lib/scores.ts.
   */
  scores: {
    frontierScore: number;
    difficulty: number;
    specClarity: number;
    verifiability: number;
    completeness: number;
    hours: number;
  };
  /** The rubric the scores came from, and its yes/no answers by question. Never shown. */
  rubric: { version: string; answers: Record<string, boolean | null> };
  counts: { corrections: number; interruptions: number; missedBugs: number };
  estimate: EstimateRange;
  /** The kind of work buyers were looking for that this task matched, if any. It raised the estimate. */
  bounty?: { id: string; title: string };
  /** 64 hex characters: a SHA-256 of the session the card came from. Never shown. */
  fingerprint: string;
  /** False until a check on Pittari's side confirms the card. Shown as "Self-reported" or "Verified". */
  verified: boolean;
  reviewedBy: string;
  cliVersion: string;
  url: string;
}

/** A card on the signed-in person's own profile. */
export interface MyCard extends TaskCard {
  uploadedAt: string;
  requestCount: number;
}

/** What a buyer sends to a card's owner. */
export interface CardRequestInput {
  name: string;
  email: string;
  message: string;
}

export interface CardRequest extends CardRequestInput {
  id: string;
  createdAt: string;
}

/** The cards behind a link the CLI printed, while they wait for an account. */
export interface CardClaim {
  cards: TaskCard[];
}

export interface CardOwner {
  profileId: string;
  username: string;
}

/** One card as anyone with its link sees it. */
export interface PublicCard {
  card: TaskCard;
  owner: CardOwner;
}

/** A person's username and cards, as anyone with the link sees them. */
export interface PublicProfile extends CardOwner {
  cards: TaskCard[];
}

export interface PolicyAcceptance {
  usageAgreementVersion: string;
  privacyPolicyVersion: string;
  sellerLicensingVersion: string;
  acceptedAt: string;
}

export type BountySubmissionStatus = "in_review" | "accepted" | "rejected";

/** One of the person's own task definitions, put forward for a bounty. */
export interface BountySubmission {
  cardId: string;
  cardTitle: string;
  status: BountySubmissionStatus;
  submittedAt: string;
}

/**
 * A frontier task Pittari posts for anyone to take on. The person submits the task
 * definition for the work that answers it.
 */
export interface Bounty {
  id: string;
  /** The kind of work, e.g. "Chip design". */
  field: string;
  title: string;
  description: string;
  criteria: string[];
  rewardUsd: number;
  /** The signed-in person's submission to this bounty, if they made one. */
  submission: BountySubmission | null;
}

export interface DeletionReceipt {
  deletedAt: string;
  receiptId: string;
}

export interface PittariApi {
  getCurrentUser(): Promise<User | null>;
  register(input: {
    username: string;
    email: string;
    password: string;
  }): Promise<User>;
  /** Whether a new account could take this username right now. No sign-in needed. */
  checkUsername(username: string): Promise<{ available: boolean }>;
  /** Give the signed-in account its username. Only for an account that has none yet. */
  setUsername(username: string): Promise<User>;
  login(input: { email: string; password: string }): Promise<User>;
  logout(): Promise<void>;
  /** Where to send someone to sign in with Google. Google sends them back to /auth/google/callback. */
  getGoogleSignInUrl(): Promise<{ url: string }>;
  /** Finish the round trip from Google. Creates the account the first time. */
  completeGoogleSignIn(result: {
    code: string;
    state: string | null;
  }): Promise<User>;

  /**
   * The cards behind a claim link (`ccl_...`). Anyone with the link can look, until an account
   * takes them or 7 days pass. After that the link has expired, and this is null.
   * `cardsFragment` is the `#cards=` fragment of a `pittari continue --local-preview`
   * link; only the mock reads it.
   */
  getCardClaim(
    claimToken: string,
    cardsFragment?: string | null,
  ): Promise<CardClaim | null>;
  /** Give the claim's cards to the signed-in account, once. A card id it already has is replaced. */
  attachCardClaim(claimToken: string): Promise<TaskCard[]>;
  /** The signed-in account's cards, newest first. */
  listMyCards(): Promise<MyCard[]>;
  /** Delete one of the account's cards and its requests for good. */
  deleteCard(cardId: string): Promise<void>;
  /** The purchase requests sent for one of the account's cards. */
  listCardRequests(cardId: string): Promise<CardRequest[]>;

  /** No sign-in needed for these three. */
  getPublicCard(cardId: string): Promise<PublicCard>;
  getPublicProfile(profileId: string): Promise<PublicProfile>;
  sendCardRequest(cardId: string, input: CardRequestInput): Promise<void>;

  /** Both belong to the account and are done once, before the profile opens. */
  completeTutorial(): Promise<User>;
  acceptPolicies(input: Omit<PolicyAcceptance, "acceptedAt">): Promise<User>;
  /** Ask Pittari for a custom quote for data that isn't code. Once per account. */
  requestQuote(input: QuoteRequest): Promise<User>;

  /** Delete the signed-in account and everything in it for good, and sign out. */
  deleteAccount(): Promise<DeletionReceipt>;

  listBounties(): Promise<Bounty[]>;
  getBounty(bountyId: string): Promise<Bounty>;
  /** Put one of the caller's task definitions forward for this bounty. Replaces an earlier one still in review. */
  submitBountyCard(bountyId: string, cardId: string): Promise<Bounty>;
  withdrawBountySubmission(bountyId: string): Promise<Bounty>;
}
