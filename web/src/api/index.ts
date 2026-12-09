import { AwsHttpBackend } from "./awsHttpBackend";
import { MockBackend } from "./mockBackend";
import type { PittariApi } from "./types";

const mode = import.meta.env.VITE_API_MODE ?? "mock";
const baseUrl = import.meta.env.VITE_API_BASE_URL ?? "https://api.pittari.dev";

export const IS_MOCK_MODE = mode !== "aws";

export const api: PittariApi = IS_MOCK_MODE
  ? new MockBackend()
  : new AwsHttpBackend(baseUrl);

export * from "./types";
