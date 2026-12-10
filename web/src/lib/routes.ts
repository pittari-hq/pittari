import { api, type Listing, type User } from "../api";

/**
 * Setting up, in order: create an account, see how it works, accept the agreements,
 * and only then install the CLI and upload. The first two belong to the account, so
 * they are done once and come before any upload exists.
 */
export const START_PATH = "/start";
export const PRIVACY_PATH = "/privacy";
export const HOW_IT_WORKS_PATH = "/onboarding/how-it-works";
/** A side trip from "how it works", for data that isn't code. */
export const QUOTE_PATH = "/onboarding/quote";
export const AGREEMENTS_PATH = "/onboarding/agreements";
export const UPLOAD_PATH = "/onboarding/upload";

/**
 * Router state for START_PATH, which both creates accounts and signs people in:
 * with this it opens on "Sign in", without it on "Create your account".
 */
export const SIGN_IN = { signIn: true };

/** The step this account still has to do before it can upload, or null once it can. */
export function onboardingPath(user: User): string | null {
  if (!user.tutorialCompletedAt) return HOW_IT_WORKS_PATH;
  if (!user.policiesAccepted) return AGREEMENTS_PATH;
  return null;
}

/** What an upload goes through once it belongs to an account. */
export const STAGES = ["repos", "processing", "ready"] as const;
export type Stage = (typeof STAGES)[number];

/** The furthest step this listing has reached. */
export function stageOf(listing: Listing): Stage {
  if (listing.status === "ready") return "ready";
  if (listing.status === "processing") return "processing";
  return "repos";
}

export function pathForStage(listingId: string, stage: Stage): string {
  // Tasks from every upload are listed together on the main page.
  if (stage === "ready") return "/";
  if (stage === "processing") return `/listings/${listingId}/processing`;
  return `/onboarding/${listingId}/repos`;
}

/** Where to send someone who opens this listing. */
export function pathFor(listing: Listing): string {
  if (listing.status === "unclaimed") return `/claim/${listing.claimToken}`;
  return pathForStage(listing.id, stageOf(listing));
}

/**
 * Where to go once the agreements are accepted: an upload that is waiting for its
 * repos (someone who ran the CLI first), or else the step that installs the CLI.
 */
export async function pathAfterAgreements(): Promise<string> {
  const waiting = (await api.listMyListings()).find(
    (l) => stageOf(l) === "repos",
  );
  return waiting ? pathFor(waiting) : UPLOAD_PATH;
}
