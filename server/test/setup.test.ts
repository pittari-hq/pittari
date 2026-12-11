import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { loadConfig } from "../src/config.ts";
import { manifest, runSetup } from "../src/setup.ts";
import { PRIVATE_KEY } from "./fake-github.ts";

const realFetch = globalThis.fetch;
const MADE_UP_CLIENT_SECRET = ["made", "up", "client", "secret"].join("-");

function envFile(): string {
  return join(mkdtempSync(join(tmpdir(), "surrender-setup-")), ".env");
}

test("asks GitHub for read-only access to code, issues and pull requests, and nothing else", () => {
  const m = manifest({ name: "surrender.AI", webUrl: "http://localhost:5173", redirectUrl: "http://localhost:8788/created", isPublic: false });
  assert.deepEqual(m.default_permissions, { contents: "read", issues: "read", metadata: "read", pull_requests: "read" });
  assert.deepEqual(m.callback_urls, ["http://localhost:5173/github/callback"]);
  assert.equal(m.request_oauth_on_install, true);
  assert.equal(m.public, false);
  assert.equal("hook_attributes" in m, false);

  const hosted = manifest({
    name: "surrender.AI",
    webUrl: "https://app.surrender.ai",
    redirectUrl: "http://localhost:8788/created",
    webhookUrl: "https://api.surrender.ai/v1/github/webhook",
    isPublic: true,
  });
  assert.deepEqual(hosted.hook_attributes, { url: "https://api.surrender.ai/v1/github/webhook", active: true });
});

test("saves the new app's keys to a private file and prints none of them", async () => {
  const file = envFile();
  const lines: string[] = [];
  const asked: string[] = [];
  const port = 18788;

  const done = runSetup({
    port,
    envFile: file,
    openBrowser: false,
    log: (l) => lines.push(l),
    fetch: async (input, init) => {
      asked.push(`${init?.method} ${String(input)}`);
      return new Response(
        JSON.stringify({
          id: 424242,
          slug: "surrender-dev",
          client_id: "Iv1.madeup",
          client_secret: MADE_UP_CLIENT_SECRET,
          webhook_secret: null,
          pem: PRIVATE_KEY,
        }),
        { status: 201 },
      );
    },
  });

  // The page this script serves is a form that posts the settings to GitHub.
  const form = await (await realFetch(`http://127.0.0.1:${port}/`)).text();
  const action = /action="([^"]+)"/.exec(form)![1].replace(/&amp;/g, "&");
  assert.ok(action.startsWith("https://github.com/settings/apps/new?state="));
  const state = new URL(action).searchParams.get("state")!;
  const sent = JSON.parse(/name="manifest" value="([^"]+)"/.exec(form)![1].replace(/&quot;/g, '"').replace(/&amp;/g, "&"));
  assert.equal(sent.redirect_url, `http://localhost:${port}/created`);
  assert.deepEqual(sent.default_permissions, { contents: "read", issues: "read", metadata: "read", pull_requests: "read" });

  // A redirect that does not carry the state this run made is refused, and nothing is fetched.
  const forged = await realFetch(`http://127.0.0.1:${port}/created?code=abc123&state=wrong`);
  assert.equal(forged.status, 400);
  assert.deepEqual(asked, []);

  const back = await realFetch(`http://127.0.0.1:${port}/created?code=abc123&state=${state}`);
  assert.equal(back.status, 200);
  const { slug } = await done;
  assert.equal(slug, "surrender-dev");
  assert.deepEqual(asked, ["POST https://api.github.com/app-manifests/abc123/conversions"]);

  assert.equal(statSync(file).mode & 0o777, 0o600);
  const loaded = loadConfig({}, file);
  assert.ok("config" in loaded);
  assert.equal(loaded.config.appId, "424242");
  assert.equal(loaded.config.slug, "surrender-dev");
  assert.equal(loaded.config.privateKey, PRIVATE_KEY);
  assert.equal(loaded.config.clientSecret, MADE_UP_CLIENT_SECRET);
  // GitHub sent no webhook secret, so one was made: an empty one would accept anything.
  assert.match(loaded.config.webhookSecret, /^[0-9a-f]{64}$/);
  assert.match(loaded.config.stateSecret, /^[0-9a-f]{64}$/);

  const printed = lines.join("\n") + (await back.text());
  assert.doesNotMatch(printed, new RegExp(MADE_UP_CLIENT_SECRET));
  assert.ok(!printed.includes("PRIVATE KEY"));
  assert.ok(!printed.includes(loaded.config.stateSecret));
  // Every value sits on one line, so the file reads back whole
  assert.equal(readFileSync(file, "utf8").trim().split("\n").length, 8);
});

test("will not replace an app that is already set up unless told to", async () => {
  const file = envFile();
  writeFileSync(file, "GITHUB_APP_SLUG=surrender-existing\n");
  await assert.rejects(() => runSetup({ envFile: file, openBrowser: false, log: () => {} }), /holds keys for "surrender-existing"/);
  await assert.rejects(() => runSetup({ envFile: envFile(), org: "not/an org", openBrowser: false, log: () => {} }), /organization name/);
});

test("names what is missing when no app is set up", () => {
  const loaded = loadConfig({}, envFile());
  assert.ok("missing" in loaded);
  assert.ok(loaded.missing.includes("GITHUB_APP_ID"));
});
