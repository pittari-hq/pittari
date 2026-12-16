/**
 * Deleting what an account gave Pittari.
 *
 * Two things, both in the web app's settings. Asking for uploaded sessions and code to be deleted
 * files a request the founder carries out by hand, within 30 days. Deleting the account does
 * everything at once, and is refused only while a buyer has paid for work that isn't paid out.
 */
import { type AccountStorage, signedInUser, toUser, type UserRecord } from "./accounts.ts";
import type { CardStorage } from "./cards.ts";
import { compose, letters, type Mailer } from "./email.ts";
import { answer, ApiError, type ApiRequest, type Log, ok, type Reply } from "./http.ts";
import type { RequestStorage } from "./requests.ts";
import type { UploadRecord } from "./uploads.ts";

export interface DeletionOptions {
  accounts: AccountStorage;
  cards: Pick<CardStorage, "deleteCard" | "clearVerified">;
  requests: Pick<RequestStorage, "forCard" | "get" | "drop">;
  /** Marks an upload's files for deletion. A rule on the bucket deletes them a day later. */
  retireUpload: (upload: UploadRecord, replacedBy: string, at: Date) => Promise<void>;
  mailer: Mailer;
  teamEmail?: string;
  webUrl: string;
  log?: Log;
  now?: () => Date;
}

export function createDeletion(options: DeletionOptions) {
  const { accounts, cards, requests } = options;
  const log = options.log ?? (() => {});
  const now = options.now ?? (() => new Date());

  /**
   * Deletes every upload the account holds. Its task definitions stay, but none is Verified
   * anymore: the mark stood for data Pittari no longer has.
   */
  async function erase(user: UserRecord, at: Date): Promise<void> {
    const uploads = await accounts.getUploads([...(user.uploads ?? [])]);
    for (const upload of uploads) {
      if (upload?.ownerId === user.id && !upload.replacedAt) await options.retireUpload(upload, "deleted", at);
    }
    for (const id of user.cards ?? []) await cards.clearVerified(id, user.id);
    await accounts.finishDeletion(user.id, at);
    log({ event: "data.deleted", userId: user.id, uploads: uploads.length });
  }

  async function ask(req: ApiRequest): Promise<Reply> {
    const user = await signedInUser(accounts, req, now());
    const asked = await accounts.requestDeletion(user.id, now());
    if (asked.deletionRequestedAt !== user.deletionRequestedAt) {
      await accounts.queueAdd("deletions", user.id);
      log({ event: "data.deletion_requested", userId: user.id });
      if (options.teamEmail) {
        const letter = letters.deletionTeam({ userId: user.id, url: `${options.webUrl}/admin` });
        // The request is in the queue either way. The email only saves the founder from looking.
        await options.mailer.send(compose(options.teamEmail, letter)).catch((err) => {
          log({ event: "email.failed", kind: "deletionTeam", error: String(err) });
        });
      }
    }
    return ok(toUser(asked));
  }

  async function deleteAccount(req: ApiRequest): Promise<Reply> {
    const user = await signedInUser(accounts, req, now());
    const at = now();
    const held = [...(user.cards ?? [])];
    const all = await Promise.all(
      held.map(async (cardId) => {
        const { ids } = await requests.forCard(cardId);
        return (await Promise.all(ids.map((id) => requests.get(id)))).filter((r) => r !== null);
      }),
    );
    if (all.flat().some((r) => r.paidAt && !r.paidOutAt)) {
      throw new ApiError(409, "A buyer paid for one of your tasks. Delete your account once you've been paid.");
    }
    for (const r of all.flat()) if (!r.paidAt) await requests.drop(r, at);
    for (const cardId of held) await cards.deleteCard(cardId, user.id, at);
    await erase(user, at);
    await accounts.queueRemove("deletions", user.id);
    await accounts.deleteUser(user, at);
    log({ event: "account.deleted", userId: user.id });
    return ok({});
  }

  async function route(req: ApiRequest): Promise<Reply> {
    if (req.method === "POST" && req.path === "/v1/account/deletion-requests") return ask(req);
    if (req.method === "DELETE" && req.path === "/v1/account") return deleteAccount(req);
    throw new ApiError(404, "Not found.");
  }

  return { api: answer(route, log), erase };
}
