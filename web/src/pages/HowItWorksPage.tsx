import { useState, type ReactNode } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { ArrowRight, Check, Link2 } from "lucide-react";
import { api } from "../api";
import { useAuth } from "../context/AuthContext";
import { FlowShell } from "../components/Shell";
import {
  Button,
  CopyButton,
  ErrorText,
  errorMessage,
  Loading,
  TextButton,
  Title,
} from "../components/ui";
import {
  AGREEMENTS_PATH,
  profilePath,
  QUOTE_PATH,
  START_PATH,
  USERNAME_PATH,
} from "../lib/routes";

/** A blank where a name or a message would be, so none is made up. */
function Blank({ width }: { width: string }) {
  return <span className="h-1.5 rounded-full bg-dim" style={{ width }} />;
}

const BOX =
  "flex h-9 items-center gap-2.5 rounded-lg border border-line bg-panel px-3 text-[12.5px] text-mute";
const MARK =
  "rounded-full border px-2 py-1 font-mono text-[9.5px] uppercase leading-none";

/** Their own profile link: it opens the profile, and the button beside it copies the address. */
function ProfileLink({ profileId }: { profileId: string }) {
  const url = window.location.origin + profilePath(profileId);
  return (
    <div className={BOX + " justify-between gap-2 pr-1 font-mono"}>
      <a
        href={profilePath(profileId)}
        target="_blank"
        rel="noreferrer"
        className="flex min-w-0 items-center gap-2.5 text-paper underline-offset-4 hover:underline"
      >
        <Link2 className="size-3.5 shrink-0 text-fit" aria-hidden />
        <span className="truncate">{url.replace(/^https?:\/\//, "")}</span>
      </a>
      <CopyButton text={url} label="Copy profile link" iconOnly />
    </div>
  );
}

// What happens after the CLI, in order.
const steps = (
  profileId: string,
): Array<{ title: string; line: string; visual: ReactNode }> => [
  {
    title: "View your tasks",
    line: "Here's a shareable link to your profile and task scorecards.",
    visual: <ProfileLink profileId={profileId} />,
  },
  {
    title: "Verify your tasks",
    line: "Upload your traces and code to get verified, making your listings visible to buyers.",
    visual: (
      <div className={BOX} aria-hidden>
        <span className={MARK + " border-line text-dim"}>Self-reported</span>
        <ArrowRight className="size-3.5 shrink-0 text-dim" />
        <span className={MARK + " border-ok/60 text-ok"}>Verified</span>
      </div>
    ),
  },
  {
    title: "Get buyer requests",
    line: "Get inbound requests from buyers. You stay in control of your data.",
    visual: (
      <div className={BOX} aria-hidden>
        <span className="w-14 shrink-0 text-paper">Request</span>
        <Blank width="3.5rem" />
        <Blank width="6rem" />
      </div>
    ),
  },
];

/** In place of the "data other than agent traces" link once they have sent the form. */
export const QUOTE_REQUESTED = "Quote requested. We'll email you.";

export function HowItWorksPage() {
  const navigate = useNavigate();
  const { user, loading, refreshUser } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Someone back for another look has nothing left to agree to.
  const agreed = !!user?.policiesAccepted;

  const finish = async () => {
    setError(null);
    setBusy(true);
    try {
      if (!user?.tutorialCompletedAt) {
        await api.completeTutorial();
        await refreshUser();
      }
      navigate(agreed ? "/" : AGREEMENTS_PATH);
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <FlowShell step={2}>
        <Loading />
      </FlowShell>
    );
  }
  if (!user) return <Navigate to={START_PATH} replace />;
  if (!user.username) return <Navigate to={USERNAME_PATH} replace />;

  return (
    <FlowShell step={2}>
      <Title>How Pittari works</Title>
      <ol className="space-y-8">
        {steps(user.profileId).map((step, i) => (
          <li key={step.title} className="flex gap-3.5">
            <span
              aria-hidden
              className="flex size-6 shrink-0 items-center justify-center rounded-full bg-raise font-mono text-xs text-paper"
            >
              {i + 1}
            </span>
            <div className="min-w-0 flex-1">
              <h2 className="font-display text-lg font-semibold leading-6">
                {step.title}
              </h2>
              <p className="mt-1 text-sm text-mute">{step.line}</p>
              <div className="mt-3.5">{step.visual}</div>
            </div>
          </li>
        ))}
      </ol>

      <div className="mt-9 space-y-3">
        <ErrorText>{error}</ErrorText>
        <Button full busy={busy} onClick={finish}>
          {agreed ? "Continue" : "Review agreements"}
        </Button>
        {user.quoteRequestedAt ? (
          <p
            role="status"
            className="flex min-h-11 items-center justify-center gap-2 text-[13px] text-mute"
          >
            <Check className="size-4 shrink-0 text-ok" aria-hidden />
            {QUOTE_REQUESTED}
          </p>
        ) : (
          <div className="text-center">
            <TextButton onClick={() => navigate(QUOTE_PATH)}>
              Request a quote for a custom dataset
            </TextButton>
          </div>
        )}
      </div>
    </FlowShell>
  );
}
