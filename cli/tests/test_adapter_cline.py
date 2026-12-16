"""Cline / Roo Code / Kilo Code adapter tests.

Fixtures are synthetic content written in the extensions' real layouts: legacy ``tasks/<id>/`` folders
(api_conversation_history.json, ui_messages.json, task_metadata.json, history_item.json), the
``state/taskHistory.json`` / ``global-state.json`` history indexes, and Cline 4's
``sessions/<id>/<id>.json`` + ``<id>.messages.json``."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters import cline as cl
from pittari.adapters.cline import Cline, KiloCode, RooCode

T = 1765271700000
CWD = "/work/demo/widget"
ENV = f"<environment_details>\n# Current Working Directory ({CWD}) Files\nsrc/client.py\n\n# Current Mode\nACT MODE\n</environment_details>"
ROO_ENV = (
    "<environment_details>\n# Current Mode\n<slug>code</slug>\n<name>Code</name>\n<model>claude-opus-4-1</model>\n\n"
    f"# Current Workspace Directory ({CWD}/api) Files\nmain.py\n</environment_details>"
)


@pytest.fixture
def roots(tmp_path: Path, monkeypatch) -> Path:
    gs = tmp_path / "globalStorage"
    monkeypatch.setenv("PITTARI_VSCODE_GLOBAL_STORAGE", str(gs))
    monkeypatch.setenv("CLINE_DATA_DIR", str(tmp_path / "cline-data"))
    monkeypatch.delenv("CLINE_DIR", raising=False)
    monkeypatch.delenv("CLINE_SESSION_DATA_DIR", raising=False)
    monkeypatch.setenv("ROO_CODE_DATA_DIR", str(tmp_path / "roo-cli"))
    monkeypatch.setenv("KILO_CODE_DATA_DIR", str(tmp_path / "kilo-cli"))
    return tmp_path


def _write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _task(root: Path, tid: str, api: list, ui: list | None = None, **extra) -> Path:
    d = root / "tasks" / tid
    _write(d / "api_conversation_history.json", api)
    if ui is not None:
        _write(d / "ui_messages.json", ui)
    for name, data in extra.items():
        _write(d / f"{name}.json", data)
    return d


def _req(ts: int, chi: int | None, tin: int, tout: int, reads: int = 0, writes: int = 0) -> dict:
    row = {"ts": ts, "type": "say", "say": "api_req_started", "text": json.dumps({"request": "...", "tokensIn": tin, "tokensOut": tout, "cacheReads": reads, "cacheWrites": writes, "cost": 0.01})}
    if chi is not None:
        row["conversationHistoryIndex"] = chi
    return row


def _kinds(p) -> list[str]:
    return [s["kind"] for s in p.steps]


def _txt(*parts: str) -> list[dict]:
    return [{"type": "text", "text": p} for p in parts]


# --- Cline, XML-era task in VS Code's globalStorage ---------------------------------------------

XML_ID = "1765271700000"


def _xml_task(roots: Path) -> Path:
    root = roots / "globalStorage" / "saoudrizwan.claude-dev"
    api = [
        {"role": "user", "content": _txt("<task>\nAdd a retry to the widget client\n</task>", ENV)},
        {"role": "assistant", "content": _txt("<thinking>Read the client first.</thinking>\n\nI'll read it.\n\n<read_file>\n<path>src/client.py</path>\n</read_file>")},
        {"role": "user", "content": _txt("[read_file for 'src/client.py'] Result:", "def fetch():\n    return 1\n", ENV)},
        {"role": "assistant", "content": _txt("<execute_command>\n<command>pytest -q</command>\n<requires_approval>false</requires_approval>\n</execute_command>")},
        {"role": "user", "content": _txt("[execute_command for 'pytest -q'] Result:", "The tool execution failed with the following error:\n<error>\n1 failed\n</error>", ENV)},
        {"role": "assistant", "content": _txt("<attempt_completion>\n<result>\nDone.\n</result>\n</attempt_completion>")},
        {
            "role": "user",
            "content": _txt(
                "[attempt_completion] Result:",
                "The user has provided feedback on the results.\n<feedback>\nNo, don't sleep. Use the existing backoff helper.\n</feedback>",
                ENV,
            ),
        },
        {"role": "assistant", "content": _txt("Updating it.\n\n<write_to_file>\n<path>src/client.py</path>\n<content>\nEND = '</content>'\n</content>\n</write_to_file>\n\n[Response interrupted by user]")},
    ]
    ui = [
        {"ts": T, "type": "say", "say": "task", "text": "Add a retry to the widget client"},
        _req(T + 1000, -1, 1200, 80, 300, 50),
        {"ts": T + 2000, "type": "say", "say": "text", "text": "I'll read it."},
        _req(T + 3000, 1, 1500, 40),
        {"ts": T + 3500, "type": "say", "say": "command", "text": "pytest -q"},
        _req(T + 5000, 3, 1600, 30),
        _req(T + 7000, 5, 1700, 60),
        {"ts": T + 9000, "type": "say", "say": "text", "text": "Updating it."},
    ]
    d = _task(root, XML_ID, api, ui, task_metadata={"files_in_context": [], "model_usage": [{"ts": T, "model_id": "claude-sonnet-4-5", "model_provider_id": "anthropic", "mode": "act"}]})
    _write(root / "state" / "taskHistory.json", [{"id": XML_ID, "ts": T + 9000, "task": "Add a retry to the widget client", "tokensIn": 6000, "tokensOut": 210, "totalCost": 0.04, "cwdOnTaskInitialization": CWD}])
    return d


def test_cline_xml_era_task(roots: Path):
    d = _xml_task(roots)
    (roots / "globalStorage" / "saoudrizwan.claude-dev" / "tasks" / "_index.json").write_text("{}")
    ad = Cline()
    (src,) = list(ad.discover())
    assert src.key == f"cline:{XML_ID}" and src.path == d

    (p,) = ad.parse(src.path)
    meta, steps = p.meta, p.steps
    assert meta["agent"] == "cline" and meta["session_id"] == XML_ID and meta["cwd"] == CWD
    assert meta["title"] == "Add a retry to the widget client" and meta["started_at"] == S.parse_ts(T)
    assert meta["parent_session_id"] is None
    assert json.loads(meta["extra"]) == {"format": "task_folder", "host": "globalStorage", "total_cost": 0.04}
    assert _kinds(p) == [
        S.USER_MESSAGE, S.SYSTEM,  # task, environment details
        S.REASONING, S.ASSISTANT_MESSAGE, S.TOOL_CALL,
        S.TOOL_RESULT, S.SYSTEM,
        S.TOOL_CALL,
        S.TOOL_RESULT, S.SYSTEM,
        S.TOOL_CALL,
        S.TOOL_RESULT, S.USER_MESSAGE, S.SYSTEM,  # completion result, the person's feedback
        S.ASSISTANT_MESSAGE, S.TOOL_CALL, S.SYSTEM,  # interrupted
    ]  # fmt: skip
    prompts = [s for s in steps if s["kind"] == S.USER_MESSAGE]
    assert [s["text"] for s in prompts] == ["Add a retry to the widget client", "No, don't sleep. Use the existing backoff helper."]
    assert all(s["prompt_source"] == "human" and s["role"] == "user" for s in prompts)

    think = steps[2]
    assert think["text"] == "Read the client first." and think["model"] == "claude-sonnet-4-5"
    assert (think["input_tokens"], think["output_tokens"], think["cache_read_tokens"], think["cache_write_tokens"]) == (1200, 80, 300, 50)
    assert steps[3]["input_tokens"] is None and steps[3]["model"] == "claude-sonnet-4-5"
    read, read_res = steps[4], steps[5]
    assert read["tool_name"] == "read_file" and json.loads(read["tool_input"]) == {"path": "src/client.py"}
    assert read_res["tool_call_id"] == read["tool_call_id"] and read_res["tool_name"] == "read_file"
    assert "def fetch()" in read_res["tool_output"] and read_res["is_error"] is False
    bash, bash_res = steps[7], steps[8]
    assert json.loads(bash["tool_input"]) == {"command": "pytest -q", "requires_approval": "false"}
    assert bash["input_tokens"] == 1500 and bash_res["is_error"] is True and bash_res["tool_call_id"] == bash["tool_call_id"]
    write = steps[15]
    assert json.loads(write["tool_input"]) == {"path": "src/client.py", "content": "END = '</content>'"}
    assert steps[-1]["text"] == "[Request interrupted by user]"

    # no per-message ts in this era: times come from the matching UI rows
    assert steps[0]["timestamp"] == S.parse_ts(T) and steps[2]["timestamp"] == S.parse_ts(T + 2000)
    assert steps[5]["timestamp"] == S.parse_ts(T + 3000) and steps[-2]["timestamp"] == S.parse_ts(T + 9000)
    assert all(s["timestamp"] is not None for s in steps)
    assert steps[0]["raw"] is not None and steps[1]["raw"] is None

    S.assign_sequence(steps)
    row = S.finalize_session(meta, steps, S.build_turns(XML_ID, "cline", steps))
    assert row["num_human_prompts"] == 2 and row["num_tool_calls"] == 4 and row["num_tool_errors"] == 1
    assert row["num_interruptions"] == 1 and row["num_correction_turns"] == 1 and row["model"] == "claude-sonnet-4-5"


# --- Cline, native tool calls, CLI data folder --------------------------------------------------

NATIVE_ID = "1765271800000"


def _native_task(roots: Path) -> Path:
    t = T + 100000
    api = [
        {"role": "user", "content": _txt("<task>\nFix the flaky widget test\n</task>", ENV), "ts": t + 10},
        {
            "role": "assistant",
            "ts": t + 2000,
            "id": "req_1",
            "modelInfo": {"modelId": "claude-opus-4-1", "providerId": "anthropic", "mode": "act"},
            "metrics": {"tokens": {"prompt": 900, "completion": 50, "cached": 100}, "cost": 0.01},
            "content": [
                {"type": "thinking", "thinking": "Look at the test.", "signature": "sig"},
                {"type": "text", "text": "Reading the test. <read_file> is the tool I use."},
                {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {"path": "tests/test_widget.py"}},
            ],
        },
        {"role": "user", "ts": t + 2100, "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": [{"type": "text", "text": "def test_widget(): ..."}]}, {"type": "text", "text": ENV}]},
        {
            "role": "assistant",
            "ts": t + 4000,
            "modelInfo": {"modelId": "claude-opus-4-1", "providerId": "anthropic", "mode": "act"},
            "content": [{"type": "tool_use", "id": "toolu_2", "name": "execute_command", "input": {"command": "pytest -q tests/test_widget.py"}}],
        },
        {"role": "user", "ts": t + 4100, "content": [{"type": "tool_result", "tool_use_id": "toolu_2", "content": "exit 1", "is_error": True}]},
        {"role": "assistant", "ts": t + 5000, "content": _txt("It needs a fixed seed.")},
        {
            "role": "user",
            "ts": t + 6000,
            "content": [
                {"type": "text", "text": '<explicit_instructions type="deep-planning">Plan before coding.</explicit_instructions>\n<user_message>\nthe auth module\n</user_message>'},
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}},
            ],
        },
        {"role": "assistant", "ts": t + 7000, "metrics": {"tokens": {"prompt": 400, "completion": 20, "cached": 0}}, "content": _txt("Planning.")},
    ]
    ui = [
        {"ts": t, "type": "say", "say": "task", "text": "Fix the flaky widget test"},
        _req(t + 5, -1, 1000, 60, 100, 0),  # added before the user message it sends: assistant reply is chi + 2
        _req(t + 3000, 1, 1100, 30, 0, 0),
    ]
    return _task(roots / "cline-data", NATIVE_ID, api, ui)


def test_cline_native_tools_in_cli_folder(roots: Path):
    d = _native_task(roots)
    ad = Cline()
    (src,) = list(ad.discover())
    assert src.key == f"cline:{NATIVE_ID}" and src.path == d
    (p,) = ad.parse(d)
    meta, steps = p.meta, p.steps
    assert meta["cwd"] == CWD  # recovered from environment details: no taskHistory entry
    assert meta["title"] == "Fix the flaky widget test"
    assert json.loads(meta["extra"])["host"] == "cline-data"
    assert _kinds(p) == [
        S.USER_MESSAGE, S.SYSTEM,
        S.REASONING, S.ASSISTANT_MESSAGE, S.TOOL_CALL,
        S.TOOL_RESULT, S.SYSTEM,
        S.TOOL_CALL, S.TOOL_RESULT,
        S.ASSISTANT_MESSAGE,
        S.USER_COMMAND, S.SYSTEM,
        S.ASSISTANT_MESSAGE,
    ]  # fmt: skip
    first = steps[2]
    assert first["model"] == "claude-opus-4-1" and first["timestamp"] == S.parse_ts(T + 102000)
    assert (first["input_tokens"], first["output_tokens"], first["cache_read_tokens"]) == (1000, 60, 100)  # the UI row wins
    assert steps[3]["text"] == "Reading the test. <read_file> is the tool I use."  # prose, not an XML call
    assert steps[4]["tool_call_id"] == "toolu_1" and json.loads(steps[4]["tool_input"]) == {"path": "tests/test_widget.py"}
    assert steps[5]["tool_call_id"] == "toolu_1" and steps[5]["tool_name"] == "read_file" and steps[5]["is_error"] is False
    assert steps[7]["input_tokens"] == 1100 and steps[8]["is_error"] is True and steps[8]["tool_output"] == "exit 1"
    cmd = steps[10]
    assert cmd["text"] == "/deep-planning the auth module\n[image]" and cmd["prompt_source"] == "human"
    assert steps[11]["text"] == '<explicit_instructions type="deep-planning">Plan before coding.</explicit_instructions>'
    assert steps[-1]["input_tokens"] == 400 and steps[-1]["model"] is None  # metrics fallback; no model recorded


def test_cline_skips_broken_tasks_and_refingerprints(roots: Path):
    d = _xml_task(roots)
    tasks = d.parent
    (tasks / "ui-only").mkdir()
    (tasks / "ui-only" / "ui_messages.json").write_text("[]")
    (tasks / "broken").mkdir()
    (tasks / "broken" / "api_conversation_history.json").write_text("{nope")
    (tasks / "not-a-list").mkdir()
    (tasks / "not-a-list" / "api_conversation_history.json").write_text('{"role": "user"}')
    (tasks / "odd").mkdir()
    (tasks / "odd" / "api_conversation_history.json").write_text(json.dumps([1, None, {"role": "user", "content": 5}, {"role": "assistant", "content": [None, {"type": "tool_use"}]}]))
    (tasks / "old").mkdir()
    (tasks / "old" / "claude_messages.json").write_text(json.dumps([{"role": "user", "content": "<task>\nhi\n</task>"}]))
    _write(d / "ui_messages.json", "not a list")

    ad = Cline()
    srcs = {s.key: s for s in ad.discover()}
    assert set(srcs) == {f"cline:{XML_ID}", "cline:broken", "cline:not-a-list", "cline:odd", "cline:old"}
    assert ad.parse(srcs["cline:broken"].path) == [] and ad.parse(srcs["cline:not-a-list"].path) == []
    (odd,) = ad.parse(srcs["cline:odd"].path)
    assert _kinds(odd) == [S.TOOL_CALL]
    (old,) = ad.parse(srcs["cline:old"].path)
    assert old.steps[0]["text"] == "hi"
    (main,) = ad.parse(srcs[f"cline:{XML_ID}"].path)  # no UI rows: no times or tokens, still parsed
    assert main.meta["cwd"] == CWD and _kinds(main)[0] == S.USER_MESSAGE
    assert ad.parse(roots / "nope") == []

    before = srcs[f"cline:{XML_ID}"].fingerprint
    _write(d / "task_metadata.json", {"model_usage": []})
    assert {s.key: s for s in ad.discover()}[f"cline:{XML_ID}"].fingerprint != before


# --- Cline 4 SDK sessions -----------------------------------------------------------------------

SDK_ID = "1765272000000_ab1cd"


def _sdk_session(roots: Path) -> Path:
    sdir = roots / "cline-data" / "sessions" / SDK_ID
    _write(
        sdir / f"{SDK_ID}.json",
        {
            "version": 1, "session_id": SDK_ID, "source": "cli", "pid": 4242, "started_at": "2025-12-09T09:20:00.000Z",
            "status": "completed", "interactive": True, "provider": "anthropic", "model": "claude-sonnet-4-5",
            "cwd": CWD, "workspace_root": CWD, "enable_tools": True, "enable_spawn": True, "enable_teams": False,
            "prompt": "Add a retry", "metadata": {"title": "Add a retry to the widget client", "totalCost": 0.02},
        },
    )  # fmt: skip
    t = 1765272000000
    _write(
        sdir / f"{SDK_ID}.messages.json",
        {
            "version": 1, "updated_at": "2025-12-09T09:21:00.000Z", "agent": "lead", "sessionId": SDK_ID,
            "origin": {"source": "cli", "mode": "user", "sessionId": SDK_ID},
            "messages": [
                {"id": "m1", "role": "user", "ts": t, "content": [
                    {"type": "text", "text": '<mode_notice>The user switched from plan mode to act mode before sending this message.</mode_notice><user_input mode="act">Add a retry to the widget client</user_input>'},
                    {"type": "file", "path": f"{CWD}/src/client.py", "content": "def fetch(): ..."},
                ]},
                {"id": "m2", "role": "assistant", "ts": t + 1000, "modelInfo": {"id": "claude-sonnet-4-5", "provider": "anthropic"},
                 "metrics": {"inputTokens": 1200, "outputTokens": 80, "cacheReadTokens": 300, "cacheWriteTokens": 50, "cost": 0.01},
                 "content": [{"type": "thinking", "thinking": "Spawn an explorer."}, {"type": "tool_use", "id": "call_1", "name": "spawn_agent", "input": {"task": "find the client"}}]},
                {"id": "m3", "role": "user", "ts": t + 2000, "content": [{"type": "tool_result", "tool_use_id": "call_1", "name": "spawn_agent", "content": "src/client.py"}]},
                {"id": "m4", "role": "assistant", "ts": t + 3000, "modelInfo": {"id": "claude-sonnet-4-5", "provider": "anthropic"}, "content": "Done."},
                {"id": "m5", "role": "user", "ts": t + 4000, "content": '<user_command slash="compact">focus on tests</user_command>'},
                {"id": "m6", "role": "assistant", "ts": t + 5000, "metadata": {"displayOnly": True, "displayRole": "error"}, "content": [{"type": "text", "text": "Rate limited"}]},
                {"id": "m7", "role": "user", "ts": t + 6000, "content": "yolo prompt without a wrapper"},
            ],
        },
    )  # fmt: skip
    _write(
        sdir / "explorer.messages.json",
        {
            "version": 1, "updated_at": "x", "agent": "subagent", "sessionId": f"{SDK_ID}__explorer", "taskType": "subagent_task",
            "origin": {"source": "cli", "mode": "user", "sessionId": f"{SDK_ID}__explorer", "parentThreadId": SDK_ID, "subagent": "explorer"},
            "messages": [
                {"role": "user", "ts": t + 1100, "content": "find the client"},
                {"role": "assistant", "ts": t + 1500, "modelInfo": {"id": "claude-haiku-4-5", "provider": "anthropic"}, "metrics": {"inputTokens": 10, "outputTokens": 5}, "content": [{"type": "text", "text": "src/client.py"}]},
            ],
        },
    )  # fmt: skip
    (sdir / f"{SDK_ID}.compaction.json").write_text("{}")
    return sdir


def test_cline_sdk_sessions(roots: Path):
    sdir = _sdk_session(roots)
    # the same id as a legacy task: the task was resumed in Cline 4, so the SDK copy wins
    _task(roots / "cline-data", SDK_ID, [{"role": "user", "content": "<task>\nold\n</task>"}])
    ad = Cline()
    srcs = {s.key: s for s in ad.discover()}
    assert set(srcs) == {f"cline:{SDK_ID}", f"cline:{SDK_ID}__explorer"}
    assert srcs[f"cline:{SDK_ID}"].path == sdir / f"{SDK_ID}.messages.json"

    (p,) = ad.parse(srcs[f"cline:{SDK_ID}"].path)
    meta, steps = p.meta, p.steps
    assert meta["session_id"] == SDK_ID and meta["cwd"] == CWD and meta["model"] == "claude-sonnet-4-5"
    assert meta["title"] == "Add a retry to the widget client" and meta["parent_session_id"] is None
    assert meta["started_at"] == S.parse_ts("2025-12-09T09:20:00.000Z")
    assert json.loads(meta["extra"]) == {"format": "sdk", "source": "cli", "provider": "anthropic", "status": "completed", "agent_kind": "lead", "total_cost": 0.02}
    assert _kinds(p) == [
        S.USER_MESSAGE, S.SYSTEM,  # prompt, attached file
        S.REASONING, S.TOOL_CALL, S.TOOL_RESULT,
        S.ASSISTANT_MESSAGE,
        S.USER_COMMAND,
        S.SYSTEM,  # display-only error
        S.USER_MESSAGE,
    ]  # fmt: skip
    assert steps[0]["text"] == "Add a retry to the widget client" and steps[0]["prompt_source"] == "human"
    assert steps[1]["text"].startswith(f'<file_content path="{CWD}/src/client.py">')
    r = steps[2]
    assert (r["input_tokens"], r["output_tokens"], r["cache_read_tokens"], r["cache_write_tokens"], r["model"]) == (1200, 80, 300, 50, "claude-sonnet-4-5")
    assert steps[3]["input_tokens"] is None and steps[4]["tool_name"] == "spawn_agent" and steps[4]["tool_output"] == "src/client.py"
    assert steps[6]["text"] == "/compact focus on tests"
    assert steps[7]["is_error"] is True and steps[8]["text"] == "yolo prompt without a wrapper"
    assert steps[0]["timestamp"] == S.parse_ts(1765272000000)

    (sub,) = ad.parse(srcs[f"cline:{SDK_ID}__explorer"].path)
    assert sub.meta["session_id"] == f"{SDK_ID}__explorer" and sub.meta["parent_session_id"] == SDK_ID
    assert sub.meta["cwd"] == CWD and sub.meta["title"] is None
    assert sub.steps[0]["prompt_source"] == "subagent" and sub.steps[1]["model"] == "claude-haiku-4-5"

    (sdir / f"{SDK_ID}.messages.json").write_text("{broken")
    assert ad.parse(sdir / f"{SDK_ID}.messages.json") == []


# --- Roo Code -----------------------------------------------------------------------------------

PARENT = "0b9a7c8e-1f2d-4e5a-9b6c-7d8e9f0a1b2c"
CHILD = "5c6d7e8f-9a0b-4c1d-8e2f-3a4b5c6d7e8f"


def _roo_tasks(root: Path) -> None:
    t = T + 200000
    parent_api = [
        {"role": "user", "ts": t + 10, "content": _txt("<user_message>\nRefactor the API module\n</user_message>", ROO_ENV)},
        {"role": "assistant", "ts": t + 1000, "reasoning_content": "Delegate the tests.", "content": [{"type": "text", "text": "Starting a subtask."}, {"type": "tool_use", "id": "call_a", "name": "new_task", "input": {"mode": "code", "message": "Write tests"}}]},
        {"type": "reasoning", "ts": t + 1500, "summary": [{"type": "summary_text", "text": "Child finished."}], "encrypted_content": "zzz"},
        {"role": "user", "ts": t + 2000, "content": [{"type": "tool_result", "tool_use_id": "call_a", "content": "Subtask completed."}]},
        {"role": "assistant", "ts": t + 3000, "content": [{"type": "text", "text": "All done."}]},
        {"role": "user", "ts": t + 3500, "isSummary": True, "content": _txt("Summary of the conversation so far.")},
    ]
    parent_ui = [
        {"ts": t, "type": "say", "say": "text", "text": "Refactor the API module"},
        _req(t + 20, None, 2000, 100),
        _req(t + 1600, None, 9, 9),  # a request that produced no message
        _req(t + 2500, None, 2100, 40, 500, 0),
    ]
    _task(root, PARENT, parent_api, parent_ui, history_item={"id": PARENT, "number": 1, "ts": t + 3000, "task": "Refactor the API module", "tokensIn": 1, "tokensOut": 1, "totalCost": 0.1, "workspace": f"{CWD}/api", "mode": "architect", "apiConfigName": "default", "status": "completed"})
    child_api = [
        {"role": "user", "ts": t + 1200, "content": _txt("<user_message>\nWrite tests\n</user_message>", ROO_ENV)},
        {"role": "assistant", "ts": t + 1300, "content": [{"type": "tool_use", "id": "call_b", "name": "attempt_completion", "input": {"result": "Tests written."}}]},
        {"role": "user", "ts": t + 1400, "content": [{"type": "tool_result", "tool_use_id": "call_b", "content": "<user_message>\nAlso cover errors\n</user_message>"}]},
    ]
    _task(root, CHILD, child_api, [], history_item={"id": CHILD, "rootTaskId": PARENT, "parentTaskId": PARENT, "number": 2, "ts": t + 1400, "task": "Write tests", "tokensIn": 1, "tokensOut": 1, "totalCost": 0.0, "mode": "code"})


def test_roo_code_tasks_and_subtasks(roots: Path):
    _roo_tasks(roots / "globalStorage" / "rooveterinaryinc.roo-cline")
    (roots / "globalStorage" / "rooveterinaryinc.roo-cline" / "tasks" / "_index.json").write_text(json.dumps({"version": 1, "entries": []}))
    ad = RooCode()
    srcs = {s.key: s for s in ad.discover()}
    assert set(srcs) == {f"roo-code:{PARENT}", f"roo-code:{CHILD}"}
    assert list(Cline().discover()) == [] and list(KiloCode().discover()) == []

    (p,) = ad.parse(srcs[f"roo-code:{PARENT}"].path)
    meta, steps = p.meta, p.steps
    assert meta["agent"] == "roo-code" and meta["cwd"] == f"{CWD}/api" and meta["title"] == "Refactor the API module"
    assert meta["started_at"] == S.parse_ts(T + 200000)
    assert json.loads(meta["extra"]) == {"format": "task_folder", "host": "globalStorage", "mode": "architect", "api_config": "default", "status": "completed", "total_cost": 0.1}
    assert _kinds(p) == [S.USER_MESSAGE, S.SYSTEM, S.REASONING, S.ASSISTANT_MESSAGE, S.TOOL_CALL, S.REASONING, S.TOOL_RESULT, S.ASSISTANT_MESSAGE, S.SYSTEM]
    assert steps[2]["text"] == "Delegate the tests." and steps[2]["model"] == "claude-opus-4-1"  # model from environment details
    assert steps[2]["input_tokens"] == 2000 and steps[3]["input_tokens"] is None
    assert steps[5]["text"] == "Child finished."
    assert steps[7]["input_tokens"] == 2100 and steps[7]["cache_read_tokens"] == 500 and steps[7]["timestamp"] == S.parse_ts(T + 203000)

    (c,) = ad.parse(srcs[f"roo-code:{CHILD}"].path)
    assert c.meta["parent_session_id"] == PARENT and c.meta["cwd"] == f"{CWD}/api"
    assert json.loads(c.meta["extra"]).get("root_task_id") is None  # same as the parent
    prompts = [s for s in c.steps if s["kind"] == S.USER_MESSAGE]
    assert [(s["text"], s["prompt_source"]) for s in prompts] == [("Write tests", "subagent"), ("Also cover errors", "human")]


def test_roo_cli_and_custom_storage(tmp_path: Path, monkeypatch, roots: Path):
    _roo_tasks(roots / "roo-cli")
    assert {s.key for s in RooCode().discover()} == {f"roo-code:{PARENT}", f"roo-code:{CHILD}"}

    # without the override, editors' settings.json can move storage elsewhere
    monkeypatch.delenv("PITTARI_VSCODE_GLOBAL_STORAGE")
    monkeypatch.setenv("ROO_CODE_DATA_DIR", str(tmp_path / "empty"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setattr(cl, "_app_data", lambda: tmp_path / "appdata")
    custom = tmp_path / "my-roo-tasks"
    _roo_tasks(custom)
    settings = tmp_path / "appdata" / "Cursor" / "User" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{\n  // comment\n  "editor.fontSize": 13,\n  "roo-cline.customStoragePath": ' + json.dumps(str(custom)) + ",\n}\n")
    gs_copy = tmp_path / "appdata" / "Code" / "User" / "globalStorage" / "rooveterinaryinc.roo-cline"
    _roo_tasks(gs_copy)
    ad = RooCode()
    srcs = {s.key: s for s in ad.discover()}
    assert set(srcs) == {f"roo-code:{PARENT}", f"roo-code:{CHILD}"}  # one per task id
    labels = {lbl for lbl, _ in ad.storage_roots()}
    assert {"Code", "Cursor (custom)", "roo-cli"} <= labels and "vscode-server" in labels
    assert all(str(p).startswith(str(tmp_path)) for _, p in ad.storage_roots())


# --- Kilo Code ----------------------------------------------------------------------------------

KILO = "9e8d7c6b-5a4f-4e3d-8c2b-1a0f9e8d7c6b"


def test_kilo_code_cli_and_extension(roots: Path):
    t = T + 300000
    api = [
        {"role": "user", "ts": t, "content": _txt("<task>\nAdd logging\n</task>", ROO_ENV)},
        {"role": "assistant", "ts": t + 1000, "content": _txt("<list_files>\n<path>.</path>\n<recursive>true</recursive>\n</list_files>")},
        {"role": "user", "ts": t + 1100, "content": _txt("[list_files for '.'] Result:", "main.py", "<answer>\nuse structlog\n</answer>")},
        {"role": "assistant", "ts": t + 2000, "content": _txt("Using structlog.")},
    ]
    cli = _task(roots / "kilo-cli", KILO, api, [_req(t + 5, None, 700, 20)])
    _write(roots / "kilo-cli" / "global-state.json", {"taskHistory": [{"id": KILO, "ts": t, "task": "Add logging", "workspace": "/work/demo/logger", "mode": "code"}], "other": 1})
    ext = _task(roots / "globalStorage" / "kilocode.kilo-code", KILO, api[:2], [])
    os.utime(ext / "api_conversation_history.json", ns=(1, 1))  # older copy of the same task

    ad = KiloCode()
    (src,) = list(ad.discover())
    assert src.key == f"kilo-code:{KILO}" and src.path == cli
    (p,) = ad.parse(src.path)
    assert p.meta["agent"] == "kilo-code" and p.meta["cwd"] == "/work/demo/logger" and p.meta["title"] == "Add logging"
    assert _kinds(p) == [S.USER_MESSAGE, S.SYSTEM, S.TOOL_CALL, S.TOOL_RESULT, S.USER_MESSAGE, S.ASSISTANT_MESSAGE]
    call, res = p.steps[2], p.steps[3]
    assert json.loads(call["tool_input"]) == {"path": ".", "recursive": "true"} and call["input_tokens"] == 700
    assert res["tool_call_id"] == call["tool_call_id"] and res["tool_output"] == "[list_files for '.'] Result:\n\nmain.py\n\n<answer>\nuse structlog\n</answer>"
    assert p.steps[4]["text"] == "use structlog" and json.loads(p.meta["extra"])["host"] == "kilo-cli"


def test_no_data(roots: Path):
    for ad in (Cline(), RooCode(), KiloCode()):
        assert list(ad.discover()) == []
