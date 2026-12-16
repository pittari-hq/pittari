import { useEffect, useState } from "react";
import { Link, Navigate, NavLink } from "react-router-dom";
import { ChevronRight } from "lucide-react";
import { api, type Bounty, type MyCard } from "../api";
import { useAuth } from "../context/AuthContext";
import { AppShell } from "../components/Shell";
import { CardList } from "../components/CardList";
import {
  Command,
  CopyButton,
  cx,
  ErrorText,
  errorMessage,
  Loading,
} from "../components/ui";
import { INSTALL_COMMAND } from "../lib/cli";
import { formatUsd } from "../lib/money";
import { onboardingPath, profilePath, START_PATH } from "../lib/routes";
import { SUBMISSION_STATUS } from "./BountyPage";
import { LandingPage } from "./LandingPage";

export type ProfileTab = "cards" | "bounties";

const TABS: Array<{ id: ProfileTab; label: string; path: string }> = [
  { id: "cards", label: "Task definitions", path: "/" },
  { id: "bounties", label: "Bounties", path: "/bounties" },
];

/** "2 requests" */
const requestCountLabel = (count: number) =>
  `${count} request${count === 1 ? "" : "s"}`;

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

/** The person's cards, newest first. With none yet, the command that makes them. */
function Cards({ cards }: { cards: MyCard[] }) {
  if (cards.length === 0) {
    return (
      <div className="mx-auto max-w-[26rem] pt-6">
        <Command text={INSTALL_COMMAND} />
      </div>
    );
  }
  return (
    <CardList
      cards={cards}
      linked
      note={(card) =>
        card.requestCount > 0 && (
          <span className="rounded-full bg-fit/15 px-2 py-0.5 text-fit">
            {requestCountLabel(card.requestCount)}
          </span>
        )
      }
    />
  );
}

function Bounties() {
  const { value: bounties, error } = useLoaded(() => api.listBounties());
  return (
    <section>
      <ErrorText>{error}</ErrorText>
      {!bounties && !error && <Loading />}
      {bounties && (
        <ul className="divide-y divide-line overflow-hidden rounded-xl border border-line bg-panel">
          {bounties.map((bounty: Bounty) => (
            <li key={bounty.id}>
              <Link
                to={`/bounties/${bounty.id}`}
                className="flex items-center justify-between gap-4 px-4 py-3.5 transition-colors hover:bg-raise"
              >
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
 * The main page. Signed out, it is the landing page. Signed in, it is the person's
 * profile: their task definitions, and the bounties.
 */
export function HomePage({ tab }: { tab: ProfileTab }) {
  const { user, loading } = useAuth();
  const [cards, setCards] = useState<MyCard[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!user) return;
    let active = true;
    api
      .listMyCards()
      .then((loaded) => active && setCards(loaded))
      .catch((err) => active && setError(errorMessage(err)));
    return () => {
      active = false;
    };
  }, [user]);

  if (!user) {
    if (loading) return <div className="min-h-dvh" />;
    return tab === "cards" ? (
      <LandingPage />
    ) : (
      <Navigate to={START_PATH} replace />
    );
  }
  // The profile opens once the account is set up.
  const first = onboardingPath(user);
  if (first) return <Navigate to={first} replace />;

  return (
    <AppShell>
      <div className="flex flex-wrap items-center justify-between gap-x-8 gap-y-3">
        <h1 className="font-display text-[28px] font-semibold tracking-[-0.01em]">
          {user.username}
        </h1>
        <CopyButton
          text={window.location.origin + profilePath(user.profileId)}
          label="Copy profile link"
        />
      </div>
      <nav
        aria-label="Profile"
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
            {t.id === "cards" && !!cards?.length && (
              <span className="ml-1.5 text-dim">{cards.length}</span>
            )}
          </NavLink>
        ))}
      </nav>
      <div className="mt-6">
        {tab === "bounties" ? (
          <Bounties />
        ) : error ? (
          <ErrorText>{error}</ErrorText>
        ) : !cards ? (
          <Loading />
        ) : (
          <Cards cards={cards} />
        )}
      </div>
    </AppShell>
  );
}
