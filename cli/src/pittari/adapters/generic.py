"""Generic JSONL adapter for any custom coding agent."""

from __future__ import annotations

from pathlib import Path

from .. import schema as S
from .base import Adapter, Parsed, flatten_content, iter_jsonl

_KIND_FOR_ROLE = {"user": S.USER_MESSAGE, "assistant": S.ASSISTANT_MESSAGE, "tool": S.TOOL_RESULT, "system": S.SYSTEM}


class Generic(Adapter):
    name = "generic"
    display_name = "Generic JSONL"
    auto_discover = False

    def parse(self, path: Path, agent: str | None = None) -> list[Parsed]:
        sessions: dict[str, Parsed] = {}
        for d in iter_jsonl(path):
            raw = d.pop("__line__", None)
            sid = str(d.get("session_id") or path.stem)
            p = sessions.setdefault(
                sid,
                Parsed(
                    meta={"session_id": sid, "agent": agent or d.get("agent") or self.name, "source_path": str(path)},
                    steps=[],
                ),
            )
            if d.get("type") == "session":
                p.meta.update({k: v for k, v in d.items() if k != "type"})
                for k in ("started_at", "ended_at"):
                    if k in p.meta:
                        p.meta[k] = S.parse_ts(p.meta[k])
                continue
            step = S.new_step(**{k: v for k, v in d.items() if k in S.STEP_FIELDS and k not in ("seq", "turn_index")})
            if step["text"] is None and "content" in d:
                step["text"] = flatten_content(d["content"])
            step["role"] = step["role"] or "assistant"
            step["kind"] = step["kind"] or _KIND_FOR_ROLE.get(step["role"], S.OTHER)
            step["timestamp"] = S.parse_ts(step["timestamp"])
            step["raw"] = raw
            p.steps.append(step)
            for call in d.get("tool_calls") or []:
                fn = call.get("function") or {}
                p.steps.append(
                    S.new_step(
                        role="assistant",
                        kind=S.TOOL_CALL,
                        tool_name=fn.get("name"),
                        tool_call_id=call.get("id"),
                        tool_input=fn.get("arguments"),
                        timestamp=step["timestamp"],
                    )
                )
        return [p for p in sessions.values() if p.steps]
