// Draft copy written to match what the product does today. It has not been
// reviewed by a lawyer and should be before real sellers accept it.
//
// Still to decide, then add here (none of these can be written truthfully yet):
// - How a sale that includes several sellers' tasks is split (seller agreement 4).
// - What happens to a sale made before a payout method is on file (seller agreement 5).
// - How long a buyer's license lasts, and whether a buyer may share a task or keep a preview.
// - When deleted projects, accounts, repo copies and tasks are erased, including from backups,
//   and how long unclaimed uploads and account or payment records are kept (privacy 7).
// - What happens to repo copies and tasks when GitHub access is removed (terms 3).
// - The payout provider, what each provider receives, and a privacy contact address.
// Bump a version whenever its text changes: acceptance is recorded per version.
export const POLICY_VERSIONS = {
  usageAgreement: "2026-12-10",
  privacyPolicy: "2026-12-10",
  sellerLicensing: "2026-12-10",
} as const;

export interface PolicyDocument {
  id: "usage" | "privacy" | "seller";
  /** Shown as the heading when the document is opened. */
  title: string;
  /** The checkbox reads "{checkLabel} {linkLabel}", for example "I accept the terms of use". */
  checkLabel: string;
  linkLabel: string;
  version: string;
  fullText: string[];
}

export const POLICY_DOCUMENTS: PolicyDocument[] = [
  {
    id: "usage",
    title: "Terms of use",
    checkLabel: "I accept the",
    linkLabel: "terms of use",
    version: POLICY_VERSIONS.usageAgreement,
    fullText: [
      "1. What Surrender AI does. Surrender AI turns AI coding sessions, and the repos they ran in, into tasks that AI labs license to train and test their models. The command-line tool that collects your sessions is open source. Surrender AI runs the service that builds, lists and sells the tasks.",
      "2. What you upload. The command-line tool uploads your sessions: your prompts, the AI's replies, the commands it ran and their output, and any file contents that appear in them. Before upload, and on your computer, it removes the secrets it recognises: API keys, tokens, private keys and passwords in known formats. Secrets it misses reach Surrender AI, along with any names, email addresses and file paths in your sessions. Surrender AI redacts on its servers before a buyer sees anything.",
      "3. Repos. The command-line tool uploads session logs, including Aider chat logs stored in a repo. Logs can contain code. To identify a local repo, the tool reads only its top folder path and remote URL. For repos you pick on GitHub, the read-only Surrender AI app copies code and full commit history, including all branches, tags and pull request commits. It also reads pull requests, reviews, comments and issues. It skips GitHub Discussions and wikis. You can change your picks or remove the app on GitHub at any time.",
      "4. What you may share. Share only sessions and repos that you own or have the right to license. That includes what other people added to a repo: their commits, pull requests, reviews, comments and issues. Don't share work that belongs to an employer or a client unless they have agreed in writing. You are responsible for what you share.",
      "5. Your account. Keep your sign-in details to yourself. Surrender AI may suspend an account that breaks these terms.",
    ],
  },
  {
    id: "privacy",
    title: "Privacy policy",
    checkLabel: "I've read the",
    linkLabel: "privacy policy",
    version: POLICY_VERSIONS.privacyPolicy,
    fullText: [
      "1. What we collect. We collect your account email, the sessions you upload, each session's folder path and repo remote URL, and records of what you do in Surrender AI, such as when you accept these agreements. From repos you pick, we copy code and full commit history across all branches, tags and pull requests. This includes code later deleted and commit authors' names and emails. We read pull requests, reviews, issues and comments on lines, in conversations and on commits. We collect the GitHub usernames of the people who wrote them, including other contributors. We skip GitHub Discussions and wikis. If you request a custom quote, we collect your full name and your answers about your dataset: its size, data types, industries and primary language, and whether you have permission to license it.",
      "2. How we use it. To build tasks from your sessions and repos, estimate what they may earn, show you your listing, sell your tasks when you allow it, and pay you. If you request a custom quote, our team reviews your request to prepare your quote and replies to the email address on your account.",
      '3. What buyers see. Buyers see nothing of a task until you list it. Each task has its own "Listed" switch in the "Tasks" tab on "Your listings". While a task is listed, Surrender AI may show buyers its redacted sample, and a buyer who licenses it receives the redacted task. Buyers never receive your raw uploads. Turning the switch off stops new previews and licenses for that task. Buyers keep licenses they already hold.',
      '4. Redaction. Before a buyer sees a sample or a task, Surrender AI replaces the secrets, email addresses, names, GitHub usernames, file paths and repo names it detects with placeholders. Buyers can see code from your sessions and selected repos, plus text you or others wrote in sessions, commits, pull requests, reviews, comments and issues. Redaction can miss secrets and identifying details. Before you list a task, expand its row in the "Tasks" tab on "Your listings" and open "Buyer sample" if it has one. A buyer who licenses a task receives the full redacted task, including material outside the sample.',
      "5. No contact with buyers. Surrender AI never puts buyers and sellers in contact, and does not give buyers your name, email address or GitHub username.",
      "6. Service providers. Surrender AI uses other companies for hosting, email and payments, and shares with them what they need to provide those services.",
      "7. Deleting. You can delete a project or your account at any time in Settings. Deleting a project takes its tasks off sale and deletes those tasks, its uploaded sessions, its bounty submissions, and everything Surrender AI copied from its repo. Deleting your account also deletes all its projects, listings, and associated data. Buyers keep their licenses.",
    ],
  },
  {
    id: "seller",
    title: "Seller agreement",
    checkLabel: "I accept the",
    linkLabel: "seller agreement",
    version: POLICY_VERSIONS.sellerLicensing,
    fullText: [
      "1. Your rights. You keep any rights you already have in your sessions and repos. You give Surrender AI non-exclusive permission to process them and build tasks from them. While a task is listed, Surrender AI may show buyers its redacted sample and license the redacted task to AI labs to train and test models.",
      '2. Listing a task. Surrender AI can offer a task to buyers only while its "Listed" switch is on. You can turn the switch off at any time. Turning it off does not change existing licenses.',
      "3. Buyers sign with Surrender AI. Surrender AI is the party that licenses tasks to each buyer. You are not a party to that license, and Surrender AI does not tell buyers who you are.",
      "4. Your share. You receive 80% of what a buyer pays for your tasks and Surrender AI keeps 20%. When a sale includes tasks from more than one seller, your 80% applies to the part of the price that Surrender AI attributes to your tasks.",
      "5. When you are paid. Surrender AI pays you within 7 days of each sale, to the payout method you provide.",
      "6. What the 20% covers. Building and testing tasks, redaction, finding buyers and negotiating with them, handling payments, and being the party that contracts with buyers.",
      "7. Estimates. Task estimates show a range of possible sale prices. Listing estimates and quotes show a range of possible earnings, after Surrender AI's 20% fee. A task may sell outside its range or never sell. These ranges aren't offers or guarantees.",
      "8. Taxes. You are responsible for any tax due on what Surrender AI pays you.",
    ],
  },
];
