// Draft copy written to match what the product does today. It has not been
// reviewed by a lawyer and should be before real sellers accept it.
//
// Still to decide, then add here (none of these can be written truthfully yet):
// - The terms of a sale arranged after a request: who contracts with the buyer, what is
//   handed over and how, and how a sale with several sellers is split (seller agreement 3 and 4).
// - What happens to a sale made before a payout method is on file (seller agreement 5).
// - When deleted task definitions, requests and accounts are erased, including from backups, and how
//   long account or payment records are kept (privacy 7).
// - The payout provider, what each provider receives, and a privacy contact address.
// Bump a version whenever its text changes: acceptance is recorded per version.
export const POLICY_VERSIONS = {
  usageAgreement: "2026-12-14",
  privacyPolicy: "2026-12-14",
  sellerLicensing: "2026-12-14",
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
      "1. What Pittari does. Pittari gives you a profile of task definitions. A task definition is a short summary of one piece of work you did with an AI coding agent. The command-line tool that writes them is open source. Pittari runs the service that keeps the task definitions you upload, shows them to anyone with their link, and passes on requests from people who want to buy the work a task definition describes.",
      "2. What the tool does. The command-line tool reads your AI agent sessions and analyzes them on your computer. If you pick a coding agent you've installed, that agent sends an outline of each session to its provider (such as Anthropic or OpenAI) to write the task definition's title, summary and acceptance criteria. It uses your own account with that provider, and that provider's terms apply. Pittari receives nothing during this step.",
      "3. What you upload. A task definition is uploaded only if you choose to upload it. When you upload one, only the fields listed here go to Pittari. Your code and the text of your sessions aren't included. A task definition holds a title and a short summary of what was attempted, up to 12 acceptance criteria, a category, up to 3 programming languages and whether the task was completed. It names the agent and model that did the work. If an agent helped write the summary, it names that agent too. It lists counts of lines added and removed, files touched, commits and prompts, the minutes the work took and its month. It gives scores for how the model did, counts of corrections, interruptions and missed bugs, and an estimated value range. It also holds the time it was made, the tool's version, and an ID and a fingerprint made from the session. Read each task definition before you upload it.",
      "4. Who can see a task definition. An uploaded task definition is kept unclaimed for 7 days, and anyone with its claim link can see it. To add it to your profile, open the claim link, sign in and choose Add to my profile. After that, anyone with its link or your profile's link can see it and the username on your account. Task definitions are marked Self-reported: their numbers come from your own session history, and Pittari hasn't checked them.",
      "5. What you may share. Upload task definitions only for work you own or have the right to share and sell. Don't upload task definitions about work that belongs to an employer or a client unless they have agreed in writing. You are responsible for what you upload.",
      "6. Your account. Keep your sign-in details to yourself. Pittari may suspend an account that breaks these terms.",
    ],
  },
  {
    id: "privacy",
    title: "Privacy policy",
    checkLabel: "I've read the",
    linkLabel: "privacy policy",
    version: POLICY_VERSIONS.privacyPolicy,
    fullText: [
      "1. What we collect. We collect your username and email, the task definitions you upload, and a record of which task definitions you submit to each bounty. We record which version of each agreement you accept and when. A task definition holds only the fields listed in section 3 of the terms of use. Your code and the text of your sessions aren't part of a task definition, and we don't collect them. If you send a request about a task definition, we collect the name, email address and message you enter. If you request a custom quote, we collect your full name and your answers about your dataset: its size, data types, industries and primary language, and whether you have permission to license it.",
      "2. How we use it. To show your task definitions on your profile and at their links, pass requests on to you, review bounty submissions, and arrange a sale when you agree to one. If you request a custom quote, our team reviews your request to prepare your quote and replies to the email address on your account.",
      "3. What other people see. Anyone with a claim link can see the unclaimed task definitions behind it. Once you add a task definition to your profile, anyone with its link can see it and the username on your account. Anyone with your profile's link can see your username and all your task definitions. We don't show your email address on either page. Deleting a task definition takes it down.",
      "4. Requests. Anyone who can see a task definition can request the work it describes. We show the task definition's owner the sender's name, email address and message. We don't show the sender the owner's email address. A request stays visible to the owner until they delete the task definition or their account.",
      "5. Your code and sessions. Pittari doesn't receive them. The command-line tool runs on your computer. If you pick a coding agent you've installed, that agent sends an outline of each session to its provider (such as Anthropic or OpenAI), on your own account with that provider, to write a task definition's title, summary and acceptance criteria. If you agree to sell the work a task definition describes, what you hand over is arranged separately. Nothing is transferred until you agree to it.",
      "6. Service providers. Pittari uses other companies for hosting, email and payments, and shares with them what they need to provide those services.",
      "7. Deleting. You can delete a task definition on its page, or your account in Settings, at any time. Deleting a task definition takes it off the site, along with its requests and its bounty submissions. Deleting your account takes down your profile and all your task definitions. A task definition nobody claims is kept for 7 days. Deleting a task definition doesn't undo a sale you already agreed to.",
    ],
  },
  {
    id: "seller",
    title: "Seller agreement",
    checkLabel: "I accept the",
    linkLabel: "seller agreement",
    version: POLICY_VERSIONS.sellerLicensing,
    fullText: [
      "1. Your rights. You keep every right you have in your work, your code and your sessions. A task definition gives nobody a license to the work it describes. You give Pittari non-exclusive permission to keep the task definitions you upload and show them to anyone with their link or your profile's link.",
      "2. Requests. Anyone who can see a task definition can ask you to sell the work it describes. A request isn't a sale and doesn't commit you to anything.",
      "3. Selling a task. A sale of the work a task definition describes is arranged separately. Nothing is transferred until you agree to it.",
      "4. Your share. You receive 80% of what a buyer pays for your tasks and Pittari keeps 20%. When a sale includes tasks from more than one seller, your 80% applies to the part of the price that Pittari attributes to your tasks.",
      "5. When you are paid. Pittari pays you within 7 days of each sale, to the payout method you provide.",
      "6. What the 20% covers. Finding buyers and negotiating with them, and handling payments.",
      "7. Estimates. A task's estimated value is a range of possible sale prices. A task may sell outside its range or never sell. The range isn't an offer or a guarantee.",
      "8. Taxes. You are responsible for any tax due on what Pittari pays you.",
    ],
  },
];
