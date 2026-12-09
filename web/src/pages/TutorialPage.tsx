import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { AnimatePresence, motion } from "framer-motion";
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  EyeOff,
  FileCode2,
  GitCommitHorizontal,
  Lock,
  Scale,
  ShieldCheck,
  Sparkles,
  Trash2,
  Users,
  Wallet,
} from "lucide-react";
import { api } from "../api";
import { Layout } from "../components/Layout";
import { OnboardingStepper } from "../components/OnboardingStepper";

interface SlideDef {
  id: string;
  eyebrow: string;
  title: string;
  subtitle: string;
}

const SLIDES: SlideDef[] = [
  {
    id: "why-tasks",
    eyebrow: "1 / 5 • Why frontier labs pay for your traces",
    title: "AI labs don't just need raw code—they need human-guided tasks.",
    subtitle:
      "Public repositories only show finished code. To hillclimb coding agents, labs need interactive trajectories where a real engineer caught what the agent got wrong and defined what counts as correct.",
  },
  {
    id: "turnkey",
    eyebrow: "2 / 5 • Zero extra work from you",
    title: "Share your traces & commit history—Pittari builds the tasks.",
    subtitle:
      "Turning messy sessions and git repos into reproducible RL tasks and verifiers is hard engineering work. You simply approve your repos; Pittari extracts the tasks, verifies them, and markets them for sale.",
  },
  {
    id: "payouts-shield",
    eyebrow: "3 / 5 • Transparent 80 / 20 split & legal cover",
    title: "You keep 80% within 7 days of sale. Here's what our 20% covers.",
    subtitle:
      "Pittari handles the entire commercial, technical, and legal stack as your blinded intermediary—finding buyers and closing enterprise deals without you ever exposing your identity.",
  },
  {
    id: "privacy",
    eyebrow: "4 / 5 • Strict privacy & revocation",
    title: "Never shared without permission. Always anonymized. Delete anytime.",
    subtitle:
      "Your listing stays completely private by default. When you opt in, prospective buyers only ever see partial, scrubbed samples—and you can delete everything at any time.",
  },
  {
    id: "next-repos",
    eyebrow: "5 / 5 • Ready to unlock your estimate",
    title: "Next: pick the repositories you want to include.",
    subtitle:
      "Approving commit history lets us reconstruct the exact starting state of each task—dramatically increasing dataset value. We automatically flag likely work repos so you can exclude them safely.",
  },
];

function SlideVisual({ index }: { index: number }) {
  if (index === 0) {
    // Animated interactive agent trace with human correction callout
    return (
      <div className="rounded-xl bg-[#111318] text-stone-100 p-5 font-mono text-xs space-y-3 border border-stone-800 shadow-lg">
        <div className="flex items-center justify-between text-[11px] text-stone-400 border-b border-stone-800 pb-2">
          <span>interactive_rl_trajectory.parquet</span>
          <span className="text-emerald-400">3 human steering signals</span>
        </div>
        <motion.div
          initial={{ opacity: 0, x: -12 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ delay: 0.1 }}
          className="rounded-lg bg-stone-900/90 border border-stone-800 p-3"
        >
          <span className="text-sky-400">agent_attempt:</span>{" "}
          <span className="text-stone-300">
            Mocked Redis lock in tests &amp; truncated WAL segment on term mismatch.
          </span>
        </motion.div>
        <motion.div
          initial={{ opacity: 0, x: -12 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ delay: 0.4 }}
          className="rounded-lg bg-amber-950/60 border border-amber-500/50 p-3"
        >
          <span className="text-amber-300 font-semibold">human_guidance ★:</span>{" "}
          <span className="text-amber-100">
            &ldquo;No—don&apos;t mock transport and never truncate committed indexes. Check
            prev_log_term against snapshot watermark first.&rdquo;
          </span>
        </motion.div>
        <motion.div
          initial={{ opacity: 0, x: -12 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ delay: 0.7 }}
          className="rounded-lg bg-emerald-950/60 border border-emerald-500/50 p-3 flex items-center justify-between"
        >
          <div>
            <span className="text-emerald-300 font-semibold">verifier_pass ✓:</span>{" "}
            <span className="text-emerald-100">cargo test --test failover_linearizability</span>
          </div>
          <span className="text-emerald-400">50/50 passed</span>
        </motion.div>
      </div>
    );
  }

  if (index === 1) {
    // Animated pipeline transforming raw traces + commits -> RL task cards
    const nodes = [
      { icon: FileCode2, label: "Raw Traces", sub: "Claude, Cursor, Codex..." },
      { icon: GitCommitHorizontal, label: "Commit History", sub: "Exact start & end SHAs" },
      { icon: Sparkles, label: "Pittari Engine", sub: "Extract • Scrub • Verify" },
      { icon: CheckCircle2, label: "Marketable Tasks", sub: "Ready for AI labs" },
    ];
    return (
      <div className="rounded-xl bg-white border border-stone-200 p-6 space-y-5">
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {nodes.map((n, i) => (
            <motion.div
              key={n.label}
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: i * 0.16 }}
              className={`rounded-xl p-3.5 border text-center space-y-2 ${
                i === 2
                  ? "bg-[#111318] text-white border-[#111318]"
                  : i === 3
                    ? "bg-emerald-50 border-emerald-200 text-emerald-950"
                    : "bg-stone-50 border-stone-200 text-[#111318]"
              }`}
            >
              <n.icon
                className={`w-5 h-5 mx-auto ${
                  i === 2 ? "text-emerald-400" : i === 3 ? "text-emerald-700" : "text-stone-700"
                }`}
              />
              <div className="text-xs font-semibold">{n.label}</div>
              <div className={`text-[11px] ${i === 2 ? "text-stone-300" : "text-stone-500"}`}>
                {n.sub}
              </div>
            </motion.div>
          ))}
        </div>
        <motion.div
          initial={{ scaleX: 0 }}
          animate={{ scaleX: 1 }}
          transition={{ duration: 0.7, delay: 0.25 }}
          style={{ transformOrigin: "left" }}
          className="h-1.5 rounded-full bg-gradient-to-r from-stone-300 via-[#111318] to-emerald-600"
        />
        <p className="text-xs text-stone-600 text-center">
          Nothing else required from your end—we email you as soon as your tasks are built and ready
          to inspect.
        </p>
      </div>
    );
  }

  if (index === 2) {
    // Animated 80/20 split bar + 4-pillar explanation of what 20% covers (including commercial/legal cover)
    const pillars = [
      {
        icon: Sparkles,
        title: "Task Engineering",
        desc: "Converting raw traces & git history into verified RL tasks and grading rubrics.",
      },
      {
        icon: EyeOff,
        title: "Deep Anonymization",
        desc: "Scrubbing secrets, PII, author emails, and aliasing internal repo/module names.",
      },
      {
        icon: Users,
        title: "Blinded Buyer Brokerage",
        desc: "Marketing to frontier AI labs & negotiating enterprise deals without exposing you.",
      },
      {
        icon: Scale,
        title: "Payments & Legal Cover",
        desc: "Acting as merchant of record—handling NDAs, licensing contracts, payouts & liability boundaries so you stay shielded.",
      },
    ];
    return (
      <div className="rounded-xl bg-white border border-stone-200 p-5 space-y-5">
        <div className="space-y-2">
          <div className="flex items-center justify-between text-xs font-medium">
            <span className="text-emerald-800 font-semibold flex items-center gap-1.5">
              <Wallet className="w-4 h-4" />
              80% to You (paid within 7 days of sale)
            </span>
            <span className="text-stone-500 font-mono">20% Pittari Fee</span>
          </div>
          <div className="h-4 rounded-full bg-stone-100 overflow-hidden flex">
            <motion.div
              initial={{ width: 0 }}
              animate={{ width: "80%" }}
              transition={{ duration: 0.7, ease: "easeOut" }}
              className="h-full bg-emerald-600"
            />
            <motion.div
              initial={{ width: 0 }}
              animate={{ width: "20%" }}
              transition={{ duration: 0.5, delay: 0.35 }}
              className="h-full bg-[#111318]"
            />
          </div>
        </div>

        <div className="grid sm:grid-cols-2 gap-3">
          {pillars.map((p, i) => (
            <motion.div
              key={p.title}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 0.15 + i * 0.1 }}
              className="rounded-lg bg-stone-50 border border-stone-200/80 p-3 flex items-start gap-2.5"
            >
              <p.icon className="w-4 h-4 text-emerald-700 shrink-0 mt-0.5" />
              <div>
                <div className="text-xs font-semibold text-[#111318]">{p.title}</div>
                <div className="text-[11px] text-stone-600 leading-relaxed mt-0.5">{p.desc}</div>
              </div>
            </motion.div>
          ))}
        </div>
      </div>
    );
  }

  if (index === 3) {
    // Privacy & Redaction visual
    const rules = [
      {
        icon: Lock,
        title: "Zero Unauthorized Sharing",
        desc: "Your traces and code are NEVER shared with any third party without your explicit opt-in.",
      },
      {
        icon: ShieldCheck,
        title: "Partial, Anonymized Samples Only",
        desc: "Prospective buyers only see scrubbed partial previews—never your full repo or personal identity.",
      },
      {
        icon: Trash2,
        title: "Delete Anytime, Instantly",
        desc: "Request permanent deletion from your dashboard anytime to purge traces, bundles, and share links.",
      },
    ];
    return (
      <div className="rounded-xl bg-emerald-950 text-emerald-50 p-5 space-y-3 border border-emerald-900">
        {rules.map((r, i) => (
          <motion.div
            key={r.title}
            initial={{ opacity: 0, x: -10 }}
            animate={{ opacity: 1, x: 0 }}
            transition={{ delay: i * 0.15 }}
            className="rounded-lg bg-emerald-900/50 border border-emerald-800/80 p-3.5 flex items-start gap-3"
          >
            <r.icon className="w-4.5 h-4.5 text-emerald-300 shrink-0 mt-0.5" />
            <div>
              <div className="text-xs font-semibold text-white">{r.title}</div>
              <div className="text-xs text-emerald-200/90 mt-0.5">{r.desc}</div>
            </div>
          </motion.div>
        ))}
      </div>
    );
  }

  // Slide 5: Repo approval preview
  return (
    <div className="rounded-xl bg-white border border-stone-200 p-5 space-y-3">
      <div className="flex items-center justify-between text-xs font-mono text-stone-500">
        <span>Preview: Per-Repo Opt-In Selector</span>
        <span className="text-emerald-700 font-semibold">You choose every repo</span>
      </div>
      {[
        { name: "raft-kv-engine", status: "Approved • +$1,680–$3,920", ok: true },
        { name: "stream-eval-harness", status: "Approved • +$920–$2,140", ok: true },
        { name: "acme-corp/internal-ledger-svc", status: "Flagged work repo — Excluded", ok: false },
      ].map((r, i) => (
        <motion.div
          key={r.name}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: i * 0.12 }}
          className={`rounded-lg px-3.5 py-2.5 border flex items-center justify-between text-xs ${
            r.ok
              ? "bg-emerald-50/70 border-emerald-200 text-emerald-950"
              : "bg-amber-50/80 border-amber-200 text-amber-950"
          }`}
        >
          <span className="font-mono font-medium">{r.name}</span>
          <span className="font-medium">{r.status}</span>
        </motion.div>
      ))}
    </div>
  );
}

export function TutorialPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const [step, setStep] = useState(0);
  const [finishing, setFinishing] = useState(false);

  useEffect(() => {
    void api.getListing(id).catch(() => navigate("/claim/demo"));
  }, [id, navigate]);

  const current = SLIDES[step];
  const isLast = step === SLIDES.length - 1;

  const handleFinish = async () => {
    setFinishing(true);
    try {
      await api.completeTutorial(id);
      navigate(`/onboarding/${id}/repos`);
    } finally {
      setFinishing(false);
    }
  };

  return (
    <Layout>
      <div className="max-w-4xl mx-auto px-4 sm:px-6 py-10">
        <OnboardingStepper currentStep={3} />

        <div className="rounded-2xl bg-white border border-stone-200 shadow-sm overflow-hidden">
          {/* Top progress bar */}
          <div className="h-1 bg-stone-100">
            <motion.div
              className="h-full bg-emerald-600"
              animate={{ width: `${((step + 1) / SLIDES.length) * 100}%` }}
              transition={{ duration: 0.3 }}
            />
          </div>

          <div className="p-6 sm:p-10">
            <AnimatePresence mode="wait">
              <motion.div
                key={current.id}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -10 }}
                transition={{ duration: 0.25 }}
                className="space-y-6"
              >
                <div className="space-y-2.5 max-w-2xl">
                  <div className="text-xs font-mono uppercase tracking-wider text-emerald-700 font-semibold">
                    {current.eyebrow}
                  </div>
                  <h1 className="font-editorial text-2xl sm:text-4xl text-[#111318] leading-tight">
                    {current.title}
                  </h1>
                  <p className="text-sm text-stone-600 leading-relaxed">{current.subtitle}</p>
                </div>

                <SlideVisual index={step} />
              </motion.div>
            </AnimatePresence>

            {/* Controls */}
            <div className="mt-8 pt-6 border-t border-stone-100 flex items-center justify-between gap-4">
              <button
                type="button"
                disabled={step === 0}
                onClick={() => setStep((s) => Math.max(0, s - 1))}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-stone-200 text-xs font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-35 transition-colors cursor-pointer"
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                <span>Back</span>
              </button>

              {/* Step dots */}
              <div className="flex items-center gap-1.5">
                {SLIDES.map((s, idx) => (
                  <button
                    key={s.id}
                    type="button"
                    aria-label={`Go to slide ${idx + 1}`}
                    onClick={() => setStep(idx)}
                    className={`h-2 rounded-full transition-all cursor-pointer ${
                      idx === step ? "w-6 bg-[#111318]" : "w-2 bg-stone-300 hover:bg-stone-400"
                    }`}
                  />
                ))}
              </div>

              {isLast ? (
                <button
                  type="button"
                  disabled={finishing}
                  onClick={handleFinish}
                  className="inline-flex items-center gap-2 px-5 py-2.5 rounded-lg bg-emerald-700 text-white text-sm font-medium hover:bg-emerald-800 disabled:opacity-50 transition-colors cursor-pointer"
                >
                  <span>Continue to Repo Access</span>
                  <ArrowRight className="w-4 h-4" />
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => setStep((s) => Math.min(SLIDES.length - 1, s + 1))}
                  className="inline-flex items-center gap-2 px-5 py-2.5 rounded-lg bg-[#111318] text-white text-sm font-medium hover:bg-stone-800 transition-colors cursor-pointer"
                >
                  <span>Next</span>
                  <ArrowRight className="w-4 h-4" />
                </button>
              )}
            </div>
          </div>
        </div>
      </div>
    </Layout>
  );
}
