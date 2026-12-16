"""Configuration and local paths for Pittari CLI."""

from __future__ import annotations

import json
import os
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_AGENTS = [
    "claude-code",
    "claude-cowork",
    "codex",
    "cursor",
    "antigravity",
    "gemini-cli",
    "opencode",
    "grok",
    "windsurf",
    "aider",
    "cursor-cli",
    "copilot-vscode",
    "copilot-cli",
    "cline",
    "roo-code",
    "kilo-code",
    "continue",
    "qwen-code",
    "crush",
    "goose",
    "amp",
    "droid",
    "pi",
    "kimi",
    "amazon-q",
    "kiro-cli",
    "zed",
    "warp",
    "openhands",
    "chatgpt",
    "claude-export",
]
# Added after 0.1.0. A config file saved before then lists every tool there was, not a choice to skip these.
_NEW_AGENTS = {"claude-cowork", "chatgpt", "claude-export", "cursor-cli", "copilot-vscode", "copilot-cli", "cline", "roo-code", "kilo-code", "continue", "qwen-code", "crush", "goose", "amp", "droid", "pi", "kimi", "amazon-q", "kiro-cli", "zed", "warp", "openhands"}


def config_dir() -> Path:
    if env := os.environ.get("PITTARI_CONFIG_DIR"):
        return Path(env).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(base).expanduser() / "pittari"


def state_dir() -> Path:
    if env := os.environ.get("PITTARI_STATE_DIR"):
        return Path(env).expanduser()
    base = os.environ.get("XDG_STATE_HOME") or "~/.local/state"
    return Path(base).expanduser() / "pittari"


def config_path() -> Path:
    return config_dir() / "config.toml"


@dataclass
class Config:
    output_dir: str = "~/.pittari/traces"
    api_url: str = "https://api.pittari.com"
    web_url: str = "http://localhost:5173"  # only used by --local-preview
    agents: list[str] = field(default_factory=lambda: list(DEFAULT_AGENTS))
    include_raw: bool = False
    include_sidechains: bool = True
    link_repos: bool = True
    capture_tool_runs: bool = True
    include_files: bool = True  # the files agents worked on, in projects with no repo
    max_field_chars: int = 200_000

    @property
    def out(self) -> Path:
        return Path(self.output_dir).expanduser().resolve()

    @property
    def effective_api_url(self) -> str:
        return (os.environ.get("PITTARI_API_URL") or self.api_url).rstrip("/")

    @property
    def effective_web_url(self) -> str:
        return (os.environ.get("PITTARI_WEB_URL") or self.web_url).rstrip("/")


def load() -> Config:
    p = config_path()
    cfg = Config()
    if p.exists():
        try:
            data = tomllib.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        for k, v in data.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
        if cfg.agents == [a for a in DEFAULT_AGENTS if a not in _NEW_AGENTS]:
            cfg.agents = list(DEFAULT_AGENTS)
    return cfg


def save(cfg: Config) -> Path:
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for k, v in asdict(cfg).items():
        if isinstance(v, bool):
            lines.append(f"{k} = {'true' if v else 'false'}")
        elif isinstance(v, (int, float)):
            lines.append(f"{k} = {v}")
        elif isinstance(v, list):
            arr = ", ".join(json.dumps(x) for x in v)
            lines.append(f"{k} = [{arr}]")
        else:
            lines.append(f"{k} = {json.dumps(str(v))}")
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p
