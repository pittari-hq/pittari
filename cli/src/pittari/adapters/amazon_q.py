"""Amazon Q Developer CLI (``q chat``) and Kiro CLI adapters.

Amazon Q Developer CLI is read from its source: aws/amazon-q-developer-cli at 15cc8f3
(2026-04-23, workspace version 1.19.7, the last release before it moved to the closed-source
Kiro CLI). Files checked, under ``crates/chat-cli/src``: ``util/paths.rs``
(``database_path_static``), ``database/mod.rs`` (``get/set_conversation_by_path``),
``database/sqlite_migrations/007_conversations_table.sql``, ``cli/chat/conversation.rs``
(``ConversationState``, ``HistoryEntry``), ``cli/chat/message.rs`` (``UserMessage``,
``UserMessageContent``, ``ToolUseResult``, ``AssistantMessage``, ``AssistantToolUse``),
``cli/chat/parser.rs`` (``RequestMetadata``), ``cli/chat/cli/model.rs`` (``ModelInfo``) and
``api_client/model.rs`` (``ToolResultStatus``, ``EnvState``).

* The store is ``data.sqlite3`` in ``dirs::data_local_dir()/amazon-q``: ``~/Library/Application
  Support`` on macOS, ``$XDG_DATA_HOME`` or ``~/.local/share`` on Linux, ``%LOCALAPPDATA%`` on
  Windows. Table ``conversations(key, value)``: the key is the working directory and the value is
  ``ConversationState`` as JSON, so each folder keeps only its latest conversation.
* ``history`` is a list of ``{user, assistant, request_metadata}``. Enums are externally tagged:
  user ``content`` is ``{"Prompt": {prompt}}``, ``{"ToolUseResults": {tool_use_results}}`` or
  ``{"CancelledToolUses": {prompt, tool_use_results}}``; a result has ``tool_use_id``, ``content``
  (``[{"Text": ..} | {"Json": ..}]``) and ``status`` ``Success`` / ``Error``; ``assistant`` is
  ``{"Response": {message_id, content}}`` or ``{"ToolUse": {message_id, content, tool_uses}}``.
  ``user.timestamp`` is RFC 3339; ``request_metadata`` has ``model_id`` and the request's start and
  end in epoch ms. The store has no token counts.

Kiro CLI is closed source, so the ``kiro-cli`` class is written from public descriptions, not
code: the Kiro issue tracker (kirodotdev/Kiro #6440, the database at
``~/Library/Application Support/kiro-cli/data.sqlite3``), the open-source reader
prabhugr/kiro-cli-history (``kiro_history.py`` at e64dd0b), and the doubleagent research notes on
Kiro (seanthegeek/doubleagent ``research/kiro.md``, strings of Kiro CLI 2.27.1). They agree that
Kiro CLI keeps the same ``data.sqlite3`` in a ``kiro-cli`` folder, with the legacy
``conversations`` table plus ``conversations_v2(key, conversation_id, value, created_at,
updated_at)``: several conversations per folder, times in epoch ms, the same JSON value. Kiro
CLI's newer ``~/.kiro/sessions`` files are not read: their shape is not publicly established.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps
from .cursor import connect_ro

ABORTED = "turn_aborted"  # matches schema.INTERRUPT_MARKERS
_FRACTION = re.compile(r"(\.\d{6})\d+")


def data_local_dir() -> Path:
    """``dirs::data_local_dir()`` for this platform."""
    if sys.platform == "darwin":
        return Path("~/Library/Application Support").expanduser()
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or "~/AppData/Local").expanduser()
    return Path(os.environ.get("XDG_DATA_HOME") or "~/.local/share").expanduser()


def _ts(v: Any):
    if isinstance(v, str):
        v = _FRACTION.sub(r"\1", v)  # chrono writes nanoseconds
    return S.parse_ts(v)


def _tables(c: sqlite3.Connection) -> set[str]:
    return {r[0] for r in c.execute("select name from sqlite_master where type = 'table'")}


def _tag(v: Any) -> tuple[str | None, dict]:
    """An externally tagged serde enum: ``{"Variant": {...}}``."""
    if isinstance(v, dict) and len(v) == 1:
        name, body = next(iter(v.items()))
        return name, body if isinstance(body, dict) else {}
    return None, {}


def _result_text(blocks: Any) -> str | None:
    out = []
    for b in blocks if isinstance(blocks, list) else []:
        name, _ = _tag(b)
        if name == "Text" and isinstance(b["Text"], str):
            out.append(b["Text"])
        elif name == "Json":
            out.append(dumps(b["Json"]) or "")
        elif isinstance(b, str):
            out.append(b)
    return "\n".join(out) if out else None


class _QStore(Adapter):
    folder = ""
    env = ""

    def data_dir(self) -> Path:
        if env := os.environ.get(self.env):
            return Path(env).expanduser()
        return data_local_dir() / self.folder

    # ---- discovery -----------------------------------------------------------

    def discover(self) -> Iterable[Source]:
        db = self.data_dir() / "data.sqlite3"
        if not db.is_file():
            return
        seen: set[str] = set()
        try:
            with closing(connect_ro(db)) as c:
                tables = _tables(c)
                rows: list[tuple[str, str, Any, str]] = []
                if "conversations_v2" in tables:
                    q = "select conversation_id, 'v2', length(value), coalesce(updated_at, '') from conversations_v2"
                    rows += [(r[0], r[1], r[2], str(r[3])) for r in c.execute(q)]
                if "conversations" in tables:
                    q = (
                        "select json_extract(value, '$.conversation_id'), 'v1', length(value),"
                        " json_array_length(value, '$.history') from conversations where json_valid(value)"
                    )
                    rows += [(r[0], r[1], r[2], str(r[3])) for r in c.execute(q)]
        except sqlite3.Error:
            return
        for cid, table, size, extra in rows:
            if not isinstance(cid, str) or not cid or cid in seen:
                continue  # a v2 row wins over a v1 row for the same conversation
            seen.add(cid)
            yield Source(key=f"{self.name}:{cid}", path=Path(f"{db}#{table}:{cid}"), fingerprint=f"{size}:{extra}")

    # ---- parsing -------------------------------------------------------------

    def parse(self, path: Path) -> list[Parsed]:
        head, _, ref = str(path).rpartition("#")
        table, _, cid = ref.partition(":")
        if not head or table not in ("v1", "v2") or not cid:
            return []
        db = Path(head)
        try:
            with closing(connect_ro(db)) as c:
                if table == "v2":
                    row = c.execute(
                        "select key, value, created_at, updated_at from conversations_v2 where conversation_id = ?", (cid,)
                    ).fetchone()
                else:
                    row = c.execute(
                        "select key, value, null, null from conversations"
                        " where json_valid(value) and json_extract(value, '$.conversation_id') = ?",
                        (cid,),
                    ).fetchone()
        except sqlite3.Error:
            return []
        if not row:
            return []
        key, value, created, updated = row
        try:
            state = json.loads(value if isinstance(value, str) else bytes(value).decode("utf-8", errors="replace"))
        except (ValueError, TypeError):
            return []
        if not isinstance(state, dict):
            return []
        return self._parse_state(state, db=db, cwd=key if isinstance(key, str) else None, cid=cid, table=table, created=created, updated=updated)

    def _parse_state(self, state: dict, *, db: Path, cwd: str | None, cid: str, table: str, created: Any, updated: Any) -> list[Parsed]:
        steps: list[dict] = []
        tool_names: dict[str, str] = {}
        models: list[str] = []

        summary = state.get("latest_summary")
        if isinstance(summary, list) and summary and isinstance(summary[0], str) and summary[0].strip():
            md = summary[1] if len(summary) > 1 and isinstance(summary[1], dict) else {}
            steps.append(S.new_step(role="system", kind=S.SYSTEM, text=summary[0], timestamp=_ts(md.get("request_start_timestamp_ms"))))

        history = state.get("history")
        for entry in history if isinstance(history, list) else []:
            if isinstance(entry, list) and len(entry) >= 2:  # older builds stored (user, assistant) pairs
                entry = {"user": entry[0], "assistant": entry[1], "request_metadata": entry[2] if len(entry) > 2 else None}
            if not isinstance(entry, dict):
                continue
            md = entry.get("request_metadata") if isinstance(entry.get("request_metadata"), dict) else {}
            self._user(entry.get("user"), md, steps, tool_names, raw=dumps(entry.get("user")))
            self._assistant(entry.get("assistant"), md, steps, tool_names, models)

        nxt = state.get("next_message")
        if isinstance(nxt, dict):  # a prompt sent but not yet answered when the row was saved
            self._user(nxt, {}, steps, tool_names, raw=dumps(nxt))
        if not any(s["kind"] in (S.USER_MESSAGE, S.USER_COMMAND, S.ASSISTANT_MESSAGE, S.TOOL_CALL) for s in steps):
            return []

        info = state.get("model_info") if isinstance(state.get("model_info"), dict) else {}
        model = info.get("model_id") or state.get("model") or (models[-1] if models else None)
        started = _ts(created) or next((s["timestamp"] for s in steps if s["timestamp"]), None)
        extra = {
            "table": "conversations_v2" if table == "v2" else "conversations",
            "updated_at": _ts(updated).isoformat() if _ts(updated) else None,
            "model_name": info.get("model_name"),
            "valid_history_range": state.get("valid_history_range"),
        }
        meta = {
            "agent": self.name,
            "source_path": f"{db}#{table}:{cid}",
            "session_id": cid,
            "started_at": started,
            "title": None,
            "cwd": cwd,
            "model": model if isinstance(model, str) and model else None,
            "parent_session_id": None,
            "extra": dumps({k: v for k, v in extra.items() if v is not None}),
        }
        return [Parsed(meta=meta, steps=steps)]

    @staticmethod
    def _user(user: Any, md: dict, steps: list[dict], tool_names: dict[str, str], raw: str | None) -> None:
        if not isinstance(user, dict):
            return
        ts = _ts(user.get("timestamp")) or _ts(md.get("request_start_timestamp_ms"))

        def emit(**kw: Any) -> None:
            nonlocal raw
            kw.setdefault("timestamp", ts)
            steps.append(S.new_step(raw=raw, **kw))
            raw = None

        ctx = user.get("additional_context")
        if isinstance(ctx, str) and ctx.strip():
            emit(role="system", kind=S.SYSTEM, text=ctx)
        variant, body = _tag(user.get("content"))
        results = body.get("tool_use_results") if isinstance(body.get("tool_use_results"), list) else []
        if variant == "CancelledToolUses":
            emit(role="system", kind=S.SYSTEM, text=ABORTED)
        for r in results:
            if not isinstance(r, dict):
                continue
            tid = r.get("tool_use_id") if isinstance(r.get("tool_use_id"), str) else None
            failed = r.get("status") == "Error" or variant == "CancelledToolUses"
            emit(role="tool", kind=S.TOOL_RESULT, tool_call_id=tid, tool_name=tool_names.get(tid or ""), tool_output=_result_text(r.get("content")), is_error=failed)
        prompt = body.get("prompt")
        if isinstance(prompt, str) and prompt.strip():
            kind = S.USER_COMMAND if prompt.lstrip().startswith("/") else S.USER_MESSAGE
            emit(role="user", kind=kind, text=prompt, prompt_source="human")
        images = user.get("images")
        if isinstance(images, list) and images and not (isinstance(prompt, str) and prompt.strip()):
            emit(role="user", kind=S.USER_MESSAGE, text=f"[{len(images)} image(s)]", prompt_source="human")

    @staticmethod
    def _assistant(asst: Any, md: dict, steps: list[dict], tool_names: dict[str, str], models: list[str]) -> None:
        variant, body = _tag(asst)
        if variant not in ("Response", "ToolUse"):
            return
        model = md.get("model_id") if isinstance(md.get("model_id"), str) and md.get("model_id") else None
        if model and (not models or models[-1] != model):
            models.append(model)
        ts = _ts(md.get("stream_end_timestamp_ms")) or _ts(md.get("request_start_timestamp_ms"))
        raw: str | None = dumps({"assistant": asst, "request_metadata": md or None})
        mid = body.get("message_id") if isinstance(body.get("message_id"), str) else None

        def emit(**kw: Any) -> None:
            nonlocal raw
            steps.append(S.new_step(role="assistant", timestamp=ts, model=model, raw=raw, **kw))
            raw = None

        text = body.get("content")
        if isinstance(text, str) and text.strip():
            emit(kind=S.ASSISTANT_MESSAGE, text=text, step_id=mid)
        for tu in body.get("tool_uses") if isinstance(body.get("tool_uses"), list) else []:
            if not isinstance(tu, dict):
                continue
            tid = tu.get("id") if isinstance(tu.get("id"), str) else None
            name = tu.get("name") or tu.get("orig_name")
            if tid and isinstance(name, str):
                tool_names[tid] = name
            emit(kind=S.TOOL_CALL, tool_name=name, tool_call_id=tid, tool_input=dumps(tu.get("args", tu.get("orig_args"))))


class AmazonQ(_QStore):
    name = "amazon-q"
    display_name = "Amazon Q Developer CLI"
    folder = "amazon-q"
    env = "AMAZON_Q_DATA_DIR"


class KiroCli(_QStore):
    name = "kiro-cli"
    display_name = "Kiro CLI"
    folder = "kiro-cli"
    env = "KIRO_CLI_DATA_DIR"
