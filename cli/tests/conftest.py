"""Shared fixtures: an isolated config/state dir and a small generic-format session file."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from surrender import client, repos


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SURRENDER_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("SURRENDER_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("SURRENDER_API_URL", raising=False)
    monkeypatch.delenv("SURRENDER_WEB_URL", raising=False)
    # A web app that happens to be running on this machine is not part of any test.
    monkeypatch.setattr(client, "_hand_to_local_web_app", lambda *_: False)
    repos.clear_cache()
    yield
    repos.clear_cache()


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A git checkout with a GitHub remote. No commits are needed: only its config is read."""
    root = tmp_path / "work" / "widget"
    root.mkdir(parents=True)
    git(root, "init", "-q")
    git(root, "remote", "add", "origin", "git@github.com:Example-Dev/Widget.git")
    return root


def write_sessions(path: Path, sessions: list[dict]) -> Path:
    """Write sessions in the generic JSONL format: one `session` record, then its steps."""
    lines = []
    for s in sessions:
        head = {"type": "session", "session_id": s["id"], "cwd": s.get("cwd"), "started_at": "2026-10-01T10:00:00Z"}
        if s.get("parent_session_id"):
            head["parent_session_id"] = s["parent_session_id"]
        lines.append(head)
        for i, step in enumerate(s["steps"]):
            lines.append({"session_id": s["id"], "timestamp": f"2026-10-01T10:00:{i:02d}Z", **step})
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    return path


def basic_steps(prompt: str = "Add a retry to the fetch helper", reply: str = "Done. Added a retry with backoff.") -> list[dict]:
    return [
        {"role": "user", "kind": "user_message", "text": prompt, "prompt_source": "human"},
        {
            "role": "assistant",
            "kind": "tool_call",
            "tool_name": "Bash",
            "tool_call_id": "c1",
            "tool_input": {"command": "pytest tests/test_fetch.py"},
        },
        {"role": "tool", "kind": "tool_result", "tool_call_id": "c1", "tool_output": "3 passed in 0.12s"},
        {"role": "assistant", "kind": "assistant_message", "text": reply},
    ]
