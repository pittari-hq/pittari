import React, { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { CheckCircle2, Lock, Send, ShieldCheck } from "lucide-react";
import { api, type PublicBuyerListing, type TaskDifficulty } from "../api";
import { Layout } from "../components/Layout";

const DIFF_BADGE: Record<TaskDifficulty, string> = {
  frontier: "bg-purple-50 text-purple-800 border-purple-200",
  hard: "bg-amber-50 text-amber-800 border-amber-200",
  medium: "bg-sky-50 text-sky-800 border-sky-200",
};

export function BuyerListingPage() {
  const { slug = "" } = useParams();
  const [data, setData] = useState<PublicBuyerListing | null | undefined>(undefined);
  const [org, setOrg] = useState("");
  const [email, setEmail] = useState("");
  const [note, setNote] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api.getPublicBuyerListing(slug).then(setData);
  }, [slug]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.submitBuyerInquiry(slug, {
        organization: org,
        contactEmail: email,
        offerNote: note,
      });
      setSubmitted(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not submit inquiry.");
    }
  };

  if (data === undefined) {
    return (
      <Layout buyerMode>
        <div className="max-w-4xl mx-auto px-4 py-20 text-center text-sm text-stone-500">
          Loading anonymized dataset showcase...
        </div>
      </Layout>
    );
  }

  if (data === null) {
    return (
      <Layout buyerMode>
        <div className="max-w-xl mx-auto px-4 py-20 text-center space-y-4">
          <div className="w-12 h-12 rounded-full bg-stone-100 text-stone-500 mx-auto flex items-center justify-center">
            <Lock className="w-5 h-5" />
          </div>
          <h1 className="font-editorial text-3xl text-[#111318]">Listing Unavailable</h1>
          <p className="text-sm text-stone-600">
            This dataset listing is currently private, paused by its contributor, or has been
            permanently deleted.
          </p>
          <Link
            to="/"
            className="inline-flex px-4 py-2 rounded-lg bg-[#111318] text-white text-xs font-medium"
          >
            Back to Pittari
          </Link>
        </div>
      </Layout>
    );
  }

  return (
    <Layout buyerMode>
      <div className="max-w-6xl mx-auto px-4 sm:px-6 py-10 space-y-8">
        {/* Blinded Dataset Header */}
        <div className="rounded-2xl bg-[#111318] text-white p-6 sm:p-8 space-y-6 shadow-xl">
          <div className="flex flex-col md:flex-row md:items-start justify-between gap-4">
            <div className="space-y-2">
              <div className="inline-flex items-center gap-2 text-xs font-mono text-emerald-400">
                <ShieldCheck className="w-4 h-4" />
                <span>{data.contributorBadge} • Identity Shielded by Pittari</span>
              </div>
              <h1 className="font-editorial text-3xl sm:text-4xl">
                Interactive RL Coding Task Dataset ({data.totalTasks} Verified Tasks)
              </h1>
              <p className="text-xs sm:text-sm text-stone-300 max-w-2xl leading-relaxed">
                Real-world, multi-turn software engineering trajectories paired with commit-level
                reproducible environments, developer course-correction rubrics, and automated
                verifiers.
              </p>
            </div>
            <div className="rounded-xl bg-stone-900 border border-stone-800 p-4 text-xs space-y-1.5 shrink-0">
              <div className="text-stone-400 font-mono">Difficulty Mix</div>
              <div className="flex items-center gap-3 font-mono">
                <span className="text-purple-300">Frontier: {data.difficultyBreakdown.frontier}</span>
                <span className="text-amber-300">Hard: {data.difficultyBreakdown.hard}</span>
                <span className="text-sky-300">Medium: {data.difficultyBreakdown.medium}</span>
              </div>
            </div>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-4 border-t border-stone-800">
            <div className="rounded-lg bg-stone-900/80 p-3 border border-stone-800">
              <div className="text-[11px] text-stone-400">Languages</div>
              <div className="text-sm font-mono font-semibold mt-0.5">
                {data.languages.join(", ")}
              </div>
            </div>
            <div className="rounded-lg bg-stone-900/80 p-3 border border-stone-800">
              <div className="text-[11px] text-stone-400">Avg. Human Steering</div>
              <div className="text-sm font-mono font-semibold text-amber-300 mt-0.5">
                {data.avgHumanGuidanceTurns} turns / task
              </div>
            </div>
            <div className="rounded-lg bg-stone-900/80 p-3 border border-stone-800">
              <div className="text-[11px] text-stone-400">Automated Verifiers</div>
              <div className="text-sm font-mono font-semibold text-emerald-400 mt-0.5">
                {data.verifierCoveragePct}% coverage
              </div>
            </div>
            <div className="rounded-lg bg-stone-900/80 p-3 border border-stone-800">
              <div className="text-[11px] text-stone-400">Commits Indexed</div>
              <div className="text-sm font-mono font-semibold mt-0.5">
                {data.totalCommitsIndexed} commits
              </div>
            </div>
          </div>
        </div>

        <div className="grid lg:grid-cols-12 gap-8 items-start">
          {/* Partial Anonymized Samples */}
          <div className="lg:col-span-8 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="font-semibold text-base text-[#111318]">
                Partial Anonymized Task Samples ({data.samples.length} of {data.totalTasks})
              </h2>
              <span className="text-xs font-mono text-stone-500">
                PII, secrets &amp; repo names scrubbed
              </span>
            </div>

            {data.samples.map((s) => (
              <div
                key={s.id}
                className="rounded-xl bg-white border border-stone-200 p-5 space-y-3.5 shadow-2xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span
                      className={`text-[11px] font-mono uppercase px-2 py-0.5 rounded border ${DIFF_BADGE[s.difficulty]}`}
                    >
                      {s.difficulty}
                    </span>
                    <span className="text-xs font-mono text-stone-500">
                      {s.language} • {s.anonymizedRepoAlias}
                    </span>
                  </div>
                  <span className="text-[11px] font-mono text-stone-500">{s.verifierSummary}</span>
                </div>

                <h3 className="font-semibold text-sm text-[#111318]">{s.title}</h3>
                <p className="text-xs text-stone-600 leading-relaxed">{s.partialPromptExcerpt}</p>

                <div className="space-y-2">
                  {s.partialTrajectoryExcerpt.map((t, idx) => (
                    <div
                      key={idx}
                      className={`rounded-lg p-3 text-xs border ${
                        t.role === "human_correction"
                          ? "bg-amber-50/70 border-amber-200"
                          : t.role === "tool"
                            ? "bg-[#111318] text-emerald-300 border-stone-800 font-mono"
                            : "bg-stone-50 border-stone-200/70"
                      }`}
                    >
                      <div
                        className={`text-[11px] font-semibold mb-0.5 ${
                          t.role === "tool" ? "text-stone-400" : "text-stone-700"
                        }`}
                      >
                        {t.label}
                      </div>
                      <div>{t.excerpt}</div>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>

          {/* Buyer Inquiry / Offer Form */}
          <div className="lg:col-span-4 space-y-4">
            <div className="rounded-2xl bg-white border border-stone-200 p-6 shadow-sm space-y-4 sticky top-20">
              <h2 className="font-semibold text-base text-[#111318]">
                License or Evaluate Full Dataset
              </h2>
              <p className="text-xs text-stone-600 leading-relaxed">
                Pittari serves as merchant of record and licensing counterparty. Request a blinded
                evaluation sandbox or submit a purchase inquiry below.
              </p>

              <ul className="space-y-1.5 text-[11px] text-stone-600 border-y border-stone-100 py-3">
                {data.licenseHighlights.map((h) => (
                  <li key={h} className="flex items-start gap-1.5">
                    <span className="text-emerald-600 font-bold">✓</span>
                    <span>{h}</span>
                  </li>
                ))}
              </ul>

              {submitted ? (
                <div className="rounded-xl bg-emerald-50 border border-emerald-200 p-4 text-xs text-emerald-950 space-y-1.5">
                  <div className="flex items-center gap-1.5 font-semibold">
                    <CheckCircle2 className="w-4 h-4 text-emerald-700" />
                    <span>Inquiry Submitted to Pittari</span>
                  </div>
                  <p>
                    Our licensing team has logged your inquiry and notified the contributor without
                    exposing personal identities.
                  </p>
                </div>
              ) : (
                <form onSubmit={handleSubmit} className="space-y-3">
                  <div>
                    <label
                      htmlFor="buyer-org"
                      className="block text-xs font-medium text-stone-700 mb-1"
                    >
                      AI Lab / Organization
                    </label>
                    <input
                      id="buyer-org"
                      type="text"
                      required
                      value={org}
                      onChange={(e) => setOrg(e.target.value)}
                      placeholder="Frontier Research Lab"
                      className="w-full px-3 py-2 rounded-lg border border-stone-300 text-xs focus:outline-none focus:ring-2 focus:ring-emerald-600/30"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="buyer-email"
                      className="block text-xs font-medium text-stone-700 mb-1"
                    >
                      Work Email
                    </label>
                    <input
                      id="buyer-email"
                      type="email"
                      required
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      placeholder="data-team@lab.ai"
                      className="w-full px-3 py-2 rounded-lg border border-stone-300 text-xs focus:outline-none focus:ring-2 focus:ring-emerald-600/30"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="buyer-note"
                      className="block text-xs font-medium text-stone-700 mb-1"
                    >
                      Evaluation / Offer Details
                    </label>
                    <textarea
                      id="buyer-note"
                      required
                      rows={3}
                      value={note}
                      onChange={(e) => setNote(e.target.value)}
                      placeholder="Interested in non-exclusive post-training license for all verified Rust + Python RL tasks..."
                      className="w-full px-3 py-2 rounded-lg border border-stone-300 text-xs focus:outline-none focus:ring-2 focus:ring-emerald-600/30"
                    />
                  </div>
                  {error && (
                    <div className="text-xs text-red-700 bg-red-50 border border-red-200 rounded-lg p-2.5">
                      {error}
                    </div>
                  )}
                  <button
                    type="submit"
                    className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-lg bg-[#111318] text-white text-xs font-medium hover:bg-stone-800 transition-colors cursor-pointer"
                  >
                    <Send className="w-3.5 h-3.5" />
                    <span>Request Full Dataset / Make Offer</span>
                  </button>
                </form>
              )}
            </div>
          </div>
        </div>
      </div>
    </Layout>
  );
}
