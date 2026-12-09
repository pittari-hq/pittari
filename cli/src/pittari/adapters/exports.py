"""Import adapters for ChatGPT (conversations.json) and Claude.ai / Desktop exports."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .. import schema as S
from .base import Adapter, Parsed, Source, file_fingerprint, flatten_content


class ChatGPTExport(Adapter):
    name = "chatgpt"
    display_name = "ChatGPT Export"
    auto_discover = True

    def discover(self):
        if env := os.environ.get("CHATGPT_EXPORT_PATH"):
            p = Path(env).expanduser()
            if p.is_file():
                yield Source(key=f"{self.name}:{p}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return []
        convs = data if isinstance(data, list) else [data]
        parsed: list[Parsed] = []
        for conv in convs:
            if not isinstance(conv, dict):
                continue
            mapping = conv.get("mapping")
            if not isinstance(mapping, dict):
                continue
            # Walk linear thread from current_node back to root, then reverse
            node_id = conv.get("current_node")
            chain = []
            seen = set()
            while node_id and node_id in mapping and node_id not in seen:
                seen.add(node_id)
                node = mapping[node_id]
                chain.append(node)
                node_id = node.get("parent")
            chain.reverse()

            steps: list[dict] = []
            for node in chain:
                msg = node.get("message")
                if not isinstance(msg, dict):
                    continue
                role = (msg.get("author") or {}).get("role")
                content = msg.get("content") or {}
                parts = content.get("parts") if isinstance(content, dict) else content
                text = flatten_content(parts)
                if not text:
                    continue
                ts = S.parse_ts(msg.get("create_time"))
                model = (msg.get("metadata") or {}).get("model_slug")
                if role == "user":
                    steps.append(S.new_step(timestamp=ts, role="user", kind=S.USER_MESSAGE, text=text, prompt_source="human"))
                elif role == "assistant":
                    steps.append(S.new_step(timestamp=ts, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=model))
                elif role == "tool":
                    steps.append(S.new_step(timestamp=ts, role="tool", kind=S.TOOL_RESULT, tool_output=text))
            if steps:
                meta = {
                    "agent": self.name,
                    "session_id": str(conv.get("id") or conv.get("conversation_id") or path.stem),
                    "title": conv.get("title"),
                    "started_at": S.parse_ts(conv.get("create_time")),
                    "source_path": str(path),
                }
                parsed.append(Parsed(meta=meta, steps=steps))
        return parsed


class ClaudeExport(Adapter):
    name = "claude-export"
    display_name = "Claude.ai Export"
    auto_discover = True

    def discover(self):
        if env := os.environ.get("CLAUDE_EXPORT_PATH"):
            p = Path(env).expanduser()
            if p.is_file():
                yield Source(key=f"{self.name}:{p}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return []
        convs = data if isinstance(data, list) else [data]
        parsed: list[Parsed] = []
        for conv in convs:
            if not isinstance(conv, dict):
                continue
            msgs = conv.get("chat_messages") or []
            steps: list[dict] = []
            for m in msgs:
                if not isinstance(m, dict):
                    continue
                sender = m.get("sender")
                text = m.get("text") or flatten_content(m.get("content"))
                if not text:
                    continue
                ts = S.parse_ts(m.get("created_at"))
                if sender == "human":
                    steps.append(S.new_step(timestamp=ts, role="user", kind=S.USER_MESSAGE, text=text, prompt_source="human"))
                elif sender == "assistant":
                    steps.append(S.new_step(timestamp=ts, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=m.get("model")))
            if steps:
                meta = {
                    "agent": self.name,
                    "session_id": str(conv.get("uuid") or conv.get("id") or path.stem),
                    "title": conv.get("name"),
                    "started_at": S.parse_ts(conv.get("created_at")),
                    "source_path": str(path),
                }
                parsed.append(Parsed(meta=meta, steps=steps))
        return parsed
