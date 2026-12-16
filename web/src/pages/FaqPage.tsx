import type { ReactNode } from "react";
import { AppShell } from "../components/Shell";

const LINK =
  "text-paper underline decoration-dim underline-offset-4 transition-colors hover:decoration-paper";

function External({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noreferrer" className={LINK}>
      {children}
    </a>
  );
}

/** An answer is a list of points. A point given as a pair has points of its own under it. */
type Point = ReactNode | [ReactNode, ReactNode[]];

const CODE = "font-mono text-[0.9em] text-paper";
const REPO = "https://github.com/pittari-hq/pittari";

const PAYOUT_COUNTRIES =
  "https://docs.stripe.com/global-payouts/recipient-countries";

export const FAQS: Array<{ question: string; answer: Point[] }> = [
  {
    question: "What makes Pittari different?",
    answer: [
      [
        "My goal is for Pittari to be the most transparent way to sell your data.",
        [
          "I take no fee.",
          "I don't ask for exclusivity.",
          "You don't have to upload any data to list, only task scorecards.",
          <>
            The CLI is <External href={REPO}>open source</External>.
          </>,
        ],
      ],
    ],
  },
  {
    question: "Are you a data broker?",
    answer: ["No. I don't take a cut of any sales, for now."],
  },
  {
    question: "How does it work?",
    answer: [
      <>
        Install the CLI and run <code className={CODE}>pittari</code>.
      </>,
      "The tool pulls the most recent rubric and any buyer bounties from api.pittari.com.",
      "The tool analyzes your coding agent and cowork sessions, using Pittari's rubric and your own coding agent, and creates task scorecards with quotes for how valuable each task is.",
      "You can download your task scorecards, or create an account on pittari.com to make them visible publicly.",
      "Buyers can browse your profile and listings, and send you requests.",
      "You review requests. If you decide to engage with a buyer, you will need to upload your agent traces and codebases to Pittari, so we can provide the buyer with independent verification of the task.",
      "We will never share your full codebase or project with buyers until a payment has been made.",
      <>
        If the buyer pays, we send you the funds via Stripe Global Payouts (
        <External href={PAYOUT_COUNTRIES}>supported countries</External>) minus
        any fees.
      </>,
      "You can opt to delete your data from app.pittari.com at any time.",
    ],
  },
  {
    question: "What's the catch?",
    answer: ["I might add fees later if things go well."],
  },
  {
    question: "Can I sell the same task to other buyers?",
    answer: ["Yes, I don't ask for exclusivity."],
  },
  {
    question: "Which agents does it work with?",
    answer: [
      <>
        30+ agents. The CLI reads sessions from Claude Code, OpenAI Codex CLI,
        Cursor, GitHub Copilot, Gemini CLI, Windsurf, Aider and others. The full
        list is on <External href={REPO}>GitHub</External>.
      </>,
    ],
  },
  {
    question: "Who buys the tasks?",
    answer: [
      "I partner with a diverse network of buyers from startups to major AI labs.",
    ],
  },
  {
    question: "Who's behind Pittari?",
    answer: [
      <>
        My name is{" "}
        <External href="https://x.com/thejasonfan">Jason Fan</External>.
        I&apos;ve been a founder/engineer/PM at various points in my life.
        I&apos;m from Toronto, but currently live in San Francisco.
      </>,
    ],
  },
];

function Points({ points }: { points: Point[] }) {
  return (
    <ul className="list-disc space-y-2 pl-5 marker:text-dim">
      {points.map((point, i) => (
        <li key={i}>
          {Array.isArray(point) ? (
            <>
              {point[0]}
              <div className="mt-2">
                <Points points={point[1]} />
              </div>
            </>
          ) : (
            point
          )}
        </li>
      ))}
    </ul>
  );
}

/** Common questions, readable without an account. */
export function FaqPage() {
  return (
    <AppShell>
      <article className="mx-auto max-w-2xl">
        <h1 className="font-display text-2xl font-semibold">FAQs</h1>
        <div className="mt-8 space-y-9">
          {FAQS.map(({ question, answer }) => (
            <section key={question}>
              <h2 className="font-display text-lg font-semibold text-paper">
                {question}
              </h2>
              <div className="mt-3 text-[15px] leading-relaxed text-mute">
                <Points points={answer} />
              </div>
            </section>
          ))}
        </div>
      </article>
    </AppShell>
  );
}
