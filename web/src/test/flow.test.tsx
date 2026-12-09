import { beforeEach, describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { MockBackend, computeValuation } from "../api/mockBackend";
import { POLICY_VERSIONS } from "../legal/policies";
import { AppRoutes } from "../App";

describe("Pittari end-to-end mock backend & privacy guarantees", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("enforces policies, 80/20 valuation, private-by-default sharing, blinded buyer view, and hard deletion", async () => {
    const backend = new MockBackend();

    // 1. Claim listing & register
    const unclaimed = await backend.getClaimListing("clm_test_1");
    expect(unclaimed.status).toBe("unclaimed");
    expect(unclaimed.allowBuyerLink).toBe(false);

    const user = await backend.register({
      name: "Jordan Kim",
      email: "jordan@example.com",
      password: "password123",
    });
    expect(user.email).toBe("jordan@example.com");

    const claimed = await backend.attachClaimToCurrentUser("clm_test_1");
    expect(claimed.status).toBe("pending_policies");

    // 2. Policies gate prevents repo grant before acceptance
    await expect(
      backend.grantRepoAccess(claimed.id, claimed.repos[0].repoFingerprint, "github_oauth"),
    ).rejects.toThrow(/Policies must be accepted/);

    const afterPolicies = await backend.acceptPolicies(claimed.id, {
      usageAgreementVersion: POLICY_VERSIONS.usageAgreement,
      privacyPolicyVersion: POLICY_VERSIONS.privacyPolicy,
      sellerLicensingVersion: POLICY_VERSIONS.sellerLicensing,
      ownershipAttestation: true,
    });
    expect(afterPolicies.status).toBe("pending_tutorial");

    // 3. Complete tutorial
    const afterTutorial = await backend.completeTutorial(claimed.id);
    expect(afterTutorial.status).toBe("pending_repos");

    // 4. Grant repo access via both GitHub OAuth and CLI git bundle
    const r0 = afterTutorial.repos[0];
    const r1 = afterTutorial.repos[1];
    await backend.grantRepoAccess(claimed.id, r0.repoFingerprint, "github_oauth");
    const awaiting = await backend.grantRepoAccess(claimed.id, r1.repoFingerprint, "cli_bundle");
    expect(awaiting.repos.find((r) => r.repoFingerprint === r1.repoFingerprint)?.accessStatus).toBe(
      "approved_awaiting_push",
    );
    const afterPush = await backend.completeCliRepoPush(claimed.id, r1.repoFingerprint);
    expect(afterPush.repos.find((r) => r.repoFingerprint === r1.repoFingerprint)?.accessStatus).toBe(
      "connected",
    );

    // 5. Start processing & verify 80/20 rough valuation
    const processing = await backend.startProcessing(claimed.id);
    expect(processing.status).toBe("processing");
    expect(processing.valuation.sellerSharePct).toBe(80);
    expect(processing.valuation.pittariFeePct).toBe(20);
    expect(processing.valuation.sellerNetMinUsd).toBe(
      Math.round(processing.valuation.grossMinUsd * 0.8),
    );

    // 6. Complete processing -> tasks & partial anonymized buyer samples created
    const ready = await backend.simulateProcessingComplete(claimed.id);
    expect(ready.status).toBe("ready");
    expect(ready.tasks.length).toBeGreaterThanOrEqual(3);
    expect(ready.buyerSamples.length).toBeGreaterThanOrEqual(2);

    // 7. Private by default: public buyer link returns null until explicitly enabled
    expect(await backend.getPublicBuyerListing(ready.buyerSlug)).toBeNull();

    // 8. Enable buyer sharing -> blinded listing exposes zero seller email/name
    await backend.setBuyerLinkPermission(ready.id, true);
    const pub = await backend.getPublicBuyerListing(ready.buyerSlug);
    expect(pub).not.toBeNull();
    expect(JSON.stringify(pub)).not.toContain("jordan@example.com");
    expect(JSON.stringify(pub)).not.toContain("Jordan Kim");

    // 9. Buyer submits inquiry -> visible in seller listing
    await backend.submitBuyerInquiry(ready.buyerSlug, {
      organization: "Frontier Lab X",
      contactEmail: "buyer@labx.ai",
      offerNote: "Interested in full Rust+Python RL set",
    });
    const refreshed = await backend.getListing(ready.id);
    expect(refreshed.inquiries).toHaveLength(1);

    // 10. Permanent deletion purges listing and disables buyer link immediately
    const receipt = await backend.deleteListingPermanently(ready.id);
    expect(receipt.receiptId).toMatch(/^del_/);
    expect(await backend.getPublicBuyerListing(ready.buyerSlug)).toBeNull();
    await expect(backend.getListing(ready.id)).rejects.toThrow();
  });

  it("hydrates CLI #bundle hash payload into a claimable listing", async () => {
    const backend = new MockBackend();
    const payload = {
      listingId: "lst_cli999",
      sessionCount: 12,
      turnCount: 84,
      stepCount: 620,
      toolRunCount: 41,
      agents: ["claude-code", "antigravity"],
      agentCounts: { "claude-code": 8, antigravity: 4 },
      redaction: { secrets_redacted: 7, emails_redacted: 4, paths_scrubbed: 55 },
      repos: [
        {
          repoFingerprint: "deadbeef12345678",
          displayName: "my-custom-compiler",
          primaryLanguage: "Rust",
          totalCommits: 42,
          sessionCount: 12,
          turnCount: 84,
          correctionTurnCount: 14,
          verifiedTestSessions: 9,
          agentsUsed: ["claude-code"],
          workRepoWarning: false,
          workRepoReason: null,
          estimatedValueMinUsd: 600,
          estimatedValueMaxUsd: 1400,
        },
      ],
    };
    const encoded = btoa(JSON.stringify(payload))
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");

    const hydrated = await backend.getClaimListing("clm_from_cli", encoded);
    expect(hydrated.id).toBe("lst_cli999");
    expect(hydrated.sessionCount).toBe(12);
    expect(hydrated.repos[0].displayName).toBe("my-custom-compiler");
    expect(hydrated.redaction.secretsRedacted).toBe(7);
  });
});

describe("Pittari UI rendering", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("recalculates live valuation strictly as repos are connected or revoked", async () => {
    const backend = new MockBackend();
    const l = await backend.getClaimListing("clm_val_test");
    const zero = computeValuation(l.repos, l.sessionCount, { connectedOnly: true });
    expect(zero.sellerNetMinUsd).toBe(0);
    expect(zero.sellerNetMaxUsd).toBe(0);

    l.repos[0].accessStatus = "connected";
    const one = computeValuation(l.repos, l.sessionCount, { connectedOnly: true });
    expect(one.sellerNetMinUsd).toBeGreaterThan(0);

    l.repos[1].accessStatus = "connected";
    const two = computeValuation(l.repos, l.sessionCount, { connectedOnly: true });
    expect(two.sellerNetMinUsd).toBeGreaterThan(one.sellerNetMinUsd);
  });

  it("renders the landing page with CLI install command and demo CTA", async () => {
    render(
      <MemoryRouter initialEntries={["/"]}>
        <AppRoutes />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByText(/pipx install pittari && pittari upload/i)).toBeInTheDocument();
      expect(screen.getByText(/Try Interactive Listing Flow/i)).toBeInTheDocument();
    });
  });

  it("renders the claim page with trace summary and account creation form", async () => {
    render(
      <MemoryRouter initialEntries={["/claim/demo"]}>
        <AppRoutes />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByText(/Claim your uploaded coding traces/i)).toBeInTheDocument();
      expect(screen.getByText(/Create Account & View Listing/i)).toBeInTheDocument();
    });
  });
});
