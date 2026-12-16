/**
 * Signing in from the CLI.
 *
 * The CLI asks for a sign-in and shows its link. The person opens it in the web app, signs in and
 * presses Allow, which approves it. The CLI, which has been asking all along, then gets a token of
 * its own. That token says which account an upload is from and nothing else: it is kept apart from
 * the web app's sessions, so one that leaks can't read or change the account.
 */
import { timingSafeEqual } from "node:crypto";
import { type AccountStorage, shownAs, signedInUser, type UserRecord } from "./accounts.ts";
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

const MINUTE_MS = 60 * 1000;
export const CLI_SIGN_IN_TTL_MS = 10 * MINUTE_MS;
export const CLI_TOKEN_TTL_MS = 90 * 24 * 60 * MINUTE_MS;
export const CLI_SIGN_IN_LIMIT = { tries: 30, windowMs: 60 * MINUTE_MS };

/** A sign-in the CLI started. Only hashes of its code and secret are kept. */
export interface CliSignIn {
  secretHash: string;
  /** The account that approved it. Missing until someone does. */
  userId?: string;
  /** The CLI has its token, and this sign-in gives no other. */
  used?: boolean;
}

export interface CliSignInOptions {
  storage: AccountStorage;
  /** Where the link opens, for example https://app.pittari.com. */
  webUrl: string;
  log?: Log;
  now?: () => Date;
}

export function createCliSignIn(options: CliSignInOptions) {
  const { storage, webUrl } = options;
  const log = options.log ?? (() => {});
  const now = options.now ?? (() => new Date());

  const noLink = () => new ApiError(404, "This link doesn't work.");

  async function start(req: ApiRequest): Promise<Reply> {
    const at = now();
    if (!(await storage.allow(`cli-sign-ins network ${networkOf(req.ip)}`, CLI_SIGN_IN_LIMIT, at))) {
      throw new ApiError(429, "Too many tries. Wait a few minutes, then try again.");
    }
    const code = newId("cli");
    const secret = newId("cls", 32);
    await storage.saveCliSignIn(hash(code), hash(secret), new Date(at.getTime() + CLI_SIGN_IN_TTL_MS));
    return {
      status: 201,
      body: { code, secret, url: `${webUrl}/cli/${code}`, expiresInSeconds: CLI_SIGN_IN_TTL_MS / 1000 },
    };
  }

  /** Sent when someone signed in to the web app presses Allow on the link's page. Opening the page sends nothing. */
  async function approve(req: ApiRequest, code: string): Promise<Reply> {
    const user = await signedInUser(storage, req, now());
    const key = hash(code);
    const found = await storage.getCliSignIn(key, now());
    if (!found) throw noLink();
    const taken = new ApiError(409, "This link was used with another account.");
    if (found.userId && found.userId !== user.id) throw taken;
    if (!(await storage.approveCliSignIn(key, user.id, now()))) {
      // Only when something changed since the read above: another account got there, or it expired.
      throw (await storage.getCliSignIn(key, now())) ? taken : noLink();
    }
    return ok({ name: shownAs(user) });
  }

  /** What the CLI keeps asking until someone approves. A wrong secret and a wrong code get the same answer. */
  async function token(req: ApiRequest, code: string): Promise<Reply> {
    const { secret } = parseBody(req.body);
    const key = hash(code);
    const found = await storage.getCliSignIn(key, now());
    const matches =
      found &&
      typeof secret === "string" &&
      timingSafeEqual(Buffer.from(hash(secret)), Buffer.from(found.secretHash));
    if (!matches || found.used) throw noLink();
    if (!found.userId) return ok({ status: "waiting" });

    // Taken first, so two calls at once can't both get a token.
    const userId = await storage.takeCliSignIn(key, now());
    const user = userId && (await storage.getUser(userId));
    if (!user) throw noLink();
    const cliToken = newId("clt", 32);
    await storage.saveCliToken(hash(cliToken), {
      userId: user.id,
      version: user.sessionVersion,
      expiresAt: new Date(now().getTime() + CLI_TOKEN_TTL_MS),
    });
    log({ event: "cli.signed-in", userId: user.id });
    return ok({ status: "approved", token: cliToken, name: shownAs(user) });
  }

  /**
   * The account a CLI's token is for, or null. It stops working when the account is deleted, and when
   * the account's web sessions are all ended.
   */
  async function account(cliToken: string | null): Promise<UserRecord | null> {
    if (!cliToken?.startsWith("clt_")) return null;
    const session = await storage.getCliToken(hash(cliToken));
    const user = session && session.expiresAt > now() ? await storage.getUser(session.userId) : null;
    return session && user?.sessionVersion === session.version ? user : null;
  }

  async function route(req: ApiRequest): Promise<Reply> {
    switch (`${req.method} ${req.path}`) {
      case "POST /v1/cli/sign-ins":
        return start(req);
      case "GET /v1/cli/me": {
        const user = await account(bearer(req));
        if (!user) throw new ApiError(401, "Sign in again.");
        return ok({ name: shownAs(user) });
      }
      case "POST /v1/cli/sign-out": {
        const cliToken = bearer(req);
        if (cliToken) await storage.endCliToken(hash(cliToken), now());
        return ok({});
      }
    }
    const signIn = /^\/v1\/cli\/sign-ins\/(cli_[\w-]{1,64})\/(approve|token)$/.exec(req.path);
    if (signIn && req.method === "POST") return signIn[2] === "approve" ? approve(req, signIn[1]) : token(req, signIn[1]);
    // A code that can't be one is a link that doesn't work, like one that was never made.
    if (/^\/v1\/cli\/sign-ins\/[^/]+\/(approve|token)$/.test(req.path) && req.method === "POST") throw noLink();
    throw new ApiError(404, "Not found.");
  }

  return { api: answer(route, log), account };
}
