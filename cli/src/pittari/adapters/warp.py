"""Warp adapter, for Agent Mode conversations in the Warp terminal (and its ``warp-tui`` front end).

Checked against the source: warpdotdev/warp at efb5892 (2026-12-11)
(``crates/persistence/src/{schema.rs,model.rs}``, ``app/src/persistence/{sqlite.rs,block_list.rs}``,
``crates/warp_core/src/{paths.rs,macos.rs}`` and ``paths_tests.rs``) and the protobuf schema in
warpdotdev/warp-proto-apis at c70916a (``apis/multi_agent/v1/{task,input_context,file_content}.proto``).

* Where: ``warp.sqlite`` in Warp's state folder. macOS: the App Group container
  ``~/Library/Group Containers/2BBY89MBSN.dev.warp/Library/Application Support/<bundle id>/``
  (older installs: ``~/Library/Application Support/<bundle id>/``). Linux:
  ``$XDG_STATE_HOME/warp-terminal/`` (``~/.local/state``). Windows: ``%LOCALAPPDATA%\\warp\\Warp\\data\\``.
  Preview and open-source builds use their own folders; the TUI keeps its own database in ``tui/``.
* ``agent_conversations``: one row per conversation; ``conversation_data`` is JSON
  (``AgentConversationData``: parent conversation, agent name, usage totals) and ``summary`` is
  JSON (title, initial query, initial working directory).
* ``agent_tasks``: one row per task; ``task`` is a protobuf ``warp.multi_agent.v1.Task`` holding
  the messages (user queries, agent output, reasoning, tool calls and results, per-request
  model and charges). Sub-agents run as child tasks of the same conversation; agents started by
  an orchestrator are separate conversations with ``parent_conversation_id``.
* ``ai_queries`` (up-arrow history, pruned) only supplies a fallback model and folder.

There is no protobuf library here: a small wire-format reader plus the field numbers of the
messages read below. Tool inputs and results are rendered with field names where they are
listed here and field numbers otherwise.
"""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import json
import os
import sqlite3
import struct
import sys
from pathlib import Path
from typing import Any, Iterator

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps

INTERRUPTED = "[Request interrupted by user]"  # matches schema.INTERRUPT_MARKERS
_TEAM = "2BBY89MBSN"
_BUNDLES = ("dev.warp.Warp-Stable", "dev.warp.Warp-Preview", "dev.warp.WarpOss")
_LINUX = ("warp-terminal", "warp-terminal-preview", "warp-oss")
_WINDOWS = ("Warp", "WarpPreview", "WarpOss")


def warp_databases() -> list[Path]:
    """Every ``warp.sqlite`` that may exist. ``WARP_DATA_DIR`` (a folder holding ``warp.sqlite``,
    or the file itself) replaces the list."""
    env = os.environ.get("WARP_DATA_DIR")
    if env:
        p = Path(env).expanduser()
        return [p if p.suffix == ".sqlite" else p / "warp.sqlite"]
    home = Path.home()
    dirs: list[Path] = []
    if sys.platform == "darwin":
        group = home / "Library" / "Group Containers" / f"{_TEAM}.dev.warp" / "Library" / "Application Support"
        for b in _BUNDLES:
            dirs += [group / b, home / "Library" / "Application Support" / b]
    elif os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        dirs += [local / "warp" / n / "data" for n in _WINDOWS]
    else:
        state = Path(os.environ.get("XDG_STATE_HOME") or home / ".local" / "state")
        dirs += [state / n for n in _LINUX]
    out: list[Path] = []
    for d in dirs:
        out += [d / "warp.sqlite", d / "tui" / "warp.sqlite"]
    return out


# ---------------------------------------------------------------- protobuf wire format


def _varint(b: bytes, i: int) -> tuple[int, int]:
    out = shift = 0
    while True:
        if i >= len(b) or shift > 63:
            raise ValueError("truncated varint")
        c = b[i]
        i += 1
        out |= (c & 0x7F) << shift
        if not c & 0x80:
            return out, i
        shift += 7


def _fields(b: bytes) -> list[tuple[int, int, Any]]:
    out = []
    i, n = 0, len(b)
    while i < n:
        key, i = _varint(b, i)
        num, wt = key >> 3, key & 7
        if num == 0:
            raise ValueError("field 0")
        if wt == 0:
            v, i = _varint(b, i)
        elif wt == 2:
            ln, i = _varint(b, i)
            if i + ln > n:
                raise ValueError("truncated field")
            v, i = b[i : i + ln], i + ln
        elif wt in (1, 5):
            size = 8 if wt == 1 else 4
            if i + size > n:
                raise ValueError("truncated fixed")
            v, i = b[i : i + size], i + size
        else:
            raise ValueError("groups are not used")
        out.append((num, wt, v))
    return out


class _Msg:
    """A decoded message: field number -> values, in order."""

    __slots__ = ("f", "wt")

    def __init__(self, b: bytes):
        self.f: dict[int, list] = {}
        self.wt: dict[int, int] = {}
        for num, wt, v in _fields(b):
            self.f.setdefault(num, []).append(v)
            self.wt[num] = wt

    @classmethod
    def of(cls, b: Any) -> "_Msg | None":
        if not isinstance(b, (bytes, bytearray)):
            return None
        try:
            return cls(bytes(b))
        except ValueError:
            return None

    def has(self, n: int) -> bool:
        return n in self.f

    def str(self, n: int) -> str | None:
        v = self.f.get(n)
        return v[-1].decode("utf-8", "replace") if v and isinstance(v[-1], bytes) else None

    def int(self, n: int) -> int | None:
        v = self.f.get(n)
        return v[-1] if v and isinstance(v[-1], int) else None

    def msg(self, n: int) -> "_Msg | None":
        v = self.f.get(n)
        return _Msg.of(v[-1]) if v else None

    def msgs(self, n: int) -> list["_Msg"]:
        return [m for m in (_Msg.of(v) for v in self.f.get(n, [])) if m is not None]

    def raw(self, n: int) -> bytes | None:
        v = self.f.get(n)
        return v[-1] if v and isinstance(v[-1], bytes) else None


def _map(m: _Msg, n: int) -> list[tuple[str, _Msg | None]]:
    """A ``map<string, Message>`` field: repeated {1: key, 2: value}."""
    return [(e.str(1) or "", e.msg(2)) for e in m.msgs(n)]


def _timestamp(m: _Msg | None) -> dt.datetime | None:
    if m is None or not m.has(1):
        return None
    try:
        return dt.datetime.fromtimestamp(m.int(1) + (m.int(2) or 0) / 1e9, tz=dt.timezone.utc)
    except (OverflowError, OSError, ValueError, TypeError):
        return None


def _printable(b: bytes) -> str | None:
    try:
        s = b.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return s if all(c.isprintable() or c in "\n\r\t" for c in s) else None


def _guess(b: bytes, depth: int) -> Any:
    """A length-delimited value without a schema: text, a nested message, or bytes."""
    if not b:
        return ""
    text = _printable(b)
    if text is not None and not (b[0] == 0x0A and _Msg.of(b) is not None):
        return text
    if depth < 8 and (m := _Msg.of(b)) is not None:
        return _render(m, None, depth + 1)
    if text is None:
        try:
            return b.decode("utf-8")
        except UnicodeDecodeError:
            return "base64:" + base64.b64encode(b[:256]).decode()
    return text


def _scalar(wt: int, v: Any) -> Any:
    if wt == 1:
        return struct.unpack("<d", v)[0]
    if wt == 5:
        return struct.unpack("<f", v)[0]
    return v


def _render(m: _Msg, schema: dict | None, depth: int = 0) -> dict:
    """A message as a dict. ``schema`` maps field numbers to a name, ``(name, subschema)`` or
    ``(name, _STRUCT)``; a name ending in ``[]`` is repeated. Unknown fields keep their number."""
    out: dict[str, Any] = {}
    for num, vals in m.f.items():
        spec = (schema or {}).get(num)
        name, sub = (spec if isinstance(spec, tuple) else (spec, None)) if spec else (str(num), None)
        repeated = name.endswith("[]")
        name = name.rstrip("[]")
        wt = m.wt[num]
        rendered = []
        for v in vals:
            if wt != 2:
                rendered.append(_scalar(wt, v))
            elif sub is _STRUCT:
                rendered.append(_struct(v))
            elif isinstance(sub, dict):
                child = _Msg.of(v)
                rendered.append(_render(child, sub, depth + 1) if child else v.decode("utf-8", "replace"))
            elif spec:  # a named string field
                rendered.append(v.decode("utf-8", "replace"))
            else:
                rendered.append(_guess(v, depth))
        out[name] = rendered if repeated or len(rendered) > 1 else rendered[0]
    return out


_STRUCT = object()


def _value(b: bytes) -> Any:
    """``google.protobuf.Value``."""
    m = _Msg.of(b)
    if m is None:
        return None
    if m.has(2):
        return _scalar(1, m.f[2][-1])
    if m.has(3):
        return m.str(3)
    if m.has(4):
        return bool(m.int(4))
    if m.has(5):
        return _struct(m.raw(5) or b"")
    if m.has(6):
        lst = m.msg(6)
        return [_value(v) for v in (lst.f.get(1, []) if lst else [])]
    return None


def _struct(b: bytes) -> dict:
    """``google.protobuf.Struct``."""
    m = _Msg.of(b)
    if m is None:
        return {}
    return {e.str(1) or "": _value(e.raw(2) or b"") for e in m.msgs(1)}


def _strings(obj: Any) -> list[str]:
    if isinstance(obj, str):
        return [obj] if obj.strip() else []
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in _strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return []


# ---------------------------------------------------------------- the Task schema we read

# Message.message oneof
USER_QUERY, AGENT_OUTPUT, TOOL_CALL, TOOL_RESULT, SYSTEM_QUERY, UPDATE_TODOS = 2, 3, 4, 5, 9, 10
REASONING, SUMMARIZATION, WEB_SEARCH, WEB_FETCH, FROM_AGENTS, MODEL_USED, REQUEST_META = 15, 16, 19, 20, 24, 25, 30

_RANGE = {1: "start", 2: "end"}
_FILE = {1: "file_path", 2: "content", 3: ("line_range", _RANGE)}
# ToolCall.tool oneof: field -> (tool name, schema of its message)
TOOLS: dict[int, tuple[str, dict | None]] = {
    2: ("run_shell_command", {1: "command", 2: "is_read_only", 3: "uses_pager", 5: "is_risky", 6: "wait_until_complete", 7: "risk_category"}),
    3: ("search_codebase", {1: "query", 2: "path_filters[]", 3: "codebase_path"}),
    4: ("server", {1: "payload"}),
    5: ("read_files", {1: ("files[]", {1: "name", 2: ("line_ranges[]", _RANGE)})}),
    6: ("apply_file_diffs", {
        1: "summary",
        2: ("diffs[]", {1: "file_path", 2: "search", 3: "replace"}),
        3: ("new_files[]", {1: "file_path", 2: "content", 3: "allow_overwrite"}),
        4: ("deleted_files[]", {1: "file_path"}),
        5: ("v4a_updates[]", {1: "file_path", 2: "move_to", 3: ("hunks[]", {1: "change_context[]", 2: "pre_context", 3: "old", 4: "new", 5: "post_context"})}),
    }),
    7: ("suggest_plan", {1: "summary"}),
    8: ("suggest_create_plan", {}),
    9: ("grep", {1: "queries[]", 2: "path"}),
    10: ("file_glob", {1: "patterns[]", 2: "path"}),
    11: ("read_mcp_resource", {1: "uri", 2: "server_id"}),
    12: ("call_mcp_tool", {1: "name", 2: ("args", _STRUCT), 3: "server_id"}),
    13: ("write_to_long_running_shell_command", {1: "input", 3: "command_id"}),
    14: ("suggest_new_conversation", {1: "message_id"}),
    15: ("file_glob_v2", {1: "patterns[]", 2: "search_dir", 3: "max_matches", 4: "max_depth", 5: "min_depth"}),
    16: ("suggest_prompt", None),
    17: ("open_code_review", {}),
    18: ("init_project", {}),
    19: ("subagent", {1: "task_id", 2: "payload"}),
    20: ("read_documents", None),
    21: ("edit_documents", None),
    22: ("create_documents", None),
    23: ("read_shell_command_output", {1: "command_id"}),
    24: ("use_computer", None),
    25: ("insert_review_comments", None),
    26: ("read_skill", None),
    27: ("request_computer_use", None),
    28: ("fetch_conversation", {1: "conversation_id"}),
    30: ("send_message_to_agent", None),
    31: ("transfer_shell_command_control_to_user", {1: "reason"}),
    32: ("ask_user_question", None),
    34: ("upload_file_artifact", None),
    35: ("run_agents", None),
    36: ("wait_for_events", None),
    37: ("start_recording", None),
    38: ("stop_recording", None),
}
# ToolCallResult.result oneof
RESULTS: dict[int, str] = {
    2: "run_shell_command", 3: "search_codebase", 4: "server", 5: "read_files", 6: "apply_file_diffs",
    7: "suggest_plan", 8: "suggest_create_plan", 9: "grep", 14: "cancel", 15: "read_mcp_resource",
    16: "call_mcp_tool", 18: "suggest_new_conversation", 19: "file_glob_v2", 20: "suggest_prompt",
    21: "open_code_review", 22: "init_project", 23: "subagent", 24: "read_documents", 25: "edit_documents",
    26: "create_documents", 27: "read_shell_command_output", 28: "use_computer", 29: "insert_review_comments",
    30: "read_skill", 31: "request_computer_use", 32: "fetch_conversation", 34: "send_message_to_agent",
    35: "transfer_shell_command_control_to_user", 36: "ask_user_question", 38: "upload_file_artifact",
    39: "run_agents", 40: "wait_for_events", 41: "start_recording", 42: "stop_recording", 43: "denied_by_hook",
}
# Results shaped ``oneof result { Success success = 1; Error error = 2; }`` with ``Error.message = 1``.
_SUCCESS_OR_ERROR = {3, 5, 6, 9, 15, 16, 19}
_SHELL_FINISHED = {1: "output", 2: "exit_code", 3: "command_id"}


def _tool_call(tc: _Msg) -> tuple[str | None, str | None, str | None]:
    """(call id, tool name, input JSON)."""
    cid = tc.str(1)
    for num, (name, schema) in TOOLS.items():
        if tc.has(num):
            body = tc.msg(num)
            args = _render(body, schema) if body else {}
            if num == 4 and isinstance(args.get("payload"), str):  # server tools carry JSON
                with contextlib.suppress(ValueError):
                    args["payload"] = json.loads(args["payload"])
            return cid, name, dumps(args)
    other = next((n for n in tc.f if n != 1), None)
    if other is None:
        return cid, None, None
    body = tc.msg(other)
    return cid, f"tool_{other}", dumps(_render(body, None) if body else None)


def _tool_result(r: _Msg) -> tuple[str | None, str | None, str | None, bool]:
    """(call id, tool name, output text, is_error)."""
    cid = r.str(1)
    num = next((n for n in r.f if n not in (1, 11)), None)
    if num is None:
        return cid, None, None, False
    name = RESULTS.get(num, f"tool_{num}")
    body = r.msg(num)
    if num == 14:
        return cid, None, INTERRUPTED, True
    if body is None:
        return cid, name, None, False
    if num == 43:
        return cid, None, "\n".join(["denied by hook"] + _strings(_render(body, None))), True
    if num == 2:  # RunShellCommandResult
        fin = body.msg(5)
        if fin is not None:
            return cid, name, fin.str(1) or "", False
        if body.has(6):
            return cid, name, f"permission denied: {body.str(3) or ''}".strip(), True
        if body.has(7):
            return cid, name, "terminal busy", True
        if body.has(1):
            return cid, name, body.str(1), False
    if num == 27:  # ReadShellCommandOutputResult
        if (fin := body.msg(3)) is not None:
            return cid, name, fin.str(1) or "", False
        if body.has(4):
            return cid, name, "\n".join(_strings(_render(body.msg(4) or _Msg(b""), None))) or "error", True
    if num in _SUCCESS_OR_ERROR and body.has(2):
        err = body.msg(2)
        return cid, name, (err.str(1) if err else None) or "error", True
    text = "\n".join(_strings(_render(body, None)))
    return cid, name, text or None, False


def _context(m: _Msg | None) -> tuple[str | None, str | None]:
    """(pwd, git branch) from an ``InputContext``."""
    if m is None:
        return None, None
    d = m.msg(1)
    git = m.msg(11)
    return (d.str(1) if d else None) or None, (git.str(2) or None) if git else None


def _charges(meta: _Msg) -> tuple[dict, list[str]]:
    """Token counts summed over a ``RequestMetadata.charges``, and the models charged."""
    totals = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0}
    models: list[str] = []
    seen = False
    charges = meta.msg(2)
    for _, usage in _map(charges, 1) if charges else []:
        for kind in (1, 2, 3):  # direct, BYOK, custom endpoint
            for model, inf in _map(usage, kind) if usage else []:
                tc = inf.msg(1) if inf else None
                if tc is None:
                    continue
                seen = True
                if model and model not in models:
                    models.append(model)
                for key, n in (("input_tokens", 1), ("output_tokens", 2), ("cache_read_tokens", 3), ("cache_write_tokens", 4)):
                    totals[key] += tc.int(n) or 0
    return (totals if seen else {}), models


# ---------------------------------------------------------------- the adapter


@contextlib.contextmanager
def _connect(db: Path) -> Iterator[sqlite3.Connection]:
    with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)) as c:
        yield c


def _json(text: Any) -> dict:
    if not isinstance(text, str):
        return {}
    try:
        v = json.loads(text)
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


class Warp(Adapter):
    name = "warp"
    display_name = "Warp"

    def discover(self):
        seen: set[str] = set()
        for db in warp_databases():
            if not db.is_file():
                continue
            try:
                with _connect(db) as c:
                    rows = c.execute(
                        "select c.conversation_id, c.last_modified_at,"
                        " (select count(*) || ':' || coalesce(max(t.last_modified_at), '') from agent_tasks t"
                        "  where t.conversation_id = c.conversation_id)"
                        " from agent_conversations c"
                    ).fetchall()
            except sqlite3.Error:
                continue
            for cid, modified, tasks in rows:
                key = f"{self.name}:{cid}"
                if not cid or key in seen or str(tasks).startswith("0:"):
                    continue
                seen.add(key)
                yield Source(key=key, path=Path(f"{db}#{cid}"), fingerprint=f"{modified}:{tasks}")

    def parse(self, path: Path) -> list[Parsed]:
        db, _, cid = str(path).rpartition("#")
        if not db or not cid:
            return []
        try:
            with _connect(Path(db)) as c:
                conv = c.execute(
                    "select conversation_data, summary, last_modified_at from agent_conversations where conversation_id = ?", (cid,)
                ).fetchone()
                tasks = c.execute(
                    "select task_id, task, last_modified_at from agent_tasks where conversation_id = ? order by id", (cid,)
                ).fetchall()
                queries = []
                with contextlib.suppress(sqlite3.Error):
                    queries = c.execute(
                        "select model_id, working_directory from ai_queries where conversation_id = ? order by start_ts", (cid,)
                    ).fetchall()
        except sqlite3.Error:
            return []
        if conv is None:
            return []
        try:
            return self._build(path, cid, conv, tasks, queries)
        except Exception:  # a message shape we did not expect; never fail the whole scan
            return []

    def _build(self, path: Path, cid: str, conv: tuple, task_rows: list, queries: list) -> list[Parsed]:
        data, summary = _json(conv[0]), _json(conv[1])
        tasks: list[tuple[_Msg, bool]] = []
        for _, blob, _ in task_rows:
            t = _Msg.of(blob)
            if t is not None:
                tasks.append((t, not t.has(3) or not (t.msg(3) and t.msg(3).str(1))))
        if not tasks:
            return []
        is_child = bool(data.get("parent_conversation_id"))

        # Every message of every task, in time order; a message without a time keeps its place.
        entries = []
        for ti, (task, root) in enumerate(sorted(tasks, key=lambda x: not x[1])):
            last = None
            for mi, raw in enumerate(task.f.get(5, [])):
                m = _Msg.of(raw)
                if m is None:
                    continue
                ts = _timestamp(m.msg(14)) or last
                last = ts
                entries.append(((ts or dt.datetime.min.replace(tzinfo=dt.timezone.utc)), ti, mi, m, ts, root))
        entries.sort(key=lambda e: e[:3])

        # Per-request model and token counts.
        req_model: dict[str, str] = {}
        req_tokens: dict[str, dict] = {}
        for *_, m, _, _ in entries:
            rid = m.str(13) or ""
            if (mu := m.msg(MODEL_USED)) is not None and mu.str(1):
                req_model.setdefault(rid, mu.str(1))
            if (rm := m.msg(REQUEST_META)) is not None:
                tok, models = _charges(rm)
                if tok:
                    req_tokens[rid] = tok
                if models and rid not in req_model:
                    req_model[rid] = models[0]
        model = next(iter(req_model.values()), None) or next((q[0] for q in queries if q[0]), None)

        steps: list[dict] = []
        calls: dict[str, str] = {}
        cwd = summary.get("initial_working_directory") or None
        branch = None
        first_query = None
        used: set[str] = set()
        for *_, m, ts, root in entries:
            rid = m.str(13) or ""
            mid = m.str(1) or None
            mmodel = req_model.get(rid, model)
            first = len(steps)
            human = "subagent" if (is_child or not root) else "human"

            def add(**kw: Any) -> None:
                kw.setdefault("timestamp", ts)
                steps.append(S.new_step(**kw))

            if (uq := m.msg(USER_QUERY)) is not None:
                pwd, br = _context(uq.msg(2))
                cwd, branch = cwd or pwd, branch or br
                text = uq.str(1) or ""
                if text.strip():
                    first_query = first_query or text
                    add(role="user", kind=S.USER_MESSAGE, text=text, prompt_source=human)
            elif (ao := m.msg(AGENT_OUTPUT)) is not None:
                if (ao.str(1) or "").strip():
                    add(role="assistant", kind=S.ASSISTANT_MESSAGE, text=ao.str(1), model=mmodel)
            elif (ar := m.msg(REASONING)) is not None:
                if (ar.str(1) or "").strip():
                    add(role="assistant", kind=S.REASONING, text=ar.str(1), model=mmodel)
            elif (tc := m.msg(TOOL_CALL)) is not None:
                call_id, name, args = _tool_call(tc)
                if call_id and name:
                    calls[call_id] = name
                add(role="assistant", kind=S.TOOL_CALL, tool_name=name, tool_call_id=call_id, tool_input=args, model=mmodel)
            elif (tr := m.msg(TOOL_RESULT)) is not None:
                pwd, br = _context(tr.msg(11))
                cwd, branch = cwd or pwd, branch or br
                call_id, name, out, err = _tool_result(tr)
                add(role="tool", kind=S.TOOL_RESULT, tool_name=calls.get(call_id or "") or name, tool_call_id=call_id, tool_output=out, is_error=err)
            elif (sq := m.msg(SYSTEM_QUERY)) is not None:
                pwd, br = _context(sq.msg(2))
                cwd, branch = cwd or pwd, branch or br
                if sq.has(1):
                    acd = sq.msg(1)
                    add(role="system", kind=S.SYSTEM, text=f"[auto code diff] {(acd.str(1) if acd else '') or ''}".strip())
                elif sq.has(3):
                    add(role="system", kind=S.SYSTEM, text="[resumed conversation]")
            elif (su := m.msg(SUMMARIZATION)) is not None:
                cs = su.msg(1)
                if cs is not None and (cs.str(1) or "").strip():
                    add(role="system", kind=S.SYSTEM, text=cs.str(1))
            elif (ut := m.msg(UPDATE_TODOS)) is not None:
                add(role="assistant", kind=S.TOOL_CALL, tool_name="update_todos", tool_input=dumps(_render(ut, None)), model=mmodel)
            elif m.has(WEB_SEARCH) or m.has(WEB_FETCH):
                num = WEB_SEARCH if m.has(WEB_SEARCH) else WEB_FETCH
                body = m.msg(num)
                add(role="assistant", kind=S.TOOL_CALL, tool_name="web_search" if num == WEB_SEARCH else "web_fetch",
                    tool_input=dumps(_render(body, None) if body else None), model=mmodel)
            elif (fa := m.msg(FROM_AGENTS)) is not None:
                for rm in fa.msgs(1):
                    text = "\n".join(x for x in (rm.str(4), rm.str(5)) if x)
                    if text:
                        add(role="system", kind=S.SYSTEM, text=f"[message from agent {rm.str(2) or ''}]\n{text}")
            elif (rmeta := m.msg(REQUEST_META)) is not None:
                outcome = rmeta.int(4)
                if outcome == 2:
                    add(role="system", kind=S.SYSTEM, text=INTERRUPTED)
                elif outcome == 3:
                    add(role="system", kind=S.SYSTEM, text="[request failed]", is_error=True)
            # server events, debug output, model announcements, citations and the rest carry no turn.

            if len(steps) > first:
                steps[first]["step_id"] = mid
                steps[first]["raw"] = dumps(_render(m, None))
                if rid and rid not in used and rid in req_tokens and steps[first]["role"] != "user":
                    used.add(rid)  # charges are per request; count them once
                    steps[first].update(req_tokens[rid])
                    steps[first]["model"] = req_model.get(rid) or steps[first].get("model")

        if not steps:
            return []
        root_task = next((t for t, root in tasks if root), tasks[0][0])
        title = summary.get("title") or root_task.str(2) or summary.get("initial_query") or first_query
        cwd = cwd or next((q[1] for q in queries if q[1]), None)
        times = [e[4] for e in entries if e[4]]
        usage = data.get("conversation_usage_metadata") if isinstance(data.get("conversation_usage_metadata"), dict) else {}
        extra = {
            "agent_name": data.get("agent_name"),
            "run_id": data.get("run_id"),
            "harness": data.get("orchestration_harness_type"),
            "is_remote_child": data.get("is_remote_child"),
            "credits_spent": usage.get("credits_spent"),
            "token_usage": usage.get("token_usage"),
            "was_summarized": usage.get("was_summarized"),
            "tasks": len(tasks),
            "database": Path(str(path).rpartition("#")[0]).parent.name,
        }
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": cid,
            "started_at": min(times) if times else S.parse_ts(conv[2]),
            "title": (title or "").strip()[:200] or None,
            "cwd": cwd,
            "model": model,
            "parent_session_id": data.get("parent_conversation_id") or None,
            "git_branch": branch,
            "extra": dumps({k: v for k, v in extra.items() if v not in (None, "", [], {}, False)}),
        }
        return [Parsed(meta=meta, steps=steps)]
