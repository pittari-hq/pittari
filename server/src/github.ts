/**
 * The Surrender AI GitHub App.
 *
 * A seller picks repos on GitHub's own install screen ("Only select repositories").
 * The app asks for read-only access to code, pull requests and issues, and nothing else.
 * This file is everything Surrender AI does with GitHub: send the seller there, check
 * who came back, list the repos they picked, copy those repos with their commit
 * history, read what people wrote about the code, and follow changes.
 *
 * It keeps no state and has no packages to install, so a backend can use it as it is.
 * Copying a repo needs `git` 2.32 or later on the machine.
 */
import { execFile } from "node:child_process";
import { createHmac, createSign, timingSafeEqual } from "node:crypto";
import { devNull } from "node:os";
import { promisify } from "node:util";
import { comment, commitComment, issue, pullRequest, review, reviewComment, type Feedback, type Raw } from "./feedback.ts";
import { open, seal } from "./signed.ts";

export interface GitHubAppConfig {
  appId: string;
  /** The app's URL name: github.com/apps/<slug>. */
  slug: string;
  clientId: string;
  clientSecret: string;
  /** The app's private key, PEM. */
  privateKey: string;
  webhookSecret: string;
  /** Signs the `state` that goes to GitHub and comes back. Any long random string. */
  stateSecret: string;
  apiUrl?: string;
  webUrl?: string;
  fetch?: typeof fetch;
  /** Milliseconds since the epoch. Tests set the clock. */
  now?: () => number;
  /** Waits out GitHub's rate limit. Tests don't. */
  sleep?: (ms: number) => Promise<void>;
}

export interface InstalledRepo {
  id: number;
  /** `owner/name`, in GitHub's own spelling. */
  fullName: string;
  /** `github.com/owner/name`, lower case: the form the CLI records for a session's repo. */
  remote: string;
  private: boolean;
  defaultBranch: string;
}

export interface Connection {
  installationId: string;
  /** The user or organization the app is installed on. */
  accountLogin: string;
  repositories: InstalledRepo[];
}

/** What a webhook says changed, reduced to what a listing needs to know. */
export type InstallationChange =
  | { kind: "installed" | "uninstalled" | "suspended" | "resumed"; installationId: string }
  | { kind: "repositories"; installationId: string; added: string[]; removed: string[] };

/**
 * A seller's approval for Surrender AI to act as them, limited to what the app may read. It is how their accounts are
 * found again later without another trip to GitHub. A secret: never send it to a browser unencrypted, or log it.
 */
export interface Authorization {
  token: string;
  /** Null when the app's settings don't make these tokens expire. */
  expiresAt: number | null;
  refreshToken: string | null;
}

/** An error whose message is safe to show the seller. It never carries a token. */
export class GitHubError extends Error {
  readonly status: number;
  constructor(message: string, status = 400) {
    super(message);
    this.name = "GitHubError";
    this.status = status;
  }
}

const STATE_PURPOSE = "github-install";
const STATE_TTL_MS = 60 * 60 * 1000;
const CLONE_TIMEOUT_MS = 30 * 60 * 1000;
const MAX_RATE_LIMIT_WAITS = 5;
const PER_PAGE = 100;
const MAX_PAGES = 50;

const run = promisify(execFile);

export function remoteOf(fullName: string): string {
  return `github.com/${fullName}`.toLowerCase();
}

export class GitHubApp {
  private readonly config: GitHubAppConfig;
  private readonly apiUrl: string;
  private readonly webUrl: string;
  private readonly fetch: typeof fetch;
  private readonly now: () => number;
  private readonly sleep: (ms: number) => Promise<void>;
  private readonly tokens = new Map<string, { token: string; expiresAt: number }>();
  /** Refresh tokens spent in the last few minutes, and what each became. */
  private readonly renewals = new Map<string, Promise<Authorization>>();

  constructor(config: GitHubAppConfig) {
    this.config = config;
    this.apiUrl = (config.apiUrl ?? "https://api.github.com").replace(/\/+$/, "");
    this.webUrl = (config.webUrl ?? "https://github.com").replace(/\/+$/, "");
    this.fetch = config.fetch ?? fetch;
    this.now = config.now ?? Date.now;
    this.sleep = config.sleep ?? ((ms) => new Promise((done) => setTimeout(done, ms)));
  }

  get slug(): string {
    return this.config.slug;
  }

  // ---- Sending the seller to GitHub ------------------------------------------------------

  /**
   * GitHub's install screen for this app. The same address changes the selection later.
   * `state` comes back on the redirect, and proves the round trip was started here, by this user, for this listing.
   */
  installUrl(userId: string, listingId: string): string {
    const state = seal(this.config.stateSecret, STATE_PURPOSE, { userId, listingId }, this.now() + STATE_TTL_MS);
    return `${this.webUrl}/apps/${encodeURIComponent(this.config.slug)}/installations/new?state=${encodeURIComponent(state)}`;
  }

  /**
   * Asks GitHub who the seller is, to find accounts where they already installed the app: GitHub sends nobody
   * back from its install screen for those. Someone who has approved Surrender AI before comes straight back.
   */
  authorizeUrl(userId: string, listingId: string): string {
    const query = new URLSearchParams({
      client_id: this.config.clientId,
      state: seal(this.config.stateSecret, STATE_PURPOSE, { userId, listingId }, this.now() + STATE_TTL_MS),
    });
    return `${this.webUrl}/login/oauth/authorize?${query}`;
  }

  /** The listing a `state` was issued for. Throws unless it was issued to `userId` and is still fresh. */
  listingFor(state: string | null | undefined, userId: string): string {
    const claims = open(this.config.stateSecret, STATE_PURPOSE, state, this.now());
    if (!claims || claims.userId !== userId || !claims.listingId) {
      throw new GitHubError("That link from GitHub has expired. Choose repos again.", 400);
    }
    return claims.listingId;
  }

  // ---- The seller comes back --------------------------------------------------------------

  /**
   * Finish the round trip. GitHub warns that `installation_id` on the redirect can be made up,
   * so it counts only once the person who came back is shown to have access to that installation.
   * With no `installationId` (they came from `authorizeUrl`), this is every installation they have access to.
   */
  async connect(input: {
    userId: string;
    installationId: string | null;
    code: string | null;
    state: string | null;
  }): Promise<{ listingId: string; connections: Connection[]; authorization: Authorization }> {
    const listingId = this.listingFor(input.state, input.userId);
    if (input.installationId !== null && !/^\d{1,20}$/.test(input.installationId)) throw new GitHubError("GitHub didn't confirm the connection. Choose repos again.", 400);
    if (!input.code) throw new GitHubError("Surrender AI couldn't verify your GitHub account. Choose repos again.", 400);

    const authorization = await this.authorization(
      { code: input.code },
      new GitHubError("Surrender AI couldn't verify your GitHub account. Choose repos again.", 400),
    );
    let installations = await this.installationsVisibleTo(authorization.token);
    if (input.installationId !== null) {
      installations = installations.filter((i) => i.installationId === input.installationId);
      if (!installations.length) throw new GitHubError("Choose repos again with a GitHub account that can access this installation.", 403);
    }
    return { listingId, connections: await this.withRepositories(installations), authorization };
  }

  /**
   * Every account of this person's that has the app right now, however and whenever it was installed.
   * Store the returned authorization in place of the one given: GitHub replaces it when it runs out.
   * Fails with 401 once the seller has withdrawn it, or it ran out for good.
   */
  async accounts(given: Authorization): Promise<{ connections: Connection[]; authorization: Authorization }> {
    const authorization = await this.renewed(given);
    const installations = await this.installationsVisibleTo(authorization.token);
    return { connections: await this.withRepositories(installations), authorization };
  }

  private withRepositories(installations: Array<{ installationId: string; accountLogin: string }>): Promise<Connection[]> {
    return Promise.all(installations.map(async (i) => ({ ...i, repositories: await this.repositories(i.installationId) })));
  }

  private renewed(given: Authorization): Promise<Authorization> {
    if (given.expiresAt === null || given.expiresAt - this.now() > 60_000) return Promise.resolve(given);
    const { refreshToken } = given;
    const over = new GitHubError("Choose repos on GitHub again.", 401);
    if (!refreshToken) return Promise.reject(over);
    // GitHub takes a refresh token once, and two open tabs can ask at the same moment.
    let renewal = this.renewals.get(refreshToken);
    if (!renewal) {
      renewal = this.authorization({ grant_type: "refresh_token", refresh_token: refreshToken }, over);
      this.renewals.set(refreshToken, renewal);
      const forget = () => this.renewals.delete(refreshToken);
      renewal.then(() => setTimeout(forget, 5 * 60_000).unref(), forget);
    }
    return renewal;
  }

  /**
   * The current state of an installation the caller has already tied to a user: after a webhook,
   * or when the seller changed repos from GitHub's own settings. Null once the app is uninstalled.
   */
  async refresh(installationId: string): Promise<Connection | null> {
    if (!/^\d{1,20}$/.test(installationId)) return null;
    const res = await this.call(`/app/installations/${installationId}`, this.appJwt());
    if (res.status === 404) return null;
    const body = (await this.json(res)) as { account?: { login?: string } | null; suspended_at?: string | null };
    if (body.suspended_at) return { installationId, accountLogin: body.account?.login ?? "", repositories: [] };
    return {
      installationId,
      accountLogin: body.account?.login ?? "",
      repositories: await this.repositories(installationId),
    };
  }

  /** Every repo the seller picked for this installation. */
  async repositories(installationId: string): Promise<InstalledRepo[]> {
    const token = await this.installationToken(installationId);
    const repos: InstalledRepo[] = [];
    for (let page = 1; page <= MAX_PAGES; page++) {
      const body = (await this.json(
        await this.call(`/installation/repositories?per_page=${PER_PAGE}&page=${page}`, token),
      )) as {
        total_count?: number;
        repositories?: Array<{ id: number; full_name: string; private: boolean; default_branch: string }>;
      };
      const batch = body.repositories ?? [];
      for (const r of batch) {
        repos.push({
          id: r.id,
          fullName: r.full_name,
          remote: remoteOf(r.full_name),
          private: Boolean(r.private),
          defaultBranch: r.default_branch,
        });
      }
      if (batch.length < PER_PAGE || repos.length >= (body.total_count ?? 0)) break;
    }
    return repos;
  }

  // ---- Reading a repo ----------------------------------------------------------------------

  /**
   * Copy a repo into `dir` with its full commit history, as a bare Git repo: every branch and tag,
   * and the commits of every pull request (`refs/pull/<number>/head`), merged or not.
   * Any commit can then be checked out from it. `dir` must not exist yet, or be empty.
   * Wikis, submodules and Git LFS files are not included.
   */
  async clone(installationId: string, fullName: string, dir: string): Promise<void> {
    const picked = await this.picked(installationId, fullName);
    const token = await this.installationToken(installationId);
    const basic = Buffer.from(`x-access-token:${token}`).toString("base64");
    try {
      await run("git", ["clone", "--mirror", "--quiet", "--template=", "--", `${this.webUrl}/${picked.fullName}.git`, dir], {
        timeout: CLONE_TIMEOUT_MS,
        // Only what git needs: none of this server's own settings or secrets, and no one's Git config.
        // The token goes in here so it is never in the command line or saved in the copy.
        env: {
          PATH: process.env.PATH,
          GIT_CONFIG_NOSYSTEM: "1",
          GIT_CONFIG_GLOBAL: devNull,
          GIT_TERMINAL_PROMPT: "0",
          GIT_ALLOW_PROTOCOL: new URL(this.webUrl).protocol.slice(0, -1),
          GIT_CONFIG_COUNT: "1",
          GIT_CONFIG_KEY_0: `http.${this.webUrl}/.extraHeader`,
          GIT_CONFIG_VALUE_0: `Authorization: Basic ${basic}`,
        },
      });
    } catch {
      // Git's own message can name the repo, so it is not passed on.
      throw new GitHubError("Surrender AI couldn't copy this repo from GitHub. Try again in a minute.", 502);
    }
  }

  /**
   * Everything people wrote about the code in a repo, oldest first within each kind: issues, pull requests,
   * conversation comments, comments on lines of code, comments on commits, then each pull request's reviews.
   *
   * GitHub allows about 5,000 requests an hour and reviews take one per pull request, so a large repo can
   * take hours. This waits when the limit is reached. Discussions are not included.
   */
  async *feedback(installationId: string, fullName: string): AsyncGenerator<Feedback> {
    const picked = await this.picked(installationId, fullName);
    const repo = `/repos/${picked.fullName}`;
    const oldestFirst = `sort=created&direction=asc&per_page=${PER_PAGE}`;
    const pulls: number[] = [];

    // GitHub lists pull requests as issues too. They come from /pulls below, which says which commits they cover.
    for await (const r of this.pages(installationId, `${repo}/issues?state=all&${oldestFirst}`)) if (!r.pull_request) yield issue(r);
    for await (const r of this.pages(installationId, `${repo}/pulls?state=all&${oldestFirst}`)) {
      pulls.push(r.number);
      yield pullRequest(r);
    }
    for await (const r of this.pages(installationId, `${repo}/issues/comments?${oldestFirst}`)) yield comment(r);
    for await (const r of this.pages(installationId, `${repo}/pulls/comments?${oldestFirst}`)) yield reviewComment(r);
    for await (const r of this.pages(installationId, `${repo}/comments?per_page=${PER_PAGE}`)) yield commitComment(r);
    for (const number of pulls) {
      for await (const r of this.pages(installationId, `${repo}/pulls/${number}/reviews?per_page=${PER_PAGE}`)) yield review(r, number);
    }
  }

  /** Every record of a long GitHub list, following its own link to each next page. */
  private async *pages(installationId: string, path: string): AsyncGenerator<Raw> {
    let next: string | undefined = path;
    let waits = 0;
    while (next) {
      // Asked for each time, because reading a large repo can outlast a token.
      const res = await this.call(next, await this.installationToken(installationId));
      const wait = this.rateLimitWait(res);
      if (wait !== null && waits++ < MAX_RATE_LIMIT_WAITS) {
        await this.sleep(wait);
        continue;
      }
      if (res.status === 410) return; // issues are turned off in this repo
      yield* (await this.json(res)) as Raw[];
      waits = 0;
      const link = /<([^>]+)>;\s*rel="next"/.exec(res.headers.get("link") ?? "")?.[1];
      // The token goes with the request, so only GitHub's own API address is followed.
      next = link?.startsWith(`${this.apiUrl}/`) ? link.slice(this.apiUrl.length) : undefined;
    }
  }

  /** Milliseconds to wait before asking again, or null when the answer isn't about the rate limit. */
  private rateLimitWait(res: Response): number | null {
    if (res.status !== 403 && res.status !== 429) return null;
    const after = Number(res.headers.get("retry-after"));
    if (after > 0) return after * 1000;
    if (res.headers.get("x-ratelimit-remaining") === "0") {
      return Math.max(1000, Number(res.headers.get("x-ratelimit-reset")) * 1000 - this.now() + 1000);
    }
    return res.status === 429 ? 60_000 : null;
  }

  /** The repo, if the seller picked it. GitHub would let the app read any public repo, so this is checked here. */
  private async picked(installationId: string, fullName: string): Promise<InstalledRepo> {
    const repo = (await this.repositories(installationId)).find((r) => r.remote === remoteOf(fullName));
    if (!repo) throw new GitHubError("Surrender AI can't read this repo. Check that it's selected on GitHub.", 404);
    return repo;
  }

  // ---- Webhooks ----------------------------------------------------------------------------

  /** True when GitHub signed this exact body with the app's webhook secret (`X-Hub-Signature-256`). */
  verifyWebhook(body: string | Buffer, signature: string | null | undefined): boolean {
    if (!signature?.startsWith("sha256=")) return false;
    const given = Buffer.from(signature.slice(7), "hex");
    const wanted = createHmac("sha256", this.config.webhookSecret).update(body).digest();
    return given.length === wanted.length && timingSafeEqual(given, wanted);
  }

  /** What a verified webhook means for a listing, or null when it changes nothing. */
  readWebhook(event: string | null | undefined, payload: unknown): InstallationChange | null {
    const p = payload as {
      action?: string;
      installation?: { id?: number };
      repositories_added?: Array<{ full_name: string }>;
      repositories_removed?: Array<{ full_name: string }>;
    } | null;
    if (!p || typeof p.installation?.id !== "number") return null;
    const installationId = String(p.installation.id);
    if (event === "installation") {
      const kinds = { created: "installed", deleted: "uninstalled", suspend: "suspended", unsuspend: "resumed" } as const;
      const kind = kinds[p.action as keyof typeof kinds];
      return kind ? { kind, installationId } : null;
    }
    if (event === "installation_repositories" && (p.action === "added" || p.action === "removed")) {
      return {
        kind: "repositories",
        installationId,
        added: (p.repositories_added ?? []).map((r) => remoteOf(r.full_name)),
        removed: (p.repositories_removed ?? []).map((r) => remoteOf(r.full_name)),
      };
    }
    return null;
  }

  // ---- Tokens ------------------------------------------------------------------------------

  /** A short-lived token that says "this is the app". Signed with the private key, good for 9 minutes. */
  appJwt(): string {
    const now = Math.floor(this.now() / 1000);
    const part = (value: object) => Buffer.from(JSON.stringify(value)).toString("base64url");
    // Issued a minute in the past so a slow clock here does not make GitHub refuse it.
    const unsigned = `${part({ alg: "RS256", typ: "JWT" })}.${part({ iat: now - 60, exp: now + 540, iss: this.config.appId })}`;
    return `${unsigned}.${createSign("RSA-SHA256").update(unsigned).sign(this.config.privateKey, "base64url")}`;
  }

  /** A token for one installation: read-only, limited to the repos the seller picked, good for an hour. */
  async installationToken(installationId: string): Promise<string> {
    const cached = this.tokens.get(installationId);
    if (cached && cached.expiresAt - this.now() > 60_000) return cached.token;
    const res = await this.call(`/app/installations/${installationId}/access_tokens`, this.appJwt(), { method: "POST" });
    const body = (await this.json(res)) as { token: string; expires_at: string };
    this.tokens.set(installationId, { token: body.token, expiresAt: Date.parse(body.expires_at) });
    return body.token;
  }

  /** Trade the `code` from the redirect, or a refresh token, for a token that acts as the seller. */
  private async authorization(grant: Record<string, string>, refused: GitHubError): Promise<Authorization> {
    const res = await this.fetch(`${this.webUrl}/login/oauth/access_token`, {
      method: "POST",
      headers: { Accept: "application/json", "Content-Type": "application/json", "User-Agent": "surrender" },
      body: JSON.stringify({ client_id: this.config.clientId, client_secret: this.config.clientSecret, ...grant }),
    });
    // A code or token GitHub won't take is answered with 200 and no token. Anything else is GitHub having trouble.
    if (!res.ok) throw new GitHubError("GitHub is not responding. Try again in a minute.", 502);
    const body = (await res.json().catch(() => ({}))) as { access_token?: string; expires_in?: number; refresh_token?: string };
    if (!body.access_token) throw refused;
    return {
      token: body.access_token,
      expiresAt: body.expires_in ? this.now() + body.expires_in * 1000 : null,
      refreshToken: body.refresh_token ?? null,
    };
  }

  /** Every installation of the app this person can reach, and the account each is on. Suspended ones can't be read. */
  private async installationsVisibleTo(userToken: string): Promise<Array<{ installationId: string; accountLogin: string }>> {
    const found: Array<{ installationId: string; accountLogin: string }> = [];
    for (let page = 1; page <= MAX_PAGES; page++) {
      const res = await this.call(`/user/installations?per_page=${PER_PAGE}&page=${page}`, userToken);
      if (res.status === 401) throw new GitHubError("Choose repos on GitHub again.", 401);
      const body = (await this.json(res)) as { installations?: Array<{ id: number; account?: { login?: string } | null; suspended_at?: string | null }> };
      const batch = body.installations ?? [];
      for (const i of batch) {
        if (!i.suspended_at) found.push({ installationId: String(i.id), accountLogin: i.account?.login ?? "" });
      }
      if (batch.length < PER_PAGE) break;
    }
    return found;
  }

  private call(path: string, token: string, init: RequestInit = {}): Promise<Response> {
    return this.fetch(`${this.apiUrl}${path}`, {
      ...init,
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${token}`,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "surrender",
      },
    });
  }

  private async json(res: Response): Promise<unknown> {
    if (!res.ok) {
      // GitHub's own message can name repos or accounts, so it is not passed on.
      throw new GitHubError(
        res.status === 401 || res.status === 403 || res.status === 404
          ? "GitHub refused that request. Choose repos again."
          : "GitHub is not responding. Try again in a minute.",
        res.status === 404 ? 404 : res.status === 401 || res.status === 403 ? 403 : 502,
      );
    }
    return res.json();
  }
}
