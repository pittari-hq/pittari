"""GitHub Copilot adapter tests (VS Code chat sessions and the Copilot CLI).

Fixtures are synthetic content in the real on-disk shapes: VS Code's flat ``.json`` sessions and
``.jsonl`` mutation logs (kinds 0-3), ``workspace.json`` and the ``state.vscdb`` title index; the CLI's
``session-state/<id>/events.jsonl`` + ``workspace.yaml``, the flat ``session-state/<id>.jsonl`` and the
``history-session-state`` JSON of its first releases.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters.copilot import CopilotCli, CopilotVSCode

SID_A = "5f0c2b1e-7a3d-4c55-9e61-0b8a7d2c4f10"
SID_B = "9a1d4e77-2c0b-4f3a-8d6e-3e5b1c2a9f20"
SID_C = "c3e8f9a0-1b2c-4d5e-8f70-a1b2c3d4e5f6"
SID_BAD = "deadbeef-0000-4000-8000-000000000000"
T0 = 1765000000000  # ms


def _lines(path: Path, entries: list) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(e if isinstance(e, str) else json.dumps(e) for e in entries) + "\n", encoding="utf-8")
    return path


def _write_json(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------------------------------------
# VS Code
# ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def vscode(tmp_path: Path, monkeypatch) -> dict[str, Path]:
    code = tmp_path / "apps" / "Code" / "User"
    insiders = tmp_path / "apps" / "Code - Insiders" / "User"
    monkeypatch.setenv("COPILOT_VSCODE_USER_DIR", os.pathsep.join([str(code), str(insiders)]))
    return {"code": code, "insiders": insiders}


def _agent_request() -> dict:
    """An agent-mode request as VS Code 1.152 serializes it."""
    return {
        "requestId": "request_1",
        "timestamp": T0,
        "message": {"text": "Fix the failing test in parser.py", "parts": [{"kind": "text", "text": "Fix the failing test in parser.py"}]},
        "variableData": {"variables": []},
        "modelId": "copilot/claude-sonnet-4.5",
        "responseId": "response_1",
        "responseTimestamp": T0 + 500,
        "promptTokens": 1200,
        "completionTokens": 340,
        "agent": {"id": "github.copilot.editsAgent", "name": "agent"},
        "response": [
            {"kind": "thinking", "value": "The parser drops ", "id": "th1"},
            {"kind": "thinking", "value": ["trailing commas."], "id": "th1"},
            {"value": "Let me run the tests first.", "supportThemeIcons": False},
            {
                "kind": "toolInvocationSerialized",
                "toolId": "run_in_terminal",
                "toolCallId": "toolu_01",
                "invocationMessage": "Running `pytest`",
                "pastTenseMessage": "Ran `pytest`",
                "isConfirmed": {"type": 4},
                "isComplete": True,
                "source": {"type": "internal"},
                "startedAt": T0 + 600,
                "completedAt": T0 + 2600,
                "toolSpecificData": {
                    "kind": "terminal",
                    "commandLine": {"original": "pytest tests/test_parser.py"},
                    "language": "sh",
                    "terminalCommandOutput": {"text": "1 failed"},
                    "terminalCommandState": {"exitCode": 1},
                },
            },
            {"kind": "codeblockUri", "uri": {"$mid": 1, "scheme": "file", "path": "/work/demo/parser.py"}},
            {"value": "The bug is in "},
            {"kind": "inlineReference", "inlineReference": {"$mid": 1, "scheme": "file", "path": "/work/demo/parser.py"}},
            {"value": ". Reading it now."},
            {
                "kind": "toolInvocationSerialized",
                "toolId": "copilot_readFile",
                "toolCallId": "toolu_02",
                "invocationMessage": "Reading parser.py",
                "pastTenseMessage": "Read parser.py, lines 1 to 40",
                "isConfirmed": {"type": 1},
                "isComplete": True,
                "startedAt": T0 + 2700,
                "completedAt": T0 + 2800,
            },
            {
                "kind": "toolInvocationSerialized",
                "toolId": "runSubagent",
                "toolCallId": "toolu_03",
                "invocationMessage": "Searching for callers",
                "pastTenseMessage": "Searched for callers",
                "isConfirmed": {"type": 1},
                "isComplete": True,
                "startedAt": T0 + 3000,
                "completedAt": T0 + 5000,
                "toolSpecificData": {
                    "kind": "subagent",
                    "description": "Find callers of parse_list",
                    "agentName": "explore",
                    "prompt": "List every caller of parse_list",
                    "result": "Two callers: cli.py and api.py",
                    "modelId": "copilot/gpt-5-mini",
                },
            },
            {
                "kind": "toolInvocationSerialized",
                "toolId": "copilot_searchCodebase",
                "toolCallId": "toolu_sub1",
                "subAgentInvocationId": "toolu_03",
                "invocationMessage": "Searching",
                "pastTenseMessage": "Searched for parse_list, 2 results",
                "isConfirmed": {"type": 1},
                "isComplete": True,
                "startedAt": T0 + 3500,
                "completedAt": T0 + 3600,
                "resultDetails": {"input": "{\"query\": \"parse_list\"}", "output": [{"type": "embed", "isText": True, "value": "cli.py:12\napi.py:40"}]},
            },
            {
                "kind": "toolInvocationSerialized",
                "toolId": "run_in_terminal",
                "toolCallId": "toolu_04",
                "invocationMessage": "Running `rm -rf build`",
                "isConfirmed": {"type": 0, "source": "user"},
                "isComplete": True,
                "startedAt": T0 + 5100,
                "toolSpecificData": {"kind": "terminal", "commandLine": {"original": "rm -rf build"}, "language": "sh"},
            },
            {"kind": "textEditGroup", "uri": {"$mid": 1, "scheme": "file", "path": "/work/demo/parser.py"}, "edits": [[{"text": "x", "range": {}}]], "done": True},
            {"value": "Fixed: trailing commas are now accepted."},
        ],
        "result": {
            "timings": {"firstProgress": 300, "totalElapsed": 6000},
            "metadata": {
                "modelMessageId": "m1",
                "responseId": "r1",
                "sessionId": "s1",
                "agentId": "github.copilot.editsAgent",
                "resolvedModel": "claude-sonnet-4.5",
                "toolCallRounds": [
                    {"id": "round1", "response": "Let me run the tests first.", "toolInputRetry": 0, "timestamp": T0 + 550,
                     "toolCalls": [{"id": "toolu_01__vscode-1", "name": "run_in_terminal", "arguments": "{\"command\": \"pytest tests/test_parser.py\", \"isBackground\": false}"}]},
                    {"id": "round2", "response": "", "toolInputRetry": 0,
                     "toolCalls": [{"id": "toolu_02__vscode-2", "name": "read_file", "arguments": "{\"filePath\": \"/work/demo/parser.py\", \"startLine\": 1, \"endLine\": 40}"}]},
                    {"id": "round3", "response": "Fixed: trailing commas are now accepted.", "toolInputRetry": 0, "toolCalls": []},
                ],
                "toolCallResults": {
                    "toolu_01__vscode-1": {"$mid": 20, "content": [{"$mid": 21, "value": "FAILED tests/test_parser.py::test_trailing_comma"}]},
                    "toolu_02__vscode-2": {"$mid": 20, "content": [{"$mid": 22, "value": {"node": {"type": 1, "ctor": 2, "children": [
                        {"type": 2, "text": "def parse_list(s):"},
                        {"type": 2, "text": "    return s.split(',')", "lineBreakBefore": True},
                    ]}}}]},
                },
            },
        },
        "modelState": {"value": 1, "completedAt": T0 + 6000},
    }


def _write_vscode(v: dict[str, Path]) -> dict[str, Path]:
    code, insiders = v["code"], v["insiders"]
    ws = code / "workspaceStorage" / "a1b2c3d4"
    _write_json(ws / "workspace.json", {"folder": "file:///work/demo/widget%20service"})
    with closing(sqlite3.connect(ws / "state.vscdb")) as c:
        c.execute("create table ItemTable (key text unique on conflict replace, value blob)")
        index = {"version": 1, "entries": {SID_A: {"sessionId": SID_A, "title": "Fix trailing comma parsing", "lastMessageDate": T0}}}
        c.execute("insert into ItemTable values (?, ?)", ("chat.ChatSessionStore.index", json.dumps(index)))
        c.commit()

    # A: the >= 1.109 mutation log. Initial state, then a second request pushed and updated.
    first = _agent_request()
    initial = {
        "version": 3, "creationDate": T0 - 1000, "customTitle": None, "initialLocation": "panel",
        "responderUsername": "GitHub Copilot", "sessionId": SID_A, "requests": [first],
        "repoData": {"workspaceType": "remote-git", "syncStatus": "synced", "remoteUrl": "https://github.com/example-dev/widget.git", "localBranch": "main"},
    }
    second = {
        "requestId": "request_2", "timestamp": T0 + 10000, "message": {"text": "/explain why it failed", "parts": []},
        "variableData": {"variables": []}, "modelId": "copilot/claude-sonnet-4.5", "response": [], "modelState": {"value": 0},
    }
    a = _lines(ws / "chatSessions" / f"{SID_A}.jsonl", [
        {"kind": 0, "v": initial},
        {"kind": 2, "k": ["requests"], "v": [second]},
        {"kind": 2, "k": ["requests", 1, "response"], "v": [{"value": "It failed because"}, {"value": " of a typo."}]},
        {"kind": 2, "k": ["requests", 1, "response"], "v": [{"value": " the split."}], "i": 1},  # truncate to 1, push
        {"kind": 1, "k": ["requests", 1, "modelState"], "v": {"value": 2, "completedAt": T0 + 12000}},
        {"kind": 3, "k": ["repoData"]},
        "{not json",
    ])
    # An older copy of A left behind when the window moved into a workspace: must lose to the newer file.
    stale = _lines(code / "workspaceStorage" / "0ld0ld" / "chatSessions" / f"{SID_A}.jsonl", [{"kind": 0, "v": {**initial, "requests": []}}])
    os.utime(stale, (1_000_000, 1_000_000))

    # B: a < 1.109 flat JSON (format v2) from an empty window, in Edit mode, with an error.
    b = _write_json(code / "globalStorage" / "emptyWindowChatSessions" / f"{SID_B}.json", {
        "version": 2, "sessionId": SID_B, "creationDate": T0 - 86_400_000, "computedTitle": "Rename helper",
        "responderUsername": "GitHub Copilot", "initialLocation": "editing-session",
        "requests": [{
            "requestId": "req_b1", "timestamp": T0 - 86_000_000, "message": "Rename fetch_data to load_data",
            "variableData": {"variables": []},
            "response": [{"value": "Here is the change:"}, {"kind": "textEditGroup", "uri": {"$mid": 1, "scheme": "file", "path": "/work/other/app.py"},
                                                            "edits": [[{"text": "def load_data():", "range": {"startLineNumber": 3, "startColumn": 1, "endLineNumber": 3, "endColumn": 17}}]], "done": True}],
            "result": {"errorDetails": {"message": "Rate limit exceeded", "isRateLimited": True}},
            "isCanceled": False,
        }],
    })

    # C: an older agent session in Insiders whose response kept no tool invocations (rounds only).
    c_path = _write_json(insiders / "workspaceStorage" / "ffee" / "chatSessions" / f"{SID_C}.json", {
        "version": 3, "sessionId": SID_C, "creationDate": T0, "customTitle": "Bump version",
        "requests": [{
            "requestId": "req_c1", "timestamp": T0, "message": {"text": "Bump the version to 2.0"}, "modelId": "copilot/gpt-4.1",
            "response": [{"value": "Bumped."}],
            "result": {"metadata": {"promptTokens": 900, "outputTokens": 50, "toolCallRounds": [
                {"id": "r1", "response": "I'll edit pyproject.", "timestamp": T0 + 100, "modelId": "gpt-4.1",
                 "thinking": {"id": "t1", "text": ["Need to ", "edit pyproject."]},
                 "toolCalls": [{"id": "call_9", "name": "replace_string_in_file", "arguments": "{\"filePath\": \"pyproject.toml\", \"oldString\": \"1.0\", \"newString\": \"2.0\"}"}]},
                {"id": "r2", "response": "Bumped.", "toolCalls": []},
            ], "toolCallResults": {"call_9": {"content": [{"value": "The file was edited."}]}}}},
        }],
    })
    _write_json(insiders / "workspaceStorage" / "ffee" / "workspace.json", {"workspace": "file:///nowhere/multi.code-workspace"})

    # Malformed sessions: skipped, never raised.
    bad = code / "workspaceStorage" / "a1b2c3d4" / "chatSessions" / f"{SID_BAD}.json"
    bad.write_text("{ truncated", encoding="utf-8")
    _lines(code / "workspaceStorage" / "a1b2c3d4" / "chatSessions" / "11111111-no-initial.jsonl", [{"kind": 1, "k": ["x"], "v": 1}])
    return {"a": a, "b": b, "c": c_path, "bad": bad}


def _by_id(parsed):
    return {p.meta["session_id"]: p for p in parsed}


def test_vscode_discover_dedupes_and_skips_nothing_real(vscode):
    files = _write_vscode(vscode)
    sources = {s.key: s for s in CopilotVSCode().discover()}
    assert set(sources) == {f"copilot-vscode:{x}" for x in (SID_A, SID_B, SID_C, SID_BAD, "11111111-no-initial")}
    assert sources[f"copilot-vscode:{SID_A}"].path == files["a"]  # newest copy wins
    assert CopilotVSCode().parse(files["bad"]) == []
    assert CopilotVSCode().parse(sources["copilot-vscode:11111111-no-initial"].path) == []


def test_vscode_jsonl_agent_session(vscode):
    files = _write_vscode(vscode)
    parsed = _by_id(CopilotVSCode().parse(files["a"]))
    main = parsed[SID_A]
    m = main.meta
    assert m["agent"] == "copilot-vscode"
    assert m["cwd"] == "/work/demo/widget service"
    assert m["title"] == "Fix trailing comma parsing"  # from the state.vscdb index
    assert m["model"] == "claude-sonnet-4.5"
    assert m["started_at"] == S.parse_ts(T0 - 1000)
    extra = json.loads(m["extra"])
    assert extra["editor"] == "Code" and extra["storage"] == "jsonl"
    assert "repo_remote" not in extra  # deleted by a kind-3 entry

    steps = main.steps
    kinds = [s["kind"] for s in steps]
    assert kinds == [
        S.USER_MESSAGE, S.REASONING, S.ASSISTANT_MESSAGE,
        S.TOOL_CALL, S.TOOL_RESULT,  # terminal
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL, S.TOOL_RESULT,  # read_file
        S.TOOL_CALL, S.TOOL_RESULT,  # runSubagent
        S.TOOL_CALL, S.TOOL_RESULT,  # denied
        S.ASSISTANT_MESSAGE,
        S.USER_COMMAND, S.ASSISTANT_MESSAGE, S.SYSTEM,  # second request, cancelled
    ]
    assert steps[0]["prompt_source"] == "human" and steps[0]["raw"]
    assert steps[1]["text"] == "The parser drops trailing commas."
    first_assistant = steps[1]
    assert (first_assistant["input_tokens"], first_assistant["output_tokens"], first_assistant["model"]) == (1200, 340, "claude-sonnet-4.5")

    term_call, term_res = steps[3], steps[4]
    assert term_call["tool_name"] == "run_in_terminal" and term_call["tool_call_id"] == "toolu_01"
    assert json.loads(term_call["tool_input"]) == {"command": "pytest tests/test_parser.py", "isBackground": False}
    assert term_res["tool_output"] == "FAILED tests/test_parser.py::test_trailing_comma"  # the model's view wins
    assert term_res["is_error"] is True  # exit code 1
    assert term_call["timestamp"] == S.parse_ts(T0 + 600) and term_res["timestamp"] == S.parse_ts(T0 + 2600)

    assert steps[5]["text"] == "The bug is in `parser.py`. Reading it now."
    assert steps[6]["tool_name"] == "read_file"
    assert steps[7]["tool_output"] == "def parse_list(s):\n    return s.split(',')"  # prompt-tsx flattened

    sub_call, sub_res = steps[8], steps[9]
    assert sub_call["tool_name"] == "runSubagent"
    assert json.loads(sub_call["tool_input"])["prompt"] == "List every caller of parse_list"
    assert sub_res["tool_output"] == "Two callers: cli.py and api.py"

    denied = steps[11]
    assert denied["is_error"] is True and denied["tool_output"].startswith("[rejected by user]")
    assert steps[12]["text"] == "Fixed: trailing commas are now accepted."
    assert not any(s["tool_name"] == "textEdit" for s in steps)  # edits are already covered by tool calls

    assert steps[13]["text"] == "/explain why it failed"
    assert steps[14]["text"] == "It failed because the split."  # truncate-then-push applied
    assert steps[15]["text"] == "turn_aborted"

    child = parsed[f"{SID_A}:toolu_03"]
    assert child.meta["parent_session_id"] == SID_A
    assert child.meta["title"] == "Find callers of parse_list"
    assert child.meta["model"] == "gpt-5-mini"
    assert [s["kind"] for s in child.steps] == [S.USER_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT, S.ASSISTANT_MESSAGE]
    assert child.steps[0]["prompt_source"] == "subagent"
    assert all(s["is_sidechain"] for s in child.steps)
    assert json.loads(child.steps[1]["tool_input"]) == {"query": "parse_list"}
    assert child.steps[2]["tool_output"] == "cli.py:12\napi.py:40"


def test_vscode_flat_json_edit_mode_and_rounds(vscode):
    files = _write_vscode(vscode)
    [b] = CopilotVSCode().parse(files["b"])
    assert b.meta["title"] == "Rename helper" and b.meta["cwd"] is None
    assert [s["kind"] for s in b.steps] == [S.USER_MESSAGE, S.ASSISTANT_MESSAGE, S.TOOL_CALL, S.SYSTEM]
    edit = json.loads(b.steps[2]["tool_input"])
    assert b.steps[2]["tool_name"] == "textEdit" and edit["path"] == "/work/other/app.py"
    assert edit["edits"][0][0]["text"] == "def load_data():"
    assert b.steps[3]["is_error"] is True and b.steps[3]["text"] == "Rate limit exceeded"

    [c] = CopilotVSCode().parse(files["c"])
    assert c.meta["title"] == "Bump version" and json.loads(c.meta["extra"])["editor"] == "Code - Insiders"
    assert [s["kind"] for s in c.steps] == [S.USER_MESSAGE, S.REASONING, S.ASSISTANT_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT, S.ASSISTANT_MESSAGE]
    assert c.steps[1]["text"] == "Need to edit pyproject." and c.steps[1]["input_tokens"] == 900
    assert c.steps[3]["tool_name"] == "replace_string_in_file" and json.loads(c.steps[3]["tool_input"])["newString"] == "2.0"
    assert c.steps[4]["tool_output"] == "The file was edited."


# ---------------------------------------------------------------------------------------------------------
# Copilot CLI
# ---------------------------------------------------------------------------------------------------------

CLI_SID = "0b6c1f2e-3d4a-4b5c-8e9f-1a2b3c4d5e6f"
FLAT_SID = "7e8f9a0b-1c2d-4e3f-9a4b-5c6d7e8f9a0b"
HIST_SID = "2d3e4f5a-6b7c-4d8e-9f0a-1b2c3d4e5f60"


@pytest.fixture
def cli_home(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "dot-copilot"
    monkeypatch.setenv("COPILOT_CLI_DATA_DIR", str(root))
    return root


def _ev(i: int, etype: str, data: dict, **kw) -> dict:
    return {"type": etype, "data": data, "id": f"ev{i:03d}", "timestamp": f"2026-11-02T09:00:{i:02d}.000Z", "parentId": f"ev{i - 1:03d}" if i else None, **kw}


def _write_cli(root: Path) -> dict[str, Path]:
    folder = root / "session-state" / CLI_SID
    folder.mkdir(parents=True)
    (folder / "workspace.yaml").write_text(
        f"id: {CLI_SID}\ncwd: /work/demo/widget-service\ngit_root: /work/demo/widget-service\nrepository: example-dev/widget\n"
        "branch: main\nname: 'Fix the flaky retry test'\nsummary_count: 0\ncreated_at: 2026-11-02T09:00:00.000Z\n",
        encoding="utf-8",
    )
    token = "ghp_" + "Zq8" + "x" * 33
    events = [
        _ev(0, "session.start", {"sessionId": CLI_SID, "version": 1, "producer": "copilot-agent", "copilotVersion": "1.0.63", "startTime": "2026-11-02T09:00:00.000Z",
                                 "selectedModel": "claude-sonnet-4.5", "context": {"cwd": "/work/demo/widget-service", "repository": "example-dev/widget", "branch": "main", "headCommit": "abc123"}}),
        _ev(1, "user.message", {"content": "Fix the flaky retry test", "transformedContent": "Fix the flaky retry test\n<reminder>today is ...</reminder>", "source": "user", "interactionId": "i1"}),
        _ev(2, "assistant.turn_start", {"turnId": "0", "interactionId": "i1"}),
        _ev(3, "assistant.reasoning", {"reasoningId": "rs1", "content": "The test sleeps for a fixed time."}),
        _ev(4, "assistant.message", {"messageId": "msg1", "content": "Running the test.", "model": "claude-sonnet-4.5", "outputTokens": 88, "reasoningText": "The test sleeps for a fixed time.",
                                     "toolRequests": [{"toolCallId": "tc_bash", "name": "bash", "arguments": {"command": "pytest -k retry", "description": "run test"}}]}),
        _ev(5, "assistant.usage", {"model": "claude-sonnet-4.5", "inputTokens": 5000, "outputTokens": 88, "cacheReadTokens": 4000}, ephemeral=True),
        _ev(6, "tool.execution_start", {"toolCallId": "tc_bash", "toolName": "bash", "arguments": {"command": "pytest -k retry"}}),
        _ev(7, "tool.execution_complete", {"toolCallId": "tc_bash", "success": True, "result": {"content": "1 passed", "detailedContent": "1 passed in 0.2s"}}),
        _ev(8, "assistant.message", {"messageId": "msg2", "content": "", "toolRequests": [{"toolCallId": "tc_task", "name": "task", "arguments": {"agent_type": "explore", "prompt": "Find every use of retry()"}}]}),
        _ev(9, "tool.execution_start", {"toolCallId": "tc_task", "toolName": "task", "arguments": {"prompt": "Find every use of retry()"}}),
        _ev(10, "subagent.started", {"toolCallId": "tc_task", "agentName": "explore", "agentDisplayName": "Explore Agent", "agentDescription": "Searches code", "model": "gpt-5-mini"}),
        _ev(11, "assistant.message", {"messageId": "sub1", "content": "", "model": "gpt-5-mini", "parentToolCallId": "tc_task",
                                      "toolRequests": [{"toolCallId": "tc_grep", "name": "grep", "arguments": {"pattern": "retry("}}]}),
        _ev(12, "tool.execution_start", {"toolCallId": "tc_grep", "toolName": "grep", "parentToolCallId": "tc_task"}),
        _ev(13, "tool.execution_complete", {"toolCallId": "tc_grep", "success": True, "parentToolCallId": "tc_task", "result": {"content": "net.py:10"}}),
        _ev(14, "assistant.message", {"messageId": "sub2", "content": "Used once, in net.py.", "model": "gpt-5-mini", "parentToolCallId": "tc_task"}),
        _ev(15, "subagent.completed", {"toolCallId": "tc_task", "agentName": "explore", "agentDisplayName": "Explore Agent"}),
        _ev(16, "tool.execution_complete", {"toolCallId": "tc_task", "success": True, "result": {"content": "Used once, in net.py."}}),
        _ev(17, "assistant.message", {"messageId": "msg3", "content": "", "toolRequests": [{"toolCallId": "tc_edit", "name": "edit", "arguments": {"path": "net.py"}}]}),
        _ev(18, "tool.execution_complete", {"toolCallId": "tc_edit", "success": False, "error": {"message": "old_str not found", "code": "failure"}}),
        _ev(19, "session.error", {"errorType": "model_call", "message": "Upstream timeout"}),
        _ev(20, "abort", {"reason": "user_initiated"}),
        _ev(21, "user.message", {"content": "/model gpt-5", "source": "user"}),
        _ev(22, "session.model_change", {"newModel": "gpt-5", "previousModel": "claude-sonnet-4.5"}),
        _ev(23, "system.notification", {"content": "Background shell 3 completed", "kind": {"type": "shell_completed", "shellId": "3", "exitCode": 0}}),
        _ev(24, "user.message", {"content": f"Continue, the token is {token}", "source": "system"}),
        _ev(25, "session.compaction_complete", {"success": True, "summaryContent": "Summary: fixed the retry test."}),
        _ev(26, "session.shutdown", {"shutdownType": "routine", "totalApiDurationMs": 1000, "sessionStartTime": 1, "codeChanges": {"linesAdded": 2, "linesRemoved": 1, "filesModified": ["net.py"]},
                                     "modelMetrics": {"claude-sonnet-4.5": {"requests": {"count": 3}, "usage": {"inputTokens": 9000, "outputTokens": 300, "cacheReadTokens": 7000, "cacheWriteTokens": 0}}}, "currentModel": "gpt-5"}),
    ]
    main = _lines(folder / "events.jsonl", [*events[:3], "{broken line", *events[3:]])

    # An older flat copy of the same session (pre-folder layout) must lose to the folder one.
    _lines(root / "session-state" / f"{CLI_SID}.jsonl", events[:2])
    # A flat-layout session from late 2025: no cwd anywhere.
    flat = _lines(root / "session-state" / f"{FLAT_SID}.jsonl", [
        {"type": "session.start", "data": {"sessionId": FLAT_SID, "version": 1, "producer": "copilot-agent", "copilotVersion": "0.0.347", "startTime": "2025-10-20T10:00:00.000Z"}, "id": "a", "timestamp": "2025-10-20T10:00:00.000Z", "parentId": None},
        {"type": "user.message", "data": {"content": "What does main.go do?"}, "id": "b", "timestamp": "2025-10-20T10:00:01.000Z", "parentId": "a"},
        {"type": "assistant.message", "data": {"messageId": "m", "content": "It starts the HTTP server."}, "id": "c", "timestamp": "2025-10-20T10:00:05.000Z", "parentId": "b"},
    ])
    # The first releases' history-session-state format.
    hist = _write_json(root / "history-session-state" / f"session_{HIST_SID}_1759000000000.json", {
        "sessionId": HIST_SID, "startTime": "2025-09-27T19:06:40.000Z", "selectedModel": "claude-sonnet-4",
        "chatMessages": [
            {"role": "system", "content": "You are the GitHub Copilot CLI."},
            {"role": "user", "content": "List the files\n<reminder>cwd is /work/demo</reminder>"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "bash", "arguments": "{\"command\": \"ls\"}"}}]},
            {"role": "tool", "tool_call_id": "call_1", "content": "a.txt\nb.txt"},
            {"role": "assistant", "content": "There are two files."},
        ],
        "timeline": [
            {"type": "user", "text": "List the files", "id": "t1", "timestamp": "2025-09-27T19:06:41.000Z"},
            {"type": "tool_call_requested", "callId": "call_1", "name": "bash", "intentionSummary": None, "arguments": {"command": "ls"}, "id": "t2", "timestamp": "2025-09-27T19:06:42.000Z"},
            {"type": "tool_call_completed", "callId": "call_1", "name": "bash", "intentionSummary": None, "arguments": {"command": "ls"}, "result": {"type": "success", "log": "a.txt"}, "id": "t3", "timestamp": "2025-09-27T19:06:43.000Z"},
            {"type": "copilot", "text": "There are two files.", "id": "t4", "timestamp": "2025-09-27T19:06:44.000Z"},
            {"type": "error", "text": "Network hiccup", "id": "t5", "timestamp": "2025-09-27T19:06:43.500Z"},
        ],
    })
    bad = root / "history-session-state" / "broken.json"
    bad.write_text("[1, 2", encoding="utf-8")
    return {"main": main, "flat": flat, "hist": hist, "bad": bad}


def test_cli_discover(cli_home):
    files = _write_cli(cli_home)
    sources = {s.key: s for s in CopilotCli().discover()}
    assert set(sources) == {f"copilot-cli:{x}" for x in (CLI_SID, FLAT_SID, HIST_SID, "broken")}
    assert sources[f"copilot-cli:{CLI_SID}"].path == files["main"]
    assert CopilotCli().parse(files["bad"]) == []


def test_cli_events_session(cli_home):
    files = _write_cli(cli_home)
    parsed = _by_id(CopilotCli().parse(files["main"]))
    main = parsed[CLI_SID]
    m = main.meta
    assert (m["agent"], m["cwd"], m["title"], m["agent_version"]) == ("copilot-cli", "/work/demo/widget-service", "Fix the flaky retry test", "1.0.63")
    assert m["model"] == "gpt-5"
    assert m["started_at"] == S.parse_ts("2026-11-02T09:00:00Z")
    extra = json.loads(m["extra"])
    assert extra["repository"] == "example-dev/widget" and extra["head_commit"] == "abc123"
    assert extra["modelMetrics"]["claude-sonnet-4.5"]["usage"]["inputTokens"] == 9000

    steps = main.steps
    assert [s["kind"] for s in steps] == [
        S.USER_MESSAGE, S.REASONING, S.ASSISTANT_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT,
        S.TOOL_CALL, S.TOOL_RESULT,  # task (subagent)
        S.TOOL_CALL, S.TOOL_RESULT,  # failed edit
        S.SYSTEM, S.SYSTEM,  # error, abort
        S.USER_COMMAND, S.SYSTEM, S.SYSTEM, S.SYSTEM,  # /model, notification, system prompt, compaction
    ]
    assert steps[0]["text"] == "Fix the flaky retry test" and steps[0]["prompt_source"] == "human" and steps[0]["raw"]
    assert steps[1]["text"] == "The test sleeps for a fixed time."  # reasoningText not repeated
    msg = steps[2]
    assert (msg["output_tokens"], msg["input_tokens"], msg["cache_read_tokens"], msg["model"]) == (88, 5000, 4000, "claude-sonnet-4.5")
    assert steps[3]["tool_name"] == "bash" and json.loads(steps[3]["tool_input"])["command"] == "pytest -k retry"
    assert steps[4]["tool_output"] == "1 passed" and steps[4]["is_error"] is False and steps[4]["tool_call_id"] == "tc_bash"
    assert steps[6]["tool_output"] == "Used once, in net.py."
    assert steps[8]["is_error"] is True and "old_str not found" in steps[8]["tool_output"] and steps[8]["tool_name"] == "edit"
    assert steps[9]["text"] == "Upstream timeout" and steps[9]["is_error"] is True
    assert steps[10]["text"] == "turn_aborted"
    assert steps[13]["text"].startswith("Continue, the token is ")
    assert steps[14]["text"] == "Summary: fixed the retry test."
    assert steps[4]["timestamp"] == S.parse_ts("2026-11-02T09:00:07Z")

    child = parsed[f"{CLI_SID}:tc_task"]
    assert child.meta["parent_session_id"] == CLI_SID and child.meta["title"] == "Explore Agent" and child.meta["model"] == "gpt-5-mini"
    assert [s["kind"] for s in child.steps] == [S.USER_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT, S.ASSISTANT_MESSAGE]
    assert child.steps[0]["text"] == "Find every use of retry()" and child.steps[0]["prompt_source"] == "subagent"
    assert all(s["is_sidechain"] for s in child.steps)
    assert child.steps[2]["tool_output"] == "net.py:10" and child.steps[2]["tool_name"] == "grep"


def test_cli_legacy_layouts(cli_home):
    files = _write_cli(cli_home)
    [flat] = CopilotCli().parse(files["flat"])
    assert flat.meta["session_id"] == FLAT_SID and flat.meta["cwd"] is None and flat.meta["agent_version"] == "0.0.347"
    assert [s["kind"] for s in flat.steps] == [S.USER_MESSAGE, S.ASSISTANT_MESSAGE]

    [hist] = CopilotCli().parse(files["hist"])
    assert hist.meta["session_id"] == HIST_SID and hist.meta["model"] == "claude-sonnet-4"
    assert [s["kind"] for s in hist.steps] == [S.USER_MESSAGE, S.SYSTEM, S.TOOL_CALL, S.TOOL_RESULT, S.SYSTEM, S.ASSISTANT_MESSAGE]
    assert hist.steps[0]["text"] == "List the files" and hist.steps[1]["text"].startswith("<reminder>")
    assert hist.steps[2]["tool_name"] == "bash" and json.loads(hist.steps[2]["tool_input"]) == {"command": "ls"}
    assert hist.steps[3]["tool_output"] == "a.txt\nb.txt" and hist.steps[3]["timestamp"] == S.parse_ts("2025-09-27T19:06:43Z")
    assert hist.steps[4]["text"] == "Network hiccup" and hist.steps[4]["is_error"] is True
    assert hist.steps[5]["timestamp"] == S.parse_ts("2025-09-27T19:06:44Z")


def test_missing_roots_yield_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("COPILOT_VSCODE_USER_DIR", str(tmp_path / "none"))
    monkeypatch.setenv("COPILOT_CLI_DATA_DIR", str(tmp_path / "none2"))
    assert list(CopilotVSCode().discover()) == []
    assert list(CopilotCli().discover()) == []
