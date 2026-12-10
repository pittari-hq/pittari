import { useEffect, useRef, useState } from "react";
import {
  Link,
  Navigate,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { Check } from "lucide-react";
import { api, IS_MOCK_MODE, type Listing } from "../api";
import { demoInstallationId, githubOwner } from "../api/mockBackend";
import { useAuth } from "../context/AuthContext";
import { FlowShell } from "../components/Shell";
import { cx, errorMessage, Loading, Title } from "../components/ui";
import { endTrip, nothingNew, useGitHubRedirect } from "../lib/github";
import { pathFor, SIGN_IN, START_PATH } from "../lib/routes";
import { GitHubMark } from "./ReposPage";

/** Why the trip to GitHub stopped, and the way back. */
function Stopped({ why }: { why: string }) {
  return (
    <FlowShell>
      <Title>{why}</Title>
      <Link
        to="/"
        className="inline-flex h-11 w-full items-center justify-center rounded-lg bg-paper px-5 text-sm font-medium text-ink hover:bg-white"
      >
        Back to your listing
      </Link>
    </FlowShell>
  );
}

/** The first page of the tab opened for GitHub. It asks for GitHub's link and goes straight there. */
export function GitHubStartPage() {
  const { id = "" } = useParams();
  const [params] = useSearchParams();
  const { user, loading } = useAuth();
  const toGitHub = useGitHubRedirect();
  const [error, setError] = useState<string | null>(null);
  const sent = useRef(false);
  const ownTab = params.get("tab") === "new";

  useEffect(() => {
    if (loading || !user || sent.current) return;
    sent.current = true;
    api
      .getListing(id)
      .then((listing) => toGitHub(listing, ownTab))
      .catch((err) => setError(errorMessage(err)));
  }, [loading, user, id, ownTab, toGitHub]);

  if (!loading && !user)
    return <Navigate to={START_PATH} state={SIGN_IN} replace />;
  if (error) return <Stopped why={error} />;
  return (
    <FlowShell>
      <Loading />
    </FlowShell>
  );
}

/** Where GitHub sends the seller back after they install the app or change its repos. */
export function GitHubCallbackPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const { user, loading } = useAuth();
  const toGitHub = useGitHubRedirect();
  const [error, setError] = useState<string | null>(null);
  const sent = useRef(false);

  const installationId = params.get("installation_id");
  const setupAction = params.get("setup_action");
  // An org member without admin rights can only request the install: nothing is connected yet.
  const requested = setupAction === "request";
  // With no installation, GitHub only confirmed who they are, to find accounts that have the app.
  const lookedUp = !installationId && params.has("code") && params.has("state");
  const finished = installationId !== null || lookedUp;

  useEffect(() => {
    if (loading || !user || !finished || requested || sent.current) return;
    sent.current = true;
    api
      .completeGitHubInstall({
        installationId,
        setupAction,
        state: params.get("state"),
        code: params.get("code"),
      })
      .then((listing) => {
        // No account with these repos has the app yet, so the seller goes on to install it.
        if (lookedUp && nothingNew(listing)) return toGitHub(listing);
        endTrip();
        // Once tasks are built, this was a change of repos: show them.
        navigate(listing.status === "ready" ? "/projects" : pathFor(listing), {
          replace: true,
        });
      })
      .catch((err) => setError(errorMessage(err)));
  }, [
    loading,
    user,
    installationId,
    finished,
    lookedUp,
    requested,
    setupAction,
    params,
    navigate,
    toGitHub,
  ]);

  if (loading) {
    return (
      <FlowShell>
        <Loading />
      </FlowShell>
    );
  }
  if (!user) return <Navigate to={START_PATH} state={SIGN_IN} replace />;

  const problem = requested
    ? "Waiting for an owner of that GitHub organization to approve"
    : !finished
      ? "GitHub didn't finish connecting"
      : error;

  if (!problem) {
    return (
      <FlowShell>
        <Loading />
      </FlowShell>
    );
  }
  return <Stopped why={problem} />;
}

/**
 * Demo only: stands in for GitHub's own "Only select repositories" screen, so the
 * flow can be tried without a GitHub App. As on GitHub, the app goes on one account at a
 * time. It hands back the same query string GitHub does.
 */
export function GitHubDemoPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const [listing, setListing] = useState<Listing | null>(null);
  const [account, setAccount] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());

  const open = (from: Listing, owner: string) => {
    const available = from.projects.filter((r) => githubOwner(r) === owner);
    const already = available.filter((r) => r.connected);
    setAccount(owner);
    setPicked(new Set((already.length ? already : available).map((r) => r.id)));
  };

  useEffect(() => {
    api.getListing(id).then(
      (loaded) => {
        setListing(loaded);
        const available = loaded.projects.filter((r) => r.onGitHub);
        const next = available.find((r) => !r.connected) ?? available[0];
        if (next) open(loaded, githubOwner(next)!);
      },
      () => navigate("/", { replace: true }),
    );
  }, [id, navigate]);

  if (!IS_MOCK_MODE) return <Navigate to="/" replace />;
  if (!listing) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-white">
        <Loading />
      </div>
    );
  }

  const accounts = [
    ...new Set(listing.projects.map(githubOwner).filter((o) => o !== null)),
  ];
  const installed = listing.github.some(
    (g) => g.accountLogin.toLowerCase() === account,
  );

  const done = () => {
    const query = new URLSearchParams({
      installation_id: demoInstallationId([...picked]),
      setup_action: installed ? "update" : "install",
      state: listing.id,
    });
    navigate(`/github/callback?${query}`);
  };

  return (
    <div className="min-h-screen bg-[#f6f8fa] px-5 py-12 font-sans text-[#1f2328]">
      <div className="mx-auto max-w-md">
        <div className="mb-6 flex items-center justify-center gap-2 text-[#1f2328]">
          <GitHubMark />
          <span className="text-sm font-semibold">GitHub</span>
          <span className="rounded-full border border-[#d1d9e0] px-2 py-0.5 text-[11px] text-[#59636e]">
            Demo
          </span>
        </div>
        <div className="rounded-md border border-[#d1d9e0] bg-white p-5">
          <h1 className="text-base font-semibold">Install Surrender AI</h1>
          {accounts.length > 1 && (
            <select
              aria-label="Account"
              value={account}
              onChange={(e) => open(listing, e.target.value)}
              className="mt-4 h-9 w-full rounded-md border border-[#d1d9e0] bg-white px-2 text-sm"
            >
              {accounts.map((owner) => (
                <option key={owner}>{owner}</option>
              ))}
            </select>
          )}
          <fieldset className="mt-4">
            <legend className="text-sm font-semibold">
              Only select repositories
            </legend>
            <div className="mt-2 divide-y divide-[#d1d9e0] rounded-md border border-[#d1d9e0]">
              {listing.projects
                .filter((r) => githubOwner(r) === account)
                .map((repo) => {
                  const checked = picked.has(repo.id);
                  return (
                    <label
                      key={repo.id}
                      className="flex cursor-pointer items-center gap-3 px-3 py-2.5 text-sm"
                    >
                      <input
                        type="checkbox"
                        className="peer sr-only"
                        checked={checked}
                        onChange={(e) => {
                          const next = new Set(picked);
                          if (e.target.checked) next.add(repo.id);
                          else next.delete(repo.id);
                          setPicked(next);
                        }}
                      />
                      <span
                        aria-hidden
                        className={cx(
                          "flex size-4 shrink-0 items-center justify-center rounded border",
                          "peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-[#0969da]",
                          checked
                            ? "border-[#0969da] bg-[#0969da] text-white"
                            : "border-[#818b98]",
                        )}
                      >
                        {checked && (
                          <Check className="size-3" strokeWidth={3} />
                        )}
                      </span>
                      <span className="min-w-0 truncate font-mono text-[13px]">
                        {repo.name}
                      </span>
                    </label>
                  );
                })}
            </div>
          </fieldset>
          <p className="mt-4 text-[13px] text-[#59636e]">
            Read access to code, issues, metadata, and pull requests
          </p>
          <button
            type="button"
            disabled={picked.size === 0}
            onClick={done}
            className="mt-4 h-9 w-full rounded-md bg-[#1f883d] text-sm font-medium text-white hover:bg-[#1a7f37] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {installed ? "Save" : "Install"}
          </button>
        </div>
      </div>
    </div>
  );
}
