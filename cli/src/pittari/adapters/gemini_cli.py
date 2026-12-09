"""Gemini CLI adapter: ~/.gemini/tmp/<project-hash>/chats/session-*.json(l)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint, flatten_content, iter_jsonl


def gemini_home() -> Path:
    return Path(os.environ.get("GEMINI_HOME", "~/.gemini")).expanduser()


class GeminiCli(Adapter):
    name = "gemini-cli"
    display_name = "Gemini CLI"

    def discover(self):
        root = gemini_home() / "tmp"
        if not root.exists():
            return
        for p in list(root.glob("*/chats/*.json")) + list(root.glob("*/chats/*.jsonl")):
            yield Source(key=f"{self.name}:{p}", path=p, fingerprint=file_fingerprint(p))

    def _load(self, path: Path) -> dict:
        if path.suffix == ".jsonl":
            data: dict = {"messages": []}
            for d in iter_jsonl(path):
                d.pop("__line__", None)
                if "messages" in d or ("sessionId" in d and "type" not in d):
                    data.update({k: v for k, v in d.items() if k != "messages"})
                    data["messages"].extend(d.get("messages") or [])
                else:
                    data["messages"].append(d)
            return data
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))

    def parse(self, path: Path) -> list[Parsed]:
        try:
            data = self._load(path)
        except (OSError, ValueError):
            return []
        if isinstance(data, list):
            data = {"messages": data}
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": data.get("sessionId") or path.stem,
            "started_at": S.parse_ts(data.get("startTime")),
            "title": data.get("summary"),
        }
        steps: list[dict] = []
        for m in data.get("messages") or []:
            if not isinstance(m, dict):
                continue
            ts = S.parse_ts(m.get("timestamp"))
            t = m.get("type") or m.get("role")
            base = dict(timestamp=ts, step_id=m.get("id"), raw=dumps(m))
            if t == "user":
                steps.append(S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=flatten_content(m.get("content")), prompt_source="human"))
                continue
            if t in ("gemini", "model", "assistant"):
                model = m.get("model")
                tok = m.get("tokens") or {}
                first = dict(
                    input_tokens=tok.get("input"),
                    output_tokens=tok.get("output"),
                    cache_read_tokens=tok.get("cached"),
                    reasoning_tokens=tok.get("thoughts"),
                )
                for th in m.get("thoughts") or []:
                    txt = th.get("description") if isinstance(th, dict) else str(th)
                    steps.append(S.new_step(**base, role="assistant", kind=S.REASONING, text=txt, model=model, **first))
                    first = {}
                text = flatten_content(m.get("content"))
                if text:
                    steps.append(S.new_step(**base, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=model, **first))
                    first = {}
                for tc in m.get("toolCalls") or []:
                    cid = tc.get("id")
                    tts = S.parse_ts(tc.get("timestamp")) or ts
                    steps.append(S.new_step(timestamp=tts, role="assistant", kind=S.TOOL_CALL, tool_name=tc.get("name"), tool_call_id=cid, tool_input=tc.get("args"), model=model, **first))
                    first = {}
                    if tc.get("result") is not None or tc.get("resultDisplay"):
                        out = dumps(tc.get("result")) or dumps(tc.get("resultDisplay"))
                        steps.append(S.new_step(timestamp=tts, role="tool", kind=S.TOOL_RESULT, tool_name=tc.get("name"), tool_call_id=cid, tool_output=out, is_error=tc.get("status") in ("error", "cancelled")))
        if data.get("lastUpdated"):
            meta["ended_at"] = S.parse_ts(data["lastUpdated"])
        return [Parsed(meta=meta, steps=steps)] if steps else []
