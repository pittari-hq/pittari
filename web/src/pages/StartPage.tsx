import { useEffect, useRef, useState } from "react";
import {
  Link,
  Navigate,
  useLocation,
  useNavigate,
  useSearchParams,
} from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { AuthForm } from "../components/AuthForm";
import { FlowShell } from "../components/Shell";
import {
  HOW_IT_WORKS_PATH,
  onboardingPath,
  SIGN_IN,
  START_PATH,
} from "../lib/routes";
import {
  Command,
  CopyButton,
  cx,
  errorMessage,
  Loading,
  Title,
} from "../components/ui";

/** With no arguments, `surrender` lists your projects, lets you untick any, then uploads. */
export const UPLOAD_COMMAND = "pipx install surrender && surrender";

export const UPLOAD_WARNING =
  "We remove recognized secrets on your computer before upload. Only upload projects you're authorized to share.";

/**
 * The same steps, worded for a coding agent. An agent can't tick boxes in the list `surrender` opens,
 * and pressing Enter there would upload, so it gets `surrender scan`, which never uploads and prints
 * the command that does. Nothing is sent until the person asks for it in their own words.
 */
export const AGENT_PROMPT =
  "Run `pipx install surrender && surrender scan`. Show me the projects and ask which to leave out. " +
  'Wait until I reply "upload". Then upload the rest and give me the link.';

const WAYS = [
  { id: "terminal", label: "Terminal" },
  { id: "agent", label: "Your agent" },
] as const;

/** How to upload: a command to run, or a prompt to hand to a coding agent. */
export function UploadSteps() {
  const [way, setWay] = useState<(typeof WAYS)[number]["id"]>("terminal");
  return (
    <>
      {/* Above the command, so it is read before the command is copied. */}
      <p className="mb-5 text-sm text-mute">{UPLOAD_WARNING}</p>
      <div
        role="tablist"
        aria-label="How to install"
        className="mb-3 flex gap-1 text-[13px]"
      >
        {WAYS.map((w) => (
          <button
            key={w.id}
            type="button"
            role="tab"
            aria-selected={way === w.id}
            onClick={() => setWay(w.id)}
            className={cx(
              "rounded-md px-2.5 py-1 transition-colors",
              way === w.id
                ? "bg-raise text-paper"
                : "text-mute hover:text-paper",
            )}
          >
            {w.label}
          </button>
        ))}
      </div>
      {way === "terminal" ? (
        <Command text={UPLOAD_COMMAND} />
      ) : (
        <div className="flex items-start gap-3 rounded-lg border border-line bg-panel py-1.5 pl-3.5 pr-1.5">
          <p className="min-w-0 flex-1 py-1.5 font-mono text-[13px] leading-relaxed text-paper">
            {AGENT_PROMPT}
          </p>
          <CopyButton text={AGENT_PROMPT} iconOnly />
        </div>
      )}
    </>
  );
}

/**
 * How to upload, for an account that has seen how it works and accepted the
 * agreements. Anyone else gets one button into the step they still have to do,
 * so the CLI is never the first thing a new seller is handed.
 */
export function UploadPrompt() {
  const { user } = useAuth();
  const first = user ? onboardingPath(user) : START_PATH;
  if (!first) return <UploadSteps />;
  return (
    <Link
      to={first}
      className="inline-flex h-11 w-full items-center justify-center rounded-lg bg-paper px-5 text-sm font-medium text-ink transition-colors hover:bg-white"
    >
      Continue setup
    </Link>
  );
}

/** Installing the CLI and uploading: the step after the agreements. */
export function UploadPage() {
  const { user, loading } = useAuth();

  if (loading) {
    return (
      <FlowShell step={4}>
        <Loading />
      </FlowShell>
    );
  }
  if (!user) return <Navigate to={START_PATH} state={SIGN_IN} replace />;
  const first = onboardingPath(user);
  if (first) return <Navigate to={first} replace />;

  return (
    <FlowShell step={4} back={HOW_IT_WORKS_PATH}>
      <Title>Upload your AI coding sessions</Title>
      <UploadSteps />
    </FlowShell>
  );
}

/**
 * The one way into an account, new or existing. A new account goes on to how it
 * works and the agreements, and only after those the CLI.
 */
export function StartPage() {
  const { user, loading } = useAuth();
  const { state } = useLocation();

  if (loading) {
    return (
      <FlowShell>
        <Loading />
      </FlowShell>
    );
  }
  if (user) return <Navigate to={onboardingPath(user) ?? "/"} replace />;

  return (
    <FlowShell step={1} back="/">
      <AuthForm
        heading
        initialMode={state?.signIn ? "login" : "register"}
        onDone={() => {}}
      />
    </FlowShell>
  );
}

/** Where Google sends someone back after they sign in. */
export function GoogleCallbackPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const { completeGoogleSignIn } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const sent = useRef(false);
  const code = params.get("code");

  useEffect(() => {
    if (!code || sent.current) return;
    sent.current = true;
    completeGoogleSignIn({ code, state: params.get("state") })
      .then((returnTo) => navigate(returnTo, { replace: true }))
      .catch((err) => setError(errorMessage(err)));
  }, [code, params, completeGoogleSignIn, navigate]);

  if (code && !error) {
    return (
      <FlowShell>
        <Loading />
      </FlowShell>
    );
  }
  return (
    <FlowShell>
      <Title sub={error}>Couldn't sign in with Google</Title>
      <Link
        to={START_PATH}
        className="inline-flex h-11 w-full items-center justify-center rounded-lg bg-paper px-5 text-sm font-medium text-ink hover:bg-white"
      >
        Try again
      </Link>
    </FlowShell>
  );
}
