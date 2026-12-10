import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link, Navigate, NavLink, useNavigate } from "react-router-dom";
import { ChevronRight } from "lucide-react";
import { api, type Bounty, type Listing } from "../api";
import { useAuth } from "../context/AuthContext";
import { ProjectList } from "../components/ProjectList";
import { AppShell } from "../components/Shell";
import { TaskTable } from "../components/TaskTable";
import {
  Button,
  cx,
  Dialog,
  ErrorText,
  errorMessage,
  Loading,
  TextButton,
} from "../components/ui";
import { useOnReturn, useOpenGitHub } from "../lib/github";
import { addRanges, formatUsd, formatUsdRange } from "../lib/money";
import { myProjects, newestFirst } from "../lib/projects";
import { pathFor, SIGN_IN, START_PATH } from "../lib/routes";
import { SUBMISSION_STATUS } from "./BountyPage";
import { LandingPage } from "./LandingPage";
import { chooseLabel } from "./ReposPage";
import { UploadPrompt } from "./StartPage";

export type ListingType = "tasks" | "projects" | "bounties";

const TABS: Array<{ id: ListingType; label: string; path: string }> = [
  { id: "tasks", label: "Tasks", path: "/" },
  { id: "projects", label: "Projects", path: "/projects" },
  { id: "bounties", label: "Bounties", path: "/bounties" },
];

export const BOUNTIES_INTRO =
  "Frontier tasks. Submit a solution and get paid immediately when the solution is verified.";

const LIST =
  "divide-y divide-line overflow-hidden rounded-xl border border-line bg-panel";
const ROW =
  "flex items-center justify-between gap-4 px-4 py-3.5 transition-colors hover:bg-raise";

/** Loads once and keeps the error, so each tab only says what to draw. */
function useLoaded<T>(load: () => Promise<T>) {
  const [value, setValue] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    load()
      .then((loaded) => active && setValue(loaded))
      .catch((err) => active && setError(errorMessage(err)));
    return () => {
      active = false;
    };
    // Each tab loads one fixed thing, once.
  }, []);
  return { value, error };
}

/** One thing to do, in place of a list that has nothing in it yet. */
function EmptyTab({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="mx-auto max-w-[26rem] pt-6">
      <h2 className="mb-5 font-display text-xl font-semibold text-paper">
        {title}
      </h2>
      {children}
    </div>
  );
}

function UploadFirst() {
  return (
    <EmptyTab title="Upload your AI coding sessions">
      <UploadPrompt />
    </EmptyTab>
  );
}

/**
 * Every task built from the seller's uploads, in one table. Before there are any,
 * the next thing to do: upload, connect repos, or wait for tasks to be built.
 */
function Tasks({
  listings,
  onChange,
}: {
  listings: Listing[];
  onChange: (listing: Listing) => void;
}) {
  const [error, setError] = useState<string | null>(null);
  const built = listings.filter((l) => l.status === "ready");
  const [newest] = newestFirst(listings);

  if (!newest) return <UploadFirst />;
  if (built.length === 0) {
    const building = newest.status === "processing";
    return (
      <EmptyTab title={building ? "Building tasks" : "Connect your repos"}>
        <Link
          to={pathFor(newest)}
          className="inline-flex h-11 w-full items-center justify-center rounded-lg bg-paper px-5 text-sm font-medium text-ink transition-colors hover:bg-white"
        >
          {building ? "View progress" : "Choose repos"}
        </Link>
      </EmptyTab>
    );
  }

  return (
    <div className="space-y-4">
      <ErrorText>{error}</ErrorText>
      <TaskTable
        tasks={built.flatMap((l) => l.tasks)}
        samples={built.flatMap((l) => l.buyerSamples)}
        onList={(task, listed) => {
          const owner = built.find((l) => l.tasks.includes(task));
          if (!owner) return;
          setError(null);
          api
            .setTaskListed(owner.id, task.id, listed)
            .then(onChange, (err) => setError(errorMessage(err)));
        }}
      />
    </div>
  );
}

/** Every repo or folder the seller has uploaded, and the way to connect their repos. */
function Projects({
  listings,
  onChange,
}: {
  listings: Listing[];
  onChange: (listing: Listing) => void;
}) {
  const navigate = useNavigate();
  const projects = myProjects(listings);
  const newest = newestFirst(listings);
  const target =
    newest.find((l) => l.projects.some((p) => p.connected)) ?? newest[0];
  const openGitHub = useOpenGitHub();

  // Repos can be added or removed on GitHub itself. Loading the upload picks that up.
  const targetId = target?.id;
  const refresh = useCallback(() => {
    if (targetId) api.getListing(targetId).then(onChange, () => undefined);
  }, [targetId, onChange]);
  useEffect(refresh, [refresh]);
  useOnReturn(refresh);

  if (!target) return <UploadFirst />;

  const choose = () => {
    // An upload still being set up chooses its repos in that flow.
    if (target.status === "pending_repos") navigate(pathFor(target));
    else openGitHub(target);
  };

  return (
    <section>
      {projects.some((p) => p.onGitHub) && (
        <div className="mb-2.5 flex justify-end">
          {projects.some((p) => p.connected) ? (
            <TextButton onClick={choose}>
              {chooseLabel(projects.filter((p) => p.onGitHub))}
            </TextButton>
          ) : (
            <Button size="sm" onClick={choose}>
              Choose repos on GitHub
            </Button>
          )}
        </div>
      )}
      <ProjectList projects={projects} />
    </section>
  );
}

function Bounties() {
  const { value: bounties, error } = useLoaded(() => api.listBounties());
  return (
    <section>
      <p className="mb-5 text-sm text-mute">{BOUNTIES_INTRO}</p>
      <ErrorText>{error}</ErrorText>
      {!bounties && !error && <Loading />}
      {bounties && (
        <ul className={LIST}>
          {bounties.map((bounty: Bounty) => (
            <li key={bounty.id}>
              <Link to={`/bounties/${bounty.id}`} className={ROW}>
                <div>
                  <div className="text-sm text-paper">{bounty.title}</div>
                  <div className="mt-0.5 text-[13px] text-mute">
                    {bounty.field}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-3">
                  {bounty.submission && (
                    <span
                      className={cx(
                        "text-[13px]",
                        SUBMISSION_STATUS[bounty.submission.status].className,
                      )}
                    >
                      {SUBMISSION_STATUS[bounty.submission.status].label}
                    </span>
                  )}
                  <span className="font-mono text-[13px] tabular-nums text-paper">
                    {formatUsd(bounty.rewardUsd)}
                  </span>
                  <ChevronRight className="size-4 text-dim" aria-hidden />
                </div>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/**
 * The main page. Signed out, it is the landing page. Signed in, it is your
 * listings: one tab per listing type, with your tasks first.
 */
export function HomePage({ tab }: { tab: ListingType }) {
  const { user, loading } = useAuth();
  const [listings, setListings] = useState<Listing[] | null>(null);
  const [uploading, setUploading] = useState(false);
  const update = useCallback(
    (next: Listing) =>
      setListings(
        (current) => current?.map((l) => (l.id === next.id ? next : l)) ?? null,
      ),
    [],
  );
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

  if (!user) {
    if (loading) return <div className="min-h-dvh" />;
    return tab === "tasks" ? (
      <LandingPage />
    ) : (
      <Navigate to={START_PATH} state={SIGN_IN} replace />
    );
  }

  const built = (listings ?? []).filter((l) => l.status === "ready");
  const taskCount = built.reduce((sum, l) => sum + l.tasks.length, 0);
  const counts: Partial<Record<ListingType, number>> = {
    tasks: taskCount,
    projects: myProjects(listings ?? []).length,
  };

  return (
    <AppShell>
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between sm:gap-8">
        <h1 className="font-display text-[28px] font-semibold tracking-[-0.01em]">
          Your listings
        </h1>
        <div className="flex items-center gap-6">
          {taskCount > 0 && (
            <div className="sm:text-right">
              <div className="whitespace-nowrap font-display text-xl font-semibold tabular-nums">
                {formatUsdRange(addRanges(built.map((l) => l.estimate)))}
              </div>
              <div className="text-[13px] text-mute">Estimated earnings</div>
            </div>
          )}
          {/* Until a first upload has its repos, the tab itself says what to do next. */}
          {listings?.some((l) => l.status !== "pending_repos") && (
            <Button onClick={() => setUploading(true)}>
              Create more listings
            </Button>
          )}
        </div>
      </div>
      {uploading && (
        <Dialog
          title="Upload your AI coding sessions"
          onClose={() => setUploading(false)}
        >
          <UploadPrompt />
        </Dialog>
      )}
      <nav
        aria-label="Listing types"
        className="mt-8 flex gap-5 border-b border-line sm:gap-6"
      >
        {TABS.map((t) => (
          <NavLink
            key={t.id}
            to={t.path}
            end
            className={({ isActive }) =>
              cx(
                "-mb-px border-b-2 pb-3 text-sm transition-colors",
                isActive
                  ? "border-paper text-paper"
                  : "border-transparent text-mute hover:text-paper",
              )
            }
          >
            {t.label}
            {!!counts[t.id] && (
              <span className="ml-1.5 text-dim">{counts[t.id]}</span>
            )}
          </NavLink>
        ))}
      </nav>
      <div className="mt-6">
        {tab === "bounties" ? (
          <Bounties />
        ) : error ? (
          <ErrorText>{error}</ErrorText>
        ) : !listings ? (
          <Loading />
        ) : tab === "projects" ? (
          <Projects listings={listings} onChange={update} />
        ) : (
          <Tasks listings={listings} onChange={update} />
        )}
      </div>
    </AppShell>
  );
}
