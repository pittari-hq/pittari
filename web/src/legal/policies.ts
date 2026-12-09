export const POLICY_VERSIONS = {
  usageAgreement: "2026-01",
  privacyPolicy: "2026-01",
  sellerLicensing: "2026-01",
} as const;

export interface PolicyDocument {
  id: "usage" | "privacy" | "seller";
  title: string;
  version: string;
  summary: string;
  bullets: string[];
  fullText: string[];
}

export const POLICY_DOCUMENTS: PolicyDocument[] = [
  {
    id: "usage",
    title: "Pittari Usage & Platform Agreement",
    version: POLICY_VERSIONS.usageAgreement,
    summary:
      "Governs your use of the open-source Pittari CLI and Pittari marketplace platform, including repository review controls and account security.",
    bullets: [
      "You control which repositories and traces are submitted; Phase-1 uploads contain redacted traces only.",
      "Pittari transforms approved traces and commit histories into standalone RL evaluation and training tasks.",
      "You retain ownership of your original codebases; Pittari receives a revocable processing license until a task dataset is sold.",
    ],
    fullText: [
      "1. Scope of Service. Pittari provides open-source trace collection tooling and a managed processing and brokerage platform that converts approved developer-agent coding trajectories and git histories into structured, verifiable reinforcement learning (RL) tasks for AI research buyers.",
      "2. Two-Phase Approval. Initial CLI trace uploads include redacted transcripts and repository metadata only. Repository source code and commit histories are ingested only for repositories you explicitly approve via GitHub read-only grant or `pittari push-repos`.",
      "3. Account & Accurate Representation. You agree to submit only repositories and traces that you own or have clear legal authority to license (such as personal projects, sole-proprietor work, or permissively licensed repositories you authored). Pittari automatically flags likely organization or employer-owned repositories to help you exclude them.",
    ],
  },
  {
    id: "privacy",
    title: "Privacy & Zero-Unauthorized-Sharing Policy",
    version: POLICY_VERSIONS.privacyPolicy,
    summary:
      "Your data is never shared with third parties without your explicit permission. Buyer previews are always partial and deeply anonymized, and you can delete everything at any time.",
    bullets: [
      "Never shared without explicit permission — all listings stay strictly private until you toggle buyer visibility on.",
      "Prospective buyers only ever see partial, anonymized samples (never your raw repo, name, email, or GitHub handle).",
      "Two-stage scrubbing: local client-side redaction + server-side deep de-identification and identifier aliasing.",
      "One-click permanent deletion at any time immediately purges stored traces, repo bundles, and generated tasks.",
    ],
    fullText: [
      "1. No Unauthorized Third-Party Sharing. Pittari will never sell, share, expose, or grant third-party access to your raw traces, git bundles, or derived tasks without your explicit, recorded permission in your dashboard.",
      "2. Partial Anonymized Samples Only. When you choose to market or share your listing link with prospective buyers, buyers receive access exclusively to partial, de-identified task samples. All detected secrets, API keys, emails, local paths, git author metadata, and original repository identifiers are stripped and replaced with synthetic aliases.",
      "3. Right to Permanent Deletion. You may revoke access to any individual repository or permanently delete your entire listing and associated artifacts at any time from your dashboard. Upon deletion, Pittari immediately removes all raw bundles, git objects, and unpublished task artifacts from encrypted storage and invalidates all share links.",
    ],
  },
  {
    id: "seller",
    title: "Seller Licensing, Payouts & Commercial Shield Policy",
    version: POLICY_VERSIONS.sellerLicensing,
    summary:
      "80% of sale proceeds paid within 7 days. Pittari's 20% fee covers task engineering, anonymization, blinded buyer brokerage, payment handling, and commercial/legal intermediary cover.",
    bullets: [
      "80% Seller Payout / 20% Pittari Fee — paid within 7 calendar days of cleared buyer settlement.",
      "Blinded Representation: Pittari markets, evaluates, and negotiates under Pittari's entity without disclosing your personal identity to buyers.",
      "Commercial & Legal Intermediary Shield: Pittari acts as merchant of record, handles enterprise NDAs, standardized data licensing agreements, buyer compliance audits, and contractual liability caps.",
      "Zero work required from you after sharing traces and approving repos.",
    ],
    fullText: [
      "1. Revenue Share & 7-Day Payouts. Upon completion of a dataset sale that includes tasks derived from your listing, Pittari remits 80% of net sale proceeds to your designated payout account within 7 calendar days.",
      "2. What Pittari's 20% Fee Covers. Pittari's 20% commission funds end-to-end turnkey delivery: (a) automated and human-verified RL task extraction, rubric construction, and environment verification; (b) multi-pass secret scrubbing and de-identification; (c) outbound marketing, benchmark evaluation, and pricing negotiation with frontier AI lab buyers; (d) invoicing, payout disbursement, and tax reporting; and (e) blinded commercial intermediation.",
      "3. Blinded Brokerage & Commercial Risk Shield. Pittari enters into commercial licensing agreements directly with AI lab buyers as the merchant of record and licensing counterparty. Your personal name, email, and original repository identities are shielded from buyers throughout evaluation, negotiation, and licensing, insulating you from direct enterprise procurement exposure and buyer-side legal friction under Pittari's standardized commercial license framework.",
    ],
  },
];
