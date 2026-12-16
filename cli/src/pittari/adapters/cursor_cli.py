"""Cursor CLI adapter (``cursor-agent`` / ``agent``, the terminal agent from Cursor).

Cursor CLI is closed source. This adapter is written from public descriptions, not from the
tool's code: the doubleagent research notes (github.com/seanthegeek/doubleagent,
``research/cursor.md`` "CLI chat store" and "CLI session and trust files", observed on
cursor-agent 2026.10.19-6bbf2c4), its issue #235, and the open-source reader in codeburn
(github.com/getagentseal/codeburn ``src/providers/cursor-agent.ts`` at 047b956, 2026-12-11), which
agree on the layout below. agentgrep's docs place the same store under ``~/.config/cursor``.

* One folder per session: ``<home>/chats/<md5 of the cwd>/<session id>/`` with ``store.db``,
  ``meta.json`` (``createdAtMs``, ``updatedAtMs``, ``cwd``, ``title``, ``isSubagent``) and
  ``prompt_history.json``. ``<home>`` is ``~/.cursor`` (macOS, observed) or ``~/.config/cursor``.
  ``agent acp`` sessions use ``<home>/acp-sessions/<id>/store.db`` the same way.
* ``store.db``: ``meta(key, value)`` with one row, key ``0``, whose value is hex-encoded JSON
  (``agentId``, ``createdAt``, ``lastUsedModel``, ``latestRootBlobId``, ``name``, ``mode``), and
  ``blobs(id, data)``, content-addressed by sha256. JSON blobs are model messages in the AI SDK
  shape: ``{role, content, providerOptions}``, ``role`` system / user / assistant / tool, blocks
  ``text``, ``reasoning`` (``providerOptions.cursor.modelName``), ``tool-call`` (``toolCallId``,
  ``toolName``, ``args``) and ``tool-result`` (``result``; the tool message's
  ``providerOptions.cursor.highLevelToolCallResult.isError``). The other blobs are protobuf state
  nodes. A conversation root has field 1 = the message blob ids in order (raw 32-byte hashes),
  field 9 = the workspace URI and field 26 = a millisecond time stamp. Every root is merged in
  rowid order, since the latest one drops messages that were summarized away.
* Messages carry no time. A prompt's ``<timestamp>`` tag gives its minute; other steps take the
  time stamp of the first root that lists them, so step times are approximate. No token counts.
* A typed prompt is wrapped as ``<timestamp>..</timestamp>\\n<user_query>..</user_query>``; the
  long context prompt (``<user_info>``, rules, git status) is a plain user string and is emitted
  as a system step. System prompts are not emitted.
* A store whose id is also a ``composerData:<id>`` key in Cursor's IDE database is an IDE chat,
  which the ``cursor`` adapter reads, so it is skipped here.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint
from .cursor import connect_ro, cursor_db, uri_to_path

_QUERY = re.compile(r"<user_query>(.*?)(?:</user_query>|\Z)", re.S)
_STAMP = re.compile(
    r"<timestamp>[A-Za-z]+, ([A-Za-z]{3}) (\d{1,2}), (\d{4}), (\d{1,2}):(\d{2}) (AM|PM) \(UTC(?:([+-]\d{1,2})(?::(\d{2}))?)?\)</timestamp>"
)
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_ROOT_MESSAGES, _ROOT_WORKSPACE, _ROOT_STAMP = 1, 9, 26
_MIN_MS = 1_577_836_800_000  # 2020-01-01: older "stamps" are not times


def cursor_cli_homes() -> list[Path]:
    """Folders that may hold ``chats/``. ``CURSOR_CLI_DATA_DIR`` replaces the whole list."""
    if env := os.environ.get("CURSOR_CLI_DATA_DIR"):
        return [Path(env).expanduser()]
    xdg = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    out = [Path("~/.cursor").expanduser(), Path(xdg).expanduser() / "cursor"]
    seen: set[str] = set()
    return [p for p in out if not (str(p) in seen or seen.add(str(p)))]


def _read_json(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None


def _ide_composer_ids() -> set[str]:
    db = cursor_db()
    if not db.is_file():
        return set()
    try:
        with closing(connect_ro(db)) as c:
            rows = c.execute("select key from cursorDiskKV where key >= 'composerData:' and key < 'composerData;'")
            return {k[len("composerData:") :] for (k,) in rows if isinstance(k, str)}
    except sqlite3.Error:
        return set()


# ---- protobuf wire format (enough to read the root nodes) ----------------------


def _varint(buf: bytes, pos: int) -> tuple[int, int] | None:
    result, shift = 0, 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if b < 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            return None
    return None


def _proto_fields(buf: bytes) -> list[tuple[int, int | bytes]] | None:
    """Top-level (field number, value) pairs, or None when ``buf`` is not one protobuf message."""
    out: list[tuple[int, int | bytes]] = []
    pos = 0
    while pos < len(buf):
        key = _varint(buf, pos)
        if key is None:
            return None
        pos = key[1]
        field, wire = key[0] >> 3, key[0] & 7
        if wire == 0:
            v = _varint(buf, pos)
            if v is None:
                return None
            out.append((field, v[0]))
            pos = v[1]
        elif wire == 2:
            n = _varint(buf, pos)
            if n is None or n[1] + n[0] > len(buf):
                return None
            out.append((field, buf[n[1] : n[1] + n[0]]))
            pos = n[1] + n[0]
        elif wire == 1:
            pos += 8
        elif wire == 5:
            pos += 4
        else:
            return None
    return out if pos == len(buf) else None


def _bytes(v: Any) -> bytes | None:
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v)
    if isinstance(v, str):
        return v.encode("utf-8")
    return None


def _ordered_messages(rows: list[tuple[Any, Any]]) -> tuple[list[tuple[str, dict, int | None]], str | None]:
    """[(blob id, message, root time stamp ms)] in conversation order, and the workspace URI."""
    json_blobs: dict[str, bytes] = {}
    nodes: list[bytes] = []
    for bid, data in rows:
        b = _bytes(data)
        if not b or not isinstance(bid, str):
            continue
        if b[:1] == b"{":
            json_blobs[bid] = b
        else:
            nodes.append(b)
    order: list[tuple[str, int | None]] = []
    seen: set[str] = set()
    workspace: str | None = None
    for node in nodes:
        fields = _proto_fields(node)
        if not fields:
            continue
        stamps = [v for f, v in fields if f == _ROOT_STAMP and isinstance(v, int)]
        if not stamps:
            continue
        ids = [v.hex() for f, v in fields if f == _ROOT_MESSAGES and isinstance(v, bytes) and len(v) == 32]
        if not ids or not all(i in json_blobs for i in ids):
            continue
        stamp = stamps[0] if _MIN_MS <= stamps[0] <= (time.time() + 86400) * 1000 else None
        for i in ids:
            if i not in seen:
                seen.add(i)
                order.append((i, stamp))
        ws = next((v for f, v in fields if f == _ROOT_WORKSPACE and isinstance(v, bytes)), None)
        if ws:
            workspace = ws.decode("utf-8", errors="replace")
    if not order:  # no readable root: fall back to the order the blobs were written
        order = [(i, None) for i in json_blobs]
    out = []
    for i, stamp in order:
        try:
            msg = json.loads(json_blobs[i].decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if isinstance(msg, dict):
            out.append((i, msg, stamp))
    return out, workspace


def _prompt_time(text: str) -> dt.datetime | None:
    m = _STAMP.search(text)
    if not m or m.group(1) not in _MONTHS:
        return None
    try:
        hour = int(m.group(4)) % 12 + (12 if m.group(6) == "PM" else 0)
        sign = -1 if (m.group(7) or "").startswith("-") else 1
        offset = sign * (abs(int(m.group(7) or 0)) * 60 + int(m.group(8) or 0))
        tz = dt.timezone(dt.timedelta(minutes=offset))
        local = dt.datetime(int(m.group(3)), _MONTHS.index(m.group(1)) + 1, int(m.group(2)), hour, int(m.group(5)), tzinfo=tz)
        return local.astimezone(dt.timezone.utc)
    except (ValueError, OverflowError):
        return None


def _blocks(content: Any) -> list[dict]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _text(blocks: list[dict]) -> str | None:
    out = []
    for b in blocks:
        if b.get("type") == "text" and isinstance(b.get("text"), str):
            out.append(b["text"])
        elif b.get("type") in ("image", "file"):
            out.append(f"[{b.get('mediaType') or b.get('mimeType') or b['type']}]")
    text = "\n".join(x for x in out if x)
    return text if text.strip() else None


def _cursor_opts(obj: Any) -> dict:
    po = obj.get("providerOptions") if isinstance(obj, dict) else None
    cur = po.get("cursor") if isinstance(po, dict) else None
    return cur if isinstance(cur, dict) else {}


def _slim(msg: dict) -> str | None:
    """The message without reasoning signatures and file snapshots."""
    content = msg.get("content")
    if isinstance(content, list):
        content = [{k: v for k, v in b.items() if k != "signature"} if isinstance(b, dict) else b for b in content]
    out = {**msg, "content": content}
    hl = _cursor_opts(msg).get("highLevelToolCallResult")
    if isinstance(hl, dict):
        out["providerOptions"] = {"cursor": {"highLevelToolCallResult": {"isError": hl.get("isError")}}}
    return dumps(out)


class CursorCli(Adapter):
    name = "cursor-cli"
    display_name = "Cursor CLI"

    def discover(self) -> Iterable[Source]:
        stores: list[Path] = []
        for home in cursor_cli_homes():
            if home.is_dir():
                stores += sorted(home.glob("chats/*/*/store.db")) + sorted(home.glob("acp-sessions/*/store.db"))
        if not stores:
            return
        ide = _ide_composer_ids()
        seen: set[str] = set()
        for db in stores:
            sid = db.parent.name
            if sid in ide or sid in seen:
                continue
            seen.add(sid)
            fp = file_fingerprint(db, db.with_name("store.db-wal"), db.with_name("meta.json"))
            yield Source(key=f"{self.name}:{sid}", path=db, fingerprint=fp)

    def parse(self, path: Path) -> list[Parsed]:
        db = Path(path)
        try:
            with closing(connect_ro(db)) as c:
                meta_rows = c.execute("select key, value from meta").fetchall()
                rows = c.execute("select id, data from blobs order by rowid").fetchall()
        except sqlite3.Error:
            return []
        store_meta = self._store_meta(meta_rows)
        try:
            messages, workspace = _ordered_messages(rows)
        except (ValueError, TypeError):
            return []
        side = _read_json(db.with_name("meta.json"))
        side = side if isinstance(side, dict) else {}

        steps: list[dict] = []
        models: list[str] = []
        calls: dict[str, str | None] = {}
        last_ts: dt.datetime | None = None
        for bid, msg, stamp in messages:
            ts = S.parse_ts(stamp) if stamp else None
            last_ts = self._message(bid, msg, ts or last_ts, steps, models, calls) or last_ts
        if not steps:
            return []

        cwd = side.get("cwd") if isinstance(side.get("cwd"), str) and side.get("cwd") else uri_to_path(workspace)
        title = side.get("title") or store_meta.get("name")
        last_used = store_meta.get("lastUsedModel")
        model = models[-1] if models else (last_used if isinstance(last_used, str) and last_used != "default" else None)
        extra = {
            "mode": store_meta.get("mode"),
            "last_used_model": last_used,
            "is_subagent": side.get("isSubagent") or None,
            "acp": db.parent.parent.name == "acp-sessions" or None,
        }
        meta = {
            "agent": self.name,
            "source_path": str(db),
            "session_id": store_meta.get("agentId") if isinstance(store_meta.get("agentId"), str) else db.parent.name,
            "started_at": S.parse_ts(side.get("createdAtMs") or store_meta.get("createdAt")) or next((s["timestamp"] for s in steps if s["timestamp"]), None),
            "title": title if isinstance(title, str) and title.strip() else None,
            "cwd": cwd,
            "model": model,
            "parent_session_id": None,
            "extra": dumps({k: v for k, v in extra.items() if v is not None}),
        }
        return [Parsed(meta=meta, steps=steps)]

    @staticmethod
    def _store_meta(rows: list[tuple[Any, Any]]) -> dict:
        for key, value in rows:
            if str(key) != "0":
                continue
            raw = _bytes(value) or b""
            text = raw.decode("utf-8", errors="replace").strip()
            if re.fullmatch(r"(?:[0-9a-fA-F]{2})+", text):
                text = bytes.fromhex(text).decode("utf-8", errors="replace")
            try:
                d = json.loads(text)
            except ValueError:
                return {}
            return d if isinstance(d, dict) else {}
        return {}

    def _message(self, bid: str, msg: dict, ts: dt.datetime | None, steps: list[dict], models: list[str], calls: dict[str, str | None]) -> dt.datetime | None:
        role = msg.get("role")
        blocks = _blocks(msg.get("content"))
        raw: str | None = _slim(msg)

        def emit(**kw: Any) -> None:
            nonlocal raw
            kw.setdefault("timestamp", ts)
            steps.append(S.new_step(raw=raw, parent_id=bid, **kw))
            raw = None

        if role == "user":
            text = _text(blocks)
            if not text:
                return None
            queries = [q.strip() for q in _QUERY.findall(text) if q.strip()]
            if not queries:  # injected context, not something the person typed
                raw = None
                emit(role="system", kind=S.SYSTEM, text=text)
                return None
            prompt_ts = _prompt_time(text) or ts
            query = "\n\n".join(queries)
            kind = S.USER_COMMAND if query.startswith("/") else S.USER_MESSAGE
            emit(role="user", kind=kind, text=query, step_id=bid, prompt_source="human", timestamp=prompt_ts)
            return prompt_ts
        if role == "assistant":
            first = True
            for b in blocks:
                bt = b.get("type")
                model = _cursor_opts(b).get("modelName")
                model = model if isinstance(model, str) and model else None
                if model and (not models or models[-1] != model):
                    models.append(model)
                if bt == "reasoning":
                    if isinstance(b.get("text"), str) and b["text"].strip():
                        emit(role="assistant", kind=S.REASONING, text=b["text"], model=model or (models[-1] if models else None))
                elif bt == "text":
                    if isinstance(b.get("text"), str) and b["text"].strip():
                        emit(role="assistant", kind=S.ASSISTANT_MESSAGE, text=b["text"], step_id=bid if first else None, model=models[-1] if models else None)
                        first = False
                elif bt == "tool-call":
                    cid = b.get("toolCallId") if isinstance(b.get("toolCallId"), str) else None
                    calls[cid or ""] = b.get("toolName")
                    args = b.get("args", b.get("input"))
                    emit(role="assistant", kind=S.TOOL_CALL, tool_name=b.get("toolName"), tool_call_id=cid, tool_input=dumps(args), model=models[-1] if models else None)
            return None
        if role == "tool":
            hl = _cursor_opts(msg).get("highLevelToolCallResult")
            hl = hl if isinstance(hl, dict) else {}
            output = hl.get("output") if isinstance(hl.get("output"), dict) else {}
            for b in blocks:
                if b.get("type") != "tool-result":
                    continue
                cid = b.get("toolCallId") if isinstance(b.get("toolCallId"), str) else None
                res = b.get("result", b.get("output"))
                out = res if isinstance(res, str) else (_text(_blocks(b.get("experimental_content"))) or dumps(res))
                failed = bool(hl.get("isError")) or "rejected" in output or "error" in output
                emit(role="tool", kind=S.TOOL_RESULT, tool_name=b.get("toolName") or calls.get(cid or ""), tool_call_id=cid, tool_output=out, is_error=failed)
            return None
        # role "system": the system prompt is not emitted.
        return None
