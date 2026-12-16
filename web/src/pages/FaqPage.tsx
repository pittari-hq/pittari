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

export const FAQS: Array<{ question: string; answer: Point[] }> = [
  {
    question: "What's in a quote?",
    answer: [
      "A quote is a list of task definitions. Each one summarizes a piece of work you tried with a coding agent: what you asked for, its acceptance criteria, which agent and model tried it, how big the task was, how the model scored and an estimated value range in dollars. The ones you add to your profile are public.",
      "FrontierScore runs from 0 to 100. A higher score means the task looks harder for the newest models.",
    ],
  },
  {
    question: "How long does it take?",
    answer: [
      "Getting your first quote takes a few minutes. There's no set timeline for a sale. You may never get a request. If one comes in, you decide whether to sell.",
    ],
  },
  {
    question: "What's the catch?",
    answer: [
      "80% of what the buyer pays goes to you. I keep 20% for finding buyers, negotiating and handling payments. You can get a quote and share task definitions for free.",
    ],
  },
  {
    question: "What makes Pittari different?",
    answer: [
      [
        "My goal is to be the most transparent way to sell your data.",
        [
          "My fees are fixed and stated upfront.",
          "I don't ask for exclusivity.",
          "You can review each task definition and its estimated value range on your computer before you decide what to upload.",
          <>
            The CLI is <External href={REPO}>open source</External>, so anyone
            can inspect what it does with their sessions.
          </>,
        ],
      ],
    ],
  },
  {
    question: "What data gets uploaded?",
    answer: [
      "Pittari gets only the task definitions you choose to upload. Each one lists a title, a summary and acceptance criteria, the agent and model, line, file and commit counts, scores and an estimated value range. Your code and session text are never included.",
      <>
        The CLI lists the coding agents you have installed and asks which one
        should write each title, summary and list of acceptance criteria. The
        one you pick uses your account to send its provider an outline: your
        messages and a line on what the agent did after each one. Pittari gets
        nothing from this step. Pick built-in rules, or run{" "}
        <code className={CODE}>pittari quote --review none</code>, and nothing
        leaves your computer.
      </>,
      "Read each task definition before you upload it.",
    ],
  },
  {
    question: "Are the scores checked?",
    answer: [
      "Not yet. Every task definition is marked Self-reported, because the numbers come from your own sessions on your computer.",
      "A Verified mark is planned. You'd choose to upload the session and its code so I can check the numbers again.",
    ],
  },
  {
    question: "What's the estimated value?",
    answer: [
      "An estimated range in dollars for what a buyer might pay. The work could sell for more, sell for less or never sell.",
    ],
  },
  {
    question: "What's the process?",
    answer: [
      <>
        Install the CLI and run <code className={CODE}>pittari</code>. Review
        your quote, choose which task definitions to upload to your profile, and
        share their links.
      </>,
      "A buyer who wants the work a task definition describes sends you a request with their name, email and a message. You decide whether to sell.",
      "Each sale is arranged separately, and nothing is handed over until you agree. You get 80% of what the buyer pays, within 7 days of the sale.",
    ],
  },
  {
    question:
      "Can I share a task definition here and still sell the work elsewhere?",
    answer: ["Yes. I don't ask for exclusivity."],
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
