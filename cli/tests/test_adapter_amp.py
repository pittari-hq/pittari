"""Amp adapter tests. Fixtures are synthetic threads in the T-<uuid>.json shape described by the
public readers of Amp's local thread files (ampcode crate, agentsview, ccusage)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters import amp
from pittari.adapters.amp import Amp

ROOT = "/work/demo/widget-service"
TID = "T-7d3b1c2e-1111-4222-8333-444455556666"
CHILD = "T-9a8b7c6d-aaaa-4bbb-8ccc-dddddddddddd"


@pytest.fixture
def data(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("AMP_DATA_DIR", str(tmp_path / "amp"))
    (tmp_path / "amp" / "threads").mkdir(parents=True)
    return tmp_path / "amp"


def _thread() -> dict:
    secret = "sk-" + "ant-" + "Zq8xxxxxxxxxxxxxxxxxxxxxxxx"
    return {
        "v": 42,
        "id": TID,
        "created": 1762074000000,
        "title": "Widget retry",
        "agentMode": "smart",
        "env": {"initial": {"trees": [{"displayName": "widget-service", "uri": "file:///work/demo/widget-service", "repository": {"type": "git", "url": "https://github.com/example/widget-service", "ref": "refs/heads/main", "sha": "abc123"}}]}},
        "relationships": [{"threadID": CHILD, "type": "handoff", "role": "parent"}],
        "messages": [
            {"role": "user", "messageId": 0, "content": [{"type": "text", "text": "Add a retry to the widget client"}], "meta": {"sentAt": 1762074001000}},
            {
                "role": "assistant",
                "messageId": 1,
                "content": [
                    {"type": "thinking", "thinking": "Read the client first."},
                    {"type": "text", "text": "Reading the client."},
                    {"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {"path": f"{ROOT}/src/client.py"}, "complete": True},
                ],
                "state": {"type": "complete", "stopReason": "tool_use"},
                "usage": {"model": "claude-sonnet-4-5", "inputTokens": 12, "outputTokens": 80, "cacheCreationInputTokens": 900, "cacheReadInputTokens": 3000, "totalInputTokens": 3912, "timestamp": "2025-11-02T09:00:05.000Z"},
            },
            {"role": "user", "messageId": 2, "content": [{"type": "tool_result", "toolUseID": "toolu_1", "run": {"status": "done", "result": {"content": f"KEY = '{secret}'\ndef fetch(): ..."}}}]},
            {
                "role": "assistant",
                "messageId": 3,
                "content": [
                    {"type": "tool_use", "id": "toolu_2", "name": "Bash", "input": {"cmd": "pytest -q"}},
                    {"type": "tool_use", "id": "toolu_3", "name": "Bash", "input": {"cmd": "rm -rf build"}},
                ],
                "usage": {"model": "claude-sonnet-4-5", "inputTokens": 5, "outputTokens": 40, "timestamp": "2025-11-02T09:00:09.000Z"},
            },
            {
                "role": "user",
                "messageId": 4,
                "content": [
                    {"type": "tool_result", "toolUseID": "toolu_2", "run": {"status": "error", "result": {"output": "1 failed", "exitCode": 1}}},
                    {"type": "tool_result", "toolUseID": "toolu_3", "run": {"status": "rejected-by-user"}},
                ],
            },
            {"role": "user", "messageId": 5, "content": [{"type": "text", "text": "No, don't sleep. Use the existing backoff helper."}], "meta": {"sentAt": 1762074030000}},
            {"role": "assistant", "messageId": 6, "content": [{"type": "text", "text": "Switched to the backoff helper."}, {"type": "redacted_thinking", "data": "xx"}], "usage": {"model": "claude-sonnet-4-5", "inputTokens": 7, "outputTokens": 25, "timestamp": "2025-11-02T09:00:40.000Z"}},
            {"role": "info", "messageId": 7, "content": [{"type": "text", "text": "Thread handed off"}]},
        ],
    }


def _write(data: Path, thread: dict, name: str | None = None) -> Path:
    p = data / "threads" / f"{name or thread['id']}.json"
    p.write_text(json.dumps(thread, indent=2))
    return p


def _kinds(parsed) -> list[str]:
    return [s["kind"] for s in parsed.steps]


def test_thread(data: Path):
    p = _write(data, _thread())
    (data / "threads" / "notes.json").write_text("{}")

    srcs = list(Amp().discover())
    assert [s.key for s in srcs] == [f"amp:{TID}"]
    assert srcs[0].path == p and srcs[0].fingerprint

    [parsed] = Amp().parse(p)
    meta, steps = parsed.meta, parsed.steps
    assert meta["agent"] == "amp" and meta["session_id"] == TID
    assert meta["title"] == "Widget retry" and meta["cwd"] == ROOT
    assert meta["git_branch"] == "main" and meta["git_repo_url"] == "https://github.com/example/widget-service"
    assert meta["started_at"] == S.parse_ts(1762074000000)
    assert meta["parent_session_id"] is None  # this thread is the parent of the handoff
    extra = json.loads(meta["extra"])
    assert extra["agent_mode"] == "smart" and extra["relationships"] == [{"threadID": CHILD, "type": "handoff", "role": "parent"}]

    assert _kinds(parsed) == [
        S.USER_MESSAGE,
        S.REASONING,
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_RESULT,
        S.USER_MESSAGE,
        S.ASSISTANT_MESSAGE,
        S.SYSTEM,
    ]
    assert steps[0]["prompt_source"] == "human" and steps[0]["text"] == "Add a retry to the widget client"
    first = steps[1]
    assert first["model"] == "claude-sonnet-4-5"
    assert (first["input_tokens"], first["output_tokens"], first["cache_write_tokens"], first["cache_read_tokens"]) == (12, 80, 900, 3000)
    assert steps[2]["input_tokens"] is None
    assert steps[3]["tool_name"] == "Read" and json.loads(steps[3]["tool_input"]) == {"path": f"{ROOT}/src/client.py"}
    assert steps[4]["role"] == "tool" and steps[4]["tool_name"] == "Read" and "def fetch()" in steps[4]["tool_output"]
    assert steps[7]["is_error"] and steps[7]["tool_output"] == "1 failed"
    assert steps[8]["is_error"] and steps[8]["tool_output"] == "[rejected by user]"
    assert json.loads(steps[0]["raw"])["messageId"] == 0
    assert all(s["timestamp"] is not None for s in steps)


def test_child_thread_and_usage_ledger(data: Path):
    child = {
        "v": 3,
        "id": CHILD,
        "created": 1762075000000,
        "relationships": [{"threadID": TID, "type": "handoff", "role": "child"}],
        "messages": [
            {"role": "user", "messageId": 0, "content": [{"type": "text", "text": "Continue the retry work"}]},
            {"role": "assistant", "messageId": 1, "content": [{"type": "text", "text": "Done."}]},
        ],
        "usageLedger": {"events": [{"id": "e1", "timestamp": "2025-11-02T09:17:00.000Z", "model": "gpt-5", "tokens": {"input": 400, "output": 9}, "toMessageId": 1, "credits": 1}]},
    }
    p = _write(data, child)
    [parsed] = Amp().parse(p)
    assert parsed.meta["parent_session_id"] == TID and parsed.meta["title"] is None and parsed.meta["cwd"] is None
    assert _kinds(parsed) == [S.USER_MESSAGE, S.ASSISTANT_MESSAGE]
    assert parsed.steps[1]["model"] == "gpt-5" and parsed.steps[1]["input_tokens"] == 400
    assert parsed.steps[0]["timestamp"] == S.parse_ts(1762075000000)


def test_malformed_and_empty_threads(data: Path):
    bad = data / "threads" / "T-00000000-0000-4000-8000-000000000000.json"
    bad.write_text("{ not json")
    empty = _write(data, {"id": "T-11111111-0000-4000-8000-000000000000", "created": 1, "messages": []})
    assert len(list(Amp().discover())) == 2
    assert Amp().parse(bad) == [] and Amp().parse(empty) == []
    assert Amp().parse(data / "threads" / "missing.json") == []


def test_dirs(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("AMP_DATA_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert amp.amp_dirs()[0] == tmp_path / "xdg" / "amp"
    monkeypatch.setenv("AMP_DATA_DIR", str(tmp_path / "missing"))
    assert amp.amp_dirs() == [tmp_path / "missing"]
    assert list(Amp().discover()) == []
    assert amp._uri_path("file:///C:/work/app") == "C:/work/app"
