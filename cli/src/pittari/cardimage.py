"""Draw a task definition as a PNG. The CLI no longer saves one; the web app draws the same design."""

from __future__ import annotations

from functools import lru_cache
from importlib import resources
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .cards import LABELS, hours_text
from .rubric import hours_score

# 1200 x 630 is the size link previews use. Drawn at twice that so it stays sharp.
WIDTH, HEIGHT, SCALE = 1200, 630, 2

INK = "#0f1012"
PANEL = "#17181b"
LINE = "#2b2d32"
PAPER = "#efede7"
MUTE = "#92949b"
DIM = "#5f6168"
FIT = "#9aa8ff"
OK = "#7fd1a0"

PAD = 64
LEFT_W = 640
RIGHT_X = 792
RIGHT_W = WIDTH - PAD - RIGHT_X
BARS = ("difficulty", "specClarity", "hours", "verifiability", "completeness")
ADDED, REMOVED = "#7fd1a0", "#f0908a"
TICKS = 50


@lru_cache(maxsize=None)
def _font(family: str, weight: int, size: int) -> ImageFont.FreeTypeFont:
    with resources.as_file(resources.files("pittari") / "fonts" / f"{family}.woff2") as path:
        font = ImageFont.truetype(str(path), size * SCALE)
    font.set_variation_by_axes([weight])
    return font


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int, max_lines: int) -> list[str]:
    """Break text into lines that fit, ending the last one with an ellipsis when it runs over."""
    lines: list[str] = []
    line = ""
    words = text.split()
    for i, word in enumerate(words):
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= width * SCALE or not line:
            line = trial
            continue
        if len(lines) == max_lines - 1:
            rest = " ".join([line, *words[i:]])
            while rest and draw.textlength(rest + "…", font=font) > width * SCALE:
                rest = rest[:-1].rstrip()
            return [*lines, rest + "…"]
        lines.append(line)
        line = word
    return [*lines, line] if line else lines


def _number(n: int) -> str:
    return f"{n:,}"


def _plural(n: int, word: str) -> str:
    return f"{_number(n)} {word}" if n == 1 else f"{_number(n)} {word}s"


def money(estimate: dict) -> str:
    return f"${_number(estimate['lowUsd'])} - ${_number(estimate['highUsd'])}"


def render(card: dict) -> Image.Image:
    img = Image.new("RGB", (WIDTH * SCALE, HEIGHT * SCALE), INK)
    d = ImageDraw.Draw(img)

    def text(x, y, s, font, fill, anchor="la"):
        d.text((x * SCALE, y * SCALE), s, font=font, fill=fill, anchor=anchor)

    def box(x0, y0, x1, y1, fill=None, outline=None, radius=0):
        d.rounded_rectangle((x0 * SCALE, y0 * SCALE, x1 * SCALE, y1 * SCALE), radius * SCALE, fill=fill, outline=outline, width=SCALE)

    agent, task, work, scores = card["agent"], card["task"], card["work"], card["scores"]
    mono = lambda size, weight=400: _font("geist-mono", weight, size)  # noqa: E731
    sans = lambda size, weight=400: _font("geist", weight, size)  # noqa: E731
    display = lambda size, weight=700: _font("bricolage-grotesque", weight, size)  # noqa: E731

    # Who attempted it, and whether anyone has checked the card.
    text(PAD, 64, f"{agent['harnessName']} · {agent['modelName']}", mono(20), PAPER)
    label, color = ("VERIFIED", OK) if card.get("verified") else ("SELF-REPORTED", DIM)
    w = d.textlength(label, font=mono(13, 500)) / SCALE
    box(WIDTH - PAD - w - 24, 58, WIDTH - PAD, 88, outline=color if card.get("verified") else LINE, radius=15)
    text(WIDTH - PAD - 12, 73, label, mono(13, 500), color, "rm")

    # What was attempted.
    text(PAD, 138, " · ".join(task["languages"]), mono(15), DIM)
    title_font = display(54)
    lines = _wrap(d, task["title"], title_font, LEFT_W, 3)
    if len(lines) > 2:
        title_font = display(44)
        lines = _wrap(d, task["title"], title_font, LEFT_W, 3)
    step = round(title_font.size / SCALE * 1.12)
    y = 172
    for line in lines:
        text(PAD, y, line, title_font, PAPER)
        y += step
    y += 14
    for line in _wrap(d, task["summary"], sans(22), LEFT_W, 4 - len(lines) if len(lines) > 1 else 3):
        text(PAD, y, line, sans(22), MUTE)
        y += 32

    # What it may be worth, and how big it was.
    text(PAD, 446, "Estimated value", mono(15), DIM)
    text(PAD, 470, money(card["estimate"]), sans(34, 600), PAPER)
    x = PAD
    for part, fill in (
        (f"+{_number(work['linesAdded'])}  ", ADDED),
        (f"−{_number(work['linesRemoved'])}", REMOVED),
        (f"  ·  {_plural(work['filesTouched'], 'file')}  ·  {_plural(work['commits'], 'commit')}", MUTE),
    ):
        text(x, 566, part, mono(17), fill, "ls")
        x += d.textlength(part, font=mono(17)) / SCALE

    # The headline: how hard this was for the model.
    text(RIGHT_X, 138, LABELS["frontierScore"], mono(15), DIM)
    text(RIGHT_X - 6, 318, str(scores["frontierScore"]), display(176, 800), FIT, "ls")
    lit = round(scores["frontierScore"] / 100 * TICKS)
    gap = RIGHT_W / TICKS
    for i in range(TICKS):
        x = RIGHT_X + i * gap
        box(x, 338, x + gap - 4, 352, fill=FIT if i < lit else LINE, radius=1)

    y = 368
    for key in BARS:
        # Hours are shown as hours, on a bar where each doubling is the same length.
        shown, share = (hours_text(scores[key]), hours_score(scores[key])) if key == "hours" else (str(scores[key]), scores[key])
        text(RIGHT_X, y, LABELS[key], sans(17), MUTE)
        text(WIDTH - PAD, y, shown, mono(17, 500), PAPER, "ra")
        box(RIGHT_X, y + 27, WIDTH - PAD, y + 30, fill=LINE, radius=2)
        if share:
            box(RIGHT_X, y + 27, RIGHT_X + max(RIGHT_W * share / 100, 3), y + 30, fill=PAPER, radius=2)
        y += 35

    # Where it came from. Always there.
    site = "pittari.com"
    text(WIDTH - PAD, 566, site, mono(17, 500), PAPER, "rs")
    # The mark: a P on a grid of squares. Its bowl sits on the same line as the address.
    u = 0.75
    left = WIDTH - PAD - d.textlength(site, font=mono(17, 500)) / SCALE - 12 - 20 * u
    top = 566 - 20 * u
    for x, y, fill in ((0, 0, PAPER), (11, 0, PAPER), (0, 11, PAPER), (0, 22, PAPER), (11, 11, FIT)):
        box(left + x * u, top + y * u, left + (x + 9) * u, top + (y + 9) * u, fill=fill, radius=2.4 * u)
    return img


def save(card: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    render(card).save(path, format="PNG", optimize=True)
    return path
