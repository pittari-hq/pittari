"""Claude Cowork adapter, for tasks that ran on this computer.

The Claude desktop app keeps each local task in its own folder::

    <app data>/local-agent-mode-sessions/<account>/<org>/local_<id>.json            title, chosen folders
    <app data>/local-agent-mode-sessions/<account>/<org>/local_<id>/.claude/projects/<project>/<session>.jsonl
    <app data>/local-agent-mode-sessions/<account>/<org>/local_<id>/outputs         files Claude made
    <app data>/local-agent-mode-sessions/<account>/<org>/local_<id>/uploads         files the person attached

The transcripts are in Claude Code's format. Tasks that ran in the cloud are not on disk.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .. import scrub
from .base import Parsed
from .claude_code import ClaudeCode


def cowork_home() -> Path:
    if env := os.environ.get("CLAUDE_COWORK_DIR"):
        return Path(env).expanduser()
    if sys.platform == "darwin":
        base = Path("~/Library/Application Support")
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA") or "~/AppData/Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config")
    return base.expanduser() / "Claude" / "local-agent-mode-sessions"


def _task_dir(transcript: Path) -> Path | None:
    """The `local_<id>` folder a transcript belongs to."""
    for parent in transcript.parents:
        if parent.name == ".claude":
            return parent.parent
    return None


def _task_info(task: Path) -> dict:
    try:
        d = json.loads(task.with_name(task.name + ".json").read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


class ClaudeCowork(ClaudeCode):
    name = "claude-cowork"
    display_name = "Claude Cowork"

    def project_dirs(self) -> list[Path]:
        return sorted(cowork_home().glob("*/*/local_*/.claude/projects/*"))

    def parse(self, path: Path) -> list[Parsed]:
        parsed = super().parse(path)
        task = _task_dir(Path(path))
        if task is None:
            return parsed
        info = _task_info(task)
        title = info.get("title") if isinstance(info.get("title"), str) else ""
        chosen = info.get("userSelectedFolders")
        folders = [f for f in chosen if isinstance(f, str) and os.path.isdir(f)] if isinstance(chosen, list) else []
        short = task.name.removeprefix("local_")[:8]
        for p in parsed:
            p.meta.setdefault("title", title or None)
            if folders:
                # The task worked in a folder the person chose, so it belongs to that folder's project.
                p.meta["cwd"] = folders[0]
                places = {f: os.path.basename(f.rstrip("/\\")) for f in folders[1:]}
                places |= {str(task / d): f"cowork/{short}/{d}" for d in ("outputs", "uploads")}
            else:
                p.meta["cwd"] = None
                p.meta["project"] = {
                    "key": f"cowork:{task.name}",
                    "name": scrub.clean_text(" ".join(title.split()))[:80] or f"Cowork task {short}",
                    "label": self.display_name,
                }
                places = {str(task / d): d for d in ("outputs", "uploads")}
            p.meta["places"] = places
        return parsed
