import { useEffect, useState, type ReactNode } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import { api, type DeletionReceipt, type Listing, type Project } from "../api";
import { useAuth } from "../context/AuthContext";
import { ProjectList } from "../components/ProjectList";
import { AppShell } from "../components/Shell";
import {
  Button,
  Dialog,
  ErrorText,
  errorMessage,
  Loading,
  TextButton,
  TextField,
} from "../components/ui";
import { myProjects } from "../lib/projects";
import { SIGN_IN, START_PATH } from "../lib/routes";

/** Asks before deleting something for good. `disabled` holds the button back until it's confirmed. */
function ConfirmDelete({
  title,
  confirm,
  disabled,
  onDelete,
  onClose,
  children,
}: {
  title: string;
  confirm: string;
  disabled?: boolean;
  onDelete: () => Promise<void>;
  onClose: () => void;
  children: ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  return (
    <Dialog title={title} onClose={onClose}>
      <form
        className="space-y-5"
        onSubmit={(e) => {
          e.preventDefault();
          if (disabled || busy) return;
          setBusy(true);
          setError(null);
          onDelete().catch((err) => {
            setError(errorMessage(err));
            setBusy(false);
          });
        }}
      >
        {children}
        <ErrorText>{error}</ErrorText>
        <div className="flex gap-2">
          <Button variant="quiet" full onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="submit"
            variant="danger"
            full
            busy={busy}
            disabled={disabled}
          >
            {confirm}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function Projects({
  projects,
  onDeleted,
}: {
  projects: Project[];
  onDeleted: () => Promise<void>;
}) {
  const [deleting, setDeleting] = useState<Project | null>(null);
  return (
    <section aria-labelledby="projects">
      <h2 id="projects" className="mb-2.5 text-[13px] text-mute">
        Projects
      </h2>
      <ProjectList
        projects={projects}
        action={(project) => (
          <TextButton
            aria-label={`Delete ${project.name}`}
            onClick={() => setDeleting(project)}
          >
            Delete
          </TextButton>
        )}
      />
      {deleting && (
        <ConfirmDelete
          title="Delete this project from Surrender AI?"
          confirm="Delete project"
          onClose={() => setDeleting(null)}
          onDelete={async () => {
            await api.deleteProject(deleting.id);
            await onDeleted();
            setDeleting(null);
          }}
        >
          <div className="break-words font-mono text-[13.5px] text-paper">
            {deleting.name}
          </div>
          <p className="text-sm text-mute">
            Permanently deletes its sessions, tasks, bounty submissions and
            everything copied from its repo. Buyers keep their licenses.
          </p>
        </ConfirmDelete>
      )}
    </section>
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
          Your account and all listings and data associated with it will be
          deleted.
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
            This permanently deletes your account, listings, and data. Buyers
            keep their licenses.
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
  const [listings, setListings] = useState<Listing[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!user) return;
    let active = true;
    api
      .listMyListings()
      .then((loaded) => active && setListings(loaded))
      .catch((err) => active && setError(errorMessage(err)));
    return () => {
      active = false;
    };
  }, [user]);

  if (!loading && !user)
    return <Navigate to={START_PATH} state={SIGN_IN} replace />;
  if (!user || (!listings && !error)) {
    return (
      <AppShell>
        <Loading />
      </AppShell>
    );
  }

  const projects = myProjects(listings ?? []);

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

        <div className="mt-9 space-y-9">
          <ErrorText>{error}</ErrorText>
          {projects.length > 0 && (
            <Projects
              projects={projects}
              onDeleted={async () => setListings(await api.listMyListings())}
            />
          )}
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
