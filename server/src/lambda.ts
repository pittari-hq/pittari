/** The entry point in AWS: API Gateway calls `handler` for every request. `template.yaml` sets it up. */
import { GetParameterCommand, SSMClient } from "@aws-sdk/client-ssm";
import { createAccountApi } from "./accounts.ts";
import { accountStorage } from "./accountStorage.ts";
import { createCardApi } from "./cards.ts";
import { cardStorage } from "./cardStorage.ts";
import { createGoogle } from "./google.ts";
import type { Log } from "./http.ts";
import { awsStorage } from "./storage.ts";
import { createUploadApi } from "./uploads.ts";

/** The parts of an API Gateway HTTP API event (payload format 2.0) that are used here. */
export interface HttpEvent {
  rawPath: string;
  headers: Record<string, string | undefined>;
  body?: string;
  isBase64Encoded?: boolean;
  requestContext: { http: { method: string; sourceIp: string } };
}

function setting(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is not set`);
  return value;
}

/** Google's secret is kept encrypted in Parameter Store and read the first time someone needs it. */
let secret: Promise<string> | undefined;
function googleSecret(): Promise<string> {
  secret ??= new SSMClient()
    .send(new GetParameterCommand({ Name: setting("GOOGLE_SECRET_PARAMETER"), WithDecryption: true }))
    .then(({ Parameter }) => Parameter!.Value!);
  // A failed read is tried again next time instead of being remembered.
  secret.catch(() => (secret = undefined));
  return secret;
}

const webUrl = setting("WEB_URL").replace(/\/+$/, "");
const googleClientId = process.env.GOOGLE_CLIENT_ID;
const log: Log = (line) => console.log(JSON.stringify(line));

const accountRecords = accountStorage({ table: setting("TABLE") });

const uploadStorage = awsStorage({
  bucket: setting("BUCKET"),
  table: setting("TABLE"),
  dailyBytesPerNetwork: Number(setting("DAILY_BYTES_PER_NETWORK")),
  dailyBytesTotal: Number(setting("DAILY_BYTES_TOTAL")),
});

const accounts = createAccountApi({
  storage: accountRecords,
  retireUpload: (upload, replacedBy, at) => uploadStorage.retire(upload, replacedBy, at),
  google: googleClientId
    ? createGoogle({
        clientId: googleClientId,
        clientSecret: googleSecret,
        redirectUri: `${webUrl}/auth/google/callback`,
      })
    : null,
  log,
});

const uploads = createUploadApi({
  storage: uploadStorage,
  webUrl,
  maxUploadBytes: Number(setting("MAX_UPLOAD_BYTES")),
  log,
});

const cards = createCardApi({
  storage: cardStorage({ table: setting("TABLE") }),
  accounts: accountRecords,
  webUrl,
  log,
});

function apiFor(path: string) {
  if (/^\/(health$|v1\/uploads(\/|$))/.test(path)) return uploads;
  if (/^\/v1\/(cards|card-claims|public|rubric)(\/|$)/.test(path)) return cards;
  return accounts;
}

export async function handler(event: HttpEvent) {
  const { method, sourceIp } = event.requestContext.http;
  const api = apiFor(event.rawPath);
  const { status, body } = await api({
    method,
    path: event.rawPath,
    authorization: event.headers.authorization,
    body: event.isBase64Encoded ? Buffer.from(event.body ?? "", "base64").toString("utf8") : event.body,
    ip: sourceIp,
  });
  return {
    statusCode: status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
    body: JSON.stringify(body),
  };
}
