import { Check, Circle, Minus, X } from "lucide-react";
import type { RequestCriterion } from "../api";
import { cx } from "./ui";

/** What Pittari's check found for one criterion: met, not met, or it couldn't tell. */
function Mark({ met }: { met: boolean | null }) {
  const icon = "mt-[3px] size-4 shrink-0";
  if (met === true)
    return (
      <>
        <Check className={cx(icon, "text-ok")} aria-hidden />
        <span className="sr-only">Met</span>
      </>
    );
  if (met === false)
    return (
      <>
        <X className={cx(icon, "text-bad")} aria-hidden />
        <span className="sr-only">Not met</span>
      </>
    );
  return (
    <>
      <Minus className={cx(icon, "text-dim")} aria-hidden />
      <span className="sr-only">Unclear</span>
    </>
  );
}

/**
 * What a buyer needs the work to meet, one per line. `marked` shows what Pittari's check found
 * for each; without it every line gets the same quiet dot.
 */
export function CriteriaList({
  criteria,
  marked,
  framed,
}: {
  criteria: RequestCriterion[];
  marked: boolean;
  /** In a panel of its own, as on the buyer's page. Without it, the list sits inside a row. */
  framed?: boolean;
}) {
  return (
    <ul
      className={cx(
        framed
          ? "divide-y divide-line rounded-xl border border-line bg-panel"
          : "space-y-1.5",
      )}
    >
      {criteria.map((criterion, i) => (
        <li
          key={i}
          className={cx(
            "flex gap-3 text-sm leading-relaxed text-paper/90",
            framed && "px-4 py-3",
          )}
        >
          {marked ? (
            <Mark met={criterion.met} />
          ) : (
            <Circle
              className="mt-[7px] size-2 shrink-0 fill-dim text-dim"
              aria-hidden
            />
          )}
          <span className="min-w-0 break-words">{criterion.text}</span>
        </li>
      ))}
    </ul>
  );
}

const TONES = {
  quiet: "border-line text-mute",
  fit: "border-fit/60 text-fit",
  ok: "border-ok/60 text-ok",
  bad: "border-bad/60 text-bad",
};

/** Where a request stands, as a small outlined label. */
export function StatusChip({
  tone,
  children,
}: {
  tone: keyof typeof TONES;
  children: string;
}) {
  return (
    <span
      className={cx(
        "shrink-0 whitespace-nowrap rounded-full border px-2 py-1 font-mono text-[9.5px] uppercase leading-none",
        TONES[tone],
      )}
    >
      {children}
    </span>
  );
}
