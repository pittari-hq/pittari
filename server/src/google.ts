/** Sign in with Google: where to send someone, and who Google says they are when they come back. */
import { createHash } from "node:crypto";
import { ApiError } from "./http.ts";

export interface GoogleIdentity {
  /** Google's own id for the account. It stays the same when the email address changes. */
  sub: string;
  email: string;
  /** Google runs this mailbox, so whoever signed in owns the address today. */
  ownsMailbox: boolean;
}

/** Kept on the server between leaving for Google and coming back. */
export interface GoogleTrip {
  verifier: string;
  nonce: string;
}

export interface Google {
  signInUrl(state: string, trip: GoogleTrip): string;
  identify(code: string, trip: GoogleTrip): Promise<GoogleIdentity>;
}

export interface GoogleOptions {
  clientId: string;
  clientSecret: () => Promise<string>;
  /** Must match the OAuth client's settings at Google exactly. */
  redirectUri: string;
  fetch?: typeof globalThis.fetch;
  now?: () => Date;
}

const DIDNT_FINISH = "Google didn't finish signing you in.";
const ISSUERS = ["https://accounts.google.com", "accounts.google.com"];

export function createGoogle(options: GoogleOptions): Google {
  const { clientId, redirectUri } = options;
  const request = options.fetch ?? globalThis.fetch;
  const now = options.now ?? (() => new Date());

  return {
    signInUrl(state, trip) {
      const url = new URL("https://accounts.google.com/o/oauth2/v2/auth");
      url.search = new URLSearchParams({
        client_id: clientId,
        redirect_uri: redirectUri,
        response_type: "code",
        scope: "openid email",
        state,
        nonce: trip.nonce,
        code_challenge: createHash("sha256").update(trip.verifier).digest("base64url"),
        code_challenge_method: "S256",
        prompt: "select_account",
      }).toString();
      return url.href;
    },

    async identify(code, trip) {
      const res = await request("https://oauth2.googleapis.com/token", {
        method: "POST",
        body: new URLSearchParams({
          code,
          client_id: clientId,
          client_secret: await options.clientSecret(),
          redirect_uri: redirectUri,
          grant_type: "authorization_code",
          code_verifier: trip.verifier,
        }),
        signal: AbortSignal.timeout(10_000),
      });
      if (!res.ok) throw new ApiError(400, DIDNT_FINISH);
      const { id_token } = (await res.json()) as { id_token?: string };

      // The token came straight from Google over HTTPS, so it needs no signature check (OpenID Connect
      // Core 3.1.3.7). What it says still has to be about this app and this sign-in.
      let claims: Record<string, unknown>;
      try {
        claims = JSON.parse(Buffer.from(String(id_token).split(".")[1], "base64url").toString("utf8"));
      } catch {
        throw new ApiError(400, DIDNT_FINISH);
      }
      const valid =
        ISSUERS.includes(claims.iss as string) &&
        claims.aud === clientId &&
        claims.nonce === trip.nonce &&
        Number(claims.exp) * 1000 > now().getTime() &&
        typeof claims.sub === "string" &&
        claims.sub !== "" &&
        typeof claims.email === "string";
      if (!valid) throw new ApiError(400, DIDNT_FINISH);
      if (claims.email_verified !== true) throw new ApiError(400, "Verify your email address with Google first.");
      const email = (claims.email as string).toLowerCase();
      // Any other address was checked once, when the Google account was made, and may have changed hands.
      return { sub: claims.sub as string, email, ownsMailbox: email.endsWith("@gmail.com") || Boolean(claims.hd) };
    },
  };
}
