import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import { api, type BuyerRequest } from "../api";
import { CriteriaList, StatusChip } from "../components/RequestParts";
import { AppShell } from "../components/Shell";
import { VerifiedMark } from "../components/TaskCard";
import { Button, cx, ErrorText, errorMessage, Loading } from "../components/ui";
import { formatUsd } from "../lib/money";
import { cardPath } from "../lib/routes";

/** The request this tab left to pay for. Back from the payment page, it is checked on a few times. */
const PAYING_KEY = "pittari_paying";
/** Stripe tells the server about a payment a second or two after it sends the buyer back. */
const POLLS = 4;
const POLL_MS = 1500;

/** How many of the four steps a request has reached. */
const REACHED: Record<BuyerRequest["status"], number> = {
  unconfirmed: 0,
  open: 1,
  declined: 1,
  accepted: 2,
  paid: 3,
  delivered: 4,
};

function Step({
  at,
  reached,
  children,
}: {
  at: number;
  reached: number;
  children: ReactNode;
}) {
  const done = at <= reached;
  return (
    <li
      aria-current={at === reached ? "step" : undefined}
      className="min-w-0 flex-1"
    >
      <div
        aria-hidden
        className={cx("h-1 rounded-full", done ? "bg-ok" : "bg-line")}
      />
      <div className={cx("mt-2 text-[13px]", done ? "text-paper" : "text-dim")}>
        {children}
      </div>
    </li>
  );
}

const ROW = "flex items-center justify-between gap-4 px-4 py-3.5";

/**
 * A buyer's own page for one request, behind the link in their email. Opening it confirms the
 * request. It shows what they asked for, where it stands, and the way to pay once the seller
 * has accepted. Nothing about the work shows before then.
 */
export function RequestPage() {
  const { token = "" } = useParams();
  const { pathname } = useLocation();
  // Undefined while loading, null when the link leads nowhere.
  const [request, setRequest] = useState<BuyerRequest | null | undefined>(
    undefined,
  );
  const [error, setError] = useState<string | null>(null);
  const [paying, setPaying] = useState(false);
  const opened = useRef<string | null>(null);

  useEffect(() => {
    // Once per link, also when React runs effects twice in development.
    if (opened.current === token) return;
    opened.current = token;
    setRequest(undefined);
    setError(null);
    api
      .confirmBuyerRequest(token)
      .then(setRequest)
      .catch((err) => {
        setError(errorMessage(err));
        setRequest(null);
      });
  }, [token]);

  const status = request?.status;
  useEffect(() => {
    if (sessionStorage.getItem(PAYING_KEY) !== token) return;
    if (status !== "accepted") {
      if (status) sessionStorage.removeItem(PAYING_KEY);
      return;
    }
    let tries = 0;
    const timer = setInterval(() => {
      tries += 1;
      if (tries >= POLLS) {
        clearInterval(timer);
        sessionStorage.removeItem(PAYING_KEY);
      }
      void api
        .getBuyerRequest(token)
        .then((next) => next && setRequest(next))
        .catch(() => {});
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [token, status]);

  const pay = async () => {
    setPaying(true);
    setError(null);
    try {
      const { url } = await api.startCheckout(token);
      sessionStorage.setItem(PAYING_KEY, token);
      const to = new URL(url, window.location.href);
      if (to.origin !== window.location.origin || to.pathname !== pathname) {
        window.location.assign(url);
        return;
      }
      // The demo has no payment page to visit: it comes straight back here.
      const next = await api.getBuyerRequest(token);
      if (next) setRequest(next);
    } catch (err) {
      setError(errorMessage(err));
    }
    setPaying(false);
  };

  if (!request) {
    return (
      <AppShell>
        {request === undefined ? (
          <Loading />
        ) : (
          // Anything but "no such request" is said in the server's own words.
          <h1
            role={error ? "alert" : undefined}
            className="pt-16 text-center font-display text-[26px] font-semibold"
          >
            {error ?? "Request not found"}
          </h1>
        )}
      </AppShell>
    );
  }

  const reached = REACHED[request.status];
  return (
    <AppShell>
      <div className="mx-auto max-w-xl">
        <div className="flex items-start justify-between gap-4">
          <h1 className="text-pretty font-display text-[26px] font-semibold leading-[1.15] tracking-[-0.01em]">
            {request.cardId ? (
              <Link
                to={cardPath(request.cardId)}
                className="underline decoration-dim underline-offset-4 transition-colors hover:decoration-paper"
              >
                {request.title}
              </Link>
            ) : (
              request.title
            )}
          </h1>
          {request.verified && (
            <VerifiedMark
              verified
              className="mt-1.5 px-2.5 py-1.5 text-[10px]"
            />
          )}
        </div>

        <dl className="mt-7 divide-y divide-line rounded-xl border border-line bg-panel text-sm">
          {request.seller && (
            <div className={ROW}>
              <dt className="text-mute">Seller</dt>
              <dd className="truncate text-paper">{request.seller}</dd>
            </div>
          )}
          <div className={ROW}>
            <dt className="text-mute">Your offer</dt>
            <dd className="tabular-nums text-paper">
              {formatUsd(request.offerUsd)}
            </dd>
          </div>
          {request.status === "declined" && (
            <div className={ROW}>
              <dt className="text-mute">Status</dt>
              <dd>
                <StatusChip tone="bad">Declined</StatusChip>
              </dd>
            </div>
          )}
        </dl>

        {request.status !== "declined" && (
          <ol aria-label="Status" className="mt-7 flex gap-2">
            <Step at={1} reached={reached}>
              Sent
            </Step>
            <Step at={2} reached={reached}>
              Accepted
            </Step>
            <Step at={3} reached={reached}>
              Paid
            </Step>
            <Step at={4} reached={reached}>
              Delivered
            </Step>
          </ol>
        )}

        <section aria-labelledby="your-criteria" className="mt-9">
          <h2 id="your-criteria" className="mb-2.5 text-[13px] text-mute">
            Your criteria
          </h2>
          {/* What Pittari's check found shows only once the seller has accepted. */}
          <CriteriaList
            criteria={request.criteria}
            marked={reached >= 2}
            framed
          />
        </section>

        {request.canPay && (
          <Button full busy={paying} className="mt-6" onClick={pay}>
            Pay {formatUsd(request.offerUsd)}
          </Button>
        )}
        <div className="mt-3">
          <ErrorText>{error}</ErrorText>
        </div>

        {request.message && (
          <section aria-labelledby="your-message" className="mt-9">
            <h2 id="your-message" className="mb-2.5 text-[13px] text-mute">
              Your message
            </h2>
            <p className="whitespace-pre-wrap break-words rounded-xl border border-line bg-panel px-4 py-3 text-sm leading-relaxed text-paper/80">
              {request.message}
            </p>
          </section>
        )}
      </div>
    </AppShell>
  );
}
