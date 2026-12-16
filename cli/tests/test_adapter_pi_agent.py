"""Pi coding agent adapter tests. Fixtures are synthetic sessions in pi's real JSONL tree format
(session-manager.ts v3: a header line, then entries linked by id / parentId)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters.pi_agent import PiAgent

CWD = "/work/demo/widget-service"
SID = "019a6e2b-3c4d-7e8f-9a0b-1c2d3e4f5a6b"
FORK = "019a6e2b-9999-7e8f-9a0b-1c2d3e4f5a6b"
T = 1762076100000


@pytest.fixture
def agent_dir(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.delenv("PI_CODING_AGENT_DIR", raising=False)
    monkeypatch.delenv("PI_CODING_AGENT_SESSION_DIR", raising=False)
    monkeypatch.setenv("PI_DATA_DIR", str(tmp_path / "agent"))
    return tmp_path / "agent"


def _write(path: Path, lines: list) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return path


def _entry(eid: str, parent: str | None, n: int, **kw) -> dict:
    return {"id": eid, "parentId": parent, "timestamp": f"2026-11-02T10:15:{n:02d}.000Z", **kw}


def _msg(eid: str, parent: str | None, n: int, message: dict) -> dict:
    return _entry(eid, parent, n, type="message", message={"timestamp": T + n * 1000, **message})


def _assistant(content: list, **kw) -> dict:
    return {
        "role": "assistant",
        "content": content,
        "api": "anthropic-messages",
        "provider": "anthropic",
        "model": "claude-sonnet-4-5",
        "usage": {"input": 1200, "output": 85, "cacheRead": 900, "cacheWrite": 40, "totalTokens": 2225, "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0}},
        "stopReason": "toolUse",
        **kw,
    }


def main_session() -> list:
    return [
        {"type": "session", "version": 3, "id": SID, "timestamp": "2026-11-02T10:15:00.000Z", "cwd": CWD},
        _entry("m0", None, 0, type="model_change", provider="anthropic", modelId="claude-sonnet-4-5"),
        _msg("u1", "m0", 1, {"role": "user", "content": "Add a retry to the widget client"}),
        _msg(
            "a1",
            "u1",
            2,
            _assistant(
                [
                    {"type": "thinking", "thinking": "Look at the client first.", "thinkingSignature": "sig"},
                    {"type": "text", "text": "Reading the client."},
                    {"type": "toolCall", "id": "toolu_01", "name": "read", "arguments": {"path": "src/client.ts"}},
                ]
            ),
        ),
        _msg("r1", "a1", 3, {"role": "toolResult", "toolCallId": "toolu_01", "toolName": "read", "content": [{"type": "text", "text": "export function fetchWidget() {}"}], "isError": False}),
        # An abandoned branch: the person went back to u1's parent and asked something else.
        _msg("u_old", "m0", 4, {"role": "user", "content": "Actually, rename the client"}),
        _msg("a_old", "u_old", 5, _assistant([{"type": "text", "text": "Renamed."}], stopReason="stop")),
        # The active branch continues from r1.
        _msg("a2", "r1", 6, _assistant([{"type": "toolCall", "id": "toolu_02", "name": "bash", "arguments": {"command": "npm test"}}], model="claude-sonnet-4-5", responseModel="claude-sonnet-4-5-20250929")),
        _msg("r2", "a2", 7, {"role": "toolResult", "toolCallId": "toolu_02", "toolName": "bash", "content": [{"type": "text", "text": "1 failing"}], "isError": True}),
        _msg("b1", "r2", 8, {"role": "bashExecution", "command": "git status", "output": "On branch main", "exitCode": 0, "cancelled": False, "truncated": False}),
        _entry("c1", "b1", 9, type="custom_message", customType="todo", content="Reminder: tests must pass", display=True),
        _msg("u2", "c1", 10, {"role": "user", "content": [{"type": "text", "text": "/review the change"}, {"type": "image", "data": "aGVsbG8=", "mimeType": "image/png"}]}),
        _msg("a3", "u2", 11, _assistant([{"type": "text", "text": "Looks good."}], stopReason="aborted")),
        _entry("i1", "a3", 12, type="session_info", name="Widget retry"),
        "{not json",
    ]


def test_discover_and_parse_active_branch(agent_dir: Path):
    folder = agent_dir / "sessions" / "--work-demo-widget-service--"
    main = _write(folder / f"2026-11-02T10-15-00-000Z_{SID}.jsonl", main_session())
    _write(folder / "2026-11-02T11-00-00-000Z_broken.jsonl", ["not a session", '{"type":"message"}'])

    adapter = PiAgent()
    sources = list(adapter.discover())
    assert {s.key for s in sources} == {f"pi:{SID}", "pi:broken"}
    assert all(s.fingerprint for s in sources)

    assert adapter.parse(folder / "2026-11-02T11-00-00-000Z_broken.jsonl") == []
    [parsed] = adapter.parse(main)
    meta, steps = parsed.meta, parsed.steps
    assert meta["agent"] == "pi" and meta["session_id"] == SID
    assert meta["cwd"] == CWD and meta["title"] == "Widget retry"
    assert meta["started_at"] == S.parse_ts("2026-11-02T10:15:00Z")
    assert meta["model"] == "claude-sonnet-4-5"
    assert meta["parent_session_id"] is None
    assert json.loads(meta["extra"]) == {"version": 3, "off_branch_entries": 2}

    assert [s["kind"] for s in steps] == [
        S.USER_MESSAGE,
        S.REASONING,
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.USER_COMMAND,  # !git status
        S.SYSTEM,
        S.SYSTEM,  # custom_message
        S.USER_COMMAND,  # /review
        S.ASSISTANT_MESSAGE,
        S.SYSTEM,  # aborted
    ]
    texts = [s["text"] for s in steps]
    assert "Actually, rename the client" not in texts and "Renamed." not in texts
    assert steps[0]["prompt_source"] == "human" and steps[0]["timestamp"] == S.parse_ts(T + 1000)
    assert steps[1]["input_tokens"] == 1200 and steps[1]["cache_read_tokens"] == 900 and steps[1]["model"] == "claude-sonnet-4-5"
    assert steps[2]["input_tokens"] is None
    assert json.loads(steps[3]["tool_input"]) == {"path": "src/client.ts"}
    assert steps[3]["tool_call_id"] == steps[4]["tool_call_id"] == "toolu_01"
    assert steps[4]["tool_output"] == "export function fetchWidget() {}" and steps[4]["is_error"] is False
    assert steps[5]["model"] == "claude-sonnet-4-5-20250929"
    assert steps[6]["is_error"] is True and steps[6]["tool_name"] == "bash"
    assert steps[7]["text"] == "!git status" and steps[8]["text"] == "On branch main"
    assert steps[10]["text"] == "/review the change\n[image/png]"
    assert steps[12]["text"] == "turn_aborted"
    assert "thinkingSignature" not in steps[1]["raw"] and json.loads(steps[0]["raw"])["id"] == "u1"
    assert steps[2]["raw"] is None


def test_fork_custom_session_dir_and_v1(tmp_path: Path, agent_dir: Path, monkeypatch):
    custom = tmp_path / "custom-sessions"
    monkeypatch.setenv("PI_CODING_AGENT_SESSION_DIR", str(custom))
    fork = _write(
        custom / f"2026-11-03T09-00-00-000Z_{FORK}.jsonl",
        [
            {"type": "session", "version": 3, "id": FORK, "timestamp": "2026-11-03T09:00:00.000Z", "cwd": CWD, "parentSession": f"/x/2026-11-02T10-15-00-000Z_{SID}.jsonl"},
            _msg("u1", None, 1, {"role": "user", "content": "Try the other approach"}),
            _msg("a1", "u1", 2, _assistant([{"type": "text", "text": "Done."}], stopReason="error", errorMessage="overloaded")),
        ],
    )
    # Version 1: no ids, no version, linear.
    v1 = _write(
        agent_dir / "sessions" / "--old--" / "2025-01-01T00-00-00-000Z_old1.jsonl",
        [
            {"type": "session", "id": "old1", "timestamp": "2025-01-01T00:00:00.000Z", "cwd": ""},
            {"type": "message", "timestamp": "2025-01-01T00:00:01.000Z", "message": {"role": "user", "content": "hi", "timestamp": 1735689601000}},
            {"type": "message", "timestamp": "2025-01-01T00:00:02.000Z", "message": {"role": "hookMessage", "content": "x"}},
            {"type": "message", "timestamp": "2025-01-01T00:00:03.000Z", "message": _assistant([{"type": "text", "text": "hello"}], stopReason="stop")},
        ],
    )
    keys = {s.key for s in PiAgent().discover()}
    assert keys == {f"pi:{FORK}", "pi:old1"}

    [p] = PiAgent().parse(fork)
    assert p.meta["parent_session_id"] is None
    assert json.loads(p.meta["extra"])["forked_from"] == SID
    assert [s["kind"] for s in p.steps] == [S.USER_MESSAGE, S.ASSISTANT_MESSAGE, S.SYSTEM]
    assert p.steps[2]["is_error"] is True and p.steps[2]["text"] == "overloaded"

    [old] = PiAgent().parse(v1)
    assert old.meta["cwd"] is None and old.meta["title"] is None
    assert [s["text"] for s in old.steps] == ["hi", "hello"]


def test_missing_root(agent_dir: Path):
    assert list(PiAgent().discover()) == []
