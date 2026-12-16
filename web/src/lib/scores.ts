import type { TaskCard } from "../api/types";

/** What each score is called wherever a person reads it. Change a label here and nowhere else. */
export const SCORE_LABELS: Record<keyof TaskCard["scores"], string> = {
  frontierScore: "FrontierScore",
  difficulty: "Difficulty",
  specClarity: "Spec clarity",
  hours: "Expert time",
  verifiability: "Verifiability",
  completeness: "Completeness",
};

/** "45 min", "2.5 h", "25 h" */
export function formatHours(hours: number): string {
  if (hours < 1) return `${Math.round(hours * 60)} min`;
  if (hours < 10) return `${Number(hours.toFixed(1))} h`;
  return `${Math.round(hours)} h`;
}

/**
 * Hours on a 0 to 100 scale, where each doubling is the same length and 320 hours (2 working
 * months) fills the bar: the CLI draws the same.
 */
export const hoursShare = (hours: number) =>
  Math.max(
    0,
    Math.min(100, (100 * Math.log1p(Math.max(hours, 0))) / Math.log1p(320)),
  );
