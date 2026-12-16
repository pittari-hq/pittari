// Draft copy written to match what the product does today. It has not been
// reviewed by a lawyer and should be before real sellers accept it.
//
// Still to decide, then add here (none of these can be written truthfully yet):
// - The terms of a sale: who contracts with the buyer, and what license the buyer gets to the
//   sessions and code they receive (seller agreement 3).
// - How a seller tells Pittari where to pay them, and what happens to a sale made before they
//   have (seller agreement 5).
// - When deleted task scorecards, requests and accounts are erased from backups, and how long
//   records of a sale are kept (privacy 7).
// - Whether Pittari takes a fee of its own. Today it takes none (seller agreement 4).
// - A privacy contact address.
// Bump a version whenever its text changes: acceptance is recorded per version.
export const POLICY_VERSIONS = {
  usageAgreement: "2026-12-16",
  privacyPolicy: "2026-12-16",
  sellerLicensing: "2026-12-16",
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
      "1. What Pittari does. Pittari gives you a profile of task scorecards. A task scorecard is a short summary of one piece of work you did with an AI coding agent. The command-line tool that writes them is open source. Pittari runs the service that keeps the task scorecards you upload, shows them to anyone with their link, and passes on requests from people who want to buy the work a task scorecard describes. If you choose to upload a task's sessions and code, Pittari checks them against its task scorecard.",
      "2. What the tool does. The command-line tool reads your AI agent sessions and analyzes them on your computer. If you pick a coding agent you've installed, that agent sends an outline of each session to its provider (such as Anthropic or OpenAI) to write the task scorecard's title, summary and acceptance criteria. It uses your own account with that provider, and that provider's terms apply. Pittari receives nothing during this step.",
      "3. What you upload. A task scorecard is uploaded only if you choose to upload it. When you upload one, only the fields listed here go to Pittari. Your code and the text of your sessions aren't included. A task scorecard holds a title and a short summary of what was attempted, up to 12 acceptance criteria, a category, up to 3 programming languages and whether the task was completed. It names the agent and model that did the work. If an agent helped write the summary, it names that agent too. It lists counts of lines added and removed, files touched, commits and prompts, the minutes the work took and its month. It gives scores for how the model did, counts of corrections, interruptions and missed bugs, and an estimated value range. It also holds the time it was made, the tool's version, and an ID and a fingerprint made from the session. Read each task scorecard before you upload it.",
      "4. Uploading sessions and code. Uploading sessions and code is optional. Running pittari upload sends Pittari the sessions you pick and the code they changed. Pittari scores the task again and, for a buyer's request, checks whether it meets the buyer's criteria. Before you upload for a request, you can run pittari check to check the task on your computer, and you can change your project to meet the criteria. A buyer gets your sessions and code only if you accept that buyer's offer and they pay.",
      "5. Who can see a task scorecard. An uploaded task scorecard is kept unclaimed for 7 days, and anyone with its claim link can see it. To add it to your profile, open the claim link, sign in and choose Add to my profile. After that, anyone with its link or your profile's link can see it and the username on your account. A task scorecard is marked Self-reported while its numbers come only from your own session history. It's marked Verified once Pittari has checked an upload of its sessions and code, and it then shows the numbers from that check.",
      "6. What you may share. Upload task scorecards, sessions and code only for work you own or have the right to share and sell. Don't upload work that belongs to an employer or a client unless they have agreed in writing. You are responsible for what you upload.",
      "7. Your account. Keep your sign-in details to yourself. Pittari may suspend an account that breaks these terms.",
    ],
  },
  {
    id: "privacy",
    title: "Privacy policy",
    checkLabel: "I've read the",
    linkLabel: "privacy policy",
    version: POLICY_VERSIONS.privacyPolicy,
    fullText: [
      "1. What we collect. We collect your username and email, the task scorecards you upload, and a record of which task scorecards you submit to each bounty. We record which version of each agreement you accept and when. A task scorecard holds only the fields listed in section 3 of the terms of use. Your code and the text of your sessions aren't part of a task scorecard. We collect them only if you run pittari upload, and then only the sessions you pick and the code they changed. If you send a request about a task scorecard, we collect the name, email address, criteria, offer and message you enter. If you pay for a request, Stripe collects your payment details. We receive the amount and whether it was paid, and never your card number. If you request a custom quote, we collect your full name and your answers about your dataset: its size, data types, industries and primary language, and whether you have permission to license it.",
      "2. How we use it. We show your task scorecards on your profile and at their links. We pass confirmed requests on to you and review bounty submissions. We check uploaded sessions and code against their task scorecard and a buyer's criteria. We complete a sale only after you accept the offer and the buyer pays. If you request a custom quote, our team reviews your request to prepare your quote and replies to the email address on your account.",
      "3. What other people see. Anyone with a claim link can see the unclaimed task scorecards behind it. Once you add a task scorecard to your profile, anyone with its link can see it and the username on your account. Anyone with your profile's link can see your username and all your task scorecards. We don't show your email address on either page. Deleting a task scorecard takes it down.",
      "4. Requests. Anyone who can see a task scorecard can request the work it describes. A request reaches the owner once its sender confirms it from their email. We show the owner the sender's name, email address, criteria, offer and message. We don't show the sender the owner's email address. The sender sees whether the task meets each of their criteria only after the owner accepts the offer. A request stays visible to the owner until they delete the task scorecard or their account.",
      "5. Your code and sessions. The command-line tool runs on your computer. If you pick a coding agent you've installed, that agent sends an outline of each session to its provider (such as Anthropic or OpenAI), on your own account with that provider, to write a task scorecard's title, summary and acceptance criteria. Pittari receives your sessions and code only if you choose to upload them. Uploading doesn't give any buyer access to them. To check an upload, our checking service reads it and sends an outline of the session and the code's changes to Anthropic. A buyer gets your sessions and code only if you accept that buyer's offer and they pay. Before we send them, we review the upload and remove the secrets and personal details we find.",
      "6. Service providers. Pittari uses Amazon Web Services for hosting, Resend for email, Stripe for payments and Anthropic to check uploads, and shares with them what they need to provide those services.",
      "7. Deleting. You can delete a task scorecard on its page, or your account in Settings. If a buyer has paid for a task and you haven't been paid for it yet, you can't delete that task scorecard or your account. Deleting a task scorecard takes it off the site, along with its unpaid requests and its bounty submissions. Deleting your account takes down your profile and deletes your task scorecards and the sessions and code you uploaded. To delete only your uploaded sessions and code, choose Request data deletion in Settings. We delete them within 30 days of your request, and remove the Verified marks from the task scorecards they were for. A task scorecard nobody claims is kept for 7 days. We keep a record of each completed sale, and we can't take back sessions and code a buyer has already received.",
    ],
  },
  {
    id: "seller",
    title: "Seller agreement",
    checkLabel: "I accept the",
    linkLabel: "seller agreement",
    version: POLICY_VERSIONS.sellerLicensing,
    fullText: [
      "1. Your rights. You keep every right you have in your work, your code and your sessions. A task scorecard gives nobody a license to the work it describes. You give Pittari non-exclusive permission to keep the task scorecards you upload and show them to anyone with their link or your profile's link.",
      "2. Requests. Anyone who can see a task scorecard can ask to buy the work it describes. A request lists what the buyer needs and the price they offer. A request isn't a sale and doesn't commit you to anything.",
      "3. Selling a task. You can check the task against the buyer's criteria on your computer, and you can change your project to meet them. To answer a request, you upload the task's sessions and code. Pittari scores the task again and checks the buyer's criteria. You then accept or decline the offer. Accepting gives Pittari permission to share that upload with that buyer only, and only after they pay. Once you accept, the buyer can see which criteria the task met. After the buyer pays, Pittari's team reviews the upload, removes the secrets and personal details it finds, and sends it to the buyer.",
      "4. Your share. If the buyer pays, you get what they paid minus Stripe's fees for processing the payment, sending your payout and converting currency if needed. Pittari takes no fee of its own. If that changes, you'll be asked to accept a new version of this agreement first.",
      "5. When Pittari sends your payout. Within 7 days of the buyer's payment, Pittari sends your payout through Stripe Global Payouts to the account you give us. Payouts are available only in countries where Stripe Global Payouts is supported.",
      "6. Estimates. A task's estimated value is a range of possible sale prices. A task may sell outside its range or never sell. The range isn't an offer or a guarantee.",
      "7. Taxes. You are responsible for any tax due on what Pittari pays you.",
    ],
  },
];
