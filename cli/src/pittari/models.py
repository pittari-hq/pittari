"""How to show a model's name, and how close the model is to the newest ones.

That closeness feeds the FrontierScore: work the newest models found hard says far more
about a task than work an older model found hard. The table needs upkeep as models ship.
"""

from __future__ import annotations

import re

_DATE = re.compile(r"[-_@]?(20\d{6}|\d{4}-\d{2}-\d{2})$")
_NOISE = re.compile(r"[-_](thinking|high|medium|low|xhigh|max|tiered|preview|latest|fast)\b")
_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")
_CLAUDE = ("fable", "mythos", "opus", "sonnet", "haiku")
_UPPER = {"gpt", "glm", "ai", "oss", "xl", "r1"}
_SMALL = re.compile(r"\b(mini|nano|flash|lite|small|haiku|instant|tiny)\b")

# The newest version of each line when this table was last updated (2026-12). Anything newer counts as current.
NEWEST = {"fable": 5.2, "mythos": 5.2, "opus": 5.5, "sonnet": 5.5, "haiku": 5.5, "gpt": 6.3, "gemini": 4.0}
# How much a line's newest model says about the frontier. The flagship lines are 1.
LINE = {"fable": 1.0, "mythos": 1.0, "gpt": 1.0, "gemini": 1.0, "opus": 0.85, "sonnet": 0.7, "haiku": 0.5}
# Each release behind the newest keeps this share, so a model two releases back counts for well under half.
KEPT_PER_RELEASE = 0.4
# How far apart a line's releases are numbered: Fable 5, 5.1, 5.2 but Opus 5, 5.5.
RELEASE = {"fable": 0.2, "mythos": 0.2, "gpt": 0.2, "opus": 0.5, "sonnet": 0.5, "haiku": 0.5, "gemini": 0.5}
OLDEST = 0.05
SMALL = 0.7  # a mini, flash or lite build of a line
UNKNOWN_STRENGTH = 0.4  # no model named, or a line this table doesn't know


def _tokens(model: str) -> list[str]:
    name = model.strip().lower().split("/")[-1]
    name = _DATE.sub("", name)
    name = _NOISE.sub("", name)
    return [t for t in re.split(r"[-_\s]+", name) if t]


def _version(tokens: list[str]) -> str:
    """`5`, `5` -> `5.5`. Claude ids spell a version as two tokens."""
    numbers = [t for t in tokens if _NUMBER.match(t)]
    if not numbers:
        return ""
    if "." in numbers[0] or len(numbers) == 1 or len(numbers[1]) > 1:
        return numbers[0]
    return f"{numbers[0]}.{numbers[1]}"


def display_name(model: str | None) -> str:
    """`claude-opus-5-5` -> `Opus 5.5`, `gpt-6.2-astra` -> `GPT-6.2 Astra`. Empty when unknown."""
    if not model:
        return ""
    tokens = _tokens(model)
    if not tokens:
        return ""
    family = next((t for t in tokens if t in _CLAUDE), None)
    if family and (tokens[0] == "claude" or len(tokens) <= 3):
        return f"{family.title()} {_version(tokens)}".strip()
    words = []
    for i, t in enumerate(tokens):
        if _NUMBER.match(t) and i == 1 and tokens[0] in _UPPER:
            words[-1] = f"{words[-1]}-{t}"  # GPT-6.2, GLM-5.4
        elif t in _UPPER:
            words.append(t.upper())
        elif _NUMBER.match(t):
            words.append(t)
        else:
            words.append(t.title())
    return " ".join(words)[:40]


def _major(tokens: list[str]) -> float:
    version = _version(tokens)
    try:
        return float(version) if version else 0.0
    except ValueError:
        return 0.0


def _line(tokens: list[str]) -> str | None:
    for name in LINE:
        if name in tokens:
            return name
    return "gpt" if tokens and tokens[0] in ("o3", "o4", "codex") else None


def strength(model: str | None) -> float:
    """From 1.0 for the newest flagship down to a few hundredths for a model several versions old."""
    if not model:
        return UNKNOWN_STRENGTH
    tokens = _tokens(model)
    line = _line(tokens)
    if line is None:
        return UNKNOWN_STRENGTH
    behind = max(0.0, NEWEST[line] - _major(tokens))
    value = LINE[line] * max(OLDEST, KEPT_PER_RELEASE ** (behind / RELEASE[line]))
    if line != "haiku" and _SMALL.search(" ".join(tokens)):
        value *= SMALL
    return round(max(OLDEST, min(1.0, value)), 2)
