import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../context/AuthContext";
import { FlowShell } from "../components/Shell";
import { errorMessage, Loading, Title } from "../components/ui";

const NEXT =
  "inline-flex h-11 w-full items-center justify-center rounded-lg bg-paper px-5 text-sm font-medium text-ink hover:bg-white";

/** Where the "confirm your email" link leads. Opening it is the confirmation. */
export function ConfirmEmailPage() {
  const { token = "" } = useParams();
  const { refreshUser } = useAuth();
  // Undefined while the server answers, null once confirmed, otherwise what the server said.
  const [error, setError] = useState<string | null | undefined>(undefined);
  const sent = useRef(false);

  useEffect(() => {
    // A link works once, so it is sent once, also when React runs effects twice in development.
    if (sent.current) return;
    sent.current = true;
    api
      .confirmEmail(token)
      .then(() => {
        setError(null);
        void refreshUser();
      })
      .catch((err) => setError(errorMessage(err)));
  }, [token, refreshUser]);

  if (error === undefined) {
    return (
      <FlowShell>
        <Loading />
      </FlowShell>
    );
  }
  return error === null ? (
    <FlowShell>
      <Title>Email confirmed</Title>
      <Link to="/" className={NEXT}>
        Open Pittari
      </Link>
    </FlowShell>
  ) : (
    <FlowShell>
      <Title sub={error}>Couldn't confirm your email</Title>
      <Link to="/settings" className={NEXT}>
        Settings
      </Link>
    </FlowShell>
  );
}
