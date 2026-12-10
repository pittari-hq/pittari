"""Windsurf adapter tests.

The fixture is synthetic content in the transcript structure Windsurf documents for
its `post_cascade_response_with_transcript` hook (Cascade Hooks documentation):
`~/.windsurf/transcripts/<trajectory_id>.jsonl`, one step per line."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from surrender import schema as S
from surrender.adapters.windsurf import Windsurf

FIX = Path(__file__).parent / "fixtures" / "windsurf" / "transcripts"
TRAJECTORY = "c3f1d2e4-0000-4000-8000-00000000abcd"


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def _install(home: Path) -> Path:
    shutil.copytree(FIX, home / ".windsurf" / "transcripts")
    return home / ".windsurf" / "transcripts" / f"{TRAJECTORY}.jsonl"


def _parse(path: Path):
    parsed = Windsurf().parse(path)
    assert len(parsed) == 1
    return parsed[0]


def test_nothing_is_discovered_without_hook_transcripts(home: Path):
    # Cascade's own history is not a readable format. Files that look like it are left alone.
    cascade = home / ".codeium" / "windsurf" / "cascade"
    cascade.mkdir(parents=True)
    (cascade / "0a1b2c3d-0000-4000-8000-000000000000.pb").write_bytes(b"\x93\x01\xfe\x10opaque")
    (cascade / "notes.json").write_text('{"steps": [{"role": "user", "text": "hi"}]}', encoding="utf-8")
    assert list(Windsurf().discover()) == []


def test_discover_finds_hook_transcripts(home: Path):
    path = _install(home)
    (path.parent / "README.txt").write_text("not a transcript", encoding="utf-8")
    sources = list(Windsurf().discover())
    assert [(s.key, s.path) for s in sources] == [(f"windsurf:{TRAJECTORY}", path)]
    before = sources[0].fingerprint
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "planner_response", "status": "done", "planner_response": {"response": "more"}}) + "\n")
    assert list(Windsurf().discover())[0].fingerprint != before


def test_documented_steps_are_mapped(home: Path):
    parsed = _parse(_install(home))
    assert parsed.meta["agent"] == "windsurf"
    assert parsed.meta["session_id"] == TRAJECTORY
    kinds = [s["kind"] for s in parsed.steps]
    assert kinds == [
        S.USER_MESSAGE,
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL,
        S.OTHER,
        S.ASSISTANT_MESSAGE,
        S.USER_MESSAGE,
        S.ASSISTANT_MESSAGE,
    ]
    prompt, answer, edit = parsed.steps[:3]
    assert (prompt["text"], prompt["role"], prompt["prompt_source"]) == ("create a hello world file", "user", "human")
    assert answer["text"] == "I'll create a hello world file for you."
    assert edit["tool_name"] == "code_action"
    assert json.loads(edit["tool_input"]) == {"new_content": "print('hello world')\n", "path": "/work/demo-app/hello.py"}
    assert json.loads(prompt["raw"])["user_input"]["rules_applied"] == {"always_on": ["style.md"]}


def test_undocumented_step_is_kept_but_not_interpreted(home: Path):
    parsed = _parse(_install(home))
    other = next(s for s in parsed.steps if s["kind"] == S.OTHER)
    assert other["tool_name"] == "undocumented_step"
    assert json.loads(other["tool_input"]) == {"detail": "opaque"}
    assert other["text"] is None and other["prompt_source"] is None
    assert json.loads(parsed.meta["extra"])["step_types"] == {"undocumented_step": 1}


def test_nothing_the_transcript_lacks_is_invented(home: Path):
    parsed = _parse(_install(home))
    meta = parsed.meta
    for key in ("model", "started_at", "title", "agent_version", "git_branch"):
        assert meta.get(key) is None
    assert meta["cwd"] is None  # /work/demo-app is not a checkout on this machine
    assert all(s["timestamp"] is None and s["model"] is None for s in parsed.steps)
    assert all(s["input_tokens"] is None for s in parsed.steps)


def test_cwd_is_the_checkout_holding_the_edited_files(home: Path, tmp_path: Path):
    repo = tmp_path / "work" / "demo-app"
    (repo / "src").mkdir(parents=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, capture_output=True)
    transcript = tmp_path / "anywhere" / "export.jsonl"
    transcript.parent.mkdir()
    steps = [
        {"type": "user_input", "status": "done", "user_input": {"user_response": "add a module"}},
        {"type": "code_action", "status": "done", "code_action": {"path": str(repo / "src" / "mod.py"), "new_content": "x = 1\n"}},
        {"type": "code_action", "status": "done", "code_action": {"path": str(tmp_path / "elsewhere" / "note.txt"), "new_content": ""}},
        {"type": "planner_response", "status": "done", "planner_response": {"response": "Done."}},
    ]
    transcript.write_text("".join(json.dumps(s) + "\n" for s in steps), encoding="utf-8")
    parsed = _parse(transcript)  # a transcript can also be passed explicitly, from any location
    assert parsed.meta["cwd"] == str(repo)
    assert parsed.meta["session_id"] == "export"
    assert "cwd_source" in json.loads(parsed.meta["extra"])


def test_pipeline_counts(home: Path):
    parsed = _parse(_install(home))
    steps = [dict(s, session_id=TRAJECTORY, agent="windsurf") for s in parsed.steps]
    S.assign_sequence(steps)
    turns = S.build_turns(TRAJECTORY, "windsurf", steps)
    row = S.finalize_session(parsed.meta, steps, turns)
    assert row["num_human_prompts"] == 2
    assert row["num_turns"] == 2
    assert row["num_tool_calls"] == 1
    assert row["first_user_prompt"] == "create a hello world file"
    assert row["final_assistant_message"] == "Added tests/test_hello.py."


def test_files_that_are_not_transcripts_give_no_session(tmp_path: Path):
    junk = tmp_path / "junk.jsonl"
    junk.write_text('{"id": "w1", "steps": [{"role": "user", "text": "hello"}]}\nnot json\n{"type": 7}\n', encoding="utf-8")
    assert Windsurf().parse(junk) == []
    only_tools = tmp_path / "tools.jsonl"
    only_tools.write_text('{"type": "code_action", "status": "done", "code_action": {"path": "/x/y.py"}}\n', encoding="utf-8")
    assert Windsurf().parse(only_tools) == []
    assert Windsurf().parse(tmp_path / "missing.jsonl") == []
