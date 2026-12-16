/**
 * Pittari's own check of uploaded work, and what it changes.
 *
 * A task definition is its sender's word until this has run. The check itself happens in a
 * separate function, the verifier, which is the only code that may read an upload: it opens the
 * bundle, scores each session with the same rubric code the CLI uses, and judges a buyer's
 * criteria. This file starts that function and applies what it reports. Only here can a task
 * definition become Verified.
 */
import { type CardStorage, readCard, type TaskCard } from "./cards.ts";
import { ApiError, type Log } from "./http.ts";
import type { RequestStorage } from "./requests.ts";
import type { Storage, UploadRecord, Verification } from "./uploads.ts";

/** What the verifier is handed. It reads nothing but the one bundle named here. */
export interface VerifyJob {
  uploadId: string;
  bundleSha256: string;
  sizeBytes: number;
  /** The owner's task definitions in the upload, and the session each has to match. */
  tasks: { cardId: string; fingerprint: string }[];
  /** A buyer's criteria, and the task they are about. */
  request?: { cardId: string; criteria: string[] };
}

/** The parts of a task definition the check replaces with its own findings. */
export type Findings = Pick<TaskCard, "work" | "scores" | "rubric" | "counts" | "estimate" | "reviewedBy">;

/** What the verifier found. `problem` is a short reason, written for the person who uploaded. */
export interface VerifyReport {
  uploadId: string;
  /** Why the bundle couldn't be checked at all. */
  problem?: string;
  tasks?: { cardId: string; fingerprint: string; problem?: string; findings?: Findings }[];
  /** One answer for each of the request's criteria, in order. */
  criteria?: (boolean | null)[];
}

export interface VerificationOptions {
  uploads: Pick<Storage, "getRecord" | "saveVerification">;
  cards: Pick<CardStorage, "getCard" | "setVerified">;
  requests: Pick<RequestStorage, "get" | "change">;
  /** Starts the verifier and returns. Its report comes back later, to `finish`. */
  run: (job: VerifyJob) => Promise<void>;
  log?: Log;
  now?: () => Date;
}

const MAX_PROBLEM = 200;
const short = (problem: unknown) => String(problem).slice(0, MAX_PROBLEM);

export function createVerification(options: VerificationOptions) {
  const { uploads, cards, requests } = options;
  const log = options.log ?? (() => {});
  const now = options.now ?? (() => new Date());

  /** Has an upload checked, once it is whole and has an owner. */
  async function start(upload: UploadRecord): Promise<void> {
    if (!upload.ownerId || upload.status !== "complete" || upload.verification) return;
    const startedAt = now().toISOString();
    const fail = (problem: string) =>
      uploads.saveVerification(upload.id, { status: "failed", startedAt, finishedAt: startedAt, problem });

    const tasks: VerifyJob["tasks"] = [];
    for (const task of upload.summary.tasks ?? []) {
      const held = await cards.getCard(task.id);
      if (held?.ownerId === upload.ownerId) tasks.push({ cardId: task.id, fingerprint: held.card.fingerprint });
    }
    if (!tasks.length) return fail("This upload holds none of your task definitions.");

    const request = upload.requestId ? await requests.get(upload.requestId) : null;
    const asked = request && tasks.some((t) => t.cardId === request.cardId) && !request.paidAt && !request.declinedAt;
    await uploads.saveVerification(upload.id, { status: "running", startedAt });
    try {
      await options.run({
        uploadId: upload.id,
        bundleSha256: upload.bundleSha256,
        sizeBytes: upload.sizeBytes,
        tasks,
        ...(asked && { request: { cardId: request.cardId, criteria: request.criteria } }),
      });
      log({ event: "verify.started", uploadId: upload.id, tasks: tasks.length });
    } catch (err) {
      log({ event: "verify.start_failed", uploadId: upload.id, error: String(err) });
      await fail("Pittari couldn't start the check. Upload again in a few minutes.");
    }
  }

  /** Replaces one task definition's numbers with the check's own and marks it Verified. */
  async function mark(ownerId: string, task: NonNullable<VerifyReport["tasks"]>[number]) {
    const { cardId: id, fingerprint, findings } = task;
    if (task.problem || !findings) return { id, verified: false, problem: short(task.problem ?? "Not checked.") };
    const held = await cards.getCard(id);
    if (held?.ownerId !== ownerId || held.card.fingerprint !== fingerprint) {
      return { id, verified: false, problem: "This task definition changed after the upload." };
    }
    try {
      // The same checks as a card from anyone, so a report can't carry a number no card could.
      const checked = readCard({ ...held.card, ...findings }, "findings");
      const kept = await cards.setVerified({ ...checked, verified: true }, ownerId);
      return kept ? { id, verified: true } : { id, verified: false, problem: "This task definition changed after the upload." };
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      log({ event: "verify.bad_findings", cardId: id, error: err.message });
      return { id, verified: false, problem: "Pittari couldn't score this session." };
    }
  }

  /** Applies the verifier's report. Only a check this server started is listened to, and only once. */
  async function finish(report: VerifyReport): Promise<void> {
    const upload = await uploads.getRecord(report.uploadId);
    const running = upload?.verification?.status === "running" ? upload.verification : null;
    if (!upload?.ownerId || !running) {
      log({ event: "verify.unexpected", uploadId: report.uploadId });
      return;
    }
    const finishedAt = now().toISOString();
    if (report.problem || !Array.isArray(report.tasks)) {
      const problem = short(report.problem ?? "Pittari couldn't read this upload.");
      await uploads.saveVerification(upload.id, { status: "failed", startedAt: running.startedAt, finishedAt, problem });
      log({ event: "verify.failed", uploadId: upload.id });
      return;
    }
    const inUpload = new Set((upload.summary.tasks ?? []).map((t) => t.id));
    const tasks: NonNullable<Verification["tasks"]> = [];
    for (const task of report.tasks) {
      if (inUpload.has(task.cardId)) tasks.push(await mark(upload.ownerId, task));
    }

    let criteria: (boolean | null)[] | undefined;
    const request = upload.requestId ? await requests.get(upload.requestId) : null;
    const answers = report.criteria;
    const verified = request && tasks.some((t) => t.id === request.cardId && t.verified);
    if (request && verified && Array.isArray(answers) && answers.length === request.criteria.length) {
      const results = answers.map((met) => (met === true || met === false ? met : null));
      // A request that is already paid keeps the answers the buyer paid on.
      const kept = await requests.change(
        request.id,
        { checks: { at: finishedAt, uploadId: upload.id, results } },
        { given: ["confirmedAt"], unless: ["paidAt", "declinedAt"] },
      );
      if (kept) criteria = results;
    }
    await uploads.saveVerification(upload.id, {
      status: "done",
      startedAt: running.startedAt,
      finishedAt,
      tasks,
      ...(criteria && { criteria }),
    });
    log({ event: "verify.done", uploadId: upload.id, verified: tasks.filter((t) => t.verified).length, tasks: tasks.length });
  }

  return { start, finish };
}
