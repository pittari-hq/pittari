import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import {
  DEMO_GOOGLE_EMAIL,
  demoInstallationId,
  MockBackend,
  SELLER_SHARE,
  USD_PER_MILLION_TOKENS,
} from "../api/mockBackend";
import { api } from "../api";
import type { Listing, SurrenderApi } from "../api/types";
import { formatUsd, formatUsdRange } from "../lib/money";
import { POLICY_DOCUMENTS, POLICY_VERSIONS } from "../legal/policies";
import { AppRoutes } from "../App";
import { BOUNTIES } from "../data/bounties";
import { DATA_TYPES, INDUSTRIES } from "../data/quoteRequest";
import { QUOTE_REQUESTED } from "../pages/HowItWorksPage";
import { BOUNTIES_INTRO } from "../pages/HomePage";
import {
  AGENT_PROMPT,
  UPLOAD_COMMAND,
  UPLOAD_WARNING,
} from "../pages/StartPage";

const POLICIES = {
  usageAgreementVersion: POLICY_VERSIONS.usageAgreement,
  privacyPolicyVersion: POLICY_VERSIONS.privacyPolicy,
  sellerLicensingVersion: POLICY_VERSIONS.sellerLicensing,
  ownershipAttestation: true,
};

/** An upload with repos in two GitHub accounts, in the link the way the CLI encodes it. */
const TWO_ACCOUNTS = btoa(
  JSON.stringify({
    listingId: "lst_two",
    sessionCount: 3,
    projects: ["example-org/api", "example-org/web", "sam/notes"].map(
      (name) => ({
        id: name,
        name,
        remote: `github.com/${name}`,
        onGitHub: true,
        sessionCount: 1,
        tokenCount: 1_000_000,
      }),
    ),
  }),
);

const TWO_ACCOUNTS_AGAIN = btoa(
  atob(TWO_ACCOUNTS).replace("lst_two", "lst_again"),
);

const connectedNames = (listing: Listing) =>
  listing.projects.filter((p) => p.connected).map((p) => p.name);

async function claimedListing(
  backend: MockBackend,
  token: string,
  email = "jordan@example.com",
  summary?: string,
) {
  await backend.getClaimListing(token, summary);
  await backend.register({
    name: "Jordan Kim",
    email,
    password: "password123",
  });
  return backend.attachClaimToCurrentUser(token);
}

const install = (listingId: string, repoFingerprints: string[]) => ({
  installationId: demoInstallationId(repoFingerprints),
  setupAction: "install",
  state: listingId,
  code: null,
});

/** A listing taken all the way to built tasks. */
async function readyListing(
  backend: MockBackend,
  token: string,
  email?: string,
) {
  const claimed = await claimedListing(backend, token, email);
  await backend.acceptPolicies(POLICIES);
  await backend.completeTutorial();
  const fp = claimed.projects.find((r) => r.onGitHub)!.id;
  await backend.completeGitHubInstall(install(claimed.id, [fp]));
  await backend.startProcessing(claimed.id);
  return { listing: await backend.simulateProcessingComplete(claimed.id) };
}

describe("mock backend", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("only takes a bounty submission of the seller's own task", async () => {
    const backend = new MockBackend();
    const bountyId = BOUNTIES[0].id;
    const { listing: theirs } = await readyListing(backend, "clm_theirs");
    await backend.logout();
    const { listing: mine } = await readyListing(
      backend,
      "clm_mine",
      "sam@example.com",
    );

    await expect(
      backend.submitBountyTask(bountyId, theirs.tasks[0].id),
    ).rejects.toThrow("Choose one of your tasks.");
    await expect(
      backend.submitBountyTask("no-such-bounty", mine.tasks[0].id),
    ).rejects.toThrow("Bounty not found.");

    const submitted = await backend.submitBountyTask(
      bountyId,
      mine.tasks[1].id,
    );
    expect(submitted.submission?.taskTitle).toBe(mine.tasks[1].title);
    // A second pick replaces the first while it is in review.
    await backend.submitBountyTask(bountyId, mine.tasks[2].id);
    expect((await backend.getBounty(bountyId)).submission?.taskId).toBe(
      mine.tasks[2].id,
    );
    // Other bounties, and other sellers, see nothing of it.
    expect((await backend.getBounty(BOUNTIES[1].id)).submission).toBeNull();
    await backend.logout();
    await backend.login({
      email: "jordan@example.com",
      password: "password123",
    });
    expect((await backend.getBounty(bountyId)).submission).toBeNull();
    await backend.logout();
    await backend.login({ email: "sam@example.com", password: "password123" });

    // Deleting the project its task came from takes the submission with it.
    const source = mine.tasks.find((t) => t.id === mine.tasks[2].id)!;
    await backend.deleteProject(source.projectId);
    expect((await backend.getBounty(bountyId)).submission).toBeNull();
    expect(
      (await backend.listBounties()).every((b) => b.submission === null),
    ).toBe(true);
  });

  it("takes a seller from claim to a ready listing", async () => {
    const backend = new MockBackend();
    const unclaimed = await backend.getClaimListing("clm_test_1");
    expect(unclaimed.status).toBe("unclaimed");

    const claimed = await claimedListing(backend, "clm_test_1");
    expect(claimed.status).toBe("pending_repos");

    // GitHub cannot be connected before the agreements are accepted
    await expect(backend.getGitHubInstallUrl(claimed.id)).rejects.toThrow(
      /agreements/,
    );
    await expect(
      backend.completeGitHubInstall(install(claimed.id, [])),
    ).rejects.toThrow(/agreements/);

    // Both are kept on the account, not on the upload.
    expect((await backend.completeTutorial()).tutorialCompletedAt).toBeTruthy();
    expect((await backend.acceptPolicies(POLICIES)).policiesAccepted).toEqual(
      expect.objectContaining(POLICIES),
    );
    expect((await backend.getCurrentUser())?.policiesAccepted).not.toBeNull();

    // Nothing to process until a repo is connected
    await expect(backend.startProcessing(claimed.id)).rejects.toThrow(
      /Connect at least 1 repo/,
    );

    const [first, second] = claimed.projects;
    const connected = await backend.completeGitHubInstall(
      install(claimed.id, [first.id, second.id]),
    );
    expect(
      connected.projects.filter((r) => r.connected).map((r) => r.name),
    ).toEqual([first.name, second.name]);

    const processing = await backend.startProcessing(claimed.id);
    expect(processing.status).toBe("processing");

    const ready = await backend.simulateProcessingComplete(claimed.id);
    expect(ready.status).toBe("ready");
    expect(ready.tasks.length).toBeGreaterThanOrEqual(3);
    expect(ready.buyerSamples.length).toBeGreaterThanOrEqual(2);
    // Nothing is listed until the seller lists it, one task at a time
    expect(ready.tasks.every((t) => t.listed === false)).toBe(true);
    const one = ready.tasks[1];
    const listed = await backend.setTaskListed(ready.id, one.id, true);
    expect(listed.tasks.filter((t) => t.listed).map((t) => t.id)).toEqual([
      one.id,
    ]);
    expect(
      (await backend.setTaskListed(ready.id, one.id, false)).tasks.some(
        (t) => t.listed,
      ),
    ).toBe(false);
    await expect(
      backend.setTaskListed(ready.id, "tsk_missing", true),
    ).rejects.toThrow(/doesn't exist/);
  });

  it("deletes one project at a time, from every upload that holds it", async () => {
    const backend = new MockBackend();
    const claimed = await claimedListing(backend, "clm_first_up");
    await backend.acceptPolicies(POLICIES);
    const [a, b, , , folder] = claimed.projects;
    await backend.completeGitHubInstall(install(claimed.id, [a.id, b.id]));
    await backend.startProcessing(claimed.id);
    const ready = await backend.simulateProcessingComplete(claimed.id);
    await backend.getClaimListing("clm_second_up");
    const again = await backend.attachClaimToCurrentUser("clm_second_up");

    expect((await backend.deleteProject(a.id)).receiptId).toMatch(/^del_/);
    const left = await backend.getListing(ready.id);
    expect(left.projects.map((p) => p.id)).not.toContain(a.id);
    expect(left.sessionCount).toBe(ready.sessionCount - a.sessionCount);
    // Only its own tasks go, and the estimate follows.
    expect(left.tasks).toEqual(ready.tasks.filter((t) => t.projectId === b.id));
    expect(left.tasks.length).toBeGreaterThan(0);
    expect(
      left.buyerSamples.every((x) => left.tasks.some((t) => t.id === x.taskId)),
    ).toBe(true);
    expect(left.estimate.highUsd).toBeLessThan(ready.estimate.highUsd);
    const other = await backend.getListing(again.id);
    expect(other.projects.map((p) => p.id)).not.toContain(a.id);

    // A folder with no repo attached is a project like any other.
    expect(folder.remote).toBeNull();
    await backend.deleteProject(folder.id);

    // With the last connected one gone, it is back to choosing repos.
    await backend.deleteProject(b.id);
    const reset = await backend.getListing(ready.id);
    expect(reset.tasks).toEqual([]);
    expect(reset.status).toBe("pending_repos");

    // An upload with nothing left in it goes too.
    for (const project of reset.projects)
      await backend.deleteProject(project.id);
    expect(await backend.listMyListings()).toEqual([]);
    await expect(backend.deleteProject(a.id)).rejects.toThrow(/not found/);
  });

  it("deletes an account and everything in it, and nobody else's", async () => {
    const backend = new MockBackend();
    const { listing: theirs } = await readyListing(backend, "clm_theirs");
    await backend.logout();
    const { listing: mine } = await readyListing(
      backend,
      "clm_mine",
      "sam@example.com",
    );
    await backend.submitBountyTask(BOUNTIES[0].id, mine.tasks[0].id);

    expect((await backend.deleteAccount()).receiptId).toMatch(/^del_/);
    expect(await backend.getCurrentUser()).toBeNull();
    const saved = localStorage.getItem("surrender_mock_state_v2")!;
    expect(saved).not.toContain("sam@example.com");
    expect(saved).not.toContain(mine.id);
    await expect(
      backend.login({ email: "sam@example.com", password: "password123" }),
    ).rejects.toThrow();
    await expect(backend.deleteAccount()).rejects.toThrow("Sign in first.");

    await backend.login({
      email: "jordan@example.com",
      password: "password123",
    });
    expect((await backend.getListing(theirs.id)).tasks).toHaveLength(5);
  });

  it("estimates a range from connected projects only, and never tells the browser the rate", async () => {
    const backend = new MockBackend();
    const listing = await claimedListing(backend, "clm_estimate");
    expect(listing).not.toHaveProperty("usdPerMillionTokens");
    const rate = (tokens: number) =>
      (tokens * USD_PER_MILLION_TOKENS) / 1_000_000;
    const near = (amount: number) => Math.round(amount / 5) * 5;
    for (const project of listing.projects)
      expect(project).not.toHaveProperty("estimate");

    // Before GitHub is connected: every project that could be connected
    const onGitHub = listing.projects.filter((r) => r.onGitHub);
    expect(onGitHub.length).toBeLessThan(listing.projects.length);
    expect(listing.tokenCount).toBe(
      onGitHub.reduce((sum, r) => sum + r.tokenCount, 0),
    );
    // Earnings are always after surrender.AI's cut, before and after tasks are built.
    expect(listing.estimate.highUsd).toBe(
      near(SELLER_SHARE * rate(listing.tokenCount)),
    );

    await backend.acceptPolicies(POLICIES);
    const one = await backend.completeGitHubInstall(
      install(listing.id, [onGitHub[0].id]),
    );
    expect(one.tokenCount).toBe(onGitHub[0].tokenCount);
    expect(one.estimate.highUsd).toBe(
      near(SELLER_SHARE * rate(onGitHub[0].tokenCount)),
    );

    await backend.completeTutorial();
    await backend.startProcessing(listing.id);
    const ready = await backend.simulateProcessingComplete(listing.id);
    // Once tasks exist the price sits on each task, and the total comes from them
    for (const task of ready.tasks)
      expect(task.estimate.highUsd).toBe(near(rate(task.tokenCount)));
    expect(ready.estimate.highUsd).toBe(
      near(
        SELLER_SHARE *
          ready.tasks.reduce((sum, t) => sum + t.estimate.highUsd, 0),
      ),
    );

    // The low end is conservative: at most a fifth of the high end for a task, a tenth for a total.
    for (const { lowUsd, highUsd } of ready.tasks.map((t) => t.estimate)) {
      expect(lowUsd).toBeGreaterThan(0);
      expect(lowUsd).toBeLessThanOrEqual(highUsd / 5);
    }
    for (const { estimate } of [listing, one, ready]) {
      expect(estimate.lowUsd).toBeGreaterThan(0);
      expect(estimate.lowUsd).toBeLessThanOrEqual(estimate.highUsd / 10);
    }
  });

  it("never connects a repo that is not on GitHub", async () => {
    const backend = new MockBackend();
    const listing = await claimedListing(backend, "clm_off_github");
    await backend.acceptPolicies(POLICIES);
    const offGitHub = listing.projects.find((r) => !r.onGitHub)!;
    const after = await backend.completeGitHubInstall(
      install(
        listing.id,
        listing.projects.map((r) => r.id),
      ),
    );
    expect(after.projects.find((r) => r.id === offGitHub.id)?.connected).toBe(
      false,
    );
  });

  it("keeps a listing private to the account that claimed it", async () => {
    const backend = new MockBackend();
    const listing = await claimedListing(backend, "clm_private");
    await backend.logout();
    await expect(backend.getListing(listing.id)).rejects.toThrow();

    await backend.register({
      name: "Someone Else",
      email: "other@example.com",
      password: "password123",
    });
    await expect(backend.getListing(listing.id)).rejects.toThrow();
    await expect(
      backend.attachClaimToCurrentUser("clm_private"),
    ).rejects.toThrow(/another account/);
    await expect(
      backend.deleteProject(listing.projects[0].id),
    ).rejects.toThrow();
    await expect(
      backend.completeGitHubInstall(install(listing.id, [])),
    ).rejects.toThrow();
  });

  it("rebuilds tasks saved before they listed languages and changed files", async () => {
    const backend = new MockBackend();
    const claimed = await claimedListing(backend, "clm_old_tasks");
    await backend.acceptPolicies(POLICIES);
    await backend.completeTutorial();
    const fp = claimed.projects.find((r) => r.onGitHub)!.id;
    await backend.completeGitHubInstall(install(claimed.id, [fp]));
    await backend.startProcessing(claimed.id);
    await backend.simulateProcessingComplete(claimed.id);

    const saved = JSON.parse(localStorage.getItem("surrender_mock_state_v2")!);
    for (const task of saved.listings[claimed.id].tasks) {
      task.primaryLanguage = "Rust";
      delete task.languages;
      delete task.filesChanged;
    }
    localStorage.setItem("surrender_mock_state_v2", JSON.stringify(saved));

    const { tasks } = await new MockBackend().getListing(claimed.id);
    expect(tasks).toHaveLength(5);
    for (const task of tasks) {
      expect(task.languages.length).toBeGreaterThan(0);
      expect(task.filesChanged.length).toBeGreaterThan(0);
    }
  });

  it("keeps agreements and listed tasks saved by the older demo", async () => {
    const backend = new MockBackend();
    const { listing } = await readyListing(backend, "clm_older");
    const saved = JSON.parse(localStorage.getItem("surrender_mock_state_v2")!);
    const user = Object.values<{
      user: Record<string, unknown>;
    }>(saved.users)[0].user;
    // Agreements and the tutorial sat on the upload, with one switch for every task.
    saved.listings[listing.id].policiesAccepted = user.policiesAccepted;
    saved.listings[listing.id].tutorialCompletedAt = user.tutorialCompletedAt;
    saved.listings[listing.id].allowBuyerSamples = true;
    delete user.policiesAccepted;
    delete user.tutorialCompletedAt;
    for (const task of saved.listings[listing.id].tasks) delete task.listed;
    localStorage.setItem("surrender_mock_state_v2", JSON.stringify(saved));

    const later = new MockBackend();
    const me = await later.getCurrentUser();
    expect(me?.policiesAccepted).toEqual(expect.objectContaining(POLICIES));
    expect(me?.tutorialCompletedAt).toBeTruthy();
    const reloaded = await later.getListing(listing.id);
    expect(reloaded.tasks.every((t) => t.listed)).toBe(true);
    expect(reloaded).not.toHaveProperty("allowBuyerSamples");
    expect(reloaded).not.toHaveProperty("policiesAccepted");
  });

  it("turns repos and single prices saved by the older demo into projects and ranges", async () => {
    const backend = new MockBackend();
    const { listing } = await readyListing(backend, "clm_single");
    const saved = JSON.parse(localStorage.getItem("surrender_mock_state_v2")!);
    const old = saved.listings[listing.id];
    const repos = listing.projects.filter((p) => p.remote);
    old.repos = repos.map((p) => ({
      repoFingerprint: p.id,
      displayName: p.name,
      normalizedRemote: p.remote,
      onGitHub: p.onGitHub,
      sessionCount: p.sessionCount,
      tokenCount: p.tokenCount,
      connected: p.connected,
    }));
    delete old.projects;
    delete old.estimate;
    old.estimatedValueUsd = 1248;
    for (const task of old.tasks) {
      task.originalRepoName = listing.projects[0].name;
      task.estimatedValueUsd = 420;
      delete task.projectId;
      delete task.estimate;
    }
    localStorage.setItem("surrender_mock_state_v2", JSON.stringify(saved));

    const reloaded = await new MockBackend().getListing(listing.id);
    expect(reloaded.projects.slice(0, -1)).toEqual(repos);
    // Sessions that ran in no repo had no row before, so they get one that can be deleted.
    expect(reloaded.projects.at(-1)).toEqual(
      expect.objectContaining({
        name: "Older sessions without a repo",
        remote: null,
        sessionCount: 4,
      }),
    );
    expect(reloaded.tasks).toEqual(listing.tasks);
    expect(reloaded.estimate).toEqual(listing.estimate);
    expect(reloaded).not.toHaveProperty("repos");
  });

  it("has no way for a buyer to reach a seller", () => {
    const api: SurrenderApi = new MockBackend();
    const methods = Object.getOwnPropertyNames(Object.getPrototypeOf(api));
    expect(
      methods.filter((name) => /inquir|public|contact/i.test(name)),
    ).toEqual([]);
  });

  it("reads the summary in a `surrender upload --local-preview` link", async () => {
    const backend = new MockBackend();
    const summary = {
      listingId: "lst_cli999",
      claimToken: "clm_from_cli",
      sessionCount: 12,
      tokenCount: 4_000_000,
      agents: ["claude-code", "antigravity"],
      repos: [
        {
          repoFingerprint: "deadbeef12345678",
          displayName: "example-dev/my-custom-compiler",
          normalizedRemote: "github.com/example-dev/my-custom-compiler",
          host: "github.com",
          onGitHub: true,
          sessionCount: 12,
          tokenCount: 4_000_000,
        },
      ],
    };
    const encoded = btoa(JSON.stringify(summary))
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");

    const listing = await backend.getClaimListing("clm_from_cli", encoded);
    expect(listing.id).toBe("lst_cli999");
    expect(listing.sessionCount).toBe(12);
    expect(listing.projects[0].name).toBe("example-dev/my-custom-compiler");
    expect(listing.projects[0].connected).toBe(false);
    expect(listing.estimate).toEqual({ lowUsd: 45, highUsd: 480 });
  });
});

describe("mock backend with a short `surrender upload --local-preview` link", () => {
  beforeEach(() => {
    localStorage.clear();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("reads the summary the CLI left with the dev server", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", async (url: string) => {
      asked.push(url);
      return new Response(
        JSON.stringify({
          listingId: "lst_short",
          sessionCount: 7,
          agents: ["codex"],
          projects: [
            {
              id: "p_1",
              name: "widget",
              remote: "github.com/example-dev/widget",
              onGitHub: true,
              sessionCount: 5,
              tokenCount: 1_000_000,
            },
            {
              id: "p_2",
              name: "notes",
              remote: null,
              onGitHub: false,
              sessionCount: 2,
              tokenCount: 1_000,
            },
          ],
        }),
      );
    });
    const backend = new MockBackend(undefined, "/__surrender/preview");
    const listing = await backend.getClaimListing("clm_short_1");
    expect(asked).toEqual(["/__surrender/preview/clm_short_1"]);
    expect(listing.id).toBe("lst_short");
    expect(listing.sessionCount).toBe(7);
    expect(listing.projects.map((r) => r.name)).toEqual(["widget", "notes"]);
    // Once the listing exists the dev server is not asked again.
    await backend.getClaimListing("clm_short_1");
    expect(asked).toHaveLength(1);
  });

  it("falls back to demo data when the dev server has nothing", async () => {
    vi.stubGlobal("fetch", async () => new Response(null, { status: 404 }));
    const backend = new MockBackend(undefined, "/__surrender/preview");
    const listing = await backend.getClaimListing("clm_short_2");
    expect(listing.status).toBe("unclaimed");
    expect(listing.projects.length).toBeGreaterThan(0);
  });
});

describe("mock backend with the real GitHub (`make dev-github`)", () => {
  const SERVER = "http://localhost:8787";
  let calls: Array<{ path: string; body: Record<string, unknown> }>;
  /** Installation id -> the account and its picked repos on "GitHub" right now. Gone once uninstalled. */
  let installed: Record<string, { login: string; repos: string[] }>;
  /** The installations the approval kept from the last trip to GitHub can find. Null: all of them. */
  let reach: string[] | null;
  let withdrawn: boolean;
  let down: boolean;

  beforeEach(() => {
    localStorage.clear();
    calls = [];
    down = false;
    reach = null;
    withdrawn = false;
    installed = {
      "101": {
        login: "personal-dev",
        repos: [
          "github.com/personal-dev/raft-kv-engine",
          "github.com/someone/unrelated",
        ],
      },
    };
    vi.stubGlobal(
      "fetch",
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const path = String(input).replace(SERVER, "");
        const body = JSON.parse(String(init?.body ?? "{}"));
        calls.push({ path, body });
        const json = (status: number, data: unknown) =>
          new Response(JSON.stringify(data), { status });
        if (down) throw new TypeError("fetch failed");
        if (path.endsWith("/github/install-url")) {
          const page = body.installed
            ? "login/oauth/authorize"
            : "apps/surrender-dev/installations/new";
          return json(200, {
            url: `https://github.com/${page}?state=signed-state`,
          });
        }
        const describeInstall = (installationId: string) => ({
          installationId,
          accountLogin: installed[installationId].login,
          repositories: installed[installationId].repos,
          connection: `kept-${installationId}`,
        });
        if (path === "/v1/github/installations") {
          if (body.state !== "signed-state") {
            return json(400, {
              error: "That link from GitHub has expired. Choose repos again.",
            });
          }
          const ids = body.installationId
            ? [String(body.installationId)]
            : Object.keys(installed);
          return json(200, {
            listingId: Object.keys(
              JSON.parse(localStorage.getItem("surrender_mock_state_v2")!)
                .listings,
            )[0],
            connections: ids.map(describeInstall),
            authorization: "approval",
          });
        }
        if (path === "/v1/github/accounts") {
          if (withdrawn || body.authorization !== "approval")
            return json(401, { error: "Choose repos on GitHub again." });
          return json(200, {
            connections: Object.keys(installed)
              .filter((id) => reach?.includes(id) ?? true)
              .map(describeInstall),
            authorization: "approval",
          });
        }
        const id = String(body.connection).replace("kept-", "");
        if (!installed[id]) {
          return json(404, {
            error:
              "surrender.AI's GitHub App was removed. Reinstall it on GitHub.",
          });
        }
        return json(200, describeInstall(id));
      },
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  async function ready() {
    const backend = new MockBackend(SERVER);
    const listing = await claimedListing(backend, "clm_real");
    await backend.acceptPolicies(POLICIES);
    await backend.completeTutorial();
    return { backend, listing };
  }

  it("sends the seller to github.com and connects only what GitHub confirms", async () => {
    const { backend, listing } = await ready();
    expect(listing.id).toBe("lst_clmreal");

    // First GitHub says who they are, in case the app is on an account already. Then it is the install page.
    const link = async () =>
      (await backend.getGitHubInstallUrl(listing.id)).url;
    expect(await link()).toContain("github.com/login/oauth/authorize");

    const connected = await backend.completeGitHubInstall({
      installationId: "101",
      setupAction: "install",
      state: "signed-state",
      code: "one-time-code",
    });
    // Matched by remote: a picked repo with no sessions here changes nothing
    expect(
      connected.projects.filter((r) => r.connected).map((r) => r.remote),
    ).toEqual(["github.com/personal-dev/raft-kv-engine"]);
    expect(connected.github).toEqual([
      { installationId: "101", accountLogin: "personal-dev" },
    ]);
    expect(calls.at(-1)).toEqual({
      path: "/v1/github/installations",
      body: {
        installationId: "101",
        setupAction: "install",
        state: "signed-state",
        code: "one-time-code",
      },
    });
    expect(await link()).toContain("github.com/apps/");
  });

  it("connects nothing when the server refuses", async () => {
    const { backend, listing } = await ready();
    await expect(
      backend.completeGitHubInstall({
        installationId: "101",
        setupAction: "install",
        state: "made-up",
        code: "one-time-code",
      }),
    ).rejects.toThrow(/expired/);
    // A demo installation id means nothing to the real GitHub
    await expect(
      backend.completeGitHubInstall(install(listing.id, ["a91f40c7e8d21b93"])),
    ).rejects.toThrow(/Choose repos on GitHub again/);
    const after = await backend.getListing(listing.id);
    expect(after.projects.some((r) => r.connected)).toBe(false);
    expect(after.github).toEqual([]);
  });

  it("follows repos removed on GitHub, and an uninstall", async () => {
    const { backend, listing } = await ready();
    await backend.completeGitHubInstall({
      installationId: "101",
      setupAction: "install",
      state: "signed-state",
      code: "one-time-code",
    });

    // Without the approval, each account is asked about by itself
    withdrawn = true;
    installed["101"].repos = [];
    const emptied = await backend.getListing(listing.id);
    expect(emptied.projects.some((r) => r.connected)).toBe(false);
    expect(emptied.github).toHaveLength(1);
    expect(calls.at(-1)).toEqual({
      path: "/v1/github/installations/refresh",
      body: { connection: "kept-101" },
    });

    delete installed["101"];
    const gone = await backend.getListing(listing.id);
    expect(gone.github).toEqual([]);
    await expect(backend.startProcessing(listing.id)).rejects.toThrow(
      /Connect at least 1 repo/,
    );
  });

  async function twoAccounts() {
    installed = {
      "201": { login: "Example-Org", repos: ["github.com/example-org/api"] },
      "202": { login: "sam", repos: ["github.com/sam/notes"] },
      "203": { login: "not-in-this-upload", repos: [] },
    };
    const backend = new MockBackend(SERVER);
    const listing = await claimedListing(
      backend,
      "clm_two",
      undefined,
      TWO_ACCOUNTS,
    );
    await backend.acceptPolicies(POLICIES);
    const back = (installationId: string | null) =>
      backend.completeGitHubInstall({
        installationId,
        setupAction: installationId && "install",
        state: "signed-state",
        code: "one-time-code",
      });
    return { backend, listing, back };
  }

  it("adds each GitHub account to the ones connected before", async () => {
    const { backend, listing, back } = await twoAccounts();
    expect(connectedNames(await back("201"))).toEqual(["example-org/api"]);
    const both = await back("202");
    expect(connectedNames(both)).toEqual(["example-org/api", "sam/notes"]);
    expect(both.github.map((g) => g.accountLogin)).toEqual([
      "Example-Org",
      "sam",
    ]);

    // Each account follows its own changes on GitHub, and leaves the other alone
    installed["201"].repos = ["github.com/example-org/web"];
    const swapped = await backend.getListing(listing.id);
    expect(connectedNames(swapped)).toEqual(["example-org/web", "sam/notes"]);
    delete installed["201"];
    const left = await backend.getListing(listing.id);
    expect(connectedNames(left)).toEqual(["sam/notes"]);
    expect(left.github.map((g) => g.accountLogin)).toEqual(["sam"]);

    // Not being able to ask says nothing about what is connected
    down = true;
    expect(connectedNames(await backend.getListing(listing.id))).toEqual([
      "sam/notes",
    ]);
  });

  it("finds accounts that already have the app, which GitHub never sends back", async () => {
    const { backend, listing, back } = await twoAccounts();
    const found = await back(null);
    expect(connectedNames(found)).toEqual(["example-org/api", "sam/notes"]);
    expect(found.github).toHaveLength(2);

    // Picked on GitHub, without coming back through it
    installed["201"].repos.push("github.com/example-org/web");
    expect(connectedNames(await backend.getListing(listing.id))).toHaveLength(
      3,
    );
  });

  it("checks off repos by itself when the seller left GitHub halfway, or uploads again", async () => {
    const { backend, back } = await twoAccounts();
    const { "202": later, ...first } = installed;
    installed = first;
    await back("201");
    // They installed the app on one more account and never came back to this page
    installed["202"] = later;

    await backend.getClaimListing("clm_again", TWO_ACCOUNTS_AGAIN);
    const again = await backend.attachClaimToCurrentUser("clm_again");
    expect(connectedNames(again)).toEqual([]);
    expect(connectedNames(await backend.getListing(again.id))).toEqual([
      "example-org/api",
      "sam/notes",
    ]);
  });

  it("keeps the accounts of a second GitHub user, which the first one can't see", async () => {
    const { backend, listing, back } = await twoAccounts();
    await back("201");
    reach = ["202"];
    await back("202");
    expect(connectedNames(await backend.getListing(listing.id))).toEqual([
      "example-org/api",
      "sam/notes",
    ]);
  });

  it("keeps a connection saved when an upload could only have one account", async () => {
    const { backend, listing, back } = await twoAccounts();
    await back("201");
    const key = "surrender_mock_state_v2";
    const saved = JSON.parse(localStorage.getItem(key)!);
    saved.listings[listing.id].github = saved.listings[listing.id].github[0];
    saved.githubConnections = { [listing.id]: "kept-201" };
    delete saved.githubAccounts;
    localStorage.setItem(key, JSON.stringify(saved));

    const loaded = await backend.getListing(listing.id);
    expect(loaded.github).toHaveLength(1);
    expect(connectedNames(loaded)).toEqual(["example-org/api"]);
    expect(connectedNames(await back("202"))).toHaveLength(2);
  });
});

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

/** How it works, then the agreements: the two steps every account does before the CLI. */
async function seeHowItWorksAndAgree() {
  expect(
    await screen.findByRole("heading", { name: "Upload your coding sessions" }),
  ).toBeInTheDocument();
  expect(screen.queryByText(UPLOAD_COMMAND)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Skip to agreements" }));

  // Agreements: the button stays off until every box is ticked
  expect(
    await screen.findByRole("heading", { name: "Review agreements" }),
  ).toBeInTheDocument();
  expect(screen.queryByText(UPLOAD_COMMAND)).not.toBeInTheDocument();
  const accept = screen.getByRole("button", { name: "Accept agreements" });
  expect(accept).toBeDisabled();
  for (const box of screen.getAllByRole("checkbox")) {
    expect(box).not.toBeChecked();
    fireEvent.click(box);
  }
  expect(accept).toBeEnabled();
  fireEvent.click(accept);
}

function createAccount() {
  fireEvent.change(screen.getByLabelText("Email"), {
    target: { value: "dev@example.com" },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: "correct-horse-battery" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Create account" }));
}

/** The whole way in, in order: account, how it works, agreements, the CLI, then its link. */
async function walkToRepos(claimToken: string) {
  renderAt("/start");
  expect(
    await screen.findByRole("heading", { name: "Create your account" }),
  ).toBeInTheDocument();
  createAccount();
  await seeHowItWorksAndAgree();

  // Only now is the CLI handed over
  expect(
    await screen.findByRole("heading", {
      name: "Upload your AI coding sessions",
    }),
  ).toBeInTheDocument();
  expect(screen.getByText(UPLOAD_COMMAND)).toBeInTheDocument();
  expect(screen.getByRole("list", { name: "Step 4 of 7" })).toBeInTheDocument();

  // The link the CLI prints
  cleanup();
  renderAt(`/claim/${claimToken}`);
  expect(
    await screen.findByRole("heading", { name: "Sessions uploaded" }),
  ).toBeInTheDocument();
  expect(screen.getByText("Coding agents")).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Continue" }));

  expect(
    await screen.findByRole("heading", {
      name: "Choose repos surrender.AI can read",
    }),
  ).toBeInTheDocument();
}

describe("portal", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  it("opens on the landing page, with one way in", async () => {
    renderAt("/");
    expect(
      await screen.findByRole("heading", {
        name: /AI will replace you\.\s*Get paid before it does\./,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Surrender your data" }),
    ).toHaveAttribute("href", "/start");
    expect(screen.getByRole("link", { name: "Jason Fan" })).toHaveAttribute(
      "href",
      "https://x.com/thejasonfan",
    );
    expect(screen.getByRole("contentinfo")).toHaveTextContent(
      "Created by Jason Fan, in San Francisco",
    );

    const links = screen.getByRole("navigation", { name: "Links" });
    const toggle = within(links).getByRole("button", { name: "Links" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(
      within(links)
        .getAllByRole("link")
        .map((link) => [link.textContent, link.getAttribute("href")]),
    ).toEqual([
      ["</>GitHub", "https://github.com/surrender-ai/surrender"],
      [
        "[=]Machines of Loving Grace",
        "https://darioamodei.com/essay/machines-of-loving-grace",
      ],
      [
        "[=]The Adolescence of Technology",
        "https://darioamodei.com/essay/the-adolescence-of-technology",
      ],
      ["[=]AI 2027", "https://ai-2027.com/"],
      [
        "[=]What comes after AGI?",
        "https://institute.deepmind.com/essays/what-comes-after-agi/",
      ],
      ["[=]Gradual Disempowerment", "https://arxiv.org/abs/2501.16946"],
    ]);
    expect(
      within(screen.getByRole("main"))
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual(["156M tokens uploaded", "$12,199 paid out"]);
    expect(screen.getByText("since Dec 10, 2026")).toBeInTheDocument();

    // The privacy policy opens without an account
    fireEvent.click(screen.getByRole("link", { name: "Privacy policy" }));
    expect(
      await screen.findByRole("heading", { name: "Privacy policy" }),
    ).toBeInTheDocument();
    const policy = POLICY_DOCUMENTS.find((doc) => doc.id === "privacy")!;
    for (const paragraph of policy.fullText)
      expect(screen.getByText(paragraph)).toBeInTheDocument();
  });

  it("shows how it works and the agreements before the CLI", async () => {
    renderAt("/start");
    expect(
      await screen.findByRole("heading", { name: "Create your account" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Continue with Google" }),
    ).toBeInTheDocument();
    expect(screen.queryByText(UPLOAD_COMMAND)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Email"), {
      target: { value: "jordan@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "password123" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    await seeHowItWorksAndAgree();

    expect(await screen.findByText(UPLOAD_COMMAND)).toBeInTheDocument();
    expect(UPLOAD_WARNING).toBe(
      "We remove recognized secrets on your computer before upload. Only upload projects you're authorized to share.",
    );
    expect(screen.getByText(UPLOAD_WARNING)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Your agent" }));
    expect(screen.getByText(AGENT_PROMPT)).toBeInTheDocument();
  });

  it("signs in and creates accounts on the same page, one click apart", async () => {
    const switches = async (to: string, heading: string) => {
      fireEvent.click(await screen.findByRole("button", { name: to }));
      expect(
        screen.getByRole("heading", { name: heading }),
      ).toBeInTheDocument();
    };
    renderAt("/start");
    await switches("Have an account? Sign in", "Sign in");
    cleanup();

    // A page that needs an account opens it ready to sign in
    renderAt("/settings");
    expect(
      await screen.findByRole("heading", { name: "Sign in" }),
    ).toBeInTheDocument();
    await switches(
      "New to surrender.AI? Create an account",
      "Create your account",
    );
  });

  it("takes someone who signs in to their listings, or to the setup they left", async () => {
    const signIn = async (email: string) => {
      renderAt("/");
      fireEvent.click(
        await screen.findByRole("link", { name: "Surrender your data" }),
      );
      fireEvent.click(
        await screen.findByRole("button", { name: "Have an account? Sign in" }),
      );
      fireEvent.change(await screen.findByLabelText("Email"), {
        target: { value: email },
      });
      fireEvent.change(screen.getByLabelText("Password"), {
        target: { value: "password123" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    };
    const backend = new MockBackend();
    const account = (email: string) =>
      backend.register({ name: "Sam", email, password: "password123" });
    await account("new@example.com");
    await account("set-up@example.com");
    await backend.completeTutorial();
    await backend.acceptPolicies({
      usageAgreementVersion: "2026-12",
      privacyPolicyVersion: "2026-12",
      sellerLicensingVersion: "2026-12",
      ownershipAttestation: true,
    });
    await backend.logout();

    await signIn("set-up@example.com");
    expect(
      await screen.findByRole("heading", { name: "Your listings" }),
    ).toBeInTheDocument();
    cleanup();
    await backend.logout();

    await signIn("new@example.com");
    expect(
      await screen.findByRole("heading", {
        name: "Upload your coding sessions",
      }),
    ).toBeInTheDocument();
  });

  it("signs in with Google and returns to the page it started from", async () => {
    sessionStorage.setItem("surrender_after_sign_in", "/start");
    renderAt("/auth/google/callback?code=demo");
    // A new account starts with how it works, not with the CLI.
    expect(
      await screen.findByRole("heading", {
        name: "Upload your coding sessions",
      }),
    ).toBeInTheDocument();
    expect(sessionStorage.getItem("surrender_after_sign_in")).toBeNull();
    expect((await new MockBackend().getCurrentUser())?.email).toBe(
      DEMO_GOOGLE_EMAIL,
    );
    // An account made through Google has no password to sign in with.
    await expect(
      new MockBackend().login({ email: DEMO_GOOGLE_EMAIL, password: "" }),
    ).rejects.toThrow();
  });

  it("never follows a return address that leaves the app", async () => {
    sessionStorage.setItem("surrender_after_sign_in", "//evil.example/steal");
    renderAt("/auth/google/callback?code=demo");
    expect(
      await screen.findByRole("heading", { name: "Your listings" }),
    ).toBeInTheDocument();
    // The main page of an account that has not set up yet: a way in, and no CLI.
    expect(
      await screen.findByRole("link", { name: "Continue setup" }),
    ).toHaveAttribute("href", "/onboarding/how-it-works");
    expect(screen.queryByText(UPLOAD_COMMAND)).not.toBeInTheDocument();
  });

  it("says so when Google sends nobody back", async () => {
    renderAt("/auth/google/callback");
    expect(
      await screen.findByRole("heading", {
        name: "Couldn't sign in with Google",
      }),
    ).toBeInTheDocument();
    cleanup();
    renderAt("/auth/google/callback?code=wrong");
    expect(
      await screen.findByText("Google didn't finish signing you in."),
    ).toBeInTheDocument();
  });

  it("sends a signed-out visitor to sign in instead of showing anything of an account", async () => {
    for (const path of [
      "/settings",
      "/onboarding/lst_anything/repos",
      "/listings/lst_anything/processing",
      "/onboarding/upload",
      "/projects",
      "/bounties/verified-raft",
    ]) {
      renderAt(path);
      expect(
        await screen.findByRole("heading", { name: "Sign in" }),
      ).toBeInTheDocument();
      cleanup();
    }
  });

  it("has no page per upload: tasks are on the main page", async () => {
    const { listing } = await readyListing(new MockBackend(), "clm_one_page");
    renderAt(`/listings/${listing.id}`);
    expect(
      await screen.findByRole("heading", { name: "Your listings" }),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("columnheader", { name: "Listed" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("navigation", { name: "Listing types" }).textContent,
    ).toBe("Tasks5Projects5Bounties");
    expect(screen.queryByText(/sessions · /)).not.toBeInTheDocument();
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
  });

  it("goes back from the upload step to the tutorial, and returns", async () => {
    const backend = new MockBackend();
    await backend.register({
      name: "Sam",
      email: "back@example.com",
      password: "password123",
    });
    await backend.completeTutorial();
    await backend.acceptPolicies(POLICIES);
    renderAt("/onboarding/upload");
    fireEvent.click(await screen.findByRole("link", { name: "Back" }));
    expect(
      await screen.findByRole("heading", { name: "How surrender.AI works" }),
    ).toBeInTheDocument();
    // Already agreed, so nothing here points at the agreements
    expect(screen.queryByText(/agreements/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Skip" }));
    expect(await screen.findByText(UPLOAD_COMMAND)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("link", { name: "Back" }));
    await screen.findByRole("heading", { name: "Upload your coding sessions" });
    for (let i = 0; i < 5; i++)
      fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText(UPLOAD_COMMAND)).toBeInTheDocument();
  });

  it("opens the upload steps again from Create more listings", async () => {
    const backend = new MockBackend();
    await readyListing(backend, "clm_more");
    // A second upload with no repos yet adds nothing above the tasks
    await backend.getClaimListing("clm_2_unfinished");
    await backend.attachClaimToCurrentUser("clm_2_unfinished");
    renderAt("/");
    fireEvent.click(
      await screen.findByRole("button", { name: "Create more listings" }),
    );
    expect(screen.queryByText(/No repos connected/)).not.toBeInTheDocument();
    const dialog = screen.getByRole("dialog", {
      name: "Upload your AI coding sessions",
    });
    expect(dialog).toHaveTextContent(UPLOAD_COMMAND);
    expect(dialog).toHaveTextContent(UPLOAD_WARNING);
    fireEvent.click(screen.getByRole("tab", { name: "Your agent" }));
    expect(screen.getByText(AGENT_PROMPT)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shows where the first upload stands until it has tasks", async () => {
    const backend = new MockBackend();
    const listing = await claimedListing(backend, "clm_first");
    await backend.completeTutorial();
    await backend.acceptPolicies(POLICIES);
    renderAt("/");
    expect(
      await screen.findByRole("heading", { name: "Connect your repos" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Create more listings" }),
    ).not.toBeInTheDocument();

    await backend.completeGitHubInstall(
      install(listing.id, [listing.projects[0].id]),
    );
    await backend.startProcessing(listing.id);
    cleanup();
    renderAt("/");
    expect(
      await screen.findByRole("link", { name: "View progress" }),
    ).toHaveAttribute("href", `/listings/${listing.id}/processing`);
  });

  it("has no buyer page", async () => {
    renderAt("/l/surrender-abc123");
    expect(
      await screen.findByRole("link", { name: "Surrender your data" }),
    ).toBeInTheDocument();
  });

  it("lists your listings on the main page, one tab per listing type", async () => {
    const listing = await claimedListing(new MockBackend(), "clm_home");
    renderAt("/");
    expect(
      await screen.findByRole("heading", { name: "Your listings" }),
    ).toBeInTheDocument();
    const tabs = screen.getByRole("navigation", { name: "Listing types" });
    expect(
      await screen.findByRole("link", { name: "Choose repos" }),
    ).toHaveAttribute("href", `/onboarding/${listing.id}/repos`);
    expect(tabs.textContent).toBe("TasksProjects5Bounties");

    fireEvent.click(screen.getByRole("link", { name: /^Projects/ }));
    // Every project that was uploaded, and whether its repo is connected. No wanted list here.
    for (const project of listing.projects)
      expect(screen.getByText(project.name)).toBeInTheDocument();
    expect(screen.getAllByText("Not connected")).toHaveLength(3);
    expect(screen.getByText("Not on GitHub")).toBeInTheDocument();
    expect(screen.getByText("No repo")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Choose repos on GitHub" }),
    ).toBeInTheDocument();
    for (const bounty of BOUNTIES)
      expect(screen.queryByText(bounty.field)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("link", { name: "Bounties" }));
    expect(BOUNTIES_INTRO).toBe(
      "Frontier tasks. Submit a solution and get paid immediately when the solution is verified.",
    );
    expect(screen.getByText(BOUNTIES_INTRO)).toBeInTheDocument();
    for (const bounty of BOUNTIES) {
      const row = await screen.findByRole("link", {
        name: new RegExp(bounty.field),
      });
      expect(row).toHaveAttribute("href", `/bounties/${bounty.id}`);
      expect(row.textContent).toContain(formatUsd(bounty.rewardUsd));
    }
  });

  it("lists your projects once each, and connects repos on GitHub", async () => {
    const backend = new MockBackend();
    const { listing } = await readyListing(backend, "clm_projects");
    renderAt("/projects");
    await screen.findByText(listing.projects[0].name);
    expect(screen.getAllByLabelText("Connected")).toHaveLength(1);

    // Connecting one more on GitHub comes back here
    const added = listing.projects.find((r) => r.onGitHub && !r.connected)!;
    fireEvent.click(
      screen.getByRole("button", { name: "Add more repos on GitHub" }),
    );
    fireEvent.click(
      await screen.findByRole("checkbox", {
        name: new RegExp(added.name.split("/")[1]),
      }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: /^(Install|Save|Update)/ }),
    );
    expect(await screen.findAllByLabelText("Connected")).toHaveLength(2);

    // A second upload of the same projects does not show them twice, or lose the connection
    await backend.getClaimListing("clm_second_upload");
    await backend.attachClaimToCurrentUser("clm_second_upload");
    cleanup();
    renderAt("/projects");
    expect(await screen.findAllByText(added.name)).toHaveLength(1);
    expect(screen.getAllByLabelText("Connected")).toHaveLength(2);
    expect(
      screen.getByRole("navigation", { name: "Listing types" }).textContent,
    ).toBe("Tasks5Projects5Bounties");
  });

  it("deletes a project from Settings, and its tasks with it", async () => {
    const backend = new MockBackend();
    const { listing } = await readyListing(backend, "clm_settings");
    const project = listing.projects.find((p) => p.connected)!;
    renderAt("/settings");
    const button = { name: `Delete ${project.name}` };
    fireEvent.click(await screen.findByRole("button", button));
    const dialog = screen.getByRole("dialog", {
      name: "Delete this project from surrender.AI?",
    });
    expect(dialog.textContent).toContain(project.name);
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect((await backend.getListing(listing.id)).tasks).toHaveLength(5);

    fireEvent.click(screen.getByRole("button", button));
    fireEvent.click(screen.getByRole("button", { name: "Delete project" }));
    await waitFor(() =>
      expect(screen.queryByRole("button", button)).not.toBeInTheDocument(),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Delete / })).toHaveLength(5);
    expect((await backend.getListing(listing.id)).tasks).toEqual([]);
  });

  it("deletes the account only once you type it out", async () => {
    const backend = new MockBackend();
    await readyListing(backend, "clm_goodbye");
    renderAt("/settings");
    const zone = await screen.findByRole("region", { name: "Danger zone" });
    expect(zone.textContent).toContain(
      "Your account and all listings and data associated with it will be deleted.",
    );
    fireEvent.click(
      within(zone).getByRole("button", { name: "Delete my account" }),
    );
    const dialog = screen.getByRole("dialog", { name: "Delete your account?" });
    const confirm = within(dialog).getByRole("button", {
      name: "Delete my account",
    });
    const typed = within(dialog).getByLabelText(
      'Type "delete my account" to confirm',
    );
    expect(confirm).toBeDisabled();
    fireEvent.change(typed, { target: { value: "delete my" } });
    expect(confirm).toBeDisabled();
    // Enter does not get around it either.
    fireEvent.submit(typed.closest("form")!);
    expect(await backend.getCurrentUser()).not.toBeNull();

    fireEvent.change(typed, { target: { value: "delete my account" } });
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);
    expect(
      await screen.findByRole("heading", { name: "Account deleted" }),
    ).toBeInTheDocument();
    expect(await backend.getCurrentUser()).toBeNull();

    cleanup();
    renderAt("/settings");
    expect(
      await screen.findByRole("heading", { name: "Sign in" }),
    ).toBeInTheDocument();
  });

  it("shows a bounty's task and every criterion a solution must meet", async () => {
    await claimedListing(new MockBackend(), "clm_bounty");
    const bounty = BOUNTIES[0];
    renderAt(`/bounties/${bounty.id}`);
    expect(
      await screen.findByRole("heading", { name: bounty.title }),
    ).toBeInTheDocument();
    expect(screen.getByText(bounty.description)).toBeInTheDocument();
    expect(screen.getByText(formatUsd(bounty.rewardUsd))).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Acceptance criteria" }),
    ).toBeInTheDocument();
    for (const criterion of bounty.criteria)
      expect(screen.getByText(criterion)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Bounties" })).toHaveAttribute(
      "href",
      "/bounties",
    );

    cleanup();
    renderAt("/bounties/no-such-bounty");
    expect(await screen.findByText(BOUNTIES_INTRO)).toBeInTheDocument();
  });

  it("submits one of your uploaded tasks to a bounty, and withdraws it", async () => {
    const backend = new MockBackend();
    const { listing } = await readyListing(backend, "clm_submit");
    const bounty = BOUNTIES[6];
    const task = listing.tasks[0];
    renderAt(`/bounties/${bounty.id}`);

    expect(
      await screen.findByRole("heading", { name: "Choose a task" }),
    ).toBeInTheDocument();
    const submit = await screen.findByRole("button", {
      name: "Submit for review",
    });
    expect(submit).toBeDisabled();
    // A search box over the tasks they already have
    const search = screen.getByRole("combobox", { name: "Choose a task" });
    expect(screen.queryByRole("option")).not.toBeInTheDocument();
    fireEvent.focus(search);
    expect(screen.getAllByRole("option")).toHaveLength(listing.tasks.length);
    fireEvent.change(search, { target: { value: "no such task" } });
    expect(screen.getByText("No matching tasks")).toBeInTheDocument();
    fireEvent.change(search, {
      target: { value: task.title.slice(4, 18).toUpperCase() },
    });
    expect(screen.getAllByRole("option")).toHaveLength(1);
    fireEvent.keyDown(search, { key: "Enter" });
    expect(search).toHaveValue(task.title);
    expect(screen.queryByRole("option")).not.toBeInTheDocument();
    fireEvent.click(submit);

    expect(
      await screen.findByRole("heading", { name: "Your submission" }),
    ).toBeInTheDocument();
    expect(screen.getByText(task.title)).toBeInTheDocument();
    expect(screen.getByText("In review")).toBeInTheDocument();
    expect((await new MockBackend().getBounty(bounty.id)).submission).toEqual(
      expect.objectContaining({
        taskId: task.id,
        listingId: listing.id,
        status: "in_review",
      }),
    );

    // The list shows where it stands.
    cleanup();
    renderAt("/bounties");
    const row = await screen.findByRole("link", {
      name: new RegExp(bounty.field),
    });
    expect(row.textContent).toContain("In review");

    cleanup();
    renderAt(`/bounties/${bounty.id}`);
    fireEvent.click(await screen.findByRole("button", { name: "Withdraw" }));
    expect(
      await screen.findByRole("button", { name: "Submit for review" }),
    ).toBeInTheDocument();
    expect(
      (await new MockBackend().getBounty(bounty.id)).submission,
    ).toBeNull();
  });

  it("only ever offers tasks you already have, never an upload", async () => {
    await claimedListing(new MockBackend(), "clm_no_tasks");
    renderAt(`/bounties/${BOUNTIES[0].id}`);
    fireEvent.focus(
      await screen.findByRole("combobox", { name: "Choose a task" }),
    );
    expect(screen.getByText("No tasks yet")).toBeInTheDocument();
    expect(screen.queryByRole("option")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Submit for review" }),
    ).toBeDisabled();
    expect(screen.queryByText(UPLOAD_COMMAND)).not.toBeInTheDocument();
  });

  it("has one bounty per kind of codebase, each with a full checklist", () => {
    expect(BOUNTIES.map((b) => b.field)).toEqual([
      "Chip design",
      "Embedded firmware and PCB design",
      "RF, antennas and electromagnetics",
      "ML systems and kernels",
      "Guidance, navigation and control",
      "Applied cryptography",
      "Formal methods",
      "Licensed vulnerability research",
      "Robotics control and planning",
      "Structural analysis and FEM",
      "Advanced math and physics",
    ]);
    expect(new Set(BOUNTIES.map((b) => b.id)).size).toBe(BOUNTIES.length);
    for (const bounty of BOUNTIES) {
      expect(bounty.criteria.length).toBeGreaterThanOrEqual(9);
      expect(new Set(bounty.criteria).size).toBe(bounty.criteria.length);
      expect(bounty.rewardUsd).toBeGreaterThan(0);
      const words = [bounty.title, bounty.description, ...bounty.criteria];
      expect(words.join(" ")).not.toMatch(/\u2014|\$/);
    }
  });

  it("keeps bounties and projects behind sign in", async () => {
    renderAt("/bounties");
    expect(
      await screen.findByRole("heading", { name: "Sign in" }),
    ).toBeInTheDocument();
    cleanup();
    renderAt(`/bounties/${BOUNTIES[0].id}`);
    expect(
      await screen.findByRole("heading", { name: "Sign in" }),
    ).toBeInTheDocument();
  });

  it("explains how it works, in order, before anything is agreed or installed", async () => {
    await new MockBackend().register({
      name: "Jordan Kim",
      email: "jordan@example.com",
      password: "password123",
    });
    // The CLI step and the agreements both lead back here until it has been seen.
    renderAt("/onboarding/upload");
    expect(
      await screen.findByRole("heading", {
        name: "Upload your coding sessions",
      }),
    ).toBeInTheDocument();
    cleanup();
    renderAt("/onboarding/agreements");
    expect(
      await screen.findByRole("heading", {
        name: "Upload your coding sessions",
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("list", { name: "Step 2 of 7" }),
    ).toBeInTheDocument();

    const titles = [
      "Upload your coding sessions",
      "Get an initial quote",
      "We build tasks from your data",
      "Get paid in 3-7 days",
      "Get paid again when your tasks sell",
      "You stay in control",
    ];
    for (const [i, title] of titles.entries()) {
      expect(
        await screen.findByRole("heading", { name: title }),
      ).toBeInTheDocument();
      // One title over every slide, and one tracker: the setup steps at the top.
      expect(
        screen.getByRole("heading", {
          level: 1,
          name: "How surrender.AI works",
        }),
      ).toBeInTheDocument();
      expect(screen.getAllByRole("list", { name: /^Step/ })).toHaveLength(1);
      expect(
        screen.queryByRole("button", { name: /^Go to/ }),
      ).not.toBeInTheDocument();
      if (i < titles.length - 1)
        fireEvent.click(screen.getByRole("button", { name: "Next" }));
    }
    fireEvent.click(screen.getByRole("button", { name: "Review agreements" }));
    expect(
      await screen.findByRole("heading", { name: "Review agreements" }),
    ).toBeInTheDocument();

    // Seen but not agreed: the CLI step still leads to the agreements.
    cleanup();
    renderAt("/onboarding/upload");
    expect(
      await screen.findByRole("heading", { name: "Review agreements" }),
    ).toBeInTheDocument();
    expect(screen.queryByText(UPLOAD_COMMAND)).not.toBeInTheDocument();
  });

  it("takes a quote request for data that isn't code, then returns to the same step", async () => {
    await new MockBackend().register({
      name: "jordan",
      email: "jordan@example.com",
      password: "password123",
    });
    renderAt("/onboarding/how-it-works");
    const firstStep = () =>
      screen.findByRole("heading", { name: "Upload your coding sessions" });
    const notCode = () =>
      screen.queryByRole("button", { name: "My data isn't code" });
    await firstStep();

    // Only the first screen offers it.
    expect(notCode()).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByRole("heading", { name: "Get an initial quote" });
    expect(notCode()).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    await firstStep();
    fireEvent.click(notCode()!);

    expect(
      await screen.findByRole("heading", { name: "Get a custom quote" }),
    ).toBeInTheDocument();
    const choices = (question: RegExp) =>
      within(screen.getByRole("group", { name: question }));
    expect(
      choices(/types of data/)
        .getAllByRole("checkbox")
        .map((box) => box.closest("label")!.textContent),
    ).toEqual([...DATA_TYPES]);
    expect(
      choices(/industries/)
        .getAllByRole("checkbox")
        .map((box) => box.closest("label")!.textContent),
    ).toEqual([...INDUSTRIES]);

    // Every question has to be answered.
    const send = () =>
      fireEvent.click(screen.getByRole("button", { name: "Request a quote" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    send();
    expect(screen.getAllByRole("alert")).toHaveLength(6);

    fireEvent.change(screen.getByLabelText("Full name"), {
      target: { value: " Jordan Kim " },
    });
    const pick = (question: RegExp, option: string) =>
      fireEvent.click(choices(question).getByLabelText(option));
    pick(/size/, "<1GB");
    pick(/size/, "10-100GB");
    pick(/types of data/, "Support tickets");
    pick(/types of data/, "Legal contracts");
    pick(/types of data/, "Other audio");
    pick(/types of data/, "Legal contracts");
    pick(/industries/, "Healthcare");
    pick(/language/, "Spanish");
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    send();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    pick(/permission/, "No");
    send();

    // Back where they were, with setup still open to them.
    await firstStep();
    expect(screen.getByText(QUOTE_REQUESTED)).toBeInTheDocument();
    expect(notCode()).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next" })).toBeEnabled();
    const saved = JSON.parse(localStorage.getItem("surrender_mock_state_v2")!);
    expect(Object.values(saved.quoteRequests)).toEqual([
      {
        fullName: "Jordan Kim",
        datasetSize: "10-100GB",
        dataTypes: ["Support tickets", "Other audio"],
        industries: ["Healthcare"],
        primaryLanguage: "Spanish",
        canLicense: false,
      },
    ]);

    // Still there after a reload, and the form isn't offered twice.
    cleanup();
    renderAt("/onboarding/quote");
    await firstStep();
    expect(screen.getByText(QUOTE_REQUESTED)).toBeInTheDocument();
  });

  it("takes someone who ran the CLI first through the same steps before repos", async () => {
    renderAt("/claim/clm_cli_first");
    expect(
      await screen.findByRole("heading", { name: "Sessions uploaded" }),
    ).toBeInTheDocument();
    createAccount();
    await seeHowItWorksAndAgree();
    // Their upload is waiting, so there is no CLI step to send them to.
    expect(
      await screen.findByRole("heading", {
        name: "Choose repos surrender.AI can read",
      }),
    ).toBeInTheDocument();
  });

  it("walks from the CLI link to a ready listing, choosing repos on GitHub", async () => {
    await walkToRepos("clm_ui_flow");

    // The repo on another host cannot be connected, and is left out of the estimate
    expect(screen.getByText("Not on GitHub")).toBeInTheDocument();
    expect(screen.getByText("$250 - $2,520")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Continue" }),
    ).not.toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "Choose repos on GitHub" }),
    );

    // GitHub's own screen (a demo stand-in here) is where repos are picked
    expect(
      await screen.findByRole("heading", { name: "Install surrender.AI" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("checkbox", { name: /internal-ledger-svc/ }),
    ).not.toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("checkbox", { name: /canvas-diff-workbench/ }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Install" }));

    // Back in surrender.AI: the two picked repos are connected and the estimate follows
    expect(
      await screen.findByRole("heading", { name: "Repo access" }),
    ).toBeInTheDocument();
    expect(screen.getAllByLabelText("Connected")).toHaveLength(2);
    expect(screen.getByText("Not connected")).toBeInTheDocument();
    expect(screen.getByText("$210 - $2,110")).toBeInTheDocument();
    // One repo is left, so choosing it is offered first, and going on without it asks first
    expect(
      screen
        .getAllByRole("button")
        .map((b) => b.textContent)
        .slice(-2),
    ).toEqual(["Add more repos on GitHub", "Continue"]);
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    const warning = screen.getByRole("dialog", { name: "Are you sure?" });
    expect(warning).toHaveTextContent(
      "Projects without connected repositories don't qualify for payment.",
    );
    fireEvent.click(within(warning).getByRole("button", { name: "Go back" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: "Continue",
      }),
    );

    // Processing shows the same estimate
    expect(await screen.findByText("Checking uploads")).toBeInTheDocument();
    expect(screen.getByText("$210 - $2,110")).toBeInTheDocument();
    expect(screen.getByText("dev@example.com")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Skip ahead" }));

    // The main page: every task, nothing listed yet, and no buyer link or inbox
    expect(
      await screen.findByRole("heading", { name: "Your listings" }),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("columnheader", { name: "Task" }),
    ).toBeInTheDocument();
    // Prices sit on tasks now: one per row, and the total is the seller's share of them.
    const built = Object.values<Listing>(
      JSON.parse(localStorage.getItem("surrender_mock_state_v2")!).listings,
    )[0];
    expect(built.tasks).toHaveLength(5);
    expect(
      screen.getByRole("columnheader", { name: "Est. sale price" }),
    ).toBeInTheDocument();
    // A task shows its languages, difficulty and price, then the problem, the
    // seller's contributions and each file changed. No tests.
    expect(
      screen.getByRole("columnheader", { name: "Languages" }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("list", { name: "Languages" })).toHaveLength(5);
    fireEvent.click(
      screen.getByRole("button", { name: /cursor desync/, expanded: false }),
    );
    for (const name of ["Problem", "Your contributions", "Files changed"])
      expect(screen.getByRole("heading", { name })).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Tests" }),
    ).not.toBeInTheDocument();
    expect(screen.getAllByText("CSS").length).toBeGreaterThan(0);
    const file = screen.getByText("src/diff/pane.css").closest("li")!;
    expect(file.textContent).toBe("src/diff/pane.css+4 −2");
    // What a buyer would see of it, one click away
    fireEvent.click(screen.getByRole("button", { name: "Buyer sample" }));
    expect(
      screen.getByRole("dialog", { name: "Buyer sample" }),
    ).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: /cursor desync/, expanded: true }),
    );
    for (const { estimate } of built.tasks)
      expect(
        screen.getAllByText(formatUsdRange(estimate)).length,
      ).toBeGreaterThan(0);
    expect(
      screen.getByText(formatUsdRange(built.estimate)),
    ).toBeInTheDocument();
    expect(screen.queryByText(/per 1M tokens/)).not.toBeInTheDocument();

    // Deleting is out of the way: three dots, Settings
    expect(
      screen.queryByRole("button", { name: /Delete/ }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Menu" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Settings" }));
    expect(
      await screen.findByRole("heading", { name: "Settings" }),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("button", {
        name: "Delete personal-dev/raft-kv-engine",
      }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "Back" }));
    expect(
      await screen.findByRole("heading", { name: "Your listings" }),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("columnheader", { name: "Listed" }),
    ).toBeInTheDocument();
    // Each task has its own switch, all off, and no switch covers the whole listing.
    expect(
      screen.getByRole("columnheader", { name: "Listed" }),
    ).toBeInTheDocument();
    const switches = screen.getAllByRole("switch");
    expect(switches).toHaveLength(5);
    for (const each of switches)
      expect(each).toHaveAttribute("aria-checked", "false");
    expect(screen.queryByText(/Offer my tasks/)).not.toBeInTheDocument();
    const name = /^Listed: Eliminate cursor desync/;
    fireEvent.click(screen.getByRole("switch", { name }));
    await waitFor(() =>
      expect(screen.getByRole("switch", { name })).toHaveAttribute(
        "aria-checked",
        "true",
      ),
    );
    expect(
      screen
        .getAllByRole("switch")
        .filter((each) => each.getAttribute("aria-checked") === "true"),
    ).toHaveLength(1);
    // Listing a task does not open its row.
    expect(
      screen.getByRole("button", { name: /cursor desync/, expanded: false }),
    ).toBeInTheDocument();
    const saved = Object.values<{
      tasks: Array<{ title: string; listed: boolean }>;
    }>(
      JSON.parse(localStorage.getItem("surrender_mock_state_v2")!).listings,
    )[0];
    expect(saved.tasks.filter((t) => t.listed).map((t) => t.title)).toEqual([
      expect.stringMatching(/cursor desync/),
    ]);
    expect(screen.queryByText(/buyer link/i)).not.toBeInTheDocument();
    expect(
      screen.queryByRole("tab", { name: /Requests/ }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("navigation", { name: "Listing types" }).textContent,
    ).toBe("Tasks5Projects5Bounties");

    const state = JSON.parse(localStorage.getItem("surrender_mock_state_v2")!);
    const { projects } = Object.values<Listing>(state.listings)[0];
    expect(projects.filter((r) => r.connected).map((r) => r.name)).toEqual([
      "personal-dev/raft-kv-engine",
      "personal-dev/stream-eval-harness",
    ]);
  });

  it("shows a pending org approval instead of connecting anything", async () => {
    await walkToRepos("clm_org_request");
    const listingId = Object.keys(
      JSON.parse(localStorage.getItem("surrender_mock_state_v2")!).listings,
    )[0];
    cleanup();
    renderAt(`/github/callback?setup_action=request&state=${listingId}`);
    expect(
      await screen.findByRole("heading", {
        name: /Waiting for an owner of that GitHub organization/,
      }),
    ).toBeInTheDocument();
    const state = JSON.parse(localStorage.getItem("surrender_mock_state_v2")!);
    expect(state.listings[listingId].github).toEqual([]);
  });

  it("connects repos one GitHub account at a time, and keeps the ones before", async () => {
    const backend = new MockBackend();
    const listing = await claimedListing(
      backend,
      "clm_two",
      undefined,
      TWO_ACCOUNTS,
    );
    await backend.completeTutorial();
    await backend.acceptPolicies(POLICIES);
    renderAt(`/onboarding/${listing.id}/repos`);

    const button = (name: string) => screen.findByRole("button", { name });
    await button("Choose repos on GitHub");
    expect(
      screen.queryByRole("button", { name: "Continue" }),
    ).not.toBeInTheDocument();
    fireEvent.click(await button("Choose repos on GitHub"));
    expect(await screen.findByLabelText("Account")).toHaveValue("example-org");
    fireEvent.click(screen.getByRole("checkbox", { name: "example-org/web" }));
    fireEvent.click(await button("Install"));
    expect(await screen.findAllByLabelText("Connected")).toHaveLength(1);

    // The other account, picked from GitHub's list
    fireEvent.click(await button("Add more repos on GitHub"));
    fireEvent.change(await screen.findByLabelText("Account"), {
      target: { value: "sam" },
    });
    fireEvent.click(await button("Install"));
    expect(await screen.findAllByLabelText("Connected")).toHaveLength(2);

    // The first account again, for the repo left out
    fireEvent.click(await button("Add more repos on GitHub"));
    fireEvent.click(
      await screen.findByRole("checkbox", { name: "example-org/web" }),
    );
    fireEvent.click(await button("Save"));
    expect(await screen.findAllByLabelText("Connected")).toHaveLength(3);

    // Nothing left to connect, and nothing to warn about
    expect(
      screen.queryByRole("button", { name: "Choose repos on GitHub" }),
    ).not.toBeInTheDocument();
    fireEvent.click(await button("Continue"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(async () =>
      expect((await backend.getListing(listing.id)).status).toBe("processing"),
    );
  });

  it("goes on to GitHub's install page when no other account has the app yet", async () => {
    const backend = new MockBackend();
    const listing = await claimedListing(
      backend,
      "clm_two",
      undefined,
      TWO_ACCOUNTS,
    );
    await backend.completeTutorial();
    await backend.acceptPolicies(POLICIES);
    await backend.completeGitHubInstall(
      install(listing.id, ["example-org/api"]),
    );
    const links = vi.spyOn(api, "getGitHubInstallUrl");
    // GitHub confirms who they are, and there is nothing to add
    vi.spyOn(api, "completeGitHubInstall").mockImplementation(() =>
      api.getListing(listing.id),
    );
    links.mockResolvedValueOnce({
      url: "/github/callback?code=demo&state=signed",
    });

    renderAt(`/onboarding/${listing.id}/repos`);
    fireEvent.click(
      await screen.findByRole("button", { name: "Add more repos on GitHub" }),
    );
    expect(await screen.findByLabelText("Account")).toBeInTheDocument();
    expect(links).toHaveBeenCalledTimes(2);
    vi.restoreAllMocks();
  });

  it("opens GitHub in a tab of its own, closes it, and updates the page left behind", async () => {
    const backend = new MockBackend();
    const listing = await claimedListing(
      backend,
      "clm_two",
      undefined,
      TWO_ACCOUNTS,
    );
    await backend.completeTutorial();
    await backend.acceptPolicies(POLICIES);
    const open = vi.spyOn(window, "open").mockReturnValue(window);
    const close = vi.spyOn(window, "close").mockImplementation(() => {});

    const page = renderAt(`/onboarding/${listing.id}/repos`);
    const choose = await within(page.container).findByRole("button", {
      name: "Choose repos on GitHub",
    });
    fireEvent.click(choose);
    // This page stays where it is, with its button ready for another go
    const path = `/github/start/${listing.id}?tab=new`;
    expect(open).toHaveBeenCalledWith(path, "_blank");
    expect(choose).toBeEnabled();

    // The new tab goes to GitHub, and closes once the repos are in
    const tab = renderAt(path);
    fireEvent.click(
      await within(tab.container).findByRole("button", { name: "Install" }),
    );
    await waitFor(() => expect(close).toHaveBeenCalledTimes(1));
    tab.unmount();

    expect(screen.queryAllByLabelText("Connected")).toHaveLength(0);
    fireEvent.focus(window);
    expect(await screen.findAllByLabelText("Connected")).toHaveLength(2);
    vi.restoreAllMocks();
  });

  it("never closes the seller's own tab when the new one was blocked", async () => {
    const backend = new MockBackend();
    const { listing } = await readyListing(backend, "clm_blocked");
    const close = vi.spyOn(window, "close").mockImplementation(() => {});
    renderAt(`/github/start/${listing.id}`);
    fireEvent.click(await screen.findByRole("button", { name: "Save" }));
    expect(
      await screen.findByRole("heading", { name: "Your listings" }),
    ).toBeInTheDocument();
    expect(close).not.toHaveBeenCalled();
    vi.restoreAllMocks();
  });

  it("reloads the Projects tab once on opening and once on each return", async () => {
    await readyListing(new MockBackend(), "clm_return");
    const loads = vi.spyOn(api, "getListing");
    renderAt("/projects");
    await waitFor(() => expect(loads).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(loads).toHaveBeenCalledTimes(1);
    fireEvent.focus(window);
    expect(loads).toHaveBeenCalledTimes(2);
    vi.restoreAllMocks();
  });
});
