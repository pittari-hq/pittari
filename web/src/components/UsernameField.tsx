import { useEffect, useState } from "react";
import { api, USERNAME_PATTERN } from "../api";
import { cx, TextField } from "./ui";

/** Where a typed username stands. `unknown` is a check that failed: the server decides at sign-up. */
export type UsernameState =
  "empty" | "invalid" | "checking" | "available" | "taken" | "unknown";

const CHECK_AFTER_MS = 300;
const HINTS: Record<UsernameState, { text: string; className?: string }> = {
  empty: { text: "Shown on your profile" },
  invalid: { text: "3 to 20 lowercase letters, numbers or hyphens" },
  checking: { text: "Checking" },
  available: { text: "Available", className: "text-ok" },
  taken: { text: "Taken", className: "text-bad" },
  unknown: { text: "Shown on your profile" },
};

/** Letters are lowered as they are typed, so nobody has to know usernames ignore case. */
export const tidyUsername = (typed: string) =>
  typed.toLowerCase().replace(/\s+/g, "");

/**
 * Where the typed username stands, checked a moment after the typing stops. The form calls
 * this and passes the state to the field, so the hint and the form's button change together.
 */
export function useUsernameState(value: string): UsernameState {
  const [state, setState] = useState<UsernameState>("empty");

  useEffect(() => {
    if (!value) return setState("empty");
    if (!USERNAME_PATTERN.test(value)) return setState("invalid");
    setState("checking");
    let current = true;
    const timer = setTimeout(() => {
      api
        .checkUsername(value)
        .then(
          ({ available }) =>
            current && setState(available ? "available" : "taken"),
        )
        .catch(() => current && setState("unknown"));
    }, CHECK_AFTER_MS);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [value]);

  return state;
}

/** The username a new account picks. It says beside the label whether the name is free. */
export function UsernameField({
  value,
  onChange,
  state,
}: {
  value: string;
  onChange: (username: string) => void;
  /** From `useUsernameState(value)`. */
  state: UsernameState;
}) {
  const hint = HINTS[state];
  return (
    <TextField
      label="Username"
      hint={
        <span role="status" className={cx(hint.className)}>
          {hint.text}
        </span>
      }
      autoComplete="nickname"
      autoCapitalize="none"
      autoCorrect="off"
      spellCheck={false}
      required
      minLength={3}
      maxLength={20}
      pattern="[a-z0-9][a-z0-9\-]{2,19}"
      title="3 to 20 lowercase letters, numbers or hyphens, starting with a letter or number"
      aria-invalid={state === "taken" || state === "invalid"}
      value={value}
      onChange={(e) => onChange(tidyUsername(e.target.value))}
    />
  );
}
