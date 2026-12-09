import type {
  BuyerInquiry,
  BuyerSample,
  ExtractedTask,
  Listing,
  PittariApi,
  PolicyAcceptance,
  PublicBuyerListing,
  RepoAccessMethod,
  RepoRecord,
  TaskDifficulty,
  User,
  ValuationBreakdown,
} from "./types";

const STATE_KEY = "pittari_mock_state_v1";

interface MockState {
  users: Record<string, { user: User; password: string }>;
  currentUserId: string | null;
  listings: Record<string, Listing>;
}

const LANG_MULT: Record<string, number> = {
  Rust: 1.45,
  "C++": 1.4,
  CUDA: 1.65,
  Go: 1.25,
  TypeScript: 1.15,
  Python: 1.15,
};

function defaultMockRepos(): RepoRecord[] {
  return [
    {
      repoFingerprint: "a91f40c7e8d21b93",
      displayName: "raft-kv-engine",
      normalizedRemote: "github.com/personal-dev/raft-kv-engine",
      primaryLanguage: "Rust",
      languages: { Rust: 48, Shell: 5, Python: 4 },
      totalCommits: 184,
      sessionCount: 19,
      turnCount: 138,
      correctionTurnCount: 31,
      verifiedTestSessions: 14,
      agentsUsed: ["claude-code", "cursor"],
      hasDockerfile: true,
      hasLockfile: true,
      workRepoWarning: false,
      workRepoReason: null,
      estimatedValueMinUsd: 1680,
      estimatedValueMaxUsd: 3920,
      accessStatus: "pending",
    },
    {
      repoFingerprint: "4b88e12d0f3a91c2",
      displayName: "stream-eval-harness",
      normalizedRemote: "github.com/personal-dev/stream-eval-harness",
      primaryLanguage: "Python",
      languages: { Python: 62, TypeScript: 18, SQL: 7 },
      totalCommits: 96,
      sessionCount: 14,
      turnCount: 89,
      correctionTurnCount: 18,
      verifiedTestSessions: 11,
      agentsUsed: ["claude-code", "antigravity", "codex"],
      hasDockerfile: true,
      hasLockfile: true,
      workRepoWarning: false,
      workRepoReason: null,
      estimatedValueMinUsd: 920,
      estimatedValueMaxUsd: 2140,
      accessStatus: "pending",
    },
    {
      repoFingerprint: "c309da115f7e22b0",
      displayName: "canvas-diff-workbench",
      normalizedRemote: "github.com/personal-dev/canvas-diff-workbench",
      primaryLanguage: "TypeScript",
      languages: { TypeScript: 74, CSS: 12 },
      totalCommits: 63,
      sessionCount: 9,
      turnCount: 54,
      correctionTurnCount: 11,
      verifiedTestSessions: 6,
      agentsUsed: ["cursor", "grok"],
      hasDockerfile: false,
      hasLockfile: true,
      workRepoWarning: false,
      workRepoReason: null,
      estimatedValueMinUsd: 480,
      estimatedValueMaxUsd: 1120,
      accessStatus: "pending",
    },
    {
      repoFingerprint: "f810bc44a01e77d9",
      displayName: "acme-corp/internal-ledger-svc",
      normalizedRemote: "ghe.acmecorp.internal/payments/internal-ledger-svc",
      primaryLanguage: "Go",
      languages: { Go: 91, SQL: 14 },
      totalCommits: 412,
      sessionCount: 12,
      turnCount: 77,
      correctionTurnCount: 16,
      verifiedTestSessions: 9,
      agentsUsed: ["claude-code"],
      hasDockerfile: true,
      hasLockfile: true,
      workRepoWarning: true,
      workRepoReason: "Enterprise/corporate git host detected; Non-personal git author domain (@acmecorp.com)",
      estimatedValueMinUsd: 840,
      estimatedValueMaxUsd: 1960,
      accessStatus: "excluded",
    },
  ];
}

export function computeValuation(
  repos: RepoRecord[],
  totalSessions: number,
  options: { connectedOnly?: boolean } = {},
): ValuationBreakdown {
  const active = repos.filter(
    (r) => r.accessStatus === "connected" || r.accessStatus === "approved_awaiting_push",
  );
  const pool = options.connectedOnly
    ? active
    : active.length > 0
      ? active
      : repos.filter((r) => !r.workRepoWarning);

  if (options.connectedOnly && pool.length === 0) {
    return {
      qualifyingSessions: 0,
      estimatedTasksMin: 0,
      estimatedTasksMax: 0,
      grossMinUsd: 0,
      grossMaxUsd: 0,
      sellerNetMinUsd: 0,
      sellerNetMaxUsd: 0,
      sellerSharePct: 80,
      pittariFeePct: 20,
      factors: [
        {
          label: "Connect repositories below",
          detail: "Approve at least one repository to unlock commit-level valuation",
          multiplier: "—",
        },
      ],
    };
  }

  let grossMin = 0;
  let grossMax = 0;
  let qualifyingSessions = 0;
  let totalCorrections = 0;
  let verifiedTestSessions = 0;

  for (const r of pool) {
    const mult = LANG_MULT[r.primaryLanguage] ?? 1.0;
    const base =
      r.sessionCount * 42 +
      r.correctionTurnCount * 28 +
      r.verifiedTestSessions * 48 +
      (r.totalCommits >= 25 ? 120 : 40);
    const grossMid = base * mult;
    grossMin += grossMid * 0.65;
    grossMax += grossMid * 1.45;
    qualifyingSessions += r.sessionCount;
    totalCorrections += r.correctionTurnCount;
    verifiedTestSessions += r.verifiedTestSessions;
  }

  if (pool.length === 0 && totalSessions > 0) {
    qualifyingSessions = Math.max(1, Math.round(totalSessions * 0.6));
    grossMin = qualifyingSessions * 45;
    grossMax = qualifyingSessions * 110;
  }

  const gMin = Math.round(grossMin / 25) * 25;
  const gMax = Math.max(gMin + 150, Math.round(grossMax / 25) * 25);
  const netMin = Math.round(gMin * 0.8);
  const netMax = Math.round(gMax * 0.8);

  const estMin = Math.max(2, Math.round(qualifyingSessions * 0.65));
  const estMax = Math.max(estMin + 2, Math.round(qualifyingSessions * 1.2));

  const langs = Array.from(new Set(pool.map((r) => r.primaryLanguage)));
  const hasHighDemandLang = langs.some((l) => (LANG_MULT[l] ?? 1) >= 1.25);

  return {
    qualifyingSessions,
    estimatedTasksMin: estMin,
    estimatedTasksMax: estMax,
    grossMinUsd: gMin,
    grossMaxUsd: gMax,
    sellerNetMinUsd: netMin,
    sellerNetMaxUsd: netMax,
    sellerSharePct: 80,
    pittariFeePct: 20,
    factors: [
      {
        label: "Human Steering & Course-Corrections",
        detail: `${totalCorrections} developer intervention turns where you corrected agent mistakes`,
        multiplier: totalCorrections >= 25 ? "2.4x" : totalCorrections >= 10 ? "1.8x" : "1.3x",
      },
      {
        label: "Automated Verifier Coverage",
        detail: `${verifiedTestSessions} sessions with captured passing build/test runs`,
        multiplier: verifiedTestSessions >= 10 ? "1.5x" : "1.2x",
      },
      {
        label: "Commit-Level Git Replayability",
        detail: `${pool.reduce((s, r) => s + r.totalCommits, 0)} commits across ${pool.length} approved repo(s)`,
        multiplier: pool.length > 0 ? "1.3x" : "0.75x",
      },
      {
        label: "Language & Domain Scarcity",
        detail: langs.length ? langs.join(", ") : "General software engineering",
        multiplier: hasHighDemandLang ? "1.4x" : "1.15x",
      },
    ],
  };
}

function generateTasksAndSamples(listing: Listing): {
  tasks: ExtractedTask[];
  samples: BuyerSample[];
} {
  const connected = listing.repos.filter(
    (r) => r.accessStatus === "connected" || r.accessStatus === "approved_awaiting_push",
  );
  const sourceRepos = connected.length > 0 ? connected : listing.repos.slice(0, 2);

  const aliasNames = ["service-alpha", "engine-beta", "workbench-gamma", "runtime-delta"];
  const templates = [
    {
      title: "Resolve split-brain log truncation during leader failover",
      difficulty: "frontier" as TaskDifficulty,
      problemStatement:
        "Under network partition followed by rapid leader re-election, uncommitted entries appended by a stale term are occasionally persisted past the commit index after snapshot compaction. Implement strict term-boundary validation in the replication log without regressing write throughput or dropping in-flight quorum acknowledgments.",
      rubric: [
        "Must preserve append-only WAL invariant rather than rewriting persisted segments in place.",
        "Must NOT bypass quorum fencing checks during snapshot installation (caught in human steering turn #3).",
        "All linearizability and partition-recovery integration tests pass without flakiness across 50 seeds.",
        "Zero new external dependencies added; reuses existing term-epoch metadata struct.",
      ],
      verifier: ["cargo test --test failover_linearizability", "cargo clippy -- -D warnings"],
      filesTouched: 7,
      linesAdded: 214,
      linesRemoved: 68,
      valueUsd: 420,
      badAttempt: "Proposed truncating the entire WAL buffer on any term mismatch and mocking the Raft transport in tests.",
      humanCorrection:
        "No—don't mock the transport layer and never truncate committed indexes. Compare prev_log_term against the snapshot watermark first and reuse PartitionNet in tests/sim.rs.",
    },
    {
      title: "Fix memory leak & backpressure stall in async streaming evaluator",
      difficulty: "hard" as TaskDifficulty,
      problemStatement:
        "Long-running streaming evaluation jobs gradually exhaust worker memory when downstream sinks slow down. Bounded queue handoff currently drops cancellation signals, leaving orphaned coroutine tasks alive after client disconnects.",
      rubric: [
        "Enforces bounded queue high-water marks with clean async backpressure propagation.",
        "Cancels upstream producer tasks deterministically within 250ms of sink disconnect.",
        "Does not swallow structured timeout telemetry emitted by existing observability hooks.",
        "Regression benchmark confirms steady-state RSS below 180MB over 10k streamed items.",
      ],
      verifier: ["pytest tests/test_backpressure.py -v", "mypy src/evaluator"],
      filesTouched: 5,
      linesAdded: 146,
      linesRemoved: 52,
      valueUsd: 310,
      badAttempt: "Replaced asyncio.Queue with an unbounded deque and added a bare try/except pass around CancelledError.",
      humanCorrection:
        "Actually, catching CancelledError without re-raising hides shutdown hangs. Keep bounded maxsize=64 and wire TaskGroup cancellation through the existing MetricsMiddleware.",
    },
    {
      title: "Eliminate cursor desync in virtualized multi-pane diff renderer",
      difficulty: "hard" as TaskDifficulty,
      problemStatement:
        "When folding large unchanged hunks above the viewport, line-anchor scroll restoration drifts by 2–4 rows and keyboard hunk navigation skips collapsed regions on high-DPI displays.",
      rubric: [
        "Maintains stable visual anchor offset across fold/unfold transitions using logical line indices.",
        "Avoids full DOM layout thrashing on every scroll tick (keeps frame time under 8ms).",
        "Preserves accessibility focus order and Shift+J/K keyboard shortcuts.",
      ],
      verifier: ["npm run typecheck", "npx vitest run src/diff/virtualizer.test.ts"],
      filesTouched: 4,
      linesAdded: 119,
      linesRemoved: 41,
      valueUsd: 245,
      badAttempt: "Triggered window.scrollTo inside a React useEffect after measuring every row via getBoundingClientRect.",
      humanCorrection:
        "That causes visible layout jitter on 10k-line diffs. Compute cumulative prefix heights in the existing Fenwick tree index instead of querying DOM rects.",
    },
    {
      title: "Harden idempotent retry state machine against duplicate webhook replays",
      difficulty: "medium" as TaskDifficulty,
      problemStatement:
        "Concurrent delivery of identical webhook events within the same millisecond window bypasses the read-then-insert idempotency guard, triggering duplicate downstream job scheduling.",
      rubric: [
        "Uses atomic upsert / unique constraint conflict handling instead of check-then-act.",
        "Returns deterministic 200 replay payloads for duplicate keys while preserving original audit timestamps.",
        "Concurrency test spawns 20 parallel deliveries and asserts exactly one job enqueued.",
      ],
      verifier: ["pytest tests/test_idempotency.py -k concurrent", "ruff check ."],
      filesTouched: 3,
      linesAdded: 84,
      linesRemoved: 27,
      valueUsd: 190,
      badAttempt: "Added an in-memory Python set to deduplicate event IDs before hitting storage.",
      humanCorrection:
        "An in-memory set breaks across multiple worker replicas. Use an atomic INSERT ... ON CONFLICT DO NOTHING on the idempotency_keys table.",
    },
    {
      title: "Implement deterministic incremental cache invalidation for graph builds",
      difficulty: "frontier" as TaskDifficulty,
      problemStatement:
        "Transitive header/schema edits fail to invalidate leaf build targets when symlinked workspace paths are referenced via relative imports, causing stale test binaries to pass falsely.",
      rubric: [
        "Canonicalizes dependency graph edges before computing Merkle content hashes.",
        "Detects cyclic symlinks gracefully with actionable diagnostics instead of infinite recursion.",
        "Incremental rebuild time stays within 5% of baseline on clean cache hits.",
      ],
      verifier: ["cargo test --workspace", "pytest tests/test_cache_graph.py"],
      filesTouched: 6,
      linesAdded: 192,
      linesRemoved: 59,
      valueUsd: 385,
      badAttempt: "Cleared the entire build cache directory whenever any timestamp changed.",
      humanCorrection:
        "Don't nuke the whole cache—that kills incremental perf. Canonicalize paths at graph insertion and hash realpath + file digest.",
    },
  ];

  const tasks: ExtractedTask[] = [];
  const samples: BuyerSample[] = [];

  templates.forEach((tpl, idx) => {
    const repo = sourceRepos[idx % sourceRepos.length];
    const repoAlias = aliasNames[idx % aliasNames.length];
    const taskId = `tsk_${listing.id.slice(-4)}_${idx + 1}`;
    const lang = repo?.primaryLanguage || "TypeScript";
    const agent = repo?.agentsUsed[0] || listing.agents[0] || "claude-code";
    const commitShort = (repo?.repoFingerprint || "8f3c91a2").slice(0, 7);

    tasks.push({
      id: taskId,
      repoAlias,
      originalRepoName: repo?.displayName || "personal-project",
      title: tpl.title,
      difficulty: tpl.difficulty,
      primaryLanguage: lang,
      sourceAgent: agent,
      baseCommitShort: commitShort,
      commitsInTask: 2 + (idx % 3),
      humanGuidanceTurns: 2 + (idx % 3),
      problemStatement: tpl.problemStatement,
      humanGuidanceRubric: tpl.rubric,
      verifierCommands: tpl.verifier,
      filesTouched: tpl.filesTouched,
      linesAdded: tpl.linesAdded,
      linesRemoved: tpl.linesRemoved,
      estimatedTaskValueUsd: tpl.valueUsd,
    });

    // Only expose up to 3 partial anonymized samples to buyers
    if (idx < 3) {
      samples.push({
        id: `smp_${taskId}`,
        taskId,
        title: tpl.title,
        difficulty: tpl.difficulty,
        language: lang,
        anonymizedRepoAlias: repoAlias,
        partialPromptExcerpt: `${tpl.problemStatement.slice(0, 195)}… [partial sample — full repo & commit graph delivered upon purchase]`,
        partialTrajectoryExcerpt: [
          {
            role: "user",
            label: "Initial Developer Prompt (Anonymized)",
            excerpt: `In /workspace/${repoAlias}, ${tpl.title.toLowerCase()} without breaking existing contracts.`,
          },
          {
            role: "assistant",
            label: "Agent Initial Attempt (Suboptimal)",
            excerpt: tpl.badAttempt,
          },
          {
            role: "human_correction",
            label: "Developer Steering / Critique (High-Value RL Signal)",
            excerpt: tpl.humanCorrection,
          },
          {
            role: "tool",
            label: "Verifier Run (Passing)",
            excerpt: `$ ${tpl.verifier[0]}  →  exit_code=0 (all checks passed)`,
          },
        ],
        rubricPreview: tpl.rubric.slice(0, 3),
        verifierSummary: `${tpl.verifier.length} automated verifier command(s) • ${tpl.filesTouched} files touched (+${tpl.linesAdded}/-${tpl.linesRemoved})`,
        redactionsApplied: [
          {
            category: "repo_name",
            beforePreview: repo?.displayName || "my-private-repo",
            afterPreview: repoAlias,
          },
          {
            category: "path",
            beforePreview: `/Users/dev/code/${repo?.displayName || "repo"}/src/...`,
            afterPreview: `/workspace/${repoAlias}/src/...`,
          },
          {
            category: "email",
            beforePreview: "author@personal-domain.dev",
            afterPreview: "[REDACTED_EMAIL]",
          },
          {
            category: "secret",
            beforePreview: "API_TOKEN=sk-ant-api03-9xK2...",
            afterPreview: "API_TOKEN=[REDACTED_SECRET]",
          },
        ],
      });
    }
  });

  return { tasks, samples };
}

function decodeHashBundle(hashBundlePayload: string): Partial<Listing> | null {
  try {
    const pad = hashBundlePayload.length % 4 === 0 ? "" : "=".repeat(4 - (hashBundlePayload.length % 4));
    const b64 = hashBundlePayload.replace(/-/g, "+").replace(/_/g, "/") + pad;
    const raw = JSON.parse(atob(b64)) as Record<string, unknown>;
    const rawRepos = Array.isArray(raw.repos) ? (raw.repos as Record<string, unknown>[]) : [];
    const repos: RepoRecord[] = rawRepos.map((r) => ({
      repoFingerprint: String(r.repoFingerprint ?? ""),
      displayName: String(r.displayName ?? "local-repo"),
      normalizedRemote: (r.normalizedRemote as string | null) ?? null,
      primaryLanguage: String(r.primaryLanguage ?? "Unknown"),
      languages: (r.languages as Record<string, number>) ?? {},
      totalCommits: Number(r.totalCommits ?? 0),
      sessionCount: Number(r.sessionCount ?? 1),
      turnCount: Number(r.turnCount ?? 2),
      correctionTurnCount: Number(r.correctionTurnCount ?? 1),
      verifiedTestSessions: Number(r.verifiedTestSessions ?? 0),
      agentsUsed: Array.isArray(r.agentsUsed) ? (r.agentsUsed as string[]) : ["claude-code"],
      hasDockerfile: Boolean(r.hasDockerfile),
      hasLockfile: Boolean(r.hasLockfile),
      workRepoWarning: Boolean(r.workRepoWarning),
      workRepoReason: (r.workRepoReason as string | null) ?? null,
      estimatedValueMinUsd: Number(r.estimatedValueMinUsd ?? 120),
      estimatedValueMaxUsd: Number(r.estimatedValueMaxUsd ?? 340),
      accessStatus: r.workRepoWarning ? "excluded" : "pending",
    }));

    const red = (raw.redaction as Record<string, number>) ?? {};
    return {
      id: String(raw.listingId ?? `lst_${Date.now().toString(36)}`),
      bundleSha256: String(raw.bundleSha256 ?? "cli-local-bundle"),
      bundleSizeBytes: Number(raw.sizeBytes ?? 142000),
      sessionCount: Number(raw.sessionCount ?? 0),
      turnCount: Number(raw.turnCount ?? 0),
      stepCount: Number(raw.stepCount ?? 0),
      toolRunCount: Number(raw.toolRunCount ?? 0),
      agents: Array.isArray(raw.agents) ? (raw.agents as string[]) : [],
      agentCounts: (raw.agentCounts as Record<string, number>) ?? {},
      redaction: {
        secretsRedacted: Number(red.secrets_redacted ?? 0),
        emailsRedacted: Number(red.emails_redacted ?? 0),
        pathsScrubbed: Number(red.paths_scrubbed ?? 0),
      },
      repos: repos.length > 0 ? repos : defaultMockRepos(),
    };
  } catch {
    return null;
  }
}

export class MockBackend implements PittariApi {
  private loadState(): MockState {
    try {
      const raw = localStorage.getItem(STATE_KEY);
      if (raw) return JSON.parse(raw) as MockState;
    } catch {
      // fall through
    }
    return { users: {}, currentUserId: null, listings: {} };
  }

  private saveState(state: MockState): void {
    localStorage.setItem(STATE_KEY, JSON.stringify(state));
  }

  private findListingByClaim(state: MockState, claimToken: string): Listing | undefined {
    return Object.values(state.listings).find((l) => l.claimToken === claimToken);
  }

  private createListingForClaim(claimToken: string, hashBundlePayload?: string | null): Listing {
    const hydrated = hashBundlePayload ? decodeHashBundle(hashBundlePayload) : null;
    const repos = hydrated?.repos ?? defaultMockRepos();
    const sessionCount = hydrated?.sessionCount ?? 54;
    const id = hydrated?.id ?? `lst_${claimToken.replace(/[^a-zA-Z0-9]/g, "").slice(0, 8) || "demo01"}`;
    const valuation = computeValuation(repos, sessionCount);

    return {
      id,
      claimToken,
      buyerSlug: `pittari-${id.slice(-6).toLowerCase()}`,
      ownerId: null,
      status: "unclaimed",
      createdAt: new Date().toISOString(),
      bundleSha256: hydrated?.bundleSha256 ?? "9f4e81c3a2b7d05f",
      bundleSizeBytes: hydrated?.bundleSizeBytes ?? 2_480_120,
      sessionCount,
      turnCount: hydrated?.turnCount ?? 358,
      stepCount: hydrated?.stepCount ?? 2_940,
      toolRunCount: hydrated?.toolRunCount ?? 186,
      agents: hydrated?.agents?.length ? hydrated.agents : ["claude-code", "cursor", "antigravity", "codex", "grok"],
      agentCounts:
        hydrated?.agentCounts && Object.keys(hydrated.agentCounts).length
          ? hydrated.agentCounts
          : { "claude-code": 24, cursor: 14, antigravity: 8, codex: 5, grok: 3 },
      redaction: hydrated?.redaction ?? {
        secretsRedacted: 19,
        emailsRedacted: 34,
        pathsScrubbed: 412,
      },
      repos,
      policiesAccepted: null,
      tutorialCompletedAt: null,
      valuation,
      processingStages: [
        { key: "ingest", label: "Verifying trace & git bundles", status: "queued", detail: "Waiting for repo approval" },
        { key: "scrub", label: "Deep anonymization & PII scrubbing", status: "queued", detail: "Multi-pass redaction & aliasing" },
        { key: "extract", label: "Extracting interactive RL tasks & rubrics", status: "queued", detail: "Distilling human steering turns" },
        { key: "verify", label: "Building reproducible verifier harnesses", status: "queued", detail: "Mapping commits & test runs" },
        { key: "samples", label: "Generating partial anonymized buyer samples", status: "queued", detail: "Capped, zero-PII preview cards" },
      ],
      processingEtaText: "Usually 1–3 business days",
      notificationEmailSentAt: null,
      tasks: [],
      buyerSamples: [],
      allowBuyerLink: false,
      inquiries: [],
    };
  }

  async getCurrentUser(): Promise<User | null> {
    const state = this.loadState();
    if (!state.currentUserId) return null;
    return state.users[state.currentUserId]?.user ?? null;
  }

  async register(input: { name: string; email: string; password: string }): Promise<User> {
    const state = this.loadState();
    const normalized = input.email.trim().toLowerCase();
    const existing = Object.values(state.users).find((u) => u.user.email === normalized);
    if (existing) {
      throw new Error("An account with this email already exists. Please log in instead.");
    }
    const user: User = {
      id: `usr_${Math.random().toString(36).slice(2, 10)}`,
      name: input.name.trim() || normalized.split("@")[0],
      email: normalized,
      createdAt: new Date().toISOString(),
    };
    state.users[user.id] = { user, password: input.password };
    state.currentUserId = user.id;
    this.saveState(state);
    return user;
  }

  async login(input: { email: string; password: string }): Promise<User> {
    const state = this.loadState();
    const normalized = input.email.trim().toLowerCase();
    const match = Object.values(state.users).find((u) => u.user.email === normalized);
    if (!match || match.password !== input.password) {
      throw new Error("Invalid email or password.");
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

  async getClaimListing(claimToken: string, hashBundlePayload?: string | null): Promise<Listing> {
    const state = this.loadState();
    let listing = this.findListingByClaim(state, claimToken);
    if (!listing) {
      listing = this.createListingForClaim(claimToken, hashBundlePayload);
      state.listings[listing.id] = listing;
      this.saveState(state);
    }
    return listing;
  }

  async attachClaimToCurrentUser(claimToken: string): Promise<Listing> {
    const state = this.loadState();
    if (!state.currentUserId) throw new Error("Please sign in first.");
    const listing = this.findListingByClaim(state, claimToken);
    if (!listing) throw new Error("Listing not found.");
    listing.ownerId = state.currentUserId;
    if (listing.status === "unclaimed") {
      listing.status = "pending_policies";
    }
    this.saveState(state);
    return listing;
  }

  async getListing(listingId: string): Promise<Listing> {
    const state = this.loadState();
    const listing = state.listings[listingId];
    if (!listing || listing.status === "deleted") {
      throw new Error("Listing not found or has been permanently deleted.");
    }
    return listing;
  }

  async listMyListings(): Promise<Listing[]> {
    const state = this.loadState();
    if (!state.currentUserId) return [];
    return Object.values(state.listings).filter(
      (l) => l.ownerId === state.currentUserId && l.status !== "deleted",
    );
  }

  async acceptPolicies(
    listingId: string,
    input: Omit<PolicyAcceptance, "acceptedAt">,
  ): Promise<Listing> {
    const state = this.loadState();
    const listing = state.listings[listingId];
    if (!listing) throw new Error("Listing not found.");
    if (!input.ownershipAttestation) {
      throw new Error("Ownership attestation is required.");
    }
    listing.policiesAccepted = {
      ...input,
      acceptedAt: new Date().toISOString(),
    };
    if (listing.status === "pending_policies" || listing.status === "unclaimed") {
      listing.status = "pending_tutorial";
    }
    this.saveState(state);
    return listing;
  }

  async completeTutorial(listingId: string): Promise<Listing> {
    const state = this.loadState();
    const listing = state.listings[listingId];
    if (!listing) throw new Error("Listing not found.");
    listing.tutorialCompletedAt = new Date().toISOString();
    if (listing.status === "pending_tutorial") {
      listing.status = "pending_repos";
    }
    this.saveState(state);
    return listing;
  }

  async grantRepoAccess(
    listingId: string,
    repoFingerprint: string,
    method: RepoAccessMethod,
  ): Promise<Listing> {
    const state = this.loadState();
    const listing = state.listings[listingId];
    if (!listing) throw new Error("Listing not found.");
    if (!listing.policiesAccepted) throw new Error("Policies must be accepted before granting repo access.");

    const repo = listing.repos.find((r) => r.repoFingerprint === repoFingerprint);
    if (!repo) throw new Error("Repository not found.");
    repo.accessMethod = method;
    if (method === "github_oauth") {
      repo.accessStatus = "connected";
      repo.connectedAt = new Date().toISOString();
    } else {
      repo.accessStatus = "approved_awaiting_push";
    }
    listing.valuation = computeValuation(listing.repos, listing.sessionCount);
    this.saveState(state);
    return listing;
  }

  async completeCliRepoPush(listingId: string, repoFingerprint: string): Promise<Listing> {
    const state = this.loadState();
    const listing = state.listings[listingId];
    if (!listing) throw new Error("Listing not found.");
    const repo = listing.repos.find((r) => r.repoFingerprint === repoFingerprint);
    if (!repo) throw new Error("Repository not found.");
    repo.accessMethod = "cli_bundle";
    repo.accessStatus = "connected";
    repo.connectedAt = new Date().toISOString();
    listing.valuation = computeValuation(listing.repos, listing.sessionCount);
    this.saveState(state);
    return listing;
  }

  async excludeRepo(listingId: string, repoFingerprint: string): Promise<Listing> {
    const state = this.loadState();
    const listing = state.listings[listingId];
    if (!listing) throw new Error("Listing not found.");
    const repo = listing.repos.find((r) => r.repoFingerprint === repoFingerprint);
    if (!repo) throw new Error("Repository not found.");
    repo.accessStatus = "excluded";
    repo.accessMethod = undefined;
    repo.connectedAt = undefined;
    listing.valuation = computeValuation(listing.repos, listing.sessionCount);
    this.saveState(state);
    return listing;
  }

  async revokeRepoAccess(listingId: string, repoFingerprint: string): Promise<Listing> {
    return this.excludeRepo(listingId, repoFingerprint);
  }

  async startProcessing(listingId: string): Promise<Listing> {
    const state = this.loadState();
    const listing = state.listings[listingId];
    if (!listing) throw new Error("Listing not found.");
    if (!listing.policiesAccepted) throw new Error("Policies must be accepted first.");
    const connected = listing.repos.filter((r) => r.accessStatus === "connected");
    if (connected.length === 0) {
      throw new Error("Please connect at least one repository before starting processing.");
    }
    listing.valuation = computeValuation(listing.repos, listing.sessionCount);
    listing.status = "processing";
    listing.processingStages = [
      {
        key: "ingest",
        label: "Trace & git bundle verification",
        status: "completed",
        detail: `${listing.sessionCount} traces + ${connected.length} verified repo bundle(s) received`,
      },
      {
        key: "scrub",
        label: "Deep anonymization & PII scrubbing",
        status: "running",
        detail: "Aliasing identifiers, stripping emails, secrets & commit author metadata",
      },
      {
        key: "extract",
        label: "Extracting interactive RL tasks & rubrics",
        status: "queued",
        detail: "Turning developer corrections into grading rubrics",
      },
      {
        key: "verify",
        label: "Synthesizing reproducible verifiers",
        status: "queued",
        detail: "Containerizing base commits and test commands",
      },
      {
        key: "samples",
        label: "Generating partial anonymized buyer samples",
        status: "queued",
        detail: "Building zero-PII preview cards for your review",
      },
    ];
    this.saveState(state);
    return listing;
  }

  async simulateProcessingComplete(listingId: string): Promise<Listing> {
    const state = this.loadState();
    const listing = state.listings[listingId];
    if (!listing) throw new Error("Listing not found.");
    const { tasks, samples } = generateTasksAndSamples(listing);
    listing.tasks = tasks;
    listing.buyerSamples = samples;
    listing.status = "ready";
    listing.notificationEmailSentAt = new Date().toISOString();
    listing.processingStages = listing.processingStages.map((s) => ({
      ...s,
      status: "completed",
    }));
    this.saveState(state);
    return listing;
  }

  async setBuyerLinkPermission(listingId: string, allow: boolean): Promise<Listing> {
    const state = this.loadState();
    const listing = state.listings[listingId];
    if (!listing) throw new Error("Listing not found.");
    listing.allowBuyerLink = allow;
    this.saveState(state);
    return listing;
  }

  async deleteListingPermanently(
    listingId: string,
  ): Promise<{ deletedAt: string; receiptId: string }> {
    const state = this.loadState();
    delete state.listings[listingId];
    this.saveState(state);
    return {
      deletedAt: new Date().toISOString(),
      receiptId: `del_${Math.random().toString(36).slice(2, 10)}`,
    };
  }

  async getPublicBuyerListing(buyerSlug: string): Promise<PublicBuyerListing | null> {
    const state = this.loadState();
    const listing = Object.values(state.listings).find(
      (l) => l.buyerSlug === buyerSlug && l.status === "ready" && l.allowBuyerLink,
    );
    if (!listing) return null;

    const connected = listing.repos.filter((r) => r.accessStatus === "connected");
    const difficultyBreakdown: Record<TaskDifficulty, number> = {
      medium: 0,
      hard: 0,
      frontier: 0,
    };
    for (const t of listing.tasks) difficultyBreakdown[t.difficulty] += 1;

    const avgGuidance =
      listing.tasks.length > 0
        ? Number(
            (
              listing.tasks.reduce((s, t) => s + t.humanGuidanceTurns, 0) / listing.tasks.length
            ).toFixed(1),
          )
        : 0;

    return {
      buyerSlug: listing.buyerSlug,
      contributorBadge: `Verified Contributor #${listing.id.slice(-4).toUpperCase()}`,
      createdAt: listing.createdAt,
      totalTasks: listing.tasks.length,
      difficultyBreakdown,
      languages: Array.from(new Set(listing.tasks.map((t) => t.primaryLanguage))),
      agents: listing.agents,
      avgHumanGuidanceTurns: avgGuidance,
      verifierCoveragePct: 100,
      totalCommitsIndexed: connected.reduce((s, r) => s + r.totalCommits, 0),
      samples: listing.buyerSamples,
      licenseHighlights: [
        "Commercial post-training & RL evaluation license brokered directly by Pittari",
        "All PII, credentials, original repository names, and author identities removed",
        "Delivered with verified git commit snapshots, human-guidance rubrics, and test harnesses",
        "Partial sample preview only — full dataset unlocked upon executed Pittari license agreement",
      ],
    };
  }

  async submitBuyerInquiry(
    buyerSlug: string,
    input: { organization: string; contactEmail: string; offerNote: string },
  ): Promise<BuyerInquiry> {
    const state = this.loadState();
    const listing = Object.values(state.listings).find(
      (l) => l.buyerSlug === buyerSlug && l.allowBuyerLink,
    );
    if (!listing) throw new Error("This buyer listing is unavailable.");
    const inquiry: BuyerInquiry = {
      id: `inq_${Math.random().toString(36).slice(2, 9)}`,
      organization: input.organization.trim(),
      contactEmail: input.contactEmail.trim(),
      offerNote: input.offerNote.trim(),
      createdAt: new Date().toISOString(),
    };
    listing.inquiries.unshift(inquiry);
    this.saveState(state);
    return inquiry;
  }
}
