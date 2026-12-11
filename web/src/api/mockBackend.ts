import { BOUNTIES } from "../data/bounties";
import { addRanges } from "../lib/money";
import { sameProject } from "../lib/projects";
import type {
  Bounty,
  BountySubmission,
  BuyerSample,
  DeletionReceipt,
  EstimateRange,
  ExtractedTask,
  GitHubConnection,
  GitHubInstallResult,
  Listing,
  SurrenderApi,
  PolicyAcceptance,
  QuoteRequest,
  Project,
  TaskDifficulty,
  User,
} from "./types";

const STATE_KEY = "surrender_mock_state_v2";
/** Where demo data was kept before the rename. */
const OLD_STATE_KEY = "pittari_mock_state_v2";

// Made up for the demo. The real estimate is worked out on the server, which returns only the figure.
export const USD_PER_MILLION_TOKENS = 150;
export const SELLER_SHARE = 0.8;
// The low end is conservative on purpose: a task may go for a fifth of its high price,
// and only half of the tasks may sell at all.
export const TASK_LOW = 0.2;
export const SOLD_LOW = 0.5;

/** In the mock, "GitHub" is a page of this app. The real API returns a github.com URL. */
export const DEMO_GITHUB_PATH = "/github/demo";
const DEMO_INSTALLATION_PREFIX = "demo";

const DEMO_GOOGLE_CODE = "demo";
export const DEMO_GOOGLE_EMAIL = "demo@example.com";

/** What a listing saved by an earlier version of the demo may still carry. */
interface SavedBefore {
  policiesAccepted?: PolicyAcceptance | null;
  tutorialCompletedAt?: string | null;
  allowBuyerSamples?: boolean;
  repos?: Record<string, unknown>[];
  estimatedValueUsd?: number;
  /** One GitHub account, or none, when a listing could only have one. */
  github?: GitHubConnection | GitHubConnection[] | null;
}

interface SavedTaskBefore {
  originalRepoName?: string;
  estimatedValueUsd?: number;
}

interface MockState {
  /** `password` is null for an account that signs in with Google. */
  users: Record<string, { user: User; password: string | null }>;
  currentUserId: string | null;
  listings: Record<string, Listing>;
  /** User id -> what the local GitHub server gave this browser to ask about their GitHub accounts again. */
  githubAccounts?: Record<string, KeptGitHub>;
  /** What was kept before, for each listing: one value, or one for each installation. */
  githubConnections?: Record<string, string | Record<string, string>>;
  /** User id -> bounty id -> the task they submitted. */
  bountySubmissions?: Record<string, Record<string, BountySubmission>>;
  /** User id -> what they told surrender.AI about their data. It stays in this browser. */
  quoteRequests?: Record<string, QuoteRequest>;
}

interface LocalGitHubAccounts {
  connections: LocalGitHubConnection[];
  authorization: string;
}

/** Belongs to the seller rather than to an upload, so a new upload starts with their repos connected. */
interface KeptGitHub {
  /** Finds every account of theirs that has the app. Null until they come back from GitHub once. */
  authorization: string | null;
  /** Installation id -> the value that asks about that account. */
  connections: Record<string, string>;
}

/** One account, as the local GitHub server (`server/`) describes it once the real GitHub has confirmed it. */
interface LocalGitHubConnection {
  installationId: string;
  accountLogin: string;
  /** `github.com/owner/name`, lower case, for every repo the seller picked. */
  repositories: string[];
  connection: string;
}

class LocalGitHubError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

function project(
  id: string,
  name: string,
  remote: string | null,
  sessionCount: number,
  tokenCount: number,
): Project {
  return {
    id,
    name,
    remote,
    onGitHub: remote?.startsWith("github.com/") ?? false,
    sessionCount,
    tokenCount,
    connected: false,
  };
}

function defaultMockProjects(): Project[] {
  return [
    project(
      "a91f40c7e8d21b93",
      "personal-dev/raft-kv-engine",
      "github.com/personal-dev/raft-kv-engine",
      19,
      11_400_000,
    ),
    project(
      "4b88e12d0f3a91c2",
      "personal-dev/stream-eval-harness",
      "github.com/personal-dev/stream-eval-harness",
      14,
      6_200_000,
    ),
    project(
      "c309da115f7e22b0",
      "personal-dev/canvas-diff-workbench",
      "github.com/personal-dev/canvas-diff-workbench",
      9,
      3_400_000,
    ),
    project(
      "f810bc44a01e77d9",
      "payments/internal-ledger-svc",
      "git.acmecorp.example/payments/internal-ledger-svc",
      12,
      5_600_000,
    ),
    project("p_5c1e09ab", "weekend-scripts", null, 4, 700_000),
  ];
}

const PROCESSING_STAGES = [
  { key: "ingest", label: "Checking uploads" },
  { key: "scrub", label: "Redacting secrets and personal details" },
  { key: "extract", label: "Building tasks" },
  { key: "verify", label: "Writing tests" },
  { key: "samples", label: "Preparing buyer samples" },
];

/** To the nearest $5, with the low end always rounded down. */
function range(low: number, high: number): EstimateRange {
  return {
    lowUsd: Math.floor(low / 5) * 5,
    highUsd: Math.round(high / 5) * 5,
  };
}

const atFlatRate = (tokens: number) =>
  (tokens * USD_PER_MILLION_TOKENS) / 1_000_000;

/** What one task may sell for. */
function taskEstimate(tokens: number): EstimateRange {
  const high = atFlatRate(tokens);
  return range(high * TASK_LOW, high);
}

/**
 * The listing's estimate covers the sessions in connected projects. Before any repo is
 * connected it covers every project that could be: the "if you connect these" figure.
 */
export function withEstimate(listing: Listing): Listing {
  const connected = listing.projects.filter((p) => p.connected);
  const pool =
    connected.length > 0
      ? connected
      : listing.projects.filter((p) => p.onGitHub);
  listing.tokenCount = pool.reduce((sum, p) => sum + p.tokenCount, 0);
  // Pay follows tasks: once they are built the estimate comes from them, and is nothing
  // when none were built. Before that it is the quote. Both are after surrender.AI's cut.
  if (listing.status === "ready") {
    const { lowUsd, highUsd } = addRanges(listing.tasks.map((t) => t.estimate));
    listing.estimate = range(
      SELLER_SHARE * SOLD_LOW * lowUsd,
      SELLER_SHARE * highUsd,
    );
  } else {
    const high = SELLER_SHARE * atFlatRate(listing.tokenCount);
    listing.estimate = range(high * TASK_LOW * SOLD_LOW, high);
  }
  return listing;
}

/** The GitHub account a project's repo belongs to, lower case. Null for a project with no GitHub repo. */
export function githubOwner(p: Project): string | null {
  return p.onGitHub && p.remote ? p.remote.toLowerCase().split("/")[1] : null;
}

/**
 * Connect one GitHub account: exactly the repos of that account that `isPicked` accepts.
 * Repos of other accounts are left as they are.
 */
function connectAccount(
  listing: Listing,
  account: GitHubConnection,
  isPicked: (p: Project) => boolean,
): void {
  const login = account.accountLogin.toLowerCase();
  // The same installation under an old name, or the app installed again on the same account.
  const replaced = listing.github.filter(
    (g) =>
      g.installationId === account.installationId ||
      g.accountLogin.toLowerCase() === login,
  );
  disconnectAccounts(listing, replaced);
  listing.github.push(account);
  for (const p of listing.projects)
    if (githubOwner(p) === login) p.connected = isPicked(p);
}

function disconnectAccounts(listing: Listing, gone: GitHubConnection[]): void {
  const logins = new Set(gone.map((g) => g.accountLogin.toLowerCase()));
  for (const p of listing.projects)
    if (logins.has(githubOwner(p) ?? "")) p.connected = false;
  listing.github = listing.github.filter((g) => !gone.includes(g));
}

/** The mock's stand-in for a GitHub installation id carries the selection itself. */
export function demoInstallationId(projectIds: string[]): string {
  return [DEMO_INSTALLATION_PREFIX, ...projectIds].join(".");
}

function generateTasksAndSamples(listing: Listing): {
  tasks: ExtractedTask[];
  samples: BuyerSample[];
} {
  const sources = listing.projects.filter((p) => p.connected);

  const aliasNames = [
    "service-alpha",
    "engine-beta",
    "workbench-gamma",
    "runtime-delta",
  ];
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
      languages: ["Rust"],
      verifier: "cargo test --test failover_linearizability",
      files: [
        { path: "src/replication/log.rs", linesAdded: 78, linesRemoved: 31 },
        {
          path: "src/replication/snapshot.rs",
          linesAdded: 41,
          linesRemoved: 14,
        },
        { path: "src/raft/term.rs", linesAdded: 22, linesRemoved: 6 },
        { path: "src/raft/election.rs", linesAdded: 12, linesRemoved: 9 },
        { path: "src/storage/wal.rs", linesAdded: 9, linesRemoved: 4 },
        { path: "tests/sim.rs", linesAdded: 18, linesRemoved: 2 },
        {
          path: "tests/failover_linearizability.rs",
          linesAdded: 34,
          linesRemoved: 2,
        },
      ],
      tokens: 2_800_000,
      badAttempt:
        "Proposed truncating the entire WAL buffer on any term mismatch and mocking the Raft transport in tests.",
      humanCorrection:
        "No, don't mock the transport layer and never truncate committed indexes. Compare prev_log_term against the snapshot watermark first and reuse PartitionNet in tests/sim.rs.",
    },
    {
      title:
        "Fix memory leak & backpressure stall in async streaming evaluator",
      difficulty: "hard" as TaskDifficulty,
      problemStatement:
        "Long-running streaming evaluation jobs gradually exhaust worker memory when downstream sinks slow down. Bounded queue handoff currently drops cancellation signals, leaving orphaned coroutine tasks alive after client disconnects.",
      rubric: [
        "Enforces bounded queue high-water marks with clean async backpressure propagation.",
        "Cancels upstream producer tasks deterministically within 250ms of sink disconnect.",
        "Does not swallow structured timeout telemetry emitted by existing observability hooks.",
        "Regression benchmark confirms steady-state RSS below 180MB over 10k streamed items.",
      ],
      languages: ["Python"],
      verifier: "pytest tests/test_backpressure.py -v",
      files: [
        { path: "src/evaluator/stream.py", linesAdded: 52, linesRemoved: 24 },
        { path: "src/evaluator/queue.py", linesAdded: 31, linesRemoved: 15 },
        {
          path: "src/evaluator/middleware/metrics.py",
          linesAdded: 14,
          linesRemoved: 6,
        },
        { path: "tests/test_backpressure.py", linesAdded: 41, linesRemoved: 5 },
        {
          path: "benchmarks/rss_steady_state.py",
          linesAdded: 8,
          linesRemoved: 2,
        },
      ],
      tokens: 2_100_000,
      badAttempt:
        "Replaced asyncio.Queue with an unbounded deque and added a bare try/except pass around CancelledError.",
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
      languages: ["TypeScript", "CSS"],
      verifier: "npx vitest run src/diff/virtualizer.test.ts",
      files: [
        { path: "src/diff/virtualizer.ts", linesAdded: 48, linesRemoved: 22 },
        { path: "src/diff/fenwick.ts", linesAdded: 19, linesRemoved: 4 },
        { path: "src/diff/DiffPane.tsx", linesAdded: 13, linesRemoved: 9 },
        { path: "src/diff/pane.css", linesAdded: 4, linesRemoved: 2 },
        {
          path: "src/diff/virtualizer.test.ts",
          linesAdded: 35,
          linesRemoved: 4,
        },
      ],
      tokens: 1_600_000,
      badAttempt:
        "Triggered window.scrollTo inside a React useEffect after measuring every row via getBoundingClientRect.",
      humanCorrection:
        "That causes visible layout jitter on 10k-line diffs. Compute cumulative prefix heights in the existing Fenwick tree index instead of querying DOM rects.",
    },
    {
      title:
        "Harden idempotent retry state machine against duplicate webhook replays",
      difficulty: "medium" as TaskDifficulty,
      problemStatement:
        "Concurrent delivery of identical webhook events within the same millisecond window bypasses the read-then-insert idempotency guard, triggering duplicate downstream job scheduling.",
      rubric: [
        "Uses atomic upsert / unique constraint conflict handling instead of check-then-act.",
        "Returns deterministic 200 replay payloads for duplicate keys while preserving original audit timestamps.",
        "Concurrency test spawns 20 parallel deliveries and asserts exactly one job enqueued.",
      ],
      languages: ["Python", "SQL"],
      verifier: "pytest tests/test_idempotency.py -k concurrent",
      files: [
        { path: "src/webhooks/handler.py", linesAdded: 29, linesRemoved: 19 },
        {
          path: "migrations/0042_idempotency_keys_unique.sql",
          linesAdded: 11,
          linesRemoved: 0,
        },
        { path: "tests/test_idempotency.py", linesAdded: 44, linesRemoved: 8 },
      ],
      tokens: 1_300_000,
      badAttempt:
        "Added an in-memory Python set to deduplicate event IDs before hitting storage.",
      humanCorrection:
        "An in-memory set breaks across multiple worker replicas. Use an atomic INSERT ... ON CONFLICT DO NOTHING on the idempotency_keys table.",
    },
    {
      title:
        "Implement deterministic incremental cache invalidation for graph builds",
      difficulty: "frontier" as TaskDifficulty,
      problemStatement:
        "Transitive header/schema edits fail to invalidate leaf build targets when symlinked workspace paths are referenced via relative imports, causing stale test binaries to pass falsely.",
      rubric: [
        "Canonicalizes dependency graph edges before computing Merkle content hashes.",
        "Detects cyclic symlinks gracefully with actionable diagnostics instead of infinite recursion.",
        "Incremental rebuild time stays within 5% of baseline on clean cache hits.",
      ],
      languages: ["Rust", "Python"],
      verifier: "cargo test --workspace",
      files: [
        { path: "crates/graph/src/edges.rs", linesAdded: 57, linesRemoved: 23 },
        { path: "crates/graph/src/hash.rs", linesAdded: 38, linesRemoved: 17 },
        {
          path: "crates/graph/src/symlink.rs",
          linesAdded: 44,
          linesRemoved: 0,
        },
        {
          path: "crates/cli/src/diagnostics.rs",
          linesAdded: 12,
          linesRemoved: 6,
        },
        {
          path: "crates/graph/tests/invalidation.rs",
          linesAdded: 21,
          linesRemoved: 9,
        },
        { path: "tests/test_cache_graph.py", linesAdded: 20, linesRemoved: 4 },
      ],
      tokens: 2_600_000,
      badAttempt:
        "Cleared the entire build cache directory whenever any timestamp changed.",
      humanCorrection:
        "Don't nuke the whole cache. That kills incremental perf. Canonicalize paths at graph insertion and hash realpath + file digest.",
    },
  ];

  const tasks: ExtractedTask[] = [];
  const samples: BuyerSample[] = [];

  templates.forEach((tpl, idx) => {
    const source = sources[idx % sources.length];
    const repoAlias = aliasNames[idx % aliasNames.length];
    const taskId = `tsk_${listing.id.slice(-4)}_${idx + 1}`;
    const repoName = source?.name ?? "personal-project";

    tasks.push({
      id: taskId,
      repoAlias,
      projectId: source?.id ?? "",
      title: tpl.title,
      difficulty: tpl.difficulty,
      languages: tpl.languages,
      sourceAgent: listing.agents[0] ?? "claude-code",
      humanGuidanceTurns: 2 + (idx % 3),
      problemStatement: tpl.problemStatement,
      humanGuidanceRubric: tpl.rubric,
      filesChanged: tpl.files,
      tokenCount: tpl.tokens,
      estimate: taskEstimate(tpl.tokens),
      listed: false,
    });

    // Buyers only ever see a few redacted excerpts, never whole tasks.
    if (idx < 3) {
      samples.push({
        id: `smp_${taskId}`,
        taskId,
        title: tpl.title,
        difficulty: tpl.difficulty,
        language: tpl.languages[0],
        anonymizedRepoAlias: repoAlias,
        partialTrajectoryExcerpt: [
          {
            role: "user",
            excerpt: `In /workspace/${repoAlias}, ${tpl.title.toLowerCase()} without breaking existing contracts.`,
          },
          { role: "assistant", excerpt: tpl.badAttempt },
          { role: "human_correction", excerpt: tpl.humanCorrection },
          { role: "tool", excerpt: `$ ${tpl.verifier}  →  passed` },
        ],
        redactionsApplied: [
          {
            category: "repo_name",
            beforePreview: repoName,
            afterPreview: repoAlias,
          },
          {
            category: "path",
            beforePreview: `/Users/dev/code/${repoName}/src/...`,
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

/** Read the counts `surrender upload --local-preview` put in the link. */
function decodeBundleSummary(encoded: string): Partial<Listing> | null {
  try {
    const pad =
      encoded.length % 4 === 0 ? "" : "=".repeat(4 - (encoded.length % 4));
    return readBundleSummary(
      JSON.parse(atob(encoded.replace(/-/g, "+").replace(/_/g, "/") + pad)),
    );
  } catch {
    return null;
  }
}

/** A project as the CLI sends it, or as older versions of the CLI and the demo kept it. */
function readProject(raw: Record<string, unknown>): Project {
  return {
    id: String(raw.id ?? raw.repoFingerprint ?? ""),
    name: String(raw.name ?? raw.displayName ?? "project"),
    remote: ((raw.remote ?? raw.normalizedRemote) as string | null) ?? null,
    onGitHub: Boolean(raw.onGitHub),
    sessionCount: Number(raw.sessionCount ?? 0),
    tokenCount: Number(raw.tokenCount ?? 0),
    connected: Boolean(raw.connected),
  };
}

/** The summary `surrender upload --local-preview` makes: counts and project names, never session text. */
function readBundleSummary(
  raw: Record<string, unknown>,
): Partial<Listing> | null {
  try {
    const rows = raw.projects ?? raw.repos;
    const projects = Array.isArray(rows)
      ? (rows as Record<string, unknown>[]).map(readProject)
      : [];
    return {
      id: String(raw.listingId ?? `lst_${Date.now().toString(36)}`),
      sessionCount: Number(raw.sessionCount ?? 0),
      agents: Array.isArray(raw.agents) ? (raw.agents as string[]) : [],
      projects,
    };
  } catch {
    return null;
  }
}

export class MockBackend implements SurrenderApi {
  private readonly githubApiUrl: string | null;
  private readonly previewUrl: string | null;

  /**
   * `githubApiUrl` points at the local GitHub server (`make dev-github`). With it, repos are chosen
   * on the real GitHub. Without it, a page of this app stands in for GitHub.
   * `previewUrl` is where the dev server keeps what `surrender upload --local-preview` handed over.
   */
  constructor(githubApiUrl?: string, previewUrl?: string) {
    this.githubApiUrl = githubApiUrl ? githubApiUrl.replace(/\/+$/, "") : null;
    this.previewUrl = previewUrl ?? null;
  }

  /** What the CLI left with the dev server for this claim, if anything. */
  private async handedOver(
    claimToken: string,
  ): Promise<Partial<Listing> | null> {
    if (!this.previewUrl) return null;
    try {
      const res = await fetch(
        `${this.previewUrl}/${encodeURIComponent(claimToken)}`,
      );
      return res.ok ? readBundleSummary(await res.json()) : null;
    } catch {
      return null;
    }
  }

  private async askGitHub<T>(path: string, body: unknown): Promise<T> {
    let res: Response;
    try {
      res = await fetch(`${this.githubApiUrl}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
    } catch {
      throw new LocalGitHubError(
        "Can't reach surrender.AI's local server. Run `make dev-github`.",
        0,
      );
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new LocalGitHubError(
        data.error ??
          "GitHub didn't confirm the connection. Choose repos again.",
        res.status,
      );
    }
    return data;
  }

  /** What was kept for the signed-in account, to change in place. */
  private keptGitHub(state: MockState): KeptGitHub {
    state.githubAccounts ??= {};
    return (state.githubAccounts[this.me(state).id] ??= {
      authorization: null,
      connections: {},
    });
  }

  /**
   * Mark connected exactly the repos picked in one GitHub account, matched by remote. An account
   * with none of this upload's repos has nothing to add to it.
   */
  private applyGitHub(
    state: MockState,
    listing: Listing,
    found: LocalGitHubConnection,
  ): void {
    const { installationId, accountLogin } = found;
    this.keptGitHub(state).connections[installationId] = found.connection;
    const login = accountLogin.toLowerCase();
    if (!listing.projects.some((p) => githubOwner(p) === login)) return;
    const picked = new Set(found.repositories);
    connectAccount(listing, { installationId, accountLogin }, (p) =>
      picked.has(p.remote?.toLowerCase() ?? ""),
    );
    withEstimate(listing);
  }

  /** The app was removed from an account, so none of the seller's uploads can use its repos. */
  private dropGitHub(state: MockState, installationId: string): void {
    delete this.keptGitHub(state).connections[installationId];
    for (const listing of Object.values(state.listings)) {
      if (listing.ownerId !== state.currentUserId) continue;
      const gone = listing.github.filter(
        (g) => g.installationId === installationId,
      );
      if (gone.length === 0) continue;
      disconnectAccounts(listing, gone);
      withEstimate(listing);
    }
  }

  /**
   * The listing, with the repos the seller has picked on GitHub by now marked connected: from any
   * account that has the app, whether it was connected here, for another upload, or on GitHub alone.
   */
  private async syncGitHub(listingId: string): Promise<Listing> {
    const before = this.loadState();
    const kept = before.currentUserId
      ? before.githubAccounts?.[before.currentUserId]
      : undefined;
    if (!this.githubApiUrl || !kept) return this.owned(before, listingId);

    // A refusal means what was kept no longer works. Anything else, like the server being down, says nothing.
    const refused = (err: unknown) =>
      err instanceof LocalGitHubError &&
      (err.status === 404 || err.status === 401);

    let authorization = kept.authorization;
    const found: LocalGitHubConnection[] = [];
    const gone: string[] = [];
    if (authorization) {
      try {
        const all = await this.askGitHub<LocalGitHubAccounts>(
          "/v1/github/accounts",
          { authorization },
        );
        authorization = all.authorization;
        found.push(...all.connections);
      } catch (err) {
        if (refused(err)) authorization = null;
      }
    }
    // Accounts that approval doesn't reach, such as those of a second GitHub user.
    const others = Object.entries(kept.connections).filter(
      ([id]) => !found.some((f) => f.installationId === id),
    );
    await Promise.all(
      others.map(async ([installationId, connection]) => {
        try {
          found.push(
            await this.askGitHub<LocalGitHubConnection>(
              "/v1/github/installations/refresh",
              { connection },
            ),
          );
        } catch (err) {
          if (refused(err)) gone.push(installationId);
        }
      }),
    );

    // Read again: something else may have been saved while GitHub was answering.
    const state = this.loadState();
    const listing = this.owned(state, listingId);
    const now = this.keptGitHub(state);
    if (now.authorization === kept.authorization)
      now.authorization = authorization;
    for (const id of gone) this.dropGitHub(state, id);
    for (const account of found) this.applyGitHub(state, listing, account);
    this.saveState(state);
    return listing;
  }

  private loadState(): MockState {
    try {
      const old = localStorage.getItem(OLD_STATE_KEY);
      if (old) {
        localStorage.setItem(STATE_KEY, old);
        localStorage.removeItem(OLD_STATE_KEY);
      }
      const raw = localStorage.getItem(STATE_KEY);
      if (raw) {
        const state = JSON.parse(raw) as MockState;
        // Saved demo data can predate a change to what a task holds, or to how the
        // estimate is worked out.
        for (const { user } of Object.values(state.users)) {
          user.policiesAccepted ??= null;
          user.tutorialCompletedAt ??= null;
          user.quoteRequestedAt ??= null;
        }
        for (const listing of Object.values(state.listings)) {
          const old = listing as Listing & SavedBefore;
          // Agreements and the tutorial used to be kept on each upload.
          const owner = old.ownerId ? state.users[old.ownerId]?.user : null;
          if (owner) {
            owner.policiesAccepted ??= old.policiesAccepted ?? null;
            owner.tutorialCompletedAt ??= old.tutorialCompletedAt ?? null;
          }
          if (/^pending_/.test(old.status)) old.status = "pending_repos";
          // Uploads used to keep repos only, with no row for sessions run in a plain folder.
          if (!old.projects) {
            old.projects = (old.repos ?? []).map(readProject);
            const rest =
              old.sessionCount -
              old.projects.reduce((sum, p) => sum + p.sessionCount, 0);
            if (rest > 0)
              old.projects.push(
                project(
                  "p_other",
                  "Older sessions without a repo",
                  null,
                  rest,
                  0,
                ),
              );
          }
          if (old.tasks.some((t) => !t.languages || !t.filesChanged)) {
            const rebuilt = generateTasksAndSamples(old);
            for (const task of rebuilt.tasks)
              delete (task as Partial<ExtractedTask>).listed;
            old.tasks = rebuilt.tasks;
            old.buyerSamples = rebuilt.samples;
          }
          // One switch used to list every task at once.
          for (const task of old.tasks as Array<
            ExtractedTask & SavedTaskBefore
          >) {
            task.listed ??= old.allowBuyerSamples ?? false;
            task.projectId ??=
              old.projects.find((p) => p.name === task.originalRepoName)?.id ??
              "";
            // An estimate used to be one figure.
            task.estimate ??= taskEstimate(task.tokenCount);
            delete task.originalRepoName;
            delete task.estimatedValueUsd;
          }
          // A listing used to have one GitHub account at most.
          if (!Array.isArray(old.github))
            listing.github = old.github ? [old.github] : [];
          // What was kept about them belonged to the listing.
          const kept = state.githubConnections?.[listing.id];
          if (kept && old.ownerId) {
            state.githubAccounts ??= {};
            const mine = (state.githubAccounts[old.ownerId] ??= {
              authorization: null,
              connections: {},
            });
            for (const { installationId: id } of listing.github) {
              const value = typeof kept === "string" ? kept : kept[id];
              if (value) mine.connections[id] ??= value;
            }
          }
          delete old.policiesAccepted;
          delete old.tutorialCompletedAt;
          delete old.allowBuyerSamples;
          delete old.repos;
          delete old.estimatedValueUsd;
          withEstimate(old);
        }
        delete state.githubConnections;
        return state;
      }
    } catch {
      // fall through
    }
    return { users: {}, currentUserId: null, listings: {} };
  }

  private saveState(state: MockState): void {
    localStorage.setItem(STATE_KEY, JSON.stringify(state));
  }

  private findListingByClaim(
    state: MockState,
    claimToken: string,
  ): Listing | undefined {
    return Object.values(state.listings).find(
      (l) => l.claimToken === claimToken,
    );
  }

  /** A listing the signed-in user owns. Anyone else gets "not found". */
  private owned(state: MockState, listingId: string): Listing {
    const listing = state.listings[listingId];
    if (
      !listing ||
      !state.currentUserId ||
      listing.ownerId !== state.currentUserId
    ) {
      throw new Error("Listing not found.");
    }
    return listing;
  }

  private createListingForClaim(
    claimToken: string,
    summary: Partial<Listing> | null,
  ): Listing {
    const id =
      summary?.id ??
      `lst_${claimToken.replace(/[^a-zA-Z0-9]/g, "").slice(0, 8) || "demo01"}`;

    return withEstimate({
      id,
      claimToken,
      ownerId: null,
      status: "unclaimed",
      createdAt: new Date().toISOString(),
      sessionCount: summary?.sessionCount ?? 58,
      agents: summary?.agents?.length
        ? summary.agents
        : ["claude-code", "cursor", "antigravity", "codex", "grok"],
      projects: summary?.projects ?? defaultMockProjects(),
      github: [],
      tokenCount: 0,
      estimate: { lowUsd: 0, highUsd: 0 },
      processingStages: PROCESSING_STAGES.map((stage) => ({
        ...stage,
        status: "queued",
      })),
      processingEtaText: "",
      tasks: [],
      buyerSamples: [],
    });
  }

  async getCurrentUser(): Promise<User | null> {
    const state = this.loadState();
    if (!state.currentUserId) return null;
    return state.users[state.currentUserId]?.user ?? null;
  }

  async register(input: {
    name: string;
    email: string;
    password: string;
  }): Promise<User> {
    const state = this.loadState();
    const normalized = input.email.trim().toLowerCase();
    const existing = Object.values(state.users).find(
      (u) => u.user.email === normalized,
    );
    if (existing) {
      throw new Error("Try signing in with this email.");
    }
    const user: User = {
      id: `usr_${Math.random().toString(36).slice(2, 10)}`,
      name: input.name.trim() || normalized.split("@")[0],
      email: normalized,
      createdAt: new Date().toISOString(),
      policiesAccepted: null,
      tutorialCompletedAt: null,
      quoteRequestedAt: null,
    };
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
      const user: User = {
        id: `usr_${Math.random().toString(36).slice(2, 10)}`,
        name: "Demo",
        email: DEMO_GOOGLE_EMAIL,
        createdAt: new Date().toISOString(),
        policiesAccepted: null,
        tutorialCompletedAt: null,
        quoteRequestedAt: null,
      };
      // No password: this account can only be reached through Google.
      match = state.users[user.id] = { user, password: null };
    }
    state.currentUserId = match.user.id;
    this.saveState(state);
    return match.user;
  }

  async getClaimListing(
    claimToken: string,
    bundleSummary?: string | null,
  ): Promise<Listing> {
    const known = this.findListingByClaim(this.loadState(), claimToken);
    if (known) return known;
    // A short link carries no summary: the CLI left it with the dev server instead.
    const summary = bundleSummary
      ? decodeBundleSummary(bundleSummary)
      : await this.handedOver(claimToken);
    const state = this.loadState();
    let listing = this.findListingByClaim(state, claimToken);
    if (!listing) {
      listing = this.createListingForClaim(claimToken, summary);
      state.listings[listing.id] = listing;
      this.saveState(state);
    }
    return listing;
  }

  async attachClaimToCurrentUser(claimToken: string): Promise<Listing> {
    const state = this.loadState();
    if (!state.currentUserId) throw new Error("Sign in first.");
    const listing = this.findListingByClaim(state, claimToken);
    if (!listing) throw new Error("Listing not found.");
    if (listing.ownerId && listing.ownerId !== state.currentUserId) {
      throw new Error("This upload already belongs to another account.");
    }
    listing.ownerId = state.currentUserId;
    if (listing.status === "unclaimed") listing.status = "pending_repos";
    this.saveState(state);
    return listing;
  }

  async getListing(listingId: string): Promise<Listing> {
    const state = this.loadState();
    const listing = this.owned(state, listingId);
    if (listing.status === "pending_repos" || listing.status === "ready")
      return this.syncGitHub(listingId);
    return listing;
  }

  async listMyListings(): Promise<Listing[]> {
    const state = this.loadState();
    if (!state.currentUserId) return [];
    return Object.values(state.listings).filter(
      (l) => l.ownerId === state.currentUserId,
    );
  }

  /** The signed-in account's own record, to change in place. */
  private me(state: MockState): User {
    const found = state.currentUserId && state.users[state.currentUserId];
    if (!found) throw new Error("Sign in first.");
    return found.user;
  }

  private requireAgreements(state: MockState): void {
    if (!this.me(state).policiesAccepted)
      throw new Error("Accept the agreements first.");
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
      state.quoteRequests ??= {};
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
    if (!input.ownershipAttestation)
      throw new Error("Confirm you have the right to license this.");
    user.policiesAccepted = { ...input, acceptedAt: new Date().toISOString() };
    this.saveState(state);
    return user;
  }

  async getGitHubInstallUrl(listingId: string): Promise<{ url: string }> {
    const state = this.loadState();
    this.requireAgreements(state);
    this.owned(state, listingId);
    if (this.githubApiUrl) {
      return this.askGitHub<{ url: string }>(
        `/v1/listings/${encodeURIComponent(listingId)}/github/install-url`,
        { installed: !this.keptGitHub(state).authorization },
      );
    }
    return { url: `${DEMO_GITHUB_PATH}/${encodeURIComponent(listingId)}` };
  }

  /** The seller came back from the real GitHub. The local server checks it with GitHub before anything is marked. */
  private async completeRealGitHubInstall(
    result: GitHubInstallResult,
  ): Promise<Listing> {
    const state = this.loadState();
    if (!result.state || !result.code) {
      // Repos were changed from GitHub's own settings, so there is no fresh proof: ask about the accounts already kept.
      const mine = Object.values(state.listings).filter(
        (l) => l.ownerId === state.currentUserId,
      );
      const known = this.keptGitHub(state).connections;
      const listing =
        known[result.installationId ?? ""] &&
        (mine.find((l) => l.status === "pending_repos") ??
          mine.find((l) =>
            l.github.some((g) => g.installationId === result.installationId),
          ));
      if (!listing) throw new Error("Choose repos on GitHub again.");
      return this.syncGitHub(listing.id);
    }
    const confirmed = await this.askGitHub<
      LocalGitHubAccounts & { listingId: string }
    >("/v1/github/installations", result);
    const fresh = this.loadState();
    const listing = this.owned(fresh, confirmed.listingId);
    this.requireAgreements(fresh);
    this.keptGitHub(fresh).authorization = confirmed.authorization;
    for (const account of confirmed.connections)
      this.applyGitHub(fresh, listing, account);
    this.saveState(fresh);
    return listing;
  }

  async completeGitHubInstall(result: GitHubInstallResult): Promise<Listing> {
    if (this.githubApiUrl) return this.completeRealGitHubInstall(result);
    const state = this.loadState();
    // The mock's state is the listing id. The real API signs it and binds it to the user.
    const listing = this.owned(state, result.state ?? "");
    this.requireAgreements(state);

    const [prefix, ...selected] = (result.installationId ?? "").split(".");
    const owner = listing.projects
      .filter((p) => selected.includes(p.id))
      .map(githubOwner)[0];
    if (prefix !== DEMO_INSTALLATION_PREFIX || !result.installationId || !owner)
      throw new Error(
        "GitHub didn't confirm the connection. Choose repos again.",
      );

    connectAccount(
      listing,
      { installationId: result.installationId, accountLogin: owner },
      (p) => selected.includes(p.id),
    );
    withEstimate(listing);
    this.saveState(state);
    return listing;
  }

  async startProcessing(listingId: string): Promise<Listing> {
    const state = this.loadState();
    const listing = this.owned(state, listingId);
    this.requireAgreements(state);
    if (!listing.projects.some((p) => p.connected))
      throw new Error("Connect at least 1 repo first.");
    withEstimate(listing);
    listing.status = "processing";
    listing.processingStages = PROCESSING_STAGES.map((stage, i) => ({
      ...stage,
      status: i === 0 ? "completed" : i === 1 ? "running" : "queued",
    }));
    this.saveState(state);
    return listing;
  }

  async simulateProcessingComplete(listingId: string): Promise<Listing> {
    const state = this.loadState();
    const listing = this.owned(state, listingId);
    const { tasks, samples } = generateTasksAndSamples(listing);
    listing.tasks = tasks;
    listing.buyerSamples = samples;
    listing.status = "ready";
    withEstimate(listing);
    listing.processingStages = listing.processingStages.map((s) => ({
      ...s,
      status: "completed",
    }));
    this.saveState(state);
    return listing;
  }

  async setTaskListed(
    listingId: string,
    taskId: string,
    listed: boolean,
  ): Promise<Listing> {
    const state = this.loadState();
    const listing = this.owned(state, listingId);
    const task = listing.tasks.find((t) => t.id === taskId);
    if (!task) throw new Error("That task doesn't exist.");
    task.listed = listed;
    this.saveState(state);
    return listing;
  }

  private receipt(): DeletionReceipt {
    return {
      deletedAt: new Date().toISOString(),
      receiptId: `del_${Math.random().toString(36).slice(2, 10)}`,
    };
  }

  private dropListing(state: MockState, listingId: string): void {
    delete state.listings[listingId];
  }

  async deleteProject(projectId: string): Promise<DeletionReceipt> {
    const state = this.loadState();
    const userId = this.me(state).id;
    const mine = Object.values(state.listings).filter(
      (l) => l.ownerId === userId,
    );
    const target = mine
      .flatMap((l) => l.projects)
      .find((p) => p.id === projectId);
    if (!target) throw new Error("Project not found.");

    const submissions = state.bountySubmissions?.[userId] ?? {};
    for (const listing of mine) {
      const gone = listing.projects.filter((p) => sameProject(p, target));
      if (gone.length === 0) continue;
      const ids = new Set(gone.map((p) => p.id));
      const tasks = new Set(
        listing.tasks.filter((t) => ids.has(t.projectId)).map((t) => t.id),
      );
      listing.projects = listing.projects.filter((p) => !ids.has(p.id));
      listing.tasks = listing.tasks.filter((t) => !tasks.has(t.id));
      listing.buyerSamples = listing.buyerSamples.filter(
        (s) => !tasks.has(s.taskId),
      );
      listing.sessionCount -= gone.reduce((sum, p) => sum + p.sessionCount, 0);
      for (const [bountyId, submission] of Object.entries(submissions))
        if (tasks.has(submission.taskId)) delete submissions[bountyId];

      if (listing.projects.length === 0) {
        this.dropListing(state, listing.id);
        continue;
      }
      // With nothing connected and nothing built, the next step is choosing repos again.
      if (
        listing.tasks.length === 0 &&
        !listing.projects.some((p) => p.connected)
      )
        listing.status = "pending_repos";
      withEstimate(listing);
    }
    this.saveState(state);
    return this.receipt();
  }

  async deleteAccount(): Promise<DeletionReceipt> {
    const state = this.loadState();
    const userId = this.me(state).id;
    for (const listing of Object.values(state.listings))
      if (listing.ownerId === userId) this.dropListing(state, listing.id);
    delete state.bountySubmissions?.[userId];
    delete state.quoteRequests?.[userId];
    delete state.githubAccounts?.[userId];
    delete state.users[userId];
    state.currentUserId = null;
    this.saveState(state);
    return this.receipt();
  }

  /** The bounty as the signed-in seller sees it: with their submission, while its task still exists. */
  private bountyFor(state: MockState, spec: (typeof BOUNTIES)[number]): Bounty {
    const mine = state.currentUserId
      ? state.bountySubmissions?.[state.currentUserId]?.[spec.id]
      : undefined;
    const listing = mine && state.listings[mine.listingId];
    const stillThere =
      listing &&
      listing.ownerId === state.currentUserId &&
      listing.tasks.some((t) => t.id === mine.taskId);
    return { ...spec, submission: mine && stillThere ? mine : null };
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

  async submitBountyTask(bountyId: string, taskId: string): Promise<Bounty> {
    const spec = this.bountySpec(bountyId);
    const state = this.loadState();
    const userId = state.currentUserId;
    if (!userId) throw new Error("Sign in to submit a task.");
    // Only a task surrender.AI has built from the seller's own uploads can be submitted.
    const listing = Object.values(state.listings).find(
      (l) => l.ownerId === userId && l.tasks.some((t) => t.id === taskId),
    );
    const task = listing?.tasks.find((t) => t.id === taskId);
    if (!listing || !task) throw new Error("Choose one of your tasks.");
    const current = this.bountyFor(state, spec).submission;
    if (current && current.status !== "in_review")
      throw new Error("This submission has already been reviewed.");

    state.bountySubmissions ??= {};
    state.bountySubmissions[userId] ??= {};
    state.bountySubmissions[userId][spec.id] = {
      taskId,
      listingId: listing.id,
      taskTitle: task.title,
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
      ? state.bountySubmissions?.[state.currentUserId]
      : undefined;
    if (mine?.[spec.id] && mine[spec.id].status !== "in_review")
      throw new Error("This submission has already been reviewed.");
    if (mine) delete mine[spec.id];
    this.saveState(state);
    return this.bountyFor(state, spec);
  }
}
