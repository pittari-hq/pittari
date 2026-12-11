import { Fragment, useState, type ReactNode } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { AnimatePresence, motion } from "framer-motion";
import { Check } from "lucide-react";
import { api } from "../api";
import { useAuth } from "../context/AuthContext";
import { FlowShell } from "../components/Shell";
import {
  Button,
  cx,
  ErrorText,
  errorMessage,
  Loading,
  Logo,
  TextButton,
  Title,
} from "../components/ui";
import {
  AGREEMENTS_PATH,
  pathAfterAgreements,
  QUOTE_PATH,
  SIGN_IN,
  START_PATH,
} from "../lib/routes";
import { GitHubMark } from "./ReposPage";

const rise = (delay: number) => ({
  initial: { opacity: 0, y: 8 },
  animate: { opacity: 1, y: 0 },
  transition: { delay, duration: 0.35, ease: "easeOut" as const },
});

function Chip({ children, accent }: { children: ReactNode; accent?: boolean }) {
  return (
    <span
      className={cx(
        "rounded-md border px-2.5 py-1.5 text-[12.5px]",
        accent
          ? "border-fit/50 bg-fit/10 text-paper"
          : "border-line bg-panel text-mute",
      )}
    >
      {children}
    </span>
  );
}

function Node() {
  return (
    <div className="flex h-16 w-[5.25rem] items-center justify-center rounded-xl border border-fit/50 bg-fit/10 text-[13px] text-paper">
      <Logo size={22} />
    </div>
  );
}

// Three repos, drawn as bars so no name is made up.
const REPO_BARS = ["4.5rem", "6rem", "3.5rem"];

/** GitHub repos on the left, feeding into surrender.AI on the right. */
function ReposVisual() {
  return (
    <div className="flex w-full items-center">
      <div className="flex flex-col gap-2">
        {REPO_BARS.map((width, i) => (
          <motion.div
            key={width}
            {...rise(0.1 + i * 0.15)}
            className="flex h-9 items-center gap-2.5 rounded-lg border border-line bg-panel px-3 text-mute"
          >
            <GitHubMark />
            <span className="h-1.5 rounded-full bg-dim" style={{ width }} />
          </motion.div>
        ))}
      </div>
      <motion.svg
        viewBox="0 0 100 124"
        preserveAspectRatio="none"
        className="h-[7.75rem] min-w-8 flex-1 text-fit"
        aria-hidden
        initial={{ clipPath: "inset(0 100% 0 0)" }}
        animate={{ clipPath: "inset(0 0% 0 0)" }}
        transition={{ delay: 0.6, duration: 0.6, ease: "easeOut" }}
      >
        {[18, 62, 106].map((y) => (
          <path
            key={y}
            d={`M0 ${y} C 55 ${y}, 45 62, 100 62`}
            fill="none"
            stroke="currentColor"
            strokeWidth={1.25}
            vectorEffect="non-scaling-stroke"
          />
        ))}
      </motion.svg>
      <motion.div {...rise(1.2)}>
        <Node />
      </motion.div>
    </div>
  );
}

// A low and a high figure, one blank per digit.
const QUOTE_DIGITS = [
  [0, 1, 2],
  [3, 4, 5, 6],
];

/** The quote is yours alone, so the range is left blank rather than made up. */
function QuoteVisual() {
  return (
    <div className="w-full rounded-xl border border-line bg-panel px-5 py-5">
      <motion.div {...rise(0.1)} className="flex gap-1.5">
        <Chip>Sessions</Chip>
        <Chip>Repos</Chip>
      </motion.div>
      <motion.div {...rise(0.5)} className="mt-5 text-[12.5px] text-mute">
        Your quote
      </motion.div>
      <motion.div
        {...rise(0.7)}
        className="mt-1.5 flex items-center gap-1.5 font-display text-4xl font-semibold text-paper"
        aria-hidden
      >
        {QUOTE_DIGITS.map((digits, end) => (
          <Fragment key={end}>
            {end > 0 && <span className="px-1 text-dim">-</span>}$
            {digits.map((i) => (
              <motion.span
                key={i}
                className="h-8 w-5 rounded-md bg-fit/60"
                animate={{ opacity: [0.35, 1, 0.35] }}
                transition={{
                  delay: 0.9 + i * 0.15,
                  duration: 1.6,
                  repeat: Infinity,
                }}
              />
            ))}
          </Fragment>
        ))}
      </motion.div>
    </div>
  );
}

/** Tasks arrive between day 3 and day 7. Some projects yield tasks, some don't. */
/** A week, with the 3 to 7 day window lit. */
function DaysBar() {
  return (
    <>
      <div className="grid grid-cols-7 gap-1.5" aria-hidden>
        {Array.from({ length: 7 }, (_, i) => (
          <motion.span
            key={i}
            className={cx("h-2 rounded-full", i < 2 ? "bg-fit/40" : "bg-fit")}
            initial={{ opacity: 0.2 }}
            animate={{ opacity: 1 }}
            transition={{ delay: 0.2 + i * 0.14, duration: 0.25 }}
          />
        ))}
      </div>
      <div className="mt-2 grid grid-cols-7 gap-1.5 text-[11px] text-dim">
        <span>Today</span>
        <span className="col-start-3 whitespace-nowrap">3 days</span>
        <span className="col-start-7 whitespace-nowrap text-right">7 days</span>
      </div>
    </>
  );
}

/** Some projects become tasks, and some don't. */
function TasksVisual() {
  return (
    <div className="w-full">
      <div className="flex flex-col gap-2">
        {[true, true, false].map((built, i) => (
          <motion.div
            key={i}
            {...rise(0.1 + i * 0.25)}
            className={cx(
              "flex items-center gap-2.5 rounded-lg border px-3 py-2 text-[12.5px]",
              built
                ? "border-fit/50 bg-fit/10 text-paper"
                : "border-dashed border-dim text-dim",
            )}
          >
            <span>{built ? "Task" : "No task"}</span>
            <span
              className={cx(
                "h-1.5 flex-1 rounded-full",
                built ? "bg-fit/30" : "bg-line",
              )}
            />
            {built && <Check className="size-3.5 text-ok" aria-hidden />}
          </motion.div>
        ))}
      </div>
    </div>
  );
}

// Example tasks, inside the range tasks sell for: the estimate, then what each one sold for.
const EXAMPLE_ESTIMATES = ["$50 - $250", "$100 - $500", "$30 - $150"];
const EXAMPLE_SALE_PRICES = [180, 420, 90];
const SELLER_SHARE = 0.8;

/** Every task pays $5 on the spot and shows what it should sell for. */
function UpfrontVisual() {
  return (
    <div className="flex w-full flex-col gap-2">
      <div className="mb-3">
        <DaysBar />
      </div>
      {EXAMPLE_ESTIMATES.map((estimate, i) => (
        <motion.div
          key={estimate}
          {...rise(1.3 + i * 0.18)}
          className="flex items-center gap-3 rounded-lg border border-line bg-panel px-3 py-2.5 text-[12.5px]"
        >
          <span className="text-paper">Task</span>
          <span className="flex-1 whitespace-nowrap text-right text-mute">
            est. sale {estimate}
          </span>
          <motion.span
            {...rise(2 + i * 0.18)}
            className="rounded-md bg-ok/15 px-2 py-1 font-mono text-[12px] font-medium text-ok"
          >
            +$5
          </motion.span>
        </motion.div>
      ))}
    </div>
  );
}

/** Each sale sends money across to your account: the example price less surrender.AI's 20%. */
function PayoutVisual() {
  return (
    <div className="flex w-full items-center gap-3">
      <div className="flex flex-col gap-2">
        {EXAMPLE_SALE_PRICES.map((price, i) => (
          <motion.div key={price} {...rise(0.1 + i * 0.5)}>
            <Chip>Sold ${price}</Chip>
          </motion.div>
        ))}
      </div>
      <div className="relative h-px min-w-8 flex-1 bg-line" aria-hidden>
        {[0, 1, 2].map((i) => (
          <motion.span
            key={i}
            className="absolute -top-[9px] flex size-[18px] items-center justify-center rounded-full bg-ok font-mono text-[11px] font-semibold text-ink"
            initial={{ left: "0%", opacity: 0 }}
            animate={{ left: ["0%", "85%"], opacity: [0, 1, 1, 0] }}
            transition={{
              delay: 0.3 + i * 0.5,
              duration: 1.5,
              repeat: Infinity,
              ease: "easeInOut",
            }}
          >
            $
          </motion.span>
        ))}
      </div>
      <div className="w-[44%] rounded-xl border border-line bg-panel px-4 py-3.5">
        <div className="text-[12.5px] text-mute">Your account</div>
        <div className="mt-2 flex flex-col gap-1.5">
          {EXAMPLE_SALE_PRICES.map((price, i) => (
            <motion.div
              key={price}
              {...rise(1.1 + i * 0.5)}
              className="font-mono text-[13px] font-medium text-ok"
            >
              +${Math.round(price * SELLER_SHARE)}
            </motion.div>
          ))}
        </div>
      </div>
    </div>
  );
}

function Redacted({ width, delay }: { width: string; delay: number }) {
  return (
    <motion.span
      className="inline-block h-3 origin-left rounded-sm bg-paper align-middle"
      style={{ width }}
      initial={{ scaleX: 0 }}
      animate={{ scaleX: 1 }}
      transition={{ delay, duration: 0.3 }}
    />
  );
}

function Switch({ on }: { on: boolean }) {
  return (
    <span
      className={cx("relative h-5 w-9 rounded-full", on ? "bg-ok" : "bg-line")}
    >
      <span
        className={cx(
          "absolute top-0.5 size-4 rounded-full",
          on ? "right-0.5 bg-ink" : "left-0.5 bg-mute",
        )}
      />
    </span>
  );
}

/** What a buyer sees has the names blacked out, and each task is yours to list or hold back. */
function ControlVisual() {
  return (
    <div className="w-full rounded-xl border border-line bg-panel">
      <div className="space-y-2 px-4 py-3.5 font-mono text-[12.5px] text-mute">
        <div>
          repo <Redacted width="5.5rem" delay={0.3} />
        </div>
        <div>
          author <Redacted width="7rem" delay={0.5} />
        </div>
      </div>
      {[true, false].map((listed, i) => (
        <motion.div
          key={String(listed)}
          {...rise(0.9 + i * 0.2)}
          className="flex items-center justify-between border-t border-line px-4 py-2.5 text-[13px]"
        >
          <span className="text-paper">Task</span>
          <span className="flex items-center gap-2.5 text-mute">
            {listed ? "Listed" : "Not listed"}
            <Switch on={listed} />
          </span>
        </motion.div>
      ))}
    </div>
  );
}

// The order things happen in once sessions are uploaded, then who sees what. Shown before the CLI is installed.
const SLIDES: Array<{ title: string; line: string; visual: () => ReactNode }> =
  [
    {
      title: "Upload your coding sessions",
      line: "Upload your AI coding sessions and connect your GitHub repos. Make sure you're authorized to share the codebase.",
      visual: ReposVisual,
    },
    {
      title: "Get an initial quote",
      line: "Once your repos are connected, you see what you could earn.",
      visual: QuoteVisual,
    },
    {
      title: "We build tasks from your data",
      line: "The more difficult the project, the more training tasks can be created. Not every project is guaranteed to yield tasks.",
      visual: TasksVisual,
    },
    {
      title: "Get paid in 3-7 days",
      line: "We give you an estimate of the final sales price, plus a $5 advance on each validated task.",
      visual: UpfrontVisual,
    },
    {
      title: "Get paid again when your tasks sell",
      line: "Tasks can sell for up to $2,500, but usually under $500. surrender.AI takes a 20% cut.",
      visual: PayoutVisual,
    },
    {
      title: "You stay in control",
      line: "You can review each task and decide which ones to list. Buyers see anonymized samples, and never see your name, email or GitHub handle.",
      visual: ControlVisual,
    },
  ];

/** In place of "My data isn't code" once they have sent the form. */
export const QUOTE_REQUESTED = "Quote requested. We'll email you.";

export function HowItWorksPage() {
  const navigate = useNavigate();
  const { user, loading, refreshUser } = useAuth();

  const [index, setIndex] = useState(0);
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
      navigate(agreed ? await pathAfterAgreements() : AGREEMENTS_PATH);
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
  if (!user) return <Navigate to={START_PATH} state={SIGN_IN} replace />;

  const slide = SLIDES[index];
  const Visual = slide.visual;
  const last = index === SLIDES.length - 1;

  return (
    <FlowShell step={2} progress={(index + 1) / (SLIDES.length + 1)}>
      <Title>How surrender.AI works</Title>
      <AnimatePresence mode="wait">
        <motion.div
          key={index}
          initial={{ opacity: 0, x: 12 }}
          animate={{ opacity: 1, x: 0 }}
          exit={{ opacity: 0, x: -12 }}
          transition={{ duration: 0.2 }}
        >
          <div className="flex h-52 items-center">
            <Visual />
          </div>
          <div className="mt-6 min-h-[6.5rem]">
            <h2 className="font-display text-xl font-semibold leading-tight">
              {slide.title}
            </h2>
            <p className="mt-2 text-sm text-mute">{slide.line}</p>
          </div>
        </motion.div>
      </AnimatePresence>

      <div className="mt-6 space-y-3">
        <ErrorText>{error}</ErrorText>
        <div className="flex gap-2">
          {index > 0 && (
            <Button variant="quiet" onClick={() => setIndex(index - 1)}>
              Back
            </Button>
          )}
          <Button
            full
            busy={busy}
            onClick={last ? finish : () => setIndex(index + 1)}
          >
            {!last ? "Next" : agreed ? "Continue" : "Review agreements"}
          </Button>
        </div>
        {index === 0 &&
          (user.quoteRequestedAt ? (
            <p
              role="status"
              className="flex min-h-11 items-center justify-center gap-2 text-[13px] text-mute"
            >
              <Check className="size-4 shrink-0 text-ok" aria-hidden />
              {QUOTE_REQUESTED}
            </p>
          ) : (
            <Button variant="quiet" full onClick={() => navigate(QUOTE_PATH)}>
              My data isn't code
            </Button>
          ))}
        {!last && (
          <div className="text-center">
            <TextButton onClick={finish}>
              {agreed ? "Skip" : "Skip to agreements"}
            </TextButton>
          </div>
        )}
      </div>
    </FlowShell>
  );
}
