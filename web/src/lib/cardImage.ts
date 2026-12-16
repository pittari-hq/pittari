import type { TaskCard } from "../api/types";
import { formatUsdRange } from "./money";
import { formatHours, hoursShare, SCORE_LABELS } from "./scores";

// 1200 x 630 is the size link previews use. Drawn at twice that so it stays sharp.
const WIDTH = 1200;
const HEIGHT = 630;
const SCALE = 2;

// The picture's own colors, as docs/TASK_SCORECARD.md gives them.
const INK = "#0f1012";
const LINE = "#2b2d32";
const PAPER = "#efede7";
const MUTE = "#92949b";
const DIM = "#5f6168";
const FIT = "#9aa8ff";
const OK = "#7fd1a0";
const BAD = "#f08273";

const PAD = 64;
const LEFT_W = 640;
const RIGHT_X = 792;
const RIGHT_W = WIDTH - PAD - RIGHT_X;
const TICKS = 50;
const BARS = [
  "difficulty",
  "specClarity",
  "hours",
  "verifiability",
  "completeness",
] as const;
const SITE = "pittari.com";

const mono = (size: number, weight = 400) =>
  `${weight} ${size}px "Geist Mono Variable", ui-monospace, monospace`;
const sans = (size: number, weight = 400) =>
  `${weight} ${size}px "Geist Variable", system-ui, sans-serif`;
const display = (size: number, weight = 700) =>
  `${weight} ${size}px "Bricolage Grotesque Variable", "Geist Variable", sans-serif`;

const count = (n: number) => n.toLocaleString("en-US");
const plural = (n: number, word: string) =>
  `${count(n)} ${word}${n === 1 ? "" : "s"}`;

/**
 * Break text into lines that fit `width`, ending the last one with an ellipsis when it runs
 * past `maxLines`. `measure` gives a string's width.
 */
export function wrapLines(
  measure: (text: string) => number,
  text: string,
  width: number,
  maxLines: number,
): string[] {
  const words = text.split(/\s+/).filter(Boolean);
  const lines: string[] = [];
  let line = "";
  for (let i = 0; i < words.length; i++) {
    const trial = line ? `${line} ${words[i]}` : words[i];
    if (!line || measure(trial) <= width) {
      line = trial;
      continue;
    }
    if (lines.length === maxLines - 1) {
      let rest = [line, ...words.slice(i)].join(" ");
      while (rest && measure(`${rest}…`) > width)
        rest = rest.slice(0, -1).trimEnd();
      return [...lines, `${rest}…`];
    }
    lines.push(line);
    line = words[i];
  }
  return line ? [...lines, line] : lines;
}

/** "pittari-add-offline-sync.png", from the task's title. */
export function pngName(card: TaskCard): string {
  const slug = card.task.title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60)
    .replace(/-+$/, "");
  return `pittari-${slug || card.id}.png`;
}

// Where a string's (x, y) sits: left or right, and its top, baseline or middle.
type Anchor = "lt" | "lb" | "rt" | "rb" | "rm";

/**
 * The same picture the full-size card shows on the page, on a 2400 x 1260 canvas. Off the
 * page where the browser can: a canvas on the page saves only when the page is idle, which
 * takes seconds while anything on it is moving.
 */
function draw(card: TaskCard): HTMLCanvasElement | OffscreenCanvas {
  const canvas =
    typeof OffscreenCanvas === "undefined"
      ? document.createElement("canvas")
      : new OffscreenCanvas(1, 1);
  canvas.width = WIDTH * SCALE;
  canvas.height = HEIGHT * SCALE;
  const c = canvas.getContext("2d") as
    CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D | null;
  if (!c) throw new Error("This browser can't draw the picture.");
  c.scale(SCALE, SCALE);
  c.fillStyle = INK;
  c.fillRect(0, 0, WIDTH, HEIGHT);

  const widthOf = (s: string, font: string) => {
    c.font = font;
    return c.measureText(s).width;
  };
  const text = (
    x: number,
    y: number,
    s: string,
    font: string,
    fill: string,
    anchor: Anchor = "lt",
  ) => {
    c.font = font;
    c.fillStyle = fill;
    c.textAlign = anchor[0] === "r" ? "right" : "left";
    c.textBaseline = "alphabetic";
    const m = c.measureText(s);
    const up = m.fontBoundingBoxAscent;
    const down = m.fontBoundingBoxDescent;
    const baseline =
      anchor[1] === "t" ? y + up : anchor[1] === "m" ? y + (up - down) / 2 : y;
    c.fillText(s, x, baseline);
  };
  const box = (
    x0: number,
    y0: number,
    x1: number,
    y1: number,
    radius: number,
    fill?: string,
    outline?: string,
  ) => {
    c.beginPath();
    c.roundRect(x0, y0, x1 - x0, y1 - y0, radius);
    if (fill) {
      c.fillStyle = fill;
      c.fill();
    }
    if (outline) {
      c.strokeStyle = outline;
      c.lineWidth = 1;
      c.stroke();
    }
  };

  const { agent, task, work, scores } = card;

  // Who attempted it, and whether Pittari has checked it.
  text(PAD, 64, `${agent.harnessName} · ${agent.modelName}`, mono(20), PAPER);
  const label = card.verified ? "VERIFIED" : "SELF-REPORTED";
  const labelWidth = widthOf(label, mono(13, 500));
  box(
    WIDTH - PAD - labelWidth - 24 + 0.5,
    58.5,
    WIDTH - PAD - 0.5,
    87.5,
    14.5,
    undefined,
    card.verified ? OK : LINE,
  );
  text(
    WIDTH - PAD - 12,
    73,
    label,
    mono(13, 500),
    card.verified ? OK : DIM,
    "rm",
  );

  // What was attempted.
  text(PAD, 138, task.languages.join(" · "), mono(15), DIM);
  let titleSize = 54;
  let title = wrapLines((s) => widthOf(s, display(54)), task.title, LEFT_W, 3);
  if (title.length > 2) {
    titleSize = 44;
    title = wrapLines((s) => widthOf(s, display(44)), task.title, LEFT_W, 3);
  }
  let y = 172;
  for (const line of title) {
    text(PAD, y, line, display(titleSize), PAPER);
    y += Math.round(titleSize * 1.12);
  }
  y += 14;
  const summary = wrapLines(
    (s) => widthOf(s, sans(22)),
    task.summary,
    LEFT_W,
    title.length > 1 ? 4 - title.length : 3,
  );
  for (const line of summary) {
    text(PAD, y, line, sans(22), MUTE);
    y += 32;
  }

  // What it could be worth, and how big it was.
  text(PAD, 446, "Estimated value", mono(15), DIM);
  if (card.bounty) {
    text(
      PAD + widthOf("Estimated value", mono(15)),
      446,
      ` · ${card.bounty.title} bounty`,
      mono(15),
      FIT,
    );
  }
  text(PAD, 468, formatUsdRange(card.estimate), display(36), PAPER);
  let x = PAD;
  for (const [part, fill] of [
    [`+${count(work.linesAdded)}  `, OK],
    [`−${count(work.linesRemoved)}`, BAD],
    [
      `  ·  ${plural(work.filesTouched, "file")}  ·  ${plural(work.commits, "commit")}`,
      MUTE,
    ],
  ]) {
    text(x, 566, part, mono(17), fill, "lb");
    x += widthOf(part, mono(17));
  }

  // The headline: how hard this was for the model.
  text(RIGHT_X, 138, SCORE_LABELS.frontierScore, mono(15), DIM);
  text(
    RIGHT_X - 6,
    318,
    String(scores.frontierScore),
    display(176, 800),
    FIT,
    "lb",
  );
  const lit = Math.round((scores.frontierScore / 100) * TICKS);
  const gap = RIGHT_W / TICKS;
  for (let i = 0; i < TICKS; i++) {
    const left = RIGHT_X + i * gap;
    box(left, 338, left + gap - 4, 352, 1, i < lit ? FIT : LINE);
  }

  y = 368;
  for (const key of BARS) {
    // Hours are shown as hours, on a bar where each doubling is the same length.
    const hours = key === "hours";
    const share = hours ? hoursShare(scores.hours) : scores[key];
    const shown = hours ? formatHours(scores.hours) : String(scores[key]);
    text(RIGHT_X, y, SCORE_LABELS[key], sans(17), MUTE);
    text(WIDTH - PAD, y, shown, mono(17, 500), PAPER, "rt");
    box(RIGHT_X, y + 27, WIDTH - PAD, y + 30, 1.5, LINE);
    if (share > 0) {
      box(
        RIGHT_X,
        y + 27,
        RIGHT_X + Math.max((RIGHT_W * share) / 100, 3),
        y + 30,
        1.5,
        PAPER,
      );
    }
    y += 35;
  }

  // Where it came from. Always there.
  text(WIDTH - PAD, 566, SITE, mono(17, 500), PAPER, "rb");
  // The mark: a P on a grid of squares. Its bowl sits on the same line as the address.
  const u = 0.75;
  const markLeft = WIDTH - PAD - widthOf(SITE, mono(17, 500)) - 12 - 20 * u;
  const markTop = 566 - 20 * u;
  for (const [sx, sy, fill] of [
    [0, 0, PAPER],
    [11, 0, PAPER],
    [0, 11, PAPER],
    [0, 22, PAPER],
    [11, 11, FIT],
  ] as const) {
    box(
      markLeft + sx * u,
      markTop + sy * u,
      markLeft + (sx + 9) * u,
      markTop + (sy + 9) * u,
      2.4 * u,
      fill,
    );
  }
  return canvas;
}

/** A task scorecard as a PNG: the full-size card, 1200 x 630 at twice the pixels. */
export async function cardPng(card: TaskCard): Promise<Blob> {
  // A canvas draws only with fonts that have loaded, and each loads the parts its text needs.
  const words = JSON.stringify(card) + SITE + "·−…";
  await Promise.all(
    [mono(17), mono(17, 500), sans(17), display(44), display(176, 800)].map(
      (font) => document.fonts.load(font, words),
    ),
  );
  const canvas = draw(card);
  if ("convertToBlob" in canvas)
    return canvas.convertToBlob({ type: "image/png" });
  return new Promise((resolve, reject) =>
    canvas.toBlob(
      (blob) =>
        blob ? resolve(blob) : reject(new Error("The picture didn't save.")),
      "image/png",
    ),
  );
}

/** Save each task scorecard as its own PNG, named after its title. */
export async function downloadCardPngs(cards: TaskCard[]): Promise<void> {
  const used = new Set<string>();
  for (const card of cards) {
    let name = pngName(card);
    for (let n = 2; used.has(name); n++)
      name = pngName(card).replace(/\.png$/, `-${n}.png`);
    used.add(name);

    const url = URL.createObjectURL(await cardPng(card));
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
    // Browsers drop downloads that start in the same instant.
    if (cards.length > 1) await new Promise((done) => setTimeout(done, 250));
  }
}
