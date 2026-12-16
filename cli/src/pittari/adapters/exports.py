"""Chat history exported from ChatGPT and Claude.ai, as the ZIP they send or the JSON inside it.

Neither keeps readable chats on this computer, so an export is the only way to read them.
One waiting in the Downloads folder is found without being named.
"""

from __future__ import annotations

import json
import os
import re
import zipfile
from pathlib import Path
from typing import Any, Iterable

from .. import schema as S
from .base import Adapter, Parsed, Source, file_fingerprint, flatten_content

# Large ChatGPT exports are split into conversations-000.json, conversations-001.json and so on.
_CONVERSATIONS = re.compile(r"(?:^|/)conversations(?:-\d+)?\.json$")
_PEEK = 64 * 1024
_MAX_ZIPS = 200  # the newest ones looked at in Downloads


def downloads() -> Path:
    return Path(os.environ.get("PITTARI_DOWNLOADS_DIR") or "~/Downloads").expanduser()


def _read(path: Path) -> Iterable[Any]:
    """The JSON in an export. A file that isn't an export gives nothing."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for name in sorted(n for n in z.namelist() if _CONVERSATIONS.search(n)):
                try:
                    yield json.loads(z.read(name))
                except ValueError:
                    continue
        return
    try:
        yield json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return


def _service(path: Path) -> str | None:
    """Which service an export came from, judged from the start of the file."""
    try:
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as z:
                name = next((n for n in z.namelist() if _CONVERSATIONS.search(n)), None)
                if name is None:
                    return None
                with z.open(name) as f:
                    head = f.read(_PEEK)
        else:
            with open(path, "rb") as f:
                head = f.read(_PEEK)
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError):
        return None
    if b'"mapping"' in head:
        return "chatgpt"
    return "claude-export" if b'"chat_messages"' in head else None


def _found(service: str) -> list[Path]:
    """Exports of one service in Downloads, newest first, so the latest copy of a chat is the one kept."""
    root = downloads()
    if not root.is_dir():
        return []
    zips = sorted(root.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)[:_MAX_ZIPS]
    loose = [p for p in (*root.glob("conversations*.json"), *root.glob("*/conversations*.json")) if _CONVERSATIONS.search(p.name)]
    found = [p for p in (*zips, *loose) if _service(p) == service]
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def _chatgpt_step(msg: dict) -> dict | None:
    author = msg.get("author") or {}
    role, meta = author.get("role"), msg.get("metadata") or {}
    content = msg.get("content") or {}
    base = {"timestamp": S.parse_ts(msg.get("create_time"))}
    if not isinstance(content, dict):
        content = {"parts": content}
    if content.get("content_type") == "thoughts":
        thoughts = [t.get("content") or t.get("summary") or "" for t in content.get("thoughts") or [] if isinstance(t, dict)]
        text = "\n".join(t for t in thoughts if t)
        return S.new_step(**base, role="assistant", kind=S.REASONING, text=text, model=meta.get("model_slug")) if text else None
    text = flatten_content(content.get("parts")) or content.get("text")
    if not isinstance(text, str) or not text:
        return None
    if role == "user":
        if meta.get("is_visually_hidden_from_conversation"):
            return S.new_step(**base, role="system", kind=S.SYSTEM, text=text)
        return S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=text, prompt_source="human")
    if role == "assistant":
        to = msg.get("recipient")
        if to and to != "all":
            return S.new_step(**base, role="assistant", kind=S.TOOL_CALL, tool_name=to, tool_input=text, model=meta.get("model_slug"))
        return S.new_step(**base, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=meta.get("model_slug"))
    if role == "tool":
        return S.new_step(**base, role="tool", kind=S.TOOL_RESULT, tool_name=author.get("name"), tool_output=text)
    return None


def _chatgpt(conv: dict) -> tuple[dict, list[dict]]:
    mapping = conv["mapping"]
    # Walk linear thread from current_node back to root, then reverse
    node_id = conv.get("current_node")
    chain: list[dict] = []
    seen = set()
    while node_id and node_id in mapping and node_id not in seen:
        seen.add(node_id)
        chain.append(mapping[node_id])
        node_id = mapping[node_id].get("parent")
    steps = [_chatgpt_step(n["message"]) for n in reversed(chain) if isinstance(n.get("message"), dict)]
    meta = {
        "session_id": conv.get("id") or conv.get("conversation_id"),
        "title": conv.get("title"),
        "started_at": S.parse_ts(conv.get("create_time")),
    }
    return meta, [s for s in steps if s]


def _claude_steps(m: dict) -> list[dict]:
    base = {"timestamp": S.parse_ts(m.get("created_at"))}
    if m.get("sender") == "human":
        parts = [m.get("text") or flatten_content(m.get("content")) or ""]
        for a in m.get("attachments") or []:  # the export holds the text of attached documents
            if isinstance(a, dict) and isinstance(a.get("extracted_content"), str) and a["extracted_content"]:
                parts.append(f"[attachment: {a.get('file_name') or 'file'}]\n{a['extracted_content']}")
        text = "\n\n".join(p for p in parts if p)
        return [S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=text, prompt_source="human")] if text else []
    if m.get("sender") != "assistant":
        return []
    said = {**base, "role": "assistant", "model": m.get("model")}
    steps = []
    for b in m.get("content") if isinstance(m.get("content"), list) else []:
        kind = b.get("type") if isinstance(b, dict) else None
        if kind == "text" and b.get("text"):
            steps.append(S.new_step(**said, kind=S.ASSISTANT_MESSAGE, text=b["text"]))
        elif kind == "thinking" and b.get("thinking"):
            steps.append(S.new_step(**said, kind=S.REASONING, text=b["thinking"]))
        elif kind == "tool_use":
            steps.append(S.new_step(**said, kind=S.TOOL_CALL, tool_name=b.get("name"), tool_call_id=b.get("id"), tool_input=b.get("input")))
        elif kind == "tool_result":
            output = flatten_content(b.get("content"))
            steps.append(
                S.new_step(
                    **{**said, "role": "tool"},
                    kind=S.TOOL_RESULT,
                    tool_name=b.get("name"),
                    tool_call_id=b.get("tool_use_id"),
                    tool_output=output,
                    is_error=bool(b.get("is_error")),
                )
            )
    if not steps and m.get("text"):
        steps.append(S.new_step(**said, kind=S.ASSISTANT_MESSAGE, text=m["text"]))
    return steps


def _claude(conv: dict) -> tuple[dict, list[dict]]:
    steps = [s for m in conv.get("chat_messages") or [] if isinstance(m, dict) for s in _claude_steps(m)]
    meta = {
        "session_id": conv.get("uuid") or conv.get("id"),
        "title": conv.get("name"),
        "started_at": S.parse_ts(conv.get("created_at")),
    }
    return meta, steps


class _ChatExport(Adapter):
    """Either service's export: each conversation says which one it is."""

    env = ""

    def discover(self):
        named = os.environ.get(self.env)
        for p in [Path(named).expanduser()] if named else _found(self.name):
            if p.is_file():
                yield Source(key=f"{self.name}:{p}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        parsed: list[Parsed] = []
        for data in _read(Path(path)):
            for conv in data if isinstance(data, list) else [data]:
                if not isinstance(conv, dict):
                    continue
                if isinstance(conv.get("mapping"), dict):
                    agent, (meta, steps) = "chatgpt", _chatgpt(conv)
                elif "chat_messages" in conv:
                    agent, (meta, steps) = "claude-export", _claude(conv)
                else:
                    continue
                if steps:
                    meta |= {
                        "agent": agent,
                        "session_id": str(meta["session_id"] or Path(path).stem),
                        "source_path": str(path),
                        "project": {
                            "key": f"chats:{agent}",
                            "name": "ChatGPT chats" if agent == "chatgpt" else "Claude chats",
                            "label": "Exported chats",
                            # Chats are often personal, so they go only if the person picks them.
                            "ticked": False,
                        },
                    }
                    parsed.append(Parsed(meta=meta, steps=steps))
        return parsed


class ChatGPTExport(_ChatExport):
    name = "chatgpt"
    display_name = "ChatGPT"
    env = "CHATGPT_EXPORT_PATH"


class ClaudeExport(_ChatExport):
    name = "claude-export"
    display_name = "Claude.ai"
    env = "CLAUDE_EXPORT_PATH"
