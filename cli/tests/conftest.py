"""Shared fixtures: an isolated config/state dir and a small generic-format session file."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from pittari import client, config, picker, pulls, repos, review


# Each supported tool's folder, pointed at an empty folder so no test reads this machine's sessions.
_TOOL_DIRS = (
    "PITTARI_VSCODE_GLOBAL_STORAGE", "COPILOT_VSCODE_USER_DIR", "COPILOT_CLI_DATA_DIR", "CLINE_DATA_DIR",
    "ROO_CODE_DATA_DIR", "KILO_CODE_DATA_DIR", "CONTINUE_DATA_DIR", "QWEN_CODE_DATA_DIR", "GOOSE_DATA_DIR",
    "AMP_DATA_DIR", "DROID_DATA_DIR", "PI_DATA_DIR", "KIMI_DATA_DIR", "CRUSH_DATA_DIR", "CURSOR_CLI_DATA_DIR",
    "AMAZON_Q_DATA_DIR", "KIRO_CLI_DATA_DIR", "ZED_DATA_DIR", "OPENHANDS_DATA_DIR", "WARP_DATA_DIR", "CURSOR_USER_DIR",
)  # fmt: skip
# The tools' own settings, which would otherwise point somewhere else.
_TOOL_OVERRIDES = (
    "CLINE_DIR", "CLINE_SESSION_DATA_DIR", "CONTINUE_GLOBAL_DIR", "QWEN_RUNTIME_DIR", "QWEN_HOME", "GOOSE_PATH_ROOT",
    "PI_CODING_AGENT_DIR", "PI_CODING_AGENT_SESSION_DIR", "KIMI_SHARE_DIR", "CRUSH_GLOBAL_DATA", "COPILOT_HOME",
    "OPENHANDS_CONVERSATIONS_DIR", "OPENHANDS_PERSISTENCE_DIR", "OH_CONVERSATIONS_PATH", "VSCODE_PORTABLE",
)  # fmt: skip


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PITTARI_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("PITTARI_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("PITTARI_API_URL", raising=False)
    # The session upload, `pittari upload`, is still tested, though the command is hidden without this.
    monkeypatch.setenv("PITTARI_VERIFY", "1")
    # No test runs a real coding agent: a test that wants a reviewer puts a stand-in in review.REVIEWERS.
    real, run = subprocess.run, review._run
    guarded = lambda argv, stdin, cwd: pytest.fail(f"a test ran {argv[0]}") if subprocess.run is real else run(argv, stdin, cwd)  # noqa: E731
    monkeypatch.setattr(review, "_run", guarded)
    # No test waits on this terminal's keys, however it is run.
    monkeypatch.setattr(picker, "_key_reader", lambda: None)
    # No test opens a browser.
    monkeypatch.setattr("webbrowser.open", lambda *_a, **_k: False)
    monkeypatch.delenv("PITTARI_WEB_URL", raising=False)
    # Nothing on this machine is read unless a test puts it there.
    monkeypatch.setenv("PITTARI_DOWNLOADS_DIR", str(tmp_path / "downloads"))
    monkeypatch.setenv("CLAUDE_COWORK_DIR", str(tmp_path / "cowork"))
    for var in _TOOL_DIRS:
        monkeypatch.setenv(var, str(tmp_path / "tools" / var.lower()))
    for var in _TOOL_OVERRIDES:
        monkeypatch.delenv(var, raising=False)
    # Bundles written without --out land here, never in the real home folder.
    path = config.config_path()
    path.parent.mkdir(parents=True)
    path.write_text(f"output_dir = {json.dumps(str(tmp_path / 'bundles'))}\n", encoding="utf-8")
    # No test reaches pittari.com for the rubric: a test that wants the latest one serves it from FakeApi.
    real_fetch = client.fetch_rubric

    def fetch_rubric(cfg):
        if "127.0.0.1" not in cfg.effective_api_url:
            raise client.NetworkError("tests don't reach the real server")
        return real_fetch(cfg)

    monkeypatch.setattr(client, "fetch_rubric", fetch_rubric)
    # No test reaches GitHub: a test that wants pull requests stands in for `gh`.
    monkeypatch.setattr(pulls, "available", lambda: False)
    monkeypatch.setattr(pulls, "_api", lambda *a, **k: pytest.fail("a test ran gh"))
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
