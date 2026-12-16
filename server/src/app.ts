/**
 * The whole server, put together from its parts: which API answers which path, and what happens
 * between them. AWS runs it from `lambda.ts` and a laptop from `local/main.ts`; only where things
 * are kept and how the outside world is reached differ.
 */
import { type AccountStorage, createAccountApi, giveUpload } from "./accounts.ts";
import { createAdminApi } from "./admin.ts";
import { type CardStorage, createCardApi } from "./cards.ts";
import { createCliSignIn } from "./cliSignIn.ts";
import { createDeletion } from "./deletion.ts";
import type { Mailer } from "./email.ts";
import type { Google } from "./google.ts";
import type { ApiRequest, Log, Reply } from "./http.ts";
import type { Payments } from "./payments.ts";
import { createRequestApi, type RequestStorage } from "./requests.ts";
import { createUploadApi, type Storage, type UploadRecord } from "./uploads.ts";
import { createVerification, type VerifyJob, type VerifyReport } from "./verification.ts";

export interface AppOptions {
  accounts: AccountStorage;
  cards: CardStorage;
  requests: RequestStorage;
  uploads: Storage;
  google: Google | null;
  mailer: Mailer;
  /** Null until Stripe is set up. */
  payments: Payments | null;
  /** The web app, with no slash at the end. */
  webUrl: string;
  maxUploadBytes: number;
  /** Where the founder hears about payments and deletion requests. */
  teamEmail?: string;
  /** The addresses that may open the admin page. */
  admins: string[];
  /** Starts the function that reads an upload. Its report comes back through `verified`. */
  runVerifier: (job: VerifyJob) => Promise<void>;
  log?: Log;
  now?: () => Date;
  passwordCost?: number;
}

export function createApp(options: AppOptions) {
  const { accounts, cards, requests, uploads, mailer, webUrl, log, now } = options;
  const shared = { log, now };

  const verification = createVerification({ uploads, cards, requests, run: options.runVerifier, ...shared });

  const deletion = createDeletion({
    accounts,
    cards,
    requests,
    retireUpload: (upload, replacedBy, at) => uploads.retire(upload, replacedBy, at),
    mailer,
    teamEmail: options.teamEmail,
    webUrl,
    ...shared,
  });

  /** What giving an upload to an account takes, from a claim link or from a signed-in CLI. */
  const owning = {
    storage: accounts,
    retireUpload: (upload: UploadRecord, replacedBy: string, at: Date) => uploads.retire(upload, replacedBy, at),
    verify: (upload: UploadRecord) => verification.start(upload),
    ...shared,
  };

  const accountApi = createAccountApi({
    ...owning,
    google: options.google,
    mailer,
    webUrl,
    passwordCost: options.passwordCost,
  });

  const cli = createCliSignIn({ storage: accounts, webUrl, ...shared });

  /**
   * An upload has its owner as soon as it is whole, with no claim link to open, when it was sent for a
   * request or by a signed-in CLI. One sent for a request belongs to the task's owner, whoever sent it.
   */
  async function completed(upload: UploadRecord): Promise<void> {
    const request = upload.requestId ? await requests.get(upload.requestId) : null;
    if (request) {
      if (await accounts.claim(upload.id, request.ownerId)) await verification.start({ ...upload, ownerId: request.ownerId });
      return;
    }
    // Looked up again: the account may have been deleted while the bundle was on its way.
    const sender = upload.senderId ? await accounts.getUser(upload.senderId) : null;
    if (sender) await giveUpload(owning, upload, sender);
  }

  const uploadApi = createUploadApi({
    storage: uploads,
    webUrl,
    maxUploadBytes: options.maxUploadBytes,
    async requestTask(requestId) {
      const request = await requests.get(requestId);
      return request?.confirmedAt && !request.declinedAt ? request.cardId : null;
    },
    sender: async (token) => (await cli.account(token))?.id ?? null,
    completed,
    ...shared,
  });

  const cardApi = createCardApi({ storage: cards, accounts, requests, webUrl, ...shared });

  const requestApi = createRequestApi({
    storage: requests,
    cards,
    accounts,
    mailer,
    payments: options.payments,
    webUrl,
    teamEmail: options.teamEmail,
    ...shared,
  });

  const adminApi = createAdminApi({ accounts, requests, admins: options.admins, erase: deletion.erase, mailer, ...shared });

  function apiFor({ method, path }: ApiRequest) {
    if (/^\/(health$|v1\/uploads(\/|$))/.test(path)) return uploadApi;
    if (/^\/v1\/admin\//.test(path)) return adminApi;
    if (/^\/v1\/cli\//.test(path)) return cli.api;
    if (path === "/v1/account/deletion-requests" || (path === "/v1/account" && method === "DELETE")) return deletion.api;
    const aboutRequests =
      /^\/v1\/(requests|stripe)\//.test(path) ||
      /^\/v1\/public\/requests\//.test(path) ||
      /^\/v1\/(public\/)?cards\/[^/]+\/requests$/.test(path);
    if (aboutRequests) return requestApi;
    if (/^\/v1\/(cards|card-claims|public|rubric)(\/|$)/.test(path)) return cardApi;
    return accountApi;
  }

  return {
    handle: (req: ApiRequest): Promise<Reply> => apiFor(req)(req),
    /** Takes the verifier's report. Never reachable from the internet. */
    verified: (report: VerifyReport) => verification.finish(report),
  };
}
