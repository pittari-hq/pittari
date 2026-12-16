"""Discover sessions across installed AI tools, parse them, and link each to its repo.

Sessions are processed one source at a time and handed to a sink as they are
parsed, so memory stays flat however much history a machine holds. Only small
per-session summaries are kept for the on-screen report.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from . import adapters, estimate, projects, repos, review, schema, scrub, toolruns, workfiles
from .config import Config

log = logging.getLogger("pittari")

_TEXT_STEP_FIELDS = ("text", "tool_input", "tool_output", "raw")
_TEXT_TURN_FIELDS = ("user_prompt", "assistant_response", "assistant_text_all", "next_user_message")
_TEXT_SESSION_FIELDS = ("title", "first_user_prompt", "final_assistant_message", "extra")

# Used to weight a source that is a folder, or whose size cannot be read.
_DEFAULT_WEIGHT = 256 * 1024


class Sink(Protocol):
    """Receives each parsed session as soon as it is ready."""

    def write(self, session: dict, turns: list[dict], steps: list[dict], runs: list[dict]) -> None: ...


class Progress(Protocol):
    """Told how much work there is, then how much is done."""

    def start(self, total_sources: int, total_bytes: int) -> None: ...

    def advance(self, agent: str, done_bytes: int, sessions: int) -> None: ...


@dataclass
class WorkItem:
    adapter: adapters.Adapter
    path: Path
    weight: int
    import_agent: str | None = None


@dataclass
class CollectionResult:
    sessions: list[dict] = field(default_factory=list)  # small summaries, not full rows
    repos: list[dict] = field(default_factory=list)
    projects: list[dict] = field(default_factory=list)  # every session belongs to exactly one
    agent_counts: dict[str, int] = field(default_factory=dict)  # sessions per tool, subagent sessions included
    subagent_counts: dict[str, int] = field(default_factory=dict)  # how many of those a subagent ran
    turn_count: int = 0
    step_count: int = 0
    tool_run_count: int = 0
    content_tokens: int = 0
    secrets_removed: int = 0  # replacements made: one key pasted fifty times counts fifty
    secrets_found: int = 0  # different secrets: that key counts once
    duplicates_skipped: int = 0
    failed_sources: list[tuple[str, str, str]] = field(default_factory=list)  # (tool, path, error)
    tools_checked: list[str] = field(default_factory=list)
    # What `tally` needs to describe a repo or project again after sessions are left out.
    repo_idents: dict[str, dict] = field(default_factory=dict)
    project_info: dict[str, dict] = field(default_factory=dict)  # `files` lists a project's working files


def _source_weight(path: Path) -> int:
    try:
        if path.is_file():
            return max(path.stat().st_size, 1)
    except OSError:
        pass
    return _DEFAULT_WEIGHT


def plan(
    cfg: Config,
    agent_names: list[str] | None = None,
    extra_imports: list[tuple[str, Path]] | None = None,
) -> list[WorkItem]:
    """Find every source to read. Cheap: nothing is parsed yet."""
    items: list[WorkItem] = []
    for name in cfg.agents if agent_names is None else agent_names:
        try:
            ad = adapters.get(name)
        except ValueError as e:
            log.warning("%s", e)
            continue
        try:
            sources = list(ad.discover())
        except OSError as e:
            log.warning("%s discovery failed: %s", ad.name, e)
            continue
        items.extend(WorkItem(ad, src.path, _source_weight(src.path)) for src in sources)
    for agent_name, path in extra_imports or []:
        ad = adapters.get(agent_name)  # raises ValueError for an unknown name; the CLI reports it
        if not path.exists():
            raise FileNotFoundError(f"No such file: {path}")
        items.append(WorkItem(ad, path, _source_weight(path), import_agent=agent_name))
    return items


def _clip(rows: list[dict], fields: tuple[str, ...], limit: int) -> None:
    """Make every text field a string and cap its length."""
    for r in rows:
        for f in fields:
            v = r.get(f)
            if v is None:
                continue
            if not isinstance(v, str):
                v = json.dumps(v, ensure_ascii=False, default=str)
            if limit and len(v) > limit:
                v = v[:limit] + f"... [truncated {len(v) - limit} chars]"
            r[f] = v


def _process_parsed(
    meta: dict, raw_steps: list[dict], cfg: Config, counted: set[tuple[str, str]] | None = None
) -> tuple[dict, list[dict], list[dict], list[dict], dict | None]:
    """Finalize one parsed session.

    ``counted`` holds the (tool, step id) pairs already counted in earlier sessions.
    Forking, resuming or compacting a session copies its history into a new file, so
    the same record can sit in several sessions. Copies stay in the bundle, because
    each session needs its own history, but their tokens are counted once.
    """
    agent = meta["agent"]
    sid = meta["session_id"]
    steps = list(raw_steps)
    if not cfg.include_sidechains:
        steps = [s for s in steps if not s.get("is_sidechain")]
    for s in steps:
        s["session_id"] = sid
        s["agent"] = agent
        if not cfg.include_raw:
            s["raw"] = None

    # Secrets come out first, so nothing built from the steps below can carry one.
    found: dict[str, int] = {}
    secret_ids: set[int] = set()
    for s in steps:
        for f in _TEXT_STEP_FIELDS:
            if s.get(f) is not None:
                s[f] = scrub.clean(s[f], found, secret_ids)

    _clip(steps, _TEXT_STEP_FIELDS, cfg.max_field_chars)
    schema.assign_sequence(steps)
    turns = schema.build_turns(sid, agent, steps)
    session = schema.finalize_session(meta, steps, turns)
    for f in _TEXT_SESSION_FIELDS:
        session[f] = scrub.clean(session.get(f), found, secret_ids)
    session["secrets_removed"] = sum(found.values())
    session["secret_ids"] = frozenset(secret_ids)
    session["git_repo_url"] = repos.strip_credentials(session.get("git_repo_url"))

    ident = repos.identify(session.get("cwd")) if cfg.link_repos else None
    if ident:
        for key in ("repo_root", "repo_id", "repo_fingerprint"):
            session[key] = ident[key]
        session["git_repo_url"] = ident["git_repo_url"] or session.get("git_repo_url")

    runs = toolruns.build_tool_runs(sid, agent, steps, session.get("cwd")) if cfg.capture_tool_runs else []
    session["has_passing_test_run"] = any(
        r["category"] in ("test", "eda") and r["has_result"] and not r["is_error"] for r in runs
    )
    own: set[tuple[str, str]] = set()
    tokens = 0
    for s in steps:
        key = (agent, s["step_id"]) if s.get("step_id") else None
        if key and counted is not None and key in counted:
            continue
        if key:
            own.add(key)
        tokens += estimate.step_tokens(s)
    if counted is not None:
        counted |= own
    session["content_tokens"] = tokens

    _clip(turns, _TEXT_TURN_FIELDS, cfg.max_field_chars)
    _clip([session], _TEXT_SESSION_FIELDS, cfg.max_field_chars)
    return session, turns, steps, runs, ident


def _summary(session: dict, turns: list[dict], steps: list[dict], runs: list[dict], project: dict) -> dict:
    prompt = (session.get("first_user_prompt") or "").strip()
    return {
        "project_id": project["id"],
        "turn_rows": len(turns),
        "step_rows": len(steps),
        "tool_run_rows": len(runs),
        "secrets_removed": int(session.get("secrets_removed") or 0),
        "agent": session["agent"],
        "session_id": session["session_id"],
        "parent_session_id": session.get("parent_session_id"),
        "started_at": session.get("started_at"),
        "num_turns": int(session.get("num_turns") or 0),
        "num_correction_turns": int(session.get("num_correction_turns") or 0),
        "num_tool_calls": int(session.get("num_tool_calls") or 0),
        "has_passing_test_run": bool(session.get("has_passing_test_run")),
        "content_tokens": int(session.get("content_tokens") or 0),
        "repo_fingerprint": session.get("repo_fingerprint"),
        "first_user_prompt": prompt[:200],
    }


def collect_all(
    cfg: Config,
    agent_names: list[str] | None = None,
    extra_imports: list[tuple[str, Path]] | None = None,
    *,
    sink: Sink | None = None,
    progress: Progress | None = None,
    items: list[WorkItem] | None = None,
) -> CollectionResult:
    """Parse every source and return a summary. Full rows go to `sink` when one is given."""
    res = CollectionResult()
    if items is None:
        items = plan(cfg, agent_names, extra_imports)
    for name in cfg.agents if agent_names is None else agent_names:
        try:
            res.tools_checked.append(adapters.get(name).name)
        except ValueError:
            pass

    if progress:
        progress.start(len(items), sum(i.weight for i in items))

    seen: set[tuple[str, str]] = set()
    counted: set[tuple[str, str]] = set()
    work: dict[str, workfiles.Work] = {}

    for item in items:
        ad = item.adapter
        try:
            if item.import_agent and ad.name == "generic":
                parsed = ad.parse(item.path, agent=item.import_agent)  # type: ignore[call-arg]
            else:
                parsed = ad.parse(item.path)
        except Exception as e:  # one unreadable file must not stop the scan
            log.warning("%s could not read %s: %s", ad.name, item.path, e)
            res.failed_sources.append((ad.name, str(item.path), f"{type(e).__name__}: {e}"))
            parsed = []

        for p in parsed:
            key = (str(p.meta.get("agent")), str(p.meta.get("session_id")))
            if key in seen:
                res.duplicates_skipped += 1
                continue
            seen.add(key)
            if not cfg.include_sidechains and p.meta.get("parent_session_id"):
                continue  # a subagent session is all sidechain steps
            if review.is_review_session(p.meta.get("cwd")):
                continue  # an agent's own record of reviewing a session
            try:
                session, turns, steps, runs, ident = _process_parsed(p.meta, p.steps, cfg, counted)
            except Exception as e:
                log.warning("%s could not process a session in %s: %s", ad.name, item.path, e)
                res.failed_sources.append((ad.name, str(item.path), f"{type(e).__name__}: {e}"))
                continue
            secret_ids = session.pop("secret_ids")
            project = projects.of_session(session.get("cwd"), ident, p.meta.get("project"))
            session["project_id"] = project["id"]
            if sink:
                sink.write(session, turns, steps, runs)

            info = res.project_info.setdefault(project["id"], project)
            if item.import_agent:
                info["ticked"] = True  # the person named this file
            if cfg.include_files and not project["remote"]:
                _note_files(work.setdefault(project["id"], workfiles.Work()), project, p)
            if ident:
                res.repo_idents.setdefault(ident["repo_fingerprint"], ident)
            res.sessions.append({**_summary(session, turns, steps, runs, project), "secret_ids": secret_ids})

        if progress:
            progress.advance(ad.name, item.weight, len(res.sessions))

    folders = {pid: info["path"] for pid, info in res.project_info.items() if info["path"]}
    for pid, w in work.items():
        others = [path for other, path in folders.items() if other != pid]
        res.project_info[pid]["files"] = workfiles.find(w, others)
    tally(res)
    return res


def _note_files(work: workfiles.Work, project: dict, parsed: adapters.Parsed) -> None:
    """Remember where a session worked and which files it named."""
    if project["path"]:
        work.places.setdefault(project["path"], "")
    for place, becomes in (parsed.meta.get("places") or {}).items():
        work.places.setdefault(place, becomes)
    if work.places:
        work.used |= workfiles.mentioned(parsed.steps)


def select(res: CollectionResult, project_ids: set[str]) -> CollectionResult:
    """The same result with only the sessions of the given projects."""
    out = CollectionResult(
        sessions=[s for s in res.sessions if s["project_id"] in project_ids],
        duplicates_skipped=res.duplicates_skipped,
        failed_sources=res.failed_sources,
        tools_checked=res.tools_checked,
        repo_idents=res.repo_idents,
        project_info=res.project_info,
    )
    tally(out)
    return out


def select_sessions(res: CollectionResult, keys: set[tuple[str, str]]) -> CollectionResult:
    """The same result with only the sessions named by (tool, session id)."""
    out = CollectionResult(
        sessions=[s for s in res.sessions if (s["agent"], s["session_id"]) in keys],
        duplicates_skipped=res.duplicates_skipped,
        failed_sources=res.failed_sources,
        tools_checked=res.tools_checked,
        repo_idents=res.repo_idents,
        project_info=res.project_info,
    )
    tally(out)
    return out


def session_keys(res: CollectionResult) -> set[tuple[str, str]]:
    """The (tool, session id) of every session in the result."""
    return {(s["agent"], s["session_id"]) for s in res.sessions}


def tally(res: CollectionResult) -> None:
    """Work out every count, the repos and the projects from the session summaries."""
    res.agent_counts = dict.fromkeys(res.tools_checked, 0)
    res.subagent_counts = {}
    res.turn_count = res.step_count = res.tool_run_count = res.content_tokens = res.secrets_removed = 0
    repo_agg: dict[str, dict] = {}
    project_agg: dict[str, dict] = {}
    secret_ids: set[int] = set()

    for s in res.sessions:
        secret_ids |= s["secret_ids"]
        res.turn_count += s["turn_rows"]
        res.step_count += s["step_rows"]
        res.tool_run_count += s["tool_run_rows"]
        res.content_tokens += s["content_tokens"]
        res.secrets_removed += s["secrets_removed"]
        for counts in (res.agent_counts, res.subagent_counts) if s["parent_session_id"] else (res.agent_counts,):
            counts[s["agent"]] = counts.get(s["agent"], 0) + 1
        if s["repo_fingerprint"] in res.repo_idents:
            _add_to_repo(repo_agg, res.repo_idents[s["repo_fingerprint"]], s)

        entry = project_agg.get(s["project_id"])
        if entry is None:
            entry = project_agg[s["project_id"]] = {
                **res.project_info[s["project_id"]],
                "session_count": 0,
                "subagent_session_count": 0,
                "content_tokens": 0,
                "agents_used": {},
                "latest_session": None,
            }
        entry["session_count"] += 1
        entry["subagent_session_count"] += bool(s["parent_session_id"])
        entry["content_tokens"] += s["content_tokens"]
        entry["agents_used"][s["agent"]] = entry["agents_used"].get(s["agent"], 0) + s["content_tokens"]
        if s["started_at"] and (entry["latest_session"] is None or s["started_at"] > entry["latest_session"]):
            entry["latest_session"] = s["started_at"]

    res.secrets_found = len(secret_ids)
    res.repos = list(repo_agg.values())
    for entry in res.repos:
        entry["agents_used"] = sorted(entry["agents_used"])
    res.repos.sort(key=lambda r: r["content_tokens"], reverse=True)

    res.projects = list(project_agg.values())
    for entry in res.projects:
        # The agent a project was mostly built with comes first.
        tokens = entry["agents_used"]
        entry["agents_used"] = sorted(tokens, key=lambda name: (-tokens[name], name))
    res.projects.sort(key=lambda p: p["content_tokens"], reverse=True)


def _add_to_repo(repo_agg: dict[str, dict], ident: dict, summary: dict) -> None:
    fp = ident["repo_fingerprint"]
    entry = repo_agg.get(fp)
    if entry is None:
        entry = repo_agg[fp] = {
            "repo_fingerprint": fp,
            "display_name": ident["display_name"],
            "normalized_remote": ident["repo_id"],
            "host": ident["host"],
            "on_github": ident["on_github"],
            "session_count": 0,
            "turn_count": 0,
            "correction_turn_count": 0,
            "agents_used": set(),
            "earliest_session": None,
            "latest_session": None,
            "content_tokens": 0,
        }
    entry["session_count"] += 1
    entry["turn_count"] += summary["num_turns"]
    entry["correction_turn_count"] += summary["num_correction_turns"]
    entry["content_tokens"] += summary["content_tokens"]
    entry["agents_used"].add(summary["agent"])
    started: dt.datetime | None = summary["started_at"]
    if started:
        if entry["earliest_session"] is None or started < entry["earliest_session"]:
            entry["earliest_session"] = started
        if entry["latest_session"] is None or started > entry["latest_session"]:
            entry["latest_session"] = started
