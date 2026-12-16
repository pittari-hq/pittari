import { useState, type FormEvent } from "react";
import { useLocation } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import {
  Button,
  ErrorText,
  errorMessage,
  TextButton,
  TextField,
  Title,
} from "./ui";
import { UsernameField, useUsernameState } from "./UsernameField";

export const MIN_PASSWORD_LENGTH = 8;

function GoogleMark() {
  return (
    <svg viewBox="0 0 18 18" className="size-[18px]" aria-hidden>
      <path
        fill="#4285F4"
        d="M17.64 9.2c0-.64-.06-1.25-.16-1.84H9v3.48h4.84a4.14 4.14 0 0 1-1.8 2.72v2.26h2.92c1.7-1.57 2.68-3.88 2.68-6.62Z"
      />
      <path
        fill="#34A853"
        d="M9 18c2.43 0 4.47-.8 5.96-2.18l-2.92-2.26c-.8.54-1.84.86-3.04.86-2.34 0-4.32-1.58-5.03-3.7H.96v2.33A9 9 0 0 0 9 18Z"
      />
      <path
        fill="#FBBC05"
        d="M3.97 10.72a5.41 5.41 0 0 1 0-3.44V4.95H.96a9 9 0 0 0 0 8.1l3.01-2.33Z"
      />
      <path
        fill="#EA4335"
        d="M9 3.58c1.32 0 2.5.45 3.44 1.35l2.58-2.58A9 9 0 0 0 .96 4.95l3.01 2.33C4.68 5.16 6.66 3.58 9 3.58Z"
      />
    </svg>
  );
}

/** Sign up or sign in: with Google, or with an email and password. */
export function AuthForm({
  initialMode,
  heading,
  onDone,
}: {
  initialMode: "register" | "login";
  /** Show a title that follows the form: "Create your account" or "Sign in". */
  heading?: boolean;
  onDone: () => Promise<void> | void;
}) {
  const { register, login, signInWithGoogle } = useAuth();
  const location = useLocation();
  const [mode, setMode] = useState(initialMode);
  const [username, setUsername] = useState("");
  const usernameState = useUsernameState(username);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"form" | "google" | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy("form");
    try {
      if (mode === "register") {
        await register({ username, email, password });
      } else {
        await login({ email, password });
      }
      await onDone();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const google = async () => {
    setError(null);
    setBusy("google");
    try {
      // The page is left for Google here, so the button stays busy until it unloads.
      await signInWithGoogle(
        location.pathname + location.search + location.hash,
      );
    } catch (err) {
      setError(errorMessage(err));
      setBusy(null);
    }
  };

  return (
    <>
      {heading && (
        <Title>{mode === "register" ? "Create your account" : "Sign in"}</Title>
      )}
      <Button
        variant="quiet"
        full
        busy={busy === "google"}
        disabled={busy !== null}
        onClick={google}
      >
        {busy !== "google" && <GoogleMark />}
        Continue with Google
      </Button>
      <div
        className="my-5 flex items-center gap-3 text-xs text-dim"
        aria-hidden
      >
        <span className="h-px flex-1 bg-line" />
        or
        <span className="h-px flex-1 bg-line" />
      </div>
      <form onSubmit={submit} className="space-y-4">
        {mode === "register" && (
          // Anyone with a link to their task definitions sees this, so they choose it.
          <UsernameField
            value={username}
            onChange={setUsername}
            state={usernameState}
          />
        )}
        <TextField
          label="Email"
          type="email"
          autoComplete="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <TextField
          label="Password"
          hint={
            mode === "register"
              ? `At least ${MIN_PASSWORD_LENGTH} characters`
              : undefined
          }
          type="password"
          autoComplete={
            mode === "register" ? "new-password" : "current-password"
          }
          required
          minLength={mode === "register" ? MIN_PASSWORD_LENGTH : undefined}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <ErrorText>{error}</ErrorText>
        <Button
          type="submit"
          full
          busy={busy === "form"}
          disabled={
            busy !== null || (mode === "register" && usernameState === "taken")
          }
          className="!mt-6"
        >
          {mode === "register" ? "Create account" : "Sign in"}
        </Button>
        <div className="pt-1 text-center">
          <TextButton
            onClick={() => {
              setMode(mode === "register" ? "login" : "register");
              setError(null);
            }}
          >
            {mode === "register"
              ? "Already have an account? Sign in"
              : "New to Pittari? Create an account"}
          </TextButton>
        </div>
      </form>
    </>
  );
}
