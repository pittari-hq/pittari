"""Adapter registry for all supported AI tools."""

from __future__ import annotations

from .aider import Aider
from .amazon_q import AmazonQ, KiroCli
from .amp import Amp
from .antigravity import Antigravity
from .base import Adapter, Parsed, Source
from .claude_code import ClaudeCode
from .claude_cowork import ClaudeCowork
from .cline import Cline, KiloCode, RooCode
from .codex import Codex
from .continue_dev import ContinueDev
from .copilot import CopilotCli, CopilotVSCode
from .crush import Crush
from .cursor import Cursor
from .cursor_cli import CursorCli
from .exports import ChatGPTExport, ClaudeExport
from .factory_droid import FactoryDroid
from .gemini_cli import GeminiCli
from .generic import Generic
from .goose import Goose
from .grok import GrokCli
from .kimi_cli import KimiCli
from .opencode import OpenCode
from .openhands import OpenHands
from .pi_agent import PiAgent
from .qwen_code import QwenCode
from .warp import Warp
from .windsurf import Windsurf
from .zed import Zed

ALL_ADAPTERS: tuple[Adapter, ...] = (
    ClaudeCode(),
    ClaudeCowork(),
    Codex(),
    Cursor(),
    CursorCli(),
    CopilotVSCode(),
    CopilotCli(),
    Cline(),
    RooCode(),
    KiloCode(),
    ContinueDev(),
    Antigravity(),
    GeminiCli(),
    QwenCode(),
    OpenCode(),
    Crush(),
    GrokCli(),
    Windsurf(),
    Zed(),
    Warp(),
    Aider(),
    Goose(),
    Amp(),
    FactoryDroid(),
    PiAgent(),
    KimiCli(),
    AmazonQ(),
    KiroCli(),
    OpenHands(),
    ChatGPTExport(),
    ClaudeExport(),
    Generic(),
)

ADAPTERS: dict[str, Adapter] = {a.name: a for a in ALL_ADAPTERS}

ALIASES = {
    "claude": "claude-code",
    "cowork": "claude-cowork",
    "openai": "codex",
    "gemini": "gemini-cli",
    "agy": "antigravity",
    "xai": "grok",
    "cursor-agent": "cursor-cli",
    "copilot": "copilot-vscode",
    "github-copilot": "copilot-vscode",
    "gh-copilot": "copilot-cli",
    "claude-dev": "cline",
    "roo": "roo-code",
    "kilo": "kilo-code",
    "continue-dev": "continue",
    "qwen": "qwen-code",
    "ampcode": "amp",
    "factory": "droid",
    "factory-droid": "droid",
    "pi-agent": "pi",
    "kimi-cli": "kimi",
    "q": "amazon-q",
    "amazonq": "amazon-q",
    "zed-agent": "zed",
    "oh": "openhands",
}


def get(name: str) -> Adapter:
    key = ALIASES.get(name.lower(), name.lower())
    if key not in ADAPTERS:
        raise ValueError(f"Unknown tool '{name}'. Choose from: {', '.join(ADAPTERS)}")
    return ADAPTERS[key]


__all__ = ["ADAPTERS", "ALIASES", "Adapter", "Parsed", "Source", "get"]
