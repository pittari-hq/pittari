"""Crush adapter (the terminal coding agent at github.com/charmbracelet/crush).

On-disk format, checked against the Crush source on ``main`` at e833ada (2026-12-10):
``internal/db/migrations/*.sql``, ``internal/db/models.go``, ``internal/db/sql/messages.sql``,
``internal/db/connect.go``, ``internal/message/message.go`` and ``content.go``,
``internal/session/session.go``, ``internal/projects/projects.go``, ``internal/config/load.go``.

* Each project keeps a SQLite database at ``<data dir>/crush.db``. The data dir is ``.crush`` in the
  project (or the closest ``.crush`` above it), or ``options.data_directory`` from the config.
* Crush keeps a list of projects in ``projects.json`` in its global data dir
  (``$CRUSH_GLOBAL_DATA``, else ``$XDG_DATA_HOME/crush``, else ``~/.local/share/crush``, and
  ``%LOCALAPPDATA%\\crush`` on Windows): ``{"projects": [{"path", "data_dir", "last_accessed"}]}``.
  Discovery reads only that list (and the global workspace's own ``.crush``), never the disk.
  Versions before the list existed are not found.
* Table ``sessions`` (``parent_session_id`` for subagent sessions, ``title``, token and cost totals,
  ``created_at`` in Unix seconds) and ``messages`` (``role`` user / assistant / tool / system,
  ``parts`` JSON, ``model``, ``provider``, ``is_summary_message``, ``created_at`` in seconds).
  ``parts`` is a list of ``{"type", "data"}``: ``text``, ``reasoning``, ``image_url``, ``binary``,
  ``tool_call`` (``input`` is JSON text), ``tool_result``, ``finish``, ``shell_command`` (``!cmd``)
  and ``sub_agent_report``.
* Subagent sessions have ``parent_session_id`` set (id = the tool call id, or
  ``<message id>$$<tool call id>``). ``title-<id>`` sessions only generate a title and are skipped.
* Crush stores token counts per session, not per message; they are kept in ``extra``.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps

ABORTED = "turn_aborted"  # matches schema.INTERRUPT_MARKERS


def crush_global_data() -> Path:
    """``CRUSH_DATA_DIR`` is Pittari's override, ``CRUSH_GLOBAL_DATA`` the tool's own."""
    if env := os.environ.get("CRUSH_DATA_DIR") or os.environ.get("CRUSH_GLOBAL_DATA"):
        return Path(env).expanduser()
    if xdg := os.environ.get("XDG_DATA_HOME"):
        return Path(xdg).expanduser() / "crush"
    if os.name == "nt" or sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA") or str(Path(os.environ.get("USERPROFILE") or "~") / "AppData" / "Local")
        return Path(local).expanduser() / "crush"
    return Path("~/.local/share/crush").expanduser()


def _read_json(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None


def _databases() -> dict[Path, str | None]:
    """crush.db path -> the project folder it belongs to (None when unknown)."""
    root = crush_global_data()
    data = _read_json(root / "projects.json")
    by_dir: dict[str, list[str]] = {}
    for p in data.get("projects") or [] if isinstance(data, dict) else []:
        if isinstance(p, dict) and isinstance(p.get("data_dir"), str) and p["data_dir"]:
            path = p.get("path") if isinstance(p.get("path"), str) else ""
            by_dir.setdefault(p["data_dir"], []).append(path)
    out: dict[Path, str | None] = {}
    for data_dir, paths in by_dir.items():
        d = Path(data_dir).expanduser()
        parent = str(d.parent)
        # A data dir can serve several working dirs (subfolders use the closest .crush above them).
        if parent in paths:
            cwd = parent
        elif len(set(paths)) == 1 and paths[0]:
            cwd = paths[0]
        else:
            cwd = parent if d.name == ".crush" else (paths[0] or None)
        out.setdefault(d / "crush.db", cwd)
    out.setdefault(root / ".crush" / "crush.db", None)  # the server's global workspace
    return {db: cwd for db, cwd in out.items() if db.is_file()}


def _connect(db: Path) -> sqlite3.Connection:
    """Read-only connection. Callers close it (``contextlib.closing``)."""
    return sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=5)


def _tables(c: sqlite3.Connection) -> set[str]:
    return {r[0] for r in c.execute("select name from sqlite_master where type = 'table'")}


def _rows(c: sqlite3.Connection, sql: str, args: tuple = ()) -> list[dict]:
    cur = c.execute(sql, args)
    cols = [x[0] for x in cur.description]
    return [dict(zip(cols, r)) for r in cur]


def _parts(v: Any) -> list[tuple[str, dict]]:
    if isinstance(v, (bytes, bytearray)):
        v = v.decode("utf-8", errors="replace")
    try:
        items = json.loads(v) if isinstance(v, str) else v
    except ValueError:
        return []
    out = []
    for it in items if isinstance(items, list) else []:
        if isinstance(it, dict) and isinstance(it.get("type"), str):
            data = it.get("data")
            out.append((it["type"], data if isinstance(data, dict) else {}))
    return out


def _input(v: Any) -> str | None:
    if isinstance(v, str):
        try:
            return dumps(json.loads(v)) if v.strip() else None
        except ValueError:
            return v
    return dumps(v)


def _slim(t: str, d: dict) -> str | None:
    if t == "binary":
        d = {k: v for k, v in d.items() if k != "Data"}
    elif t == "reasoning":
        d = {k: v for k, v in d.items() if k not in ("signature", "thought_signature", "responses_data")}
    return dumps({"type": t, "data": d})


def _ms(v: Any) -> Any:
    return v if isinstance(v, (int, float)) and v > 0 else None


class Crush(Adapter):
    name = "crush"
    display_name = "Crush"

    # ---- discovery ---------------------------------------------------------

    def discover(self) -> Iterable[Source]:
        seen: set[str] = set()
        for db in _databases():
            found: list[tuple[str, str]] = []
            try:
                with closing(_connect(db)) as c:
                    if not {"sessions", "messages"} <= _tables(c):
                        continue
                    stats = {
                        sid: (n, last)
                        for sid, n, last in c.execute("select session_id, count(*), max(updated_at) from messages group by session_id")
                    }
                    for sid, updated in c.execute("select id, updated_at from sessions"):
                        if not isinstance(sid, str) or sid.startswith("title-") or sid not in stats:
                            continue
                        n, last = stats[sid]
                        found.append((sid, f"{updated}:{n}:{last}"))
            except sqlite3.Error:
                continue
            for sid, fp in found:
                if sid in seen:
                    continue
                seen.add(sid)
                yield Source(key=f"{self.name}:{sid}", path=Path(f"{db}#{sid}"), fingerprint=fp)

    # ---- parsing -----------------------------------------------------------

    def parse(self, path: Path) -> list[Parsed]:
        head, sep, sid = str(path).rpartition("#")
        if not sep or not sid:
            return []
        db = Path(head)
        try:
            with closing(_connect(db)) as c:
                srow = _rows(c, "select * from sessions where id = ?", (sid,))
                if not srow:
                    return []
                msgs = _rows(c, "select rowid as _rowid, * from messages where session_id = ? order by created_at, _rowid", (sid,))
        except sqlite3.Error:
            return []
        s = srow[0]
        cwd = _databases().get(db) if db.is_file() else None
        parent = s.get("parent_session_id") or None
        steps: list[dict] = []
        models: list[str] = []
        for m in msgs:
            self._message(m, steps, models, subagent=bool(parent))
        if not steps:
            return []
        extra = {
            "prompt_tokens": s.get("prompt_tokens") or None,
            "completion_tokens": s.get("completion_tokens") or None,
            "cost": s.get("cost") or None,
            "channel": s.get("channel"),
            "database": str(db),
        }
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": sid,
            "started_at": S.parse_ts(s.get("created_at")),
            "title": s.get("title") or None,
            "cwd": cwd,
            "model": models[-1] if models else None,
            "parent_session_id": parent,
            "extra": dumps({k: v for k, v in extra.items() if v is not None}),
        }
        return [Parsed(meta=meta, steps=steps)]

    def _message(self, m: dict, steps: list[dict], models: list[str], subagent: bool) -> None:
        role = m.get("role")
        mid = m.get("id")
        ts = S.parse_ts(m.get("created_at"))
        model = (m.get("model") or m.get("model_name") or None) if role == "assistant" else None
        if isinstance(model, str) and model and (not models or models[-1] != model):
            models.append(model)
        summary = bool(m.get("is_summary_message"))
        human = "subagent" if subagent else "human"

        for ptype, d in _parts(m.get("parts")):
            raw = _slim(ptype, d)
            base = dict(timestamp=ts, parent_id=mid, raw=raw)
            if ptype == "text":
                text = d.get("text")
                if role == "user" and isinstance(d.get("context"), str) and d["context"].strip():
                    steps.append(S.new_step(**{**base, "raw": None}, role="system", kind=S.SYSTEM, text=d["context"]))
                if not isinstance(text, str) or not text.strip():
                    continue
                if role == "user":
                    if d.get("hidden"):
                        steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=text, step_id=mid))
                    else:
                        kind = S.USER_COMMAND if text.lstrip().startswith("/") else S.USER_MESSAGE
                        steps.append(S.new_step(**base, role="user", kind=kind, text=text, step_id=mid, prompt_source=human))
                elif role == "assistant" and not summary:
                    steps.append(S.new_step(**base, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, step_id=mid, model=model))
                else:  # a compaction summary, or a system note
                    steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=text, step_id=mid))
            elif ptype == "reasoning":
                text = d.get("thinking")
                if isinstance(text, str) and text.strip():
                    steps.append(S.new_step(**{**base, "timestamp": S.parse_ts(_ms(d.get("started_at"))) or ts}, role="assistant", kind=S.REASONING, text=text, model=model))
            elif ptype in ("image_url", "binary"):
                label = d.get("MIMEType") or d.get("mime_type") or "image"
                if role == "user":
                    steps.append(S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=f"[{label}]", prompt_source=human))
            elif ptype == "tool_call":
                steps.append(
                    S.new_step(
                        **{**base, "timestamp": S.parse_ts(_ms(d.get("started_at_ms"))) or ts},
                        role="assistant",
                        kind=S.TOOL_CALL,
                        tool_name=d.get("name"),
                        tool_call_id=d.get("id"),
                        tool_input=_input(d.get("input")),
                        model=model,
                    )
                )
            elif ptype == "tool_result":
                out = d.get("content") if isinstance(d.get("content"), str) and d["content"] else None
                if out is None and d.get("mime_type"):
                    out = f"[{d['mime_type']}]"
                failed = bool(d.get("is_error")) or d.get("outcome") in ("denied", "cancelled", "interrupted")
                steps.append(
                    S.new_step(
                        **{**base, "timestamp": S.parse_ts(_ms(d.get("finished_at_ms"))) or ts},
                        role="tool",
                        kind=S.TOOL_RESULT,
                        tool_name=d.get("name"),
                        tool_call_id=d.get("tool_call_id"),
                        tool_output=out,
                        is_error=failed,
                    )
                )
            elif ptype == "finish":
                reason = d.get("reason")
                fts = S.parse_ts(d.get("time")) or ts
                if reason == "canceled":
                    steps.append(S.new_step(**{**base, "timestamp": fts}, role="system", kind=S.SYSTEM, text=ABORTED))
                elif reason in ("error", "content_filter"):
                    text = ": ".join(x for x in (d.get("message"), d.get("details")) if isinstance(x, str) and x) or str(reason)
                    steps.append(S.new_step(**{**base, "timestamp": fts}, role="system", kind=S.SYSTEM, text=text, is_error=True))
            elif ptype == "shell_command":
                cmd = d.get("command")
                if isinstance(cmd, str) and cmd.strip():
                    steps.append(S.new_step(**base, role="user", kind=S.USER_COMMAND, text=f"!{cmd}", step_id=mid, prompt_source=human))
                    code = d.get("exit_code")
                    out = d.get("output") if isinstance(d.get("output"), str) else ""
                    steps.append(S.new_step(timestamp=ts, parent_id=mid, role="system", kind=S.SYSTEM, text=out or f"exit code {code}", is_error=isinstance(code, int) and code != 0))
            elif ptype == "sub_agent_report":
                if isinstance(d.get("output"), str) and d["output"].strip():
                    steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=d["output"], is_error=bool(d.get("failed"))))
