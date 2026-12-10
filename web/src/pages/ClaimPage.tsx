import { useEffect, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { api, type Listing } from "../api";
import { useAuth } from "../context/AuthContext";
import { AuthForm } from "../components/AuthForm";
import { FlowShell } from "../components/Shell";
import {
  Button,
  Command,
  ErrorText,
  errorMessage,
  Loading,
  Title,
} from "../components/ui";
import { pathFor } from "../lib/routes";

/** `surrender upload --local-preview` passes the bundle summary in the URL fragment. */
function bundleFromHash(hash: string): string | null {
  return hash.match(/bundle=([A-Za-z0-9\-_]+)/)?.[1] ?? null;
}

function Stat({ value, label }: { value: number; label: string }) {
  return (
    <div className="flex-1 px-4 py-3.5">
      <div className="font-display text-2xl font-semibold tabular-nums text-paper">
        {value.toLocaleString()}
      </div>
      <div className="mt-0.5 text-[13px] text-mute">{label}</div>
    </div>
  );
}

export function ClaimPage() {
  const { token = "" } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const { user } = useAuth();

  const [listing, setListing] = useState<Listing | null | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    api
      .getClaimListing(token, bundleFromHash(location.hash))
      .then((found) => {
        if (active) setListing(found);
      })
      .catch(() => {
        if (active) setListing(null);
      });
    return () => {
      active = false;
    };
  }, [token, location.hash]);

  const claim = async () => {
    const claimed = await api.attachClaimToCurrentUser(token);
    navigate(pathFor(claimed));
  };

  if (listing === undefined) {
    return (
      <FlowShell>
        <Loading />
      </FlowShell>
    );
  }

  if (listing === null) {
    return (
      <FlowShell>
        <Title sub="Run this again to get a new link.">
          This upload link doesn't work
        </Title>
        <Command text="surrender" />
      </FlowShell>
    );
  }

  return (
    <FlowShell step={5}>
      <Title>Sessions uploaded</Title>

      <div className="mb-8 flex divide-x divide-line rounded-xl border border-line bg-panel">
        <Stat value={listing.sessionCount} label="Sessions" />
        <Stat value={listing.projects.length} label="Projects" />
        <Stat value={listing.agents.length} label="Coding agents" />
      </div>

      {user ? (
        <div className="space-y-4">
          <p className="text-sm text-mute">
            Signed in as <span className="text-paper">{user.email}</span>
          </p>
          <ErrorText>{error}</ErrorText>
          <Button
            full
            busy={busy}
            onClick={async () => {
              setBusy(true);
              setError(null);
              try {
                await claim();
              } catch (err) {
                setError(errorMessage(err));
                setBusy(false);
              }
            }}
          >
            Continue
          </Button>
        </div>
      ) : (
        <AuthForm initialMode="register" onDone={claim} />
      )}
    </FlowShell>
  );
}
