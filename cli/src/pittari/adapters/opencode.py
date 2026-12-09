"""OpenCode adapter: JSON storage and SQLite database."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint


def opencode_data() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    return Path(os.environ.get("OPENCODE_DATA_DIR", f"{base}/opencode")).expanduser()


def _read_json(p: Path) -> dict | None:
    try:
        d = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _connect(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)


def _rows(c: sqlite3.Connection, sql: str, args=()) -> list[dict]:
    cur = c.execute(sql, args)
    cols = [x[0] for x in cur.description]
    out = []
    for r in cur:
        d = dict(zip(cols, r))
        if isinstance(d.get("data"), (str, bytes)):
            try:
                d = {**d, **json.loads(d.pop("data"))}
            except ValueError:
                pass
        out.append(d)
    return out


class OpenCode(Adapter):
    name = "opencode"
    display_name = "OpenCode"

    def discover(self):
        root = opencode_data()
        storage = root / "storage"
        if (storage / "session").exists():
            for p in storage.glob("session/*/*.json"):
                sid = p.stem
                mdir = storage / "message" / sid
                yield Source(key=f"{self.name}:{sid}", path=p, fingerprint=file_fingerprint(p, mdir))
        db = root / "opencode.db"
        if db.exists():
            fp = file_fingerprint(db, Path(f"{db}-wal"))
            try:
                with _connect(db) as c:
                    for (sid,) in c.execute("select id from session"):
                        yield Source(key=f"{self.name}:db:{sid}", path=Path(f"{db}#{sid}"), fingerprint=fp)
            except sqlite3.Error:
                pass

    def parse(self, path: Path) -> list[Parsed]:
        s = str(path)
        if "#" in s and s.split("#")[0].endswith(".db"):
            db, sid = s.split("#", 1)
            try:
                with _connect(Path(db)) as c:
                    session = (_rows(c, "select * from session where id = ?", (sid,)) or [{}])[0]
                    messages = _rows(c, "select * from message where session_id = ?", (sid,))
                    for m in messages:
                        m["parts"] = _rows(c, "select * from part where message_id = ?", (m.get("id"),))
            except sqlite3.Error:
                return []
        else:
            session = _read_json(path) or {}
            sid = session.get("id") or path.stem
            storage = path.parents[2]
            messages = []
            mdir = storage / "message" / sid
            if mdir.exists():
                for mp in sorted(mdir.glob("*.json")):
                    m = _read_json(mp)
                    if not m:
                        continue
                    pdir = storage / "part" / m.get("id", mp.stem)
                    m["parts"] = [x for x in (_read_json(pp) for pp in sorted(pdir.glob("*.json"))) if x] if pdir.exists() else []
                    messages.append(m)

        t = session.get("time") or {}
        meta = {
            "agent": self.name,
            "session_id": sid,
            "source_path": s,
            "title": session.get("title"),
            "cwd": session.get("directory"),
            "agent_version": session.get("version"),
            "started_at": S.parse_ts(t.get("created")),
        }
        messages.sort(key=lambda m: ((m.get("time") or {}).get("created") or 0, m.get("id", "")))
        steps: list[dict] = []
        for m in messages:
            role = m.get("role")
            ts = S.parse_ts((m.get("time") or {}).get("created"))
            model = m.get("modelID")
            for p in sorted(m.get("parts") or [], key=lambda x: x.get("id", "")):
                pt = p.get("type")
                pts = S.parse_ts((p.get("time") or {}).get("start")) or ts
                base = dict(timestamp=pts, step_id=p.get("id"), parent_id=m.get("id"), raw=dumps(p))
                if pt == "text":
                    if p.get("synthetic"):
                        steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=p.get("text")))
                    elif role == "user":
                        steps.append(S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=p.get("text"), prompt_source="human"))
                    else:
                        steps.append(S.new_step(**base, role="assistant", kind=S.ASSISTANT_MESSAGE, text=p.get("text"), model=model))
                elif pt == "reasoning":
                    steps.append(S.new_step(**base, role="assistant", kind=S.REASONING, text=p.get("text"), model=model))
                elif pt == "tool":
                    st = p.get("state") or {}
                    steps.append(S.new_step(**base, role="assistant", kind=S.TOOL_CALL, tool_name=p.get("tool"), tool_call_id=p.get("callID"), tool_input=st.get("input"), model=model))
                    if st.get("status") in ("completed", "error"):
                        steps.append(
                            S.new_step(
                                timestamp=S.parse_ts((st.get("time") or {}).get("end")) or pts,
                                role="tool",
                                kind=S.TOOL_RESULT,
                                tool_name=p.get("tool"),
                                tool_call_id=p.get("callID"),
                                tool_output=st.get("output") if st.get("status") == "completed" else st.get("error"),
                                is_error=st.get("status") == "error",
                            )
                        )
        return [Parsed(meta=meta, steps=steps)] if steps else []
