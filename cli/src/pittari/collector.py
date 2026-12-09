"""Discover, parse, attach VCS provenance & tool runs, scrub secrets, and index repos."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from . import adapters, schema, signals, toolruns, vcs
from .config import Config
from .redact import RedactionStats, redact_text

log = logging.getLogger("pittari")

_TEXT_STEP_FIELDS = ("text", "tool_input", "tool_output", "raw")
_TEXT_TURN_FIELDS = ("user_prompt", "assistant_response", "assistant_text_all", "next_user_message")
_TEXT_SESSION_FIELDS = (
    "title",
    "first_user_prompt",
    "final_assistant_message",
    "start_git_diff",
    "start_git_diff_stat",
    "end_git_diff",
    "end_git_diff_stat",
    "extra",
)


@dataclass
class CollectionResult:
    sessions: list[dict] = field(default_factory=list)
    turns: list[dict] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    tool_runs: list[dict] = field(default_factory=list)
    repos: list[dict] = field(default_factory=list)
    repo_local_paths: dict[str, str] = field(default_factory=dict)  # fingerprint -> local repo_root (never uploaded)
    agent_counts: dict[str, int] = field(default_factory=dict)
    redaction: RedactionStats = field(default_factory=RedactionStats)
    valuation: signals.ValuationEstimate = field(
        default_factory=lambda: signals.ValuationEstimate(0, 0, 0, 0, 0, 0, 0)
    )


def _scrub_rows(rows: list[dict], fields: tuple[str, ...], cfg: Config, stats: RedactionStats) -> None:
    for r in rows:
        for f in fields:
            v = r.get(f)
            if v is None:
                continue
            if not isinstance(v, str):
                v = json.dumps(v, ensure_ascii=False, default=str)
            if cfg.redact:
                v = redact_text(
                    v,
                    stats=stats,
                    redact_secrets=True,
                    redact_emails=cfg.redact_emails,
                    redact_paths=cfg.redact_paths,
                )
            if v and cfg.max_field_chars and len(v) > cfg.max_field_chars:
                v = v[: cfg.max_field_chars] + f"... [truncated {len(v) - cfg.max_field_chars} chars]"
            r[f] = v


def _process_parsed(
    meta: dict,
    raw_steps: list[dict],
    cfg: Config,
    stats: RedactionStats,
) -> tuple[dict, list[dict], list[dict], list[dict], str | None]:
    agent = meta["agent"]
    sid = meta["session_id"]
    steps = list(raw_steps)
    if not cfg.include_sidechains:
        steps = [s for s in steps if not s.get("is_sidechain")]
    if not cfg.include_raw:
        for s in steps:
            s["raw"] = None
    for s in steps:
        s["session_id"] = sid
        s["agent"] = agent
        if s.get("tool_input") is not None and not isinstance(s["tool_input"], str):
            s["tool_input"] = json.dumps(s["tool_input"], ensure_ascii=False, default=str)

    schema.assign_sequence(steps)
    turns = schema.build_turns(sid, agent, steps)
    session = schema.finalize_session(meta, steps, turns)
    session["git_repo_url"] = vcs.strip_credentials(session.get("git_repo_url"))

    local_repo_root: str | None = None
    if cfg.capture_git and session.get("cwd"):
        try:
            prov = vcs.provenance(
                session.get("cwd"),
                session.get("started_at"),
                session.get("ended_at"),
                [(t["turn_index"], t["started_at"]) for t in turns],
            )
        except Exception:
            prov = None
        if prov:
            sp = prov["session"]
            local_repo_root = sp.get("repo_root")
            for k, v in sp.items():
                if k in session:
                    session[k] = v
            if not session.get("git_commit_start"):
                session["git_commit_start"] = sp.get("vcs_revision_start")
            if not session.get("end_git_head"):
                session["end_git_head"] = sp.get("vcs_revision_end")
            for t in turns:
                t.update(prov["turns"].get(t["turn_index"], {}))

    runs = toolruns.build_tool_runs(sid, agent, steps, session.get("cwd")) if cfg.capture_tool_runs else []
    q_score, has_test = signals.score_session(session, runs)
    session["rl_quality_score"] = q_score
    session["has_passing_test_run"] = has_test

    # Scrub all text fields locally BEFORE leaving the machine
    _scrub_rows(steps, _TEXT_STEP_FIELDS, cfg, stats)
    _scrub_rows(turns, _TEXT_TURN_FIELDS, cfg, stats)
    _scrub_rows([session], _TEXT_SESSION_FIELDS, cfg, stats)
    _scrub_rows(runs, ("command",), cfg, stats)
    if cfg.redact:
        for path_key in ("cwd", "repo_root", "source_path"):
            if session.get(path_key):
                session[path_key] = redact_text(
                    session[path_key],
                    stats=stats,
                    redact_secrets=True,
                    redact_emails=cfg.redact_emails,
                    redact_paths=cfg.redact_paths,
                )
        for c in session.get("session_commits") or []:
            if c.get("subject"):
                c["subject"] = redact_text(c["subject"], stats=stats, redact_emails=cfg.redact_emails, redact_paths=cfg.redact_paths)

    return session, turns, steps, runs, local_repo_root


def collect_all(
    cfg: Config,
    agent_names: list[str] | None = None,
    extra_imports: list[tuple[str, Path]] | None = None,
) -> CollectionResult:
    """Discover and parse all local coding-agent traces and build repo inventory."""
    res = CollectionResult()
    targets = agent_names or cfg.agents
    repo_agg: dict[str, dict] = {}

    def ingest_parsed(parsed_list: list[adapters.Parsed], agent_label: str) -> None:
        for p in parsed_list:
            sess, turns, steps, runs, local_root = _process_parsed(p.meta, p.steps, cfg, res.redaction)
            res.sessions.append(sess)
            res.turns.extend(turns)
            res.steps.extend(steps)
            res.tool_runs.extend(runs)
            res.agent_counts[agent_label] = res.agent_counts.get(agent_label, 0) + 1

            fp = sess.get("repo_fingerprint")
            if fp and local_root:
                res.repo_local_paths.setdefault(fp, local_root)
                entry = repo_agg.get(fp)
                if entry is None:
                    info = vcs.inspect_repo(local_root)
                    entry = {
                        "repo_fingerprint": fp,
                        "display_name": info["display_name"],
                        "normalized_remote": info["normalized_remote"],
                        "vcs": "git",
                        "primary_language": info["primary_language"],
                        "languages_json": json.dumps(info["languages"]),
                        "total_commits": info["total_commits"],
                        "session_count": 0,
                        "turn_count": 0,
                        "correction_turn_count": 0,
                        "verified_test_sessions": 0,
                        "agents_used": set(),
                        "earliest_session": None,
                        "latest_session": None,
                        "has_dockerfile": info["has_dockerfile"],
                        "has_lockfile": info["has_lockfile"],
                        "work_repo_warning": info["work_repo_warning"],
                        "work_repo_reason": info["work_repo_reason"],
                    }
                    repo_agg[fp] = entry
                entry["session_count"] += 1
                entry["turn_count"] += int(sess.get("num_turns") or 0)
                entry["correction_turn_count"] += int(sess.get("num_correction_turns") or 0)
                if sess.get("has_passing_test_run"):
                    entry["verified_test_sessions"] += 1
                entry["agents_used"].add(sess["agent"])
                st = sess.get("started_at")
                if st:
                    if entry["earliest_session"] is None or st < entry["earliest_session"]:
                        entry["earliest_session"] = st
                    if entry["latest_session"] is None or st > entry["latest_session"]:
                        entry["latest_session"] = st

    for name in targets:
        try:
            ad = adapters.get(name)
        except ValueError as e:
            log.warning("%s", e)
            continue
        res.agent_counts.setdefault(ad.name, 0)
        try:
            sources = list(ad.discover())
        except OSError as e:
            log.warning("%s discovery failed: %s", ad.name, e)
            continue
        for src in sources:
            try:
                parsed = ad.parse(src.path)
            except Exception as e:
                log.warning("%s parse failed on %s: %s", ad.name, src.path, e)
                continue
            ingest_parsed(parsed, ad.name)

    for agent_name, path in extra_imports or []:
        ad = adapters.get(agent_name)
        parsed = ad.parse(path, agent=agent_name) if ad.name == "generic" else ad.parse(path)
        ingest_parsed(parsed, ad.name)

    for entry in repo_agg.values():
        entry["agents_used"] = sorted(entry["agents_used"])
        vmin, vmax = signals.estimate_repo_value(
            entry["session_count"],
            entry["correction_turn_count"],
            entry["verified_test_sessions"],
            entry["total_commits"],
            entry["primary_language"],
        )
        entry["estimated_value_min_usd"] = vmin
        entry["estimated_value_max_usd"] = vmax
        res.repos.append(entry)

    res.repos.sort(key=lambda r: r["session_count"], reverse=True)
    res.valuation = signals.estimate_bundle_valuation(res.sessions, res.repos)
    return res
