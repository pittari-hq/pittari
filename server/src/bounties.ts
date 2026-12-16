/**
 * Bounties: the kinds of work buyers are looking for right now, and what a task of that kind is worth.
 *
 * They go out with the rubric (`GET /v1/rubric`), so the CLI gets both in one request that sends nothing.
 * The CLI asks each bounty's question of a session along with the rubric's, on the person's own computer.
 * A task that matches one is quoted at least that bounty's range.
 *
 * The list is bounties.json. A range there is shown to people as what their work could be worth, so
 * every bounty and its range needs the founder's OK before it ships.
 */
import LIST from "./bounties.json" with { type: "json" };
// One copy for the CLI and the server: the CLI ships it, and the server hands out the newest.
import RUBRIC from "../../cli/src/pittari/rubric.json" with { type: "json" };

export interface Bounty {
  /** Lowercase letters, digits and underscores. A task definition names the bounty it matched by this. */
  id: string;
  /** What buyers want, in a few words. Shown beside a matching task. */
  title: string;
  /** A yes/no question about a session. Yes means the task matches. */
  ask: string;
  /** A task scoring below this doesn't match, whatever the answer. */
  minFrontierScore: number;
  estimate: { lowUsd: number; highUsd: number };
}

/** Each one adds a question to every review, so the list stays short. */
export const MAX_BOUNTIES = 20;
export const MAX_BOUNTY_TITLE = 60;
const MAX_ASK = 300;
export const MAX_USD = 100_000;
/** Control characters, broken characters, and the ones that change the direction text is drawn in. */
const UNSAFE = /[\p{Cc}\p{Cs}\u2028\u2029\u202a-\u202e\u2066-\u2069]/u;

function line(value: unknown, most: number, what: string): string {
  if (typeof value !== "string" || !value.trim() || [...value].length > most || UNSAFE.test(value)) {
    throw new Error(`${what} must be 1 to ${most} characters of text on one line.`);
  }
  return value.trim();
}

function whole(value: unknown, least: number, most: number, what: string): number {
  if (typeof value !== "number" || !Number.isInteger(value) || value < least || value > most) {
    throw new Error(`${what} must be a whole number from ${least} to ${most}.`);
  }
  return value;
}

/** The list, checked rule by rule. Throws on the first thing wrong, so a bad list never ships. */
export function checkBounties(list: unknown): Bounty[] {
  if (!Array.isArray(list) || list.length > MAX_BOUNTIES) throw new Error(`bounties must be a list of up to ${MAX_BOUNTIES}.`);
  const seen = new Set<string>();
  return list.map((item, i) => {
    const where = `bounties[${i}]`;
    if (!item || typeof item !== "object" || Array.isArray(item)) throw new Error(`${where} must be an object.`);
    const { id, title, ask, minFrontierScore = 0, estimate } = item as Record<string, unknown>;
    if (typeof id !== "string" || !/^[a-z][a-z0-9_]{0,39}$/.test(id)) {
      throw new Error(`${where}.id must be lowercase letters, digits and underscores.`);
    }
    if (seen.has(id)) throw new Error(`${where}.id is used twice.`);
    seen.add(id);
    const range = (estimate && typeof estimate === "object" ? estimate : {}) as Record<string, unknown>;
    const lowUsd = whole(range.lowUsd, 1, MAX_USD, `${where}.estimate.lowUsd`);
    const highUsd = whole(range.highUsd, lowUsd, MAX_USD, `${where}.estimate.highUsd`);
    return {
      id,
      title: line(title, MAX_BOUNTY_TITLE, `${where}.title`),
      ask: line(ask, MAX_ASK, `${where}.ask`),
      minFrontierScore: whole(minFrontierScore, 0, 100, `${where}.minFrontierScore`),
      estimate: { lowUsd, highUsd },
    };
  });
}

export const BOUNTIES: Bounty[] = checkBounties(LIST);

/** What `GET /v1/rubric` answers: the rubric as the CLI ships it, and today's bounties. */
export const LATEST_RUBRIC = { ...RUBRIC, bounties: BOUNTIES };
