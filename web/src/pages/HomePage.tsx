import { Link } from "react-router-dom";
import { motion } from "framer-motion";
import {
  ArrowRight,
  GitBranch,
  Lock,
  ShieldCheck,
  Sparkles,
  Terminal,
  Trash2,
  Wallet,
} from "lucide-react";
import { Layout } from "../components/Layout";
import { CopyButton } from "../components/CopyButton";

const SUPPORTED_TOOLS = [
  "Claude Code",
  "ChatGPT / Codex CLI",
  "Cursor",
  "Antigravity",
  "Gemini CLI",
  "Grok CLI",
  "OpenCode",
  "Windsurf",
  "Aider",
];

const INSTALL_SNIPPET = "pipx install pittari && pittari upload";

export function HomePage() {
  return (
    <Layout>
      {/* Hero */}
      <section className="relative overflow-hidden border-b border-stone-200 bg-dot-grid">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-16 sm:py-24">
          <div className="grid lg:grid-cols-12 gap-12 items-center">
            <motion.div
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.45 }}
              className="lg:col-span-7 space-y-6"
            >
              <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-white border border-stone-200 text-xs font-mono text-stone-700 shadow-xs">
                <Sparkles className="w-3.5 h-3.5 text-emerald-600" />
                <span>Open-Source CLI • MIT Licensed • 80% Seller Payout</span>
              </div>

              <h1 className="font-editorial text-4xl sm:text-5xl lg:text-[3.4rem] leading-[1.08] tracking-tight text-[#111318]">
                Turn your AI coding traces into{" "}
                <span className="italic text-emerald-800">frontier RL tasks</span>—and get paid.
              </h1>

              <p className="text-base sm:text-lg text-stone-600 leading-relaxed max-w-2xl">
                AI labs don&apos;t just need raw code—they need interactive coding tasks with real
                human course-corrections and verifiable commits. Pittari collects your local traces
                across every AI tool, scrubs secrets client-side, packages them into turnkey RL
                tasks, and pays you <strong className="text-[#111318]">80% within 7 days of sale</strong>.
              </p>

              {/* Install Command */}
              <div className="bg-[#111318] text-stone-100 rounded-xl p-3.5 sm:p-4 flex items-center justify-between gap-3 shadow-lg max-w-xl">
                <div className="flex items-center gap-2.5 overflow-x-auto">
                  <span className="text-emerald-400 font-mono text-sm select-none">$</span>
                  <code className="text-sm font-mono whitespace-nowrap">{INSTALL_SNIPPET}</code>
                </div>
                <CopyButton
                  text={INSTALL_SNIPPET}
                  className="!bg-stone-800 !border-stone-700 !text-stone-100 hover:!bg-stone-700 shrink-0"
                />
              </div>

              <div className="flex flex-wrap items-center gap-3 pt-1">
                <Link
                  to="/claim/demo"
                  className="inline-flex items-center gap-2 px-5 py-2.5 rounded-lg bg-emerald-700 text-white font-medium text-sm hover:bg-emerald-800 transition-colors shadow-xs"
                >
                  <span>Try Interactive Listing Flow</span>
                  <ArrowRight className="w-4 h-4" />
                </Link>
                <a
                  href="#how-it-works"
                  className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg border border-stone-300 bg-white text-stone-800 font-medium text-sm hover:bg-stone-50 transition-colors"
                >
                  <span>See What&apos;s Packaged</span>
                </a>
              </div>
            </motion.div>

            {/* Terminal Preview Card */}
            <motion.div
              initial={{ opacity: 0, y: 16 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.5, delay: 0.1 }}
              className="lg:col-span-5"
            >
              <div className="rounded-2xl bg-[#111318] text-stone-200 border border-stone-800 shadow-2xl overflow-hidden">
                <div className="px-4 py-2.5 bg-stone-900/90 border-b border-stone-800 flex items-center justify-between">
                  <div className="flex items-center gap-1.5">
                    <span className="w-2.5 h-2.5 rounded-full bg-stone-600" />
                    <span className="w-2.5 h-2.5 rounded-full bg-stone-600" />
                    <span className="w-2.5 h-2.5 rounded-full bg-stone-600" />
                  </div>
                  <span className="text-[11px] font-mono text-stone-400">pittari upload</span>
                </div>
                <div className="p-5 font-mono text-xs leading-relaxed space-y-3">
                  <div className="text-stone-400">$ pittari upload</div>
                  <div className="space-y-1">
                    <div className="text-emerald-400">✓ Discovered 54 sessions across 5 AI tools</div>
                    <div className="text-stone-300 pl-3">
                      claude-code (24) • cursor (14) • antigravity (8) • codex (5) • grok (3)
                    </div>
                  </div>
                  <div className="space-y-1">
                    <div className="text-emerald-400">✓ Scrubbed locally before upload</div>
                    <div className="text-stone-300 pl-3">
                      19 secrets, 34 emails, 412 local paths redacted
                    </div>
                  </div>
                  <div className="space-y-1">
                    <div className="text-sky-400">✓ Linked 4 git repositories (metadata only)</div>
                    <div className="text-amber-400 pl-3">
                      ⚠ 1 likely work repo flagged for review
                    </div>
                  </div>
                  <div className="border border-emerald-800/70 bg-emerald-950/40 rounded-lg p-3 space-y-1.5">
                    <div className="text-emerald-300 font-semibold">
                      Rough Est. Payout (Your 80%): $2,460 – $5,740
                    </div>
                    <div className="text-stone-400 text-[11px]">
                      View &amp; claim your listing:
                    </div>
                    <Link
                      to="/claim/demo"
                      className="block text-cyan-300 underline hover:text-cyan-200 truncate"
                    >
                      https://app.pittari.dev/claim/demo
                    </Link>
                  </div>
                </div>
              </div>
            </motion.div>
          </div>

          {/* Supported AI Tools Strip */}
          <div className="mt-14 pt-8 border-t border-stone-200/80">
            <p className="text-xs font-mono uppercase tracking-wider text-stone-500 mb-3">
              Automatically discovers existing traces across your installed tools
            </p>
            <div className="flex flex-wrap gap-2">
              {SUPPORTED_TOOLS.map((tool) => (
                <span
                  key={tool}
                  className="px-3 py-1 rounded-md bg-white border border-stone-200 text-xs font-medium text-stone-700"
                >
                  {tool}
                </span>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* Value Pillars */}
      <section id="how-it-works" className="max-w-6xl mx-auto px-4 sm:px-6 py-16">
        <div className="max-w-2xl mb-10">
          <h2 className="font-editorial text-3xl text-[#111318] mb-2">
            Engineered for developer trust and frontier-grade RL signal.
          </h2>
          <p className="text-stone-600">
            Every step is transparent, revocable, and designed so you never expose your identity or
            spend hours formatting tasks.
          </p>
        </div>

        <div className="grid md:grid-cols-2 lg:grid-cols-4 gap-5">
          {[
            {
              icon: Terminal,
              title: "Two-Phase Consent",
              desc: "Initial CLI uploads send only client-redacted traces and git metadata. You explicitly approve each repo before any source code is shared.",
            },
            {
              icon: GitBranch,
              title: "Commit-Level Verifiability",
              desc: "Approved repos are packaged via native git bundles with start/end diffs and test runs—turning messy sessions into replayable RL tasks.",
            },
            {
              icon: Wallet,
              title: "80% Paid Within 7 Days",
              desc: "Pittari's 20% fee covers task engineering, deep anonymization, blinded buyer negotiation, payment handling, and commercial legal cover.",
            },
            {
              icon: ShieldCheck,
              title: "Zero Unauthorized Sharing",
              desc: "Buyers only ever see partial, anonymized samples after you opt in. Revoke repo access or delete all your data anytime with one click.",
            },
          ].map((card) => (
            <div
              key={card.title}
              className="rounded-xl bg-white border border-stone-200 p-5 space-y-3 shadow-2xs"
            >
              <div className="w-9 h-9 rounded-lg bg-stone-100 text-[#111318] flex items-center justify-center">
                <card.icon className="w-4.5 h-4.5" />
              </div>
              <h3 className="font-semibold text-sm text-[#111318]">{card.title}</h3>
              <p className="text-xs text-stone-600 leading-relaxed">{card.desc}</p>
            </div>
          ))}
        </div>

        {/* Privacy guarantee strip */}
        <div className="mt-8 rounded-xl bg-emerald-950 text-emerald-50 p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
          <div className="flex items-start gap-3">
            <Lock className="w-5 h-5 text-emerald-400 shrink-0 mt-0.5" />
            <div>
              <h3 className="font-semibold text-sm">Your data stays strictly under your control.</h3>
              <p className="text-xs text-emerald-200/90 mt-1 max-w-2xl">
                Nothing is ever shared with third parties without your explicit permission. You
                inspect every extracted task and anonymized buyer sample first, and can request full
                permanent deletion at any time.
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2 text-xs font-mono text-emerald-300 shrink-0">
            <Trash2 className="w-4 h-4" />
            <span>1-Click Hard Delete</span>
          </div>
        </div>
      </section>
    </Layout>
  );
}
