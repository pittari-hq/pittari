import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AwsHttpBackend } from "../api/awsHttpBackend";

const requests: Array<{ path: string; headers: Record<string, string> }> = [];
let status = 200;

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  requests.length = 0;
  status = 200;
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const path = new URL(url).pathname;
    requests.push({ path, headers: init.headers as Record<string, string> });
    const body = path.endsWith("/google/url")
      ? { url: "https://accounts.google.com/o/oauth2/v2/auth?state=st_1" }
      : { user: { id: "usr_1" }, accessToken: "ses_1" };
    return Response.json(body, { status });
  });
});
afterEach(() => vi.unstubAllGlobals());

const backend = new AwsHttpBackend("https://api.test");

it("finishes a Google sign-in that this tab started, once", async () => {
  await backend.getGoogleSignInUrl();
  const back = () => backend.completeGoogleSignIn({ code: "c", state: "st_1" });
  expect((await back()).id).toBe("usr_1");
  await expect(back()).rejects.toThrow("started somewhere else");
});

it("refuses a Google sign-in that came from a link", async () => {
  const back = (state: string | null) =>
    backend.completeGoogleSignIn({ code: "c", state });
  await expect(back("st_2")).rejects.toThrow("started somewhere else");
  await expect(back(null)).rejects.toThrow("started somewhere else");
  await backend.getGoogleSignInUrl();
  await expect(back("st_2")).rejects.toThrow("started somewhere else");
  expect(requests.map((r) => r.path)).toEqual(["/v1/auth/google/url"]);
});

it("signs out on the server, and in this browser even when that fails", async () => {
  await backend.login({ email: "sam@x.com", password: "made up" });
  status = 500;
  await backend.logout();
  expect(requests.at(-1)).toMatchObject({
    path: "/v1/auth/logout",
    headers: { Authorization: "Bearer ses_1" },
  });
  expect(await backend.getCurrentUser()).toBeNull();
});
