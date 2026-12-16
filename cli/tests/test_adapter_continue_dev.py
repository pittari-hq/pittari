"""Continue adapter tests. Fixtures are synthetic sessions in the real layout:
``<global dir>/sessions/<id>.json`` plus the IDE's ``sessions/sessions.json`` index."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters.continue_dev import ContinueDev

IDE = "7f3c2a1b-0d9e-4f8a-b6c5-4d3e2f1a0b9c"
CLI = "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"
T = 1765271700000


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.delenv("CONTINUE_DATA_DIR", raising=False)
    monkeypatch.setenv("CONTINUE_GLOBAL_DIR", str(tmp_path / "continue"))
    (tmp_path / "continue" / "sessions").mkdir(parents=True)
    return tmp_path / "continue"


def _write(path: Path, data) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _ide_session() -> dict:
    return {
        "sessionId": IDE,
        "title": "Add a retry to the widget client",
        "workspaceDirectory": "file:///work/demo/widget%20service",
        "mode": "agent",
        "chatModelTitle": "Claude Sonnet 4.5",
        "usage": {"totalCost": 0.03, "promptTokens": 1, "completionTokens": 1},
        "history": [
            {
                "message": {"role": "user", "content": [{"type": "text", "text": "Add a retry to the widget client"}, {"type": "imageUrl", "imageUrl": {"url": "data:image/png;base64,AAAA"}}]},
                "contextItems": [{"name": "client.py", "description": "src/client.py", "content": "```src/client.py\ndef fetch(): ...\n```", "id": {"providerTitle": "file", "itemId": "x"}}],
            },
            {
                "message": {
                    "role": "assistant",
                    "content": "I'll run the tests first.",
                    "toolCalls": [{"id": "call_1", "type": "function", "function": {"name": "run_terminal_command", "arguments": '{"command": "pytest -q"}'}}],
                    "usage": {"promptTokens": 1200, "completionTokens": 80, "promptTokensDetails": {"cachedTokens": 300, "cacheWriteTokens": 50}, "completionTokensDetails": {"reasoningTokens": 40}},
                },
                "contextItems": [],
                "reasoning": {"active": False, "text": "Check the tests.", "startAt": T + 1000, "endAt": T + 1500},
                "promptLogs": [{"modelTitle": "Claude Opus 4.1", "modelProvider": "anthropic", "prompt": "...", "completion": "..."}],
                "toolCallStates": [{"toolCallId": "call_1", "toolCall": {"id": "call_1", "type": "function", "function": {"name": "run_terminal_command", "arguments": "{}"}}, "status": "errored", "parsedArgs": {}}],
            },
            {"message": {"role": "tool", "content": "1 failed", "toolCallId": "call_1"}, "contextItems": []},
            {"message": {"role": "thinking", "content": "Use the backoff helper."}, "contextItems": []},
            {"message": {"role": "assistant", "content": [{"type": "text", "text": "Done. Added a retry with backoff."}]}, "contextItems": [], "conversationSummary": "The user asked for a retry."},
            {"message": {"role": "user", "content": "/share"}, "contextItems": []},
            {"message": {"role": "user", "content": "No, don't sleep. Use the existing backoff helper."}, "contextItems": []},
            {"message": {"role": "system", "content": "You are a helpful assistant."}, "contextItems": []},
            "not an item",
        ],
    }


def test_ide_session(home: Path):
    _write(home / "sessions" / f"{IDE}.json", _ide_session())
    _write(home / "sessions" / "sessions.json", [{"sessionId": IDE, "title": "Add a retry", "dateCreated": str(T), "workspaceDirectory": "file:///work/demo/widget%20service"}])
    ad = ContinueDev()
    (src,) = list(ad.discover())
    assert src.key == f"continue:{IDE}" and src.path == home / "sessions" / f"{IDE}.json"

    (p,) = ad.parse(src.path)
    meta, steps = p.meta, p.steps
    assert meta["agent"] == "continue" and meta["session_id"] == IDE
    assert meta["cwd"] == "/work/demo/widget service" and meta["title"] == "Add a retry to the widget client"
    assert meta["started_at"] == S.parse_ts(T) and meta["model"] == "Claude Sonnet 4.5"
    assert json.loads(meta["extra"]) == {"mode": "agent", "total_cost": 0.03}
    assert [s["kind"] for s in steps] == [
        S.USER_MESSAGE, S.SYSTEM,
        S.REASONING, S.ASSISTANT_MESSAGE, S.TOOL_CALL,
        S.TOOL_RESULT,
        S.REASONING,
        S.ASSISTANT_MESSAGE, S.SYSTEM,
        S.USER_COMMAND, S.USER_MESSAGE,
        S.SYSTEM,
    ]  # fmt: skip
    assert steps[0]["text"] == "Add a retry to the widget client\n[image]" and steps[0]["prompt_source"] == "human"
    assert steps[0]["timestamp"] == S.parse_ts(T)
    assert steps[1]["text"] == "```src/client.py\ndef fetch(): ...\n```"  # the name is already in the content
    r = steps[2]
    assert r["text"] == "Check the tests." and r["timestamp"] == S.parse_ts(T + 1000) and r["model"] == "Claude Opus 4.1"
    assert (r["input_tokens"], r["output_tokens"], r["cache_read_tokens"], r["cache_write_tokens"], r["reasoning_tokens"]) == (1200, 80, 300, 50, 40)
    assert steps[3]["input_tokens"] is None and steps[3]["timestamp"] == S.parse_ts(T + 1500)
    call, res = steps[4], steps[5]
    assert call["tool_name"] == "run_terminal_command" and json.loads(call["tool_input"]) == {"command": "pytest -q"}
    assert res["tool_call_id"] == "call_1" and res["tool_name"] == "run_terminal_command"
    assert res["tool_output"] == "1 failed" and res["is_error"] is True
    assert steps[8]["text"] == "The user asked for a retry."
    assert steps[9]["text"] == "/share"
    assert steps[0]["raw"] is not None

    S.assign_sequence(steps)
    row = S.finalize_session(meta, steps, S.build_turns(IDE, "continue", steps))
    assert row["num_human_prompts"] == 2 and row["num_tool_errors"] == 1 and row["num_correction_turns"] == 1


def test_cli_session_results_on_tool_states(home: Path):
    session = {
        "sessionId": CLI,
        "title": "Untitled Session",
        "workspaceDirectory": "/work/demo/cli-tool",
        "history": [
            {"message": {"role": "user", "content": "list the files"}, "contextItems": []},
            {
                "message": {"role": "assistant", "content": "", "toolCalls": [
                    {"id": "t1", "type": "function", "function": {"name": "List", "arguments": '{"dirpath": "."}'}},
                    {"id": "t2", "type": "function", "function": {"name": "Bash", "arguments": '{"command": "rm -rf build"}'}},
                    {"id": "t3", "type": "function", "function": {"name": "Read", "arguments": "{}"}},
                ], "usage": {"promptTokens": 10, "completionTokens": 5}},
                "contextItems": [],
                "toolCallStates": [
                    {"toolCallId": "t1", "toolCall": {}, "status": "done", "parsedArgs": {}, "output": [{"name": "List", "description": "", "content": "main.py\nREADME.md"}]},
                    {"toolCallId": "t2", "toolCall": {}, "status": "canceled", "parsedArgs": {}},
                    {"toolCallId": "t3", "toolCall": {}, "status": "generated", "parsedArgs": {}},
                ],
            },
        ],
    }  # fmt: skip
    p = _write(home / "sessions" / f"{CLI}.json", session)
    (parsed,) = ContinueDev().parse(p)
    meta, steps = parsed.meta, parsed.steps
    assert meta["cwd"] == "/work/demo/cli-tool" and meta["title"] is None and meta["model"] is None
    assert [s["kind"] for s in steps] == [S.USER_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT, S.TOOL_CALL, S.TOOL_RESULT, S.TOOL_CALL]
    assert steps[1]["input_tokens"] == 10 and steps[3]["input_tokens"] is None
    assert steps[2]["tool_output"] == "List\nmain.py\nREADME.md" and steps[2]["is_error"] is False
    assert steps[4]["tool_output"] == "[rejected by user]" and steps[4]["is_error"] is True
    # no index entry: the CLI dates sessions by file creation time
    assert meta["started_at"] is None or meta["started_at"].year >= 2024


def test_remote_and_windows_workspaces(home: Path):
    for sid, ws in (("a", "vscode-remote://ssh-remote%2Bbox/home/dev/app"), ("b", "file:///c%3A/Users/dev/app")):
        s = {"sessionId": sid, "title": "t", "workspaceDirectory": ws, "history": [{"message": {"role": "user", "content": "hi"}, "contextItems": []}]}
        _write(home / "sessions" / f"{sid}.json", s)
    ad = ContinueDev()
    a = ad.parse(home / "sessions" / "a.json")[0].meta
    assert a["cwd"] == "/home/dev/app" and json.loads(a["extra"])["workspace_uri"].startswith("vscode-remote://")
    assert ad.parse(home / "sessions" / "b.json")[0].meta["cwd"] == "c:/Users/dev/app"


def test_malformed_files_are_skipped(home: Path):
    sessions = home / "sessions"
    (sessions / "broken.json").write_text("{nope")
    _write(sessions / "list.json", [1, 2])
    _write(sessions / "nohistory.json", {"sessionId": "x"})
    _write(sessions / "empty.json", {"sessionId": "e", "history": [{"message": {"role": "user", "content": "  "}}, {"message": None}, {"message": {"role": "assistant", "content": 5, "toolCalls": "x"}}]})
    (sessions / "sessions.json").write_text("not json")
    ad = ContinueDev()
    srcs = {s.key: s for s in ad.discover()}
    assert set(srcs) == {"continue:broken", "continue:list", "continue:nohistory", "continue:empty"}
    assert all(ad.parse(s.path) == [] for s in srcs.values())
    assert ad.parse(home / "missing.json") == []

    before = srcs["continue:empty"].fingerprint
    _write(sessions / "empty.json", {"sessionId": "e", "history": [{"message": {"role": "user", "content": "hello"}}]})
    after = {s.key: s for s in ad.discover()}["continue:empty"]
    assert after.fingerprint != before and ad.parse(after.path)[0].steps[0]["text"] == "hello"


def test_data_dir_override_and_missing_dir(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CONTINUE_GLOBAL_DIR", str(tmp_path / "nope"))
    monkeypatch.delenv("CONTINUE_DATA_DIR", raising=False)
    assert list(ContinueDev().discover()) == []
    other = tmp_path / "ours"
    (other / "sessions").mkdir(parents=True)
    _write(other / "sessions" / "s1.json", {"sessionId": "s1", "history": [{"message": {"role": "user", "content": "hi"}}]})
    monkeypatch.setenv("CONTINUE_DATA_DIR", str(other))
    assert [s.key for s in ContinueDev().discover()] == ["continue:s1"]
