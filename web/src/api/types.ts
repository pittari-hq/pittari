/**
 * Shared TypeScript domain & API contract for Pittari.
 * Both MockBackend (local/demo) and AwsHttpBackend (API Gateway + Cognito + S3)
 * implement the exact same PittariApi interface.
 */

export type ListingStatus =
  | "unclaimed"
  | "pending_policies"
  | "pending_tutorial"
  | "pending_repos"
  | "processing"
  | "ready"
  | "deleted";

export type RepoAccessMethod = "github_oauth" | "cli_bundle";
export type RepoAccessStatus = "pending" | "approved_awaiting_push" | "connected" | "excluded";
export type TaskDifficulty = "medium" | "hard" | "frontier";

export interface User {
  id: string;
  email: string;
  name: string;
  createdAt: string;
}

export interface RedactionSummary {
  secretsRedacted: number;
  emailsRedacted: number;
  pathsScrubbed: number;
}

export interface ValuationBreakdown {
  qualifyingSessions: number;
  estimatedTasksMin: number;
  estimatedTasksMax: number;
  grossMinUsd: number;
  grossMaxUsd: number;
  sellerNetMinUsd: number;
  sellerNetMaxUsd: number;
  sellerSharePct: number;
  pittariFeePct: number;
  factors: Array<{
    label: string;
    detail: string;
    multiplier: string;
  }>;
}

export interface RepoRecord {
  repoFingerprint: string;
  displayName: string;
  normalizedRemote: string | null;
  primaryLanguage: string;
  languages: Record<string, number>;
  totalCommits: number;
  sessionCount: number;
  turnCount: number;
  correctionTurnCount: number;
  verifiedTestSessions: number;
  agentsUsed: string[];
  hasDockerfile: boolean;
  hasLockfile: boolean;
  workRepoWarning: boolean;
  workRepoReason: string | null;
  estimatedValueMinUsd: number;
  estimatedValueMaxUsd: number;
  accessStatus: RepoAccessStatus;
  accessMethod?: RepoAccessMethod;
  connectedAt?: string;
}

export interface ExtractedTask {
  id: string;
  repoAlias: string;
  originalRepoName: string;
  title: string;
  difficulty: TaskDifficulty;
  primaryLanguage: string;
  sourceAgent: string;
  baseCommitShort: string;
  commitsInTask: number;
  humanGuidanceTurns: number;
  problemStatement: string;
  humanGuidanceRubric: string[];
  verifierCommands: string[];
  filesTouched: number;
  linesAdded: number;
  linesRemoved: number;
  estimatedTaskValueUsd: number;
}

export interface RedactionDiffItem {
  category: "secret" | "email" | "identifier" | "path" | "repo_name";
  beforePreview: string;
  afterPreview: string;
}

export interface BuyerSample {
  id: string;
  taskId: string;
  title: string;
  difficulty: TaskDifficulty;
  language: string;
  anonymizedRepoAlias: string;
  partialPromptExcerpt: string;
  partialTrajectoryExcerpt: Array<{
    role: "user" | "assistant" | "tool" | "human_correction";
    label: string;
    excerpt: string;
  }>;
  rubricPreview: string[];
  verifierSummary: string;
  redactionsApplied: RedactionDiffItem[];
}

export interface BuyerInquiry {
  id: string;
  organization: string;
  contactEmail: string;
  offerNote: string;
  createdAt: string;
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
  detail: string;
}

export interface Listing {
  id: string;
  claimToken: string;
  buyerSlug: string;
  ownerId: string | null;
  status: ListingStatus;
  createdAt: string;
  bundleSha256: string;
  bundleSizeBytes: number;
  sessionCount: number;
  turnCount: number;
  stepCount: number;
  toolRunCount: number;
  agents: string[];
  agentCounts: Record<string, number>;
  redaction: RedactionSummary;
  repos: RepoRecord[];
  policiesAccepted: PolicyAcceptance | null;
  tutorialCompletedAt: string | null;
  valuation: ValuationBreakdown;
  processingStages: ProcessingStage[];
  processingEtaText: string;
  notificationEmailSentAt: string | null;
  tasks: ExtractedTask[];
  buyerSamples: BuyerSample[];
  allowBuyerLink: boolean;
  inquiries: BuyerInquiry[];
}

/** Public blinded listing shown to prospective AI lab buyers (/l/:slug). Zero seller PII. */
export interface PublicBuyerListing {
  buyerSlug: string;
  contributorBadge: string;
  createdAt: string;
  totalTasks: number;
  difficultyBreakdown: Record<TaskDifficulty, number>;
  languages: string[];
  agents: string[];
  avgHumanGuidanceTurns: number;
  verifierCoveragePct: number;
  totalCommitsIndexed: number;
  samples: BuyerSample[];
  licenseHighlights: string[];
}

export interface PittariApi {
  getCurrentUser(): Promise<User | null>;
  register(input: { name: string; email: string; password: string }): Promise<User>;
  login(input: { email: string; password: string }): Promise<User>;
  logout(): Promise<void>;

  /** Hydrate or fetch a claimable listing (supports CLI #bundle= hash payloads in local preview). */
  getClaimListing(claimToken: string, hashBundlePayload?: string | null): Promise<Listing>;
  attachClaimToCurrentUser(claimToken: string): Promise<Listing>;
  getListing(listingId: string): Promise<Listing>;
  listMyListings(): Promise<Listing[]>;

  acceptPolicies(
    listingId: string,
    input: Omit<PolicyAcceptance, "acceptedAt">,
  ): Promise<Listing>;
  completeTutorial(listingId: string): Promise<Listing>;

  grantRepoAccess(
    listingId: string,
    repoFingerprint: string,
    method: RepoAccessMethod,
  ): Promise<Listing>;
  completeCliRepoPush(listingId: string, repoFingerprint: string): Promise<Listing>;
  excludeRepo(listingId: string, repoFingerprint: string): Promise<Listing>;
  revokeRepoAccess(listingId: string, repoFingerprint: string): Promise<Listing>;

  startProcessing(listingId: string): Promise<Listing>;
  /** Demo/dev helper to fast-forward async processing and trigger the ready email preview. */
  simulateProcessingComplete(listingId: string): Promise<Listing>;

  setBuyerLinkPermission(listingId: string, allow: boolean): Promise<Listing>;
  deleteListingPermanently(listingId: string): Promise<{ deletedAt: string; receiptId: string }>;

  getPublicBuyerListing(buyerSlug: string): Promise<PublicBuyerListing | null>;
  submitBuyerInquiry(
    buyerSlug: string,
    input: { organization: string; contactEmail: string; offerNote: string },
  ): Promise<BuyerInquiry>;
}
