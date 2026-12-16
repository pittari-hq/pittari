import { useState, type FormEvent } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../context/AuthContext";
import { FlowShell } from "../components/Shell";
import { UsernameField, useUsernameState } from "../components/UsernameField";
import {
  Button,
  ErrorText,
  errorMessage,
  Loading,
  Title,
} from "../components/ui";
import { onboardingPath, START_PATH } from "../lib/routes";

/**
 * For an account with no username yet: one made with Google, or from before usernames.
 * It picks one here, once, before anything else opens.
 */
export function UsernamePage() {
  const navigate = useNavigate();
  const { user, loading, refreshUser } = useAuth();
  const [username, setUsername] = useState("");
  const state = useUsernameState(username);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (loading) {
    return (
      <FlowShell step={1}>
        <Loading />
      </FlowShell>
    );
  }
  if (!user) return <Navigate to={START_PATH} replace />;
  if (user.username)
    return <Navigate to={onboardingPath(user) ?? "/"} replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await api.setUsername(username);
      await refreshUser();
      navigate("/", { replace: true });
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };

  return (
    <FlowShell step={1}>
      <Title>Choose a username</Title>
      <form onSubmit={submit} className="space-y-4">
        <UsernameField value={username} onChange={setUsername} state={state} />
        <ErrorText>{error}</ErrorText>
        <Button
          type="submit"
          full
          busy={busy}
          disabled={state === "taken"}
          className="!mt-6"
        >
          Continue
        </Button>
      </form>
    </FlowShell>
  );
}
