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
  /** Whether they opened the link sent to their address. Always true for a Google sign-in. */
  emailConfirmed: boolean;
  /** Set while a request to delete the sessions and code they sent is open. */
  deletionRequestedAt: string | null;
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

/** The most a buyer's request can hold. The server refuses more. */
export const REQUEST_LIMITS = {
  nameLength: 100,
  criteria: 12,
  criterionLength: 160,
  offerUsd: 100_000,
  messageLength: 1000,
} as const;

/** What a buyer sends to ask for the sessions and code behind a card. */
export interface CardRequestInput {
  name: string;
  email: string;
  /** What they need the work to meet: 1 to 12 lines, each 1 to 160 characters. */
  criteria: string[];
  /** Whole dollars, 1 to 100,000. */
  offerUsd: number;
  /** Up to 1,000 characters. */
  message?: string;
}

/** One line of a request, and what Pittari's check found. Null: not checked, or it couldn't tell. */
export interface RequestCriterion {
  text: string;
  met: boolean | null;
}

/** A request as the buyer sees it, on the page their emailed link opens. */
export interface BuyerRequest {
  title: string;
  /** Null once the task definition is gone. */
  cardId: string | null;
  /** The seller's public name. */
  seller: string;
  message: string;
  /** `met` is always null until the seller accepts. */
  criteria: RequestCriterion[];
  offerUsd: number;
  status:
    "unconfirmed" | "open" | "accepted" | "declined" | "paid" | "delivered";
  /** False until the seller accepts. */
  verified: boolean;
  /** Accepted, not paid, and payment is set up. */
  canPay: boolean;
  createdAt: string;
}

/** A request as the card's owner sees it. */
export interface SellerRequest {
  /** `rq_...`: what `pittari check` and `pittari upload --request` take. `req_...` for an old message. */
  id: string;
  /** Null for an old message. */
  cardId: string | null;
  buyer: { name: string; email: string };
  message: string;
  criteria: RequestCriterion[];
  /** Null for a message from before requests had an offer. It can't be accepted. */
  offerUsd: number | null;
  status:
    | "open"
    | "checked"
    | "accepted"
    | "declined"
    | "paid"
    | "delivered"
    | "paid_out";
  createdAt: string;
  checkedAt: string | null;
  acceptedAt: string | null;
  declinedAt: string | null;
  paidAt: string | null;
  paidOutAt: string | null;
}

/** A paid request the founder still has to deliver or pay out. */
export interface AdminSale {
  id: string;
  cardId: string;
  title: string;
  offerUsd: number;
  buyer: { name: string; email: string };
  seller: { email: string; name: string } | null;
  /** Where the data is: uploads/<uploadId>/bundle.tar.zst in the bucket. */
  uploadId: string | null;
  paidAt: string;
  deliveredAt: string | null;
  paidOutAt: string | null;
}

/** An account that asked for the sessions and code it sent to be deleted. */
export interface AdminDeletion {
  userId: string;
  email: string;
  requestedAt: string;
  uploads: number;
}

export interface AdminQueue {
  /** Oldest payment first. */
  sales: AdminSale[];
  deletions: AdminDeletion[];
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
  /** Delete one of the account's cards and its requests for good. Refused while a buyer has paid for it and the account hasn't been paid. */
  deleteCard(cardId: string): Promise<void>;
  /** The confirmed requests for one of the account's cards, oldest first. */
  listCardRequests(cardId: string): Promise<SellerRequest[]>;
  /**
   * The owner's approval to share the task with this buyer once they have paid. Refused until
   * Pittari has checked an upload of the task.
   */
  acceptRequest(requestId: string): Promise<SellerRequest>;
  declineRequest(requestId: string): Promise<SellerRequest>;

  /** No sign-in needed for these. */
  getPublicCard(cardId: string): Promise<PublicCard>;
  getPublicProfile(profileId: string): Promise<PublicProfile>;
  /** The buyer then gets an email with the link to their request (`/r/rqt_...`). */
  sendCardRequest(cardId: string, input: CardRequestInput): Promise<void>;
  /** The request behind a buyer's link. Null when there is none, or nobody confirmed it in 48 hours. */
  getBuyerRequest(token: string): Promise<BuyerRequest | null>;
  /** Opening the link confirms the request. Safe to call every time the page opens. */
  confirmBuyerRequest(token: string): Promise<BuyerRequest | null>;
  /** Where to send the buyer to pay for an accepted request. */
  startCheckout(token: string): Promise<{ url: string }>;
  /** Finish the round trip from the "confirm your email" link (`eml_...`). */
  confirmEmail(token: string): Promise<void>;

  /**
   * Sign the CLI that printed this link (`cli_...`) in to the signed-in account. Gives back what
   * the account is shown as. Null when the link doesn't work: nobody made it, it is more than
   * 10 minutes old, or another account used it.
   */
  approveCliSignIn(code: string): Promise<{ name: string } | null>;

  /** Send the signed-in account its "confirm your email" link again. */
  sendEmailConfirmation(): Promise<User>;
  /** Ask Pittari to delete the sessions and code the account sent. Asking twice keeps the first date. */
  requestDataDeletion(): Promise<User>;

  /** Both belong to the account and are done once, before the profile opens. */
  completeTutorial(): Promise<User>;
  acceptPolicies(input: Omit<PolicyAcceptance, "acceptedAt">): Promise<User>;
  /** Ask Pittari for a custom quote for data that isn't code. Once per account. */
  requestQuote(input: QuoteRequest): Promise<User>;

  /**
   * Delete the signed-in account and everything in it for good, and sign out. Refused while a
   * buyer has paid for one of its tasks and the account hasn't been paid.
   */
  deleteAccount(): Promise<DeletionReceipt>;

  listBounties(): Promise<Bounty[]>;
  getBounty(bountyId: string): Promise<Bounty>;
  /** Put one of the caller's task definitions forward for this bounty. Replaces an earlier one still in review. */
  submitBountyCard(bountyId: string, cardId: string): Promise<Bounty>;
  withdrawBountySubmission(bountyId: string): Promise<Bounty>;

  /** What the founder does by hand. Null for everyone else: to them the page doesn't exist. */
  getAdminQueue(): Promise<AdminQueue | null>;
  markSaleDelivered(requestId: string): Promise<AdminSale>;
  markSalePaidOut(requestId: string): Promise<AdminSale>;
  /** Delete every upload the account holds, and close its deletion request. */
  finishDataDeletion(userId: string): Promise<void>;
}
