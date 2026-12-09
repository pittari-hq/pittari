import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  GitBranch,
  Github,
  Terminal,
  XCircle,
} from "lucide-react";
import { api, IS_MOCK_MODE, type Listing, type RepoRecord } from "../api";
import { computeValuation } from "../api/mockBackend";
import { Layout } from "../components/Layout";
import { OnboardingStepper } from "../components/OnboardingStepper";
import { CopyButton } from "../components/CopyButton";

export function RepoAccessPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();

  const [listing, setListing] = useState<Listing | null>(null);
  const [busyRepo, setBusyRepo] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api
      .getListing(id)
      .then(setListing)
      .catch(() => navigate("/claim/demo"));
  }, [id, navigate]);

  const handleGrant = async (repo: RepoRecord, method: "github_oauth" | "cli_bundle") => {
    setError(null);
    setBusyRepo(repo.repoFingerprint);
    try {
      const updated = await api.grantRepoAccess(id, repo.repoFingerprint, method);
      setListing(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not grant repo access.");
    } finally {
      setBusyRepo(null);
    }
  };

  const handleCompleteCliPush = async (repo: RepoRecord) => {
    setError(null);
    setBusyRepo(repo.repoFingerprint);
    try {
      const updated = await api.completeCliRepoPush(id, repo.repoFingerprint);
      setListing(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not confirm CLI push.");
    } finally {
      setBusyRepo(null);
    }
  };

  const handleExclude = async (repo: RepoRecord) => {
    setError(null);
    setBusyRepo(repo.repoFingerprint);
    try {
      const updated = await api.excludeRepo(id, repo.repoFingerprint);
      setListing(updated);
    } finally {
      setBusyRepo(null);
    }
  };

  const handleConnectAllSafe = async () => {
    if (!listing) return;
    setError(null);
    let current = listing;
    for (const r of listing.repos) {
      if (!r.workRepoWarning && r.accessStatus !== "connected") {
        current = await api.grantRepoAccess(id, r.repoFingerprint, "github_oauth");
      }
    }
    setListing(current);
  };

  const handleStartProcessing = async () => {
    setError(null);
    setStarting(true);
    try {
      await api.startProcessing(id);
      navigate(`/listings/${id}/processing`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start processing.");
    } finally {
      setStarting(false);
    }
  };

  if (!listing) {
    return (
      <Layout>
        <div className="max-w-4xl mx-auto px-4 py-16 text-center text-sm text-stone-500">
          Loading detected repositories...
        </div>
      </Layout>
    );
  }

  const connectedRepos = listing.repos.filter((r) => r.accessStatus === "connected");
  const awaitingPush = listing.repos.filter((r) => r.accessStatus === "approved_awaiting_push");
  const liveValuation = computeValuation(listing.repos, listing.sessionCount, { connectedOnly: true });
  const potentialValuation = computeValuation(listing.repos, listing.sessionCount, { connectedOnly: false });
  const pushCmd = `pittari push-repos --listing ${listing.id} ${awaitingPush
    .map((r) => `--repo ${r.displayName}`)
    .join(" ")}`.trim();

  return (
    <Layout>
      <div className="max-w-5xl mx-auto px-4 sm:px-6 py-10">
        <OnboardingStepper currentStep={4} />

        <div className="flex flex-col md:flex-row md:items-end justify-between gap-4 mb-8">
          <div className="space-y-2 max-w-2xl">
            <div className="inline-flex items-center gap-2 text-xs font-mono text-emerald-800 bg-emerald-50 border border-emerald-200 px-3 py-1 rounded-full">
              <GitBranch className="w-3.5 h-3.5" />
              <span>Step 4 of 5 • Repository &amp; Commit History Access</span>
            </div>
            <h1 className="font-editorial text-3xl sm:text-4xl text-[#111318]">
              Approve the repositories used in your traces.
            </h1>
            <p className="text-sm text-stone-600">
              To turn your traces into verifiable RL tasks, Pittari needs read-only access to each
              repository&apos;s commit history—either via GitHub or a verified local{" "}
              <code className="text-xs bg-stone-100 px-1.5 py-0.5 rounded">git bundle</code> push.
              Exclude any employer or sensitive repositories.
            </p>
          </div>

          <button
            type="button"
            onClick={handleConnectAllSafe}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg border border-stone-300 bg-white text-xs font-medium text-[#111318] hover:bg-stone-50 transition-colors shrink-0 cursor-pointer"
          >
            <Github className="w-4 h-4" />
            <span>Grant All Personal Repos via GitHub</span>
          </button>
        </div>

        {/* Live Valuation Banner */}
        <div className="mb-6 rounded-xl bg-[#111318] text-white p-5 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
          <div>
            <div className="text-xs font-mono text-stone-400">
              Live Rough Earnings Estimate (Your 80% Net Payout)
            </div>
            {connectedRepos.length > 0 || awaitingPush.length > 0 ? (
              <>
                <div className="text-2xl sm:text-3xl font-mono font-semibold text-emerald-400 mt-0.5">
                  ${liveValuation.sellerNetMinUsd.toLocaleString()} – $
                  {liveValuation.sellerNetMaxUsd.toLocaleString()}
                </div>
                <div className="text-xs text-stone-400 mt-0.5">
                  {connectedRepos.length} of {listing.repos.length} repositories connected • Est.{" "}
                  {liveValuation.estimatedTasksMin}–{liveValuation.estimatedTasksMax} tasks
                </div>
              </>
            ) : (
              <>
                <div className="text-2xl sm:text-3xl font-mono font-semibold text-stone-300 mt-0.5">
                  $0{" "}
                  <span className="text-sm font-normal text-emerald-400">
                    (up to ${potentialValuation.sellerNetMinUsd.toLocaleString()}–$
                    {potentialValuation.sellerNetMaxUsd.toLocaleString()} with personal repos)
                  </span>
                </div>
                <div className="text-xs text-stone-400 mt-0.5">
                  0 of {listing.repos.length} repositories connected — approve repos below to unlock
                  your estimate
                </div>
              </>
            )}
          </div>

          <button
            type="button"
            disabled={connectedRepos.length === 0 || starting}
            onClick={handleStartProcessing}
            className="w-full sm:w-auto inline-flex items-center justify-center gap-2 px-5 py-3 rounded-lg bg-emerald-600 text-white text-sm font-medium hover:bg-emerald-500 disabled:opacity-40 transition-colors cursor-pointer"
          >
            <span>Calculate Estimate &amp; Process Traces</span>
            <ArrowRight className="w-4 h-4" />
          </button>
        </div>

        {error && (
          <div className="mb-6 text-xs text-red-700 bg-red-50 border border-red-200 rounded-lg p-3">
            {error}
          </div>
        )}

        {/* CLI Push Banner when any repo is awaiting CLI git bundle */}
        {awaitingPush.length > 0 && (
          <div className="mb-6 rounded-xl bg-sky-50 border border-sky-200 p-4 space-y-3">
            <div className="flex items-center justify-between gap-3">
              <div className="text-xs font-semibold text-sky-950 flex items-center gap-1.5">
                <Terminal className="w-4 h-4 text-sky-700" />
                <span>Run this command locally to push verified git bundles:</span>
              </div>
              <CopyButton text={pushCmd} />
            </div>
            <pre className="rounded-lg bg-[#111318] text-sky-200 p-3 text-xs font-mono overflow-x-auto">
              $ {pushCmd}
            </pre>
            {IS_MOCK_MODE && (
              <div className="flex flex-wrap gap-2">
                {awaitingPush.map((r) => (
                  <button
                    key={r.repoFingerprint}
                    type="button"
                    onClick={() => handleCompleteCliPush(r)}
                    className="text-xs font-medium px-3 py-1.5 rounded-md bg-sky-700 text-white hover:bg-sky-800 transition-colors cursor-pointer"
                  >
                    Simulate CLI Bundle Received: {r.displayName}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Repo Cards */}
        <div className="space-y-4">
          {listing.repos.map((repo) => {
            const isConnected = repo.accessStatus === "connected";
            const isAwaiting = repo.accessStatus === "approved_awaiting_push";
            const isExcluded = repo.accessStatus === "excluded";
            const busy = busyRepo === repo.repoFingerprint;

            return (
              <div
                key={repo.repoFingerprint}
                className={`rounded-xl bg-white border p-5 transition-all ${
                  isConnected
                    ? "border-emerald-300 shadow-2xs"
                    : repo.workRepoWarning
                      ? "border-amber-300 bg-amber-50/20"
                      : "border-stone-200"
                }`}
              >
                <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono font-semibold text-sm text-[#111318]">
                        {repo.displayName}
                      </span>
                      <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-stone-100 text-stone-700">
                        {repo.primaryLanguage}
                      </span>
                      {isConnected && (
                        <span className="inline-flex items-center gap-1 text-[11px] font-medium px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800">
                          <CheckCircle2 className="w-3 h-3" />
                          Connected ({repo.accessMethod === "github_oauth" ? "GitHub" : "CLI Bundle"})
                        </span>
                      )}
                      {isAwaiting && (
                        <span className="inline-flex items-center gap-1 text-[11px] font-medium px-2 py-0.5 rounded-full bg-sky-100 text-sky-800">
                          <Terminal className="w-3 h-3" />
                          Awaiting CLI git bundle
                        </span>
                      )}
                      {isExcluded && (
                        <span className="inline-flex items-center gap-1 text-[11px] font-medium px-2 py-0.5 rounded-full bg-stone-100 text-stone-500">
                          <XCircle className="w-3 h-3" />
                          Excluded
                        </span>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-stone-600">
                      <span>
                        <strong>{repo.sessionCount}</strong> sessions
                      </span>
                      <span>
                        <strong>{repo.correctionTurnCount}</strong> human-guidance turns
                      </span>
                      <span>
                        <strong>{repo.totalCommits}</strong> commits
                      </span>
                      <span>
                        <strong>{repo.verifiedTestSessions}</strong> verified test sessions
                      </span>
                      <span className="text-emerald-800 font-mono font-medium">
                        Est. +${repo.estimatedValueMinUsd.toLocaleString()}–$
                        {repo.estimatedValueMaxUsd.toLocaleString()}
                      </span>
                    </div>

                    {repo.workRepoWarning && (
                      <div className="inline-flex items-start gap-2 rounded-lg bg-amber-50 border border-amber-200 px-3 py-2 text-xs text-amber-950">
                        <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
                        <span>
                          <strong>Possible Work / Org Repository:</strong> {repo.workRepoReason}.
                          Excluded by default—only grant access if you own this codebase.
                        </span>
                      </div>
                    )}
                  </div>

                  {/* Actions */}
                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    {!isConnected && (
                      <>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => handleGrant(repo, "github_oauth")}
                          className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-[#111318] text-white text-xs font-medium hover:bg-stone-800 disabled:opacity-50 transition-colors cursor-pointer"
                        >
                          <Github className="w-3.5 h-3.5" />
                          <span>Grant via GitHub</span>
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => handleGrant(repo, "cli_bundle")}
                          className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-stone-300 bg-white text-stone-800 text-xs font-medium hover:bg-stone-50 disabled:opacity-50 transition-colors cursor-pointer"
                        >
                          <Terminal className="w-3.5 h-3.5" />
                          <span>Push via CLI</span>
                        </button>
                      </>
                    )}
                    {!isExcluded && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleExclude(repo)}
                        className="px-3 py-2 rounded-lg text-xs font-medium text-stone-500 hover:text-red-700 hover:bg-red-50 transition-colors cursor-pointer"
                      >
                        {isConnected ? "Revoke" : "Exclude"}
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </Layout>
  );
}
