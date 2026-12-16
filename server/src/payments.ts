/**
 * Taking a buyer's payment with Stripe Checkout.
 *
 * Pittari never sees a card number: the buyer pays on Stripe's page, and Stripe calls back when
 * the money is in. That call is trusted only after its signature checks out against a secret
 * only Stripe and this server hold.
 */
import { createHmac, timingSafeEqual } from "node:crypto";
import { ApiError } from "./http.ts";

export interface Checkout {
  requestId: string;
  amountUsd: number;
  /** What the buyer's receipt names. */
  title: string;
  buyerEmail: string;
  /** Where Stripe sends the buyer afterwards, paid or not. */
  returnUrl: string;
}

/** A payment Stripe says is complete. */
export interface Paid {
  requestId: string;
  checkoutId: string;
  amountUsd: number;
}

export interface Payments {
  /** Starts a payment page and returns its address. */
  checkout(checkout: Checkout): Promise<{ id: string; url: string }>;
  /** Reads one call from Stripe. Null for a call about anything other than a finished payment. */
  read(body: string, signature: string | undefined, now: Date): Promise<Paid | null>;
}

/** Stripe's own allowance for clocks that disagree and calls that arrive late. */
const TOLERANCE_SECONDS = 5 * 60;

export interface StripeOptions {
  /** The secret key. Read when first needed. */
  key: () => Promise<string>;
  /** The signing secret of the webhook endpoint (`whsec_…`). */
  webhookSecret: () => Promise<string>;
  fetch?: typeof fetch;
}

/** True when `signature` is what Stripe would send for this body. */
export function signedByStripe(body: string, signature: string | undefined, secret: string, now: Date): boolean {
  const parts = (signature ?? "").split(",").map((part) => part.split("="));
  const time = Number(parts.find(([name]) => name === "t")?.[1]);
  if (!Number.isFinite(time) || Math.abs(now.getTime() / 1000 - time) > TOLERANCE_SECONDS) return false;
  const expected = createHmac("sha256", secret).update(`${time}.${body}`).digest();
  return parts
    .filter(([name]) => name === "v1")
    .some(([, value]) => {
      const sent = Buffer.from(value ?? "", "hex");
      return sent.length === expected.length && timingSafeEqual(sent, expected);
    });
}

export function stripe(options: StripeOptions): Payments {
  const call = options.fetch ?? fetch;
  return {
    async checkout({ requestId, amountUsd, title, buyerEmail, returnUrl }) {
      const form = new URLSearchParams({
        mode: "payment",
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": "usd",
        "line_items[0][price_data][unit_amount]": String(amountUsd * 100),
        "line_items[0][price_data][product_data][name]": title,
        customer_email: buyerEmail,
        client_reference_id: requestId,
        "metadata[requestId]": requestId,
        success_url: returnUrl,
        cancel_url: returnUrl,
      });
      const response = await call("https://api.stripe.com/v1/checkout/sessions", {
        method: "POST",
        headers: {
          authorization: `Bearer ${await options.key()}`,
          "content-type": "application/x-www-form-urlencoded",
        },
        body: form.toString(),
      });
      if (!response.ok) throw new Error(`Stripe refused the checkout (${response.status})`);
      const session = (await response.json()) as { id?: string; url?: string };
      if (!session.id || !session.url) throw new Error("Stripe returned no payment page");
      return { id: session.id, url: session.url };
    },

    async read(body, signature, now) {
      if (!signedByStripe(body, signature, await options.webhookSecret(), now)) {
        throw new ApiError(400, "Bad signature.");
      }
      const event = JSON.parse(body) as {
        type?: string;
        data?: { object?: { id?: string; payment_status?: string; amount_total?: number; metadata?: Record<string, string> } };
      };
      const session = event.data?.object;
      const requestId = session?.metadata?.requestId;
      // A bank transfer finishes later than the page does, and Stripe then says so in a second call.
      const finished = ["checkout.session.completed", "checkout.session.async_payment_succeeded"];
      if (!finished.includes(event.type ?? "") || session?.payment_status !== "paid") return null;
      if (!session.id || !requestId || !Number.isInteger(session.amount_total)) return null;
      return { requestId, checkoutId: session.id, amountUsd: session.amount_total! / 100 };
    },
  };
}
