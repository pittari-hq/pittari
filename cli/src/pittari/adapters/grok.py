"""Grok CLI / xAI coding agent adapter (~/.grok/sessions or XDG)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint, flatten_content, iter_jsonl


def grok_dirs() -> list[Path]:
    if env := os.environ.get("GROK_HOME"):
        return [Path(env).expanduser()]
    xdg = Path(os.environ.get("XDG_DATA_HOME", "~/.local/share")).expanduser()
    return [Path("~/.grok").expanduser(), xdg / "grok-cli", xdg / "grok"]


class GrokCli(Adapter):
    name = "grok"
    display_name = "Grok CLI"

    def discover(self):
        for root in grok_dirs():
            if not root.exists():
                continue
            for pat in ("sessions/*.jsonl", "sessions/*.json", "history/*.jsonl", "chats/*.json"):
                for p in root.glob(pat):
                    yield Source(key=f"{self.name}:{p}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        meta: dict = {"agent": self.name, "session_id": path.stem, "source_path": str(path)}
        records: list[dict] = []
        if path.suffix == ".jsonl":
            records = list(iter_jsonl(path))
        else:
            try:
                data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                return []
            if isinstance(data, dict):
                meta["session_id"] = str(data.get("id") or data.get("session_id") or path.stem)
                meta["title"] = data.get("title")
                meta["cwd"] = data.get("cwd") or data.get("workspace")
                meta["model"] = data.get("model")
                records = data.get("messages") or data.get("events") or []
            elif isinstance(data, list):
                records = data

        steps: list[dict] = []
        for d in records:
            if not isinstance(d, dict):
                continue
            raw = d.pop("__line__", None)
            if d.get("cwd") and not meta.get("cwd"):
                meta["cwd"] = d["cwd"]
            if d.get("session_id") and meta["session_id"] == path.stem:
                meta["session_id"] = str(d["session_id"])
            role = d.get("role") or "assistant"
            ts = S.parse_ts(d.get("timestamp") or d.get("created_at"))
            model = d.get("model") or meta.get("model") or "grok-code"
            text = flatten_content(d.get("content") or d.get("text"))
            if role == "user" and text:
                steps.append(S.new_step(timestamp=ts, role="user", kind=S.USER_MESSAGE, text=text, prompt_source="human", raw=raw))
            elif role == "tool":
                steps.append(
                    S.new_step(
                        timestamp=ts,
                        role="tool",
                        kind=S.TOOL_RESULT,
                        tool_name=d.get("name") or d.get("tool_name"),
                        tool_call_id=d.get("tool_call_id"),
                        tool_output=text or dumps(d.get("output")),
                        is_error=bool(d.get("is_error") or d.get("error")),
                        raw=raw,
                    )
                )
            elif role == "assistant":
                if d.get("reasoning_content"):
                    steps.append(S.new_step(timestamp=ts, role="assistant", kind=S.REASONING, text=str(d["reasoning_content"]), model=model))
                if text:
                    steps.append(S.new_step(timestamp=ts, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=model, raw=raw))
                for tc in d.get("tool_calls") or []:
                    fn = tc.get("function") or tc
                    steps.append(
                        S.new_step(
                            timestamp=ts,
                            role="assistant",
                            kind=S.TOOL_CALL,
                            tool_name=fn.get("name"),
                            tool_call_id=tc.get("id"),
                            tool_input=fn.get("arguments") or fn.get("input"),
                            model=model,
                        )
                    )
        return [Parsed(meta=meta, steps=steps)] if steps else []
