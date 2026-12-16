"""Qwen Code adapter tests. Fixtures are synthetic content in the record shapes written by
qwen-code v0.29.9 (chatRecordingService.ts, agent-transcript.ts) and by the Gemini-style
single-document sessions of v0.3 and earlier."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters import qwen_code
from pittari.adapters.qwen_code import QwenCode

ROOT = "/work/demo/widget-service"
SID = "4f1c2a9e-1111-4222-8333-444455556666"
PROJECT = "-work-demo-widget-service"


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.delenv("QWEN_RUNTIME_DIR", raising=False)
    monkeypatch.setenv("QWEN_HOME", str(tmp_path / "unused-home"))
    monkeypatch.setenv("QWEN_CODE_DATA_DIR", str(tmp_path / ".qwen"))
    (tmp_path / ".qwen").mkdir()
    return tmp_path / ".qwen"


def _rec(uuid: str, parent: str | None, rtype: str, ts: str, **kw) -> dict:
    return {"uuid": uuid, "parentUuid": parent, "sessionId": SID, "timestamp": f"2026-11-02T09:{ts}Z", "type": rtype, "cwd": ROOT, "version": "0.29.9", "gitBranch": "main", **kw}


def _user(text: str) -> dict:
    return {"role": "user", "parts": [{"text": text}]}


def _main_records() -> list[dict]:
    secret = "sk-" + "proj-" + "Zq8xxxxxxxxxxxxxxxxxxxxx"
    return [
        _rec("u1", None, "user", "00:00", message=_user("Add a retry to the widget client\n\n--- content from @src/client.py ---"), systemPayload={"displayText": "Add a retry to the widget client", "hookContext": ""}),
        _rec(
            "a1",
            "u1",
            "assistant",
            "00:05",
            model="qwen3-coder-plus",
            message={"role": "model", "parts": [{"text": "Look at the client first.", "thought": True}, {"text": "Reading the client."}, {"functionCall": {"id": "call_1", "name": "read_file", "args": {"absolute_path": f"{ROOT}/src/client.py"}}}]},
            usageMetadata={"promptTokenCount": 1200, "candidatesTokenCount": 40, "cachedContentTokenCount": 800, "thoughtsTokenCount": 12, "totalTokenCount": 1240},
        ),
        _rec("t1", "a1", "tool_result", "00:06", message={"role": "user", "parts": [{"functionResponse": {"id": "call_1", "name": "read_file", "response": {"output": f"API_KEY = '{secret}'\ndef fetch(): ..."}}}]}, toolCallResult={"callId": "call_1", "status": "success", "resultDisplay": ""}),
        # second fragment of the same assistant message: a tool call appended later
        _rec("a2", "t1", "assistant", "00:08", model="qwen3-coder-plus", message={"role": "model", "parts": [{"functionCall": {"id": "call_2", "name": "run_shell_command", "args": {"command": "pytest -q"}}}]}),
        _rec("a2", "t1", "assistant", "00:09", message={"role": "model", "parts": []}, usageMetadata={"promptTokenCount": 1500, "candidatesTokenCount": 20}),
        _rec("t2", "a2", "tool_result", "00:12", message={"role": "user", "parts": [{"functionResponse": {"id": "call_2", "name": "run_shell_command", "response": {"error": "1 failed"}}}]}, toolCallResult={"callId": "call_2", "status": "error"}),
        # an abandoned branch: the user rewound past this prompt
        _rec("x1", "t2", "user", "00:20", message=_user("Try a different approach")),
        _rec("x2", "x1", "assistant", "00:21", model="qwen3-coder-plus", message={"role": "model", "parts": [{"text": "Abandoned reply."}]}),
        _rec("r1", "t2", "system", "00:30", subtype="rewind", systemPayload={"truncatedCount": 2}),
        _rec("s1", "r1", "system", "00:31", subtype="slash_command", systemPayload={"phase": "invocation", "rawCommand": "/compress"}),
        _rec("c1", "s1", "system", "00:32", subtype="chat_compression", systemPayload={"info": {}, "compressedHistory": [_user("Summary: retry work in progress.")]}),
        _rec("u2", "c1", "user", "00:40", message=_user("No, don't sleep. Use the existing backoff helper."), systemPayload={"displayText": "No, don't sleep. Use the existing backoff helper.", "hookContext": ""}),
        _rec("n1", "u2", "user", "00:41", subtype="notification", message=_user("<task-notification>agent done</task-notification>"), systemPayload={"displayText": "Background agent finished"}),
        _rec("a3", "n1", "assistant", "00:45", model="qwen3-coder-plus", message={"role": "model", "parts": [{"text": "Switched to the backoff helper."}]}, usageMetadata={"promptTokenCount": 900, "candidatesTokenCount": 30}),
        _rec("m1", "a3", "system", "00:46", subtype="custom_title", systemPayload={"customTitle": "Widget retry", "titleSource": "auto"}),
        _rec("m2", "m1", "system", "00:47", subtype="session_model", systemPayload={"modelId": "qwen3-coder-plus", "authType": "qwen-oauth"}),
        _rec("ui", "m2", "system", "00:48", subtype="generated_ui_state", systemPayload={}),
    ]


def _write_jsonl(path: Path, records: list[dict], junk: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r) for r in records]
    if junk:
        lines.insert(3, "{not json")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _kinds(parsed) -> list[str]:
    return [s["kind"] for s in parsed.steps]


def test_jsonl_session_active_branch(home: Path):
    p = _write_jsonl(home / "projects" / PROJECT / "chats" / f"{SID}.jsonl", _main_records())
    (home / "projects" / PROJECT / "chats" / "not-a-session.jsonl").write_text("{}\n")

    srcs = list(QwenCode().discover())
    assert [s.key for s in srcs] == [f"qwen-code:{SID}"]
    assert srcs[0].path == p and srcs[0].fingerprint

    [parsed] = QwenCode().parse(p)
    meta, steps = parsed.meta, parsed.steps
    assert meta["agent"] == "qwen-code" and meta["session_id"] == SID
    assert meta["cwd"] == ROOT and meta["title"] == "Widget retry"
    assert meta["model"] == "qwen3-coder-plus" and meta["agent_version"] == "0.29.9" and meta["git_branch"] == "main"
    assert meta["started_at"] == S.parse_ts("2026-11-02T09:00:00Z")
    assert meta["parent_session_id"] is None
    assert json.loads(meta["extra"]) == {"project_dir": PROJECT}

    assert _kinds(parsed) == [
        S.USER_MESSAGE,
        S.REASONING,
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.USER_COMMAND,
        S.SYSTEM,  # compression summary
        S.USER_MESSAGE,
        S.SYSTEM,  # notification
        S.ASSISTANT_MESSAGE,
    ]
    texts = [s["text"] for s in steps]
    assert "Abandoned reply." not in texts and "Try a different approach" not in texts
    prompts = [s for s in steps if s["kind"] == S.USER_MESSAGE]
    assert [s["text"] for s in prompts] == ["Add a retry to the widget client", "No, don't sleep. Use the existing backoff helper."]
    assert all(s["prompt_source"] == "human" for s in prompts)
    assert steps[7]["text"] == "/compress"
    assert steps[8]["text"] == "Summary: retry work in progress."
    assert steps[10]["text"] == "Background agent finished"

    first = steps[1]  # tokens and model on the first step of the assistant message
    assert first["model"] == "qwen3-coder-plus"
    assert (first["input_tokens"], first["output_tokens"], first["cache_read_tokens"], first["reasoning_tokens"]) == (1200, 40, 800, 12)
    assert steps[2]["input_tokens"] is None
    call, result = steps[3], steps[4]
    assert call["tool_name"] == "read_file" and call["tool_call_id"] == "call_1"
    assert json.loads(call["tool_input"]) == {"absolute_path": f"{ROOT}/src/client.py"}
    assert result["role"] == "tool" and result["tool_call_id"] == "call_1" and not result["is_error"]
    assert "def fetch()" in result["tool_output"]
    # fragments of one message are merged; the later usage wins
    assert steps[5]["tool_name"] == "run_shell_command" and steps[5]["input_tokens"] == 1500
    assert steps[6]["is_error"] and steps[6]["tool_output"] == "1 failed"
    assert json.loads(steps[0]["raw"])["uuid"] == "u1"
    assert all(s["timestamp"] is not None for s in steps)


def test_subagent_transcript(home: Path):
    sub = home / "projects" / PROJECT / "subagents" / SID
    base = {"sessionId": SID, "cwd": ROOT, "version": "0.29.9", "agentId": "explore-7f3c", "agentName": "Explore", "isSidechain": True}
    recs = [
        {**base, "uuid": "s1", "parentUuid": None, "timestamp": "2026-11-02T09:01:00Z", "type": "user", "message": _user("Find where retries are configured")},
        {**base, "uuid": "s2", "parentUuid": "s1", "timestamp": "2026-11-02T09:01:02Z", "type": "assistant", "message": {"role": "model", "parts": [{"functionCall": {"id": "g1", "name": "grep_search", "args": {"pattern": "retry"}}}]}},
        {**base, "uuid": "s3", "parentUuid": "s2", "timestamp": "2026-11-02T09:01:03Z", "type": "tool_result", "message": {"role": "user", "parts": [{"functionResponse": {"id": "g1", "name": "grep_search", "response": {"output": "src/client.py:3: retries = 0"}}}]}, "toolCallResult": {"callId": "g1"}},
        {**base, "uuid": "s4", "parentUuid": "s3", "timestamp": "2026-11-02T09:01:05Z", "type": "assistant", "message": {"role": "model", "parts": [{"text": "Retries live in src/client.py."}]}, "usageMetadata": {"promptTokenCount": 300, "candidatesTokenCount": 9}},
    ]
    p = _write_jsonl(sub / "agent-explore-7f3c.jsonl", recs, junk=False)
    (sub / "agent-explore-7f3c.meta.json").write_text(json.dumps({"agentId": "explore-7f3c", "agentType": "Explore", "description": "Find retry config", "parentSessionId": SID, "toolUseId": "call_9", "parentAgentId": None, "createdAt": "2026-11-02T09:01:00Z"}))

    [src] = QwenCode().discover()
    assert src.key == f"qwen-code:{SID}/agent-explore-7f3c" and src.path == p

    [parsed] = QwenCode().parse(p)
    assert parsed.meta["session_id"] == f"{SID}:explore-7f3c"
    assert parsed.meta["parent_session_id"] == SID
    assert parsed.meta["title"] == "Find retry config" and parsed.meta["cwd"] == ROOT
    assert json.loads(parsed.meta["extra"])["agent_type"] == "Explore"
    assert _kinds(parsed) == [S.USER_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT, S.ASSISTANT_MESSAGE]
    assert parsed.steps[0]["prompt_source"] == "subagent"
    assert parsed.steps[3]["output_tokens"] == 9


def test_legacy_gemini_style_session(home: Path):
    project_hash = hashlib.sha256(ROOT.encode()).hexdigest()
    doc = {
        "sessionId": "0f0e0d0c-aaaa-4bbb-8ccc-dddddddddddd",
        "projectHash": project_hash,
        "startTime": "2025-09-01T10:00:00.000Z",
        "lastUpdated": "2025-09-01T10:02:00.000Z",
        "messages": [
            {"id": "m1", "timestamp": "2025-09-01T10:00:00.000Z", "type": "user", "content": [{"text": "List the tests"}]},
            {
                "id": "m2",
                "timestamp": "2025-09-01T10:00:05.000Z",
                "type": "qwen",
                "content": [{"text": "Two test files."}],
                "thoughts": [{"subject": "Plan", "description": "List the folder", "timestamp": "2025-09-01T10:00:03.000Z"}],
                "tokens": {"input": 500, "output": 25, "cached": 0, "thoughts": 4, "total": 529},
                "model": "qwen3-coder-plus",
                "toolCalls": [
                    {"id": "ls_1", "name": "list_directory", "args": {"path": f"{ROOT}/tests"}, "status": "success", "timestamp": "2025-09-01T10:00:04.000Z", "result": [{"functionResponse": {"id": "ls_1", "name": "list_directory", "response": {"output": "test_a.py\ntest_b.py"}}}]}
                ],
            },
        ],
    }
    p = home / "tmp" / project_hash / "chats" / "session-2025-09-01T10-00-0f0e0d0c.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps(doc, indent=2))
    bad = p.with_name("session-2025-09-02T10-00-deadbeef.json")
    bad.write_text("{ broken")

    srcs = list(QwenCode().discover())
    assert {s.path for s in srcs} == {p, bad}
    assert QwenCode().parse(bad) == []

    [parsed] = QwenCode().parse(p)
    assert parsed.meta["session_id"] == doc["sessionId"]
    assert parsed.meta["cwd"] == ROOT  # recovered: sha256 of a path the session mentions
    assert _kinds(parsed) == [S.USER_MESSAGE, S.REASONING, S.ASSISTANT_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT]
    assert parsed.steps[1]["model"] == "qwen3-coder-plus" and parsed.steps[1]["input_tokens"] == 500
    assert parsed.steps[4]["tool_output"] == "test_a.py\ntest_b.py"


def test_malformed_and_empty_files_are_skipped(home: Path):
    chats = home / "projects" / PROJECT / "chats"
    chats.mkdir(parents=True)
    (chats / f"{SID}.jsonl").write_text("not json at all\n[1, 2]\n")
    [src] = QwenCode().discover()
    assert QwenCode().parse(src.path) == []
    assert QwenCode().parse(chats / "missing.jsonl") == []


def test_roots(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("QWEN_CODE_DATA_DIR", raising=False)
    home = tmp_path / "qhome"
    home.mkdir()
    (home / "settings.json").write_text(json.dumps({"advanced": {"runtimeOutputDir": str(tmp_path / "out")}}))
    monkeypatch.setenv("QWEN_HOME", str(home))
    monkeypatch.setenv("QWEN_RUNTIME_DIR", str(tmp_path / "rt"))
    assert qwen_code.qwen_dirs() == [tmp_path / "rt", tmp_path / "out", home]
    monkeypatch.setenv("QWEN_CODE_DATA_DIR", str(tmp_path / "only"))
    assert qwen_code.qwen_dirs() == [tmp_path / "only"]
    assert list(QwenCode().discover()) == []
