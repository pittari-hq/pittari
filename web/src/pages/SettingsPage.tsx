import { useEffect, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import { api, type DeletionReceipt } from "../api";
import { useAuth } from "../context/AuthContext";
import { AppShell } from "../components/Shell";
import { Button, ConfirmDelete, Loading, TextField } from "../components/ui";
import { START_PATH } from "../lib/routes";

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

        <div className="mt-7 flex items-center justify-between gap-4 rounded-xl border border-line bg-panel px-4 py-3.5 text-sm">
          <span className="text-mute">Account</span>
          <span className="truncate text-paper">{user.email}</span>
        </div>

        <div className="mt-9">
          <DangerZone />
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
        <p className="mt-2 font-mono text-[13px] text-mute">
          Receipt ID {receipt.receiptId}
        </p>
      </div>
    </AppShell>
  );
}
