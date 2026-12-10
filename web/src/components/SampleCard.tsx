import type { BuyerSample, TaskDifficulty } from "../api";
import { cx } from "./ui";

const DIFFICULTY: Record<TaskDifficulty, { label: string; className: string }> =
  {
    medium: { label: "Medium", className: "text-mute" },
    hard: { label: "Hard", className: "text-warn" },
    frontier: { label: "Frontier", className: "text-fit" },
  };

export function DifficultyTag({ level }: { level: TaskDifficulty }) {
  const { label, className } = DIFFICULTY[level];
  return <span className={cx("text-[13px]", className)}>{label}</span>;
}

const ROLE: Record<
  BuyerSample["partialTrajectoryExcerpt"][number]["role"],
  string
> = {
  user: "Prompt",
  assistant: "AI",
  human_correction: "Developer",
  tool: "Tests",
};

/** One redacted excerpt, as Surrender AI would show it to a buyer. The list underneath is for the seller only. */
export function SampleCard({ sample }: { sample: BuyerSample }) {
  return (
    <article className="overflow-hidden rounded-xl border border-line bg-panel">
      <header className="flex items-baseline justify-between gap-4 border-b border-line px-4 py-3">
        <h3 className="text-sm font-medium text-paper">{sample.title}</h3>
        <div className="flex shrink-0 items-baseline gap-3 text-[13px] text-mute">
          <span>{sample.language}</span>
          <DifficultyTag level={sample.difficulty} />
        </div>
      </header>
      <div className="space-y-1.5 px-4 py-3.5">
        {sample.partialTrajectoryExcerpt.map((turn, i) => {
          const correction = turn.role === "human_correction";
          return (
            <div
              key={i}
              className={cx(
                "flex items-baseline gap-3 rounded-lg px-3 py-2 font-mono text-[12.5px] leading-relaxed",
                correction ? "bg-fit/10 text-paper" : "bg-ink/60 text-mute",
              )}
            >
              <span className="w-20 shrink-0 text-[11px] uppercase tracking-wider text-dim">
                {ROLE[turn.role]}
              </span>
              <span className="min-w-0 break-words">{turn.excerpt}</span>
            </div>
          );
        })}
      </div>
      {sample.redactionsApplied.length > 0 && (
        <dl className="grid grid-cols-[auto_1fr] items-baseline gap-x-4 gap-y-1.5 border-t border-line px-4 py-3.5 font-mono text-[12.5px]">
          <dt className="col-span-2 mb-1 font-sans text-[13px] text-mute">
            Original text hidden from buyers
          </dt>
          {sample.redactionsApplied.map((r, i) => (
            <div key={i} className="contents">
              <dt className="truncate text-dim line-through">
                {r.beforePreview}
              </dt>
              <dd className="truncate text-paper">{r.afterPreview}</dd>
            </div>
          ))}
        </dl>
      )}
    </article>
  );
}
