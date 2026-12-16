import { AwsHttpBackend } from "./awsHttpBackend";
import { MockBackend, resetMockState } from "./mockBackend";
import type { PittariApi } from "./types";

// The mock backend keeps demo data in localStorage. It is the default in dev and
// tests only; a production build talks to the real API unless told otherwise.
const mode =
  import.meta.env.VITE_API_MODE ?? (import.meta.env.PROD ? "aws" : "mock");
const baseUrl = import.meta.env.VITE_API_BASE_URL ?? "https://api.pittari.com";

// Only the dev server keeps what `pittari continue --local-preview` hands over (see previewHandoff.ts).
const previewUrl =
  import.meta.env.MODE === "development" ? "/__pittari/preview" : undefined;

export const IS_MOCK_MODE = mode !== "aws";

// In development, opening /reset-demo starts this browser over with no demo data.
if (
  IS_MOCK_MODE &&
  import.meta.env.DEV &&
  window.location.pathname === "/reset-demo"
) {
  resetMockState();
  window.location.replace("/");
}

export const api: PittariApi = IS_MOCK_MODE
  ? new MockBackend(previewUrl)
  : new AwsHttpBackend(baseUrl);

export * from "./types";
