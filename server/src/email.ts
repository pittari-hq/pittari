/**
 * Every email Pittari sends, and the one way they leave: Resend's API.
 *
 * An email is a few short lines and at most one button. The words are all in this file, so they
 * can be read and changed in one place. Nothing here is logged: not an address, not a line.
 */

export interface Email {
  to: string;
  subject: string;
  text: string;
  html: string;
}

export interface Mailer {
  send(email: Email): Promise<void>;
}

/** What an email says, before it is laid out. `code` is a command to copy. */
export interface Letter {
  subject: string;
  lines: string[];
  list?: string[];
  code?: string;
  after?: string[];
  action?: { label: string; url: string };
}

export const usd = (amount: number) => `$${amount.toLocaleString("en-US")}`;

const escape = (text: string) =>
  text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

/** Lays a letter out twice: as plain text, and as the same thing with a button. */
export function compose(to: string, letter: Letter): Email {
  const { subject, lines, list = [], code, after = [], action } = letter;
  const text = [
    ...lines,
    ...list.map((item) => `- ${item}`),
    ...(code ? [`    ${code}`] : []),
    ...after,
    ...(action ? [`${action.label}: ${action.url}`] : []),
    "Pittari",
  ].join("\n\n");
  const p = (line: string) => `<p style="margin:0 0 14px">${escape(line)}</p>`;
  const html = [
    '<div style="font:15px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:#111;max-width:520px">',
    ...lines.map(p),
    list.length ? `<ul style="margin:0 0 14px;padding-left:20px">${list.map((i) => `<li>${escape(i)}</li>`).join("")}</ul>` : "",
    code
      ? `<pre style="margin:0 0 14px;padding:10px 12px;background:#f4f4f5;border-radius:6px;font:13px ui-monospace,Menlo,monospace">${escape(code)}</pre>`
      : "",
    ...after.map(p),
    action
      ? `<p style="margin:20px 0"><a href="${escape(action.url)}" style="background:#111;color:#fff;padding:10px 16px;border-radius:6px;text-decoration:none">${escape(action.label)}</a></p>`
      : "",
    '<p style="margin:24px 0 0;color:#666">Pittari</p>',
    "</div>",
  ].join("");
  return { to, subject, text, html };
}

/** The letters. Each takes only what it shows. */
export const letters = {
  confirmEmail: (url: string): Letter => ({
    subject: "Confirm your email",
    lines: ["Confirm this address to get buyer requests by email."],
    action: { label: "Confirm email", url },
  }),

  confirmRequest: (r: { title: string; offerUsd: number; url: string }): Letter => ({
    subject: "Confirm your request",
    lines: [`You offered ${usd(r.offerUsd)} for "${r.title}".`, "Confirm it and the seller gets your request."],
    action: { label: "Confirm request", url: r.url },
  }),

  newRequest: (r: {
    title: string;
    offerUsd: number;
    buyer: string;
    criteria: string[];
    requestId: string;
    url: string;
  }): Letter => ({
    subject: `New request: ${usd(r.offerUsd)} for "${r.title}"`,
    lines: [`${r.buyer} offers ${usd(r.offerUsd)} for "${r.title}". They need:`],
    list: r.criteria,
    code: `pittari check ${r.requestId}`,
    after: [
      "Run that to check the task on your machine. You can update your project to meet their criteria.",
      "Your sessions and code stay private. We share them with this buyer only if you accept their offer and they pay.",
    ],
    action: { label: "Open request", url: r.url },
  }),

  accepted: (r: { title: string; offerUsd: number; seller: string; url: string }): Letter => ({
    subject: `${r.seller} accepted your request`,
    lines: [`${r.seller} accepted ${usd(r.offerUsd)} for "${r.title}".`, "Review the result for each criterion before you pay."],
    action: { label: `Pay ${usd(r.offerUsd)}`, url: r.url },
  }),

  declined: (r: { title: string }): Letter => ({
    subject: "Your request was declined",
    lines: [`The seller declined your request for "${r.title}". You were not charged.`],
  }),

  paidBuyer: (r: { title: string; offerUsd: number; url: string }): Letter => ({
    subject: "Payment received",
    lines: [`You paid ${usd(r.offerUsd)} for "${r.title}".`, "Pittari's team reviews the sessions and code, then sends them to you."],
    action: { label: "Open request", url: r.url },
  }),

  paidSeller: (r: { title: string; offerUsd: number; buyer: string; url: string }): Letter => ({
    subject: `${r.buyer} paid ${usd(r.offerUsd)}`,
    lines: [`${r.buyer} paid ${usd(r.offerUsd)} for "${r.title}".`, "Your payout is that amount minus Stripe's fees. Pittari will write to you to arrange it."],
    action: { label: "Open request", url: r.url },
  }),

  paidTeam: (r: { title: string; offerUsd: number; requestId: string; url: string }): Letter => ({
    subject: `Paid: ${usd(r.offerUsd)} for "${r.title}"`,
    lines: [
      `Request ${r.requestId} is paid. Review and redact the upload before sending it to the buyer.`,
      "Then pay the seller the buyer's payment minus Stripe's fees.",
    ],
    action: { label: "Open admin", url: r.url },
  }),

  paidOut: (r: { title: string; offerUsd: number }): Letter => ({
    subject: `Payout sent for "${r.title}"`,
    lines: [`Pittari sent your payout for "${r.title}", minus Stripe's fees.`],
  }),

  deletionTeam: (r: { userId: string; url: string }): Letter => ({
    subject: "Data deletion request",
    lines: [`Delete the sessions and code uploaded by account ${r.userId} within 30 days of the request.`],
    action: { label: "Open admin", url: r.url },
  }),

  deletionDone: (): Letter => ({
    subject: "Your uploaded sessions and code were deleted",
    lines: ["Pittari deleted the sessions and code you uploaded.", "Your account and task scorecards are still there."],
  }),
};

export interface ResendOptions {
  /** Read when the first email is sent, so starting up needs no secret. */
  key: () => Promise<string>;
  /** For example `Pittari <requests@pittari.com>`. The domain has to be verified with Resend. */
  from: string;
  replyTo?: string;
  fetch?: typeof fetch;
}

/** Sends through Resend. A refusal says only its status, never who the email was for. */
export function resend(options: ResendOptions): Mailer {
  const call = options.fetch ?? fetch;
  return {
    async send({ to, subject, text, html }) {
      const response = await call("https://api.resend.com/emails", {
        method: "POST",
        headers: { authorization: `Bearer ${await options.key()}`, "content-type": "application/json" },
        body: JSON.stringify({
          from: options.from,
          to: [to],
          subject,
          text,
          html,
          ...(options.replyTo ? { reply_to: options.replyTo } : {}),
        }),
      });
      if (!response.ok) throw new Error(`Resend refused the email (${response.status})`);
    },
  };
}

/** For a server with no email set up: nothing is sent, and whoever asked is told so. */
export const noMailer: Mailer = {
  async send() {
    throw new Error("Email is not set up");
  },
};
