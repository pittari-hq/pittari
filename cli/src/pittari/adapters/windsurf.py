"""Windsurf / Codeium Cascade local session adapter."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint, flatten_content


def windsurf_dirs() -> list[Path]:
    if env := os.environ.get("WINDSURF_HOME"):
        return [Path(env).expanduser()]
    return [Path("~/.codeium/windsurf").expanduser(), Path("~/.windsurf").expanduser()]


class Windsurf(Adapter):
    name = "windsurf"
    display_name = "Windsurf"

    def discover(self):
        for root in windsurf_dirs():
            if not root.exists():
                continue
            for pat in ("cascade/*.json", "conversations/*.json", "sessions/*.json"):
                for p in root.glob(pat):
                    yield Source(key=f"{self.name}:{p}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return []
        if not isinstance(data, dict):
            return []
        meta = {
            "agent": self.name,
            "session_id": str(data.get("id") or data.get("cascadeId") or path.stem),
            "source_path": str(path),
            "title": data.get("title") or data.get("name"),
            "cwd": data.get("cwd") or data.get("workspacePath"),
            "model": data.get("model"),
        }
        steps: list[dict] = []
        for ev in data.get("steps") or data.get("messages") or []:
            if not isinstance(ev, dict):
                continue
            ts = S.parse_ts(ev.get("timestamp") or ev.get("createdAt"))
            role = ev.get("role") or ev.get("author") or "assistant"
            text = flatten_content(ev.get("text") or ev.get("content"))
            if role == "user" and text:
                steps.append(S.new_step(timestamp=ts, role="user", kind=S.USER_MESSAGE, text=text, prompt_source="human"))
            elif ev.get("toolName") or ev.get("tool_name"):
                tname = ev.get("toolName") or ev.get("tool_name")
                cid = ev.get("toolCallId") or ev.get("id")
                steps.append(S.new_step(timestamp=ts, role="assistant", kind=S.TOOL_CALL, tool_name=tname, tool_call_id=cid, tool_input=dumps(ev.get("input") or ev.get("args")), model=ev.get("model")))
                if "output" in ev or "result" in ev:
                    steps.append(S.new_step(timestamp=ts, role="tool", kind=S.TOOL_RESULT, tool_name=tname, tool_call_id=cid, tool_output=dumps(ev.get("output") or ev.get("result")), is_error=bool(ev.get("isError") or ev.get("error"))))
            elif text:
                steps.append(S.new_step(timestamp=ts, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=ev.get("model")))
        return [Parsed(meta=meta, steps=steps)] if steps else []
