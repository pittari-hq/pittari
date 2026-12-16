import type { ReactNode } from "react";
import type { TaskCard as Card } from "../api";
import { formatUsdRange } from "../lib/money";
import { formatHours, hoursShare, SCORE_LABELS } from "../lib/scores";
import { cx, Logo } from "./ui";

/** The scores under FrontierScore, drawn as bars. Hours are shown as hours. */
const BARS = [
  "difficulty",
  "specClarity",
  "hours",
  "verifiability",
  "completeness",
] as const;

const TICKS = 50;
// The drawing's own colors, as docs/TASK_DEFINITION.md gives them.
const ACCENT = "#9aa8ff";
const LINE = "#2b2d32";

const plural = (count: number, word: string) =>
  `${count.toLocaleString("en-US")} ${word}${count === 1 ? "" : "s"}`;

/** "5 acceptance criteria" */
export const criteriaCount = (count: number) =>
  `${count} acceptance ${count === 1 ? "criterion" : "criteria"}`;

/**
 * "+1,840  −312  ·  27 files  ·  6 commits", with the lines added in green and the lines
 * removed in red. `criteria` adds how many acceptance criteria there are, when there are any.
 */
function WorkLine({
  card: { work, task },
  criteria,
  className,
}: {
  card: Card;
  criteria?: boolean;
  className?: string;
}) {
  const rest = [
    plural(work.filesTouched, "file"),
    plural(work.commits, "commit"),
    ...(criteria && task.acceptanceCriteria.length
      ? [criteriaCount(task.acceptanceCriteria.length)]
      : []),
  ];
  return (
    <span className={cx("whitespace-pre-wrap font-mono", className)}>
      <span className="text-ok">
        +{work.linesAdded.toLocaleString("en-US")}
      </span>
      {"  "}
      <span className="text-bad">
        −{work.linesRemoved.toLocaleString("en-US")}
      </span>
      {rest.map((part) => (
        <span key={part}>
          {"  ·  "}
          <span className="whitespace-nowrap">{part}</span>
        </span>
      ))}
    </span>
  );
}

/** "Claude Code · Opus 5.5" */
export const agentLine = ({ agent }: Card) =>
  `${agent.harnessName} · ${agent.modelName}`;

/** The outlined label: quiet while self-reported, green once Pittari has checked an upload. */
export function VerifiedMark({
  verified,
  className,
}: {
  verified: boolean;
  className?: string;
}) {
  return (
    <span
      className={cx(
        "shrink-0 whitespace-nowrap rounded-full border font-mono uppercase leading-none",
        verified ? "border-ok/60 text-ok" : "border-line text-dim",
        className,
      )}
    >
      {verified ? "Verified" : "Self-reported"}
    </span>
  );
}

/** The label at a card's top right. */
function Verified({ card, className }: { card: Card; className?: string }) {
  return <VerifiedMark verified={card.verified} className={className} />;
}

/** "TypeScript · Swift" */
function Languages({ card, className }: { card: Card; className?: string }) {
  if (!card.task.languages.length) return null;
  return (
    <div className={cx("font-mono text-dim", className)}>
      {card.task.languages.map((language, i) => (
        // The dot stays with the word before it when the line wraps.
        <span key={language}>{(i ? "\u00a0· " : "") + language}</span>
      ))}
    </div>
  );
}

/** A scale of 50 ticks, lit up to the score. */
function Scale({ score, className }: { score: number; className?: string }) {
  const lit = (Math.round((score / 100) * TICKS) / TICKS) * 100;
  return (
    <div
      aria-hidden
      className={className}
      style={{
        background: `linear-gradient(90deg, ${ACCENT} ${lit}%, ${LINE} ${lit}%)`,
        maskImage: `repeating-linear-gradient(90deg, #000 0 0.9%, transparent 0.9% ${100 / TICKS}%)`,
      }}
    />
  );
}

function Bar({
  label,
  value,
  shown = String(value),
}: {
  label: string;
  value: number;
  shown?: string;
}) {
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-mute">{label}</span>
        <span className="font-mono tabular-nums text-paper">{shown}</span>
      </div>
      <div
        aria-hidden
        className="mt-[0.45em] h-[0.18em] min-h-[2px] overflow-hidden rounded-full bg-line"
      >
        <div
          className="h-full rounded-full bg-paper"
          style={{ width: `${value}%` }}
        />
      </div>
    </div>
  );
}

function ScoreBar({ card, name }: { card: Card; name: (typeof BARS)[number] }) {
  const value = card.scores[name];
  return name === "hours" ? (
    <Bar
      label={SCORE_LABELS.hours}
      value={hoursShare(value)}
      shown={formatHours(value)}
    />
  ) : (
    <Bar label={SCORE_LABELS[name]} value={value} />
  );
}

// The share size is laid out in shares of the card's width, so these sizes keep a long
// title or summary inside its 1200 x 630.
const titleSize = (title: string) =>
  title.length <= 40
    ? "@3xl:text-[4.6cqw]"
    : title.length <= 58
      ? "@3xl:text-[3.8cqw]"
      : "@3xl:text-[3.2cqw]";
const summarySize = (summary: string) =>
  summary.length <= 180 ? "@3xl:text-[1.83cqw]" : "@3xl:text-[1.6cqw]";

/**
 * The share size: 1200 x 630, the same picture the CLI draws as a PNG. From 768px wide
 * every length is a share of the card's width, so it keeps those proportions at any size.
 * Narrower than that it would be too small to read, so the same parts stack instead.
 */
function FullCard({ card }: { card: Card }) {
  const small = "font-mono text-xs text-dim @3xl:text-[1.25cqw]";
  return (
    <article aria-label={card.task.title} className="@container">
      <div className="flex flex-col rounded-2xl border border-line bg-ink p-5 @3xl:aspect-[1200/630] @3xl:rounded-[1.6cqw] @3xl:px-[5.3cqw] @3xl:pb-[4.85cqw] @3xl:pt-[5.1cqw]">
        <div className="flex items-center justify-between gap-4">
          <div className="font-mono text-[13px] text-paper @3xl:text-[1.67cqw]">
            {agentLine(card)}
          </div>
          <Verified
            card={card}
            className="px-2.5 py-1.5 text-[10px] @3xl:px-[0.95cqw] @3xl:py-[0.6cqw] @3xl:text-[1.08cqw]"
          />
        </div>

        <div className="mt-5 flex min-h-0 flex-1 flex-col @3xl:mt-[3.9cqw] @3xl:grid @3xl:grid-cols-[1fr_28.6cqw] @3xl:gap-x-[6cqw]">
          {/* Stacked, the score comes between the summary and the estimate. */}
          <div className="contents @3xl:flex @3xl:min-w-0 @3xl:flex-col">
            <Languages
              card={card}
              className="order-1 text-xs @3xl:text-[1.25cqw]"
            />
            <h2
              className={cx(
                "order-2 mt-2.5 line-clamp-4 text-pretty font-display text-[28px] font-bold leading-[1.1] tracking-[-0.01em] text-paper @3xl:mt-[1.3cqw] @3xl:line-clamp-3",
                titleSize(card.task.title),
              )}
            >
              {card.task.title}
            </h2>
            {card.task.summary && (
              <p
                className={cx(
                  "order-3 mt-3 text-[15px] leading-[1.45] text-mute @3xl:mt-[0.8cqw] @3xl:line-clamp-4",
                  summarySize(card.task.summary),
                )}
              >
                {card.task.summary}
              </p>
            )}
            <div className="order-6 mt-6 @3xl:mt-auto">
              <div className={small}>
                Estimated value
                {card.bounty && (
                  <span className="text-fit">
                    {" "}
                    · {card.bounty.title} bounty
                  </span>
                )}
              </div>
              <div className="mt-1 font-display text-2xl font-bold tabular-nums text-paper @3xl:mt-[0.45cqw] @3xl:text-[3cqw] @3xl:leading-[1.15]">
                {formatUsdRange(card.estimate)}
              </div>
            </div>
            <WorkLine
              card={card}
              className="order-7 mt-3 block text-xs text-mute @3xl:mt-[3.05cqw] @3xl:text-[1.42cqw] @3xl:leading-[1.2]"
            />
          </div>

          <div className="contents @3xl:flex @3xl:flex-col">
            <div className="order-4 mt-7 @3xl:mt-0">
              <div className={small}>{SCORE_LABELS.frontierScore}</div>
              <div className="mt-2 font-display text-[88px] font-extrabold leading-[0.8] tracking-[-0.02em] tabular-nums text-fit @3xl:mt-[2.9cqw] @3xl:text-[15.4cqw] @3xl:leading-[0.72]">
                {card.scores.frontierScore}
              </div>
              <Scale
                score={card.scores.frontierScore}
                className="mt-4 h-4 @3xl:mt-[1cqw] @3xl:h-[1.17cqw]"
              />
            </div>
            <div className="order-5 mt-5 space-y-3 text-sm @3xl:mt-[2.7cqw] @3xl:space-y-[0.83cqw] @3xl:text-[1.42cqw] @3xl:leading-[1.25]">
              {BARS.map((key) => (
                <ScoreBar key={key} card={card} name={key} />
              ))}
            </div>
            <div className="order-8 mt-6 flex items-center justify-end gap-2.5 font-mono text-[13px] text-paper @3xl:mt-auto @3xl:gap-[0.9cqw] @3xl:text-[1.42cqw] @3xl:leading-[1.2] [&_svg]:h-[1.05em] [&_svg]:w-auto">
              <Logo />
              pittari.com
            </div>
          </div>
        </div>
      </div>
    </article>
  );
}

/**
 * One row of a list: the same parts with the summary, the scale and the footer left out,
 * a count of the acceptance criteria, and the estimated value beside FrontierScore.
 */
function CompactCard({ card, note }: { card: Card; note?: ReactNode }) {
  return (
    <article aria-label={card.task.title} className="@container">
      <div className="rounded-xl border border-line bg-ink p-4 @lg:px-5">
        <div className="flex items-center justify-between gap-3">
          <div className="truncate font-mono text-xs text-paper">
            {agentLine(card)}
          </div>
          <Verified card={card} className="px-2 py-1 text-[9.5px]" />
        </div>

        <div className="mt-3">
          <Languages card={card} className="text-[11px]" />
          <h3 className="mt-1 line-clamp-2 text-pretty font-display text-lg font-bold leading-snug text-paper">
            {card.task.title}
          </h3>
        </div>

        {/* The two headline numbers, side by side: the score, and what it could be worth. */}
        <div className="mt-3.5 flex items-end justify-between gap-5">
          <div className="shrink-0">
            <div className="font-mono text-[11px] text-dim">
              {SCORE_LABELS.frontierScore}
            </div>
            <div className="mt-1 font-display text-[44px] font-extrabold leading-[0.8] tracking-[-0.02em] tabular-nums text-fit">
              {card.scores.frontierScore}
            </div>
          </div>
          <div className="min-w-0 text-right">
            <div className="font-mono text-[11px] text-dim">
              Estimated value
            </div>
            <div className="mt-1.5 whitespace-nowrap font-display text-2xl font-bold leading-[0.9] tracking-[-0.01em] tabular-nums text-paper @sm:text-[28px]">
              {formatUsdRange(card.estimate)}
            </div>
          </div>
        </div>

        <div className="mt-4 grid grid-cols-2 gap-x-5 gap-y-2.5 text-xs @lg:grid-cols-4">
          {BARS.map((key) => (
            <ScoreBar key={key} card={card} name={key} />
          ))}
        </div>

        <div className="mt-3.5 flex flex-wrap items-baseline justify-between gap-x-5 gap-y-1.5 text-xs text-mute">
          <WorkLine card={card} criteria />
          {note && <span>{note}</span>}
        </div>
      </div>
    </article>
  );
}

/**
 * A task definition, drawn. `full` is the share size; `compact` is a row in a list. `note`
 * is a small extra at the end of a compact one, such as its number of requests.
 */
export function TaskCard({
  card,
  size = "full",
  note,
}: {
  card: Card;
  size?: "full" | "compact";
  note?: ReactNode;
}) {
  return size === "full" ? (
    <FullCard card={card} />
  ) : (
    <CompactCard card={card} note={note} />
  );
}
