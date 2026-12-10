/** Where the GitHub App's keys live: `server/.env`, written by `make github-app`. Real environment variables win. */
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { GitHubAppConfig } from "./github.ts";

export const ENV_FILE = fileURLToPath(new URL("../.env", import.meta.url));

export const DEFAULT_PORT = 8787;
export const DEFAULT_WEB_URL = "http://localhost:5173";

export function readEnvFile(path: string): Record<string, string> {
  if (!existsSync(path)) return {};
  const out: Record<string, string> = {};
  for (const line of readFileSync(path, "utf8").split("\n")) {
    const match = /^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$/.exec(line);
    if (match) out[match[1]] = match[2].replace(/^"(.*)"$/, "$1");
  }
  return out;
}

const REQUIRED = [
  "GITHUB_APP_ID",
  "GITHUB_APP_SLUG",
  "GITHUB_CLIENT_ID",
  "GITHUB_CLIENT_SECRET",
  "GITHUB_PRIVATE_KEY_BASE64",
  "GITHUB_WEBHOOK_SECRET",
  "GITHUB_STATE_SECRET",
] as const;

/** The app's settings, or the names of the ones that are missing. */
export function loadConfig(
  env: Record<string, string | undefined> = process.env,
  file: string = ENV_FILE,
): { config: GitHubAppConfig; webUrl: string; port: number } | { missing: string[] } {
  const values = { ...readEnvFile(file), ...Object.fromEntries(Object.entries(env).filter(([, v]) => v)) } as Record<
    string,
    string
  >;
  const missing = REQUIRED.filter((name) => !values[name]);
  if (missing.length) return { missing };
  return {
    config: {
      appId: values.GITHUB_APP_ID,
      slug: values.GITHUB_APP_SLUG,
      clientId: values.GITHUB_CLIENT_ID,
      clientSecret: values.GITHUB_CLIENT_SECRET,
      privateKey: Buffer.from(values.GITHUB_PRIVATE_KEY_BASE64, "base64").toString("utf8"),
      webhookSecret: values.GITHUB_WEBHOOK_SECRET,
      stateSecret: values.GITHUB_STATE_SECRET,
    },
    webUrl: (values.SURRENDER_WEB_URL ?? DEFAULT_WEB_URL).replace(/\/+$/, ""),
    port: Number(values.PORT ?? DEFAULT_PORT),
  };
}
