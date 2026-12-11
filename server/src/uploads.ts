/**
 * The hosted upload API: the CLI calls it, and bundles end up in a private S3 bucket.
 *
 * A bundle never passes through this code. It hands the CLI short-lived S3 addresses, and the CLI
 * sends the bytes straight to S3. This file holds the rules; `storage.ts` does the talking to AWS.
 * The requests and replies are described in docs/AWS_INTEGRATION.md.
 */
import { createHash, randomBytes, timingSafeEqual } from "node:crypto";

const MB = 1024 * 1024;

/** S3 takes at most 10,000 parts, so this allows bundles far past `maxUploadBytes`. */
export const PART_SIZE_BYTES = 8 * MB;
/** The bucket deletes the parts of an upload that hasn't finished by then. */
export const UPLOAD_TTL_MS = 7 * 24 * 60 * 60 * 1000;
const MAX_MANIFEST_BYTES = 4 * MB;
const MAX_PARTS_PER_REQUEST = 100;

export interface UploadRecord {
  id: string;
  listingId: string;
  /** `completing` means S3 was asked to join the parts, and may have done so. */
  status: "uploading" | "completing" | "complete";
  bundleSha256: string;
  sizeBytes: number;
  partSizeBytes: number;
  cliVersion: string;
  /** S3's own id for the multipart upload. */
  s3UploadId: string;
  // Only hashes are kept, so reading the table is not enough to add to an upload or claim one.
  uploadTokenHash: string;
  claimTokenHash: string;
  createdAt: string;
  completedAt?: string;
}

export interface StoredPart {
  partNumber: number;
  etag: string;
  sizeBytes: number;
}

export interface Storage {
  /** Counts `bytes` against today's limits. False when that would go over one. */
  reserve(network: string, bytes: number, now: Date): Promise<boolean>;
  startBundle(uploadId: string, bundleSha256: string): Promise<string>;
  saveManifest(uploadId: string, manifest: object): Promise<void>;
  createRecord(record: UploadRecord): Promise<void>;
  getRecord(uploadId: string): Promise<UploadRecord | null>;
  markJoining(uploadId: string): Promise<void>;
  /** Also keeps the record and manifest, which are otherwise deleted with an unfinished upload. */
  markComplete(uploadId: string, at: Date): Promise<void>;
  /** An address that accepts exactly `sizeBytes` bytes, for this part only. */
  partUrl(record: UploadRecord, partNumber: number, sizeBytes: number): Promise<string>;
  /** The parts S3 holds, or null once S3 no longer knows the upload. */
  listParts(record: UploadRecord): Promise<StoredPart[] | null>;
  joinParts(record: UploadRecord, parts: StoredPart[]): Promise<void>;
}

export interface UploadRequest {
  method: string;
  path: string;
  authorization?: string;
  body?: string;
  /** The caller's IP address, used only for the daily limit. */
  ip: string;
}

export interface Reply {
  status: number;
  body: Record<string, unknown>;
}

export interface UploadOptions {
  storage: Storage;
  /** Where claim links open, for example https://app.surrender.ai. */
  webUrl: string;
  maxUploadBytes: number;
  log?: (line: Record<string, unknown>) => void;
  now?: () => Date;
}

class UploadError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

const hash = (value: string) => createHash("sha256").update(value).digest("hex");
const newId = (prefix: string, bytes = 16) => `${prefix}_${randomBytes(bytes).toString("base64url")}`;
const bareEtag = (etag: string) => etag.replace(/^"|"$/g, "");

const partCount = (r: UploadRecord) => Math.ceil(r.sizeBytes / r.partSizeBytes);
const partLength = (r: UploadRecord, n: number) => Math.min(r.partSizeBytes, r.sizeBytes - (n - 1) * r.partSizeBytes);

function parseBody(raw: string | undefined): Record<string, unknown> {
  try {
    const parsed: unknown = JSON.parse(raw || "{}");
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed as Record<string, unknown>;
  } catch {
    // fall through
  }
  throw new UploadError(400, "Send a JSON object.");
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

export function createUploadApi(options: UploadOptions) {
  const { storage, webUrl, maxUploadBytes } = options;
  const log = options.log ?? (() => {});
  const now = options.now ?? (() => new Date());

  async function start(req: UploadRequest): Promise<Reply> {
    const { bundleSha256, sizeBytes, cliVersion, manifest } = parseBody(req.body);
    if (typeof bundleSha256 !== "string" || !/^[0-9a-f]{64}$/.test(bundleSha256)) {
      throw new UploadError(400, "bundleSha256 must be a SHA-256 in lowercase hex.");
    }
    if (typeof sizeBytes !== "number" || !Number.isSafeInteger(sizeBytes) || sizeBytes < 1) {
      throw new UploadError(400, "sizeBytes must be a whole number above 0.");
    }
    if (sizeBytes > maxUploadBytes) {
      const gb = (n: number) => `${(n / (1024 * MB)).toFixed(1)} GB`;
      throw new UploadError(
        413,
        `This upload is ${gb(sizeBytes)} and the most one can be is ${gb(maxUploadBytes)}. Choose fewer projects and upload the rest separately.`,
      );
    }
    if (typeof cliVersion !== "string" || !/^[\w.+-]{1,32}$/.test(cliVersion)) {
      throw new UploadError(400, "cliVersion is missing.");
    }
    if (!manifest || typeof manifest !== "object" || Array.isArray(manifest)) {
      throw new UploadError(400, "manifest must be an object.");
    }
    if (Buffer.byteLength(JSON.stringify(manifest)) > MAX_MANIFEST_BYTES) {
      throw new UploadError(413, "The manifest is too large. Choose fewer projects.");
    }

    const at = now();
    if (!(await storage.reserve(networkOf(req.ip), sizeBytes, at))) {
      throw new UploadError(429, "Today's upload limit has been reached. Try again tomorrow.");
    }

    const id = newId("upl");
    const uploadToken = newId("upt", 32);
    const claimToken = newId("clm", 24);
    const record: UploadRecord = {
      id,
      listingId: newId("lst"),
      status: "uploading",
      bundleSha256,
      sizeBytes,
      partSizeBytes: PART_SIZE_BYTES,
      cliVersion,
      s3UploadId: await storage.startBundle(id, bundleSha256),
      uploadTokenHash: hash(uploadToken),
      claimTokenHash: hash(claimToken),
      createdAt: at.toISOString(),
    };
    await storage.saveManifest(id, manifest);
    await storage.createRecord(record);
    log({ event: "upload.started", uploadId: id, sizeBytes, cliVersion });

    return {
      status: 201,
      body: {
        uploadId: id,
        uploadToken,
        partSizeBytes: record.partSizeBytes,
        listingId: record.listingId,
        claimToken,
        claimUrl: `${webUrl}/claim/${claimToken}`,
      },
    };
  }

  /** The upload, for whoever holds its token. A wrong token and a wrong id get the same answer. */
  async function find(req: UploadRequest, id: string): Promise<UploadRecord> {
    const token = /^Bearer (\S+)$/i.exec(req.authorization ?? "")?.[1];
    if (!token) throw new UploadError(401, "Send the upload token.");
    const record = await storage.getRecord(id);
    const matches = record && timingSafeEqual(Buffer.from(hash(token)), Buffer.from(record.uploadTokenHash));
    if (!matches) throw new UploadError(404, "Upload not found.");
    return record;
  }

  const isExpired = (r: UploadRecord) =>
    r.status !== "complete" && now().getTime() - Date.parse(r.createdAt) >= UPLOAD_TTL_MS;

  async function status(record: UploadRecord): Promise<Reply> {
    const reply = (state: string, completedParts: object[]): Reply => ({
      status: 200,
      body: { status: state, partSizeBytes: record.partSizeBytes, completedParts },
    });
    if (record.status === "complete") {
      // Every part counts as sent. A CLI that missed the last reply then has nothing left to
      // send, and its call to finish is answered without looking at these.
      return reply("complete", Array.from({ length: partCount(record) }, (_, i) => ({ partNumber: i + 1, etag: "" })));
    }
    if (isExpired(record)) return reply("expired", []);
    const parts = await storage.listParts(record);
    if (!parts) {
      if (record.status !== "completing") return reply("expired", []);
      await finished(record);
      return status({ ...record, status: "complete" });
    }
    const whole = parts.filter((p) => p.sizeBytes === partLength(record, p.partNumber));
    return reply("uploading", whole.map(({ partNumber, etag }) => ({ partNumber, etag })));
  }

  async function partUrls(record: UploadRecord, req: UploadRequest): Promise<Reply> {
    if (record.status !== "uploading") throw new UploadError(409, "This upload has already finished.");
    if (isExpired(record)) throw new UploadError(410, "This upload expired. Run surrender upload again.");
    const { partNumbers } = parseBody(req.body);
    const count = partCount(record);
    const valid =
      Array.isArray(partNumbers) &&
      partNumbers.length >= 1 &&
      partNumbers.length <= MAX_PARTS_PER_REQUEST &&
      partNumbers.every((n) => Number.isInteger(n) && n >= 1 && n <= count);
    if (!valid) throw new UploadError(400, `partNumbers must list 1 to ${MAX_PARTS_PER_REQUEST} parts, from 1 to ${count}.`);
    const urls = await Promise.all(
      [...new Set(partNumbers as number[])].map(async (n) => [
        String(n),
        await storage.partUrl(record, n, partLength(record, n)),
      ]),
    );
    return { status: 200, body: { urls: Object.fromEntries(urls) } };
  }

  async function finished(record: UploadRecord): Promise<Reply> {
    await storage.markComplete(record.id, now());
    log({ event: "upload.complete", uploadId: record.id, sizeBytes: record.sizeBytes });
    return { status: 200, body: { status: "complete" } };
  }

  async function complete(record: UploadRecord, req: UploadRequest): Promise<Reply> {
    if (record.status === "complete") return { status: 200, body: { status: "complete" } };
    if (isExpired(record)) throw new UploadError(410, "This upload expired. Run surrender upload again.");
    const { bundleSha256, sizeBytes, parts } = parseBody(req.body);
    if (bundleSha256 !== record.bundleSha256 || sizeBytes !== record.sizeBytes) {
      throw new UploadError(400, "The bundle changed after the upload started. Run surrender upload --fresh.");
    }
    if (!Array.isArray(parts)) throw new UploadError(400, "parts must be a list.");

    const stored = await storage.listParts(record);
    if (!stored) {
      // An earlier call joined the parts, then failed before it could say so.
      if (record.status === "completing") return finished(record);
      throw new UploadError(410, "This upload expired. Run surrender upload again.");
    }
    const sent = new Map(parts.map((p) => [p?.partNumber, bareEtag(String(p?.etag ?? ""))]));
    const held = new Map(stored.map((p) => [p.partNumber, p]));
    const joined: StoredPart[] = [];
    for (let n = 1; n <= partCount(record); n++) {
      const part = held.get(n);
      if (!part || part.sizeBytes !== partLength(record, n) || bareEtag(part.etag) !== sent.get(n)) {
        throw new UploadError(409, `Part ${n} is missing or changed. Run surrender upload again to continue.`);
      }
      joined.push(part);
    }
    await storage.markJoining(record.id);
    await storage.joinParts(record, joined);
    return finished(record);
  }

  async function route(req: UploadRequest): Promise<Reply> {
    const path = req.path.replace(/\/+$/, "");
    if (req.method === "GET" && path === "/health") return { status: 200, body: { ok: true } };
    if (req.method === "POST" && path === "/v1/uploads") return start(req);
    const match = /^\/v1\/uploads\/(upl_[\w-]{1,64})(?:\/(parts|complete))?$/.exec(path);
    if (match && req.method === (match[2] ? "POST" : "GET")) {
      const record = await find(req, match[1]);
      if (match[2] === "parts") return partUrls(record, req);
      if (match[2] === "complete") return complete(record, req);
      return status(record);
    }
    throw new UploadError(404, "Not found.");
  }

  return async function handle(req: UploadRequest): Promise<Reply> {
    try {
      return await route(req);
    } catch (err) {
      if (err instanceof UploadError) return { status: err.status, body: { error: err.message } };
      // The message may hold an address or a token, so only the kind of error is written down.
      log({ event: "error", name: err instanceof Error ? err.name : "unknown" });
      return { status: 500, body: { error: "Something went wrong. Try again." } };
    }
  };
}
