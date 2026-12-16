/**
 * The GitHub endpoints from docs/AWS_INTEGRATION.md, for a web app running on this machine.
 *
 * It has no accounts and stores nothing, so it is for local development only: it listens on
 * 127.0.0.1 and answers one web origin. A hosted backend puts `GitHubApp` behind its own
 * sign-in, keeps each installation against the user who connected it, and returns the listing.
 */
import { randomBytes } from "node:crypto";
import { type IncomingMessage, request, type ServerResponse } from "node:http";
import { LATEST_RUBRIC } from "./bounties.ts";
import { MAX_BODY_BYTES as MAX_CARDS_BYTES, MAX_CARDS_PER_CALL, readCard } from "./cards.ts";
import { ApiError } from "./http.ts";
import { type Authorization, GitHubApp, GitHubError, type Connection } from "./github.ts";
import { decrypt, encrypt, open, seal } from "./signed.ts";

export interface ServerOptions {
  app: GitHubApp;
  /** The only browser origin answered, for example http://localhost:5173. */
  webOrigin: string;
  /** Protects the values the browser keeps to ask about its GitHub accounts again. */
  secret: string;
  log?: (line: string) => void;
  now?: () => number;
  /** Leaves task definitions with the web app on this machine. False when it didn't take them. */
  handOver?: (claimToken: string, body: string) => Promise<boolean>;
}

/** Where the web app's dev server takes task definitions, as `pittari continue --local-preview` leaves them. */
const PREVIEW_PATH = "/__pittari/preview";
const ON_THIS_MACHINE = new Set(["localhost", "127.0.0.1", "[::1]"]);

/** Only ever to this machine, and with no Origin header: the dev server refuses a web page's request. */
function handOverTo(webOrigin: string) {
  return (claimToken: string, body: string) =>
    new Promise<boolean>((resolve) => {
      const url = new URL(`${PREVIEW_PATH}/${claimToken}`, webOrigin);
      if (url.protocol !== "http:" || !ON_THIS_MACHINE.has(url.hostname)) return resolve(false);
      const put = request(url, { method: "PUT", headers: { "Content-Type": "application/json" }, timeout: 2000 }, (res) => {
        res.resume();
        resolve(res.statusCode === 204);
      });
      put.on("timeout", () => put.destroy());
      put.on("error", () => resolve(false));
      put.end(body);
    });
}

// There is one person at this machine. A hosted backend passes the signed-in user's id instead.
const LOCAL_USER = "local";
const CONNECTION_PURPOSE = "github-connection";
const AUTHORIZATION_PURPOSE = "github-authorization";
const CONNECTION_TTL_MS = 30 * 24 * 60 * 60 * 1000;
const MAX_BODY_BYTES = 64 * 1024;
const WEBHOOK_MAX_BODY_BYTES = 5 * 1024 * 1024;

class HttpError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function readBody(req: IncomingMessage, limit: number): Promise<Buffer> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req) {
    size += (chunk as Buffer).length;
    if (size > limit) throw new HttpError(413, "That request is too large.");
    chunks.push(chunk as Buffer);
  }
  return Buffer.concat(chunks);
}

async function readJson(req: IncomingMessage, limit = MAX_BODY_BYTES): Promise<Record<string, unknown>> {
  // A page on another site can post a form here without asking first, but not JSON.
  if (!/^application\/json\b/i.test(req.headers["content-type"] ?? "")) {
    throw new HttpError(415, "Send JSON.");
  }
  const raw = (await readBody(req, limit)).toString("utf8");
  try {
    const parsed: unknown = raw ? JSON.parse(raw) : {};
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed as Record<string, unknown>;
  } catch {
    // fall through
  }
  throw new HttpError(400, "Send a JSON object.");
}

const text = (value: unknown): string | null => (typeof value === "string" && value ? value : null);

export function createHandler(options: ServerOptions) {
  const { app, webOrigin, secret } = options;
  const log = options.log ?? (() => {});
  const now = options.now ?? Date.now;
  const handOver = options.handOver ?? handOverTo(webOrigin);

  // Finds this person's accounts again later. A hosted backend stores it encrypted and never sends it out.
  const keep = (authorization: Authorization) => encrypt(secret, AUTHORIZATION_PURPOSE, authorization);

  const describe = (connection: Connection) => ({
    installationId: connection.installationId,
    accountLogin: connection.accountLogin,
    repositories: connection.repositories.map((r) => r.remote),
    // Lets this browser ask about this installation again without a fresh trip to GitHub.
    connection: seal(secret, CONNECTION_PURPOSE, { installationId: connection.installationId }, now() + CONNECTION_TTL_MS),
  });

  async function route(req: IncomingMessage, url: URL): Promise<{ status: number; body?: unknown }> {
    const path = url.pathname.replace(/\/+$/, "") || "/";

    if (req.method === "GET" && path === "/health") return { status: 200, body: { ok: true, app: app.slug } };

    // The same answer the hosted API gives, so a quote can be tried against this server: `--api-url http://localhost:8787`.
    if (req.method === "GET" && path === "/v1/rubric") return { status: 200, body: LATEST_RUBRIC };
    // So can the upload. This server keeps nothing: it checks the task definitions as the hosted API
    // does, then leaves them with the web app on this machine, which shows them at the link.
    if (req.method === "POST" && path === "/v1/cards") {
      const sent = (await readJson(req, MAX_CARDS_BYTES)).cards;
      if (!Array.isArray(sent) || sent.length < 1 || sent.length > MAX_CARDS_PER_CALL) {
        throw new HttpError(400, `cards must be a list of 1 to ${MAX_CARDS_PER_CALL} task definitions.`);
      }
      const cardIds = sent.map((card, i) => readCard(card, `cards[${i}]`).id);
      if (new Set(cardIds).size !== cardIds.length) throw new HttpError(400, "Each task definition needs a unique ID.");
      const claimToken = `ccl_${randomBytes(9).toString("base64url")}`;
      const body = JSON.stringify({ cards: sent });
      let claimUrl = `${webOrigin}/claim/${claimToken}`;
      // With no web app running to take them, the link carries them. A fragment never leaves the browser.
      if (!(await handOver(claimToken, body))) claimUrl += `#cards=${Buffer.from(body).toString("base64url")}`;
      return { status: 201, body: { claimToken, claimUrl, cardIds } };
    }

    // GitHub calls this one, not the browser, and proves it with a signature over the exact body.
    if (req.method === "POST" && path === "/v1/github/webhook") {
      const raw = await readBody(req, WEBHOOK_MAX_BODY_BYTES);
      if (!app.verifyWebhook(raw, req.headers["x-hub-signature-256"] as string | undefined)) {
        throw new HttpError(401, "Pittari couldn't verify this webhook. Check the webhook secret, then redeliver it.");
      }
      const event = req.headers["x-github-event"] as string | undefined;
      let payload: unknown = null;
      try {
        payload = JSON.parse(raw.toString("utf8"));
      } catch {
        throw new HttpError(400, "Send JSON.");
      }
      const change = app.readWebhook(event, payload);
      // A hosted backend applies the change to every listing on that installation. Here it is only noted.
      if (change) {
        const detail = change.kind === "repositories" ? ` +${change.added.length} -${change.removed.length}` : "";
        log(`webhook: ${change.kind}${detail} on installation ${change.installationId}`);
      }
      return { status: 204 };
    }

    const origin = req.headers.origin;
    if (origin && origin !== webOrigin) throw new HttpError(403, "Request blocked. Retry from the local Pittari web app.");

    const install = /^\/v1\/listings\/([A-Za-z0-9_-]{1,64})\/github\/install-url$/.exec(path);
    if (req.method === "POST" && install) {
      const { installed } = await readJson(req);
      const url = installed === true ? app.authorizeUrl(LOCAL_USER, install[1]) : app.installUrl(LOCAL_USER, install[1]);
      return { status: 200, body: { url } };
    }

    if (req.method === "POST" && path === "/v1/github/installations") {
      const body = await readJson(req);
      const { listingId, connections, authorization } = await app.connect({
        userId: LOCAL_USER,
        installationId: text(body.installationId),
        code: text(body.code),
        state: text(body.state),
      });
      for (const c of connections) log(`connected installation ${c.installationId}: ${c.repositories.length} repos`);
      return { status: 200, body: { listingId, connections: connections.map(describe), authorization: keep(authorization) } };
    }

    if (req.method === "POST" && path === "/v1/github/accounts") {
      const body = await readJson(req);
      const given = decrypt<Authorization>(secret, AUTHORIZATION_PURPOSE, text(body.authorization));
      if (!given) throw new HttpError(401, "Choose repos on GitHub again.");
      const { connections, authorization } = await app.accounts(given);
      return { status: 200, body: { connections: connections.map(describe), authorization: keep(authorization) } };
    }

    if (req.method === "POST" && path === "/v1/github/installations/refresh") {
      const body = await readJson(req);
      const claims = open(secret, CONNECTION_PURPOSE, text(body.connection), now());
      if (!claims?.installationId) throw new HttpError(401, "Choose repos on GitHub again.");
      const connection = await app.refresh(claims.installationId);
      if (!connection) throw new HttpError(404, "Pittari's GitHub App was removed. Reinstall it on GitHub.");
      return { status: 200, body: describe(connection) };
    }

    throw new HttpError(404, "Not found.");
  }

  return async function handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const headers: Record<string, string> = { "Cache-Control": "no-store", Vary: "Origin" };
    if (req.headers.origin === webOrigin) {
      headers["Access-Control-Allow-Origin"] = webOrigin;
      headers["Access-Control-Allow-Headers"] = "Content-Type";
      headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS";
      headers["Access-Control-Max-Age"] = "600";
    }
    const send = (status: number, body?: unknown) => {
      const payload = body === undefined ? "" : JSON.stringify(body);
      res.writeHead(status, payload ? { ...headers, "Content-Type": "application/json" } : headers);
      res.end(payload);
    };

    if (req.method === "OPTIONS") return send(204);
    try {
      const result = await route(req, new URL(req.url ?? "/", "http://localhost"));
      send(result.status, result.body);
    } catch (err) {
      if (err instanceof HttpError || err instanceof GitHubError || err instanceof ApiError) return send(err.status, { error: err.message });
      // Anything else may hold a token or a path, so only its kind is written down.
      log(`error: ${err instanceof Error ? err.name : "unknown"}`);
      send(500, { error: "Something went wrong. Try again." });
    }
  };
}
