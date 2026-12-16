import { useEffect, useState, type ReactNode } from "react";
import { Link, Navigate } from "react-router-dom";
import {
  api,
  type AdminDeletion,
  type AdminQueue,
  type AdminSale,
} from "../api";
import { useAuth } from "../context/AuthContext";
import { AppShell } from "../components/Shell";
import {
  Button,
  ConfirmDelete,
  CopyButton,
  ErrorText,
  errorMessage,
  Loading,
} from "../components/ui";
import { formatUsd } from "../lib/money";
import { cardPath, START_PATH } from "../lib/routes";

const DAY = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
});
const day = (at: string) => DAY.format(new Date(at));

const TH = "px-3 py-2.5 text-left font-normal text-mute";
const TD = "px-3 py-3 align-top";

function Person({ name, email }: { name: string; email: string }) {
  return (
    <>
      <div className="text-paper">{name}</div>
      <a
        href={`mailto:${email}`}
        className="break-all text-[13px] text-mute underline decoration-line underline-offset-4 transition-colors hover:text-paper hover:decoration-mute"
      >
        {email}
      </a>
    </>
  );
}

/** A step of a sale: its button until it is done, then the day it was. */
function StepCell({
  at,
  onMark,
  children,
}: {
  at: string | null;
  onMark: () => Promise<void>;
  children: ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (at) return <time dateTime={at}>{day(at)}</time>;
  return (
    <>
      <Button
        variant="quiet"
        size="sm"
        busy={busy}
        className="whitespace-nowrap"
        onClick={() => {
          setBusy(true);
          setError(null);
          onMark().catch((err) => {
            setError(errorMessage(err));
            setBusy(false);
          });
        }}
      >
        {children}
      </Button>
      <ErrorText>{error}</ErrorText>
    </>
  );
}

function Empty({ children }: { children: ReactNode }) {
  return (
    <p className="rounded-xl border border-dashed border-line px-4 py-6 text-center text-sm text-dim">
      {children}
    </p>
  );
}

const TABLE =
  "overflow-x-auto rounded-xl border border-line bg-panel text-sm [&_tbody_tr]:border-t [&_tbody_tr]:border-line";

function Sales({
  sales,
  onChange,
}: {
  sales: AdminSale[];
  onChange: (next: AdminSale) => void;
}) {
  return (
    <section aria-labelledby="sales">
      <h2 id="sales" className="mb-2.5 text-[13px] text-mute">
        Sales
        {sales.length > 0 && (
          <span className="ml-1.5 text-dim">{sales.length}</span>
        )}
      </h2>
      {sales.length === 0 ? (
        <Empty>No sales waiting</Empty>
      ) : (
        <div className={TABLE}>
          <table className="w-full">
            <thead>
              <tr>
                <th className={TH}>Task</th>
                <th className={TH}>Buyer</th>
                <th className={TH}>Seller</th>
                <th className={TH}>Offer</th>
                <th className={TH}>Upload</th>
                <th className={TH}>Delivered</th>
                <th className={TH}>Paid out</th>
              </tr>
            </thead>
            <tbody>
              {sales.map((sale) => (
                <tr key={sale.id}>
                  <td className={TD}>
                    <Link
                      to={cardPath(sale.cardId)}
                      className="text-paper underline decoration-dim underline-offset-4 transition-colors hover:decoration-paper"
                    >
                      {sale.title}
                    </Link>
                  </td>
                  <td className={TD}>
                    <Person {...sale.buyer} />
                  </td>
                  <td className={TD}>
                    {sale.seller ? <Person {...sale.seller} /> : "–"}
                  </td>
                  <td className={TD + " tabular-nums text-paper"}>
                    {formatUsd(sale.offerUsd)}
                  </td>
                  <td className={TD}>
                    {sale.uploadId ? (
                      <div className="flex items-center gap-2">
                        <code className="font-mono text-[13px] text-paper">
                          {sale.uploadId}
                        </code>
                        <CopyButton
                          text={sale.uploadId}
                          label="Copy upload ID"
                          iconOnly
                        />
                      </div>
                    ) : (
                      "–"
                    )}
                  </td>
                  <td className={TD}>
                    <StepCell
                      at={sale.deliveredAt}
                      onMark={async () =>
                        onChange(await api.markSaleDelivered(sale.id))
                      }
                    >
                      Mark delivered
                    </StepCell>
                  </td>
                  <td className={TD}>
                    <StepCell
                      at={sale.paidOutAt}
                      onMark={async () =>
                        onChange(await api.markSalePaidOut(sale.id))
                      }
                    >
                      Mark paid out
                    </StepCell>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Deletions({
  deletions,
  onDone,
}: {
  deletions: AdminDeletion[];
  onDone: (userId: string) => void;
}) {
  const [asking, setAsking] = useState<AdminDeletion | null>(null);
  return (
    <section aria-labelledby="deletions" className="mt-10">
      <h2 id="deletions" className="mb-2.5 text-[13px] text-mute">
        Deletions
        {deletions.length > 0 && (
          <span className="ml-1.5 text-dim">{deletions.length}</span>
        )}
      </h2>
      {deletions.length === 0 ? (
        <Empty>No deletion requests</Empty>
      ) : (
        <div className={TABLE}>
          <table className="w-full">
            <thead>
              <tr>
                <th className={TH}>Email</th>
                <th className={TH}>Requested</th>
                <th className={TH}>Uploads</th>
                <th className={TH} />
              </tr>
            </thead>
            <tbody>
              {deletions.map((row) => (
                <tr key={row.userId}>
                  <td className={TD + " break-all text-paper"}>{row.email}</td>
                  <td className={TD}>
                    <time dateTime={row.requestedAt}>
                      {day(row.requestedAt)}
                    </time>
                  </td>
                  <td className={TD + " tabular-nums"}>{row.uploads}</td>
                  <td className={TD + " text-right"}>
                    <Button
                      variant="danger"
                      size="sm"
                      className="whitespace-nowrap"
                      onClick={() => setAsking(row)}
                    >
                      Delete data
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {asking && (
        <ConfirmDelete
          title="Delete this account's data?"
          confirm="Delete data"
          onClose={() => setAsking(null)}
          onDelete={async () => {
            await api.finishDataDeletion(asking.userId);
            onDone(asking.userId);
            setAsking(null);
          }}
        >
          <p className="break-all text-sm text-mute">{asking.email}</p>
        </ConfirmDelete>
      )}
    </section>
  );
}

/**
 * What the founder does by hand: send a buyer what they paid for, pay the seller, and delete
 * data someone asked to have deleted. To anyone else this page doesn't exist.
 */
export function AdminPage() {
  const { user, loading } = useAuth();
  // Undefined while loading, null when the server says there is nothing here.
  const [queue, setQueue] = useState<AdminQueue | null | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const userId = user?.id;

  useEffect(() => {
    if (!userId) return;
    let active = true;
    api
      .getAdminQueue()
      .then((loaded) => active && setQueue(loaded))
      .catch((err) => active && setError(errorMessage(err)));
    return () => {
      active = false;
    };
  }, [userId]);

  if (!loading && !user) return <Navigate to={START_PATH} replace />;
  if (queue === null) {
    return (
      <AppShell>
        <h1 className="pt-16 text-center font-display text-[26px] font-semibold">
          Page not found
        </h1>
      </AppShell>
    );
  }
  if (!queue) {
    return (
      <AppShell>
        {error ? <ErrorText>{error}</ErrorText> : <Loading />}
      </AppShell>
    );
  }

  return (
    <AppShell>
      <h1 className="font-display text-[28px] font-semibold tracking-[-0.01em]">
        Admin
      </h1>
      <div className="mt-8">
        <Sales
          sales={queue.sales}
          onChange={(next) =>
            setQueue({
              ...queue,
              sales: queue.sales.map((old) =>
                old.id === next.id ? next : old,
              ),
            })
          }
        />
        <Deletions
          deletions={queue.deletions}
          onDone={(doneId) =>
            setQueue({
              ...queue,
              deletions: queue.deletions.filter((d) => d.userId !== doneId),
            })
          }
        />
      </div>
    </AppShell>
  );
}
