import {
  lazy,
  Suspense,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";
import { Link } from "react-router-dom";
import { Check, Copy } from "lucide-react";
import { cx, Logo } from "../components/ui";
import { AGENT_PROMPT, INSTALL_COMMAND } from "../lib/cli";
import { APP_URL, FAQ_PATH, PRIVACY_PATH, START_PATH } from "../lib/routes";

const Backdrop = lazy(() => import("../landing/Backdrop"));

/** The first piece is in the accent color. The second and third are the two lines. */
const HEADLINE = ["Get paid", " for teaching", "AI how to work."];

/** Each paragraph's text in turn: plain, highlighted, plain, highlighted. Spaces are part of the text. */
const MANIFESTO: string[][] = [
  [
    "Every time you nudge your agent, correct its work or tell it to fix something, you're defining what good output looks like. ",
    "AI labs want that signal.",
  ],
  [
    "",
    "Pittari",
    " is a tool that reviews your agent sessions, and gives you quotes based on what buyers are actively looking for.",
  ],
  ["", "Private. Open source. Runs locally."],
];

/** Each symbol is three characters wide, like the logo. */
const REPO = "</>";
const ARTICLE = "[=]";
const QUESTION = "[?]";

/** Always on the page, just above the Links button. */
const PINNED_LINKS = [
  {
    symbol: REPO,
    label: "GitHub",
    href: "https://github.com/pittari-hq/pittari",
  },
  // A page on this site, so it opens in the same tab.
  { symbol: QUESTION, label: "FAQs", href: FAQ_PATH },
];

/** Behind the Links button. */
const LINKS = [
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
/**
 * A link inside an outlined block names the edge's color itself. A link someone has already visited
 * doesn't take that color from the block around it: the browser draws the edge in the letters' own
 * color, which turns each word into a blob.
 */
const OUTLINE_COLOR = "[-webkit-text-stroke-color:var(--color-ink)]";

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
        <span className="text-[1.04em] tracking-tight text-paper">Pittari</span>
      </header>

      {/* The words sit at the top and the picture owns the rest. It all fits one screen. */}
      <main
        className={cx("relative z-[1] flex-1 pb-[2svh] pt-(--drop)", SHADOW)}
      >
        <h1 className="relative z-[1] text-(length:--headline) font-medium leading-[1.1] tracking-[-0.04em] text-paper">
          <span className="text-fit">{HEADLINE[0]}</span>
          {HEADLINE[1]}
          <br />
          {HEADLINE[2]}
        </h1>

        <section className="relative mt-[clamp(10px,4.5svh,72px)] w-fit">
          {/* A soft dark patch behind the words, so the dots never sit under them. */}
          <div
            aria-hidden
            className="absolute -inset-x-[3em] -bottom-[2.5em] -top-[2em] rounded-[3em] bg-ink blur-2xl"
          />

          {/* Wider on a phone held sideways, which has little height to spare. */}
          <div className="relative max-w-[50ch] space-y-[0.9em] leading-[1.6] text-paper/70 [@media(max-height:500px)]:max-w-[80ch]">
            {MANIFESTO.map((pieces) => (
              <p key={pieces.join("")} className="text-pretty">
                {pieces.map((text, i) =>
                  i % 2 ? (
                    <span key={i} className="text-paper">
                      {text}
                    </span>
                  ) : (
                    text
                  ),
                )}
              </p>
            ))}
          </div>

          <Start />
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
              .
            </span>
          </p>
          <p className="relative">
            <span
              aria-hidden
              className="absolute -inset-x-8 -inset-y-4 rounded-full bg-ink blur-xl"
            />
            <AppLink
              to={PRIVACY_PATH}
              className={cx("relative z-[1]", LINK, TAP)}
            >
              Privacy policy
            </AppLink>
          </p>
        </div>
      </footer>
    </div>
  );
}

/** Copies text, and says which text was copied for a moment afterward. */
function useCopy() {
  const [copied, setCopied] = useState<string | null>(null);
  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(text);
      setTimeout(() => setCopied((now) => (now === text ? null : now)), 1600);
    } catch {
      // Clipboard is blocked (insecure origin or denied permission). The text stays selectable.
    }
  };
  return [copied, copy] as const;
}

/** The way in. The command is the button; the agent prompt and sign-in are quiet links under it. */
function Start() {
  const [copied, copy] = useCopy();

  return (
    <div className="relative mt-[clamp(14px,3.8svh,64px)] [text-shadow:none]">
      <button
        type="button"
        onClick={() => copy(INSTALL_COMMAND)}
        className="group flex min-h-[max(46px,3em)] max-w-full items-stretch overflow-hidden rounded-[0.6em] bg-paper text-left font-medium text-ink transition-colors hover:bg-white"
      >
        <code className="flex items-center py-[0.6em] pl-[1.2em] pr-[1.3em] font-mono leading-[1.4]">
          <span>
            <span aria-hidden className="select-none text-ink/40">
              ${" "}
            </span>
            {INSTALL_COMMAND}
          </span>
        </code>
        <span className="flex w-[7.2em] shrink-0 items-center justify-center gap-[0.5em] bg-ink/10 transition-colors group-hover:bg-fit/50">
          {copied === INSTALL_COMMAND ? (
            <Check className="size-[1.05em]" aria-hidden />
          ) : (
            <Copy className="size-[1.05em]" aria-hidden />
          )}
          {copied === INSTALL_COMMAND ? "Copied" : "Copy"}
        </span>
      </button>
      <div
        className={cx(
          "mt-[1.1em] flex flex-wrap items-center gap-x-[1.8em] gap-y-[0.4em]",
          SHADOW,
        )}
      >
        <button
          type="button"
          title={AGENT_PROMPT}
          onClick={() => copy(AGENT_PROMPT)}
          className={cx(LINK, TAP)}
        >
          {copied === AGENT_PROMPT ? "Copied" : "Copy agent prompt"}
        </button>
        <AppLink to={START_PATH} className={cx(LINK, TAP)}>
          Sign in
        </AppLink>
      </div>
    </div>
  );
}

/** A page of the web app. On the landing site, which is only this page, it opens the web app's own address. */
function AppLink({
  to,
  className,
  children,
}: {
  to: string;
  className: string;
  children: ReactNode;
}) {
  return APP_URL ? (
    <a href={APP_URL + to} className={className}>
      {children}
    </a>
  ) : (
    <Link to={to} className={className}>
      {children}
    </Link>
  );
}

/** A link with its symbol. One on this site opens in the same tab, any other in a new one. */
function LinkRow({
  symbol,
  label,
  href,
}: {
  symbol: string;
  label: string;
  href: string;
}) {
  const className = cx(
    "group flex items-baseline gap-[0.9em] py-[0.4em] leading-[1.4] text-paper",
    OUTLINE_COLOR,
  );
  const content = (
    <>
      <span aria-hidden className={cx("text-fit", OUTLINE_COLOR)}>
        {symbol}
      </span>
      <span
        className={cx(
          "underline decoration-transparent underline-offset-4 transition-colors group-hover:decoration-paper",
          OUTLINE_COLOR,
        )}
      >
        {label}
      </span>
    </>
  );
  return href.startsWith("/") ? (
    <AppLink to={href} className={className}>
      {content}
    </AppLink>
  ) : (
    <a href={href} target="_blank" rel="noreferrer" className={className}>
      {content}
    </a>
  );
}

/**
 * At the top right on a desktop, above the footer on anything narrower. GitHub and FAQs are
 * always shown, just above the button that opens the rest.
 */
function Links() {
  const [open, setOpen] = useState(false);

  return (
    // Reversed on a phone, so the list opens upward and the button stays under the thumb.
    <nav
      aria-label="Links"
      className={cx(
        "relative z-[1] flex flex-col-reverse items-start lg:absolute lg:right-(--gutter) lg:top-[clamp(14px,3.4svh,56px)] lg:flex-col lg:items-end",
        OUTLINE,
      )}
    >
      {/* One block, so the three symbols line up. */}
      <div>
        <ul>
          {PINNED_LINKS.map((link) => (
            <li key={link.href}>
              <LinkRow {...link} />
            </li>
          ))}
        </ul>
        <button
          type="button"
          aria-expanded={open}
          aria-controls="landing-links"
          onClick={() => setOpen(!open)}
          className="flex min-h-11 items-center gap-[0.9em] text-paper lg:min-h-[2.2em]"
        >
          <span aria-hidden className="text-fit">
            {open ? "[x]" : "[+]"}
          </span>
          {open ? "Close" : "Links"}
        </button>
      </div>
      <ul
        id="landing-links"
        className={cx(
          "sm:max-lg:grid-cols-2 sm:max-lg:gap-x-[3em] lg:mt-[0.8em]",
          open ? "block sm:max-lg:grid" : "hidden",
        )}
      >
        {LINKS.map((link) => (
          <li key={link.href}>
            <LinkRow {...link} />
          </li>
        ))}
      </ul>
    </nav>
  );
}
