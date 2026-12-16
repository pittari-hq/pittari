import { TASK_CATEGORIES, type TaskCard } from "./types";

/** The most cards one upload or one claim can hold. */
export const MAX_CARDS = 20;

type Raw = Record<string, unknown>;

class Reader {
  private readonly raw: Raw;
  private readonly where: string;

  constructor(raw: unknown, where: string) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw))
      throw new Error(`${where} is missing.`);
    this.raw = raw as Raw;
    this.where = where;
  }

  text(key: string, min: number, max: number): string {
    const value = this.raw[key];
    if (typeof value !== "string" || value.length < min || value.length > max)
      throw new Error(`${this.where}.${key} isn't valid.`);
    return value;
  }

  /** A whole number, 0 or more. */
  count(key: string, max = Number.MAX_SAFE_INTEGER): number {
    const value = this.raw[key] as number;
    if (!Number.isInteger(value) || value < 0 || value > max)
      throw new Error(`${this.where}.${key} isn't valid.`);
    return value;
  }

  part(key: string): Reader {
    return new Reader(this.raw[key], `${this.where}.${key}`);
  }

  value(key: string): unknown {
    return this.raw[key];
  }
}

export const SCHEMA = "pittari.task-definition/2";
/** The most questions a rubric has, and so the most answers a card carries. */
const MAX_RUBRIC_ANSWERS = 64;

function yesNo(value: unknown, where: string): boolean | null {
  if (value !== true && value !== false && value !== null)
    throw new Error(`${where} isn't valid.`);
  return value;
}
export const MAX_CRITERIA = 12;
const MAX_CRITERION_LENGTH = 160;

/**
 * One task definition, checked against the rules in docs/TASK_DEFINITION.md, with only the
 * listed fields kept. The real server does the same to every one it is sent. Throws on
 * one that breaks a rule.
 */
export function readTaskCard(raw: unknown): TaskCard {
  const card = new Reader(raw, "card");
  if (card.value("schema") !== SCHEMA)
    throw new Error("card.schema isn't valid.");
  const id = card.text("id", 27, 27);
  if (!/^tc_[0-9a-f]{24}$/.test(id)) throw new Error("card.id isn't valid.");
  const createdAt = card.text("createdAt", 1, 40);
  if (Number.isNaN(Date.parse(createdAt)))
    throw new Error("card.createdAt isn't valid.");

  const task = card.part("task");
  const category = task.value("category") as TaskCard["task"]["category"];
  if (!TASK_CATEGORIES.includes(category))
    throw new Error("card.task.category isn't valid.");
  const languages = task.value("languages");
  if (
    !Array.isArray(languages) ||
    languages.length > 3 ||
    languages.some((l) => typeof l !== "string" || !l || l.length > 40)
  )
    throw new Error("card.task.languages isn't valid.");
  const completed = task.value("completed");
  if (completed !== null && typeof completed !== "boolean")
    throw new Error("card.task.completed isn't valid.");

  const acceptanceCriteria = task.value("acceptanceCriteria");
  if (
    !Array.isArray(acceptanceCriteria) ||
    acceptanceCriteria.length > MAX_CRITERIA ||
    acceptanceCriteria.some(
      (c) => typeof c !== "string" || !c || c.length > MAX_CRITERION_LENGTH,
    )
  )
    throw new Error("card.task.acceptanceCriteria isn't valid.");

  const agent = card.part("agent");
  const work = card.part("work");
  const month = work.text("month", 7, 7);
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(month))
    throw new Error("card.work.month isn't valid.");
  const scores = card.part("scores");
  const hours = scores.value("hours");
  if (
    typeof hours !== "number" ||
    !Number.isFinite(hours) ||
    hours < 0 ||
    hours > 10_000
  )
    throw new Error("card.scores.hours isn't valid.");
  const rubric = card.part("rubric");
  const version = rubric.text("version", 1, 40);
  if (!/^[\w.-]{1,40}$/.test(version))
    throw new Error("card.rubric.version isn't valid.");
  const sent = rubric.value("answers");
  if (
    !sent ||
    typeof sent !== "object" ||
    Array.isArray(sent) ||
    Object.keys(sent).length > MAX_RUBRIC_ANSWERS
  )
    throw new Error("card.rubric.answers isn't valid.");
  const answers: Record<string, boolean | null> = {};
  for (const [key, answer] of Object.entries(sent)) {
    if (!/^[a-z][a-z0-9_]{0,39}$/.test(key))
      throw new Error("card.rubric.answers isn't valid.");
    answers[key] = yesNo(answer, `card.rubric.answers.${key}`);
  }
  const counts = card.part("counts");
  const estimate = card.part("estimate");
  const lowUsd = estimate.count("lowUsd");
  const highUsd = estimate.count("highUsd");
  if (lowUsd > highUsd) throw new Error("card.estimate isn't valid.");
  const matched = card.value("bounty") == null ? null : card.part("bounty");
  if (matched && !/^[a-z][a-z0-9_]{0,39}$/.test(matched.text("id", 1, 40)))
    throw new Error("card.bounty.id isn't valid.");
  const fingerprint = card.text("fingerprint", 64, 64);
  if (!/^[0-9a-f]{64}$/.test(fingerprint))
    throw new Error("card.fingerprint isn't valid.");

  return {
    schema: SCHEMA,
    id,
    createdAt,
    task: {
      title: task.text("title", 1, 80),
      summary: task.text("summary", 0, 240),
      category,
      languages: languages as string[],
      completed,
      acceptanceCriteria: acceptanceCriteria as string[],
    },
    agent: {
      harness: agent.text("harness", 1, 80),
      harnessName: agent.text("harnessName", 1, 80),
      model: agent.text("model", 1, 120),
      modelName: agent.text("modelName", 1, 80),
    },
    work: {
      linesAdded: work.count("linesAdded"),
      linesRemoved: work.count("linesRemoved"),
      filesTouched: work.count("filesTouched"),
      commits: work.count("commits"),
      prompts: work.count("prompts"),
      minutes: work.count("minutes"),
      month,
    },
    scores: {
      frontierScore: scores.count("frontierScore", 100),
      difficulty: scores.count("difficulty", 100),
      specClarity: scores.count("specClarity", 100),
      verifiability: scores.count("verifiability", 100),
      completeness: scores.count("completeness", 100),
      hours: Math.round(hours * 10) / 10,
    },
    rubric: { version, answers },
    counts: {
      corrections: counts.count("corrections"),
      interruptions: counts.count("interruptions"),
      missedBugs: counts.count("missedBugs"),
    },
    estimate: { lowUsd, highUsd },
    ...(matched && {
      bounty: {
        id: matched.text("id", 1, 40),
        title: matched.text("title", 1, 60),
      },
    }),
    fingerprint,
    // This reads what the CLI made, and only a check on Pittari's side makes a card verified.
    verified: false,
    reviewedBy: card.text("reviewedBy", 1, 80),
    cliVersion: card.text("cliVersion", 1, 40),
    url: card.text("url", 1, 200),
  };
}

/** The body of `POST /v1/cards`, and what the CLI hands the dev server: 1 to 20 cards. */
export function readTaskCards(body: unknown): TaskCard[] {
  const cards = (body as { cards?: unknown } | null)?.cards;
  if (!Array.isArray(cards) || cards.length < 1 || cards.length > MAX_CARDS)
    throw new Error(`Send 1 to ${MAX_CARDS} task definitions.`);
  return cards.map(readTaskCard);
}

/**
 * A card as Pittari's own server sent it. The server is the one place that can say a card is
 * verified, so its word is kept here, and only a plain `true` counts.
 */
export function servedCard<T extends TaskCard>(card: T): T {
  return { ...card, verified: card.verified === true };
}
