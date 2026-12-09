import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Eye,
  EyeOff,
  GitCommitHorizontal,
  Globe,
  Lock,
  Mail,
  ShieldCheck,
  Terminal,
  Trash2,
} from "lucide-react";
import { api, type ExtractedTask, type Listing, type TaskDifficulty } from "../api";
import { useAuth } from "../context/AuthContext";
import { Layout } from "../components/Layout";
import { CopyButton } from "../components/CopyButton";

type TabId = "tasks" | "samples" | "share" | "privacy";

const DIFF_BADGE: Record<TaskDifficulty, string> = {
  frontier: "bg-purple-50 text-purple-800 border-purple-200",
  hard: "bg-amber-50 text-amber-800 border-amber-200",
  medium: "bg-sky-50 text-sky-800 border-sky-200",
};

export function DashboardPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const { user } = useAuth();

  const [listing, setListing] = useState<Listing | null>(null);
  const [tab, setTab] = useState<TabId>("tasks");
  const [diffFilter, setDiffFilter] = useState<"all" | TaskDifficulty>("all");
  const [expandedTask, setExpandedTask] = useState<string | null>(null);
  const [showRedactionDiff, setShowRedactionDiff] = useState(true);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deletedReceipt, setDeletedReceipt] = useState<{ deletedAt: string; receiptId: string } | null>(null);

  useEffect(() => {
    void api
      .getListing(id)
      .then((l) => {
        if (l.status === "processing") {
          navigate(`/listings/${l.id}/processing`, { replace: true });
          return;
        }
        setListing(l);
        if (l.tasks[0]) setExpandedTask(l.tasks[0].id);
      })
      .catch(() => navigate("/claim/demo"));
  }, [id, navigate]);

  const handleToggleShare = async (allow: boolean) => {
    const updated = await api.setBuyerLinkPermission(id, allow);
    setListing(updated);
  };

  const handleRevokeRepo = async (fp: string) => {
    const updated = await api.revokeRepoAccess(id, fp);
    setListing(updated);
  };

  const handlePermanentDelete = async () => {
    const receipt = await api.deleteListingPermanently(id);
    setDeletedReceipt(receipt);
    setListing(null);
  };

  if (deletedReceipt) {
    return (
      <Layout>
        <div className="max-w-xl mx-auto px-4 py-20 text-center space-y-5">
          <div className="w-12 h-12 rounded-full bg-emerald-100 text-emerald-700 mx-auto flex items-center justify-center">
            <CheckCircle2 className="w-6 h-6" />
          </div>
          <h1 className="font-editorial text-3xl text-[#111318]">
            Your data has been permanently deleted.
          </h1>
          <p className="text-sm text-stone-600 leading-relaxed">
            All trace bundles, repository commits, extracted tasks, and buyer links associated with
            this listing have been purged.
          </p>
          <div className="rounded-lg bg-white border border-stone-200 p-3 text-xs font-mono text-stone-600">
            Deletion Receipt: {deletedReceipt.receiptId} • {deletedReceipt.deletedAt}
          </div>
          <Link
            to="/"
            className="inline-flex items-center gap-2 px-5 py-2.5 rounded-lg bg-[#111318] text-white text-sm font-medium hover:bg-stone-800 transition-colors"
          >
            Return Home
          </Link>
        </div>
      </Layout>
    );
  }

  if (!listing) {
    return (
      <Layout>
        <div className="max-w-4xl mx-auto px-4 py-16 text-center text-sm text-stone-500">
          Loading your listing dashboard...
        </div>
      </Layout>
    );
  }

  const buyerUrl = `${window.location.origin}/l/${listing.buyerSlug}`;
  const connectedRepos = listing.repos.filter((r) => r.accessStatus === "connected");
  const filteredTasks: ExtractedTask[] =
    diffFilter === "all" ? listing.tasks : listing.tasks.filter((t) => t.difficulty === diffFilter);

  return (
    <Layout>
      <div className="max-w-6xl mx-auto px-4 sm:px-6 py-10 space-y-6">
        {/* Email Ready Banner */}
        {listing.notificationEmailSentAt && (
          <div className="rounded-xl bg-emerald-50 border border-emerald-200 px-4 py-3 flex flex-wrap items-center justify-between gap-2 text-xs text-emerald-950">
            <div className="flex items-center gap-2">
              <Mail className="w-4 h-4 text-emerald-700 shrink-0" />
              <span>
                <strong>Processing complete!</strong> Notification sent to{" "}
                <span className="font-mono">{user?.email || "your email"}</span>. Review your tasks
                and anonymized buyer samples below.
              </span>
            </div>
            <span className="font-mono text-[11px] text-emerald-700">80% payout within 7 days of sale</span>
          </div>
        )}

        {/* Header + KPI Strip */}
        <div className="flex flex-col lg:flex-row lg:items-end justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <span className="text-xs font-mono text-stone-500">Listing {listing.id}</span>
              <span
                className={`inline-flex items-center gap-1 text-[11px] font-medium px-2.5 py-0.5 rounded-full border ${
                  listing.allowBuyerLink
                    ? "bg-emerald-50 text-emerald-800 border-emerald-200"
                    : "bg-stone-100 text-stone-700 border-stone-200"
                }`}
              >
                {listing.allowBuyerLink ? (
                  <>
                    <Globe className="w-3 h-3" /> Buyer Sample Link Active
                  </>
                ) : (
                  <>
                    <Lock className="w-3 h-3" /> Private — Not Shared Yet
                  </>
                )}
              </span>
            </div>
            <h1 className="font-editorial text-3xl sm:text-4xl text-[#111318]">
              Your Extracted RL Tasks &amp; Buyer Listing
            </h1>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <div className="rounded-xl bg-white border border-stone-200 px-4 py-3">
              <div className="text-[11px] text-stone-500">Tasks Created</div>
              <div className="text-xl font-mono font-semibold text-[#111318]">
                {listing.tasks.length}
              </div>
            </div>
            <div className="rounded-xl bg-white border border-stone-200 px-4 py-3">
              <div className="text-[11px] text-stone-500">Approved Repos</div>
              <div className="text-xl font-mono font-semibold text-[#111318]">
                {connectedRepos.length}
              </div>
            </div>
            <div className="rounded-xl bg-[#111318] text-white px-4 py-3">
              <div className="text-[11px] text-stone-400">Est. Net (80%)</div>
              <div className="text-lg font-mono font-semibold text-emerald-400 whitespace-nowrap">
                ${listing.valuation.sellerNetMinUsd.toLocaleString()}–$
                {listing.valuation.sellerNetMaxUsd.toLocaleString()}
              </div>
            </div>
          </div>
        </div>

        {/* Tabs */}
        <div className="border-b border-stone-200 flex items-center gap-1 overflow-x-auto">
          {(
            [
              { id: "tasks", label: `Extracted Tasks (${listing.tasks.length})` },
              { id: "samples", label: `Buyer Sample Preview (${listing.buyerSamples.length})` },
              {
                id: "share",
                label: `Share With Buyers${listing.inquiries.length ? ` (${listing.inquiries.length})` : ""}`,
              },
              { id: "privacy", label: "Privacy & Delete Data" },
            ] as Array<{ id: TabId; label: string }>
          ).map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={`px-4 py-2.5 text-xs font-medium border-b-2 whitespace-nowrap transition-colors cursor-pointer ${
                tab === t.id
                  ? "border-[#111318] text-[#111318]"
                  : "border-transparent text-stone-500 hover:text-stone-800"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        {/* TAB 1: Extracted Tasks */}
        {tab === "tasks" && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="text-xs text-stone-600">
                Each task combines your real problem statement, git base commit, human-guidance
                corrections as rubric criteria, and captured test verifiers.
              </p>
              <div className="flex items-center gap-1.5">
                {(["all", "frontier", "hard", "medium"] as const).map((f) => (
                  <button
                    key={f}
                    type="button"
                    onClick={() => setDiffFilter(f)}
                    className={`px-2.5 py-1 rounded-md text-xs font-medium capitalize transition-colors cursor-pointer ${
                      diffFilter === f
                        ? "bg-[#111318] text-white"
                        : "bg-white border border-stone-200 text-stone-600 hover:bg-stone-50"
                    }`}
                  >
                    {f}
                  </button>
                ))}
              </div>
            </div>

            {filteredTasks.map((task) => {
              const open = expandedTask === task.id;
              return (
                <div
                  key={task.id}
                  className="rounded-xl bg-white border border-stone-200 overflow-hidden shadow-2xs"
                >
                  <button
                    type="button"
                    onClick={() => setExpandedTask(open ? null : task.id)}
                    className="w-full p-5 text-left flex items-start justify-between gap-4 hover:bg-stone-50/50 transition-colors cursor-pointer"
                  >
                    <div className="space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`text-[11px] font-mono uppercase px-2 py-0.5 rounded border ${DIFF_BADGE[task.difficulty]}`}
                        >
                          {task.difficulty}
                        </span>
                        <span className="text-xs font-mono text-stone-500">
                          {task.primaryLanguage} • {task.sourceAgent}
                        </span>
                        <span className="text-xs font-mono text-emerald-700">
                          {task.originalRepoName} → {task.repoAlias}
                        </span>
                      </div>
                      <h3 className="font-semibold text-sm sm:text-base text-[#111318]">
                        {task.title}
                      </h3>
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-stone-500 font-mono">
                        <span className="inline-flex items-center gap-1">
                          <GitCommitHorizontal className="w-3.5 h-3.5" />
                          base {task.baseCommitShort} ({task.commitsInTask} commits)
                        </span>
                        <span>{task.humanGuidanceTurns} human-guidance turns</span>
                        <span>
                          {task.filesTouched} files (+{task.linesAdded}/-{task.linesRemoved})
                        </span>
                        <span className="text-emerald-800 font-semibold">
                          ~${task.estimatedTaskValueUsd} est. task value
                        </span>
                      </div>
                    </div>
                    {open ? (
                      <ChevronUp className="w-4 h-4 text-stone-400 shrink-0 mt-1" />
                    ) : (
                      <ChevronDown className="w-4 h-4 text-stone-400 shrink-0 mt-1" />
                    )}
                  </button>

                  {open && (
                    <div className="px-5 pb-5 pt-2 border-t border-stone-100 space-y-4 text-xs">
                      <div>
                        <div className="font-semibold text-stone-700 mb-1">
                          Synthesized Task Prompt
                        </div>
                        <p className="text-stone-600 leading-relaxed bg-stone-50 rounded-lg p-3 border border-stone-100">
                          {task.problemStatement}
                        </p>
                      </div>

                      <div className="grid md:grid-cols-2 gap-4">
                        <div>
                          <div className="font-semibold text-stone-700 mb-1.5">
                            Human-Guidance Grading Rubric
                          </div>
                          <ul className="space-y-1.5 bg-amber-50/50 border border-amber-200/70 rounded-lg p-3 text-stone-700">
                            {task.humanGuidanceRubric.map((item) => (
                              <li key={item} className="flex items-start gap-2">
                                <span className="text-amber-700 font-bold">✓</span>
                                <span>{item}</span>
                              </li>
                            ))}
                          </ul>
                        </div>

                        <div>
                          <div className="font-semibold text-stone-700 mb-1.5 flex items-center gap-1.5">
                            <Terminal className="w-3.5 h-3.5" />
                            <span>Extracted Automated Verifier Commands</span>
                          </div>
                          <div className="rounded-lg bg-[#111318] text-emerald-300 font-mono p-3 space-y-1.5">
                            {task.verifierCommands.map((cmd) => (
                              <div key={cmd}>$ {cmd}</div>
                            ))}
                          </div>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {/* TAB 2: Anonymized Buyer Samples */}
        {tab === "samples" && (
          <div className="space-y-4">
            <div className="rounded-xl bg-emerald-50 border border-emerald-200 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="flex items-start gap-2.5 text-xs text-emerald-950">
                <ShieldCheck className="w-4.5 h-4.5 text-emerald-700 shrink-0 mt-0.5" />
                <span>
                  This is the <strong>exact partial, anonymized view</strong> prospective AI lab
                  buyers see—never your full repository, raw paths, emails, or personal identity.
                </span>
              </div>
              <button
                type="button"
                onClick={() => setShowRedactionDiff((v) => !v)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-white border border-emerald-300 text-xs font-medium text-emerald-900 hover:bg-emerald-100/50 shrink-0 cursor-pointer"
              >
                {showRedactionDiff ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                <span>{showRedactionDiff ? "Hide Redaction Audit" : "Show Redaction Audit"}</span>
              </button>
            </div>

            {listing.buyerSamples.map((sample) => (
              <div
                key={sample.id}
                className="rounded-xl bg-white border border-stone-200 p-5 space-y-4 shadow-2xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="space-y-1">
                    <div className="flex items-center gap-2">
                      <span
                        className={`text-[11px] font-mono uppercase px-2 py-0.5 rounded border ${DIFF_BADGE[sample.difficulty]}`}
                      >
                        {sample.difficulty}
                      </span>
                      <span className="text-xs font-mono text-stone-500">
                        {sample.language} • alias: {sample.anonymizedRepoAlias}
                      </span>
                    </div>
                    <h3 className="font-semibold text-sm text-[#111318]">{sample.title}</h3>
                  </div>
                  <span className="text-[11px] font-mono px-2.5 py-1 rounded bg-stone-100 text-stone-600">
                    Partial Sample Only
                  </span>
                </div>

                <p className="text-xs text-stone-600 bg-stone-50 rounded-lg p-3 border border-stone-100 leading-relaxed">
                  {sample.partialPromptExcerpt}
                </p>

                <div className="space-y-2">
                  {sample.partialTrajectoryExcerpt.map((turn, idx) => (
                    <div
                      key={idx}
                      className={`rounded-lg p-3 text-xs border ${
                        turn.role === "human_correction"
                          ? "bg-amber-50/70 border-amber-200"
                          : turn.role === "tool"
                            ? "bg-[#111318] text-emerald-300 border-stone-800 font-mono"
                            : "bg-stone-50 border-stone-200/70"
                      }`}
                    >
                      <div
                        className={`text-[11px] font-semibold mb-0.5 ${
                          turn.role === "tool" ? "text-stone-400" : "text-stone-700"
                        }`}
                      >
                        {turn.label}
                      </div>
                      <div>{turn.excerpt}</div>
                    </div>
                  ))}
                </div>

                {showRedactionDiff && (
                  <div className="pt-3 border-t border-stone-100">
                    <div className="text-[11px] font-mono uppercase tracking-wider text-stone-500 mb-2">
                      Redaction &amp; Aliasing Audit (Visible Only to You)
                    </div>
                    <div className="grid sm:grid-cols-2 gap-2">
                      {sample.redactionsApplied.map((r, i) => (
                        <div
                          key={i}
                          className="rounded-lg bg-stone-50 border border-stone-200/70 px-3 py-2 text-[11px] font-mono flex items-center justify-between gap-2"
                        >
                          <span className="line-through text-red-700/80 truncate">
                            {r.beforePreview}
                          </span>
                          <span className="text-stone-400">→</span>
                          <span className="text-emerald-800 font-semibold truncate">
                            {r.afterPreview}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}

        {/* TAB 3: Share With Buyers */}
        {tab === "share" && (
          <div className="space-y-5">
            <div className="rounded-xl bg-white border border-stone-200 p-6 space-y-5 shadow-2xs">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                <div className="space-y-1 max-w-xl">
                  <h2 className="font-semibold text-base text-[#111318]">
                    Explicit Buyer Sharing Permission
                  </h2>
                  <p className="text-xs text-stone-600 leading-relaxed">
                    Your listing is <strong>never</strong> shared with third parties until you turn
                    this switch on. When enabled, anyone with your link can inspect only your
                    partial anonymized samples and submit purchase inquiries through Pittari—without
                    ever seeing your identity.
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={listing.allowBuyerLink}
                  onClick={() => handleToggleShare(!listing.allowBuyerLink)}
                  className={`inline-flex items-center gap-2 px-4 py-2.5 rounded-lg text-xs font-semibold transition-colors shrink-0 cursor-pointer ${
                    listing.allowBuyerLink
                      ? "bg-emerald-700 text-white hover:bg-emerald-800"
                      : "bg-[#111318] text-white hover:bg-stone-800"
                  }`}
                >
                  {listing.allowBuyerLink ? (
                    <>
                      <Globe className="w-4 h-4" />
                      <span>Buyer Link Enabled (Click to Pause)</span>
                    </>
                  ) : (
                    <>
                      <Lock className="w-4 h-4" />
                      <span>Enable Blinded Buyer Link</span>
                    </>
                  )}
                </button>
              </div>

              {listing.allowBuyerLink && (
                <div className="rounded-xl bg-emerald-50/70 border border-emerald-200 p-4 space-y-3">
                  <div className="text-xs font-medium text-emerald-950">
                    Shareable Buyer Listing Link (Blinded — Zero Seller PII)
                  </div>
                  <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
                    <input
                      type="text"
                      readOnly
                      value={buyerUrl}
                      className="flex-1 px-3 py-2 rounded-lg bg-white border border-emerald-300 font-mono text-xs text-stone-800"
                    />
                    <CopyButton text={buyerUrl} label="Copy Buyer Link" />
                    <Link
                      to={`/l/${listing.buyerSlug}`}
                      className="inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-lg bg-[#111318] text-white text-xs font-medium hover:bg-stone-800 transition-colors"
                    >
                      <span>Open Buyer View</span>
                      <ExternalLink className="w-3.5 h-3.5" />
                    </Link>
                  </div>
                </div>
              )}
            </div>

            {/* Incoming Buyer Inquiries */}
            <div className="rounded-xl bg-white border border-stone-200 p-6 space-y-3">
              <h3 className="font-semibold text-sm text-[#111318]">
                Buyer Inquiries &amp; Offers ({listing.inquiries.length})
              </h3>
              {listing.inquiries.length === 0 ? (
                <p className="text-xs text-stone-500">
                  No buyer inquiries yet. Enable your buyer link above or open the Buyer Preview to
                  test submitting an offer.
                </p>
              ) : (
                <div className="space-y-2.5">
                  {listing.inquiries.map((inq) => (
                    <div
                      key={inq.id}
                      className="rounded-lg bg-stone-50 border border-stone-200 p-3.5 text-xs space-y-1"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-[#111318]">{inq.organization}</span>
                        <span className="font-mono text-[11px] text-stone-500">
                          {new Date(inq.createdAt).toLocaleString()}
                        </span>
                      </div>
                      <p className="text-stone-600">{inq.offerNote}</p>
                      <div className="text-[11px] text-emerald-700 font-medium">
                        Brokered by Pittari — your identity remains shielded during negotiation.
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}

        {/* TAB 4: Privacy & Delete Data */}
        {tab === "privacy" && (
          <div className="space-y-5">
            <div className="rounded-xl bg-white border border-stone-200 p-6 space-y-4">
              <h2 className="font-semibold text-sm text-[#111318]">Connected Repositories</h2>
              <div className="space-y-2.5">
                {listing.repos.map((r) => (
                  <div
                    key={r.repoFingerprint}
                    className="flex items-center justify-between gap-3 rounded-lg border border-stone-200 px-4 py-3 text-xs"
                  >
                    <div>
                      <span className="font-mono font-semibold text-[#111318]">
                        {r.displayName}
                      </span>
                      <span className="ml-2 text-stone-500">
                        ({r.totalCommits} commits • {r.accessStatus})
                      </span>
                    </div>
                    {r.accessStatus === "connected" && (
                      <button
                        type="button"
                        onClick={() => handleRevokeRepo(r.repoFingerprint)}
                        className="px-3 py-1 rounded-md border border-stone-200 text-stone-700 hover:bg-red-50 hover:text-red-700 hover:border-red-200 transition-colors cursor-pointer"
                      >
                        Revoke Repo Access
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>

            <div className="rounded-xl bg-red-50/70 border border-red-200 p-6 space-y-4">
              <div className="flex items-start gap-3">
                <Trash2 className="w-5 h-5 text-red-700 shrink-0 mt-0.5" />
                <div className="space-y-1">
                  <h2 className="font-semibold text-sm text-red-950">
                    Permanently Delete All Listing Data
                  </h2>
                  <p className="text-xs text-red-900/90 leading-relaxed max-w-2xl">
                    You can delete your data at any time. This immediately purges all uploaded
                    traces, git repo bundles, extracted tasks, and buyer samples, and disables your
                    shareable buyer link.
                  </p>
                </div>
              </div>

              {!confirmDelete ? (
                <button
                  type="button"
                  onClick={() => setConfirmDelete(true)}
                  className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-red-700 text-white text-xs font-medium hover:bg-red-800 transition-colors cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  <span>Delete My Data Permanently</span>
                </button>
              ) : (
                <div className="flex flex-wrap items-center gap-3 pt-1">
                  <button
                    type="button"
                    onClick={handlePermanentDelete}
                    className="px-4 py-2 rounded-lg bg-red-700 text-white text-xs font-semibold hover:bg-red-800 transition-colors cursor-pointer"
                  >
                    Yes, Permanently Purge Everything
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmDelete(false)}
                    className="px-4 py-2 rounded-lg border border-stone-300 bg-white text-xs font-medium text-stone-700 hover:bg-stone-50 cursor-pointer"
                  >
                    Cancel
                  </button>
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </Layout>
  );
}
