/**
 * Accounts: signing up and in, the steps before a first upload, and claiming uploads.
 *
 * The web app calls it. This file holds the rules; `accountStorage.ts` does the talking to DynamoDB
 * and `google.ts` the talking to Google. The requests and replies are described in
 * docs/AWS_INTEGRATION.md.
 */
import { POLICY_VERSIONS } from "../../web/src/legal/policies.ts";
import type { CliSignIn } from "./cliSignIn.ts";
import { compose, letters, type Mailer } from "./email.ts";
import type { Google, GoogleIdentity, GoogleTrip } from "./google.ts";
import {
  answer,
  ApiError,
  type ApiRequest,
  bearer,
  hash,
  type Log,
  networkOf,
  newId,
  ok,
  parseBody,
  type Reply,
} from "./http.ts";
import { checkPassword, hashPassword } from "./passwords.ts";
import type { UploadRecord, UploadTask } from "./uploads.ts";

const MINUTE_MS = 60 * 1000;
export const SESSION_TTL_MS = 30 * 24 * 60 * MINUTE_MS;
export const GOOGLE_TRIP_TTL_MS = 10 * MINUTE_MS;
const MIN_PASSWORD_LENGTH = 8;
/** Long enough for any password manager, short enough that nobody can send a huge one to hash. */
const MAX_PASSWORD_LENGTH = 256;

/** Counted before a password is checked, so guessing is slow and can't tie up the server. */
export const NETWORK_LIMIT = { tries: 30, windowMs: 15 * MINUTE_MS };
export const EMAIL_LIMIT = { tries: 50, windowMs: 60 * MINUTE_MS };
/** The sign-up form asks whether a username is free as it is typed, so this allows many more than a sign-in. */
export const USERNAME_CHECK_LIMIT = { tries: 300, windowMs: 15 * MINUTE_MS };
export const EMAIL_LINK_LIMIT = { tries: 3, windowMs: 60 * MINUTE_MS };
export const EMAIL_LINK_TTL_MS = 24 * 60 * MINUTE_MS;

/** 3 to 20 lowercase letters, digits and hyphens, starting with a letter or digit. */
const USERNAME = /^[a-z0-9][a-z0-9-]{2,19}$/;
const USERNAME_TAKEN = "That username is taken.";

export interface PolicyAcceptance {
  usageAgreementVersion: string;
  privacyPolicyVersion: string;
  sellerLicensingVersion: string;
  /** Only on an acceptance from before the terms of use covered it. Nothing asks for it now. */
  ownershipAttestation?: true;
  acceptedAt: string;
}

export interface UserRecord {
  id: string;
  email: string;
  /** What the account was called before usernames. Public pages show it only while there is no username. */
  name: string;
  /**
   * Lowercase, and no two accounts share one. Missing for an account made with Google or from before
   * usernames, until it picks one.
   */
  username?: string;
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
  /** What public pages call this account, so they never show its id or email. Older accounts get one when next seen. */
  profileId?: string;
  /** Ids of the task definitions this account holds. */
  cards?: Set<string>;
  /** When whoever holds the account proved the address is theirs, by opening a link sent to it. */
  emailConfirmedAt?: string;
  /** When they asked for their uploaded sessions and code to be deleted, and when that was done. */
  deletionRequestedAt?: string;
  deletionDoneAt?: string;
}

/** Whether mail may go to this account's address. Google has checked the address of anyone it signs in. */
export const isConfirmed = (user: UserRecord): boolean => Boolean(user.emailConfirmedAt || user.googleSub);

/** Lists the founder works through by hand. Each is a set of ids in one item, since the table can't be searched. */
export type Queue = "paid" | "deletions";

export interface Session {
  userId: string;
  version: number;
  expiresAt: Date;
}

export interface AccountStorage {
  /** Counts one try. False once `key` has had `tries` of them in this window. */
  allow(key: string, limit: { tries: number; windowMs: number }, now: Date): Promise<boolean>;
  /**
   * All or nothing. `username-taken` when another account has the username, `account-exists` when the
   * email or the Google account already has an account.
   */
  createUser(user: UserRecord): Promise<"created" | "account-exists" | "username-taken">;
  findByUsername(username: string): Promise<UserRecord | null>;
  /** For an account with no username. Null when it already has one, or another account took this one. */
  setUsername(userId: string, username: string): Promise<UserRecord | null>;
  getUser(id: string): Promise<UserRecord | null>;
  findByEmail(email: string): Promise<UserRecord | null>;
  findByGoogle(sub: string): Promise<UserRecord | null>;
  findByProfile(profileId: string): Promise<UserRecord | null>;
  /** For an account from before profiles. Keeps the one it has when another request got there first. */
  addProfile(userId: string, profileId: string): Promise<UserRecord>;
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
  saveEmailConfirmation(tokenHash: string, userId: string, expiresAt: Date): Promise<void>;
  /** Works once for each link. The account it was sent to, or null. */
  takeEmailConfirmation(tokenHash: string, now: Date): Promise<string | null>;
  /** Keeps the first time, if there already is one. */
  confirmEmail(userId: string, at: Date): Promise<UserRecord>;
  /** Keeps the first time of a request that is still open. */
  requestDeletion(userId: string, at: Date): Promise<UserRecord>;
  /** The account no longer holds any upload, and its request is done. */
  finishDeletion(userId: string, at: Date): Promise<UserRecord>;
  /** Empties the account and frees its email and username. DynamoDB clears the rest away. */
  deleteUser(user: UserRecord, at: Date): Promise<void>;
  queueAdd(queue: Queue, id: string): Promise<void>;
  queueRemove(queue: Queue, id: string): Promise<void>;
  queueList(queue: Queue): Promise<string[]>;
  saveCliSignIn(codeHash: string, secretHash: string, expiresAt: Date): Promise<void>;
  /** Null once it has expired. */
  getCliSignIn(codeHash: string, now: Date): Promise<CliSignIn | null>;
  /** False when another account approved it first, or it has expired. */
  approveCliSignIn(codeHash: string, userId: string, now: Date): Promise<boolean>;
  /** Works once for each approved sign-in. The account that approved it, or null. */
  takeCliSignIn(codeHash: string, now: Date): Promise<string | null>;
  /** A CLI's token is kept apart from the web app's sessions, so neither ever works as the other. */
  saveCliToken(tokenHash: string, session: Session): Promise<void>;
  getCliToken(tokenHash: string): Promise<Session | null>;
  endCliToken(tokenHash: string, now: Date): Promise<void>;
}

export interface AccountOptions {
  storage: AccountStorage;
  /** Null until a Google OAuth client is set up. */
  google: Google | null;
  log?: Log;
  now?: () => Date;
  /** Only tests change this: the real cost makes each sign-in take a moment. */
  passwordCost?: number;
  /** Marks an upload whose task definitions all came again in a newer one, so its files are deleted. */
  retireUpload?: (upload: UploadRecord, replacedBy: string, at: Date) => Promise<void>;
  /** Has Pittari check an upload that just got an owner. */
  verify?: (upload: UploadRecord) => Promise<void>;
  /** Sends the "confirm your email" link. Without one, nobody is asked to confirm. */
  mailer?: Mailer;
  /** Where that link opens, for example https://app.pittari.com. */
  webUrl?: string;
}

/**
 * A task definition counts only in the newest upload that holds it: uploading a task again replaces it.
 * `kept` is what each upload still holds. `replaced` names, for each upload that holds nothing anymore,
 * the newer upload that took its place.
 */
export function newestUploads(uploads: UploadRecord[]): {
  kept: Map<string, UploadTask[]>;
  replaced: Map<string, string>;
} {
  const newestFirst = [...uploads].sort((a, b) => b.createdAt.localeCompare(a.createdAt) || b.id.localeCompare(a.id));
  const holder = new Map<string, string>();
  const kept = new Map<string, UploadTask[]>();
  const replaced = new Map<string, string>();
  for (const upload of newestFirst) {
    const tasks = upload.summary.tasks ?? [];
    const mine = tasks.filter((t) => !holder.has(t.id));
    kept.set(upload.id, mine);
    if (tasks.length && !mine.length) {
      // Named after the newest upload that holds any of its tasks.
      const holders = new Set(tasks.map((t) => holder.get(t.id)));
      replaced.set(upload.id, newestFirst.find((u) => holders.has(u.id))!.id);
    }
    for (const t of mine) holder.set(t.id, upload.id);
  }
  return { kept, replaced };
}

/** An account's uploads, leaving out any a newer one replaced. `more` are ids it was only just given. */
async function ownedBy(
  storage: Pick<AccountStorage, "getUploads">,
  user: UserRecord,
  more: string[] = [],
): Promise<UploadRecord[]> {
  const uploads = await storage.getUploads([...new Set([...(user.uploads ?? []), ...more])]);
  return uploads.filter((u) => u.ownerId === user.id && !u.replacedAt);
}

/**
 * Gives an upload to an account, from a claim link or from a signed-in CLI. Pittari then checks it,
 * and older uploads whose task definitions all came again are deleted; a failure there only delays
 * that. Returns the account's uploads, or null when another account has this one.
 */
export async function giveUpload(
  options: Pick<AccountOptions, "storage" | "retireUpload" | "verify" | "log" | "now">,
  upload: UploadRecord,
  user: UserRecord,
): Promise<UploadRecord[] | null> {
  const { storage } = options;
  const log = options.log ?? (() => {});
  if (!(await storage.claim(upload.id, user.id))) return null;
  if (!upload.ownerId) {
    log({ event: "upload.claimed", uploadId: upload.id, userId: user.id });
    await options.verify?.({ ...upload, ownerId: user.id });
  }
  const mine = await ownedBy(storage, user, [upload.id]);
  const { replaced } = newestUploads(mine);
  for (const old of mine) {
    const by = replaced.get(old.id);
    if (!by || !options.retireUpload) continue;
    try {
      await options.retireUpload(old, by, (options.now ?? (() => new Date()))());
      log({ event: "upload.replaced", uploadId: old.id, replacedBy: by });
    } catch (err) {
      log({ event: "upload.replace_failed", uploadId: old.id, error: String(err) });
    }
  }
  return mine;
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
export function toUser(user: UserRecord) {
  return {
    id: user.id,
    profileId: user.profileId ?? null,
    email: user.email,
    name: user.name,
    username: user.username ?? null,
    createdAt: user.createdAt,
    policiesAccepted: isCurrent(user.policiesAccepted) ? user.policiesAccepted : null,
    tutorialCompletedAt: user.tutorialCompletedAt ?? null,
    quoteRequestedAt: user.quoteRequestedAt ?? null,
    emailConfirmed: isConfirmed(user),
    // Shown until the data is gone, and again if they ask a second time.
    deletionRequestedAt:
      user.deletionRequestedAt && !(user.deletionDoneAt && user.deletionDoneAt >= user.deletionRequestedAt)
        ? user.deletionRequestedAt
        : null,
  };
}

/** An upload as the web app's `Listing`. Repos, tasks and estimates aren't part of this server yet. */
function toListing(upload: UploadRecord, claimToken = "", tasks = upload.summary.tasks ?? []) {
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
    // Uploads from before files were sent have no file count.
    projects: projects.map((p) => ({ ...p, fileCount: p.fileCount ?? 0, connected: false })),
    github: [],
    // What could become tasks: repos that can be connected, and projects whose files were uploaded.
    tokenCount: projects.reduce((sum, p) => sum + (p.onGitHub || (p.fileCount ?? 0) > 0 ? p.tokenCount : 0), 0),
    estimate: { lowUsd: 0, highUsd: 0 },
    processingStages: [],
    processingEtaText: "",
    tasks: [],
    // The task definitions whose sessions and code came in this upload.
    taskDefinitions: tasks,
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

export function readEmail(value: unknown): string {
  const email = typeof value === "string" ? value.trim().toLowerCase() : "";
  if (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email))
    throw new ApiError(400, "Enter a valid email address.");
  return email;
}

/** Usernames ignore case, so one is always kept and compared in lowercase. */
export function readUsername(value: unknown): string {
  const username = typeof value === "string" ? value.trim().toLowerCase() : "";
  if (!USERNAME.test(username)) {
    throw new ApiError(400, "Use 3 to 20 lowercase letters, numbers or hyphens for your username.");
  }
  return username;
}

/** What public pages call an account. */
export const shownAs = (user: UserRecord): string => user.username ?? user.name;

type Profiles = Pick<AccountStorage, "addProfile">;

/** An account from before profiles gets its public id the first time it is seen again. */
const withProfile = (storage: Profiles, user: UserRecord): Promise<UserRecord> =>
  user.profileId ? Promise.resolve(user) : storage.addProfile(user.id, newId("prf"));

/** The account whose session came with the request. Every API finds who is signed in this way. */
export async function signedInUser(
  storage: Pick<AccountStorage, "getSession" | "getUser"> & Profiles,
  req: ApiRequest,
  now: Date,
): Promise<UserRecord> {
  const token = bearer(req);
  const session = token && (await storage.getSession(hash(token)));
  const user = session && session.expiresAt > now ? await storage.getUser(session.userId) : null;
  if (!session || !user || user.sessionVersion !== session.version) throw new ApiError(401, "Sign in first.");
  return withProfile(storage, user);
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

  async function signedIn(found: UserRecord): Promise<Reply> {
    const user = await withProfile(storage, found);
    const accessToken = newId("ses", 32);
    await storage.saveSession(hash(accessToken), {
      userId: user.id,
      version: user.sessionVersion,
      expiresAt: new Date(now().getTime() + SESSION_TTL_MS),
    });
    return ok({ user: toUser(user), accessToken });
  }

  const currentUser = (req: ApiRequest) => signedInUser(storage, req, now());

  /** Emails a link that proves the address is theirs. A failure only means they ask again later. */
  async function sendConfirmation(user: UserRecord): Promise<boolean> {
    if (!options.mailer || !options.webUrl || isConfirmed(user)) return false;
    const token = newId("eml", 32);
    const at = now();
    try {
      await storage.saveEmailConfirmation(hash(token), user.id, new Date(at.getTime() + EMAIL_LINK_TTL_MS));
      await options.mailer.send(compose(user.email, letters.confirmEmail(`${options.webUrl}/confirm-email/${token}`)));
      return true;
    } catch (err) {
      log({ event: "email.failed", kind: "confirmEmail", error: String(err) });
      return false;
    }
  }

  async function askToConfirm(req: ApiRequest): Promise<Reply> {
    const user = await currentUser(req);
    if (isConfirmed(user)) return ok(toUser(user));
    if (!(await storage.allow(`confirm-email ${user.id}`, EMAIL_LINK_LIMIT, now()))) {
      throw new ApiError(429, "Too many emails sent. Wait an hour, then try again.");
    }
    if (!(await sendConfirmation(user))) throw new ApiError(502, "We couldn't email you. Try again in a minute.");
    return ok(toUser(user));
  }

  /** Whoever opens the link has the mailbox, signed in or not. */
  async function confirmEmail(req: ApiRequest): Promise<Reply> {
    const { token } = parseBody(req.body);
    await limitTries(req);
    const userId = typeof token === "string" ? await storage.takeEmailConfirmation(hash(token), now()) : null;
    if (!userId) throw new ApiError(400, "This link expired. Send a new one from Settings.");
    await storage.confirmEmail(userId, now());
    log({ event: "account.email-confirmed", userId });
    return ok({});
  }

  async function register(req: ApiRequest): Promise<Reply> {
    const body = parseBody(req.body);
    const email = readEmail(body.email);
    const username = readUsername(body.username);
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
    if (await storage.findByUsername(username)) throw new ApiError(409, USERNAME_TAKEN);
    const user: UserRecord = {
      id: newId("usr"),
      profileId: newId("prf"),
      email,
      name: username,
      username,
      createdAt: now().toISOString(),
      passwordHash: await hashPassword(password, options.passwordCost),
      sessionVersion: 1,
    };
    // The two checks above only give a quicker answer. This write is what keeps a username to one account.
    const created = await storage.createUser(user);
    if (created === "username-taken") throw new ApiError(409, USERNAME_TAKEN);
    if (created !== "created") throw taken;
    log({ event: "account.created", userId: user.id, with: "password" });
    await sendConfirmation(user);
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
      profileId: newId("prf"),
      email: identity.email,
      name: identity.email.split("@")[0],
      createdAt: now().toISOString(),
      googleSub: identity.sub,
      sessionVersion: 1,
    };
    // Google gives no username. The account picks one the first time it opens the web app.
    if ((await storage.createUser(user)) !== "created") throw new ApiError(409, "Try signing in again.");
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

  /** Anyone may ask, signed in or not: usernames are public, and the sign-up form asks as it is typed. */
  async function usernameAvailable(req: ApiRequest, typed: string): Promise<Reply> {
    let username: string;
    try {
      username = readUsername(decodeURIComponent(typed));
    } catch {
      // One that breaks the rules can't be taken by anyone.
      return ok({ available: false });
    }
    if (!(await storage.allow(`usernames network ${networkOf(req.ip)}`, USERNAME_CHECK_LIMIT, now()))) {
      throw new ApiError(429, "Too many tries. Wait a few minutes, then try again.");
    }
    return ok({ available: !(await storage.findByUsername(username)) });
  }

  async function chooseUsername(req: ApiRequest): Promise<Reply> {
    const user = await currentUser(req);
    const username = readUsername(parseBody(req.body).username);
    if (user.username) throw new ApiError(409, "This account already has a username.");
    const changed = await storage.setUsername(user.id, username);
    if (!changed) throw new ApiError(409, USERNAME_TAKEN);
    return ok(toUser(changed));
  }

  async function acceptPolicies(req: ApiRequest): Promise<Reply> {
    const user = await currentUser(req);
    const body = parseBody(req.body);
    const acceptance = {
      usageAgreementVersion: body.usageAgreementVersion,
      privacyPolicyVersion: body.privacyPolicyVersion,
      sellerLicensingVersion: body.sellerLicensingVersion,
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
    const mine = await giveUpload(options, upload, user);
    if (!mine) throw new ApiError(409, "This upload already belongs to another account.");
    const { kept } = newestUploads(mine);
    return ok(toListing({ ...upload, ownerId: user.id }, token, kept.get(upload.id)));
  }

  /** The account's uploads as listings, leaving out any a newer upload replaced. */
  async function myListings(req: ApiRequest) {
    const mine = await ownedBy(storage, await currentUser(req));
    const { kept, replaced } = newestUploads(mine);
    return mine.filter((u) => !replaced.has(u.id)).map((u) => toListing(u, "", kept.get(u.id)));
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
      case "POST /v1/account/username":
        return chooseUsername(req);
      case "POST /v1/account/email-confirmation":
        return askToConfirm(req);
      case "POST /v1/auth/confirm-email":
        return confirmEmail(req);
      case "GET /v1/listings":
        return ok(await myListings(req));
    }
    const username = /^\/v1\/usernames\/([^/]{1,100})$/.exec(req.path);
    if (username && req.method === "GET") return usernameAvailable(req, username[1]);

    const claim = /^\/v1\/claim\/(clm_[\w-]{1,64})(\/attach)?$/.exec(req.path);
    if (claim && req.method === "GET" && !claim[2]) return ok(toClaim(await claimed(claim[1]), claim[1]));
    if (claim && req.method === "POST" && claim[2]) return attach(req, claim[1]);

    const listing = /^\/v1\/listings\/(lst_[\w-]{1,64})$/.exec(req.path);
    if (listing && req.method === "GET") {
      const found = (await myListings(req)).find((l) => l.id === listing[1]);
      // Someone else's listing and one that doesn't exist get the same answer.
      if (!found) throw new ApiError(404, "Listing not found.");
      return ok(found);
    }
    throw new ApiError(404, "Not found.");
  }

  return answer(route, log);
}
