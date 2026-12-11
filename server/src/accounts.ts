/**
 * Accounts: signing up and in, the steps before a first upload, and claiming uploads.
 *
 * The web app calls it. This file holds the rules; `accountStorage.ts` does the talking to DynamoDB
 * and `google.ts` the talking to Google. The requests and replies are described in
 * docs/AWS_INTEGRATION.md.
 */
import { POLICY_VERSIONS } from "../../web/src/legal/policies.ts";
import type { Google, GoogleIdentity, GoogleTrip } from "./google.ts";
import { answer, ApiError, type ApiRequest, bearer, hash, type Log, networkOf, newId, ok, parseBody, type Reply } from "./http.ts";
import { checkPassword, hashPassword } from "./passwords.ts";
import type { UploadRecord } from "./uploads.ts";

const MINUTE_MS = 60 * 1000;
export const SESSION_TTL_MS = 30 * 24 * 60 * MINUTE_MS;
export const GOOGLE_TRIP_TTL_MS = 10 * MINUTE_MS;
const MIN_PASSWORD_LENGTH = 8;
/** Long enough for any password manager, short enough that nobody can send a huge one to hash. */
const MAX_PASSWORD_LENGTH = 256;

/** Counted before a password is checked, so guessing is slow and can't tie up the server. */
export const NETWORK_LIMIT = { tries: 30, windowMs: 15 * MINUTE_MS };
export const EMAIL_LIMIT = { tries: 50, windowMs: 60 * MINUTE_MS };

export interface PolicyAcceptance {
  usageAgreementVersion: string;
  privacyPolicyVersion: string;
  sellerLicensingVersion: string;
  ownershipAttestation: true;
  acceptedAt: string;
}

export interface UserRecord {
  id: string;
  email: string;
  name: string;
  createdAt: string;
  /** Missing for an account that signs in with Google. */
  passwordHash?: string;
  googleSub?: string;
  /** Goes up to sign this account out everywhere: a session only counts while it has the same number. */
  sessionVersion: number;
  tutorialCompletedAt?: string;
  policiesAccepted?: PolicyAcceptance;
  quoteRequestedAt?: string;
  /** Ids of the uploads this account claimed. */
  uploads?: Set<string>;
}

export interface Session {
  userId: string;
  version: number;
  expiresAt: Date;
}

export interface AccountStorage {
  /** Counts one try. False once `key` has had `tries` of them in this window. */
  allow(key: string, limit: { tries: number; windowMs: number }, now: Date): Promise<boolean>;
  /** False when the email or the Google account already has an account. */
  createUser(user: UserRecord): Promise<boolean>;
  getUser(id: string): Promise<UserRecord | null>;
  findByEmail(email: string): Promise<UserRecord | null>;
  findByGoogle(sub: string): Promise<UserRecord | null>;
  /** Moves an account to signing in with Google: its password stops working and every session ends. */
  switchToGoogle(user: UserRecord, sub: string): Promise<UserRecord>;
  /** Keeps the first time, if there already is one. */
  completeTutorial(userId: string, at: Date): Promise<UserRecord>;
  acceptPolicies(userId: string, acceptance: PolicyAcceptance): Promise<UserRecord>;
  saveSession(tokenHash: string, session: Session): Promise<void>;
  getSession(tokenHash: string): Promise<Session | null>;
  endSession(tokenHash: string, now: Date): Promise<void>;
  saveGoogleTrip(stateHash: string, trip: GoogleTrip, expiresAt: Date): Promise<void>;
  /** Works once for each trip. */
  takeGoogleTrip(stateHash: string, now: Date): Promise<GoogleTrip | null>;
  /** A finished upload, by the hash of its claim token. */
  findClaim(claimTokenHash: string): Promise<UploadRecord | null>;
  getUploads(ids: string[]): Promise<UploadRecord[]>;
  /** Gives the upload to this account. False when another account has it. */
  claim(uploadId: string, userId: string): Promise<boolean>;
}

export interface AccountOptions {
  storage: AccountStorage;
  /** Null until a Google OAuth client is set up. */
  google: Google | null;
  log?: Log;
  now?: () => Date;
  /** Only tests change this: the real cost makes each sign-in take a moment. */
  passwordCost?: number;
}

/** Agreeing covers the versions that were shown. A newer one has to be agreed to again. */
function isCurrent(accepted: PolicyAcceptance | undefined): accepted is PolicyAcceptance {
  return (
    accepted?.usageAgreementVersion === POLICY_VERSIONS.usageAgreement &&
    accepted.privacyPolicyVersion === POLICY_VERSIONS.privacyPolicy &&
    accepted.sellerLicensingVersion === POLICY_VERSIONS.sellerLicensing
  );
}

/** An account as its owner sees it. The hashes and Google id never leave the server. */
function toUser(user: UserRecord) {
  return {
    id: user.id,
    email: user.email,
    name: user.name,
    createdAt: user.createdAt,
    policiesAccepted: isCurrent(user.policiesAccepted) ? user.policiesAccepted : null,
    tutorialCompletedAt: user.tutorialCompletedAt ?? null,
    quoteRequestedAt: user.quoteRequestedAt ?? null,
  };
}

/** An upload as the web app's `Listing`. Repos, tasks and estimates aren't part of this server yet. */
function toListing(upload: UploadRecord, claimToken = "") {
  const { sessionCount, agents, projects } = upload.summary;
  return {
    id: upload.listingId,
    // Only its hash is kept, so it can only be repeated to whoever just sent it.
    claimToken,
    ownerId: upload.ownerId ?? null,
    status: upload.ownerId ? "pending_repos" : "unclaimed",
    createdAt: upload.createdAt,
    sessionCount,
    agents,
    projects: projects.map((p) => ({ ...p, connected: false })),
    github: [],
    tokenCount: projects.reduce((sum, p) => sum + (p.onGitHub ? p.tokenCount : 0), 0),
    estimate: { lowUsd: 0, highUsd: 0 },
    processingStages: [],
    processingEtaText: "",
    tasks: [],
    buyerSamples: [],
  };
}

/** What a claim link shows. Once someone has the upload, an old link gives away counts and nothing else. */
function toClaim(upload: UploadRecord, claimToken: string) {
  const listing = toListing(upload, claimToken);
  if (!upload.ownerId) return listing;
  const projects = listing.projects.map((p, i) => ({ ...p, id: String(i), name: "", remote: null }));
  return { ...listing, ownerId: null, projects };
}

function readEmail(value: unknown): string {
  const email = typeof value === "string" ? value.trim().toLowerCase() : "";
  if (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) throw new ApiError(400, "Enter a valid email address.");
  return email;
}

export function createAccountApi(options: AccountOptions) {
  const { storage, google } = options;
  const log = options.log ?? (() => {});
  const now = options.now ?? (() => new Date());

  /** Checked against when there is no account, so a missing one takes as long to refuse as a wrong password. */
  let nobody: Promise<string> | undefined;

  async function limitTries(req: ApiRequest, email?: string): Promise<void> {
    const at = now();
    // In this order, so a network that is already blocked can't use up someone else's email limit.
    const allowed =
      (await storage.allow(`network ${networkOf(req.ip)}`, NETWORK_LIMIT, at)) &&
      (email === undefined || (await storage.allow(`email ${email}`, EMAIL_LIMIT, at)));
    if (!allowed) throw new ApiError(429, "Too many tries. Wait a few minutes, then try again.");
  }

  async function signedIn(user: UserRecord): Promise<Reply> {
    const accessToken = newId("ses", 32);
    await storage.saveSession(hash(accessToken), {
      userId: user.id,
      version: user.sessionVersion,
      expiresAt: new Date(now().getTime() + SESSION_TTL_MS),
    });
    return ok({ user: toUser(user), accessToken });
  }

  async function currentUser(req: ApiRequest): Promise<UserRecord> {
    const token = bearer(req);
    const session = token && (await storage.getSession(hash(token)));
    const user = session && session.expiresAt > now() ? await storage.getUser(session.userId) : null;
    if (!session || !user || user.sessionVersion !== session.version) throw new ApiError(401, "Sign in first.");
    return user;
  }

  async function register(req: ApiRequest): Promise<Reply> {
    const body = parseBody(req.body);
    const email = readEmail(body.email);
    const { password } = body;
    if (typeof password !== "string" || [...password].length < MIN_PASSWORD_LENGTH) {
      throw new ApiError(400, `Use at least ${MIN_PASSWORD_LENGTH} characters for your password.`);
    }
    if (password.length > MAX_PASSWORD_LENGTH) {
      throw new ApiError(400, `Use at most ${MAX_PASSWORD_LENGTH} characters for your password.`);
    }
    await limitTries(req, email);
    const taken = new ApiError(409, "Try signing in with this email.");
    if (await storage.findByEmail(email)) throw taken;
    const name = typeof body.name === "string" ? body.name.trim().slice(0, 100) : "";
    const user: UserRecord = {
      id: newId("usr"),
      email,
      name: name || email.split("@")[0],
      createdAt: now().toISOString(),
      passwordHash: await hashPassword(password, options.passwordCost),
      sessionVersion: 1,
    };
    if (!(await storage.createUser(user))) throw taken;
    log({ event: "account.created", userId: user.id, with: "password" });
    return signedIn(user);
  }

  async function login(req: ApiRequest): Promise<Reply> {
    const body = parseBody(req.body);
    const email = readEmail(body.email);
    const password = typeof body.password === "string" ? body.password.slice(0, MAX_PASSWORD_LENGTH + 1) : "";
    await limitTries(req, email);
    const user = await storage.findByEmail(email);
    if (user && !user.passwordHash) throw new ApiError(401, "Continue with Google to sign in with this email.");
    nobody ??= hashPassword(newId("none"), options.passwordCost);
    const matches = await checkPassword(password, user?.passwordHash ?? (await nobody));
    if (!user || !matches) throw new ApiError(401, "Check your email and password, then try again.");
    return signedIn(user);
  }

  async function leaveForGoogle(req: ApiRequest): Promise<Reply> {
    if (!google) throw new ApiError(503, "Google sign-in isn't available. Use your email and a password.");
    await limitTries(req);
    const state = newId("st", 32);
    const trip = { verifier: newId("v", 32), nonce: newId("n") };
    await storage.saveGoogleTrip(hash(state), trip, new Date(now().getTime() + GOOGLE_TRIP_TTL_MS));
    return ok({ url: google.signInUrl(state, trip) });
  }

  async function accountFor(identity: GoogleIdentity): Promise<UserRecord> {
    const known = await storage.findByGoogle(identity.sub);
    if (known) return known;
    const sameEmail = await storage.findByEmail(identity.email);
    if (sameEmail) {
      // Nobody checked that whoever set the password owns this address. Google has, but only for
      // mailboxes it runs. Then the account is theirs, and the password and old sessions stop working.
      if (sameEmail.googleSub || !identity.ownsMailbox) {
        throw new ApiError(409, "This email already has an account. Sign in the way you did before.");
      }
      log({ event: "account.switched-to-google", userId: sameEmail.id });
      return storage.switchToGoogle(sameEmail, identity.sub);
    }
    const user: UserRecord = {
      id: newId("usr"),
      email: identity.email,
      name: identity.email.split("@")[0],
      createdAt: now().toISOString(),
      googleSub: identity.sub,
      sessionVersion: 1,
    };
    if (!(await storage.createUser(user))) throw new ApiError(409, "Try signing in again.");
    log({ event: "account.created", userId: user.id, with: "google" });
    return user;
  }

  async function backFromGoogle(req: ApiRequest): Promise<Reply> {
    const { code, state } = parseBody(req.body);
    if (!google || typeof code !== "string" || typeof state !== "string") {
      throw new ApiError(400, "Google didn't finish signing you in.");
    }
    const trip = await storage.takeGoogleTrip(hash(state), now());
    if (!trip) throw new ApiError(400, "This Google sign-in expired. Try again.");
    return signedIn(await accountFor(await google.identify(code, trip)));
  }

  async function acceptPolicies(req: ApiRequest): Promise<Reply> {
    const user = await currentUser(req);
    const body = parseBody(req.body);
    if (body.ownershipAttestation !== true) throw new ApiError(400, "Confirm you have the right to license this.");
    const acceptance = {
      usageAgreementVersion: body.usageAgreementVersion,
      privacyPolicyVersion: body.privacyPolicyVersion,
      sellerLicensingVersion: body.sellerLicensingVersion,
      ownershipAttestation: true,
      acceptedAt: now().toISOString(),
    } as PolicyAcceptance;
    if (!isCurrent(acceptance)) throw new ApiError(409, "The agreements changed. Reload the page to see the new ones.");
    return ok(toUser(await storage.acceptPolicies(user.id, acceptance)));
  }

  async function claimed(token: string): Promise<UploadRecord> {
    const upload = await storage.findClaim(hash(token));
    if (!upload) throw new ApiError(404, "Upload not found.");
    return upload;
  }

  async function attach(req: ApiRequest, token: string): Promise<Reply> {
    const user = await currentUser(req);
    const upload = await claimed(token);
    if (!(await storage.claim(upload.id, user.id))) {
      throw new ApiError(409, "This upload already belongs to another account.");
    }
    if (!upload.ownerId) log({ event: "upload.claimed", uploadId: upload.id, userId: user.id });
    return ok(toListing({ ...upload, ownerId: user.id }, token));
  }

  async function myUploads(req: ApiRequest): Promise<UploadRecord[]> {
    const user = await currentUser(req);
    const uploads = await storage.getUploads([...(user.uploads ?? [])]);
    return uploads.filter((u) => u.ownerId === user.id);
  }

  async function route(req: ApiRequest): Promise<Reply> {
    switch (`${req.method} ${req.path}`) {
      case "POST /v1/auth/register":
        return register(req);
      case "POST /v1/auth/login":
        return login(req);
      case "POST /v1/auth/google/url":
        return leaveForGoogle(req);
      case "POST /v1/auth/google":
        return backFromGoogle(req);
      case "GET /v1/auth/me":
        return ok(toUser(await currentUser(req)));
      case "POST /v1/auth/logout": {
        const token = bearer(req);
        if (token) await storage.endSession(hash(token), now());
        return ok({});
      }
      case "POST /v1/account/tutorial/complete":
        return ok(toUser(await storage.completeTutorial((await currentUser(req)).id, now())));
      case "POST /v1/account/policies/accept":
        return acceptPolicies(req);
      case "GET /v1/listings":
        return ok((await myUploads(req)).map((u) => toListing(u)));
    }
    const claim = /^\/v1\/claim\/(clm_[\w-]{1,64})(\/attach)?$/.exec(req.path);
    if (claim && req.method === "GET" && !claim[2]) return ok(toClaim(await claimed(claim[1]), claim[1]));
    if (claim && req.method === "POST" && claim[2]) return attach(req, claim[1]);

    const listing = /^\/v1\/listings\/(lst_[\w-]{1,64})$/.exec(req.path);
    if (listing && req.method === "GET") {
      const found = (await myUploads(req)).find((u) => u.listingId === listing[1]);
      // Someone else's listing and one that doesn't exist get the same answer.
      if (!found) throw new ApiError(404, "Listing not found.");
      return ok(toListing(found));
    }
    throw new ApiError(404, "Not found.");
  }

  return answer(route, log);
}
