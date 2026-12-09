"""Cursor IDE composer/agent chat adapter (state.vscdb -> cursorDiskKV)."""

from __future__ import annotations

import json
import os
import platform
import sqlite3
from pathlib import Path

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps

_PREFIX_LO, _PREFIX_HI = "composerData:", "composerData;"


def cursor_user_dir() -> Path:
    if env := os.environ.get("CURSOR_USER_DIR"):
        return Path(env).expanduser()
    system = platform.system()
    if system == "Darwin":
        return Path("~/Library/Application Support/Cursor/User").expanduser()
    if system == "Windows":
        return Path(os.environ.get("APPDATA", "~")).expanduser() / "Cursor" / "User"
    return Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser() / "Cursor" / "User"


def cursor_db() -> Path:
    return cursor_user_dir() / "globalStorage" / "state.vscdb"


def connect_ro(db: Path) -> sqlite3.Connection:
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
        c.execute("select 1 from sqlite_master limit 1")
        return c
    except sqlite3.Error:
        return sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)


def _workspace_folders() -> dict[str, str]:
    out = {}
    root = cursor_user_dir() / "workspaceStorage"
    if root.exists():
        for wj in root.glob("*/workspace.json"):
            try:
                d = json.loads(wj.read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                continue
            uri = d.get("folder") or d.get("workspace")
            if isinstance(uri, str):
                out[wj.parent.name] = uri.removeprefix("file://")
    return out


def _ts(v):
    return S.parse_ts(v) if v not in (None, "", 0) else None


class Cursor(Adapter):
    name = "cursor"
    display_name = "Cursor"

    def discover(self):
        db = cursor_db()
        if not db.exists():
            return
        try:
            with connect_ro(db) as c:
                rows = list(
                    c.execute(
                        "select key, length(value), json_extract(value, '$.lastUpdatedAt') from cursorDiskKV "
                        "where key >= ? and key < ? and json_valid(value)",
                        (_PREFIX_LO, _PREFIX_HI),
                    )
                )
        except sqlite3.Error:
            return
        for key, size, updated in rows:
            cid = key[len(_PREFIX_LO) :]
            yield Source(key=f"{self.name}:{cid}", path=Path(f"{db}#{cid}"), fingerprint=f"{size}:{updated}")

    def parse(self, path: Path) -> list[Parsed]:
        db, cid = str(path).split("#", 1)
        with connect_ro(Path(db)) as c:
            row = c.execute("select value from cursorDiskKV where key = ?", (_PREFIX_LO + cid,)).fetchone()
            if not row:
                return []
            try:
                comp = json.loads(row[0])
            except ValueError:
                return []
            if not isinstance(comp, dict):
                return []
            headers = comp.get("fullConversationHeadersOnly") or []
            if headers:
                bubbles = []
                for h in headers:
                    r = c.execute("select value from cursorDiskKV where key = ?", (f"bubbleId:{cid}:{h.get('bubbleId')}",)).fetchone()
                    if r:
                        try:
                            b = json.loads(r[0])
                            if isinstance(b, dict):
                                bubbles.append(b)
                        except ValueError:
                            continue
            else:
                bubbles = [b for b in comp.get("conversation") or [] if isinstance(b, dict)]
            ws_id = None
            try:
                hr = c.execute("select workspaceId from composerHeaders where composerId = ?", (cid,)).fetchone()
                ws_id = hr[0] if hr else None
            except sqlite3.Error:
                pass

        sub = comp.get("subagentInfo") or {}
        cwd = ((comp.get("workspaceIdentifier") or {}).get("uri") or {}).get("fsPath")
        if not cwd and ws_id:
            cwd = _workspace_folders().get(ws_id)
        default_model = (comp.get("modelConfig") or {}).get("modelName")
        if default_model == "default":
            default_model = None
        created = _ts(comp.get("createdAt"))
        meta = {
            "agent": self.name,
            "session_id": cid,
            "source_path": str(path),
            "title": comp.get("name"),
            "cwd": cwd,
            "model": default_model,
            "started_at": created,
            "parent_session_id": sub.get("parentComposerId"),
        }
        prompt_source = "subagent" if sub.get("parentComposerId") else "human"
        steps: list[dict] = []
        last_ts = created
        for b in bubbles:
            ts = _ts(b.get("createdAt")) or last_ts
            last_ts = ts
            base = dict(timestamp=ts, step_id=b.get("bubbleId"), raw=dumps(b))
            text = b.get("text") or None
            if b.get("type") == 1:
                if text:
                    steps.append(S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=text, prompt_source=prompt_source))
                continue
            if b.get("type") != 2:
                continue
            model = (b.get("modelInfo") or {}).get("modelName") or default_model
            if model == "default":
                model = None
            tok = b.get("tokenCount") or {}
            usage = {k: v for k, v in {"input_tokens": tok.get("inputTokens"), "output_tokens": tok.get("outputTokens")}.items() if v}
            thinking = b.get("thinking")
            thinking = thinking.get("text") if isinstance(thinking, dict) else thinking
            if thinking:
                steps.append(S.new_step(**base, role="assistant", kind=S.REASONING, text=thinking, model=model, **usage))
                usage = {}
            if text:
                steps.append(S.new_step(**base, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=model, **usage))
                usage = {}
            t = b.get("toolFormerData")
            if isinstance(t, dict) and (t.get("name") or t.get("toolCallId")):
                cidt = t.get("toolCallId")
                args = t.get("rawArgs") if t.get("rawArgs") not in (None, "") else t.get("params")
                steps.append(S.new_step(**base, role="assistant", kind=S.TOOL_CALL, tool_name=t.get("name"), tool_call_id=cidt, tool_input=args, model=model, **usage))
                usage = {}
                status, decision = t.get("status"), t.get("userDecision")
                result = t.get("result")
                if result is not None or t.get("error") or status in ("completed", "error", "cancelled") or decision == "rejected":
                    out = dumps(result) if result is not None else dumps(t.get("error"))
                    if decision == "rejected":
                        out = "[rejected by user]" + (f"\n{out}" if out else "")
                    elif status == "cancelled" and not out:
                        out = "[cancelled]"
                    steps.append(
                        S.new_step(
                            timestamp=ts,
                            role="tool",
                            kind=S.TOOL_RESULT,
                            tool_name=t.get("name"),
                            tool_call_id=cidt,
                            tool_output=out,
                            is_error=status in ("error", "cancelled") or decision == "rejected" or bool(t.get("error")),
                        )
                    )
            if usage:
                steps.append(S.new_step(**base, role="assistant", kind=S.OTHER, model=model, **usage))
        return [Parsed(meta=meta, steps=steps)] if steps else []
