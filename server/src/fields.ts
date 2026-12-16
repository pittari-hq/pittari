/** Checks shared by every API that reads what a stranger sent: one field at a time, and never repeating it. */
import { ApiError } from "./http.ts";

/** No real count comes near this. It keeps a made-up one from being absurd. */
export const MAX_COUNT = 1_000_000_000;

/** Says which field is wrong and what it should be. It never repeats what was sent. */
export const bad = (field: string, rule: string) => new ApiError(400, `${field} must be ${rule}.`);

/** Control characters, broken characters, and the ones that change the direction text is drawn in. */
export const UNSAFE = /[\p{Cc}\p{Cs}\u2028\u2029\u202a-\u202e\u2066-\u2069]/u;

export function part(value: unknown, field: string): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw bad(field, "an object");
  return value as Record<string, unknown>;
}

export function text(value: unknown, field: string, least: number, most: number): string {
  const trimmed = typeof value === "string" ? value.trim() : null;
  // Counted the way people count: an emoji or an accented letter is one character.
  const length = trimmed === null ? -1 : [...trimmed].length;
  if (trimmed === null || length < least || length > most || UNSAFE.test(trimmed)) {
    throw bad(field, `${least} to ${most} characters of text on one line`);
  }
  return trimmed;
}

export function matching(value: unknown, field: string, pattern: RegExp, rule: string): string {
  if (typeof value !== "string" || !pattern.test(value)) throw bad(field, rule);
  return value;
}

export function whole(value: unknown, field: string, most = MAX_COUNT): number {
  if (typeof value !== "number" || !Number.isInteger(value) || value < 0 || value > most) {
    throw bad(field, `a whole number from 0 to ${most}`);
  }
  return value;
}

export const MAX_NAME_LENGTH = 100;
export const MAX_MESSAGE_LENGTH = 1000;

export function readName(value: unknown): string {
  const name = typeof value === "string" ? value.trim() : "";
  if ([...name].length < 1 || [...name].length > MAX_NAME_LENGTH || UNSAFE.test(name)) {
    throw new ApiError(400, `Enter your name, in up to ${MAX_NAME_LENGTH} characters.`);
  }
  return name;
}

/** A buyer's message may have line breaks. Nothing else that text() refuses gets through. */
export function readMessage(value: unknown, least = 1): string {
  const message = typeof value === "string" ? value.replace(/\r\n?/g, "\n").trim() : "";
  const length = [...message].length;
  if (length < least || length > MAX_MESSAGE_LENGTH || UNSAFE.test(message.replaceAll("\n", " "))) {
    throw new ApiError(400, `Write a message of up to ${MAX_MESSAGE_LENGTH} characters.`);
  }
  return message;
}
