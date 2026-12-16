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

// Account, how it works, agreements.
const ONBOARDING_STEPS = 3;

/**
 * The onboarding frame: logo, where you are, one question, one action.
 * `step` is 1-based; leave it out on screens outside the flow.
 * `split` gives a desktop screen 2 columns that fill the window, so one can scroll beside the other.
 */
export function FlowShell({
  step,
  back,
  split,
  children,
}: {
  step?: number;
  back?: string;
  split?: boolean;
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
    <div
      className={cx(
        "flex min-h-dvh flex-col items-center px-5 pb-16",
        split && "lg:h-dvh lg:pb-0",
      )}
    >
      <header className="pb-9 pt-12">
        <Logo />
      </header>
      <main
        className={cx(
          "w-full max-w-[26rem]",
          split && "lg:flex lg:min-h-0 lg:max-w-[56rem] lg:flex-1 lg:flex-col",
        )}
      >
        <div className="mb-9 grid h-5 grid-cols-3 items-center">
          <div>
            {back && (
              <Link to={back} className={backClass}>
                {backLabel}
              </Link>
            )}
          </div>
          {step ? (
            <ol
              className="flex justify-center gap-1"
              aria-label={`Step ${step} of ${ONBOARDING_STEPS}`}
            >
              {Array.from({ length: ONBOARDING_STEPS }, (_, i) => (
                <li
                  key={i}
                  className={cx(
                    "h-1 w-5 rounded-full",
                    i < step ? "bg-paper" : "bg-line",
                  )}
                />
              ))}
            </ol>
          ) : (
            <span />
          )}
          <AccountMenu />
        </div>
        {children}
      </main>
      <DemoPill />
    </div>
  );
}

/**
 * The frame for the profile and the pages anyone can open. Signed out, the corner holds
 * the way in instead of the account menu.
 */
export function AppShell({
  children,
  account = true,
}: {
  children: ReactNode;
  account?: boolean;
}) {
  const { user, loading } = useAuth();
  return (
    <div className="min-h-dvh pb-24">
      <header className="border-b border-line">
        <div className="mx-auto flex h-14 max-w-4xl items-center justify-between px-5">
          <Link to="/" aria-label="Pittari home">
            <Logo size={24} />
          </Link>
          {account &&
            (user ? (
              <AccountMenu />
            ) : (
              !loading && (
                <Link
                  to={START_PATH}
                  className="text-[13px] text-mute underline decoration-line underline-offset-4 transition-colors hover:text-paper hover:decoration-mute"
                >
                  Get your own quote
                </Link>
              )
            ))}
        </div>
      </header>
      <main className="mx-auto max-w-4xl px-5 pt-10">{children}</main>
      <DemoPill />
    </div>
  );
}
