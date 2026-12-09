import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { motion } from "framer-motion";
import {
  CheckCircle2,
  Clock,
  FastForward,
  Loader2,
  Mail,
  Sparkles,
  TrendingUp,
} from "lucide-react";
import { api, IS_MOCK_MODE, type Listing } from "../api";
import { useAuth } from "../context/AuthContext";
import { Layout } from "../components/Layout";
import { OnboardingStepper } from "../components/OnboardingStepper";

export function ProcessingPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const { user } = useAuth();

  const [listing, setListing] = useState<Listing | null>(null);
  const [simulating, setSimulating] = useState(false);

  useEffect(() => {
    void api
      .getListing(id)
      .then((l) => {
        if (l.status === "ready") {
          navigate(`/listings/${l.id}`, { replace: true });
        } else {
          setListing(l);
        }
      })
      .catch(() => navigate("/claim/demo"));
  }, [id, navigate]);

  const handleSimulateFinish = async () => {
    setSimulating(true);
    try {
      await api.simulateProcessingComplete(id);
      navigate(`/listings/${id}`);
    } finally {
      setSimulating(false);
    }
  };

  if (!listing) {
    return (
      <Layout>
        <div className="max-w-4xl mx-auto px-4 py-16 text-center text-sm text-stone-500">
          Calculating rough earnings estimate...
        </div>
      </Layout>
    );
  }

  const v = listing.valuation;

  return (
    <Layout>
      <div className="max-w-4xl mx-auto px-4 sm:px-6 py-10 space-y-8">
        <OnboardingStepper currentStep={5} />

        {/* Hero Estimate Card */}
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          className="rounded-2xl bg-[#111318] text-white p-6 sm:p-8 shadow-xl space-y-6"
        >
          <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-4">
            <div className="space-y-1.5">
              <div className="inline-flex items-center gap-1.5 text-xs font-mono text-emerald-400">
                <TrendingUp className="w-4 h-4" />
                <span>Rough Earnings Estimate (Your 80% Net Payout)</span>
              </div>
              <div className="text-4xl sm:text-5xl font-mono font-semibold tracking-tight text-white">
                ${v.sellerNetMinUsd.toLocaleString()} – ${v.sellerNetMaxUsd.toLocaleString()}
              </div>
              <p className="text-xs text-stone-400">
                Estimated gross sale value: ${v.grossMinUsd.toLocaleString()}–$
                {v.grossMaxUsd.toLocaleString()} • Pittari takes 20% upon sale • You receive 80%
                within 7 days.
              </p>
            </div>
            <div className="rounded-xl bg-stone-900 border border-stone-800 px-4 py-3 text-right shrink-0">
              <div className="text-[11px] text-stone-400">Projected Yield</div>
              <div className="text-xl font-mono font-semibold text-emerald-400">
                {v.estimatedTasksMin}–{v.estimatedTasksMax} tasks
              </div>
              <div className="text-[11px] text-stone-400">
                from {v.qualifyingSessions} high-signal sessions
              </div>
            </div>
          </div>

          {/* Factor Breakdown */}
          <div className="grid sm:grid-cols-2 gap-3 pt-4 border-t border-stone-800">
            {v.factors.map((f) => (
              <div
                key={f.label}
                className="rounded-lg bg-stone-900/80 border border-stone-800 p-3 flex items-start justify-between gap-3"
              >
                <div>
                  <div className="text-xs font-medium text-stone-100">{f.label}</div>
                  <div className="text-[11px] text-stone-400 mt-0.5">{f.detail}</div>
                </div>
                <span className="text-xs font-mono font-semibold px-2 py-0.5 rounded bg-emerald-950 text-emerald-300 border border-emerald-800/70 shrink-0">
                  {f.multiplier}
                </span>
              </div>
            ))}
          </div>
        </motion.div>

        {/* Email Notice */}
        <div className="rounded-xl bg-emerald-50 border border-emerald-200 p-5 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
          <div className="flex items-start gap-3">
            <Mail className="w-5 h-5 text-emerald-700 shrink-0 mt-0.5" />
            <div className="space-y-1">
              <h2 className="text-sm font-semibold text-emerald-950">
                Your traces &amp; repos are now processing — nothing else needed from you.
              </h2>
              <p className="text-xs text-emerald-900/90 leading-relaxed">
                We&apos;ll send an email to{" "}
                <strong className="font-mono">{user?.email || "your account email"}</strong> as soon
                as your RL tasks and anonymized buyer samples are ready ({listing.processingEtaText}
                ). Nothing will be shared with buyers until you review and approve them.
              </p>
            </div>
          </div>
        </div>

        {/* Processing Pipeline Stages */}
        <div className="rounded-2xl bg-white border border-stone-200 p-6 space-y-4 shadow-2xs">
          <div className="flex items-center justify-between">
            <h3 className="font-semibold text-sm text-[#111318] flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-emerald-700" />
              <span>Automated Task Extraction &amp; Anonymization Pipeline</span>
            </h3>
            <span className="text-xs font-mono text-amber-700 bg-amber-50 border border-amber-200 px-2.5 py-0.5 rounded-full">
              Processing in background
            </span>
          </div>

          <ol className="space-y-3">
            {listing.processingStages.map((stage) => (
              <li
                key={stage.key}
                className="flex items-start gap-3 rounded-lg border border-stone-100 bg-stone-50/70 p-3.5"
              >
                {stage.status === "completed" ? (
                  <CheckCircle2 className="w-4.5 h-4.5 text-emerald-600 shrink-0 mt-0.5" />
                ) : stage.status === "running" ? (
                  <Loader2 className="w-4.5 h-4.5 text-sky-600 animate-spin shrink-0 mt-0.5" />
                ) : (
                  <Clock className="w-4.5 h-4.5 text-stone-400 shrink-0 mt-0.5" />
                )}
                <div className="flex-1 min-w-0">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-[#111318]">{stage.label}</span>
                    <span className="text-[11px] font-mono text-stone-500 capitalize">
                      {stage.status}
                    </span>
                  </div>
                  <p className="text-xs text-stone-600 mt-0.5">{stage.detail}</p>
                </div>
              </li>
            ))}
          </ol>

          {IS_MOCK_MODE && (
            <div className="pt-4 border-t border-stone-100 flex flex-col sm:flex-row items-center justify-between gap-3">
              <p className="text-xs text-stone-500">
                Running in Local Preview Mode — fast-forward to inspect generated tasks, buyer
                samples, and the shareable buyer link.
              </p>
              <button
                type="button"
                disabled={simulating}
                onClick={handleSimulateFinish}
                className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg bg-emerald-700 text-white text-xs font-medium hover:bg-emerald-800 disabled:opacity-50 transition-colors shrink-0 cursor-pointer"
              >
                <FastForward className="w-4 h-4" />
                <span>Preview Completed Processing</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </Layout>
  );
}
