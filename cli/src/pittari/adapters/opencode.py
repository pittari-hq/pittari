"""OpenCode adapter (the open-source terminal agent at github.com/anomalyco/opencode, formerly sst/opencode).

Three storage layouts exist, all under ``$XDG_DATA_HOME/opencode`` (default ``~/.local/share/opencode``).
Checked against the OpenCode source: v2.5.1 (``packages/core/src/session/sql.ts``,
``packages/core/src/session/history.ts``, ``packages/schema/src/session-message.ts``,
``packages/core/src/database/v1-migration.bun.ts``, ``packages/cli/src/database-path.ts``),
v1.2.27 (``packages/opencode/src/storage/json-migration.ts``, ``storage/db.ts``) and
v1.1.65 (``packages/opencode/src/storage/storage.ts``, ``session/index.ts``, ``session/message-v2.ts``).

* **JSON files** (up to v1.1): ``storage/session/<projectID>/<sessionID>.json``,
  ``storage/message/<sessionID>/<messageID>.json``, ``storage/part/<messageID>/<partID>.json``,
  ``storage/project/<projectID>.json``. v1.2 imports these into SQLite and leaves the files in place.
* **SQLite v1** (v1.2 - v1.x): ``opencode.db`` (``opencode-<channel>.db`` for other release channels)
  with tables ``session``, ``message`` and ``part``. ``message.data`` / ``part.data`` hold the same
  JSON as the files, minus the id columns.
* **SQLite v2** (v2.x): same database file, tables ``session_v2``, ``session_message`` (ordered by
  ``seq``, one row per user prompt / assistant step / system note) and ``session_part`` (the
  assistant content parts, ordered by ``ordinal``). v2 imports v1 sessions and keeps the v1 rows.

A session present in more than one layout is read once, from the newest layout.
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

ABORTED = "turn_aborted"  # matches schema.INTERRUPT_MARKERS


def opencode_data() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    return Path(os.environ.get("OPENCODE_DATA_DIR", f"{base}/opencode")).expanduser()


def _db_files(root: Path) -> list[Path]:
    """Database files, the main one first. ``OPENCODE_DB`` is the tool's own override."""
    out: list[Path] = []
    env = os.environ.get("OPENCODE_DB")
    if env and env != ":memory:":
        p = Path(env).expanduser()
        out.append(p if p.is_absolute() else root / p)
    out.append(root / "opencode.db")
    out += sorted(root.glob("opencode-*.db"))
    seen: set[str] = set()
    return [p for p in out if p.is_file() and not (str(p) in seen or seen.add(str(p)))]


def _connect(db: Path) -> sqlite3.Connection:
    """Read-only connection. Callers close it (``contextlib.closing``)."""
    return sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=5)


def _tables(c: sqlite3.Connection) -> set[str]:
    return {r[0] for r in c.execute("select name from sqlite_master where type = 'table'")}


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


def _read_json(p: Path) -> dict | None:
    try:
        d = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _counts(c: sqlite3.Connection, table: str) -> dict[str, int]:
    try:
        return dict(c.execute(f"select session_id, count(*) from {table} group by session_id"))
    except sqlite3.Error:
        return {}


def _usage(tokens: Any) -> dict:
    if not isinstance(tokens, dict):
        return {}
    cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
    return dict(
        input_tokens=tokens.get("input"),
        output_tokens=tokens.get("output"),
        reasoning_tokens=tokens.get("reasoning"),
        cache_read_tokens=cache.get("read"),
        cache_write_tokens=cache.get("write"),
    )


def _error_step(err: Any, ts: Any, mid: str | None) -> dict | None:
    """A system step for a failed or aborted assistant message (v1 and v2 error shapes)."""
    if not isinstance(err, dict):
        return None
    name = err.get("name") or err.get("type") or "error"
    data = err.get("data") if isinstance(err.get("data"), dict) else {}
    message = data.get("message") or err.get("message")
    if "abort" in str(name).lower():
        return S.new_step(timestamp=ts, role="system", kind=S.SYSTEM, text=ABORTED, parent_id=mid)
    text = f"{name}: {message}" if message else str(name)
    return S.new_step(timestamp=ts, role="system", kind=S.SYSTEM, text=text, is_error=True, parent_id=mid)


def _content_text(items: Any) -> str | None:
    """Text of a v2 tool result (a list of text / file content items)."""
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        if isinstance(it.get("text"), str):
            out.append(it["text"])
        elif it.get("type") == "file":
            out.append(f"[file: {it.get('name') or it.get('mime') or 'attachment'}]")
    return "\n".join(out) or None


class OpenCode(Adapter):
    name = "opencode"
    display_name = "OpenCode"

    # ---- discovery ---------------------------------------------------------

    def discover(self):
        root = opencode_data()
        seen: set[str] = set()
        for db in _db_files(root):
            try:
                with closing(_connect(db)) as c:
                    tables = _tables(c)
                    found: list[tuple[str, str]] = []
                    if "session_v2" in tables:
                        msgs, parts = _counts(c, "session_message"), _counts(c, "session_part")
                        for sid, updated in c.execute("select id, time_updated from session_v2"):
                            found.append((sid, f"v2:{updated}:{msgs.get(sid, 0)}:{parts.get(sid, 0)}"))
                    if "session" in tables:  # v1 rows; v2 keeps them after importing
                        msgs, parts = _counts(c, "message"), _counts(c, "part")
                        for sid, updated in c.execute("select id, time_updated from session"):
                            found.append((sid, f"v1:{updated}:{msgs.get(sid, 0)}:{parts.get(sid, 0)}"))
            except sqlite3.Error:
                continue
            for sid, fp in found:
                if not isinstance(sid, str) or sid in seen:
                    continue
                seen.add(sid)
                yield Source(key=f"{self.name}:{sid}", path=Path(f"{db}#{sid}"), fingerprint=fp)

        storage = root / "storage"
        if (storage / "session").is_dir():
            for p in sorted(storage.glob("session/*/*.json")):
                sid = p.stem
                if sid in seen:  # already imported into SQLite
                    continue
                seen.add(sid)
                mdir = storage / "message" / sid
                last = max(mdir.glob("*.json"), default=None, key=lambda x: x.name) if mdir.is_dir() else None
                extra = [storage / "part" / last.stem] if last else []
                yield Source(key=f"{self.name}:{sid}", path=p, fingerprint=file_fingerprint(p, mdir, *extra))

    # ---- loading -----------------------------------------------------------

    def parse(self, path: Path) -> list[Parsed]:
        s = str(path)
        head, sep, sid = s.rpartition("#")
        if sep and head.endswith(".db"):
            try:
                with closing(_connect(Path(head))) as c:
                    tables = _tables(c)
                    out: list[Parsed] = []
                    if "session_v2" in tables and c.execute("select 1 from session_v2 where id = ?", (sid,)).fetchone():
                        out = self._parse_v2(c, tables, sid, s)
                    if not out and "session" in tables:  # v1 only, or a v2 row whose history was not imported
                        out = self._parse_v1_db(c, tables, sid, s)
                    return out
            except sqlite3.Error:
                return []
        return self._parse_v1_files(path)

    @staticmethod
    def _worktree(c: sqlite3.Connection, tables: set[str], project_id: Any) -> str | None:
        if "project" not in tables or not project_id:
            return None
        try:
            row = c.execute("select worktree from project where id = ?", (project_id,)).fetchone()
        except sqlite3.Error:
            return None
        return row[0] if row and isinstance(row[0], str) and row[0] not in ("", "/") else None

    def _parse_v1_db(self, c: sqlite3.Connection, tables: set[str], sid: str, source: str) -> list[Parsed]:
        rows = _rows(c, "select * from session where id = ?", (sid,))
        if not rows or not {"message", "part"} <= tables:
            return []
        row = rows[0]
        session = {
            "id": sid,
            "title": row.get("title"),
            "directory": row.get("directory"),
            "version": row.get("version"),
            "parentID": row.get("parent_id"),
            "projectID": row.get("project_id"),
            "time": {"created": row.get("time_created")},
        }
        parts: dict[str, list[dict]] = {}
        for r in _rows(c, "select id, message_id, time_created, data from part where session_id = ? order by id", (sid,)):
            parts.setdefault(r["message_id"], []).append({**_obj(r["data"]), "id": r["id"], "_created": r["time_created"]})
        messages = []
        for r in _rows(c, "select id, time_created, data from message where session_id = ?", (sid,)):
            messages.append({**_obj(r["data"]), "id": r["id"], "_created": r["time_created"], "parts": parts.get(r["id"], [])})
        return self._build_v1(session, messages, source, self._worktree(c, tables, row.get("project_id")))

    def _parse_v1_files(self, path: Path) -> list[Parsed]:
        session = _read_json(path)
        if session is None:
            return []
        sid = path.stem  # ids come from the file names, as in OpenCode's own importer
        storage = path.parents[2]
        messages = []
        mdir = storage / "message" / sid
        if mdir.is_dir():
            for mp in sorted(mdir.glob("*.json")):
                m = _read_json(mp)
                if m is None:
                    continue
                m["id"] = mp.stem
                pdir = storage / "part" / mp.stem
                m["parts"] = []
                if pdir.is_dir():
                    for pp in sorted(pdir.glob("*.json")):
                        if (part := _read_json(pp)) is not None:
                            part["id"] = pp.stem
                            m["parts"].append(part)
                messages.append(m)
        project = _read_json(storage / "project" / f"{path.parent.name}.json") or {}
        worktree = project.get("worktree")
        session = {**session, "id": sid, "projectID": session.get("projectID") or path.parent.name}
        return self._build_v1(session, messages, str(path), worktree if isinstance(worktree, str) and worktree not in ("", "/") else None)

    # ---- v1 (JSON files and the session / message / part tables) -------------

    def _build_v1(self, session: dict, messages: list[dict], source: str, worktree: str | None) -> list[Parsed]:
        def created(m: dict) -> Any:
            t = m.get("time") if isinstance(m.get("time"), dict) else {}
            return t.get("created") or m.get("_created") or 0

        messages.sort(key=lambda m: (created(m), str(m.get("id", ""))))
        parent = session.get("parentID")
        human = "subagent" if parent else "human"
        cwd = session.get("directory") or None
        steps: list[dict] = []
        for m in messages:
            role = m.get("role")
            mid = m.get("id")
            ts = S.parse_ts(created(m) or None)
            selected = m.get("model") if isinstance(m.get("model"), dict) else {}
            model = m.get("modelID") or selected.get("modelID")
            if role == "assistant" and not cwd and isinstance(m.get("path"), dict):
                cwd = m["path"].get("cwd") or None
            usage = _usage(m.get("tokens")) if role == "assistant" else {}
            first = len(steps)
            for p in sorted(m.get("parts") or [], key=lambda x: str(x.get("id", ""))):
                pt = p.get("type")
                ptime = p.get("time") if isinstance(p.get("time"), dict) else {}
                pts = S.parse_ts(ptime.get("start") or p.get("_created")) or ts
                raw = dumps({k: v for k, v in p.items() if k != "_created"})
                base = dict(timestamp=pts, step_id=p.get("id"), parent_id=mid, raw=raw)
                if pt == "text":
                    text = p.get("text")
                    if not isinstance(text, str) or not text.strip() or p.get("ignored"):
                        continue
                    if p.get("synthetic"):
                        steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=text))
                    elif role == "user":
                        steps.append(S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=text, prompt_source=human))
                    else:
                        steps.append(S.new_step(**base, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=model))
                elif pt == "reasoning":
                    if isinstance(p.get("text"), str) and p["text"].strip():
                        steps.append(S.new_step(**base, role="assistant", kind=S.REASONING, text=p["text"], model=model))
                elif pt == "tool":
                    st = p.get("state") if isinstance(p.get("state"), dict) else {}
                    stime = st.get("time") if isinstance(st.get("time"), dict) else {}
                    call_ts = S.parse_ts(stime.get("start")) or pts
                    steps.append(
                        S.new_step(
                            **{**base, "timestamp": call_ts},
                            role="assistant",
                            kind=S.TOOL_CALL,
                            tool_name=p.get("tool"),
                            tool_call_id=p.get("callID"),
                            tool_input=dumps(st.get("input")),
                            model=model,
                        )
                    )
                    status = st.get("status")
                    if status in ("completed", "error"):
                        steps.append(
                            S.new_step(
                                timestamp=S.parse_ts(stime.get("end")) or call_ts,
                                role="tool",
                                kind=S.TOOL_RESULT,
                                tool_name=p.get("tool"),
                                tool_call_id=p.get("callID"),
                                tool_output=dumps(st.get("output") if status == "completed" else st.get("error")),
                                is_error=status == "error",
                                parent_id=mid,
                            )
                        )
                # step-start / step-finish / snapshot / patch / file / agent / retry / compaction /
                # subtask parts carry no conversation text and are skipped.
            if role == "assistant":
                if err := _error_step(m.get("error"), ts, mid):
                    steps.append(err)
                if len(steps) > first:  # per-message token counts go on its first step
                    steps[first].update({k: v for k, v in usage.items() if v is not None})

        stime = session.get("time") if isinstance(session.get("time"), dict) else {}
        meta = {
            "agent": self.name,
            "session_id": session.get("id"),
            "source_path": source,
            "title": session.get("title") or None,
            "cwd": cwd or worktree,
            "agent_version": session.get("version") or None,
            "started_at": S.parse_ts(stime.get("created")),
            "parent_session_id": parent or None,
            "extra": dumps({"storage": "v1", "project_id": session.get("projectID")}),
        }
        return [Parsed(meta=meta, steps=steps)] if steps else []

    # ---- v2 (session_v2 / session_message / session_part) --------------------

    def _parse_v2(self, c: sqlite3.Connection, tables: set[str], sid: str, source: str) -> list[Parsed]:
        row = _rows(c, "select * from session_v2 where id = ?", (sid,))[0]
        if "session_message" not in tables:
            return []
        parts: dict[str, list[dict]] = {}
        if "session_part" in tables:
            sql = "select message_id, type, call_id, time_created, data from session_part where session_id = ? order by message_id, ordinal"
            for r in _rows(c, sql, (sid,)):
                part = {**_obj(r["data"]), "type": r["type"], "_created": r["time_created"]}
                if r["call_id"] and not part.get("id"):
                    part["id"] = r["call_id"]
                parts.setdefault(r["message_id"], []).append(part)
        human = "subagent" if row.get("parent_id") else "human"
        session_model = _obj(row.get("model")).get("id")
        steps: list[dict] = []
        for r in _rows(c, "select id, type, time_created, data from session_message where session_id = ? order by seq", (sid,)):
            d, mid, mtype = _obj(r["data"]), r["id"], r["type"]
            mtime = d.get("time") if isinstance(d.get("time"), dict) else {}
            ts = S.parse_ts(mtime.get("created") or r["time_created"])
            base = dict(timestamp=ts, step_id=mid, raw=dumps({**d, "type": mtype}))
            text = d.get("text") if isinstance(d.get("text"), str) else None
            if mtype == "user":
                if text and text.strip():
                    steps.append(S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=text, prompt_source=human))
            elif mtype in ("synthetic", "system", "skill"):
                if text and text.strip():
                    steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=text))
            elif mtype == "shell":  # a command the user ran directly with "!"
                out = d.get("output") if isinstance(d.get("output"), dict) else {}
                steps.append(
                    S.new_step(
                        **base,
                        role="user",
                        kind=S.USER_COMMAND,
                        text=f"!{d.get('command') or ''}",
                        tool_output=out.get("output"),
                        is_error=d.get("exit") not in (0, None),
                        prompt_source=human,
                    )
                )
            elif mtype == "compaction":
                if isinstance(d.get("summary"), str) and d["summary"].strip():
                    steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=d["summary"]))
            elif mtype == "idle":
                if d.get("outcome") == "interrupted":
                    steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=ABORTED))
                elif d.get("outcome") == "failed" and (err := _error_step(d.get("error"), ts, mid)):
                    steps.append(err)
            elif mtype == "assistant":
                model = _obj(d.get("model")).get("id") or session_model
                first = len(steps)
                # stored parts come first, then any content still inline in the message row
                inline = d.get("content") if isinstance(d.get("content"), list) else []
                for p in parts.get(mid, []) + [p for p in inline if isinstance(p, dict)]:
                    self._v2_part(p, ts, mid, model, steps)
                if err := _error_step(d.get("error"), ts, mid):
                    steps.append(err)
                if len(steps) > first:
                    steps[first].update({k: v for k, v in _usage(d.get("tokens")).items() if v is not None})
                    steps[first]["raw"] = dumps({k: v for k, v in d.items() if k != "content"} | {"type": mtype})
            # agent-switched / model-switched / location-switched rows are bookkeeping and skipped.

        cwd = row.get("directory") or self._worktree(c, tables, row.get("project_id"))
        meta = {
            "agent": self.name,
            "session_id": sid,
            "source_path": source,
            "title": row.get("title") or None,
            "cwd": cwd or None,
            "model": session_model,
            "agent_version": row.get("version") or None,
            "started_at": S.parse_ts(row.get("time_created")),
            "parent_session_id": row.get("parent_id") or None,
            "extra": dumps({"storage": "v2", "project_id": row.get("project_id"), "agent": row.get("agent")}),
        }
        return [Parsed(meta=meta, steps=steps)] if steps else []

    @staticmethod
    def _v2_part(p: dict, ts: Any, mid: str, model: str | None, steps: list[dict]) -> None:
        pt = p.get("type")
        ptime = p.get("time") if isinstance(p.get("time"), dict) else {}
        pts = S.parse_ts(ptime.get("created") or p.get("_created")) or ts
        base = dict(timestamp=pts, parent_id=mid, model=model)
        if pt == "text":
            if isinstance(p.get("text"), str) and p["text"].strip():
                steps.append(S.new_step(**base, role="assistant", kind=S.ASSISTANT_MESSAGE, text=p["text"]))
        elif pt == "reasoning":
            if isinstance(p.get("text"), str) and p["text"].strip():
                steps.append(S.new_step(**base, role="assistant", kind=S.REASONING, text=p["text"]))
        elif pt == "tool":
            st = p.get("state") if isinstance(p.get("state"), dict) else {}
            status = st.get("status")
            steps.append(
                S.new_step(
                    **base,
                    role="assistant",
                    kind=S.TOOL_CALL,
                    tool_name=p.get("name"),
                    tool_call_id=p.get("id"),
                    tool_input=dumps(st.get("input")),
                )
            )
            if status in ("completed", "error"):
                out = _content_text(st.get("content"))
                if status == "error":
                    err = st.get("error") if isinstance(st.get("error"), dict) else {}
                    out = "\n".join(x for x in (err.get("message"), out) if x) or dumps(st.get("error"))
                steps.append(
                    S.new_step(
                        timestamp=S.parse_ts(ptime.get("completed")) or pts,
                        role="tool",
                        kind=S.TOOL_RESULT,
                        tool_name=p.get("name"),
                        tool_call_id=p.get("id"),
                        tool_output=out,
                        is_error=status == "error",
                        parent_id=mid,
                    )
                )
