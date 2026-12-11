import type {
  DATA_TYPES,
  DATASET_SIZES,
  INDUSTRIES,
  LANGUAGES,
} from "../data/quoteRequest";

/**
 * The seller-side API contract. MockBackend (dev and tests) and AwsHttpBackend
 * (production) both implement SurrenderApi.
 *
 * There is no buyer-facing API here. Buyers never reach a seller through
 * surrender.AI's API: surrender.AI shows samples and sells tasks itself.
 */

export type ListingStatus =
  "unclaimed" | "pending_repos" | "processing" | "ready" | "deleted";

export type TaskDifficulty = "medium" | "hard" | "frontier";

export interface User {
  id: string;
  email: string;
  name: string;
  createdAt: string;
  /**
   * Agreed once per account, before anything is uploaded. Null until then, and
   * again when a document's version changes.
   */
  policiesAccepted: PolicyAcceptance | null;
  /** When the seller finished or skipped "how it works". Shown before the agreements. */
  tutorialCompletedAt: string | null;
  /** When they asked for a custom quote for data that isn't code. */
  quoteRequestedAt: string | null;
}

/** What someone with data that isn't code tells surrender.AI. The reply goes to their account email. */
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

/** One repo or folder the uploaded sessions ran in. A folder may have no repo attached. */
export interface Project {
  /** The same in every upload that holds this project. */
  id: string;
  name: string;
  /** The attached repo, e.g. "github.com/owner/name". Null when there is none. */
  remote: string | null;
  /** False with no repo, or a repo on another host: those cannot be connected. */
  onGitHub: boolean;
  sessionCount: number;
  tokenCount: number;
  /** True once the seller has selected its repo in the surrender.AI GitHub App. */
  connected: boolean;
}

/**
 * What something may earn, always as a range. The low end is deliberately conservative,
 * and nothing that went into either end is sent to the browser.
 */
export interface EstimateRange {
  lowUsd: number;
  highUsd: number;
}

/** One GitHub account with the surrender.AI GitHub App installed. */
export interface GitHubConnection {
  installationId: string;
  accountLogin: string;
}

/** One file a task's solution changed. */
export interface FileChange {
  path: string;
  linesAdded: number;
  linesRemoved: number;
}

export interface ExtractedTask {
  id: string;
  repoAlias: string;
  /** The project it was built from. Deleting the project deletes the task. */
  projectId: string;
  title: string;
  difficulty: TaskDifficulty;
  /** Every language the solution touched, most lines first. */
  languages: string[];
  sourceAgent: string;
  humanGuidanceTurns: number;
  problemStatement: string;
  /** What the seller's steering added: shown as "Your contributions". */
  humanGuidanceRubric: string[];
  /** Every file changed to complete the task. */
  filesChanged: FileChange[];
  tokenCount: number;
  /** What this task may sell for. */
  estimate: EstimateRange;
  /**
   * Off until the seller turns it on, task by task. While on, surrender.AI can show buyers
   * this task's redacted sample and license the redacted task.
   */
  listed: boolean;
}

export interface RedactionDiffItem {
  category: "secret" | "email" | "identifier" | "path" | "repo_name";
  beforePreview: string;
  afterPreview: string;
}

/** A redacted excerpt of one task, as surrender.AI would show it to a buyer. */
export interface BuyerSample {
  id: string;
  taskId: string;
  title: string;
  difficulty: TaskDifficulty;
  language: string;
  anonymizedRepoAlias: string;
  partialTrajectoryExcerpt: Array<{
    role: "user" | "assistant" | "tool" | "human_correction";
    excerpt: string;
  }>;
  redactionsApplied: RedactionDiffItem[];
}

export interface PolicyAcceptance {
  usageAgreementVersion: string;
  privacyPolicyVersion: string;
  sellerLicensingVersion: string;
  ownershipAttestation: boolean;
  acceptedAt: string;
}

export interface ProcessingStage {
  key: string;
  label: string;
  status: "completed" | "running" | "queued";
}

export interface Listing {
  id: string;
  claimToken: string;
  ownerId: string | null;
  status: ListingStatus;
  createdAt: string;
  sessionCount: number;
  agents: string[];
  projects: Project[];
  /** One for each GitHub account connected so far. Connecting another adds to these. */
  github: GitHubConnection[];
  /** Tokens in the sessions of connected projects, or of every project on GitHub before one is connected. */
  tokenCount: number;
  /**
   * What the seller may earn, after surrender.AI's cut: the initial quote until tasks are built, then
   * based on the tasks. Pay follows tasks, so no tasks means 0. Projects have no price.
   */
  estimate: EstimateRange;
  processingStages: ProcessingStage[];
  processingEtaText: string;
  tasks: ExtractedTask[];
  buyerSamples: BuyerSample[];
}

export type BountySubmissionStatus = "in_review" | "accepted" | "rejected";

/** One of the seller's own tasks, put forward as their solution to a bounty. */
export interface BountySubmission {
  taskId: string;
  listingId: string;
  taskTitle: string;
  status: BountySubmissionStatus;
  submittedAt: string;
}

/**
 * A frontier task surrender.AI posts for anyone to solve. The work reaches surrender.AI like any
 * other task: sessions uploaded with the CLI, and repos connected. The seller then
 * submits the task that solves the bounty. It is accepted, and paid, only when it
 * meets every item in `criteria`.
 */
export interface Bounty {
  id: string;
  /** The kind of work, e.g. "Chip design". */
  field: string;
  title: string;
  description: string;
  criteria: string[];
  /** Paid once the solution is verified. */
  rewardUsd: number;
  /** The signed-in seller's submission to this bounty, if they made one. */
  submission: BountySubmission | null;
}

/** What GitHub sends back to /github/callback after the seller installs or changes the app. */
export interface GitHubInstallResult {
  /** Null when the seller went to GitHub to find accounts that already have the app. */
  installationId: string | null;
  /** "install", "update" or "request" (an org owner still has to approve). */
  setupAction: string | null;
  /** Issued by getGitHubInstallUrl. Missing when the seller changed repos from GitHub's own settings. */
  state: string | null;
  /** OAuth code, used by the server to check the installation belongs to this GitHub user. */
  code: string | null;
}

export interface DeletionReceipt {
  deletedAt: string;
  receiptId: string;
}

export interface SurrenderApi {
  getCurrentUser(): Promise<User | null>;
  register(input: {
    name: string;
    email: string;
    password: string;
  }): Promise<User>;
  login(input: { email: string; password: string }): Promise<User>;
  logout(): Promise<void>;
  /** Where to send someone to sign in with Google. Google sends them back to /auth/google/callback. */
  getGoogleSignInUrl(): Promise<{ url: string }>;
  /** Finish the round trip from Google. Creates the account the first time. */
  completeGoogleSignIn(result: {
    code: string;
    state: string | null;
  }): Promise<User>;

  /** `bundleSummary` is the `#bundle=` fragment from `surrender upload --local-preview`; only the mock reads it. */
  getClaimListing(
    claimToken: string,
    bundleSummary?: string | null,
  ): Promise<Listing>;
  attachClaimToCurrentUser(claimToken: string): Promise<Listing>;
  getListing(listingId: string): Promise<Listing>;
  listMyListings(): Promise<Listing[]>;

  /** Both belong to the account and come before the first upload. */
  completeTutorial(): Promise<User>;
  acceptPolicies(input: Omit<PolicyAcceptance, "acceptedAt">): Promise<User>;
  /** Ask surrender.AI for a custom quote for data that isn't code. Once per account. */
  requestQuote(input: QuoteRequest): Promise<User>;

  /**
   * Where to send the seller to choose repos: the surrender.AI GitHub App's install page,
   * where GitHub offers "Only select repositories". The first time, GitHub only confirms who
   * they are, which connects every account of theirs that already has the app. After that,
   * loading a listing is enough to find them.
   */
  getGitHubInstallUrl(listingId: string): Promise<{ url: string }>;
  /**
   * Finish the round trip from GitHub and mark the selected repos as connected. Repos from
   * other GitHub accounts stay connected.
   */
  completeGitHubInstall(result: GitHubInstallResult): Promise<Listing>;

  startProcessing(listingId: string): Promise<Listing>;
  /** Mock only: finish processing now. The real API ignores it. */
  simulateProcessingComplete(listingId: string): Promise<Listing>;

  /** List one task for buyers, or take it off. */
  setTaskListed(
    listingId: string,
    taskId: string,
    listed: boolean,
  ): Promise<Listing>;

  /**
   * Delete one project for good, from every upload that holds it: its sessions, surrender.AI's
   * copy of its repo, its tasks and their bounty submissions.
   */
  deleteProject(projectId: string): Promise<DeletionReceipt>;
  /** Delete the signed-in account and everything in it for good, and sign out. */
  deleteAccount(): Promise<DeletionReceipt>;

  listBounties(): Promise<Bounty[]>;
  getBounty(bountyId: string): Promise<Bounty>;
  /** Put one of the caller's built tasks forward for this bounty. Replaces an earlier one still in review. */
  submitBountyTask(bountyId: string, taskId: string): Promise<Bounty>;
  withdrawBountySubmission(bountyId: string): Promise<Bounty>;
}
