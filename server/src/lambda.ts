/** The entry point in AWS: API Gateway calls `handler` for every request. `template.yaml` sets it up. */
import { InvokeCommand, LambdaClient } from "@aws-sdk/client-lambda";
import { GetParameterCommand, SSMClient } from "@aws-sdk/client-ssm";
import { accountStorage } from "./accountStorage.ts";
import { createApp } from "./app.ts";
import { cardStorage } from "./cardStorage.ts";
import { noMailer, resend } from "./email.ts";
import { createGoogle } from "./google.ts";
import type { Log } from "./http.ts";
import { stripe } from "./payments.ts";
import { requestStorage } from "./requestStorage.ts";
import { awsStorage } from "./storage.ts";
import type { VerifyReport } from "./verification.ts";

/** The parts of an API Gateway HTTP API event (payload format 2.0) that are used here. */
export interface HttpEvent {
  rawPath: string;
  headers: Record<string, string | undefined>;
  body?: string;
  isBase64Encoded?: boolean;
  requestContext: { http: { method: string; sourceIp: string } };
}

/**
 * What the verifier sends when it is done. It calls this function directly, which only its own
 * role is allowed to do, so nothing from the internet can look like one of these.
 */
export interface VerifierEvent {
  verifierReport: VerifyReport;
}

function setting(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is not set`);
  return value;
}

/** Secrets are kept encrypted in Parameter Store and each is read the first time someone needs it. */
const secrets = new Map<string, Promise<string>>();
function secret(parameter: string): Promise<string> {
  let value = secrets.get(parameter);
  if (!value) {
    value = new SSMClient()
      .send(new GetParameterCommand({ Name: parameter, WithDecryption: true }))
      .then(({ Parameter }) => Parameter!.Value!);
    secrets.set(parameter, value);
    // A failed read is tried again next time instead of being remembered.
    value.catch(() => secrets.delete(parameter));
  }
  return value;
}

const webUrl = setting("WEB_URL").replace(/\/+$/, "");
const table = setting("TABLE");
const log: Log = (line) => console.log(JSON.stringify(line));
const {
  GOOGLE_CLIENT_ID: googleClientId,
  RESEND_KEY_PARAMETER: resendKey,
  EMAIL_FROM: emailFrom,
  STRIPE_KEY_PARAMETER: stripeKey,
  STRIPE_WEBHOOK_PARAMETER: stripeWebhook,
  VERIFIER_FUNCTION: verifier,
} = process.env;

const lambda = new LambdaClient();

const app = createApp({
  accounts: accountStorage({ table }),
  cards: cardStorage({ table }),
  requests: requestStorage({ table }),
  uploads: awsStorage({
    bucket: setting("BUCKET"),
    table,
    dailyBytesPerNetwork: Number(setting("DAILY_BYTES_PER_NETWORK")),
    dailyBytesTotal: Number(setting("DAILY_BYTES_TOTAL")),
  }),
  google: googleClientId
    ? createGoogle({
        clientId: googleClientId,
        clientSecret: () => secret(setting("GOOGLE_SECRET_PARAMETER")),
        redirectUri: `${webUrl}/auth/google/callback`,
      })
    : null,
  mailer:
    resendKey && emailFrom
      ? resend({ key: () => secret(resendKey), from: emailFrom, replyTo: process.env.TEAM_EMAIL || undefined })
      : noMailer,
  payments:
    stripeKey && stripeWebhook
      ? stripe({ key: () => secret(stripeKey), webhookSecret: () => secret(stripeWebhook) })
      : null,
  webUrl,
  maxUploadBytes: Number(setting("MAX_UPLOAD_BYTES")),
  teamEmail: process.env.TEAM_EMAIL || undefined,
  admins: (process.env.ADMIN_EMAILS ?? "")
    .split(",")
    .map((email) => email.trim().toLowerCase())
    .filter(Boolean),
  async runVerifier(job) {
    if (!verifier) throw new Error("VERIFIER_FUNCTION is not set");
    // "Event" returns as soon as AWS has the job. The check itself takes minutes.
    await lambda.send(
      new InvokeCommand({ FunctionName: verifier, InvocationType: "Event", Payload: Buffer.from(JSON.stringify(job)) }),
    );
  },
  log,
});

export async function handler(event: HttpEvent | VerifierEvent) {
  if ("verifierReport" in event) {
    await app.verified(event.verifierReport);
    return { ok: true };
  }
  const { method, sourceIp } = event.requestContext.http;
  const { status, body } = await app.handle({
    method,
    path: event.rawPath,
    authorization: event.headers.authorization,
    signature: event.headers["stripe-signature"],
    body: event.isBase64Encoded ? Buffer.from(event.body ?? "", "base64").toString("utf8") : event.body,
    ip: sourceIp,
  });
  return {
    statusCode: status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
    body: JSON.stringify(body),
  };
}
