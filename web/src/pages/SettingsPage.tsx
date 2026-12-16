import { useEffect, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { ArrowLeft, Check } from "lucide-react";
import { api, demo, type DeletionReceipt, type User } from "../api";
import { useAuth } from "../context/AuthContext";
import { AppShell } from "../components/Shell";
import {
  Button,
  Confirm,
  ConfirmDelete,
  ErrorText,
  errorMessage,
  Loading,
  TextButton,
  TextField,
} from "../components/ui";
import { START_PATH } from "../lib/routes";

const DAY = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
});

/** The address the account signs in with, and a way to confirm it while that is still to do. */
function Account({ user }: { user: User }) {
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const demoLink = sent ? demo?.emailConfirmationPath() : null;

  return (
    <>
      <div className="mt-7 divide-y divide-line rounded-xl border border-line bg-panel text-sm">
        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
          <span className="text-mute">Account</span>
          <span className="truncate text-paper">{user.email}</span>
        </div>
        {!user.emailConfirmed && (
          <div className="flex min-h-[3.25rem] items-center justify-between gap-4 px-4 py-2.5">
            <span className="text-paper">Confirm your email</span>
            {sent ? (
              <span
                role="status"
                className="flex items-center gap-1.5 text-[13px] text-mute"
              >
                <Check className="size-3.5 text-ok" aria-hidden />
                Link sent
              </span>
            ) : (
              <Button
                variant="quiet"
                size="sm"
                busy={busy}
                onClick={() => {
                  setBusy(true);
                  setError(null);
                  api
                    .sendEmailConfirmation()
                    .then(() => setSent(true))
                    .catch((err) => setError(errorMessage(err)))
                    .finally(() => setBusy(false));
                }}
              >
                Send link
              </Button>
            )}
          </div>
        )}
      </div>
      <div className="mt-2 empty:hidden">
        <ErrorText>{error}</ErrorText>
        {demoLink && (
          <Link
            to={demoLink}
            className="font-mono text-[11px] text-mute underline decoration-line underline-offset-4 transition-colors hover:text-paper hover:decoration-mute"
          >
            Demo: open the emailed link
          </Link>
        )}
      </div>
    </>
  );
}

/**
 * Asks Pittari to delete the sessions and code the account sent. It is done by hand within 30
 * days, so afterwards this shows the day it was asked for.
 */
function DataDeletion({ user }: { user: User }) {
  const { refreshUser } = useAuth();
  const [open, setOpen] = useState(false);

  if (user.deletionRequestedAt) {
    return (
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 text-[13px]">
        <span className="text-mute">Data deletion</span>
        <span className="text-dim">
          Requested {DAY.format(new Date(user.deletionRequestedAt))} · within 30
          days
        </span>
      </div>
    );
  }
  return (
    <>
      <TextButton onClick={() => setOpen(true)}>
        Request data deletion
      </TextButton>
      {open && (
        <Confirm
          variant="danger"
          title="Request data deletion?"
          confirm="Request deletion"
          onClose={() => setOpen(false)}
          onConfirm={async () => {
            await api.requestDataDeletion();
            await refreshUser();
            setOpen(false);
          }}
        >
          <p className="text-sm text-mute">
            Pittari deletes the sessions and code you sent within 30 days. Your
            task definitions stay, without their Verified mark.
          </p>
        </Confirm>
      )}
    </>
  );
}

const DELETE_ACCOUNT = "delete my account";

function DangerZone() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");

  return (
    <section aria-labelledby="danger-zone">
      <h2 id="danger-zone" className="mb-2.5 text-[13px] text-bad">
        Danger zone
      </h2>
      <div className="flex flex-col gap-4 rounded-xl border border-bad/40 bg-bad/5 px-4 py-4 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-sm text-mute">
          Your account, task definitions and requests will be deleted.
        </p>
        <Button
          variant="danger"
          className="shrink-0"
          onClick={() => {
            setTyped("");
            setOpen(true);
          }}
        >
          Delete my account
        </Button>
      </div>
      {open && (
        <ConfirmDelete
          title="Delete your account?"
          confirm="Delete my account"
          disabled={typed.trim().toLowerCase() !== DELETE_ACCOUNT}
          onClose={() => setOpen(false)}
          onDelete={async () => {
            const receipt = await api.deleteAccount();
            // That page signs this browser out once it is showing.
            navigate("/deleted", { replace: true, state: receipt });
          }}
        >
          <p className="text-sm text-mute">
            This permanently deletes your account, task definitions and
            requests.
          </p>
          <TextField
            label={`Type "${DELETE_ACCOUNT}" to confirm`}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            autoFocus
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
          />
        </ConfirmDelete>
      )}
    </section>
  );
}

/** The rarely needed things, kept off the main page. Reached from the menu at the top right. */
export function SettingsPage() {
  const { user, loading } = useAuth();

  if (!loading && !user) return <Navigate to={START_PATH} replace />;
  if (!user) {
    return (
      <AppShell>
        <Loading />
      </AppShell>
    );
  }

  return (
    <AppShell>
      <div className="mx-auto max-w-xl">
        <Link
          to="/"
          className="inline-flex items-center gap-1.5 text-[13px] text-mute transition-colors hover:text-paper"
        >
          <ArrowLeft className="size-3.5" aria-hidden />
          Back
        </Link>
        <h1 className="mt-6 font-display text-[28px] font-semibold tracking-[-0.01em]">
          Settings
        </h1>

        <Account user={user} />

        <div className="mt-9">
          <DangerZone />
        </div>
        <div className="mt-5 px-1">
          <DataDeletion user={user} />
        </div>
      </div>
    </AppShell>
  );
}

/** Where a deleted account ends up, with its receipt. */
export function DeletedPage() {
  const receipt = useLocation().state as DeletionReceipt | null;
  const { refreshUser } = useAuth();

  useEffect(() => {
    if (receipt) void refreshUser();
  }, [receipt, refreshUser]);

  if (!receipt) return <Navigate to="/" replace />;
  return (
    <AppShell account={false}>
      <div className="mx-auto max-w-sm pt-16 text-center">
        <h1 className="font-display text-[26px] font-semibold">
          Account deleted
        </h1>
        {/* The server sends no receipt. The demo makes one up. */}
        {receipt.receiptId && (
          <p className="mt-2 font-mono text-[13px] text-mute">
            Receipt ID {receipt.receiptId}
          </p>
        )}
      </div>
    </AppShell>
  );
}
