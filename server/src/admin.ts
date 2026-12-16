/**
 * What the founder does by hand, and the one page it is done from: send a buyer the data they
 * paid for, pay the seller, and delete data someone asked to have deleted.
 *
 * Only accounts whose confirmed address is on the list in `ADMIN_EMAILS` get in. Everyone else,
 * signed in or not, is told there is nothing here.
 */
import { type AccountStorage, isConfirmed, shownAs, signedInUser, type UserRecord } from "./accounts.ts";
import { compose, letters, type Mailer } from "./email.ts";
import { answer, ApiError, type ApiRequest, type Log, ok, type Reply } from "./http.ts";
import type { BuyRequest, RequestStorage } from "./requests.ts";

export interface AdminOptions {
  accounts: AccountStorage;
  requests: Pick<RequestStorage, "get" | "change">;
  /** Lowercase addresses. Empty means nobody. */
  admins: string[];
  /** Deletes every upload an account holds. */
  erase: (user: UserRecord, at: Date) => Promise<void>;
  mailer: Mailer;
  log?: Log;
  now?: () => Date;
}

export function createAdminApi(options: AdminOptions) {
  const { accounts, requests, mailer } = options;
  const log = options.log ?? (() => {});
  const now = options.now ?? (() => new Date());

  async function admin(req: ApiRequest): Promise<UserRecord> {
    const user = await signedInUser(accounts, req, now());
    // A password account could be made with anyone's address, so the address has to be proved first.
    if (!isConfirmed(user) || !options.admins.includes(user.email)) throw new ApiError(404, "Not found.");
    return user;
  }

  async function send(to: string | undefined, kind: string, email: () => ReturnType<typeof compose>) {
    if (!to) return;
    await mailer.send(email()).catch((err) => log({ event: "email.failed", kind, error: String(err) }));
  }

  async function sale(r: BuyRequest) {
    const seller = await accounts.getUser(r.ownerId);
    return {
      id: r.id,
      cardId: r.cardId,
      title: r.title,
      offerUsd: r.offerUsd,
      buyer: r.buyer,
      seller: seller ? { email: seller.email, name: shownAs(seller) } : null,
      // Where the data to send is: uploads/<this>/bundle.tar.zst in the bucket.
      uploadId: r.checks?.uploadId ?? null,
      paidAt: r.paidAt ?? null,
      deliveredAt: r.deliveredAt ?? null,
      paidOutAt: r.paidOutAt ?? null,
    };
  }

  async function queue(req: ApiRequest): Promise<Reply> {
    await admin(req);
    const paid = await Promise.all((await accounts.queueList("paid")).map((id) => requests.get(id)));
    const asked = await Promise.all((await accounts.queueList("deletions")).map((id) => accounts.getUser(id)));
    const sales = await Promise.all(paid.filter((r) => r !== null).map(sale));
    return ok({
      sales: sales.sort((a, b) => (a.paidAt ?? "").localeCompare(b.paidAt ?? "")),
      deletions: asked
        .filter((u) => u?.deletionRequestedAt)
        .map((u) => ({ userId: u!.id, email: u!.email, requestedAt: u!.deletionRequestedAt!, uploads: u!.uploads?.size ?? 0 }))
        .sort((a, b) => a.requestedAt.localeCompare(b.requestedAt)),
    });
  }

  /** Marks one step of a sale done. When both are, it leaves the queue. */
  async function step(req: ApiRequest, id: string, field: "deliveredAt" | "paidOutAt"): Promise<Reply> {
    const by = await admin(req);
    const request = await requests.get(id);
    if (!request?.paidAt) throw new ApiError(404, "Request not found.");
    const changed = request[field] ? request : await requests.change(id, { [field]: now().toISOString() }, { given: ["paidAt"] });
    if (!changed) throw new ApiError(409, "This request changed. Reload the page.");
    if (!request[field]) {
      log({ event: field === "paidOutAt" ? "request.paid_out" : "request.delivered", requestId: id, by: by.id });
      if (field === "paidOutAt") {
        const seller = await accounts.getUser(request.ownerId);
        await send(seller?.email, "paidOut", () =>
          compose(seller!.email, letters.paidOut({ title: request.title, offerUsd: request.offerUsd })),
        );
      }
    }
    if (changed.deliveredAt && changed.paidOutAt) await accounts.queueRemove("paid", id);
    return ok(await sale(changed));
  }

  async function deleted(req: ApiRequest, userId: string): Promise<Reply> {
    const by = await admin(req);
    const user = await accounts.getUser(userId);
    if (!user?.deletionRequestedAt) throw new ApiError(404, "Request not found.");
    await options.erase(user, now());
    await accounts.queueRemove("deletions", userId);
    log({ event: "data.deletion_done", userId, by: by.id });
    await send(user.email, "deletionDone", () => compose(user.email, letters.deletionDone()));
    return ok({});
  }

  async function route(req: ApiRequest): Promise<Reply> {
    const { method, path } = req;
    if (method === "GET" && path === "/v1/admin/queue") return queue(req);
    const request = /^\/v1\/admin\/requests\/(rq_[\w-]{1,64})\/(delivered|paid-out)$/.exec(path);
    if (request && method === "POST") return step(req, request[1], request[2] === "delivered" ? "deliveredAt" : "paidOutAt");
    const deletion = /^\/v1\/admin\/deletions\/(usr_[\w-]{1,64})\/done$/.exec(path);
    if (deletion && method === "POST") return deleted(req, deletion[1]);
    throw new ApiError(404, "Not found.");
  }

  return answer(route, log);
}
