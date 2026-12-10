import { Fragment, useState } from "react";
import { ChevronDown } from "lucide-react";
import type { BuyerSample, ExtractedTask } from "../api";
import { formatUsdRange } from "../lib/money";
import { DifficultyTag, SampleCard } from "./SampleCard";
import { cx, Dialog, Switch, TextButton } from "./ui";

function LanguageBadges({ languages }: { languages: string[] }) {
  return (
    <ul className="flex flex-wrap gap-1.5" aria-label="Languages">
      {languages.map((language) => (
        <li
          key={language}
          className="rounded-md border border-line px-1.5 py-0.5 text-xs text-mute"
        >
          {language}
        </li>
      ))}
    </ul>
  );
}

function TaskRow({
  task,
  open,
  onToggle,
  onList,
  onSample,
}: {
  task: ExtractedTask;
  open: boolean;
  onToggle: () => void;
  /** Buyers see nothing of a task until its own switch is on. */
  onList: (listed: boolean) => void;
  /** Opens the redacted excerpt buyers would see, for a task that has one. */
  onSample?: () => void;
}) {
  return (
    <Fragment>
      <tr
        onClick={onToggle}
        className={cx(
          "cursor-pointer transition-colors hover:bg-raise/60",
          open && "bg-raise/60",
        )}
      >
        <td className="py-3 pl-4 pr-3">
          <button
            type="button"
            aria-expanded={open}
            className="flex items-start gap-2.5 text-left"
          >
            <ChevronDown
              className={cx(
                "mt-0.5 size-4 shrink-0 text-dim transition-transform",
                !open && "-rotate-90",
              )}
              aria-hidden
            />
            <span className="text-sm text-paper">{task.title}</span>
          </button>
        </td>
        <td className="hidden px-3 py-3 sm:table-cell">
          <LanguageBadges languages={task.languages} />
        </td>
        <td className="hidden px-3 py-3 sm:table-cell">
          <DifficultyTag level={task.difficulty} />
        </td>
        <td className="whitespace-nowrap px-3 py-3 text-right font-mono text-[13px] tabular-nums text-paper">
          {formatUsdRange(task.estimate)}
        </td>
        {/* The switch lists the task. It must not also open the row. */}
        <td
          className="py-3 pl-3 pr-4 text-right"
          onClick={(e) => e.stopPropagation()}
        >
          <Switch
            label={`Listed: ${task.title}`}
            checked={task.listed}
            onChange={onList}
          />
        </td>
      </tr>
      {open && (
        <tr className="bg-raise/60">
          <td colSpan={5} className="px-4 pb-5 pl-[2.625rem] pt-1">
            <div className="max-w-2xl space-y-4 text-sm">
              {/* Narrow screens have no room for these columns, so they sit here. */}
              <div className="flex flex-wrap items-center gap-3 sm:hidden">
                <LanguageBadges languages={task.languages} />
                <DifficultyTag level={task.difficulty} />
              </div>
              <section>
                <h4 className="mb-1 text-[13px] text-mute">Problem</h4>
                <p className="leading-relaxed text-paper">
                  {task.problemStatement}
                </p>
              </section>
              <section>
                <h4 className="mb-1 text-[13px] text-mute">
                  Your contributions
                </h4>
                <ul className="list-disc space-y-1 pl-4 leading-relaxed text-paper marker:text-dim">
                  {task.humanGuidanceRubric.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </section>
              <section>
                <h4 className="mb-1 text-[13px] text-mute">Files changed</h4>
                <ul className="space-y-1 font-mono text-[12.5px]">
                  {task.filesChanged.map((file) => (
                    <li
                      key={file.path}
                      className="flex items-baseline justify-between gap-4"
                    >
                      <span className="min-w-0 break-all text-paper">
                        {file.path}
                      </span>
                      <span className="shrink-0 tabular-nums">
                        <span className="text-ok">+{file.linesAdded}</span>{" "}
                        <span className="text-bad">−{file.linesRemoved}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
              {onSample && (
                <TextButton onClick={onSample}>Buyer sample</TextButton>
              )}
            </div>
          </td>
        </tr>
      )}
    </Fragment>
  );
}

/**
 * Every task built from the seller's uploads, each with its own switch that lists
 * it for buyers.
 */
export function TaskTable({
  tasks,
  samples,
  onList,
}: {
  tasks: ExtractedTask[];
  samples: BuyerSample[];
  onList: (task: ExtractedTask, listed: boolean) => void;
}) {
  const [open, setOpen] = useState<string | null>(null);
  const [sample, setSample] = useState<BuyerSample | null>(null);

  return (
    <div className="overflow-hidden rounded-xl border border-line bg-panel">
      <table className="w-full border-collapse">
        <thead>
          <tr className="border-b border-line text-left text-xs font-normal text-dim">
            <th className="py-2.5 pl-[2.625rem] pr-3 font-normal">Task</th>
            <th className="hidden px-3 py-2.5 font-normal sm:table-cell">
              Languages
            </th>
            <th className="hidden px-3 py-2.5 font-normal sm:table-cell">
              Difficulty
            </th>
            <th className="px-3 py-2.5 text-right font-normal">
              Est. sale price
            </th>
            <th className="py-2.5 pl-3 pr-4 text-right font-normal">Listed</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {tasks.map((task) => {
            const mine = samples.find((s) => s.taskId === task.id);
            return (
              <TaskRow
                key={task.id}
                task={task}
                open={open === task.id}
                onToggle={() => setOpen(open === task.id ? null : task.id)}
                onList={(listed) => onList(task, listed)}
                onSample={mine && (() => setSample(mine))}
              />
            );
          })}
        </tbody>
      </table>
      {sample && (
        <Dialog title="Buyer sample" wide onClose={() => setSample(null)}>
          <SampleCard sample={sample} />
        </Dialog>
      )}
    </div>
  );
}
