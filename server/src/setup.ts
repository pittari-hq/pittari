/**
 * `make github-app`: register the surrender.AI GitHub App in one click.
 *
 * It opens GitHub with the app's settings already filled in (GitHub calls this a manifest).
 * You press "Create GitHub App" there. GitHub sends the new app's keys back to this script,
 * which saves them to `server/.env` and prints none of them.
 */
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { writeFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { fileURLToPath } from "node:url";
import { DEFAULT_WEB_URL, ENV_FILE, readEnvFile } from "./config.ts";

export interface SetupOptions {
  /** Register under this organization instead of your own account. */
  org?: string;
  /** Let any GitHub account install the app. Off for an app only you test with. */
  isPublic?: boolean;
  name?: string;
  webUrl?: string;
  /** Where GitHub should send webhooks. Left out for local development, which GitHub cannot reach. */
  webhookUrl?: string;
  port?: number;
  envFile?: string;
  force?: boolean;
  openBrowser?: boolean;
  fetch?: typeof fetch;
  log?: (line: string) => void;
}

/** The app's settings as GitHub wants them. Read-only, and only what a task is built from. */
export function manifest(options: { name: string; webUrl: string; redirectUrl: string; webhookUrl?: string; isPublic: boolean }) {
  return {
    name: options.name,
    url: options.webUrl,
    description: "In repos you pick, surrender.AI copies code and full history and reads PRs, reviews, comments and issues.",
    redirect_url: options.redirectUrl,
    // Where GitHub sends a seller after they install the app or change its repos.
    callback_urls: [`${options.webUrl}/github/callback`],
    // Makes GitHub send a `code` on that redirect, which is how surrender.AI checks who installed the app.
    request_oauth_on_install: true,
    public: options.isPublic,
    // Contents covers commit history. GitHub adds metadata to every app.
    default_permissions: { contents: "read", issues: "read", metadata: "read", pull_requests: "read" },
    // Changes to an installation and its repos are sent to every app without asking for them.
    default_events: [] as string[],
    ...(options.webhookUrl ? { hook_attributes: { url: options.webhookUrl, active: true } } : {}),
  };
}

const escapeHtml = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] as string);

const page = (body: string) =>
  `<!doctype html><meta charset="utf-8"><title>surrender.AI GitHub App</title>` +
  `<body style="font:16px system-ui;background:#111;color:#eee;display:grid;place-items:center;height:100vh;margin:0">${body}</body>`;

function envFileText(values: Record<string, string>): string {
  return Object.entries(values)
    .map(([key, value]) => `${key}=${value}`)
    .join("\n")
    .concat("\n");
}

/** Runs until the app is created (resolves with its slug) or something goes wrong (rejects). */
export function runSetup(options: SetupOptions = {}): Promise<{ slug: string; server: Server }> {
  const log = options.log ?? ((line: string) => console.log(line));
  const doFetch = options.fetch ?? fetch;
  const envFile = options.envFile ?? ENV_FILE;
  const port = options.port ?? 8788;
  const webUrl = (options.webUrl ?? DEFAULT_WEB_URL).replace(/\/+$/, "");

  const existing = readEnvFile(envFile).GITHUB_APP_SLUG;
  if (existing && !options.force) {
    return Promise.reject(
      new Error(`${envFile} holds keys for "${existing}". Run \`make github-app ARGS="--force"\` to save a new app's keys instead.`),
    );
  }
  if (options.org && !/^[A-Za-z0-9-]{1,39}$/.test(options.org)) {
    return Promise.reject(new Error("That is not a GitHub organization name."));
  }

  const state = randomBytes(18).toString("base64url");
  const origin = `http://localhost:${port}`;
  const target = options.org
    ? `https://github.com/organizations/${options.org}/settings/apps/new`
    : "https://github.com/settings/apps/new";
  const settings = manifest({
    name: options.name ?? "surrender.AI",
    webUrl,
    redirectUrl: `${origin}/created`,
    webhookUrl: options.webhookUrl,
    isPublic: Boolean(options.isPublic),
  });

  return new Promise((resolve, reject) => {
    const server = createServer(async (req, res) => {
      const url = new URL(req.url ?? "/", origin);
      const html = (status: number, body: string) => {
        res.writeHead(status, { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" });
        res.end(page(body));
      };

      if (req.method === "GET" && url.pathname === "/") {
        // A form, because GitHub takes the settings as a POST. It sends itself; the button is there if scripts are off.
        return html(
          200,
          `<form method="post" action="${escapeHtml(target)}?state=${encodeURIComponent(state)}">` +
            `<input type="hidden" name="manifest" value="${escapeHtml(JSON.stringify(settings))}">` +
            `<button style="font:inherit;padding:.7em 1.2em;border-radius:.5em;border:0;cursor:pointer">Continue to GitHub</button>` +
            `</form><script>document.forms[0].submit()</script>`,
        );
      }

      if (req.method === "GET" && url.pathname === "/created") {
        const code = url.searchParams.get("code") ?? "";
        if (url.searchParams.get("state") !== state || !/^[A-Za-z0-9]{1,128}$/.test(code)) {
          return html(400, "<p>This reply doesn't match your setup. Run <code>make github-app</code> again.</p>");
        }
        try {
          const made = await doFetch(`https://api.github.com/app-manifests/${code}/conversions`, {
            method: "POST",
            headers: { Accept: "application/vnd.github+json", "User-Agent": "surrender" },
          });
          if (!made.ok) throw new Error(`GitHub answered ${made.status}`);
          const created = (await made.json()) as {
            id: number;
            slug: string;
            client_id: string;
            client_secret: string;
            webhook_secret: string | null;
            pem: string;
          };
          writeFileSync(
            envFile,
            envFileText({
              GITHUB_APP_ID: String(created.id),
              GITHUB_APP_SLUG: created.slug,
              GITHUB_CLIENT_ID: created.client_id,
              GITHUB_CLIENT_SECRET: created.client_secret,
              GITHUB_PRIVATE_KEY_BASE64: Buffer.from(created.pem, "utf8").toString("base64"),
              // GitHub makes one only when the app has a webhook. Without it, nothing can pass the check.
              GITHUB_WEBHOOK_SECRET: created.webhook_secret || randomBytes(32).toString("hex"),
              GITHUB_STATE_SECRET: randomBytes(32).toString("hex"),
              SURRENDER_WEB_URL: webUrl,
            }),
            { mode: 0o600 },
          );
          html(200, `<p>GitHub App created. You can close this tab.</p>`);
          log(`Created the GitHub App "${created.slug}". Its keys are in ${envFile}`);
          log("Next: make dev-github");
          server.close();
          resolve({ slug: created.slug, server });
        } catch (err) {
          html(502, "<p>surrender.AI didn't receive the GitHub App details. Run <code>make github-app</code> again.</p>");
          server.close();
          reject(new Error(`surrender.AI didn't receive the GitHub App details (${err instanceof Error ? err.message : "unknown"}). Run \`make github-app\` again.`));
        }
        return;
      }

      html(404, "<p>Not found.</p>");
    });

    server.on("error", reject);
    server.listen(port, "127.0.0.1", () => {
      log(`Open ${origin} and press "Create GitHub App" on GitHub.`);
      if (options.openBrowser !== false) {
        const opener = process.platform === "darwin" ? "open" : process.platform === "win32" ? "explorer" : "xdg-open";
        spawn(opener, [origin], { stdio: "ignore", detached: true })
          .on("error", () => {})
          .unref();
      }
    });
  });
}

function parseArgs(argv: string[]): SetupOptions {
  const options: SetupOptions = {};
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    const value = () => {
      const next = argv[++i];
      if (!next) throw new Error(`${arg} needs a value.`);
      return next;
    };
    if (arg === "--org") options.org = value();
    else if (arg === "--name") options.name = value();
    else if (arg === "--web-url") options.webUrl = value();
    else if (arg === "--webhook-url") options.webhookUrl = value();
    else if (arg === "--port") options.port = Number(value());
    else if (arg === "--public") options.isPublic = true;
    else if (arg === "--force") options.force = true;
    else if (arg === "--no-open") options.openBrowser = false;
    else throw new Error(`Unknown option ${arg}. Options: --org NAME, --name NAME, --public, --web-url URL, --webhook-url URL, --port N, --force, --no-open`);
  }
  return options;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  try {
    await runSetup(parseArgs(process.argv.slice(2)));
  } catch (err) {
    console.error(err instanceof Error ? err.message : err);
    process.exit(1);
  }
}
