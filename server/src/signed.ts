/** Small values that go out to a browser or to GitHub and come back. Signed ones are readable but not forgeable; encrypted ones are neither. */
import { createCipheriv, createDecipheriv, createHmac, randomBytes, timingSafeEqual } from "node:crypto";

function mac(secret: string, purpose: string, body: string): Buffer {
  return createHmac("sha256", secret).update(`${purpose}.${body}`).digest();
}

/**
 * `purpose` keeps one kind of value from being accepted as another, so a value
 * handed out for one job can't be replayed into a different one.
 */
export function seal(
  secret: string,
  purpose: string,
  claims: Record<string, string>,
  expiresAtMs: number,
): string {
  const body = Buffer.from(
    JSON.stringify({ ...claims, exp: Math.floor(expiresAtMs / 1000), nonce: randomBytes(9).toString("base64url") }),
  ).toString("base64url");
  return `${body}.${mac(secret, purpose, body).toString("base64url")}`;
}

/** The claims, or null when the value was changed, was made for another purpose, or has expired. */
export function open(
  secret: string,
  purpose: string,
  value: string | null | undefined,
  nowMs: number,
): Record<string, string> | null {
  if (!value || value.length > 2048) return null;
  const [body, signature, ...rest] = value.split(".");
  if (!body || !signature || rest.length) return null;
  const given = Buffer.from(signature, "base64url");
  const wanted = mac(secret, purpose, body);
  if (given.length !== wanted.length || !timingSafeEqual(given, wanted)) return null;
  try {
    const claims = JSON.parse(Buffer.from(body, "base64url").toString("utf8")) as Record<string, unknown>;
    if (typeof claims.exp !== "number" || claims.exp * 1000 < nowMs) return null;
    const out: Record<string, string> = {};
    for (const [key, v] of Object.entries(claims)) if (typeof v === "string") out[key] = v;
    return out;
  } catch {
    return null;
  }
}

const keyFor = (secret: string, purpose: string) => createHmac("sha256", secret).update(`encrypt.${purpose}`).digest();

/** For a value that is itself a secret, such as a GitHub token: whoever holds the result learns nothing from it. */
export function encrypt(secret: string, purpose: string, value: object): string {
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", keyFor(secret, purpose), iv);
  const body = Buffer.concat([cipher.update(JSON.stringify(value), "utf8"), cipher.final()]);
  return Buffer.concat([iv, cipher.getAuthTag(), body]).toString("base64url");
}

/** What `encrypt` was given, or null when the value was changed or was made for another purpose. */
export function decrypt<T>(secret: string, purpose: string, value: string | null | undefined): T | null {
  if (!value || value.length > 4096) return null;
  const all = Buffer.from(value, "base64url");
  if (all.length < 29) return null;
  try {
    const decipher = createDecipheriv("aes-256-gcm", keyFor(secret, purpose), all.subarray(0, 12), { authTagLength: 16 });
    decipher.setAuthTag(all.subarray(12, 28));
    return JSON.parse(Buffer.concat([decipher.update(all.subarray(28)), decipher.final()]).toString("utf8")) as T;
  } catch {
    return null;
  }
}
