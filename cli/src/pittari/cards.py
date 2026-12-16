"""Task definitions: a short public summary of one session, made on this machine.

A definition says what was attempted, which agent and model attempted it, how the model did and how
large the work was. It holds no code and no session text. The format is in docs/TASK_DEFINITION.md.
(The code calls one a card, its first name.)

Three steps, kept apart on purpose:
  facts   - counted from the session (lines, files, prompts, failed steps, tests). No judgment.
  review  - a few narrow questions about the session, and the rubric's yes/no questions (`review.py`).
  scores  - arithmetic on the answers (`rubric.py`). The same answers always give the same result.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import heapq
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import __version__, adapters, models, review, worklog
from . import rubric as R
from . import schema as S

SCHEMA = "pittari.task-definition/2"
URL = "https://pittari.com"
SCORES = ("frontierScore", "difficulty", "specClarity", "verifiability", "completeness")  # each a whole number from 0 to 100
# What each score is called wherever a person reads it. The web app uses the same names.
LABELS = {
    "frontierScore": "FrontierScore",
    "difficulty": "Difficulty",
    "specClarity": "Spec clarity",
    "hours": "Expert time",
    "verifiability": "Verifiability",
    "completeness": "Completeness",
}
MAX_HOURS = 10_000
MAX_UPLOAD = 20

# A session smaller than this isn't a task worth defining.
MIN_LINES = 20
# The picking: far more sessions are kept in memory than are asked for, so work a subagent did can
# still be added to its parent before the ranking is final, and the review has enough to choose from.
_KEEP = 60
# No more than this many of the definitions asked for may come from one project, while others have something to offer.
PER_PROJECT = 2
# Sessions are reviewed this many at once, strongest first. The reviewing stops after a batch that
# changes nothing about which definitions are kept, so the reviewer and not a word pattern has the
# last say, and no fixed number decides how many sessions get a review.
BATCH = 8
# A gap longer than this between two steps is time away, not time working.
_IDLE_S = 300

_ID = re.compile(r"^tc_[0-9a-f]{24}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


@dataclass
class Facts:
    """What the session itself says, with no judgment in it."""

    session_id: str
    agent: str
    model: str | None
    started_at: dt.datetime | None
    minutes: int
    steering: int  # minutes the person spent steering the agent
    prompts: int  # messages from the person
    interruptions: int  # times the person stopped the agent mid-turn
    tool_errors: int
    recoveries: int
    lines_added: int
    lines_removed: int
    files: int
    commits: int
    languages: list[str]
    fingerprint: str
    project_id: str | None = None
    tests: bool = False  # tests were run, or a test file changed
    first_message_chars: int = 0
    opening: str = ""  # a hash of how the session began, which a resumed or forked copy shares

    @property
    def id(self) -> str:
        return card_id(self.agent, self.opening)

    @property
    def follow_ups(self) -> int:
        return max(self.prompts - 1, 0)

    @property
    def lines(self) -> int:
        return self.lines_added + self.lines_removed


@dataclass
class Candidate:
    facts: Facts
    outline: review.Outline
    rough: int  # the FrontierScore from rules alone, used to choose which sessions to review
    order: int = 0  # the order sessions were read in, so equal sessions rank the same way every time

    @property
    def rank(self) -> tuple:
        return (self.rough, self.facts.lines, -self.order)

    def __lt__(self, other: "Candidate") -> bool:
        return self.rank < other.rank


# --- facts --------------------------------------------------------------------


# A resumed or forked session starts with a copy of the one it came from. Two sessions that only
# share a first message have parted ways by now, because the agent's own words and actions differ.
OPENING_STEPS = 6


def opening(steps: list[dict]) -> str:
    """A hash of how a session began. It's the same for every copy of the session."""
    return fingerprint(steps[:OPENING_STEPS])


def fingerprint(steps: list[dict]) -> str:
    """A SHA-256 of the session's content. It commits a definition to one session without revealing it."""
    h = hashlib.sha256()
    for s in steps:
        row = [s.get("role"), s.get("kind"), s.get("text"), s.get("tool_name"), s.get("tool_input"), s.get("tool_output")]
        h.update(json.dumps(row, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8", "replace"))
        h.update(b"\n")
    return h.hexdigest()


def active_minutes(steps: list[dict]) -> int:
    """Time spent working, leaving out the gaps when the session sat idle."""
    times = sorted(t for t in (s.get("timestamp") for s in steps) if isinstance(t, dt.datetime))
    seconds = sum(min((b - a).total_seconds(), _IDLE_S) for a, b in zip(times, times[1:]))
    return round(seconds / 60)


def facts_of(session: dict, steps: list[dict]) -> Facts:
    work = worklog.read(steps)
    errors = int(session.get("num_tool_errors") or 0)
    return Facts(
        session_id=session["session_id"],
        agent=session["agent"],
        model=session.get("model"),
        started_at=session.get("started_at"),
        minutes=active_minutes(steps),
        steering=review.steering_minutes(steps),
        prompts=len([s for s in steps if review.is_human_prompt(s)]),
        interruptions=int(session.get("num_interruptions") or 0),
        tool_errors=errors,
        recoveries=min(int(session.get("num_error_recoveries") or 0), errors),
        lines_added=work.lines_added,
        lines_removed=work.lines_removed,
        files=len(work.files),
        commits=work.commits,
        languages=work.languages(),
        fingerprint=fingerprint(steps),
        opening=opening(steps),
        project_id=session.get("project_id"),
        tests=work.tests,
        first_message_chars=next((len(s["text"].strip()) for s in steps if review.is_human_prompt(s)), 0),
    )


def with_subagents(f: Facts, work: list[int] | None) -> Facts:
    """The same facts with the work the session's subagents did added in: lines, files, failed steps and recoveries."""
    if not work:
        return f
    added, removed, files, errors, recoveries, tests = work
    return replace(
        f,
        lines_added=f.lines_added + added,
        lines_removed=f.lines_removed + removed,
        files=f.files + files,
        tool_errors=f.tool_errors + errors,
        recoveries=f.recoveries + recoveries,
        tests=f.tests or bool(tests),
    )


def worth_a_card(session: dict, f: Facts) -> bool:
    return f.prompts >= 1 and f.files >= 1 and f.lines >= MIN_LINES and not session.get("parent_session_id")


# --- scores -------------------------------------------------------------------


def rule_answers(f: Facts, r: review.Review) -> R.Answers:
    """The rubric questions plain rules can answer from the facts and the rough review. Rough, like the rules."""
    fixes = r.corrections + r.missed_bugs
    # The time the person spent steering the agent is the strongest measured clue to how long the work takes
    # without AI, so the rules take it as it is. The agent's working time and the amount of code say little: the
    # time goes into working out the right code, not into writing it.
    rough_hours = f.steering / 60
    return {
        "missed_criterion": fixes > 0 or (r.first_attempt is not None and r.first_attempt < 1),
        "person_found_bug": r.missed_bugs > 0,
        # Whether the person finished part of it themselves is `person_finished_part`: rules can't tell.
        "left_unfinished": r.completed is False,
        "wrong_approach": f.tool_errors >= 8,
        "cross_cutting": f.files >= 10,
        "goal_up_front": f.first_message_chars >= 80,
        "agreed_done": fixes == 0,
        "over_1h": rough_hours > 1,
        "over_4h": rough_hours > 4,
        "over_16h": rough_hours > 16,
        "over_40h": rough_hours > 40,
        "over_80h": rough_hours > 80,
        "over_160h": rough_hours > 160,
        "over_320h": rough_hours > 320,
        "tests_ran": f.tests,
        "requirements_met": r.completed,
        "person_accepted": r.completed,
        "committed": f.commits > 0,
    }


# Questions the session's own record answers. The record wins over the reviewer.
FACT_QUESTIONS = ("tests_ran", "committed")


def answers(f: Facts, r: review.Review, rub: R.Rubric) -> R.Answers:
    """One answer for every question in the rubric: the reviewer's where it gave one, the rules' otherwise."""
    rules = rule_answers(f, r)
    given = r.answers if r.by != review.RULES else {}
    out = {q: given[q] if q in given else rules.get(q) for q in rub.ids}
    for q in FACT_QUESTIONS:
        if q in out:
            out[q] = rules[q]
    return out


_bundled: R.Rubric | None = None


def score(f: Facts, r: review.Review, rub: R.Rubric | None = None) -> dict:
    """The scores and the answers they came from. See docs/TASK_DEFINITION.md for what each means."""
    global _bundled
    if rub is None:
        rub = _bundled = _bundled or R.bundled()
    given = answers(f, r, rub)
    # Struggle counts in full only for the newest models: what an older model found hard, a newer one may not.
    return {"scores": R.score(rub, given, models.strength(f.model)), "answers": given}


def hours_text(h: float) -> str:
    """"45 min", "2.5 h", "25 h"."""
    if h < 1:
        return f"{round(h * 60)} min"
    return f"{h:.1f} h".replace(".0 h", " h") if h < 10 else f"{round(h)} h"


def _round_money(x: float) -> int:
    step = 5 if x < 100 else 10 if x < 500 else 50
    return max(step, int(round(x / step)) * step)


def bounty(rub: R.Rubric, r: review.Review, frontier: int) -> R.Bounty | None:
    """The bounty this task matches, if any. Only a reviewing agent can say so: the rules can't tell.

    When it matches several, the one worth the most.
    """
    if r.by == review.RULES:
        return None
    hits = [b for b in rub.bounties if r.answers.get(b.id) is True and frontier >= b.min_score]
    return max(hits, key=lambda b: (b.high_usd, b.low_usd), default=None)


def estimate(frontier: int, match: R.Bounty | None = None) -> dict[str, int]:
    """A rough value range for the task behind a definition, from its FrontierScore. Not an offer.

    A task that matches a bounty is worth at least what buyers pay for that kind of work.
    """
    low = 5 * 60 ** (frontier / 100)
    out = {"lowUsd": _round_money(low), "highUsd": _round_money(low * 3.5)}
    if match:
        out = {"lowUsd": max(out["lowUsd"], match.low_usd), "highUsd": max(out["highUsd"], match.high_usd)}
    return out


# --- the card -----------------------------------------------------------------


def card_id(agent: str, opening_hash: str) -> str:
    """One id for a task, whichever copy of its session it was made from, so a newer definition replaces the older."""
    return "tc_" + hashlib.sha256(f"{agent}\n{opening_hash}".encode()).hexdigest()[:24]


def session_card_id(agent: str, session_id: str) -> str:
    """The id definitions had before 0.3, made from the session's id."""
    return "tc_" + hashlib.sha256(f"{agent}\n{session_id}".encode()).hexdigest()[:24]


def _harness_name(agent: str) -> str:
    try:
        return adapters.get(agent).display_name
    except ValueError:
        return agent


def build(f: Facts, r: review.Review, now: dt.datetime | None = None, rub: R.Rubric | None = None) -> dict:
    rub = rub or R.bundled()
    result = score(f, r, rub)
    scores = result["scores"]
    now = now or dt.datetime.now(dt.timezone.utc)
    month = (f.started_at or now).strftime("%Y-%m")
    match = bounty(rub, r, scores["frontierScore"])
    return {
        "schema": SCHEMA,
        "id": f.id,
        "createdAt": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "task": {
            "title": r.title,
            "summary": r.summary,
            "category": r.category,
            "languages": f.languages,
            "completed": r.completed,
            "acceptanceCriteria": r.criteria,
        },
        "agent": {
            "harness": f.agent,
            "harnessName": _harness_name(f.agent),
            "model": f.model or "unknown",
            "modelName": models.display_name(f.model) or "Unknown model",
        },
        "work": {
            "linesAdded": f.lines_added,
            "linesRemoved": f.lines_removed,
            "filesTouched": f.files,
            "commits": f.commits,
            "prompts": f.prompts,
            "minutes": f.minutes,
            "month": month,
        },
        "scores": scores,
        "rubric": {"version": rub.version, "answers": result["answers"]},
        "counts": {"corrections": r.corrections, "interruptions": f.interruptions, "missedBugs": r.missed_bugs},
        "estimate": estimate(scores["frontierScore"], match),
        # Named with its title as it was today: bounties come and go.
        **({"bounty": {"id": match.id, "title": match.title}} if match else {}),
        "fingerprint": f.fingerprint,
        "verified": False,
        "reviewedBy": r.by,
        "cliVersion": __version__,
        "url": URL,
    }


def _count(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def problems(card: dict) -> list[str]:
    """What breaks the format's rules. Empty when the definition is valid. The server checks the same things."""
    out: list[str] = []

    def need(ok: bool, what: str) -> None:
        if not ok:
            out.append(what)

    if not isinstance(card, dict):
        return ["not an object"]
    task, agent, work = card.get("task") or {}, card.get("agent") or {}, card.get("work") or {}
    scores, counts, est = card.get("scores") or {}, card.get("counts") or {}, card.get("estimate") or {}
    need(card.get("schema") == SCHEMA, "schema")
    need(isinstance(card.get("id"), str) and bool(_ID.match(card["id"])), "id")
    need(isinstance(task.get("title"), str) and 1 <= len(task["title"]) <= review.TITLE_MAX, "task.title")
    need(isinstance(task.get("summary"), str) and len(task["summary"]) <= review.SUMMARY_MAX, "task.summary")
    need(task.get("category") in review.CATEGORIES, "task.category")
    langs = task.get("languages")
    need(isinstance(langs, list) and len(langs) <= 3 and all(isinstance(x, str) and 0 < len(x) <= 30 for x in langs), "task.languages")
    need(task.get("completed") in (True, False, None), "task.completed")
    criteria = task.get("acceptanceCriteria")
    need(
        isinstance(criteria, list)
        and len(criteria) <= review.CRITERIA_MAX
        and all(isinstance(x, str) and 0 < len(x) <= review.CRITERION_MAX for x in criteria),
        "task.acceptanceCriteria",
    )
    for key in ("harness", "harnessName", "model", "modelName"):
        need(isinstance(agent.get(key), str) and 0 < len(agent[key]) <= 80, f"agent.{key}")
    for key in ("linesAdded", "linesRemoved", "filesTouched", "commits", "prompts", "minutes"):
        need(_count(work.get(key)), f"work.{key}")
    need(isinstance(work.get("month"), str) and bool(_MONTH.match(work["month"])), "work.month")
    for key in SCORES:
        need(_count(scores.get(key)) and scores[key] <= 100, f"scores.{key}")
    hours = scores.get("hours")
    need(isinstance(hours, (int, float)) and not isinstance(hours, bool) and 0 <= hours <= MAX_HOURS, "scores.hours")
    rub = card.get("rubric") or {}
    given = rub.get("answers")
    need(isinstance(rub.get("version"), str) and bool(R._VERSION.match(rub["version"])), "rubric.version")
    need(
        isinstance(given, dict)
        and len(given) <= R.MAX_QUESTIONS
        and all(isinstance(k, str) and R._ID.match(k) and v in (True, False, None) for k, v in given.items()),
        "rubric.answers",
    )
    for key in ("corrections", "interruptions", "missedBugs"):
        need(_count(counts.get(key)), f"counts.{key}")
    need(_count(est.get("lowUsd")) and _count(est.get("highUsd")) and est["lowUsd"] <= est["highUsd"], "estimate")
    if card.get("bounty") is not None:
        matched = card["bounty"] if isinstance(card["bounty"], dict) else {}
        need(isinstance(matched.get("id"), str) and bool(R._ID.match(matched["id"])), "bounty.id")
        need(isinstance(matched.get("title"), str) and 1 <= len(matched["title"]) <= R.MAX_BOUNTY_TITLE, "bounty.title")
    need(isinstance(card.get("fingerprint"), str) and bool(_HEX64.match(card["fingerprint"])), "fingerprint")
    need(card.get("verified") is False, "verified")
    need(isinstance(card.get("reviewedBy"), str) and 0 < len(card["reviewedBy"]) <= 40, "reviewedBy")
    need(card.get("url") == URL, "url")
    return out


# --- choosing sessions --------------------------------------------------------


def _spread(ranked: list, count: int, per_project: int, project=lambda c: c.facts.project_id) -> list:
    """The first `count` of a ranked list, taking no more than `per_project` from one project while others remain."""
    taken, passed, used = [], [], {}
    for item in ranked:
        key = project(item)
        if key is not None and used.get(key, 0) >= per_project:
            passed.append(item)
            continue
        used[key] = used.get(key, 0) + 1
        taken.append(item)
    return (taken + passed)[:count] if len(taken) < count else taken[:count]


@dataclass
class CardSink:
    """Takes each session as it is read and keeps the ones most worth defining.

    Only an outline of the strongest stays in memory, so a machine with thousands of
    sessions doesn't hold them all.
    """

    limit: int
    seen: int = 0
    eligible: int = 0
    _heap: list[Candidate] = field(default_factory=list)
    _subagents: dict[tuple[str, str], list[int]] = field(default_factory=dict)  # by the session that started them

    def write(self, session: dict, turns: list[dict], steps: list[dict], runs: list[dict]) -> None:
        self.seen += 1
        f = facts_of(session, steps)
        if session.get("parent_session_id"):
            # A subagent's work belongs to the session that started it.
            total = self._subagents.setdefault((f.agent, str(session["parent_session_id"])), [0, 0, 0, 0, 0, 0])
            for i, n in enumerate((f.lines_added, f.lines_removed, f.files, f.tool_errors, f.recoveries, int(f.tests))):
                total[i] += n
            return
        if not worth_a_card(session, f):
            return
        self.eligible += 1
        o = review.outline(steps)
        candidate = Candidate(f, o, score(f, review.by_rules(o))["scores"]["frontierScore"], order=self.eligible)
        if len(self._heap) < max(_KEEP, self.limit * 6):
            heapq.heappush(self._heap, candidate)
        elif self._heap[0] < candidate:
            heapq.heapreplace(self._heap, candidate)

    def best(self) -> list[Candidate]:
        """The sessions worth reviewing, in the order to review them: strongest first, a batch at a time."""
        ranked: list[Candidate] = []
        for c in self._heap:
            f = with_subagents(c.facts, self._subagents.get((c.facts.agent, c.facts.session_id)))
            ranked.append(replace(c, facts=f, rough=score(f, review.by_rules(c.outline))["scores"]["frontierScore"]))
        ranked.sort(reverse=True)
        # A resumed or forked session repeats the one it came from. Keep the stronger of the two.
        ids: set[str] = set()
        distinct = [c for c in ranked if not (c.facts.id in ids or ids.add(c.facts.id))]
        # One project gets the same share of each batch as it may have of the definitions kept.
        share = max(1, BATCH * PER_PROJECT // self.limit)
        ordered: list[Candidate] = []
        while distinct:
            batch = _spread(distinct, BATCH, share)
            ordered += batch
            taken = {id(c) for c in batch}
            distinct = [c for c in distinct if id(c) not in taken]
        return ordered


def make(
    candidates: list[Candidate],
    reviewer: str = review.RULES,
    limit: int | None = None,
    on_card=None,
    rub: R.Rubric | None = None,
    remembered: Path | None = None,
) -> list[dict]:
    """Review sessions a batch at a time and build their definitions. The `limit` best are returned, highest FrontierScore first.

    The reviewing stops after a batch that changes nothing about which definitions are kept. With no
    `limit`, every session is reviewed. `remembered` is the folder of reviews already made.
    """
    rub = rub or R.bundled()

    def one(c: Candidate) -> dict:
        card = build(c.facts, review.review(c.outline, reviewer, rub, remembered), rub=rub)
        if on_card:
            on_card(card)
        return card

    def kept(pairs: list[tuple[dict, Candidate]]) -> list[dict]:
        ranked = sorted(pairs, key=lambda pair: -pair[0]["scores"]["frontierScore"])  # equal scores keep their order
        if limit is not None:
            ranked = _spread(ranked, limit, PER_PROJECT, project=lambda pair: pair[1].facts.project_id)
        return [card for card, _c in ranked]

    pairs: list[tuple[dict, Candidate]] = []
    before: list[str] | None = None
    with ThreadPoolExecutor(max_workers=BATCH) as pool:
        run = map if reviewer == review.RULES else pool.map
        for start in range(0, len(candidates), BATCH):
            batch = candidates[start : start + BATCH]
            pairs += zip(run(one, batch), batch)
            now = [card["id"] for card in kept(pairs)]
            if limit is not None and now == before:
                break
            before = now
    return kept(pairs)


# --- on disk ------------------------------------------------------------------


def save(card: dict, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{card['id']}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(card, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


# Which session each saved definition came from. It stays on this computer: `pittari upload` reads it
# to send that exact session.
SESSIONS_FILE = "sessions.json"


def replace_all(made: list[dict], folder: Path, sessions: dict[str, tuple[str, str]]) -> None:
    """Save a quote's definitions in place of the last quote's, so the folder holds what was just shown."""
    for card in made:
        save(card, folder)
    keep = {card["id"] for card in made}
    for old in folder.glob("tc_*.json"):
        if old.stem not in keep:
            old.unlink(missing_ok=True)
    mine = {i: {"agent": a, "sessionId": sid} for i, (a, sid) in sessions.items() if i in keep}
    tmp = folder / (SESSIONS_FILE + ".tmp")
    tmp.write_text(json.dumps(mine, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, folder / SESSIONS_FILE)


def saved_sessions(folder: Path) -> dict[str, tuple[str, str]]:
    """The (agent, session id) each saved definition came from. Empty for a folder saved before 0.3."""
    try:
        raw = json.loads((folder / SESSIONS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out = {}
    for i, v in raw.items():
        if isinstance(v, dict) and isinstance(v.get("agent"), str) and isinstance(v.get("sessionId"), str):
            out[i] = (v["agent"], v["sessionId"])
    return out


def load_all(folder: Path) -> list[dict]:
    """The valid definitions in a folder, highest FrontierScore first."""
    found = []
    for path in sorted(folder.glob("tc_*.json")) if folder.is_dir() else []:
        try:
            card = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not problems(card):
            found.append(card)
    return sorted(found, key=lambda card: -card["scores"]["frontierScore"])
