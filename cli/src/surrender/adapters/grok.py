"""Grok adapter.

Two tools are called "Grok CLI". Both are read here.

* Grok Build, xAI's official ``grok`` CLI (github.com/xai-org/grok-build, v1.0.45).
  One directory per session under ``$GROK_HOME`` (default ``~/.grok``)::

      sessions/<url-encoded cwd>/<session id>/summary.json    metadata
      sessions/<url-encoded cwd>/<session id>/updates.jsonl   conversation log

  ``updates.jsonl`` is the tool's own source of truth: one envelope per line,
  ``{"timestamp", "method", "params": {"sessionId", "update", "_meta"}}``, where
  ``update`` is an Agent Client Protocol session update, or an xAI extension
  update when ``method`` is ``_x.ai/session/update``.

* grok-cli by superagent-ai (npm ``grok-dev``, v1.1.7): one SQLite database at
  ``~/.grok/grok.db`` holding AI SDK ``ModelMessage`` JSON per message.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from urllib.parse import unquote

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint

SUMMARY_FILE = "summary.json"
UPDATES_FILE = "updates.jsonl"
XAI_METHOD = "_x.ai/session/update"

# Prompt ids the CLI gives to turns it starts itself (PromptOrigin::from_prompt_id).
_SYNTHETIC_PROMPT_PREFIXES = (
    "task-completed-",
    "subagent-completed-",
    "parent-agent-message-",
    "workflow-completed-",
    "notifications-",
    "goal-summary-",
    "goal-classifier-nudge-",
    "scheduler-fired-",
    "plan-resume-",
)

_SUMMARY_EXTRA_KEYS = (
    "session_kind",
    "source_workspace_dir",
    "git_root_dir",
    "git_remotes",
    "head_commit",
    "updated_at",
    "forked_at",
    "fork_parent_prompt_id",
    "agent_name",
    "reasoning_effort",
    "sandbox_profile",
    "worktree_label",
)


def grok_home() -> Path:
    """Grok Build's home: ``$GROK_HOME``, else ``~/.grok``."""
    return Path(os.environ.get("GROK_HOME") or "~/.grok").expanduser()


def grok_db() -> Path:
    """superagent-ai/grok-cli always uses ``~/.grok/grok.db``."""
    return Path("~/.grok/grok.db").expanduser()


def _read_json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _cwd_from_group_dir(group: Path) -> str | None:
    """Recover the working directory from a ``sessions/<encoded-cwd>`` directory.

    The name is the URL-encoded path. Long paths use a slug plus hash instead and
    keep the original path in a ``.cwd`` file.
    """
    name = unquote(group.name)
    if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
        return name
    try:
        return (group / ".cwd").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


class _Record:
    __slots__ = ("ts", "xai", "kind", "update", "meta", "raw")

    def __init__(self, ts, xai, update, meta, raw):
        self.ts = ts
        self.xai = xai
        self.kind = update.get("sessionUpdate")
        self.update = update
        self.meta = meta
        self.raw = raw

    @property
    def chunk_meta(self) -> dict:
        m = self.update.get("_meta")
        return m if isinstance(m, dict) else {}

    @property
    def is_user_chunk(self) -> bool:
        return not self.xai and self.kind == "user_message_chunk"


def _read_updates(path: Path) -> list[_Record]:
    out: list[_Record] = []
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return out
    with f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            # Old files hold the bare notification, without the envelope.
            params = d.get("params") if "method" in d else d
            if not isinstance(params, dict) or not isinstance(params.get("update"), dict):
                continue
            meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
            ts = S.parse_ts(meta.get("agentTimestampMs")) or S.parse_ts(d.get("timestamp") or None)
            out.append(_Record(ts, d.get("method") == XAI_METHOD, params["update"], meta, line))
    return out


class _UserRuns:
    """Which user chunk opens a counted prompt (UserRunTurnTracker in the CLI).

    Every user run counts until the first ``promptIndex`` appears. After that only
    runs carrying one count.
    """

    def __init__(self) -> None:
        self.seen_marker = False
        self.in_user = False
        self.current = None

    def on_user_chunk(self, prompt_index) -> tuple[bool, bool]:
        """Return (opens a new run, the run is a counted prompt)."""
        if prompt_index is not None:
            self.seen_marker = True
        counts = prompt_index is not None if self.seen_marker else True
        if not self.in_user:
            new_run = True
        elif self.seen_marker:
            new_run = prompt_index != self.current
        else:
            new_run = False
        self.in_user = True
        if new_run:
            self.current = prompt_index
        return new_run, counts

    def end_run(self) -> None:
        self.in_user = False
        self.current = None


def _prompt_index(rec: _Record):
    v = rec.chunk_meta.get("promptIndex")
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _drop_rewound(records: list[_Record]) -> list[_Record]:
    """Remove turns the user rewound (``/rewind``).

    ``updates.jsonl`` is append-only. A ``rewind_marker`` says everything from
    prompt ``target_prompt_index`` on is a dead branch.
    """
    if not any(r.xai and r.kind == "rewind_marker" for r in records):
        return records
    out: list[_Record] = []
    prompt_starts: list[int] = []
    runs = _UserRuns()
    for r in records:
        target = r.update.get("target_prompt_index") if r.xai and r.kind == "rewind_marker" else None
        if isinstance(target, int) and not isinstance(target, bool) and target >= 0:
            cut = prompt_starts[target] if target < len(prompt_starts) else len(out)
            del out[cut:]
            del prompt_starts[target:]
            runs.end_run()
            continue
        if r.is_user_chunk and r.chunk_meta.get("hostTurn") is not True:
            new_run, counts = runs.on_user_chunk(_prompt_index(r))
            if new_run and counts:
                prompt_starts.append(len(out))
        else:
            runs.end_run()
        out.append(r)
    return out


def _block_text(block) -> str:
    """Text of an ACP content block."""
    if not isinstance(block, dict):
        return ""
    if block.get("type") == "text":
        return block.get("text") or ""
    if block.get("type") == "image":
        return "[image]"
    return ""


def _tool_output(update: dict) -> str | None:
    """Result text of a finished tool call: text content blocks, else ``rawOutput``."""
    parts = []
    for c in update.get("content") or []:
        if isinstance(c, dict) and c.get("type") == "content":
            inner = c.get("content")
            if isinstance(inner, dict) and inner.get("type") == "text" and inner.get("text"):
                parts.append(inner["text"])
    if parts:
        return "".join(parts)
    return dumps(update.get("rawOutput"))


def _usage_tokens(usage) -> dict:
    """Map a ``turn_completed`` usage block onto step token fields.

    ``inputTokens`` is the whole prompt: cache reads and cache writes are included.
    """
    if not isinstance(usage, dict):
        return {}

    def num(k):
        v = usage.get(k)
        return v if isinstance(v, int) and not isinstance(v, bool) else None

    total, read, write = num("inputTokens"), num("cachedReadTokens"), num("cacheCreationTokens")
    out = {
        "input_tokens": max(total - (read or 0) - (write or 0), 0) if total is not None else None,
        "output_tokens": num("outputTokens"),
        "cache_read_tokens": read,
        "cache_write_tokens": write,
        "reasoning_tokens": num("reasoningTokens"),
    }
    return {k: v for k, v in out.items() if v is not None}


class _StepBuilder:
    """Turn the update stream into steps, merging streamed chunks."""

    def __init__(self, default_model: str | None, subagent: bool) -> None:
        self.steps: list[dict] = []
        self.model = default_model
        self.subagent = subagent
        self.runs = _UserRuns()
        self.user: dict | None = None
        self.text: dict | None = None  # pending assistant text or reasoning
        self.calls: dict[str, dict] = {}
        self.results: set[str] = set()
        self.last_prompt: dict | None = None  # the step that opened the current turn
        self.turn_start = 0

    # -- user ---------------------------------------------------------------
    def _flush_user(self) -> None:
        u, self.user = self.user, None
        if not u:
            return
        text = "".join(u["parts"]).strip() if u["host"] else "".join(u["parts"])
        if not text:
            return
        if u["host"]:
            kind, role, source = S.USER_COMMAND, "user", "human"
        elif u["hidden"]:
            kind, role, source = S.SYSTEM, "system", "system"
        elif u["interjection"] or u["counted"]:
            kind, role, source = S.USER_MESSAGE, "user", "subagent" if self.subagent else "human"
        else:
            # An unnumbered run in a session that numbers its prompts: the CLI wrote
            # it, the origin is not recorded.
            kind, role, source = S.SYSTEM, "system", None
        step = S.new_step(timestamp=u["ts"], role=role, kind=kind, text=text, prompt_source=source, raw=u["raw"])
        self.steps.append(step)
        if not u["interjection"] and not u["host"]:
            # This run opens a turn. Only a prompt taken as typed can still turn out
            # to be one the CLI wrote (see `_check_origin`).
            self.last_prompt = step if kind == S.USER_MESSAGE else None
            self.turn_start = len(self.steps)

    def _on_user_chunk(self, r: _Record) -> None:
        self._flush_text()
        cm = r.chunk_meta
        host = cm.get("hostTurn") is True
        interjection = cm.get("interjection") is True
        pi = _prompt_index(r)
        block = r.update.get("content")
        is_text = isinstance(block, dict) and block.get("type") == "text"
        counted = False
        if host:
            self._flush_user()
        else:
            new_run, counted = self.runs.on_user_chunk(pi)
            if new_run or (interjection and is_text) or (self.user and self.user["interjection"] != interjection):
                self._flush_user()
        if isinstance(cm.get("modelId"), str) and cm["modelId"]:
            self.model = cm["modelId"]
        if self.user is None:
            self.user = {
                "parts": [],
                "ts": r.ts,
                "raw": r.raw,
                "host": host,
                "interjection": interjection,
                "hidden": cm.get("hideFromScrollback") is True,
                "counted": counted,
            }
        text = _block_text(block)
        if interjection and is_text:
            # The block text is the model-facing frame; what the person typed is here.
            bm = block.get("_meta")
            if isinstance(bm, dict) and isinstance(bm.get("displayText"), str):
                text = bm["displayText"]
        self.user["parts"].append(text)
        if host:
            self._flush_user()
            self.runs.end_run()

    # -- assistant ----------------------------------------------------------
    def _flush_text(self) -> None:
        t, self.text = self.text, None
        if t and t["parts"]:
            text = "".join(t["parts"])
            if text.strip():
                model = None if t["kind"] == S.SYSTEM else t["model"]
                role = "system" if t["kind"] == S.SYSTEM else "assistant"
                self.steps.append(S.new_step(timestamp=t["ts"], role=role, kind=t["kind"], text=text, model=model, raw=t["raw"]))

    def _on_text_chunk(self, r: _Record, kind: str) -> None:
        if r.chunk_meta.get("hostTurn") is True:
            kind = S.SYSTEM  # output of a slash command the CLI ran itself, not the model
        if self.text is None or self.text["kind"] != kind:
            self._flush_text()
            self.text = {"kind": kind, "parts": [], "ts": r.ts, "raw": r.raw, "model": self.model}
        self.text["parts"].append(_block_text(r.update.get("content")))

    # -- tools --------------------------------------------------------------
    def _on_tool_call(self, r: _Record) -> None:
        self._flush_text()
        u = r.update
        cid = u.get("toolCallId")
        if not isinstance(cid, str):
            return
        step = self.calls.get(cid)
        if step is None:
            # On the first `tool_call` the title is the tool's name.
            step = S.new_step(
                timestamp=r.ts,
                role="assistant",
                kind=S.TOOL_CALL,
                tool_name=u.get("title"),
                tool_call_id=cid,
                model=self.model,
                raw=r.raw,
            )
            self.calls[cid] = step
            self.steps.append(step)
        if step["tool_input"] is None and u.get("rawInput") is not None:
            step["tool_input"] = dumps(u["rawInput"])
        self._maybe_result(r)

    def _on_tool_update(self, r: _Record) -> None:
        u = r.update
        cid = u.get("toolCallId")
        if not isinstance(cid, str):
            return
        step = self.calls.get(cid)
        if step is not None and step["tool_input"] is None and u.get("rawInput") is not None:
            step["tool_input"] = dumps(u["rawInput"])
        self._maybe_result(r)

    def _maybe_result(self, r: _Record) -> None:
        u = r.update
        cid = u["toolCallId"]
        status = u.get("status")
        if status not in ("completed", "failed") or cid in self.results:
            return
        self._flush_text()
        self.results.add(cid)
        call = self.calls.get(cid)
        self.steps.append(
            S.new_step(
                timestamp=r.ts,
                role="tool",
                kind=S.TOOL_RESULT,
                tool_name=call["tool_name"] if call else None,
                tool_call_id=cid,
                tool_output=_tool_output(u),
                is_error=status == "failed",
                raw=r.raw,
            )
        )

    # -- xAI extension updates ----------------------------------------------
    def _on_xai(self, r: _Record) -> None:
        u = r.update
        if r.kind == "model_changed":
            if isinstance(u.get("model_id"), str) and u["model_id"]:
                self._flush_text()
                self.model = u["model_id"]
        elif r.kind == "turn_completed":
            self._flush_text()
            self._check_origin(u.get("prompt_id"))
            tokens = _usage_tokens(u.get("usage"))
            target = next((s for s in reversed(self.steps[self.turn_start :]) if s["role"] == "assistant"), None)
            if target is not None:
                for k, v in tokens.items():
                    target[k] = (target[k] or 0) + v
            if u.get("stop_reason") == "cancelled":
                self.steps.append(S.new_step(timestamp=r.ts, role="system", kind=S.SYSTEM, text="turn_aborted", raw=r.raw))

    # -- driver -------------------------------------------------------------
    def feed(self, r: _Record) -> None:
        if r.is_user_chunk:
            self._on_user_chunk(r)
            return
        self._flush_user()
        self.runs.end_run()
        if r.xai:
            self._on_xai(r)
        elif r.kind == "agent_message_chunk":
            self._on_text_chunk(r, S.ASSISTANT_MESSAGE)
        elif r.kind == "agent_thought_chunk":
            self._on_text_chunk(r, S.REASONING)
        elif r.kind == "tool_call":
            self._on_tool_call(r)
        elif r.kind == "tool_call_update":
            self._on_tool_update(r)
        self._check_origin(r.meta.get("promptId"))

    def _check_origin(self, prompt_id) -> None:
        """Updates of a turn carry its prompt id. A prefix the CLI reserves for the
        turns it starts itself means nobody typed the prompt that opened this one."""
        if self.last_prompt is not None and isinstance(prompt_id, str):
            if prompt_id.startswith(_SYNTHETIC_PROMPT_PREFIXES):
                self.last_prompt.update(kind=S.SYSTEM, role="system", prompt_source="system")
            self.last_prompt = None

    def finish(self) -> list[dict]:
        self._flush_user()
        self._flush_text()
        return self.steps


# -- superagent-ai/grok-cli (SQLite) -------------------------------------------


def _connect(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=5)


def _dict_rows(c: sqlite3.Connection, sql: str, args=()) -> list[dict]:
    cur = c.execute(sql, args)
    cols = [x[0] for x in cur.description]
    return [dict(zip(cols, row)) for row in cur]


def _result_output(output) -> tuple[str | None, bool]:
    """Text and error flag of an AI SDK tool-result ``output``."""
    if not isinstance(output, dict) or "type" not in output:
        return dumps(output), False
    kind, value = str(output.get("type")), output.get("value")
    is_error = kind.startswith("error") or (isinstance(value, dict) and value.get("success") is False)
    return dumps(value), is_error


def _model_message_steps(msg: dict, ts, model: str | None, raw: str) -> list[dict]:
    """Steps for one AI SDK ``ModelMessage``."""
    role, content = msg.get("role"), msg.get("content")
    parts = [{"type": "text", "text": content}] if isinstance(content, str) else content
    if not isinstance(parts, list):
        return []
    steps: list[dict] = []
    texts: list[str] = []
    for p in parts:
        if not isinstance(p, dict):
            continue
        t = p.get("type")
        if t == "text" and p.get("text"):
            texts.append(p["text"])
        elif t in ("image", "file") and role == "user":
            texts.append(f"[{t}]")
        elif t == "reasoning" and role == "assistant" and p.get("text"):
            steps.append(S.new_step(timestamp=ts, role="assistant", kind=S.REASONING, text=p["text"], model=model))
        elif t == "tool-call" and role == "assistant":
            steps.append(
                S.new_step(
                    timestamp=ts,
                    role="assistant",
                    kind=S.TOOL_CALL,
                    tool_name=p.get("toolName"),
                    tool_call_id=p.get("toolCallId"),
                    tool_input=dumps(p.get("input")),
                    model=model,
                )
            )
        elif t == "tool-result" and role == "tool":
            out, is_error = _result_output(p.get("output"))
            steps.append(
                S.new_step(
                    timestamp=ts,
                    role="tool",
                    kind=S.TOOL_RESULT,
                    tool_name=p.get("toolName"),
                    tool_call_id=p.get("toolCallId"),
                    tool_output=out,
                    is_error=is_error,
                )
            )
    text = "\n".join(texts)
    if text:
        if role == "user":
            head = S.new_step(timestamp=ts, role="user", kind=S.USER_MESSAGE, text=text, prompt_source="human")
        elif role == "assistant":
            head = S.new_step(timestamp=ts, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=model)
        elif role == "system":
            head = S.new_step(timestamp=ts, role="system", kind=S.SYSTEM, text=text)
        else:
            head = None
        if head is not None:
            # Text comes before the tool calls of the same message, after its reasoning.
            at = next((i for i, s in enumerate(steps) if s["kind"] != S.REASONING), len(steps))
            steps.insert(at, head)
    if steps:
        steps[0]["raw"] = raw
    return steps


class GrokCli(Adapter):
    name = "grok"
    display_name = "Grok CLI"

    def discover(self):
        sessions = grok_home() / "sessions"
        if sessions.is_dir():
            for updates in sorted(sessions.glob(f"*/*/{UPDATES_FILE}")):
                d = updates.parent
                yield Source(
                    key=f"{self.name}:{d.parent.name}/{d.name}",
                    path=updates,
                    fingerprint=file_fingerprint(updates, d / SUMMARY_FILE),
                )
        db = grok_db()
        if db.is_file():
            fp = file_fingerprint(db, Path(f"{db}-wal"))
            for sid in self._db_session_ids(db):
                yield Source(key=f"{self.name}:db:{sid}", path=Path(f"{db}#{sid}"), fingerprint=fp)

    def parse(self, path: Path) -> list[Parsed]:
        s = str(path)
        if "#" in s and s.split("#", 1)[0].endswith(".db"):
            db, sid = s.split("#", 1)
            return self._parse_db(Path(db), sid)
        if path.suffix == ".db" and path.is_file():
            return [p for sid in self._db_session_ids(path) for p in self._parse_db(path, sid)]
        return self._parse_session_dir(path if path.is_dir() else path.parent)

    @staticmethod
    def _db_session_ids(db: Path) -> list[str]:
        try:
            with _connect(db) as c:
                return [row[0] for row in c.execute("select id from sessions order by created_at")]
        except sqlite3.Error:
            return []

    # -- Grok Build ---------------------------------------------------------
    def _parse_session_dir(self, d: Path) -> list[Parsed]:
        updates = d / UPDATES_FILE
        records = _drop_rewound(_read_updates(updates))
        if not records:
            return []
        summary = _read_json(d / SUMMARY_FILE)
        info = summary.get("info") if isinstance(summary.get("info"), dict) else {}
        kind = summary.get("session_kind")
        extra = {"product": "grok-build"}
        extra.update({k: summary[k] for k in _SUMMARY_EXTRA_KEYS if summary.get(k) not in (None, "", [])})

        cwd = info.get("cwd") or _cwd_from_group_dir(d.parent)
        source_dir = summary.get("source_workspace_dir")
        if kind == "worktree" and source_dir and cwd and not Path(cwd).is_dir():
            # The session ran in a Grok-managed worktree that has since been removed.
            # The repository it was created from is the one to link to.
            extra["worktree_cwd"] = cwd
            cwd = source_dir

        remotes = summary.get("git_remotes")
        meta = {
            "agent": self.name,
            "session_id": str(info.get("id") or d.name),
            "source_path": str(updates),
            "title": summary.get("generated_title") or summary.get("session_summary") or None,
            "cwd": cwd,
            "model": summary.get("current_model_id") or None,
            "started_at": S.parse_ts(summary.get("created_at")),
            "git_branch": summary.get("head_branch"),
            "git_repo_url": remotes[0] if isinstance(remotes, list) and remotes else None,
            "parent_session_id": summary.get("parent_session_id"),
            "extra": json.dumps(extra, ensure_ascii=False, default=str),
        }
        builder = _StepBuilder(meta["model"], subagent=isinstance(kind, str) and kind.startswith("subagent"))
        for r in records:
            builder.feed(r)
        steps = builder.finish()
        return [Parsed(meta=meta, steps=steps)] if steps else []

    # -- superagent-ai/grok-cli ---------------------------------------------
    def _parse_db(self, db: Path, sid: str) -> list[Parsed]:
        try:
            with _connect(db) as c:
                sessions = _dict_rows(
                    c,
                    "select s.*, w.canonical_path, w.git_root from sessions s "
                    "left join workspaces w on w.id = s.workspace_id where s.id = ?",
                    (sid,),
                )
                rows = _dict_rows(
                    c,
                    "select seq, role, message_json, created_at from messages where session_id = ? order by seq",
                    (sid,),
                )
                usage = _dict_rows(
                    c,
                    "select message_seq, sum(input_tokens) as input_tokens, sum(output_tokens) as output_tokens "
                    "from usage_events where session_id = ? and message_seq is not null group by message_seq",
                    (sid,),
                )
        except sqlite3.Error:
            return []
        if not sessions:
            return []
        sess = sessions[0]
        model = sess.get("model") or None
        usage_by_seq = {u["message_seq"]: u for u in usage}
        steps: list[dict] = []
        for row in rows:
            try:
                msg = json.loads(row["message_json"])
            except (TypeError, ValueError):
                continue
            if not isinstance(msg, dict):
                continue
            new = _model_message_steps(msg, S.parse_ts(row["created_at"]), model, row["message_json"])
            u = usage_by_seq.get(row["seq"])
            target = next((s for s in reversed(new) if s["role"] == "assistant"), None)
            if u and target is not None:
                target["input_tokens"] = u["input_tokens"]
                target["output_tokens"] = u["output_tokens"]
            steps.extend(new)
        if not steps:
            return []
        extra = {"product": "superagent-ai/grok-cli"}
        extra.update({k: sess[k] for k in ("mode", "status", "cwd_last", "git_root", "updated_at") if sess.get(k)})
        meta = {
            "agent": self.name,
            "session_id": sid,
            "source_path": f"{db}#{sid}",
            "title": sess.get("title"),
            "cwd": sess.get("cwd_at_start") or sess.get("canonical_path"),
            "model": model,
            "started_at": S.parse_ts(sess.get("created_at")),
            "extra": json.dumps(extra, ensure_ascii=False, default=str),
        }
        return [Parsed(meta=meta, steps=steps)]


__all__ = ["GrokCli", "grok_db", "grok_home"]
