import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Check, Lock, Mail, X } from "lucide-react";
import {
  api,
  demo,
  REQUEST_LIMITS,
  type PublicCard,
  type SellerRequest,
} from "../api";
import { useAuth } from "../context/AuthContext";
import { CriteriaList, StatusChip } from "../components/RequestParts";
import { AppShell } from "../components/Shell";
import { TaskCard } from "../components/TaskCard";
import {
  Button,
  Command,
  Confirm,
  ConfirmDelete,
  CopyButton,
  Dialog,
  ErrorText,
  errorMessage,
  Loading,
  TextArea,
  TextButton,
  TextField,
} from "../components/ui";
import { formatUsd } from "../lib/money";
import { cardPath, profilePath } from "../lib/routes";

const DAY = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
});

const INPUT =
  "h-11 w-full rounded-lg border border-line bg-panel text-sm text-paper placeholder:text-dim focus:border-fit focus:outline-none";

/** What a buyer fills in to ask the card's owner for the task. */
function RequestForm({
  found,
  onSent,
  onClose,
}: {
  found: PublicCard;
  /** Called with the address the confirmation went to. */
  onSent: (email: string) => void;
  onClose: () => void;
}) {
  const { user } = useAuth();
  const offerId = useId();
  const [name, setName] = useState("");
  const [email, setEmail] = useState(user?.email ?? "");
  // The task's own criteria are the likeliest thing to ask for, so the form starts with them.
  const [criteria, setCriteria] = useState(() =>
    found.card.task.acceptanceCriteria.length
      ? [...found.card.task.acceptanceCriteria]
      : [""],
  );
  const [offer, setOffer] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const lines = criteria.map((line) => line.trim()).filter(Boolean);
    if (!lines.length) return setError("Add at least one criterion.");
    const dollars = offer.replace(/[$,\s]/g, "");
    const offerUsd = Number(dollars);
    if (
      !/^\d+$/.test(dollars) ||
      offerUsd < 1 ||
      offerUsd > REQUEST_LIMITS.offerUsd
    )
      return setError("Enter an offer in whole dollars, from $1 to $100,000.");
    setBusy(true);
    setError(null);
    try {
      await api.sendCardRequest(found.card.id, {
        name,
        email,
        criteria: lines,
        offerUsd,
        message,
      });
      onSent(email.trim());
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };

  return (
    <Dialog title="Ask to buy this task" onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        <TextField
          label="Name"
          autoComplete="name"
          required
          maxLength={REQUEST_LIMITS.nameLength}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <TextField
          label="Email"
          type="email"
          autoComplete="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <fieldset>
          <legend className="mb-1.5 text-[13px] text-mute">
            Acceptance criteria
          </legend>
          <div className="space-y-2">
            {criteria.map((line, i) => (
              <div key={i} className="flex gap-2">
                <input
                  aria-label={`Criterion ${i + 1}`}
                  className={INPUT + " min-w-0 px-3.5"}
                  maxLength={REQUEST_LIMITS.criterionLength}
                  value={line}
                  onChange={(e) =>
                    setCriteria(
                      criteria.map((old, at) =>
                        at === i ? e.target.value : old,
                      ),
                    )
                  }
                />
                {criteria.length > 1 && (
                  <button
                    type="button"
                    aria-label={`Remove criterion ${i + 1}`}
                    onClick={() =>
                      setCriteria(criteria.filter((_, at) => at !== i))
                    }
                    className="flex size-11 shrink-0 items-center justify-center rounded-lg text-mute transition-colors hover:bg-raise hover:text-paper"
                  >
                    <X className="size-4" aria-hidden />
                  </button>
                )}
              </div>
            ))}
          </div>
          {criteria.length < REQUEST_LIMITS.criteria && (
            <TextButton
              className="mt-2.5"
              onClick={() => setCriteria([...criteria, ""])}
            >
              Add a criterion
            </TextButton>
          )}
        </fieldset>
        <div>
          <label
            htmlFor={offerId}
            className="mb-1.5 block text-[13px] text-mute"
          >
            Offer
          </label>
          <div className="relative">
            <span
              aria-hidden
              className="pointer-events-none absolute inset-y-0 left-3.5 flex items-center text-sm text-dim"
            >
              $
            </span>
            <input
              id={offerId}
              className={INPUT + " pl-7 pr-3.5 tabular-nums"}
              inputMode="numeric"
              autoComplete="off"
              required
              maxLength={9}
              value={offer}
              onChange={(e) => setOffer(e.target.value)}
            />
          </div>
        </div>
        <TextArea
          label="Message (optional)"
          maxLength={REQUEST_LIMITS.messageLength}
          value={message}
          onChange={(e) => setMessage(e.target.value)}
        />
        <ErrorText>{error}</ErrorText>
        {/* The button says who gets what they typed. */}
        <Button type="submit" full busy={busy}>
          Send to {found.owner.username}
        </Button>
      </form>
    </Dialog>
  );
}

/** Where a request stands for the card's owner. They see "Buyer paid" until Pittari has paid them. */
function SellerStatus({ status }: { status: SellerRequest["status"] }) {
  switch (status) {
    case "open":
      return <StatusChip tone="quiet">New</StatusChip>;
    case "checked":
      return <StatusChip tone="fit">Checked</StatusChip>;
    case "accepted":
      return <StatusChip tone="ok">Accepted</StatusChip>;
    case "declined":
      return <StatusChip tone="bad">Declined</StatusChip>;
    case "paid":
    case "delivered":
      return <StatusChip tone="ok">Buyer paid</StatusChip>;
    case "paid_out":
      return <StatusChip tone="ok">Paid out</StatusChip>;
  }
}

/**
 * One request as the card's owner sees it. Until they accept, nothing of theirs has gone to the
 * buyer: the lock line and the words on the Accept button say so.
 */
function RequestRow({
  request,
  onChange,
  onChecked,
}: {
  request: SellerRequest;
  onChange: (next: SellerRequest) => void;
  /** The demo's stand-in for Pittari's check has run: the request and the card both changed. */
  onChecked: () => void;
}) {
  const [accepting, setAccepting] = useState(false);
  const [declining, setDeclining] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { buyer, offerUsd, status } = request;
  // A message from before requests had an offer can't be accepted or declined.
  const waiting =
    offerUsd !== null && (status === "open" || status === "checked");

  const act = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(errorMessage(err));
    }
    setBusy(false);
  };

  return (
    <li className="px-4 py-3.5">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5">
          <span className="text-sm text-paper">{buyer.name}</span>
          <a
            href={`mailto:${buyer.email}`}
            className="break-all text-[13px] text-mute underline decoration-line underline-offset-4 transition-colors hover:text-paper hover:decoration-mute"
          >
            {buyer.email}
          </a>
        </div>
        <div className="flex shrink-0 items-center gap-2.5">
          {offerUsd !== null && <SellerStatus status={status} />}
          <time dateTime={request.createdAt} className="text-[13px] text-dim">
            {DAY.format(new Date(request.createdAt))}
          </time>
        </div>
      </div>

      {offerUsd !== null && (
        <div className="mt-2 font-display text-2xl font-bold tabular-nums text-paper">
          {formatUsd(offerUsd)}
        </div>
      )}
      {request.criteria.length > 0 && (
        <div className="mt-3">
          <CriteriaList
            criteria={request.criteria}
            marked={request.checkedAt !== null}
          />
        </div>
      )}
      {request.message && (
        <p className="mt-3 whitespace-pre-wrap break-words text-sm leading-relaxed text-paper/80">
          {request.message}
        </p>
      )}

      {waiting && (
        <div className="mt-4 space-y-2">
          <div className="text-[13px] text-mute">
            Check on your computer · you can update your project to meet these
          </div>
          <Command text={`pittari check ${request.id}`} />
          {status === "open" && (
            <>
              <div className="pt-1.5 text-[13px] text-mute">
                Upload to accept
              </div>
              <Command text={`pittari upload --request ${request.id}`} />
              {demo && (
                <TextButton
                  className="font-mono !text-[11px]"
                  disabled={busy}
                  onClick={() =>
                    act(async () => {
                      await demo?.checkRequest(request.id);
                      onChecked();
                    })
                  }
                >
                  Demo: run Pittari's check
                </TextButton>
              )}
            </>
          )}
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 pt-2">
            <p className="flex items-center gap-1.5 text-[13px] text-mute">
              <Lock className="size-3.5" aria-hidden />
              Shared with {buyer.name} only if you accept and they pay
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="quiet"
                disabled={busy}
                onClick={() => setDeclining(true)}
              >
                Decline
              </Button>
              <Button
                className="h-auto min-h-11 py-2"
                disabled={busy || status === "open"}
                onClick={() => setAccepting(true)}
              >
                Accept {formatUsd(offerUsd)} · share with {buyer.name}
              </Button>
            </div>
          </div>
          <ErrorText>{error}</ErrorText>
        </div>
      )}

      {declining && (
        <ConfirmDelete
          title={`Decline ${buyer.name}'s offer?`}
          confirm="Decline"
          onClose={() => setDeclining(false)}
          onDelete={async () => {
            onChange(await api.declineRequest(request.id));
            setDeclining(false);
          }}
        />
      )}

      {accepting && offerUsd !== null && (
        <Confirm
          title={`Share this task with ${buyer.name}?`}
          confirm="Accept and share"
          onClose={() => setAccepting(false)}
          onConfirm={async () => {
            onChange(await api.acceptRequest(request.id));
            setAccepting(false);
          }}
        >
          <p className="text-sm text-mute">
            If {buyer.name} pays {formatUsd(offerUsd)}, Pittari sends them
            the sessions and code you uploaded for this task.
          </p>
        </Confirm>
      )}
    </li>
  );
}

/** The requests sent for one of the owner's cards, newest first. */
function Requests({
  cardId,
  onChecked,
}: {
  cardId: string;
  onChecked: () => void;
}) {
  const [requests, setRequests] = useState<SellerRequest[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    () =>
      api
        .listCardRequests(cardId)
        // The server lists them oldest first.
        .then((loaded) => [...loaded].reverse()),
    [cardId],
  );

  useEffect(() => {
    let active = true;
    load()
      .then((loaded) => active && setRequests(loaded))
      .catch((err) => active && setError(errorMessage(err)));
    return () => {
      active = false;
    };
  }, [load]);

  return (
    <section aria-labelledby="requests" className="mt-10">
      <h2 id="requests" className="mb-2.5 text-[13px] text-mute">
        Requests
        {!!requests?.length && (
          <span className="ml-1.5 text-dim">{requests.length}</span>
        )}
      </h2>
      <ErrorText>{error}</ErrorText>
      {!requests && !error && <Loading />}
      {requests?.length === 0 && (
        <p className="rounded-xl border border-dashed border-line px-4 py-6 text-center text-sm text-dim">
          No requests yet
        </p>
      )}
      {!!requests?.length && (
        <ul className="divide-y divide-line rounded-xl border border-line bg-panel">
          {requests.map((request) => (
            <RequestRow
              key={request.id}
              request={request}
              onChange={(next) =>
                setRequests(
                  requests.map((old) => (old.id === next.id ? next : old)),
                )
              }
              onChecked={() => {
                onChecked();
                void load().then(setRequests);
              }}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

/**
 * One card at full size, for anyone with its link. A visitor can request the task. The
 * card's owner gets its link, its requests and a way to delete it instead.
 */
export function CardPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const { user } = useAuth();
  const [found, setFound] = useState<PublicCard | null | undefined>(undefined);
  const [dialog, setDialog] = useState<"request" | "delete" | null>(null);
  /** The address a request's confirmation went to, once one is sent. */
  const [sent, setSent] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setFound(undefined);
    setSent(null);
    api
      .getPublicCard(id)
      .then((loaded) => active && setFound(loaded))
      .catch(() => active && setFound(null));
    return () => {
      active = false;
    };
  }, [id]);

  if (!found) {
    return (
      <AppShell>
        {found === undefined ? (
          <Loading />
        ) : (
          <h1 className="pt-16 text-center font-display text-[26px] font-semibold">
            Task definition not found
          </h1>
        )}
      </AppShell>
    );
  }

  const { card, owner } = found;
  const mine = user?.profileId === owner.profileId;

  return (
    <AppShell>
      {mine && (
        <Link
          to="/"
          className="mb-6 inline-flex items-center gap-1.5 text-[13px] text-mute transition-colors hover:text-paper"
        >
          <ArrowLeft className="size-3.5" aria-hidden />
          Task definitions
        </Link>
      )}
      <TaskCard card={card} />

      <div className="mt-5 flex flex-wrap items-center justify-between gap-4">
        <Link
          to={profilePath(owner.profileId)}
          className="text-sm text-paper underline decoration-dim underline-offset-4 transition-colors hover:decoration-paper"
        >
          {owner.username}
        </Link>
        {mine ? (
          <div className="flex items-center gap-2">
            <CopyButton
              text={window.location.origin + cardPath(card.id)}
              label="Copy link"
            />
            <Button
              variant="danger"
              size="sm"
              onClick={() => setDialog("delete")}
            >
              Delete
            </Button>
          </div>
        ) : sent ? (
          <div role="status" className="text-right">
            <p className="flex items-center justify-end gap-2 text-sm text-paper">
              <Mail className="size-4 text-ok" aria-hidden />
              Confirm by email
            </p>
            <p className="mt-0.5 break-all text-[13px] text-mute">{sent}</p>
            {demo?.latestRequestPath(card.id) && (
              <Link
                to={demo.latestRequestPath(card.id)!}
                className="mt-1 inline-block font-mono text-[11px] text-mute underline decoration-line underline-offset-4 transition-colors hover:text-paper hover:decoration-mute"
              >
                Demo: open the emailed link
              </Link>
            )}
          </div>
        ) : (
          <Button onClick={() => setDialog("request")}>
            Ask to buy this task
          </Button>
        )}
      </div>

      {card.task.acceptanceCriteria.length > 0 && (
        <section aria-labelledby="criteria" className="mt-10">
          <h2 id="criteria" className="mb-2.5 text-[13px] text-mute">
            Acceptance criteria
            <span className="ml-1.5 text-dim">
              {card.task.acceptanceCriteria.length}
            </span>
          </h2>
          <ul className="divide-y divide-line rounded-xl border border-line bg-panel">
            {card.task.acceptanceCriteria.map((criterion, i) => (
              <li
                key={i}
                className="flex gap-3 px-4 py-3 text-sm leading-relaxed text-paper/90"
              >
                <Check
                  className="mt-[3px] size-4 shrink-0 text-dim"
                  aria-hidden
                />
                {criterion}
              </li>
            ))}
          </ul>
        </section>
      )}

      {mine && (
        <Requests
          cardId={card.id}
          onChecked={() => {
            // The card is Verified now.
            void api.getPublicCard(id).then(setFound, () => {});
          }}
        />
      )}

      {dialog === "request" && (
        <RequestForm
          found={found}
          onClose={() => setDialog(null)}
          onSent={(email) => {
            setSent(email);
            setDialog(null);
          }}
        />
      )}
      {dialog === "delete" && (
        <ConfirmDelete
          title="Delete this task definition?"
          confirm="Delete task definition"
          onClose={() => setDialog(null)}
          onDelete={async () => {
            await api.deleteCard(card.id);
            navigate("/", { replace: true });
          }}
        >
          <p className="text-sm text-mute">
            Its requests and bounty submissions are deleted too.
          </p>
        </ConfirmDelete>
      )}
    </AppShell>
  );
}
