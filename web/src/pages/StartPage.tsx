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
import { onboardingPath, START_PATH } from "../lib/routes";
import { errorMessage, Loading, Title } from "../components/ui";

/**
 * The one way into an account, new or existing. A new account goes on to how it
 * works and the agreements, and then to its profile.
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
