/** The entry point in AWS: API Gateway calls `handler` for every request. `template.yaml` sets it up. */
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

const api = createUploadApi({
  storage: awsStorage({
    bucket: setting("BUCKET"),
    table: setting("TABLE"),
    dailyBytesPerNetwork: Number(setting("DAILY_BYTES_PER_NETWORK")),
    dailyBytesTotal: Number(setting("DAILY_BYTES_TOTAL")),
  }),
  webUrl: setting("WEB_URL").replace(/\/+$/, ""),
  maxUploadBytes: Number(setting("MAX_UPLOAD_BYTES")),
  log: (line) => console.log(JSON.stringify(line)),
});

export async function handler(event: HttpEvent) {
  const { method, sourceIp } = event.requestContext.http;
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
