"""Goose adapter (github.com/block/goose, the open-source agent from Block).

Checked against the goose source v1.63.0: ``crates/goose/src/session/session_manager.rs`` (tables,
schema migrations 1-18, ``get_conversation``), ``crates/goose/src/session/legacy.rs``,
``crates/goose/src/config/paths.rs`` and ``crates/oi-kit-provider-types/src/conversation/message.rs``
/ ``tool_result_serde.rs`` (message JSON).

* **SQLite** (goose 1.10 and later): ``<data>/sessions/sessions.db``. Table ``sessions`` (``id``,
  ``name``, ``description``, ``session_type``, ``working_dir``, ``created_at``, token totals,
  ``model_config_json``, ``parent_session_id``, ...) and table ``messages`` (``session_id``,
  ``message_id``, ``role``, ``content_json``, ``created_timestamp`` in seconds, ``metadata_json``),
  read in ``created_timestamp, id`` order. Older databases lack later columns.
* **JSONL** (before): ``<data>/sessions/<name>.jsonl``, a metadata line (``description``,
  ``working_dir``, token totals) then one message per line. SQLite goose imports these on first
  start and keeps the files, so a file whose id is already in the database is skipped.

A message is ``{role, created, content: [...], metadata: {userVisible, agentVisible, usage,
inference, ...}}``. Content blocks are tagged by ``type``: ``text``, ``image``, ``document``,
``toolRequest`` (``toolCall: {status, value: {name, arguments}}``), ``toolResponse``
(``toolResult: {status, value: CallToolResult | [content]}`` or ``{status: "error", error}``),
``thinking``, ``redactedThinking``, ``systemNotification``, ``error`` and confirmation blocks.
Tool responses travel in user-role messages.

``<data>`` is ``$GOOSE_PATH_ROOT/data`` when that is set, else the ``etcetera`` app directory for
Block/goose: ``$XDG_DATA_HOME/goose`` or ``~/.local/share/goose`` on Linux and macOS,
``%APPDATA%\\Block\\goose\\data`` on Windows.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint

DB_NAME = "sessions.db"
_SKIP_TYPES = ("hidden",)  # internal one-off model calls (titles, tool labels)


def goose_data() -> Path:
    if env := os.environ.get("GOOSE_DATA_DIR"):  # Pittari's own override
        return Path(env).expanduser()
    root = os.environ.get("GOOSE_PATH_ROOT")
    if root and os.path.isabs(root):
        return Path(root) / "data"
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or "~/AppData/Roaming").expanduser() / "Block" / "goose" / "data"
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg and os.path.isabs(xdg) else Path("~/.local/share").expanduser()
    return base / "goose"


def _connect(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=5)


def _columns(c: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in c.execute(f"pragma table_info({table})")}


def _rows(c: sqlite3.Connection, sql: str, args: tuple = ()) -> list[dict]:
    cur = c.execute(sql, args)
    cols = [x[0] for x in cur.description]
    return [dict(zip(cols, r)) for r in cur]


def _json(v: Any) -> Any:
    if isinstance(v, (bytes, bytearray)):
        v = v.decode("utf-8", errors="replace")
    if not isinstance(v, str):
        return v
    try:
        return json.loads(v)
    except ValueError:
        return None


def _obj(v: Any) -> dict:
    v = _json(v)
    return v if isinstance(v, dict) else {}


def _content_text(items: Any) -> str | None:
    """Text of MCP content items (text / image / resource)."""
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        if isinstance(it.get("text"), str):
            out.append(it["text"])
        elif it.get("type") == "image":
            out.append(f"[{it.get('mimeType') or 'image'}]")
        elif isinstance(it.get("resource"), dict):
            res = it["resource"]
            out.append(res["text"] if isinstance(res.get("text"), str) else f"[resource: {res.get('uri') or ''}]")
    return "\n".join(out) or None


def _tool_result(tr: Any) -> tuple[str | None, bool]:
    if not isinstance(tr, dict):
        return dumps(tr), False
    if tr.get("status") == "error":
        return (tr.get("error") if isinstance(tr.get("error"), str) else dumps(tr.get("error"))), True
    value = tr.get("value")
    if isinstance(value, list):  # older sessions stored the content list itself
        return _content_text(value), False
    if isinstance(value, dict):
        text = _content_text(value.get("content"))
        if text is None and value.get("structuredContent") is not None:
            text = dumps(value["structuredContent"])
        return text, bool(value.get("isError"))
    return dumps(value), False


def _tool_call(tc: Any) -> tuple[str | None, str | None]:
    """(tool name, input JSON) of a toolRequest's ``toolCall``."""
    if not isinstance(tc, dict):
        return None, dumps(tc)
    if tc.get("status") == "error":
        return None, dumps({"error": tc.get("error")})
    value = tc.get("value") if isinstance(tc.get("value"), dict) else {}
    return value.get("name"), dumps(value.get("arguments"))


def _usage(meta: dict) -> dict:
    u = meta.get("usage") if isinstance(meta.get("usage"), dict) else {}
    tok = dict(
        input_tokens=u.get("inputTokens"),
        output_tokens=u.get("outputTokens"),
        cache_read_tokens=u.get("cacheReadTokens"),
        cache_write_tokens=u.get("cacheWriteTokens"),
    )
    return {k: v for k, v in tok.items() if isinstance(v, (int, float))}


def _model(meta: dict) -> str | None:
    inf = meta.get("inference") if isinstance(meta.get("inference"), dict) else {}
    m = inf.get("resolvedModel") or inf.get("requestedModel")
    return m if isinstance(m, str) and m else None


def _message_steps(msg: dict, human: str, default_model: str | None, steps: list[dict], names: dict[str, str | None]) -> None:
    role = msg.get("role")
    if role not in ("user", "assistant"):
        return
    meta = msg.get("metadata") if isinstance(msg.get("metadata"), dict) else {}
    ts = S.parse_ts(msg.get("created"))
    mid = msg.get("id") if isinstance(msg.get("id"), str) else None
    content = msg.get("content") if isinstance(msg.get("content"), list) else []
    raw: str | None = dumps({k: v for k, v in msg.items() if k != "__line__"})
    model = _model(meta) or default_model
    usage = _usage(meta) if role == "assistant" else {}

    def emit(**kw: Any) -> None:
        nonlocal raw, usage
        kw.setdefault("timestamp", ts)
        kw.setdefault("parent_id", mid)
        if kw.get("role") == "assistant":
            kw = {"model": model, **usage, **kw}
            usage = {}  # per-message token counts go on its first step
        steps.append(S.new_step(raw=raw, **kw))
        raw = None  # attached once, to the first step this message produces

    injected = meta.get("userVisible") is False or meta.get("turnContext") or meta.get("compactionSummary")
    texts: list[str] = []

    def flush() -> None:
        text = "\n".join(t for t in texts if t)
        texts.clear()
        if not text.strip():
            return
        if role == "assistant":
            emit(role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, step_id=mid)
        elif injected:
            emit(role="system", kind=S.SYSTEM, text=text, step_id=mid)
        else:
            emit(role="user", kind=S.USER_MESSAGE, text=text, step_id=mid, prompt_source=human)

    for b in content:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "text" and isinstance(b.get("text"), str):
            texts.append(b["text"])
        elif t in ("image", "document"):
            texts.append(f"[{b.get('name') or b.get('mimeType') or t}]")
        elif t in ("thinking", "reasoning"):
            flush()
            text = b.get("thinking") if isinstance(b.get("thinking"), str) else b.get("text")
            if isinstance(text, str) and text.strip():
                emit(role="assistant", kind=S.REASONING, text=text)
        elif t in ("toolRequest", "frontendToolRequest"):
            flush()
            name, args = _tool_call(b.get("toolCall"))
            if isinstance(b.get("id"), str):
                names[b["id"]] = name
            emit(role="assistant", kind=S.TOOL_CALL, tool_name=name, tool_call_id=b.get("id"), tool_input=args)
        elif t == "toolResponse":
            flush()
            out, err = _tool_result(b.get("toolResult"))
            emit(role="tool", kind=S.TOOL_RESULT, tool_name=names.get(str(b.get("id"))), tool_call_id=b.get("id"), tool_output=out, is_error=err)
        elif t == "error":
            flush()
            emit(role="system", kind=S.SYSTEM, text=f"{b.get('kind') or 'error'}: {b.get('message') or ''}".strip(), is_error=True)
        elif t == "systemNotification" and b.get("notificationType") in ("inlineMessage", "creditsExhausted"):
            flush()
            if isinstance(b.get("msg"), str) and b["msg"].strip():
                emit(role="system", kind=S.SYSTEM, text=b["msg"], is_error=b.get("notificationType") == "creditsExhausted")
        # redactedThinking, confirmation / elicitation blocks and progress notices carry no transcript text
    flush()


def _prompt_source(session_type: Any) -> str:
    return {"sub_agent": "subagent", "scheduled": "scheduled"}.get(str(session_type or ""), "human")


def _session_tokens(row: dict, steps: list[dict]) -> dict:
    """Session totals, used only when no message carries its own usage (older sessions)."""
    if any(s.get("input_tokens") is not None or s.get("output_tokens") is not None for s in steps):
        return {}
    pick = lambda *keys: next((row[k] for k in keys if isinstance(row.get(k), (int, float))), None)  # noqa: E731
    tok = dict(
        input_tokens=pick("accumulated_input_tokens", "input_tokens"),
        output_tokens=pick("accumulated_output_tokens", "output_tokens"),
        cache_read_tokens=pick("accumulated_cache_read_tokens", "cache_read_tokens"),
        cache_write_tokens=pick("accumulated_cache_write_tokens", "cache_write_tokens"),
    )
    return {k: v for k, v in tok.items() if v is not None}


class Goose(Adapter):
    name = "goose"
    display_name = "Goose"

    def discover(self):
        sessions = goose_data() / "sessions"
        if not sessions.is_dir():
            return
        db = sessions / DB_NAME
        in_db: set[str] = set()
        found: list[tuple[str, str]] = []
        if db.is_file():
            try:
                with closing(_connect(db)) as c:
                    cols = _columns(c, "sessions")
                    stype = "session_type" if "session_type" in cols else "'user'"
                    counts = {r[0]: (r[1], r[2]) for r in c.execute("select session_id, count(*), max(id) from messages group by session_id")}
                    for sid, updated, kind in c.execute(f"select id, updated_at, {stype} from sessions"):
                        if not isinstance(sid, str):
                            continue
                        in_db.add(sid)
                        n, last = counts.get(sid, (0, 0))
                        if n and kind not in _SKIP_TYPES:
                            found.append((sid, f"db:{updated}:{n}:{last}"))
            except sqlite3.Error:
                found = []
        for sid, fp in found:
            yield Source(key=f"{self.name}:{sid}", path=Path(f"{db}#{sid}"), fingerprint=fp)
        for p in sorted(sessions.glob("*.jsonl")):
            if p.stem not in in_db:  # imported into SQLite already
                yield Source(key=f"{self.name}:{p.stem}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        head, sep, sid = str(path).rpartition("#")
        if sep and head.endswith(".db"):
            try:
                with closing(_connect(Path(head))) as c:
                    return self._parse_db(c, sid, str(path))
            except sqlite3.Error:
                return []
        return self._parse_jsonl(Path(path))

    def _parse_db(self, c: sqlite3.Connection, sid: str, source: str) -> list[Parsed]:
        rows = _rows(c, "select * from sessions where id = ?", (sid,))
        if not rows:
            return []
        row = rows[0]
        messages = []
        for r in _rows(c, "select * from messages where session_id = ? order by created_timestamp, id", (sid,)):
            content = _json(r.get("content_json"))
            messages.append({"id": r.get("message_id"), "role": r.get("role"), "created": r.get("created_timestamp"), "content": content if isinstance(content, list) else [], "metadata": _obj(r.get("metadata_json"))})
        return self._build(row, messages, source, "sqlite")

    def _parse_jsonl(self, path: Path) -> list[Parsed]:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
        except OSError:
            return []
        records = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict):
                records.append(d)
        if not records or "role" in records[0]:
            return []  # the first line must be the session metadata
        head = {**records[0], "id": path.stem}
        return self._build(head, [r for r in records[1:] if "role" in r], str(path), "jsonl")

    def _build(self, row: dict, messages: list[dict], source: str, storage: str) -> list[Parsed]:
        config = _obj(row.get("model_config_json") or row.get("model_config"))
        model = config.get("model_name") if isinstance(config.get("model_name"), str) else None
        human = _prompt_source(row.get("session_type"))
        steps: list[dict] = []
        names: dict[str, str | None] = {}
        for m in messages:
            if isinstance(m, dict):
                _message_steps(m, human, model, steps, names)
        if not steps:
            return []
        title = next((t for t in (row.get("name"), row.get("description")) if isinstance(t, str) and t.strip()), None)
        recipe = _obj(row.get("recipe_json") or row.get("recipe"))
        extra = {
            "storage": storage,
            "session_type": row.get("session_type"),
            "provider": row.get("provider_name"),
            "goose_mode": row.get("goose_mode"),
            "schedule_id": row.get("schedule_id"),
            "project_id": row.get("project_id"),
            "recipe": recipe.get("title"),
        }
        meta = {
            "agent": self.name,
            "source_path": source,
            "session_id": row.get("id"),
            "started_at": S.parse_ts(row.get("created_at")),
            "title": title,
            "cwd": row.get("working_dir") or None,
            "model": model,
            "parent_session_id": row.get("parent_session_id") or None,
            "extra": dumps({k: v for k, v in extra.items() if v not in (None, "")}),
            **_session_tokens(row, steps),
        }
        return [Parsed(meta=meta, steps=steps)]
