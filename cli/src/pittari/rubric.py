"""The rubric: the yes/no questions every score on a task definition is worked out from.

A copy ships with the CLI (`rubric.json`). Before a quote, the CLI asks pittari.com for the latest
one: a plain GET with no body, no query and no token, so nothing about this computer or its
sessions is sent. When the server can't be reached, or sends a rubric this version doesn't
understand, the bundled copy is used. Each task definition records the version it was scored with.

Each question answers yes, no or "can't tell", and "can't tell" counts as no. A question does one of:
  group  - adds its weight to a score when the answer is yes (a negative weight takes it away)
  hours  - says the work takes a person more than that many hours
A yes to a question with `cancels` voids the answers to the questions or groups it names.

FrontierScore is a weighted mean of difficulty, spec clarity and hours, scaled down when the work is
hard to verify or incomplete: `scales` gives what it's multiplied by when that score is 0.

The latest rubric also carries `bounties`: the kinds of work buyers are looking for right now, each
with a yes/no question and the range a matching task is worth. They only come from pittari.com. The
bundled copy has none, so a quote made offline never claims demand that may be gone.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from importlib import resources
from typing import Callable

SCHEMA = "pittari.rubric/1"
SCORES = ("difficulty", "specClarity", "verifiability", "completeness")
PARTS = ("difficulty", "specClarity", "hours")  # what FrontierScore is a mean of
SCALES = ("verifiability", "completeness")  # what scales FrontierScore down
BUNDLED = "bundled"
LATEST = "latest"

MAX_QUESTIONS = 64
MAX_ASK = 300
# Each bounty adds a question to every review, so only the first few are used.
MAX_BOUNTIES = 20
MAX_BOUNTY_TITLE = 60
_MAX_USD = 100_000
# Hours above this all look the same to FrontierScore and fill the bar: 2 working months and more.
_HOURS_FULL = 320
# What a rubric from before it could say (`frontierScore.hoursFull`) counted as full: a week and a half.
_HOURS_FULL_BEFORE = 64

_ID = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_VERSION = re.compile(r"^[\w.-]{1,40}$")
# Control characters, and the ones that change the direction text is drawn in.
_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")

Answers = dict[str, "bool | None"]


@dataclass(frozen=True)
class Group:
    score: str
    weight: float
    recency: bool = False  # counted in full only for the newest models


@dataclass(frozen=True)
class Question:
    id: str
    ask: str
    group: str | None = None
    weight: float = 0.0
    cancels: tuple[str, ...] = ()
    hours: float | None = None


@dataclass(frozen=True)
class Bounty:
    """A kind of work buyers are looking for, and what a task of that kind is worth."""

    id: str
    title: str
    ask: str  # yes means the task matches
    low_usd: int
    high_usd: int
    min_score: int = 0  # a task with a lower FrontierScore doesn't match


@dataclass(frozen=True)
class Rubric:
    version: str
    groups: dict[str, Group]
    questions: tuple[Question, ...]
    weights: dict[str, float]  # FrontierScore's parts
    scales: dict[str, float]  # what FrontierScore is multiplied by when that score is 0
    source: str = BUNDLED
    bounties: tuple[Bounty, ...] = ()
    hours_full: float = _HOURS_FULL_BEFORE  # expert hours that count in full toward FrontierScore

    @property
    def ids(self) -> list[str]:
        return [q.id for q in self.questions]


# --- reading one --------------------------------------------------------------


def _number(value, low: float, high: float, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(what)
    return float(value)


def _line(value, most: int) -> str | None:
    """One line of text, or None when it isn't."""
    if not isinstance(value, str) or _UNSAFE.search(value):
        return None
    value = value.strip()
    return value if 1 <= len(value) <= most else None


def _whole(value, low: int, high: int) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else None


def bounties(data, taken: set[str] | frozenset[str] = frozenset()) -> tuple[Bounty, ...]:
    """The bounties this version can use. One it can't read is left out; the rubric still stands.

    `taken` is the rubric's question ids: a bounty's question is asked beside them, so it can't share one.
    """
    out: list[Bounty] = []
    seen = set(taken)
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        id_, est = item.get("id"), item.get("estimate")
        title, ask = _line(item.get("title"), MAX_BOUNTY_TITLE), _line(item.get("ask"), MAX_ASK)
        low = _whole(est.get("lowUsd"), 1, _MAX_USD) if isinstance(est, dict) else None
        high = _whole(est.get("highUsd"), low, _MAX_USD) if low else None
        least = _whole(item.get("minFrontierScore", 0), 0, 100)
        if not isinstance(id_, str) or not _ID.match(id_) or id_ in seen or None in (title, ask, low, high, least):
            continue
        seen.add(id_)
        out.append(Bounty(id_, title, ask, low, high, least))
        if len(out) == MAX_BOUNTIES:
            break
    return tuple(out)


def parse(data, source: str = BUNDLED) -> Rubric:
    """A rubric from its JSON, checked rule by rule. Raises ValueError on anything this version can't use."""
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ValueError("schema")
    version = data.get("version")
    if not isinstance(version, str) or not _VERSION.match(version):
        raise ValueError("version")

    groups: dict[str, Group] = {}
    for name, g in (data.get("groups") or {}).items() if isinstance(data.get("groups"), dict) else []:
        if not _ID.match(name) or not isinstance(g, dict) or g.get("score") not in SCORES:
            raise ValueError(f"groups.{name}")
        groups[name] = Group(g["score"], _number(g.get("weight"), 0, 100, f"groups.{name}.weight"), g.get("recency") is True)
    for score in SCORES:
        if not any(g.score == score and g.weight > 0 for g in groups.values()):
            raise ValueError(f"groups: nothing counts toward {score}")

    raw = data.get("questions")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_QUESTIONS:
        raise ValueError("questions")
    questions: list[Question] = []
    for i, q in enumerate(raw):
        where = f"questions[{i}]"
        if not isinstance(q, dict) or not isinstance(q.get("id"), str) or not _ID.match(q["id"]):
            raise ValueError(f"{where}.id")
        if not isinstance(q.get("ask"), str) or not 1 <= len(q["ask"]) <= MAX_ASK:
            raise ValueError(f"{where}.ask")
        kinds = [k for k in ("group", "hours") if k in q]
        if len(kinds) != 1:
            raise ValueError(f"{where}: needs exactly one of group, hours")
        cancels = q.get("cancels", [])
        if not isinstance(cancels, list) or not all(isinstance(c, str) for c in cancels):
            raise ValueError(f"{where}.cancels")
        questions.append(
            Question(
                id=q["id"],
                ask=q["ask"],
                group=q.get("group"),
                weight=_number(q.get("weight", 0), -10, 10, f"{where}.weight") if "group" in q else 0.0,
                cancels=tuple(cancels),
                hours=_number(q["hours"], 0.1, 10_000, f"{where}.hours") if "hours" in q else None,
            )
        )
        if "group" in q and q["group"] not in groups:
            raise ValueError(f"{where}.group")
    ids = [q.id for q in questions]
    if len(set(ids)) != len(ids):
        raise ValueError("questions: two share an id")
    for q in questions:
        if any(c not in ids and c not in groups for c in q.cancels):
            raise ValueError(f"questions.{q.id}.cancels")
    if not any(q.hours for q in questions):
        raise ValueError("questions: none asks about hours")

    frontier = data.get("frontierScore")
    if not isinstance(frontier, dict) or not isinstance(frontier.get("weights"), dict):
        raise ValueError("frontierScore.weights")
    weights = {k: _number(v, 0, 100, f"frontierScore.weights.{k}") for k, v in frontier["weights"].items()}
    if set(weights) - set(PARTS) or not sum(weights.values()):
        raise ValueError("frontierScore.weights")
    scales_raw = frontier.get("scales", {})
    if not isinstance(scales_raw, dict) or set(scales_raw) - set(SCALES):
        raise ValueError("frontierScore.scales")
    scales = {k: _number(v, 0, 1, f"frontierScore.scales.{k}") for k, v in scales_raw.items()}
    full = _number(frontier.get("hoursFull", _HOURS_FULL_BEFORE), 1, 10_000, "frontierScore.hoursFull")
    return Rubric(version, groups, tuple(questions), weights, scales, source, bounties(data.get("bounties"), set(ids)), full)


def bundled() -> Rubric:
    """The rubric this version of the CLI shipped with."""
    return parse(json.loads(resources.files(__package__).joinpath("rubric.json").read_text(encoding="utf-8")))


def load(fetch: Callable[[], object] | None = None) -> Rubric:
    """The latest rubric when `fetch` gets one this version can use, the bundled one otherwise."""
    if fetch is not None:
        try:
            return parse(fetch(), source=LATEST)
        except Exception:
            pass
    return bundled()


# --- scoring ------------------------------------------------------------------


def _clamp(x: float) -> int:
    return max(0, min(100, round(x)))


def _cancelled(rub: Rubric, answers: Answers) -> set[str]:
    """The questions whose answers don't count, because a yes elsewhere voided them."""
    out: set[str] = set()
    for q in rub.questions:
        if answers.get(q.id) is True:
            for name in q.cancels:
                out |= {x.id for x in rub.questions if x.group == name} if name in rub.groups else {name}
    return out


def _group_share(rub: Rubric, name: str, answers: Answers, cancelled: set[str]) -> float:
    """From 0 to 1: the weight of the yes answers in a group, out of everything it could have scored."""
    members = [q for q in rub.questions if q.group == name]
    full = sum(q.weight for q in members if q.weight > 0)
    got = sum(q.weight for q in members if answers.get(q.id) is True and q.id not in cancelled)
    return max(0.0, min(1.0, got / full)) if full else 0.0


def hours(rub: Rubric, answers: Answers) -> float:
    """How long the work would take a person: between the highest "more than" answered yes and the next one up."""
    steps = sorted({q.hours for q in rub.questions if q.hours})
    passed = [q.hours for q in rub.questions if q.hours and answers.get(q.id) is True]
    if not passed:
        return round(steps[0] / 2, 1)
    low = max(passed)
    above = [h for h in steps if h > low]
    high = above[0] if above else low * 2.5
    return round(math.sqrt(low * high), 1)


def hours_score(h: float, full: float = _HOURS_FULL) -> int:
    """Hours on a 0 to 100 scale. Each doubling counts the same, up to `full`: 2 working months unless a rubric says otherwise."""
    return _clamp(100 * math.log1p(max(h, 0)) / math.log1p(full))


def score(rub: Rubric, answers: Answers, strength: float = 1.0) -> dict[str, float]:
    """The scores from the answers. The same answers always give the same result."""
    cancelled = _cancelled(rub, answers)
    out: dict[str, float] = {}
    for name in SCORES:
        groups = {g: v for g, v in rub.groups.items() if v.score == name}
        total = sum(v.weight for v in groups.values())
        got = sum(v.weight * _group_share(rub, g, answers, cancelled) * (strength if v.recency else 1.0) for g, v in groups.items())
        out[name] = _clamp(100 * got / total)
    out["hours"] = hours(rub, answers)
    parts = {"difficulty": out["difficulty"], "specClarity": out["specClarity"], "hours": hours_score(out["hours"], rub.hours_full)}
    frontier = sum(w * parts[k] for k, w in rub.weights.items()) / sum(rub.weights.values())
    for name, floor in rub.scales.items():
        frontier *= floor + (1 - floor) * out[name] / 100
    return {"frontierScore": _clamp(frontier), **out}
