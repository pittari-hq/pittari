"""Adapter registry for all supported AI coding tools."""

from __future__ import annotations

from .aider import Aider
from .antigravity import Antigravity
from .base import Adapter, Parsed, Source
from .claude_code import ClaudeCode
from .codex import Codex
from .cursor import Cursor
from .exports import ChatGPTExport, ClaudeExport
from .gemini_cli import GeminiCli
from .generic import Generic
from .grok import GrokCli
from .opencode import OpenCode
from .windsurf import Windsurf

ALL_ADAPTERS: tuple[Adapter, ...] = (
    ClaudeCode(),
    Codex(),
    Cursor(),
    Antigravity(),
    GeminiCli(),
    OpenCode(),
    GrokCli(),
    Windsurf(),
    Aider(),
    ChatGPTExport(),
    ClaudeExport(),
    Generic(),
)

ADAPTERS: dict[str, Adapter] = {a.name: a for a in ALL_ADAPTERS}

ALIASES = {
    "claude": "claude-code",
    "openai": "codex",
    "gemini": "gemini-cli",
    "agy": "antigravity",
    "xai": "grok",
}


def get(name: str) -> Adapter:
    key = ALIASES.get(name.lower(), name.lower())
    if key not in ADAPTERS:
        raise ValueError(f"Unknown tool '{name}'. Choose from: {', '.join(ADAPTERS)}")
    return ADAPTERS[key]


__all__ = ["ADAPTERS", "ALIASES", "Adapter", "Parsed", "Source", "get"]
