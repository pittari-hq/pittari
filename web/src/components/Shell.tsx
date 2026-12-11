import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, MoreHorizontal } from "lucide-react";
import { IS_MOCK_MODE } from "../api";
import { useAuth } from "../context/AuthContext";
import { cx, Logo } from "./ui";
import { SIGN_IN, START_PATH } from "../lib/routes";

/** The three dots at the top right: who is signed in, settings and sign out. */
function AccountMenu() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  if (!user) return null;

  const item =
    "block w-full px-3.5 py-2 text-left text-[13px] text-paper transition-colors hover:bg-raise";
  return (
    <div ref={ref} className="relative justify-self-end">
      <button
        type="button"
        aria-label="Menu"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="rounded-md p-1 text-mute transition-colors hover:bg-raise hover:text-paper"
      >
        <MoreHorizontal className="size-4" aria-hidden />
      </button>
      {open && (
        <div
          role="menu"
          className="absolute right-0 top-7 z-30 w-56 overflow-hidden rounded-xl border border-line bg-panel py-1 shadow-xl shadow-black/40"
        >
          <div className="truncate border-b border-line px-3.5 py-2 text-xs text-dim">
            {user.email}
          </div>
          <Link
            role="menuitem"
            to="/settings"
            className={item}
            onClick={() => setOpen(false)}
          >
            Settings
          </Link>
          <button
            type="button"
            role="menuitem"
            className={item}
            onClick={async () => {
              await logout();
              navigate(START_PATH, { state: SIGN_IN });
            }}
          >
            Sign out
          </button>
        </div>
      )}
    </div>
  );
}

/** Shown only when the app runs on the in-browser mock backend. */
function DemoPill() {
  if (!IS_MOCK_MODE) return null;
  return (
    <div className="pointer-events-none fixed bottom-4 left-4 z-50 rounded-full border border-line bg-panel px-2.5 py-1 font-mono text-[11px] text-mute">
      Demo data
    </div>
  );
}

// Account, how it works, agreements, upload, the upload's link, repos, processing.
const ONBOARDING_STEPS = 7;

/**
 * The onboarding frame: logo, where you are, one question, one action.
 * `step` is 1-based; leave it out on screens outside the flow.
 */
export function FlowShell({
  step,
  progress = 1,
  back,
  children,
}: {
  step?: number;
  /** How far through this step, 0 to 1, for a step with several screens. Its segment is wider and fills as they go. */
  progress?: number;
  back?: string | (() => void);
  children: ReactNode;
}) {
  const backClass =
    "inline-flex items-center gap-1.5 text-[13px] text-mute transition-colors hover:text-paper";
  const backLabel = (
    <>
      <ArrowLeft className="size-3.5" aria-hidden />
      Back
    </>
  );
  return (
    <div className="flex min-h-dvh flex-col items-center px-5 pb-16">
      <header className="pb-9 pt-12">
        <Logo />
      </header>
      <div className="w-full max-w-[26rem]">
        <div className="mb-9 grid h-5 grid-cols-3 items-center">
          <div>
            {typeof back === "string" && (
              <Link to={back} className={backClass}>
                {backLabel}
              </Link>
            )}
            {typeof back === "function" && (
              <button type="button" onClick={back} className={backClass}>
                {backLabel}
              </button>
            )}
          </div>
          {step ? (
            <ol
              className="flex justify-center gap-1"
              aria-label={`Step ${step} of ${ONBOARDING_STEPS}`}
            >
              {Array.from({ length: ONBOARDING_STEPS }, (_, i) => {
                const current = i === step - 1;
                return (
                  <li
                    key={i}
                    className={cx(
                      "h-1 overflow-hidden rounded-full bg-line",
                      current && progress < 1 ? "w-14" : "w-5",
                      "transition-[width] duration-300",
                    )}
                  >
                    <div
                      className="h-full rounded-full bg-paper transition-[width] duration-300"
                      style={{
                        width: `${(current ? progress : i < step ? 1 : 0) * 100}%`,
                      }}
                    />
                  </li>
                );
              })}
            </ol>
          ) : (
            <span />
          )}
          <AccountMenu />
        </div>
        {children}
      </div>
      <DemoPill />
    </div>
  );
}

/** The frame for the listing once onboarding is done. */
export function AppShell({
  children,
  account = true,
}: {
  children: ReactNode;
  account?: boolean;
}) {
  return (
    <div className="min-h-dvh pb-24">
      <header className="border-b border-line">
        <div className="mx-auto flex h-14 max-w-4xl items-center justify-between px-5">
          <Link to="/" aria-label="surrender.AI home">
            <Logo size={17} />
          </Link>
          {account && <AccountMenu />}
        </div>
      </header>
      <main className="mx-auto max-w-4xl px-5 pt-10">{children}</main>
      <DemoPill />
    </div>
  );
}
