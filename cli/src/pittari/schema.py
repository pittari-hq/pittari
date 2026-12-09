"""Canonical RL trace schema for Pittari (Apache Parquet).

Five tables are packaged per bundle:

* ``sessions``  - one row per coding session: metadata, git provenance, commits, and RL quality signals
* ``turns``     - one row per human prompt: prompt, assistant output, ``next_user_message`` feedback, steering flags
* ``steps``     - ordered event trajectory (prompt, reasoning, tool call, tool result, reply)
* ``tool_runs`` - extracted build/test/lint/typecheck/EDA invocations for verifier synthesis
* ``repos``     - deduplicated inventory of git repositories referenced across sessions
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from typing import Any

import pyarrow as pa

SCHEMA_VERSION = 1

# --- step kinds -------------------------------------------------------------
USER_MESSAGE = "user_message"
USER_COMMAND = "user_command"
ASSISTANT_MESSAGE = "assistant_message"
REASONING = "reasoning"
TOOL_CALL = "tool_call"
TOOL_RESULT = "tool_result"
SYSTEM = "system"
OTHER = "other"

TS = pa.timestamp("ms", tz="UTC")

COMMIT_TYPE = pa.struct(
    [
        ("revision", pa.string()),
        ("timestamp", TS),
        ("action", pa.string()),
        ("subject", pa.string()),
        ("turn_index", pa.int32()),
    ]
)

STEP_SCHEMA = pa.schema(
    [
        ("session_id", pa.string()),
        ("agent", pa.string()),
        ("seq", pa.int32()),
        ("turn_index", pa.int32()),
        ("timestamp", TS),
        ("role", pa.string()),
        ("kind", pa.string()),
        ("text", pa.string()),
        ("tool_name", pa.string()),
        ("tool_call_id", pa.string()),
        ("tool_input", pa.string()),
        ("tool_output", pa.string()),
        ("is_error", pa.bool_()),
        ("model", pa.string()),
        ("input_tokens", pa.int64()),
        ("output_tokens", pa.int64()),
        ("cache_read_tokens", pa.int64()),
        ("cache_write_tokens", pa.int64()),
        ("reasoning_tokens", pa.int64()),
        ("is_sidechain", pa.bool_()),
        ("prompt_source", pa.string()),
        ("step_id", pa.string()),
        ("parent_id", pa.string()),
        ("raw", pa.string()),
    ]
)
STEP_FIELDS = [f.name for f in STEP_SCHEMA]

TURN_SCHEMA = pa.schema(
    [
        ("session_id", pa.string()),
        ("agent", pa.string()),
        ("turn_index", pa.int32()),
        ("started_at", TS),
        ("ended_at", TS),
        ("duration_s", pa.float64()),
        ("user_prompt", pa.string()),
        ("prompt_source", pa.string()),
        ("assistant_response", pa.string()),
        ("assistant_text_all", pa.string()),
        ("num_steps", pa.int32()),
        ("num_tool_calls", pa.int32()),
        ("num_tool_errors", pa.int32()),
        ("tool_names", pa.list_(pa.string())),
        ("output_tokens", pa.int64()),
        ("next_user_message", pa.string()),
        ("interrupted", pa.bool_()),
        ("is_correction_turn", pa.bool_()),
        ("is_last_turn", pa.bool_()),
        ("commits", pa.list_(pa.string())),
        ("vcs_revision_end", pa.string()),
    ]
)

SESSION_SCHEMA = pa.schema(
    [
        ("session_id", pa.string()),
        ("agent", pa.string()),
        ("agent_version", pa.string()),
        ("title", pa.string()),
        ("model", pa.string()),
        ("models_used", pa.list_(pa.string())),
        ("cwd", pa.string()),
        ("git_branch", pa.string()),
        ("git_repo_url", pa.string()),
        ("git_commit_start", pa.string()),
        ("vcs", pa.string()),
        ("repo_id", pa.string()),
        ("repo_fingerprint", pa.string()),
        ("repo_root", pa.string()),
        ("vcs_revision_start", pa.string()),
        ("vcs_revision_end", pa.string()),
        ("session_commits", pa.list_(COMMIT_TYPE)),
        ("start_git_head", pa.string()),
        ("start_git_dirty_files", pa.int32()),
        ("start_git_diff_stat", pa.string()),
        ("start_git_diff", pa.string()),
        ("end_git_head", pa.string()),
        ("end_git_dirty_files", pa.int32()),
        ("end_git_diff_stat", pa.string()),
        ("end_git_diff", pa.string()),
        ("started_at", TS),
        ("ended_at", TS),
        ("duration_s", pa.float64()),
        ("num_steps", pa.int32()),
        ("num_turns", pa.int32()),
        ("num_tool_calls", pa.int32()),
        ("num_tool_errors", pa.int32()),
        ("num_error_recoveries", pa.int32()),
        ("num_interruptions", pa.int32()),
        ("num_correction_turns", pa.int32()),
        ("num_human_prompts", pa.int32()),
        ("has_passing_test_run", pa.bool_()),
        ("rl_quality_score", pa.float64()),
        ("input_tokens", pa.int64()),
        ("output_tokens", pa.int64()),
        ("cache_read_tokens", pa.int64()),
        ("cache_write_tokens", pa.int64()),
        ("reasoning_tokens", pa.int64()),
        ("first_user_prompt", pa.string()),
        ("final_assistant_message", pa.string()),
        ("parent_session_id", pa.string()),
        ("source_path", pa.string()),
        ("ingested_at", TS),
        ("schema_version", pa.int32()),
        ("extra", pa.string()),
    ]
)

TOOL_RUN_SCHEMA = pa.schema(
    [
        ("session_id", pa.string()),
        ("agent", pa.string()),
        ("turn_index", pa.int32()),
        ("seq", pa.int32()),
        ("tool_call_id", pa.string()),
        ("started_at", TS),
        ("ended_at", TS),
        ("duration_s", pa.float64()),
        ("category", pa.string()),
        ("tools", pa.list_(pa.string())),
        ("tool_versions", pa.list_(pa.struct([("tool", pa.string()), ("version", pa.string())]))),
        ("command", pa.string()),
        ("cwd", pa.string()),
        ("is_error", pa.bool_()),
        ("exit_code", pa.int32()),
    ]
)

REPO_SCHEMA = pa.schema(
    [
        ("repo_fingerprint", pa.string()),
        ("display_name", pa.string()),
        ("normalized_remote", pa.string()),
        ("vcs", pa.string()),
        ("primary_language", pa.string()),
        ("languages_json", pa.string()),
        ("total_commits", pa.int32()),
        ("session_count", pa.int32()),
        ("turn_count", pa.int32()),
        ("correction_turn_count", pa.int32()),
        ("verified_test_sessions", pa.int32()),
        ("agents_used", pa.list_(pa.string())),
        ("earliest_session", TS),
        ("latest_session", TS),
        ("has_dockerfile", pa.bool_()),
        ("has_lockfile", pa.bool_()),
        ("work_repo_warning", pa.bool_()),
        ("work_repo_reason", pa.string()),
        ("estimated_value_min_usd", pa.int32()),
        ("estimated_value_max_usd", pa.int32()),
    ]
)

INTERRUPT_MARKERS = ("[Request interrupted by user", "turn_aborted", "<turn_aborted>", "[rejected by user]")

# Heuristic patterns identifying when a developer is steering or correcting the agent.
_CORRECTION_RE = re.compile(
    r"(?i)\b("
    r"no[,\s]+(?:don'?t|do not|that'?s|wait|actually|stop|never|instead)|"
    r"actually[,\s]+(?:we|use|don'?t|it|that|this)|"
    r"don'?t\s+(?:mock|bypass|hardcode|touch|change|use|modify|delete|skip)|"
    r"revert\s+(?:that|this|those|it)|"
    r"wrong|broke|broken|still\s+fail(?:s|ing|ed)|doesn'?t\s+work|didn'?t\s+work|"
    r"instead\s+(?:of|use)|use\s+(?:the\s+)?existing|check\s+(?:how|the\s+logs|the\s+stack)|"
    r"you\s+(?:missed|forgot|broke|ignored|looped|skipped)"
    r")\b"
)


def is_correction_message(text: str | None) -> bool:
    if not text or len(text.strip()) < 6:
        return False
    return bool(_CORRECTION_RE.search(text))


def new_step(**kw: Any) -> dict:
    s = dict.fromkeys(STEP_FIELDS)
    s.update(kw)
    return s


def parse_ts(v: Any) -> dt.datetime | None:
    """Accept ISO strings, epoch seconds, epoch ms, or epoch us."""
    if v is None or v == "":
        return None
    try:
        if isinstance(v, dt.datetime):
            return v.astimezone(dt.timezone.utc) if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)
        if isinstance(v, (int, float)):
            x = float(v)
            if x > 1e14:
                x /= 1e6
            elif x > 1e11:
                x /= 1e3
            return dt.datetime.fromtimestamp(x, tz=dt.timezone.utc)
        s = str(v).strip()
        if s.isdigit():
            return parse_ts(int(s))
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(dt.timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def _sum(steps: list[dict], key: str) -> int | None:
    vals = [s[key] for s in steps if s.get(key) is not None]
    return int(sum(vals)) if vals else None


def assign_sequence(steps: list[dict]) -> None:
    """Fill seq and turn_index. A new turn starts at every main-thread user_message."""
    turn = -1
    for i, s in enumerate(steps):
        s["seq"] = i
        if s.get("kind") == USER_MESSAGE and not s.get("is_sidechain"):
            turn += 1
        s["turn_index"] = max(turn, 0)


def build_turns(session_id: str, agent: str, steps: list[dict]) -> list[dict]:
    by_turn: dict[int, list[dict]] = {}
    for s in steps:
        by_turn.setdefault(s["turn_index"], []).append(s)
    idxs = sorted(by_turn)
    turns = []
    for n, ti in enumerate(idxs):
        ss = by_turn[ti]
        main = [s for s in ss if not s.get("is_sidechain")]
        first_user = next((s for s in main if s["kind"] == USER_MESSAGE), None)
        prompt = first_user["text"] if first_user else None
        texts = [s["text"] for s in main if s["kind"] == ASSISTANT_MESSAGE and s.get("text")]
        calls = [s for s in ss if s["kind"] == TOOL_CALL]
        errs = [s for s in ss if s["kind"] == TOOL_RESULT and s.get("is_error")]
        times = [s["timestamp"] for s in ss if s.get("timestamp")]
        nxt = None
        if n + 1 < len(idxs):
            nxt = next((s["text"] for s in by_turn[idxs[n + 1]] if s["kind"] == USER_MESSAGE), None)
        interrupted = any(
            any(m in (s.get("text") or s.get("tool_output") or "") for m in INTERRUPT_MARKERS)
            for s in ss
        )
        start, end = (min(times), max(times)) if times else (None, None)
        turns.append(
            {
                "session_id": session_id,
                "agent": agent,
                "turn_index": ti,
                "started_at": start,
                "ended_at": end,
                "duration_s": (end - start).total_seconds() if start and end else None,
                "user_prompt": prompt,
                "prompt_source": first_user.get("prompt_source") if first_user else None,
                "assistant_response": texts[-1] if texts else None,
                "assistant_text_all": "\n\n".join(texts) if texts else None,
                "num_steps": len(ss),
                "num_tool_calls": len(calls),
                "num_tool_errors": len(errs),
                "tool_names": [c["tool_name"] for c in calls if c.get("tool_name")],
                "output_tokens": _sum(ss, "output_tokens"),
                "next_user_message": nxt,
                "interrupted": interrupted,
                "is_correction_turn": n > 0 and is_correction_message(prompt),
                "is_last_turn": n == len(idxs) - 1,
                "commits": [],
                "vcs_revision_end": None,
            }
        )
    return turns


def count_error_recoveries(steps: list[dict]) -> int:
    """Count error -> later successful tool result transitions."""
    saw_error = False
    recoveries = 0
    for s in steps:
        if s.get("kind") == TOOL_RESULT:
            if s.get("is_error"):
                saw_error = True
            elif saw_error:
                recoveries += 1
                saw_error = False
    return recoveries


def finalize_session(meta: dict, steps: list[dict], turns: list[dict]) -> dict:
    row = dict.fromkeys(SESSION_SCHEMA.names)
    row.update({k: v for k, v in meta.items() if k in row})
    times = [s["timestamp"] for s in steps if s.get("timestamp")]
    if times:
        row["started_at"] = row["started_at"] or min(times)
        row["ended_at"] = max(times)
    if row["started_at"] and row["ended_at"]:
        row["duration_s"] = (row["ended_at"] - row["started_at"]).total_seconds()
    models = Counter(s["model"] for s in steps if s.get("model"))
    row["models_used"] = sorted(models)
    if not row["model"] and models:
        row["model"] = models.most_common(1)[0][0]
    row["num_steps"] = len(steps)
    row["num_turns"] = sum(1 for t in turns if t["user_prompt"] is not None)
    row["num_tool_calls"] = sum(1 for s in steps if s["kind"] == TOOL_CALL)
    row["num_tool_errors"] = sum(1 for s in steps if s["kind"] == TOOL_RESULT and s.get("is_error"))
    row["num_error_recoveries"] = count_error_recoveries(steps)
    row["num_interruptions"] = sum(1 for t in turns if t["interrupted"])
    row["num_correction_turns"] = sum(1 for t in turns if t.get("is_correction_turn"))
    row["num_human_prompts"] = sum(
        1 for s in steps if s["kind"] == USER_MESSAGE and s.get("prompt_source") in ("human", None)
    )
    for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens"):
        if row.get(k) is None:
            row[k] = _sum(steps, k)
    row["first_user_prompt"] = next((s["text"] for s in steps if s["kind"] == USER_MESSAGE), None)
    if not row["final_assistant_message"]:
        row["final_assistant_message"] = next(
            (
                s["text"]
                for s in reversed(steps)
                if s["kind"] == ASSISTANT_MESSAGE and s.get("text") and not s.get("is_sidechain")
            ),
            None,
        )
    row["has_passing_test_run"] = bool(row.get("has_passing_test_run"))
    row["rl_quality_score"] = float(row.get("rl_quality_score") or 0.0)
    row["schema_version"] = SCHEMA_VERSION
    row["ingested_at"] = dt.datetime.now(dt.timezone.utc)
    return row
