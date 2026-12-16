/** What the hosted APIs share: one request in, one JSON reply out, and errors people can act on. */
import { createHash, randomBytes } from "node:crypto";

export interface ApiRequest {
  method: string;
  path: string;
  authorization?: string;
  body?: string;
  /** The `stripe-signature` header. Only Stripe's own call has one. */
  signature?: string;
  /** The caller's IP address, used only for limits, and only ever stored as a hash. */
  ip: string;
}

export interface Reply {
  status: number;
  body: unknown;
}

export type Log = (line: Record<string, unknown>) => void;

/** An error whose message is meant for the caller. Any other error is a 500 that says nothing. */
export class ApiError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export const ok = (body: unknown): Reply => ({ status: 200, body });
export const hash = (value: string) => createHash("sha256").update(value).digest("hex");
export const newId = (prefix: string, bytes = 16) => `${prefix}_${randomBytes(bytes).toString("base64url")}`;
export const bearer = (req: ApiRequest) => /^Bearer (\S+)$/i.exec(req.authorization ?? "")?.[1] ?? null;

export function parseBody(raw: string | undefined): Record<string, unknown> {
  try {
    const parsed: unknown = JSON.parse(raw || "{}");
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed as Record<string, unknown>;
  } catch {
    // fall through
  }
  throw new ApiError(400, "Send a JSON object.");
}

/** One home or office usually holds a whole IPv6 /64, so it counts as one network. */
export function networkOf(ip: string): string {
  if (!ip.includes(":") || ip.includes(".")) return ip;
  const [head, tail = ""] = ip.toLowerCase().split("::");
  const left = head ? head.split(":") : [];
  const right = tail ? tail.split(":") : [];
  const gap = ip.includes("::") ? Array<string>(Math.max(0, 8 - left.length - right.length)).fill("0") : [];
  return [...left, ...gap, ...right].slice(0, 4).map((part) => part.replace(/^0+(?=.)/, "")).join(":");
}

export function answer(route: (req: ApiRequest) => Promise<Reply>, log: Log) {
  return async function handle(req: ApiRequest): Promise<Reply> {
    try {
      return await route({ ...req, path: req.path.replace(/\/+$/, "") });
    } catch (err) {
      if (err instanceof ApiError) return { status: err.status, body: { error: err.message } };
      // The message may hold an address or a token, so only the kind of error is written down.
      log({ event: "error", name: err instanceof Error ? err.name : "unknown" });
      return { status: 500, body: { error: "Something went wrong. Try again." } };
    }
  };
}
