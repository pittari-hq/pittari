/**
 * `make dev-full`: the whole server on this laptop, for trying a buyer's request from the form to
 * the payout with nothing in AWS.
 *
 * It is the same `createApp` that AWS runs. What differs is around it: accounts, task definitions
 * and requests are kept in memory and are gone when it stops, uploads are files under `.local/`,
 * email is written to `.local/outbox/` instead of sent, payment is a stand-in page unless a Stripe
 * test key is set, and the verifier is a Python process on this machine.
 *
 * 127.0.0.1 only, and only ever with made-up people.
 */
import { spawn } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { createReadStream, createWriteStream } from "node:fs";
import { mkdir, readdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { dirname, join, resolve } from "node:path";
import { pipeline } from "node:stream/promises";
import { fileURLToPath } from "node:url";
import { createApp } from "../src/app.ts";
import { type Email, usd } from "../src/email.ts";
import { ApiError } from "../src/http.ts";
import { type Payments, stripe } from "../src/payments.ts";
import type { Storage, StoredPart, UploadRecord } from "../src/uploads.ts";
import type { VerifyJob, VerifyReport } from "../src/verification.ts";
import { memory } from "../test/fake-accounts.ts";
import { cardMemory } from "../test/fake-cards.ts";
import { requestMemory } from "../test/fake-requests.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, "..", "..");
const KEPT = resolve(HERE, "..", ".local");
const PORT = Number(process.env.PORT ?? 8788);
const API_URL = `http://localhost:${PORT}`;
const WEB_URL = (process.env.WEB_URL ?? "http://localhost:5173").replace(/\/$/, "");
const TEAM = process.env.TEAM_EMAIL ?? "team@pittari.test";
const ADMINS = (process.env.ADMIN_EMAILS ?? "founder@pittari.test").split(",").map((a) => a.trim().toLowerCase());
const MAX_JSON_BYTES = 6 * 1024 * 1024;
const VERIFY_TIMEOUT_MS = 15 * 60 * 1000;

const ID = /^[A-Za-z0-9_-]{1,80}$/;
const uploadDir = (id: string) => join(KEPT, "uploads", id);
const bundlePath = (id: string) => join(uploadDir(id), "bundle.tar.zst");

/** Uploads as files: each part where S3 would keep it, then the bundle they join into. */
function uploadsOnDisk(records: Map<string, UploadRecord>): Storage {
  const partsDir = (id: string) => join(uploadDir(id), "parts");
  return {
    reserve: async () => true,
    async startBundle(uploadId) {
      await mkdir(partsDir(uploadId), { recursive: true });
      return "local";
    },
    saveManifest: (uploadId, manifest) => writeFile(join(uploadDir(uploadId), "manifest.json"), JSON.stringify(manifest, null, 2)),
    createRecord: async (r) => void records.set(r.id, r),
    getRecord: async (id) => records.get(id) ?? null,
    markJoining: async (id) => void records.set(id, { ...records.get(id)!, status: "completing" }),
    markComplete: async ({ id }, at) =>
      void records.set(id, { ...records.get(id)!, status: "complete", completedAt: at.toISOString() }),
    partUrl: async (r, n) => `${API_URL}/__local/parts/${r.id}/${n}`,
    async listParts(r) {
      const names = await readdir(partsDir(r.id)).catch(() => null);
      if (!names) return null;
      const parts: StoredPart[] = [];
      for (const name of names.filter((n) => /^\d+$/.test(n))) {
        const file = join(partsDir(r.id), name);
        parts.push({
          partNumber: Number(name),
          etag: `"${await readFile(`${file}.etag`, "utf8")}"`,
          sizeBytes: (await stat(file)).size,
        });
      }
      return parts.sort((a, b) => a.partNumber - b.partNumber);
    },
    async joinParts(r, parts) {
      const out = createWriteStream(bundlePath(r.id));
      for (const part of parts) {
        await pipeline(createReadStream(join(partsDir(r.id), String(part.partNumber))), out, { end: false });
      }
      await new Promise<void>((done, failed) => out.end((err?: Error | null) => (err ? failed(err) : done())));
      await rm(partsDir(r.id), { recursive: true, force: true });
    },
    // AWS deletes a retired upload's files a day later. Here they go at once.
    async retire(r, replacedBy, at) {
      records.set(r.id, { ...records.get(r.id)!, replacedBy, replacedAt: at.toISOString() });
      await rm(uploadDir(r.id), { recursive: true, force: true });
    },
    saveVerification: async (id, verification) => void records.set(id, { ...records.get(id)!, verification }),
  };
}

/** Email, written down instead of sent. The newest is always the highest number. */
function outbox() {
  const dir = join(KEPT, "outbox");
  let count = 0;
  return {
    dir,
    async send(email: Email) {
      const name = `${String(++count).padStart(3, "0")}-${email.subject.toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 40)}`;
      await writeFile(join(dir, `${name}.txt`), `To: ${email.to}\nSubject: ${email.subject}\n\n${email.text}\n`);
      await writeFile(join(dir, `${name}.html`), email.html);
      const link = /https?:\/\/\S+/.exec(email.text)?.[0];
      console.log(`✉  ${email.to}  ${email.subject}${link ? `\n   ${link}` : ""}`);
    },
  };
}

/** A page with one button, where Stripe's checkout would be. Only this process can say "paid". */
function standInPayments(): Payments & { page(id: string): string | null; pay(id: string): { body: string; returnUrl: string } | null; secret: string } {
  const secret = randomBytes(16).toString("hex");
  const open = new Map<string, { requestId: string; amountUsd: number; title: string; returnUrl: string }>();
  const escape = (s: string) => s.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
  return {
    secret,
    async checkout({ requestId, amountUsd, title, returnUrl }) {
      const id = `cs_local_${randomBytes(8).toString("hex")}`;
      open.set(id, { requestId, amountUsd, title, returnUrl });
      return { id, url: `${API_URL}/__local/checkout/${id}` };
    },
    async read(body, signature) {
      if (signature !== secret) throw new ApiError(400, "Bad signature.");
      return JSON.parse(body);
    },
    page(id) {
      const checkout = open.get(id);
      if (!checkout) return null;
      return `<!doctype html><meta charset="utf-8"><title>Test checkout</title>
<body style="font:16px system-ui;display:grid;place-items:center;min-height:90vh;margin:0;background:#f6f6f4">
<form method="post" style="background:#fff;padding:32px;border-radius:12px;width:320px;box-shadow:0 1px 4px #0002">
<div style="color:#777;font-size:13px">Test checkout</div>
<div style="margin:8px 0 4px">${escape(checkout.title)}</div>
<div style="font-size:32px;font-weight:600;margin-bottom:24px">${usd(checkout.amountUsd)}</div>
<button style="width:100%;padding:12px;border:0;border-radius:8px;background:#111;color:#fff;font:inherit;cursor:pointer">Pay ${usd(checkout.amountUsd)}</button>
</form>`;
    },
    pay(id) {
      const checkout = open.get(id);
      if (!checkout) return null;
      open.delete(id);
      return {
        body: JSON.stringify({ requestId: checkout.requestId, checkoutId: id, amountUsd: checkout.amountUsd }),
        returnUrl: checkout.returnUrl,
      };
    },
  };
}

/** Pittari's check, as a Python process reading the bundle from disk. Its report is its standard output. */
function verifierHere(report: (report: VerifyReport) => Promise<void>) {
  const python = process.env.PITTARI_PYTHON ?? join(ROOT, "cli", ".venv", "bin", "python");
  const script = join(ROOT, "server", "verifier", "local.py");
  return async (job: VerifyJob) => {
    const jobFile = join(uploadDir(job.uploadId), "job.json");
    await writeFile(jobFile, JSON.stringify(job));
    const child = spawn(python, [script, "--job", jobFile, "--bundle", bundlePath(job.uploadId)], {
      cwd: ROOT,
      stdio: ["ignore", "pipe", "pipe"],
      timeout: VERIFY_TIMEOUT_MS,
    });
    let out = "";
    let err = "";
    child.stdout.on("data", (chunk) => (out += chunk));
    child.stderr.on("data", (chunk) => (err += chunk));
    const finish = (found: VerifyReport) =>
      report(found).catch((error) => console.error("verify: the report was refused", error));
    child.on("error", (error) => {
      console.error(`verify: couldn't start ${python}: ${error.message}`);
      void finish({ uploadId: job.uploadId, problem: "Pittari couldn't check this upload." });
    });
    child.on("close", (code) => {
      let found: VerifyReport | null = null;
      try {
        found = JSON.parse(out);
      } catch {
        // Falls through to the report below.
      }
      if (code !== 0 || !found || found.uploadId !== job.uploadId) {
        console.error(`verify: exit ${code}\n${err.slice(-2000)}`);
        found = { uploadId: job.uploadId, problem: "Pittari couldn't check this upload." };
      }
      void finish(found);
    });
  };
}

async function readBody(req: IncomingMessage, most: number): Promise<string> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > most) throw new ApiError(413, "That is too large.");
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString("utf8");
}

await rm(KEPT, { recursive: true, force: true });
await mkdir(join(KEPT, "outbox"), { recursive: true });
await mkdir(join(KEPT, "uploads"), { recursive: true });

const accounts = memory();
const cards = cardMemory(accounts.users);
const requests = requestMemory(cards.cards);
const mail = outbox();
const standIn = standInPayments();
const stripeKey = process.env.STRIPE_SECRET_KEY;
const stripeWebhook = process.env.STRIPE_WEBHOOK_SECRET;
// Only ever Stripe's test mode from a laptop.
const realStripe = stripeKey?.startsWith("sk_test_") && stripeWebhook;
if (stripeKey && !realStripe) console.error("Ignoring STRIPE_SECRET_KEY: it needs to be a test key (sk_test_…) with STRIPE_WEBHOOK_SECRET.");

const app = createApp({
  accounts: accounts.storage,
  cards: cards.storage,
  requests: requests.storage,
  uploads: uploadsOnDisk(accounts.uploads),
  google: null,
  mailer: mail,
  payments: realStripe ? stripe({ key: async () => stripeKey!, webhookSecret: async () => stripeWebhook! }) : standIn,
  webUrl: WEB_URL,
  maxUploadBytes: 5 * 1024 ** 3,
  teamEmail: TEAM,
  admins: ADMINS,
  runVerifier: (job) => verifier(job),
  log: (line) => console.log(`·  ${line.event}  ${JSON.stringify({ ...line, event: undefined })}`),
  passwordCost: 6,
});
const verifier = verifierHere((report) => app.verified(report));

const CORS = {
  "access-control-allow-origin": WEB_URL,
  "access-control-allow-methods": "GET,POST,PUT,PATCH,DELETE,OPTIONS",
  "access-control-allow-headers": "authorization,content-type",
  "access-control-max-age": "600",
  vary: "origin",
};

async function local(req: IncomingMessage, res: ServerResponse, path: string): Promise<void> {
  const part = /^\/__local\/parts\/([^/]+)\/(\d+)$/.exec(path);
  if (part && req.method === "PUT" && ID.test(part[1])) {
    const file = join(uploadDir(part[1]), "parts", part[2]);
    const md5 = createHash("md5");
    req.on("data", (chunk) => md5.update(chunk));
    await pipeline(req, createWriteStream(file));
    const etag = md5.digest("hex");
    await writeFile(`${file}.etag`, etag);
    res.writeHead(200, { etag: `"${etag}"` }).end();
    return;
  }
  const checkout = /^\/__local\/checkout\/([^/]+)$/.exec(path);
  if (checkout && req.method === "GET") {
    const page = standIn.page(checkout[1]);
    res.writeHead(page ? 200 : 404, { "content-type": "text/html; charset=utf-8" }).end(page ?? "Not found");
    return;
  }
  if (checkout && req.method === "POST") {
    const paid = standIn.pay(checkout[1]);
    if (!paid) {
      res.writeHead(404).end("Not found");
      return;
    }
    await app.handle({ method: "POST", path: "/v1/stripe/webhook", body: paid.body, signature: standIn.secret, ip: "127.0.0.1" });
    res.writeHead(303, { location: paid.returnUrl }).end();
    return;
  }
  res.writeHead(404).end("Not found");
}

createServer(async (req, res) => {
  const path = new URL(req.url ?? "/", API_URL).pathname;
  try {
    if (path.startsWith("/__local/")) return await local(req, res, path);
    if (req.method === "OPTIONS") {
      res.writeHead(204, CORS).end();
      return;
    }
    const header = (name: string) => (Array.isArray(req.headers[name]) ? req.headers[name][0] : (req.headers[name] as string | undefined));
    const { status, body } = await app.handle({
      method: req.method ?? "GET",
      path,
      authorization: header("authorization"),
      signature: header("stripe-signature"),
      body: await readBody(req, MAX_JSON_BYTES),
      ip: req.socket.remoteAddress ?? "127.0.0.1",
    });
    res.writeHead(status, { ...CORS, "content-type": "application/json", "cache-control": "no-store" }).end(JSON.stringify(body));
  } catch (error) {
    const status = error instanceof ApiError ? error.status : 500;
    if (status === 500) console.error(error);
    if (!res.headersSent) res.writeHead(status, { ...CORS, "content-type": "application/json" });
    res.end(JSON.stringify({ error: error instanceof ApiError ? error.message : "Something went wrong." }));
  }
}).listen(PORT, "127.0.0.1", () => {
  console.log(`Pittari, all of it on this laptop
  server    ${API_URL}
  web app   ${WEB_URL}
  email     ${mail.dir}
  payment   ${realStripe ? "Stripe test mode" : "a stand-in page"}
  checking  ${process.env.ANTHROPIC_API_KEY ? "claude-opus-5-5" : "a canned reviewer (set ANTHROPIC_API_KEY for the real one)"}
  admin     ${ADMINS.join(", ")}
`);
});
