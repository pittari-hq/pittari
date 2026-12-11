import { lazy, Suspense, useState, type CSSProperties } from "react";
import { Link } from "react-router-dom";
import { ArrowRight } from "lucide-react";
import { cx, Logo } from "../components/ui";
import { PRIVACY_PATH, START_PATH } from "../lib/routes";

const Backdrop = lazy(() => import("../landing/Backdrop"));

const HEADLINE = ["AI will replace you.", "Get paid before it does."];

/** Each paragraph: plain text, the highlighted part, then anything after it. */
const MANIFESTO: Array<[string, string, string]> = [
  [
    "Every time you nudge your agent, correct its work or tell it to fix something, you're defining what good output looks like.",
    "AI labs want that signal.",
    "",
  ],
  [
    "Turns the projects you already have into",
    "RL tasks you can sell to the labs",
    ".",
  ],
];

const METRICS = [
  { value: "156M", label: "tokens uploaded" },
  { value: "$12,199", label: "paid out" },
];
const METRICS_SINCE = "since Dec 10, 2026";

/** Each symbol is three characters wide, like the logo. */
const REPO = "</>";
const ARTICLE = "[=]";

const LINKS = [
  {
    symbol: REPO,
    label: "GitHub",
    href: "https://github.com/surrender-ai/surrender",
  },
  {
    symbol: ARTICLE,
    label: "Machines of Loving Grace",
    href: "https://darioamodei.com/essay/machines-of-loving-grace",
  },
  {
    symbol: ARTICLE,
    label: "The Adolescence of Technology",
    href: "https://darioamodei.com/essay/the-adolescence-of-technology",
  },
  { symbol: ARTICLE, label: "AI 2027", href: "https://ai-2027.com/" },
  {
    symbol: ARTICLE,
    label: "What comes after AGI?",
    href: "https://institute.deepmind.com/essays/what-comes-after-agi/",
  },
  {
    symbol: ARTICLE,
    label: "Gradual Disempowerment",
    href: "https://arxiv.org/abs/2501.16946",
  },
];

/**
 * Every size on the page follows from these, so it keeps its proportions from a phone to an
 * ultrawide monitor. Heights are in svh, which stays put when a phone's address bar hides.
 */
const SIZES = {
  // One left edge for the logo, the words and the footer. On an ultrawide it moves in toward the picture.
  "--gutter": "max(20px, 6vw, (100vw - 178svh) / 2)",
  // Its longest line is 13.6em wide, so on a phone it fills the width without wrapping.
  // 52px at most on a laptop or ordinary monitor, and a little more on a very large one.
  "--headline":
    "min((100vw - 2 * var(--gutter)) / 13.6, 7svh, max(28px, min(4.1vw, 52px), min(4.1vw, 4.2svh, 80px)))",
  "--text": "max(13.5px, min(1.1svh, 20px))",
  // From the logo down to the headline, and to the links beside it.
  "--drop": "clamp(14px, 6.5svh, 120px)",
} as CSSProperties;

const LINK =
  "text-paper underline decoration-dim underline-offset-4 transition-colors hover:decoration-paper";
/** Makes a text link tall enough to tap without moving anything around it. */
const TAP = "-my-2 inline-block py-2";

/** Keeps words readable over the picture without covering it. */
const SHADOW =
  "[text-shadow:0_0_14px_rgba(15,16,18,0.95),0_0_3px_rgba(15,16,18,0.8)]";

/** The same for words that sit right on the sunset: a dark edge around each letter, like a film subtitle. */
const OUTLINE =
  "[paint-order:stroke_fill] [-webkit-text-stroke:0.4em_var(--color-ink)] [stroke-linejoin:round]";

/** What someone sees at the main address before they sign in. */
export function LandingPage() {
  const hasWebGL = typeof WebGLRenderingContext !== "undefined";

  return (
    <div
      style={SIZES}
      className="relative flex min-h-dvh flex-col overflow-clip px-(--gutter) font-mono text-(length:--text)"
    >
      {hasWebGL && (
        <Suspense fallback={null}>
          <Backdrop />
        </Suspense>
      )}
      {/* Darkens the sky behind the headline and lets the picture through lower down. */}
      <div
        aria-hidden
        className="pointer-events-none fixed inset-0 bg-[linear-gradient(180deg,rgba(15,16,18,0.85),rgba(15,16,18,0.6)_38%,rgba(15,16,18,0)_66%)]"
      />

      <header className="relative flex items-center gap-[0.65em] pt-[clamp(14px,3.4svh,56px)] [&_svg]:h-[1.15em] [&_svg]:w-auto">
        <Logo />
        <span className="text-[1.04em] tracking-tight text-paper">
          surrender.AI
        </span>
      </header>

      {/* The words sit at the top and the picture owns the rest. It all fits one screen. */}
      <main
        className={cx("relative z-[1] flex-1 pb-[2svh] pt-(--drop)", SHADOW)}
      >
        <h1 className="relative z-[1] text-(length:--headline) font-medium leading-[1.1] tracking-[-0.04em] text-paper">
          {HEADLINE[0]}
          <br />
          <span className="text-fit">{HEADLINE[1]}</span>
        </h1>

        <section className="relative mt-[clamp(10px,4.5svh,72px)] w-fit">
          {/* A soft dark patch behind the words, so the dots never sit under them. */}
          <div
            aria-hidden
            className="absolute -inset-x-[3em] -bottom-[2.5em] -top-[2em] rounded-[3em] bg-ink blur-2xl"
          />

          {/* Wider on a phone held sideways, which has little height to spare. */}
          <div className="relative max-w-[50ch] space-y-[0.9em] leading-[1.6] text-paper/70 [@media(max-height:500px)]:max-w-[80ch]">
            {MANIFESTO.map(([plain, strong, tail]) => (
              <p key={plain} className="text-pretty">
                {plain} <span className="text-paper">{strong}</span>
                {tail}
              </p>
            ))}
          </div>

          <div className="relative mt-[clamp(14px,3.8svh,64px)] flex flex-wrap items-center gap-x-[1.6em] gap-y-[1.1em]">
            <Link
              to={START_PATH}
              className="inline-flex h-[max(44px,2.8em)] items-center text-[1.04em] gap-[0.55em] rounded-[0.6em] bg-paper px-[1.4em] font-medium text-ink transition-colors [text-shadow:none] hover:bg-white"
            >
              Surrender your data
              <ArrowRight className="size-[1.1em]" aria-hidden />
            </Link>
            {/* Small enough that both stay on one line on the narrowest phone. */}
            <div className="whitespace-nowrap text-[min(0.96em,3.7vw)] leading-[1.4] text-paper/70">
              <ul className="flex divide-x divide-dim">
                {METRICS.map(({ value, label }) => (
                  <li key={label} className="px-[0.9em] first:pl-0 last:pr-0">
                    <span className="text-paper">{value}</span> {label}
                  </li>
                ))}
              </ul>
              <p className="mt-[0.2em] text-[0.89em]">{METRICS_SINCE}</p>
            </div>
          </div>
        </section>
      </main>

      <Links />

      <footer className="relative pb-[clamp(12px,3.2svh,48px)] pt-[1svh] text-[0.89em] text-paper/70">
        <div className="relative flex flex-wrap items-center justify-between gap-x-[2em] gap-y-1.5">
          <p className="relative">
            <span
              aria-hidden
              className="absolute -inset-x-8 -inset-y-4 rounded-full bg-ink blur-xl"
            />
            <span className="relative z-[1]">
              Created by{" "}
              <a
                href="https://x.com/thejasonfan"
                target="_blank"
                rel="noreferrer"
                className={cx(LINK, TAP)}
              >
                Jason Fan
              </a>
              , in San Francisco
            </span>
          </p>
          <p className="relative">
            <span
              aria-hidden
              className="absolute -inset-x-8 -inset-y-4 rounded-full bg-ink blur-xl"
            />
            <Link to={PRIVACY_PATH} className={cx("relative z-[1]", LINK, TAP)}>
              Privacy policy
            </Link>
          </p>
        </div>
      </footer>
    </div>
  );
}

/** Beside the headline on a desktop. Anything narrower gets a button above the footer that opens them. */
function Links() {
  const [open, setOpen] = useState(false);

  return (
    // Reversed, so the list opens upward and the button stays under the thumb.
    <nav
      aria-label="Links"
      className={cx(
        "relative z-[1] flex flex-col-reverse items-start lg:absolute lg:right-(--gutter) lg:top-[calc(clamp(14px,3.4svh,56px)+1.6em+var(--drop))]",
        OUTLINE,
      )}
    >
      <button
        type="button"
        aria-expanded={open}
        aria-controls="landing-links"
        onClick={() => setOpen(!open)}
        className="flex min-h-11 items-center gap-[0.9em] text-paper lg:hidden"
      >
        <span aria-hidden className="text-fit">
          {open ? "[x]" : "[+]"}
        </span>
        {open ? "Close" : "Links"}
      </button>
      <ul
        id="landing-links"
        className={cx(
          "sm:max-lg:grid-cols-2 sm:max-lg:gap-x-[3em] lg:block",
          open ? "block sm:max-lg:grid" : "hidden",
        )}
      >
        {LINKS.map(({ symbol, label, href }) => (
          <li key={href}>
            <a
              href={href}
              target="_blank"
              rel="noreferrer"
              className="group flex items-baseline gap-[0.9em] py-[0.4em] leading-[1.4] text-paper lg:text-paper/80 lg:transition-colors lg:hover:text-paper"
            >
              <span aria-hidden className="text-fit">
                {symbol}
              </span>
              <span className="underline decoration-transparent underline-offset-4 transition-colors group-hover:decoration-paper">
                {label}
              </span>
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
