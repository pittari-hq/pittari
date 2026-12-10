import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Check, Loader2 } from "lucide-react";
import { api, IS_MOCK_MODE } from "../api";
import { useAuth } from "../context/AuthContext";
import { useListing } from "../hooks/useListing";
import { FlowShell } from "../components/Shell";
import { cx, Loading, TextButton } from "../components/ui";
import { formatUsdRange } from "../lib/money";
import { pathFor } from "../lib/routes";

export function ProcessingPage() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const { user } = useAuth();
  const [listing, setListing] = useListing(id, "processing");

  // Processing takes days, but if this tab is still open when it finishes, move on.
  useEffect(() => {
    if (!listing) return;
    const timer = setInterval(() => {
      api.getListing(id).then(
        (latest) => {
          if (latest.status === "ready")
            navigate(pathFor(latest), { replace: true });
          else setListing(latest);
        },
        () => undefined,
      );
    }, 30_000);
    return () => clearInterval(timer);
  }, [listing, id, navigate, setListing]);

  const [skipping, setSkipping] = useState(false);

  if (!listing) {
    return (
      <FlowShell step={7}>
        <Loading />
      </FlowShell>
    );
  }

  return (
    <FlowShell step={7}>
      <div className="text-center">
        <div className="text-[13px] text-mute">Estimated earnings</div>
        <div className="mt-2 font-display text-[32px] whitespace-nowrap font-semibold leading-none tracking-[-0.02em] tabular-nums sm:text-[40px]">
          {formatUsdRange(listing.estimate)}
        </div>
      </div>

      <ol className="mt-10 divide-y divide-line rounded-xl border border-line bg-panel">
        {listing.processingStages.map((stage) => (
          <li
            key={stage.key}
            className="flex items-center gap-3 px-4 py-3 text-sm"
          >
            <span className="flex size-4 items-center justify-center">
              {stage.status === "completed" ? (
                <Check className="size-4 text-ok" aria-label="Done" />
              ) : stage.status === "running" ? (
                <Loader2
                  className="size-4 animate-spin text-fit"
                  aria-label="In progress"
                />
              ) : (
                <span
                  className="size-1.5 rounded-full bg-dim"
                  aria-label="Not started"
                />
              )}
            </span>
            <span
              className={cx(
                stage.status === "queued" ? "text-mute" : "text-paper",
              )}
            >
              {stage.label}
            </span>
          </li>
        ))}
      </ol>

      <p className="mt-6 text-center text-[13px] text-mute">
        We'll email <span className="text-paper">{user?.email}</span> when your
        tasks are ready.
      </p>

      {IS_MOCK_MODE && (
        <div className="mt-6 text-center">
          <TextButton
            disabled={skipping}
            onClick={async () => {
              setSkipping(true);
              const done = await api.simulateProcessingComplete(id);
              navigate(pathFor(done));
            }}
          >
            Skip ahead
          </TextButton>
        </div>
      )}
    </FlowShell>
  );
}
