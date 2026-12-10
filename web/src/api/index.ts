import { AwsHttpBackend } from "./awsHttpBackend";
import { MockBackend } from "./mockBackend";
import type { SurrenderApi } from "./types";

// The mock backend keeps demo data in localStorage. It is the default in dev and
// tests only; a production build talks to the real API unless told otherwise.
const mode =
  import.meta.env.VITE_API_MODE ?? (import.meta.env.PROD ? "aws" : "mock");
const baseUrl = import.meta.env.VITE_API_BASE_URL ?? "https://api.surrender.ai";

// Set by `make dev-github`: demo data, but repos are chosen on the real GitHub through `server/`.
const githubApiUrl = import.meta.env.VITE_GITHUB_API_URL as string | undefined;

// Only the dev server keeps what `surrender upload --local-preview` hands over (see previewHandoff.ts).
const previewUrl =
  import.meta.env.MODE === "development" ? "/__surrender/preview" : undefined;

export const IS_MOCK_MODE = mode !== "aws";

export const api: SurrenderApi = IS_MOCK_MODE
  ? new MockBackend(githubApiUrl, previewUrl)
  : new AwsHttpBackend(baseUrl);

export * from "./types";
