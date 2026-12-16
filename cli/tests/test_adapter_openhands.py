"""OpenHands adapter tests. Conversation folders are laid out the way the OpenHands Software
Agent SDK (v1.68.0) persists them: ``base_state.json`` plus ``events/event-NNNNN-<id>.json``,
each event a pydantic model dump tagged by ``kind``. All content is made up."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters.openhands import OpenHands

CONV = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
SUB = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
CANVAS = "c0ffee00c0ffee00c0ffee00c0ffee00"
LEGACY = "1e9ac7000000400080000000000000aa"


def _text(t: str) -> dict:
    return {"cache_prompt": False, "type": "text", "text": t}


def _eid(n: int, tag: str = "0") -> str:
    return f"{tag * 8}-0000-4000-8000-{n:012d}"


def _write(conv: Path, events: list[dict], state: dict | None = None, meta: dict | None = None) -> Path:
    (conv / "events").mkdir(parents=True)
    for i, e in enumerate(events):
        (conv / "events" / f"event-{i:05d}-{e['id']}.json").write_text(json.dumps(e), encoding="utf-8")
    if state is not None:
        (conv / "base_state.json").write_text(json.dumps(state), encoding="utf-8")
    if meta is not None:
        (conv / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return conv


def _state(cid: str, leaf: str | None, model: str = "anthropic/claude-sonnet-4-5-20250929", usages: list | None = None) -> dict:
    return {
        "id": f"{cid[:8]}-{cid[8:12]}-{cid[12:16]}-{cid[16:20]}-{cid[20:]}",
        "agent": {"kind": "Agent", "llm": {"model": model, "usage_id": "agent", "api_key": "**********"}, "tools": [{"name": "terminal"}]},
        "workspace": {"kind": "LocalWorkspace", "working_dir": "/work/acme/api"},
        "persistence_dir": f"/home/dev/.openhands/conversations/{cid}",
        "execution_status": "finished",
        "leaf_event_id": leaf,
        "stats": {"usage_to_metrics": {"agent": {"model_name": model, "accumulated_cost": 0.01, "token_usages": usages or []}}},
    }


def _main_events() -> list[dict]:
    e = _eid
    return [
        {"kind": "SystemPromptEvent", "id": e(0), "timestamp": "2026-11-05T09:00:00.000001", "source": "agent",
         "system_prompt": _text("You are OpenHands agent..."), "tools": [{"name": "terminal"}]},
        {"kind": "MessageEvent", "id": e(1), "timestamp": "2026-11-05T09:00:01.000000", "source": "user", "parent_id": e(0),
         "llm_message": {"role": "user", "content": [_text("Make the flaky retry test pass")]},
         "activated_skills": ["testing"], "extended_content": [_text("<EXTRA_INFO>repo uses pytest</EXTRA_INFO>")]},
        {"kind": "ActionEvent", "id": e(2), "timestamp": "2026-11-05T09:00:05.000000", "source": "agent", "parent_id": e(1),
         "thought": [_text("I'll run the test first.")], "reasoning_content": "Check the backoff.",
         "thinking_blocks": [{"type": "thinking", "thinking": "Check the backoff.", "signature": "s"}],
         "action": {"kind": "TerminalAction", "command": "pytest tests/test_retry.py -q", "is_input": False},
         "tool_name": "terminal", "tool_call_id": "toolu_01",
         "tool_call": {"id": "toolu_01", "name": "terminal", "arguments": "{\"command\": \"pytest tests/test_retry.py -q\"}", "origin": "completion"},
         "llm_response_id": "resp_1", "security_risk": "LOW"},
        {"kind": "ActionEvent", "id": e(3), "timestamp": "2026-11-05T09:00:05.000100", "source": "agent", "parent_id": e(2),
         "thought": [], "action": {"kind": "FileEditorAction", "command": "view", "path": "/work/acme/api/retry.py"},
         "tool_name": "file_editor", "tool_call_id": "toolu_02",
         "tool_call": {"id": "toolu_02", "name": "file_editor", "arguments": "{\"command\": \"view\", \"path\": \"/work/acme/api/retry.py\"}", "origin": "completion"},
         "llm_response_id": "resp_1"},
        {"kind": "ObservationEvent", "id": e(4), "timestamp": "2026-11-05T09:00:09.000000", "source": "environment", "parent_id": e(3),
         "tool_name": "terminal", "tool_call_id": "toolu_01", "action_id": e(2),
         "observation": {"kind": "TerminalObservation", "content": [_text("1 failed in 0.20s")], "is_error": False, "exit_code": 1, "command": "pytest tests/test_retry.py -q"}},
        {"kind": "AgentErrorEvent", "id": e(5), "timestamp": "2026-11-05T09:00:09.500000", "source": "agent", "parent_id": e(4),
         "tool_name": "file_editor", "tool_call_id": "toolu_02", "error": "File not found: /work/acme/api/retry.py"},
        # An abandoned branch: the user edited history and continued from e(5) instead.
        {"kind": "MessageEvent", "id": e(6), "timestamp": "2026-11-05T09:01:00.000000", "source": "user", "parent_id": e(5),
         "llm_message": {"role": "user", "content": [_text("never mind, stop")]}},
        {"kind": "ConversationStateUpdateEvent", "id": e(7), "timestamp": "2026-11-05T09:01:01.000000", "source": "environment", "key": "execution_status", "value": "running"},
        {"kind": "MessageEvent", "id": e(8), "timestamp": "2026-11-05T09:02:00.000000", "source": "user", "parent_id": e(5),
         "llm_message": {"role": "user", "content": [_text("The file is src/retry.py"), {"type": "image", "image_urls": ["data:image/png;base64,AAAA"]}]}},
        {"kind": "ActionEvent", "id": e(9), "timestamp": "2026-11-05T09:02:04.000000", "source": "agent", "parent_id": e(8),
         "thought": [_text("Spawning a helper to find callers.")],
         "action": {"kind": "TaskAction", "prompt": "Find callers of retry()"}, "tool_name": "task", "tool_call_id": "toolu_03",
         "tool_call": {"id": "toolu_03", "name": "task", "arguments": "{\"prompt\": \"Find callers of retry()\"}", "origin": "completion"},
         "llm_response_id": "resp_2"},
        {"kind": "UserRejectObservation", "id": e(10), "timestamp": "2026-11-05T09:02:06.000000", "source": "user", "parent_id": e(9),
         "tool_name": "task", "tool_call_id": "toolu_03", "action_id": e(9), "rejection_reason": "not now", "rejection_source": "user"},
        {"kind": "PauseEvent", "id": e(11), "timestamp": "2026-11-05T09:02:07.000000", "source": "user", "parent_id": e(10)},
        {"kind": "CondensationSummaryEvent", "id": e(12), "timestamp": "2026-11-05T09:03:00.000000", "source": "environment", "parent_id": e(11),
         "summary": "User wants the retry test fixed; file is src/retry.py."},
        {"kind": "MessageEvent", "id": e(13), "timestamp": "2026-11-05T09:03:05.000000", "source": "agent", "parent_id": e(12),
         "llm_message": {"role": "assistant", "content": [_text("Fixed the backoff; the test passes now.")], "reasoning_content": "Done."},
         "llm_response_id": "resp_3"},
        {"kind": "ActionEvent", "id": e(14), "timestamp": "2026-11-05T09:03:06.000000", "source": "agent", "parent_id": e(13),
         "thought": [], "action": {"kind": "FinishAction", "message": "All done: the retry test passes."},
         "tool_name": "finish", "tool_call_id": "toolu_04",
         "tool_call": {"id": "toolu_04", "name": "finish", "arguments": "{\"message\": \"All done: the retry test passes.\"}", "origin": "completion"},
         "llm_response_id": "resp_4"},
    ]


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    for var in ("OPENHANDS_PERSISTENCE_DIR", "OPENHANDS_CONVERSATIONS_DIR", "OH_CONVERSATIONS_PATH"):
        monkeypatch.delenv(var, raising=False)
    root = tmp_path / "openhands"
    monkeypatch.setenv("OPENHANDS_DATA_DIR", str(root))
    usages = [
        {"model": "claude-sonnet-4-5-20250929", "prompt_tokens": 5200, "completion_tokens": 310, "cache_read_tokens": 4800, "cache_write_tokens": 120, "reasoning_tokens": 40, "response_id": "resp_1"},
        {"model": "claude-sonnet-4-5-20250929", "prompt_tokens": 6100, "completion_tokens": 90, "response_id": "resp_3"},
    ]
    conv = _write(root / "conversations" / CONV, _main_events(), _state(CONV, _eid(14), usages=usages))
    sub_events = [
        {"kind": "MessageEvent", "id": _eid(1, "b"), "timestamp": "2026-11-05T09:02:05.000000", "source": "user",
         "llm_message": {"role": "user", "content": [_text("Find callers of retry()")]}},
        {"kind": "MessageEvent", "id": _eid(2, "b"), "timestamp": "2026-11-05T09:02:06.000000", "source": "agent", "parent_id": _eid(1, "b"),
         "llm_message": {"role": "assistant", "content": [_text("fetch.py and sync.py")]}, "llm_response_id": "sub_resp"},
    ]
    _write(conv / "subagents" / SUB, sub_events, _state(SUB, _eid(2, "b"), model="openai/gpt-5-mini"))
    canvas_events = [
        {"kind": "MessageEvent", "id": _eid(1, "c"), "timestamp": "2026-11-06T12:00:00.000000", "source": "user",
         "llm_message": {"role": "user", "content": [_text("Summarize open PRs")]}},
        {"kind": "ACPToolCallEvent", "id": _eid(2, "c"), "timestamp": "2026-11-06T12:00:02.000000", "source": "agent", "parent_id": _eid(1, "c"),
         "tool_call_id": "acp_1", "title": "gh pr list", "status": "in_progress", "tool_kind": "execute", "raw_input": {"command": "gh pr list"}},
        {"kind": "ACPToolCallEvent", "id": _eid(3, "c"), "timestamp": "2026-11-06T12:00:04.000000", "source": "agent", "parent_id": _eid(2, "c"),
         "tool_call_id": "acp_1", "title": "gh pr list", "status": "completed", "tool_kind": "execute", "raw_output": "#12 Fix retry", "is_error": False},
        {"kind": "MessageEvent", "id": _eid(4, "c"), "timestamp": "2026-11-06T12:00:05.000000", "source": "agent", "parent_id": _eid(3, "c"),
         "llm_message": {"role": "assistant", "content": [_text("One open PR: #12.")]}},
    ]
    _write(root / "agent-canvas" / "conversations" / CANVAS, canvas_events, _state(CANVAS, None),
           meta={"id": CANVAS, "title": "Open PRs", "created_at": "2026-11-06T11:59:59Z", "updated_at": "2026-11-06T12:00:05Z"})
    legacy_events = [  # an older SDK: no parent_id, no base_state HEAD
        {"kind": "MessageEvent", "id": _eid(1, "d"), "timestamp": "2026-01-02T08:00:00", "source": "user",
         "llm_message": {"role": "user", "content": [_text("hello")]}},
        {"kind": "MessageEvent", "id": _eid(2, "d"), "timestamp": "2026-01-02T08:00:03", "source": "agent",
         "llm_message": {"role": "assistant", "content": [_text("Hi! What should I work on?")]}},
    ]
    _write(root / "conversations" / LEGACY, legacy_events, state=None)
    broken = root / "conversations" / "deadbeefdeadbeefdeadbeefdeadbeef"
    (broken / "events").mkdir(parents=True)
    (broken / "events" / "event-00000-deadbeef-0000.json").write_text("{not json", encoding="utf-8")
    (broken / "base_state.json").write_text("[]", encoding="utf-8")
    (root / "conversations" / "not-a-conversation").mkdir()
    return root


def _sources() -> dict:
    return {s.key: s for s in OpenHands().discover()}


def test_discover(home: Path):
    srcs = _sources()
    assert set(srcs) == {f"openhands:{x}" for x in (CONV, SUB, CANVAS, LEGACY, "deadbeefdeadbeefdeadbeefdeadbeef")}
    assert OpenHands().parse(srcs["openhands:deadbeefdeadbeefdeadbeefdeadbeef"].path) == []


def test_fingerprint_changes_when_events_are_added(home: Path):
    before = _sources()[f"openhands:{LEGACY}"].fingerprint
    events = home / "conversations" / LEGACY / "events"
    st = events.stat()
    (events / f"event-00002-{_eid(3, 'd')}.json").write_text(json.dumps({"kind": "PauseEvent", "id": _eid(3, "d"), "source": "user"}))
    os.utime(events, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert _sources()[f"openhands:{LEGACY}"].fingerprint != before


def test_main_conversation(home: Path):
    [p] = OpenHands().parse(_sources()[f"openhands:{CONV}"].path)
    m = p.meta
    assert m["agent"] == "openhands" and m["session_id"] == CONV
    assert m["cwd"] == "/work/acme/api"
    assert m["model"] == "anthropic/claude-sonnet-4-5-20250929"
    assert m["parent_session_id"] is None and m["title"] is None
    local = dt.datetime(2026, 11, 5, 9, 0, 0, 1).astimezone().astimezone(dt.timezone.utc)
    assert m["started_at"] == local  # naive event times are local times

    kinds = [s["kind"] for s in p.steps]
    assert kinds == [
        S.USER_MESSAGE, S.SYSTEM,  # prompt, skill context
        S.REASONING, S.ASSISTANT_MESSAGE, S.TOOL_CALL,  # first action of the response
        S.TOOL_CALL,  # second action of the same response
        S.TOOL_RESULT, S.TOOL_RESULT,  # observation, tool error
        S.USER_MESSAGE,  # the active branch skips "never mind, stop"
        S.ASSISTANT_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT,  # task call, rejected
        S.SYSTEM, S.SYSTEM,  # paused, condensation summary
        S.REASONING, S.ASSISTANT_MESSAGE,
        S.TOOL_CALL, S.ASSISTANT_MESSAGE,  # finish and its message
    ]
    prompt = p.steps[0]
    assert prompt["text"] == "Make the flaky retry test pass" and prompt["prompt_source"] == "human" and prompt["raw"]
    assert "repo uses pytest" in p.steps[1]["text"]

    think = p.steps[2]
    assert think["text"] == "Check the backoff."  # reasoning_content and the thinking block are the same text
    assert (think["input_tokens"], think["output_tokens"], think["cache_read_tokens"], think["cache_write_tokens"], think["reasoning_tokens"]) == (5200, 310, 4800, 120, 40)
    assert think["model"] == "claude-sonnet-4-5-20250929"
    assert p.steps[5]["input_tokens"] is None  # same response, counted once

    call = p.steps[4]
    assert call["tool_name"] == "terminal" and call["tool_call_id"] == "toolu_01"
    assert json.loads(call["tool_input"]) == {"command": "pytest tests/test_retry.py -q"}
    assert p.steps[6]["tool_output"] == "1 failed in 0.20s" and p.steps[6]["is_error"] is False
    assert p.steps[7]["tool_call_id"] == "toolu_02" and p.steps[7]["is_error"] is True

    assert p.steps[8]["text"] == "The file is src/retry.py[image]"
    assert p.steps[11]["tool_output"].startswith("[rejected by user]")
    assert p.steps[12]["text"] == "turn_aborted"
    assert p.steps[13]["text"].startswith("User wants the retry test fixed")
    assert p.steps[14]["input_tokens"] == 6100
    assert p.steps[-1]["text"] == "All done: the retry test passes."
    assert all("never mind" not in (s["text"] or "") for s in p.steps)


def test_subagent(home: Path):
    [p] = OpenHands().parse(_sources()[f"openhands:{SUB}"].path)
    assert p.meta["parent_session_id"] == CONV
    assert p.meta["model"] == "openai/gpt-5-mini"
    assert p.steps[0]["prompt_source"] == "subagent"
    assert [s["kind"] for s in p.steps] == [S.USER_MESSAGE, S.ASSISTANT_MESSAGE]


def test_agent_canvas_conversation(home: Path):
    [p] = OpenHands().parse(_sources()[f"openhands:{CANVAS}"].path)
    assert p.meta["title"] == "Open PRs"
    assert p.meta["started_at"] == S.parse_ts("2026-11-06T11:59:59Z")
    assert json.loads(p.meta["extra"])["store"] == "agent-canvas"
    assert [s["kind"] for s in p.steps] == [S.USER_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT, S.ASSISTANT_MESSAGE]
    call, res = p.steps[1], p.steps[2]
    assert call["tool_name"] == "execute" and json.loads(call["tool_input"]) == {"command": "gh pr list"}
    assert res["tool_call_id"] == "acp_1" and res["tool_output"] == "#12 Fix retry"


def test_legacy_linear_conversation(home: Path):
    [p] = OpenHands().parse(_sources()[f"openhands:{LEGACY}"].path)
    assert [s["text"] for s in p.steps] == ["hello", "Hi! What should I work on?"]
    assert p.meta["cwd"] is None


def test_tool_env_vars(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("OPENHANDS_DATA_DIR", raising=False)
    monkeypatch.setenv("OPENHANDS_PERSISTENCE_DIR", str(tmp_path / "unused-home"))
    monkeypatch.setenv("OPENHANDS_CONVERSATIONS_DIR", str(tmp_path / "cli-convs"))
    monkeypatch.setenv("OH_CONVERSATIONS_PATH", str(tmp_path / "canvas-convs"))
    _write(tmp_path / "cli-convs" / LEGACY, [{"kind": "MessageEvent", "id": _eid(1, "e"), "timestamp": "2026-01-02T08:00:00", "source": "user",
                                             "llm_message": {"role": "user", "content": [_text("hi")]}}])
    assert [s.key for s in OpenHands().discover()] == [f"openhands:{LEGACY}"]


def test_missing_root(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENHANDS_DATA_DIR", str(tmp_path / "nowhere"))
    assert list(OpenHands().discover()) == []
