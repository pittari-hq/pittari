import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api";
import { AuthForm } from "../components/AuthForm";
import { FlowShell } from "../components/Shell";
import {
  Button,
  Command,
  errorMessage,
  Loading,
  Title,
} from "../components/ui";
import { useAuth } from "../context/AuthContext";

/** What a link from the CLI can look like. Any other is refused before anyone is asked to sign in. */
const CODE = /^cli_[\w-]{6,64}$/;

/**
 * The short code the terminal shows beside the link, made from the link itself. Someone sent a
 * link they didn't ask for has no terminal showing it, which is the point of asking.
 */
function shortCode(code: string): string {
  const letters = code
    .replace(/^cli_/, "")
    .replace(/[^a-z0-9]/gi, "")
    .toUpperCase();
  return `${letters.slice(0, 3)}-${letters.slice(3, 6)}`;
}

/**
 * The link `pittari upload` prints: sign in or create an account, then allow the terminal to
 * upload to it. Opening the link allows nothing on its own: a link can be sent to anyone, so the
 * person presses Allow. It works for 10 minutes.
 */
export function CliPage() {
  const { code = "" } = useParams();
  const { user, loading } = useAuth();
  const userId = user?.id;
  // undefined while the server answers. An object is a failure that may pass, in the server's words.
  const [result, setResult] = useState<
    "done" | "broken" | { error: string } | undefined
  >(CODE.test(code) ? undefined : "broken");
  const [allowed, setAllowed] = useState(false);
  const [tries, setTries] = useState(0);
  const sent = useRef("");

  useEffect(() => {
    if (!userId || !allowed || !CODE.test(code)) return;
    // Sent once for each try, also when React runs effects twice in development.
    const key = `${userId} ${code} ${tries}`;
    if (sent.current === key) return;
    sent.current = key;
    setResult(undefined);
    api
      .approveCliSignIn(code)
      .then((approved) => setResult(approved ? "done" : "broken"))
      .catch((err) => setResult({ error: errorMessage(err) }));
  }, [userId, allowed, code, tries]);

  if (result === "broken") {
    return (
      <FlowShell>
        <Title sub="Run this again to get a new link.">
          This link doesn't work
        </Title>
        <Command text="pittari upload" />
      </FlowShell>
    );
  }

  if (loading) {
    return (
      <FlowShell>
        <Loading />
      </FlowShell>
    );
  }

  // A new account is signed in the moment it is made, so it can allow the terminal here too,
  // before any of the steps a new account goes through.
  if (!user) {
    return (
      <FlowShell>
        <Title>Sign in to upload</Title>
        <AuthForm initialMode="login" onDone={() => {}} />
      </FlowShell>
    );
  }

  if (!allowed) {
    return (
      <FlowShell>
        <Title sub={`Code in your terminal: ${shortCode(code)}`}>
          Allow uploads from your terminal?
        </Title>
        <Button full onClick={() => setAllowed(true)}>
          Allow
        </Button>
      </FlowShell>
    );
  }

  if (result === undefined) {
    return (
      <FlowShell>
        <Loading />
      </FlowShell>
    );
  }

  if (result === "done") {
    return (
      <FlowShell>
        <Title sub="Go back to your terminal.">Uploads allowed</Title>
      </FlowShell>
    );
  }

  return (
    <FlowShell>
      <Title sub={result.error}>Couldn't allow uploads</Title>
      <Button full onClick={() => setTries(tries + 1)}>
        Try again
      </Button>
    </FlowShell>
  );
}
