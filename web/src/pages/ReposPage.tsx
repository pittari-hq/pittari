import { useCallback, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, type Project } from "../api";
import { useListing } from "../hooks/useListing";
import { ProjectList } from "../components/ProjectList";
import { FlowShell } from "../components/Shell";
import {
  Button,
  Dialog,
  ErrorText,
  errorMessage,
  Loading,
  Title,
} from "../components/ui";
import { useOnReturn, useOpenGitHub } from "../lib/github";
import { formatUsdRange } from "../lib/money";
import { pathForStage } from "../lib/routes";

export function GitHubMark() {
  return (
    <svg viewBox="0 0 16 16" className="size-[18px] fill-current" aria-hidden>
      <path d="M8 0a8 8 0 0 0-2.53 15.59c.4.07.55-.17.55-.38l-.01-1.49c-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82a7.4 7.4 0 0 1 4 0c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48l-.01 2.2c0 .21.15.46.55.38A8 8 0 0 0 8 0Z" />
    </svg>
  );
}

/** What the button to GitHub says, given the projects that have a GitHub repo. */
export function chooseLabel(onGitHub: Project[]): string {
  const connected = onGitHub.filter((p) => p.connected).length;
  return connected > 0 && connected < onGitHub.length
    ? "Add more repos on GitHub"
    : "Choose repos on GitHub";
}

export function ReposPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const [listing, setListing] = useListing(id, "repos");
  const openGitHub = useOpenGitHub();

  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [warning, setWarning] = useState(false);

  useOnReturn(
    useCallback(() => {
      api.getListing(id).then(setListing, () => undefined);
    }, [id, setListing]),
  );

  if (!listing) {
    return (
      <FlowShell step={6}>
        <Loading />
      </FlowShell>
    );
  }

  const start = async () => {
    setWarning(false);
    setError(null);
    setBusy(true);
    try {
      await api.startProcessing(id);
      navigate(pathForStage(id, "processing"));
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };

  const onGitHub = listing.projects.filter((p) => p.onGitHub);
  const connected = onGitHub.filter((p) => p.connected);
  const none = connected.length === 0;
  const all = !none && connected.length === onGitHub.length;
  // This step is about repos, so plain folders only show when there is nothing else.
  const withRepo = listing.projects.filter((p) => p.remote !== null);

  return (
    <FlowShell step={6}>
      <Title>
        {none ? "Choose repos surrender.AI can read" : "Repo access"}
      </Title>

      <ProjectList
        projects={withRepo.length > 0 ? withRepo : listing.projects}
        connecting={none}
      />

      {/* A new upload has no estimate until surrender.AI has made one. */}
      {listing.estimate.highUsd > 0 && (
        <div className="mt-6 flex items-baseline justify-between border-t border-line pt-4">
          <span className="text-[13px] text-paper">Estimated earnings</span>
          <span className="whitespace-nowrap font-display text-xl font-semibold tabular-nums">
            {formatUsdRange(listing.estimate)}
          </span>
        </div>
      )}

      <div className="mt-6 space-y-3">
        <ErrorText>{error}</ErrorText>
        {!all && (
          <Button
            full
            disabled={busy || onGitHub.length === 0}
            onClick={() => openGitHub(listing)}
          >
            <GitHubMark />
            {chooseLabel(onGitHub)}
          </Button>
        )}
        {none ? (
          <p className="text-center text-[13px] text-mute">
            {onGitHub.length > 0
              ? "Read-only: code, commit history, PRs, comments and issues"
              : "No GitHub repos to select"}
          </p>
        ) : (
          <Button
            variant={all ? "primary" : "quiet"}
            full
            busy={busy}
            disabled={busy}
            onClick={all ? start : () => setWarning(true)}
          >
            Continue
          </Button>
        )}
      </div>

      {warning && (
        <Dialog title="Are you sure?" onClose={() => setWarning(false)}>
          <p className="text-sm text-mute">
            Projects without connected repositories don't qualify for payment.
          </p>
          <div className="mt-5 flex justify-end gap-2">
            <Button variant="quiet" onClick={() => setWarning(false)}>
              Go back
            </Button>
            <Button onClick={start}>Continue</Button>
          </div>
        </Dialog>
      )}
    </FlowShell>
  );
}
