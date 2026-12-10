/** A stand-in for GitHub's API, enough of it to play the whole install round trip. Nothing here is real. */
import { createVerify, generateKeyPairSync } from "node:crypto";
import { GitHubApp, type GitHubAppConfig } from "../src/github.ts";

const keys = generateKeyPairSync("rsa", { modulusLength: 2048 });
export const PRIVATE_KEY = keys.privateKey.export({ type: "pkcs8", format: "pem" }).toString();
const PUBLIC_KEY = keys.publicKey;

export const APP_ID = "424242";
export const CLIENT_SECRET = ["made", "up", "client", "secret"].join("-");
export const WEBHOOK_SECRET = ["made", "up", "webhook", "secret"].join("-");
export const STATE_SECRET = ["made", "up", "state", "secret"].join("-");

export interface FakeRepo {
  full_name: string;
  private?: boolean;
}

export class FakeGitHub {
  /** installation id -> account and the repos picked for it */
  installations = new Map<number, { login: string; repos: FakeRepo[]; suspended?: boolean }>();
  /** OAuth code -> the installations that person can reach */
  codes = new Map<string, number[]>();
  /** Seconds a seller's approval lasts before it has to be renewed. Null: until they withdraw it. */
  approvalLasts: number | null = null;
  /** Long lists by path, such as `/repos/a/b/issues`. A list that isn't here is empty. */
  lists = new Map<string, Array<Record<string, unknown>>>();
  /** Paths that answer something else once each, before the list: a rate limit, or issues turned off. */
  interruptions = new Map<string, Array<{ status: number; headers?: Record<string, string> }>>();
  calls: string[] = [];
  now = Date.parse("2026-12-09T12:00:00Z");
  private userTokens = new Map<string, { reach: number[]; expiresAt: number }>();
  private refreshTokens = new Map<string, number[]>();
  private installTokens = new Map<string, number>();
  private issued = 0;

  config(): GitHubAppConfig {
    return {
      appId: APP_ID,
      slug: "surrender-test",
      clientId: "Iv1.test",
      clientSecret: CLIENT_SECRET,
      privateKey: PRIVATE_KEY,
      webhookSecret: WEBHOOK_SECRET,
      stateSecret: STATE_SECRET,
      fetch: this.fetch,
      now: () => this.now,
    };
  }

  /** The seller withdraws their approval in GitHub's settings. */
  withdrawApprovals() {
    this.userTokens.clear();
    this.refreshTokens.clear();
  }

  app(config: Partial<GitHubAppConfig> = {}): GitHubApp {
    return new GitHubApp({ ...this.config(), ...config });
  }

  /** True when a Git request carries a token this fake issued for an installation. */
  knowsGitLogin(authorization: string | undefined): boolean {
    const [user, token] = Buffer.from(authorization?.replace(/^Basic /, "") ?? "", "base64").toString().split(":");
    return user === "x-access-token" && this.installTokens.has(token ?? "");
  }

  /** True when the bearer token is a JWT this app signed and it is inside its 10-minute life. */
  private isApp(auth: string | null): boolean {
    const token = auth?.replace(/^Bearer /, "") ?? "";
    const [header, payload, signature] = token.split(".");
    if (!header || !payload || !signature) return false;
    const ok = createVerify("RSA-SHA256").update(`${header}.${payload}`).verify(PUBLIC_KEY, signature, "base64url");
    const claims = JSON.parse(Buffer.from(payload, "base64url").toString()) as { iss: string; iat: number; exp: number };
    const now = this.now / 1000;
    return ok && claims.iss === APP_ID && claims.iat <= now && claims.exp > now && claims.exp - claims.iat <= 600;
  }

  fetch: typeof fetch = async (input, init) => {
    const url = new URL(String(input));
    const method = init?.method ?? "GET";
    const headers = new Headers(init?.headers);
    const auth = headers.get("authorization");
    const bearer = auth?.replace(/^Bearer /, "") ?? "";
    this.calls.push(`${method} ${url.pathname}`);
    const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });
    const page = Number(url.searchParams.get("page") ?? 1);
    const perPage = Number(url.searchParams.get("per_page") ?? 30);
    const slice = <T>(all: T[]) => all.slice((page - 1) * perPage, page * perPage);

    if (url.pathname === "/login/oauth/access_token" && method === "POST") {
      const body = JSON.parse(String(init?.body)) as { client_secret: string; code?: string; refresh_token?: string };
      const reach = this.codes.get(body.code ?? "") ?? this.refreshTokens.get(body.refresh_token ?? "");
      if (body.client_secret !== CLIENT_SECRET || !reach) return json(200, { error: "bad_verification_code" });
      // Each works once
      this.codes.delete(body.code ?? "");
      this.refreshTokens.delete(body.refresh_token ?? "");
      const token = `user-token-${++this.issued}`;
      const lasts = this.approvalLasts;
      this.userTokens.set(token, { reach, expiresAt: lasts === null ? Infinity : this.now + lasts * 1000 });
      if (lasts === null) return json(200, { access_token: token, token_type: "bearer" });
      const refresh = `refresh-token-${this.issued}`;
      this.refreshTokens.set(refresh, reach);
      return json(200, { access_token: token, token_type: "bearer", expires_in: lasts, refresh_token: refresh });
    }

    if (url.pathname === "/user/installations") {
      const approval = this.userTokens.get(bearer);
      if (!approval || approval.expiresAt <= this.now) return json(401, { message: "Bad credentials" });
      const all = approval.reach.filter((id) => this.installations.has(id)).map((id) => ({
        id,
        account: { login: this.installations.get(id)?.login },
        suspended_at: this.installations.get(id)?.suspended ? "2026-12-01T00:00:00Z" : null,
      }));
      return json(200, { total_count: all.length, installations: slice(all) });
    }

    const tokenFor = /^\/app\/installations\/(\d+)\/access_tokens$/.exec(url.pathname);
    if (tokenFor && method === "POST") {
      if (!this.isApp(auth)) return json(401, { message: "Bad credentials" });
      const id = Number(tokenFor[1]);
      if (!this.installations.has(id)) return json(404, { message: "Not Found" });
      const token = `install-token-${++this.issued}`;
      this.installTokens.set(token, id);
      return json(201, { token, expires_at: new Date(this.now + 3600_000).toISOString() });
    }

    const one = /^\/app\/installations\/(\d+)$/.exec(url.pathname);
    if (one) {
      if (!this.isApp(auth)) return json(401, { message: "Bad credentials" });
      const found = this.installations.get(Number(one[1]));
      if (!found) return json(404, { message: "Not Found" });
      return json(200, { id: Number(one[1]), account: { login: found.login }, suspended_at: found.suspended ? "2026-12-01T00:00:00Z" : null });
    }

    if (url.pathname === "/installation/repositories") {
      const id = this.installTokens.get(bearer);
      const found = id === undefined ? undefined : this.installations.get(id);
      if (!found) return json(401, { message: "Bad credentials" });
      const all = found.repos.map((r, i) => ({ id: i + 1, full_name: r.full_name, private: r.private ?? true, default_branch: "main" }));
      return json(200, { total_count: all.length, repositories: slice(all) });
    }

    const repo = /^\/repos\/([^/]+\/[^/]+)\/(issues|pulls|comments)\b/.exec(url.pathname);
    if (repo) {
      const found = this.installations.get(this.installTokens.get(bearer) ?? -1);
      if (!found?.repos.some((r) => r.full_name === repo[1])) return json(404, { message: "Not Found" });
      const odd = this.interruptions.get(url.pathname)?.shift();
      if (odd) return new Response(JSON.stringify({ message: "Not now" }), odd);
      const all = this.lists.get(url.pathname) ?? [];
      url.searchParams.set("page", String(page + 1));
      const link = page * perPage < all.length ? { link: `<${url}>; rel="next", <${url}>; rel="last"` } : undefined;
      return new Response(JSON.stringify(slice(all)), { status: 200, headers: link });
    }

    return json(404, { message: "Not Found" });
  };
}
