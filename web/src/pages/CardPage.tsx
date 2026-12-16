import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Check } from "lucide-react";
import { api, type CardRequest, type PublicCard } from "../api";
import { useAuth } from "../context/AuthContext";
import { AppShell } from "../components/Shell";
import { TaskCard } from "../components/TaskCard";
import {
  Button,
  ConfirmDelete,
  CopyButton,
  Dialog,
  ErrorText,
  errorMessage,
  Loading,
  TextArea,
  TextField,
} from "../components/ui";
import { cardPath, profilePath } from "../lib/routes";

const DAY = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
});

/** What a buyer fills in to ask the card's owner for the task. */
function RequestForm({
  found,
  onSent,
  onClose,
}: {
  found: PublicCard;
  onSent: () => void;
  onClose: () => void;
}) {
  const { user } = useAuth();
  const [name, setName] = useState("");
  const [email, setEmail] = useState(user?.email ?? "");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.sendCardRequest(found.card.id, { name, email, message });
      onSent();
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
          maxLength={80}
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
        <TextArea
          label="Message"
          required
          maxLength={2000}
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

/** The purchase requests sent for one of the owner's cards, newest first. */
function Requests({ cardId }: { cardId: string }) {
  const [requests, setRequests] = useState<CardRequest[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api
      .listCardRequests(cardId)
      .then((loaded) => active && setRequests(loaded))
      .catch((err) => active && setError(errorMessage(err)));
    return () => {
      active = false;
    };
  }, [cardId]);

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
            <li key={request.id} className="px-4 py-3.5">
              <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5">
                <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5">
                  <span className="text-sm text-paper">{request.name}</span>
                  <a
                    href={`mailto:${request.email}`}
                    className="break-all text-[13px] text-mute underline decoration-line underline-offset-4 transition-colors hover:text-paper hover:decoration-mute"
                  >
                    {request.email}
                  </a>
                </div>
                <time
                  dateTime={request.createdAt}
                  className="shrink-0 text-[13px] text-dim"
                >
                  {DAY.format(new Date(request.createdAt))}
                </time>
              </div>
              <p className="mt-2 whitespace-pre-wrap break-words text-sm leading-relaxed text-paper/80">
                {request.message}
              </p>
            </li>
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
  const [sent, setSent] = useState(false);

  useEffect(() => {
    let active = true;
    setFound(undefined);
    setSent(false);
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
          <p
            role="status"
            className="flex h-11 items-center gap-2 text-sm text-mute"
          >
            <Check className="size-4 text-ok" aria-hidden />
            Request sent
          </p>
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

      {mine && <Requests cardId={card.id} />}

      {dialog === "request" && (
        <RequestForm
          found={found}
          onClose={() => setDialog(null)}
          onSent={() => {
            setSent(true);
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
