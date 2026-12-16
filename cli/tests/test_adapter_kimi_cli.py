"""Kimi CLI adapter tests. Fixtures are synthetic sessions in kimi-cli's real layout (v1.52):
``sessions/<md5(work dir)>/<session id>/{wire.jsonl,context.jsonl,state.json}``, subagent
folders, and the pre-folder ``<md5>/<session id>.jsonl`` context file."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters.kimi_cli import KimiCli

CWD = "/work/demo/widget-service"
HASH = hashlib.md5(CWD.encode()).hexdigest()
SID = "6f1c2d3e-4a5b-4c6d-8e7f-90a1b2c3d4e5"
AGENT = "a1b2c3d4e"
T = 1762076100.25


@pytest.fixture
def share(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.delenv("KIMI_SHARE_DIR", raising=False)
    monkeypatch.setenv("KIMI_DATA_DIR", str(tmp_path / "kimi"))
    root = tmp_path / "kimi"
    root.mkdir()
    (root / "kimi.json").write_text(json.dumps({"work_dirs": [{"path": CWD, "kaos": "local", "last_session_id": SID}]}))
    return root


def _write(path: Path, lines: list) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return path


def _rec(n: float, type_: str, payload: dict) -> dict:
    return {"timestamp": T + n, "message": {"type": type_, "payload": payload}}


def _usage(inp: int, out: int, read: int = 0, write: int = 0) -> dict:
    return {"token_usage": {"input_other": inp, "output": out, "input_cache_read": read, "input_cache_creation": write}, "message_id": "chatcmpl-1", "context_usage": 0.1}


def main_wire() -> list:
    return [
        {"type": "metadata", "protocol_version": "1.10"},
        _rec(0, "TurnBegin", {"user_input": "Add a retry to the widget client"}),
        _rec(1, "StepBegin", {"n": 1}),
        _rec(2, "ContentPart", {"type": "think", "think": "Read the client first.", "encrypted": None}),
        _rec(3, "ContentPart", {"type": "text", "text": "Reading the client."}),
        _rec(4, "ToolCall", {"type": "function", "id": "tool_01", "function": {"name": "ReadFile", "arguments": '{"path": "src/client.py"}'}}),
        _rec(5, "StatusUpdate", _usage(1200, 85, 900, 40)),
        _rec(6, "ToolResult", {"tool_call_id": "tool_01", "return_value": {"is_error": False, "output": "def fetch(): ...", "message": "", "display": [{"type": "brief", "text": "Read 1 line"}]}}),
        _rec(7, "StepBegin", {"n": 2}),
        _rec(8, "ToolCall", {"type": "function", "id": "tool_02", "function": {"name": "Shell", "arguments": '{"command": "pyt'}}),
        _rec(8.5, "ToolCallPart", {"arguments_part": 'est -q"}'}),
        _rec(9, "StatusUpdate", _usage(300, 20)),
        _rec(10, "ToolResult", {"tool_call_id": "tool_02", "return_value": {"is_error": True, "output": "", "message": "Command failed with exit code 1", "display": []}}),
        _rec(11, "SubagentEvent", {"parent_tool_call_id": "tool_03", "agent_id": AGENT, "subagent_type": "explore", "event": {"type": "TurnBegin", "payload": {"user_input": "relay"}}}),
        _rec(12, "StepInterrupted", {}),
        _rec(13, "TurnEnd", {}),
        _rec(20, "TurnBegin", {"user_input": [{"type": "text", "text": "/compact"}]}),
        _rec(21, "TurnEnd", {}),
        _rec(30, "TurnBegin", {"user_input": [{"type": "text", "text": "Use the backoff helper"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,aGk="}}]}),
        _rec(31, "StepBegin", {"n": 1}),
        _rec(32, "ContentPart", {"type": "text", "text": "Done."}),
        _rec(33, "StatusUpdate", _usage(50, 5)),
        _rec(34, "TurnEnd", {}),
        "{broken",
    ]


def test_discover_and_parse_wire_with_subagent(share: Path):
    sdir = share / "sessions" / HASH / SID
    _write(sdir / "wire.jsonl", main_wire())
    _write(sdir / "context.jsonl", [{"role": "_system_prompt", "content": "You are Kimi."}])
    (sdir / "state.json").write_text(json.dumps({"version": 1, "custom_title": "Widget retry", "additional_dirs": ["/work/demo/shared"]}))
    sub = sdir / "subagents" / AGENT
    _write(
        sub / "wire.jsonl",
        [
            {"type": "metadata", "protocol_version": "1.10"},
            _rec(40, "TurnBegin", {"user_input": "Find every caller of fetch()"}),
            _rec(41, "StepBegin", {"n": 1}),
            _rec(42, "ContentPart", {"type": "text", "text": "Two callers."}),
            _rec(43, "StatusUpdate", _usage(10, 3)),
        ],
    )
    (sub / "meta.json").write_text(json.dumps({"agent_id": AGENT, "subagent_type": "explore", "status": "completed", "description": "Find callers", "created_at": T, "updated_at": T, "launch_spec": {"agent_id": AGENT, "subagent_type": "explore", "model_override": None, "effective_model": "kimi-k2-turbo", "created_at": T}}))
    broken = share / "sessions" / HASH / "broken"
    _write(broken / "wire.jsonl", ["not json", '{"type":"metadata","protocol_version":"1.10"}'])

    adapter = KimiCli()
    sources = {s.key: s for s in adapter.discover()}
    assert set(sources) == {f"kimi:{SID}", f"kimi:{SID}-{AGENT}", "kimi:broken"}
    assert adapter.parse(sources["kimi:broken"].path) == []

    [main] = adapter.parse(sources[f"kimi:{SID}"].path)
    meta, steps = main.meta, main.steps
    assert meta["agent"] == "kimi" and meta["session_id"] == SID
    assert meta["cwd"] == CWD and meta["title"] == "Widget retry"
    assert meta["started_at"] == S.parse_ts(T) and meta["parent_session_id"] is None
    assert json.loads(meta["extra"]) == {"storage": "wire", "work_dir_hash": HASH, "additional_dirs": ["/work/demo/shared"]}
    assert [s["kind"] for s in steps] == [
        S.USER_MESSAGE,
        S.REASONING,
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.SYSTEM,  # interrupted
        S.USER_COMMAND,  # /compact
        S.USER_MESSAGE,
        S.ASSISTANT_MESSAGE,
    ]
    assert steps[0]["prompt_source"] == "human" and steps[0]["timestamp"] == S.parse_ts(T)
    assert steps[1]["input_tokens"] == 1200 and steps[1]["cache_read_tokens"] == 900 and steps[1]["cache_write_tokens"] == 40
    assert steps[2]["output_tokens"] is None
    assert json.loads(steps[3]["tool_input"]) == {"path": "src/client.py"}
    assert steps[4]["tool_name"] == "ReadFile" and steps[4]["tool_output"] == "def fetch(): ..." and steps[4]["is_error"] is False
    assert json.loads(steps[5]["tool_input"]) == {"command": "pytest -q"} and steps[5]["output_tokens"] == 20
    assert steps[6]["is_error"] is True and steps[6]["tool_output"] == "Command failed with exit code 1"
    assert steps[7]["text"] == "turn_aborted"
    assert steps[9]["text"] == "Use the backoff helper\n[image]"
    assert steps[10]["input_tokens"] == 50
    assert "display" not in steps[4]["raw"] and json.loads(steps[0]["raw"])["message"]["type"] == "TurnBegin"
    assert "relay" not in [s["text"] for s in steps]

    [child] = adapter.parse(sources[f"kimi:{SID}-{AGENT}"].path)
    assert child.meta["parent_session_id"] == SID and child.meta["session_id"] == f"{SID}-{AGENT}"
    assert child.meta["cwd"] == CWD and child.meta["title"] == "Find callers" and child.meta["model"] == "kimi-k2-turbo"
    assert json.loads(child.meta["extra"])["subagent_type"] == "explore"
    assert [s["kind"] for s in child.steps] == [S.USER_MESSAGE, S.ASSISTANT_MESSAGE]
    assert child.steps[0]["prompt_source"] == "subagent"
    assert child.steps[1]["model"] == "kimi-k2-turbo" and child.steps[1]["input_tokens"] == 10


def test_context_only_and_legacy_file(share: Path):
    context = [
        {"role": "_system_prompt", "content": "You are Kimi."},
        {"role": "_checkpoint", "id": 0},
        {"role": "user", "content": [{"type": "text", "text": "<system>CHECKPOINT 0</system>"}]},
        {"role": "user", "content": "Rename fetch to load"},
        {"role": "assistant", "content": [{"type": "think", "think": "Grep first."}, {"type": "text", "text": "Searching."}], "tool_calls": [{"type": "function", "id": "c1", "function": {"name": "Grep", "arguments": '{"pattern": "fetch"}'}}]},
        {"role": "tool", "content": [{"type": "text", "text": "src/client.py:1"}], "tool_call_id": "c1"},
        {"role": "_usage", "token_count": 4096},
        {"role": "user", "content": "<system>The user rejected the edit.</system>"},
        {"role": "assistant", "content": [{"type": "text", "text": "Renamed."}]},
    ]
    _write(share / "sessions" / HASH / "s2" / "context.jsonl", context)
    legacy = _write(share / "sessions" / HASH / "old1.jsonl", context[3:6])

    adapter = KimiCli()
    sources = {s.key: s for s in adapter.discover()}
    assert set(sources) == {"kimi:s2", "kimi:old1"}

    [p] = adapter.parse(sources["kimi:s2"].path)
    assert json.loads(p.meta["extra"])["storage"] == "context"
    assert p.meta["cwd"] == CWD and p.meta["title"] is None and p.meta["started_at"] is None
    assert [s["kind"] for s in p.steps] == [S.USER_MESSAGE, S.REASONING, S.ASSISTANT_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT, S.SYSTEM, S.ASSISTANT_MESSAGE]
    assert p.steps[4]["tool_name"] == "Grep" and json.loads(p.steps[3]["tool_input"]) == {"pattern": "fetch"}

    [old] = adapter.parse(legacy)
    assert old.meta["session_id"] == "old1" and old.meta["cwd"] == CWD
    assert len(old.steps) == 5


def test_missing_root(share: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("KIMI_DATA_DIR", str(tmp_path / "nope"))
    assert list(KimiCli().discover()) == []
