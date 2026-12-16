import type { User } from "../api";

/** Setting up, in order: create an account, see how it works, accept the agreements. Then the profile. */
export const START_PATH = "/start";
/** Part of creating an account, for one that signed up without a username. */
export const USERNAME_PATH = "/onboarding/username";
export const PRIVACY_PATH = "/privacy";
export const FAQ_PATH = "/faq";
export const HOW_IT_WORKS_PATH = "/onboarding/how-it-works";
/** A side trip from "how it works", for data that isn't code. */
export const QUOTE_PATH = "/onboarding/quote";
export const AGREEMENTS_PATH = "/onboarding/agreements";

/** One task definition as anyone with the link sees it. Its owner also manages it here. */
export const cardPath = (cardId: string) => `/c/${cardId}`;
/** A person's public profile. */
export const profilePath = (profileId: string) => `/u/${profileId}`;
/** A buyer's own page for one request. Emails link here; the token is all it takes to open. */
export const requestPath = (token: string) => `/r/${token}`;
/** Where the "confirm your email" link leads. */
export const confirmEmailPath = (token: string) => `/confirm-email/${token}`;
/** Where `pittari upload` sends someone to sign in. Opening it signed in signs the CLI in. */
export const cliPath = (code: string) => `/cli/${code}`;
/** What the founder does by hand. To anyone else it doesn't exist. */
export const ADMIN_PATH = "/admin";

/**
 * Router state for START_PATH, which both creates accounts and signs people in. It opens on
 * "Create your account"; with this it opens on "Sign in", for someone who has just signed out.
 */
export const SIGN_IN = { signIn: true };

/** The step this account still has to do before its profile opens, or null once it has none. */
export function onboardingPath(user: User): string | null {
  if (!user.username) return USERNAME_PATH;
  if (!user.tutorialCompletedAt) return HOW_IT_WORKS_PATH;
  if (!user.policiesAccepted) return AGREEMENTS_PATH;
  return null;
}

/**
 * Set only when building the landing site (pittari.com), which shows the landing page and nothing else:
 * the web app's address, such as https://app.pittari.com. Empty in the web app itself.
 */
export const APP_URL: string = import.meta.env.VITE_APP_URL ?? "";
