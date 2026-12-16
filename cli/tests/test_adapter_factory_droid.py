"""Factory Droid adapter tests. Fixtures are synthetic sessions in the <uuid>.jsonl +
<uuid>.settings.json shape described by public Droid readers (agentsview, ccusage)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters.factory_droid import FactoryDroid

ROOT = "/work/demo/widget-service"
SLUG = "-work-demo-widget-service"
SID = "5b2c9e10-1111-4222-8333-444455556666"
CHILD = "6c3dae21-aaaa-4bbb-8ccc-dddddddddddd"
GHOST = "7d4ebf32-0000-4000-8000-000000000000"


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("DROID_DATA_DIR", str(tmp_path / ".factory"))
    (tmp_path / ".factory" / "sessions" / SLUG).mkdir(parents=True)
    return tmp_path / ".factory"


def _m(mid: str, ts: str, role: str, content, **msg) -> dict:
    return {"type": "message", "id": mid, "timestamp": f"2026-11-02T09:{ts}Z", "parentId": None, "message": {"role": role, "content": content, **msg}}


def _main() -> list[dict]:
    secret = "sk-" + "proj-" + "Zq8xxxxxxxxxxxxxxxxxxxxx"
    return [
        {"type": "session_start", "id": SID, "title": "Widget retry", "owner": "someone", "cwd": ROOT, "version": 2},
        _m("m0", "00:00", "user", [{"type": "text", "text": "<system-reminder>Today is Monday.</system-reminder>"}], visibility="llm_only"),
        _m("m1", "00:01", "user", [{"type": "text", "text": "<system-reminder>Attached image local file paths: /tmp/a.png</system-reminder>\nAdd a retry to the widget client"}, {"type": "image", "source": {"type": "base64", "data": "AAAA"}}]),
        _m(
            "m2",
            "00:05",
            "assistant",
            [
                {"type": "thinking", "thinking": "Read the client first.", "signature": "s"},
                {"type": "text", "text": "Reading the client."},
                {"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {"file_path": f"{ROOT}/src/client.py"}},
            ],
            modelId="claude-sonnet-4-5-20250929",
            reasoningEffort="medium",
            apiProvider="anthropic",
        ),
        _m("m3", "00:06", "user", [{"type": "tool_result", "tool_use_id": "toolu_1", "content": [{"type": "text", "text": f"KEY = '{secret}'\ndef fetch(): ..."}]}]),
        _m("m4", "00:08", "assistant", [{"type": "tool_use", "id": "toolu_2", "name": "Execute", "input": {"command": "pytest -q"}}], modelId="claude-sonnet-4-5-20250929"),
        _m("m5", "00:12", "user", [{"type": "tool_result", "tool_use_id": "toolu_2", "content": "1 failed", "is_error": True}]),
        {"type": "todo_state", "timestamp": "2026-11-02T09:00:13Z", "todos": []},
        _m("m6", "00:14", "user", [{"type": "text", "text": "MCP server github connected"}], visibility="user_only"),
        _m("m7", "00:20", "user", [{"type": "text", "text": "/model gpt-5"}]),
        _m("m8", "00:21", "user", "No, don't sleep. Use the existing backoff helper."),
        _m("m9", "00:25", "assistant", [{"type": "text", "text": "Switched to the backoff helper."}], modelId="gpt-5"),
        {"type": "session_end", "timestamp": "2026-11-02T09:00:30Z"},
    ]


def _write(path: Path, records: list[dict], junk: bool = True) -> Path:
    lines = [json.dumps(r) for r in records]
    if junk:
        lines.insert(2, "{broken")
    path.write_text("\n".join(lines) + "\n")
    return path


def _kinds(parsed) -> list[str]:
    return [s["kind"] for s in parsed.steps]


def test_session(home: Path):
    d = home / "sessions" / SLUG
    p = _write(d / f"{SID}.jsonl", _main())
    usage = {"inputTokens": 5000, "outputTokens": 300, "cacheCreationTokens": 700, "cacheReadTokens": 9000, "thinkingTokens": 40, "factoryCredits": 3}
    (d / f"{SID}.settings.json").write_text(json.dumps({"model": "gpt-5", "providerLock": "openai", "tokenUsage": usage, "childInclusiveTokenUsageBySessionId": {CHILD: {"inputTokens": 100, "outputTokens": 10}, GHOST: {"inputTokens": 50, "outputTokens": 5}}}))
    _write(d / f"{CHILD}.jsonl", [{"type": "session_start", "id": CHILD, "cwd": ROOT}], junk=False)
    (d / "notes.jsonl").write_text("{}\n")

    srcs = {s.key: s for s in FactoryDroid().discover()}
    assert set(srcs) == {f"droid:{SID}", f"droid:{CHILD}"}
    assert srcs[f"droid:{SID}"].path == p and srcs[f"droid:{SID}"].fingerprint.count("|") == 1

    [parsed] = FactoryDroid().parse(p)
    meta, steps = parsed.meta, parsed.steps
    assert meta["agent"] == "droid" and meta["session_id"] == SID
    assert meta["title"] == "Widget retry" and meta["cwd"] == ROOT and meta["model"] == "gpt-5"
    assert meta["parent_session_id"] is None
    assert meta["started_at"] == S.parse_ts("2026-11-02T09:00:00Z")
    # own totals plus the subagent that left no transcript; the one with a transcript counts itself
    assert (meta["input_tokens"], meta["output_tokens"], meta["cache_write_tokens"], meta["cache_read_tokens"], meta["reasoning_tokens"]) == (5050, 305, 700, 9000, 40)
    extra = json.loads(meta["extra"])
    assert extra["provider"] == "openai" and extra["subagents_without_transcript"] == [GHOST] and extra["project_dir"] == SLUG
    assert "owner" not in extra

    assert _kinds(parsed) == [
        S.SYSTEM,  # llm_only reminder
        S.SYSTEM,  # attached-image reminder peeled off the prompt
        S.USER_MESSAGE,
        S.REASONING,
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.SYSTEM,  # UI notice
        S.USER_COMMAND,
        S.USER_MESSAGE,
        S.ASSISTANT_MESSAGE,
    ]
    prompts = [s for s in steps if s["kind"] == S.USER_MESSAGE]
    assert [s["text"] for s in prompts] == ["Add a retry to the widget client\n[image]", "No, don't sleep. Use the existing backoff helper."]
    assert all(s["prompt_source"] == "human" for s in prompts)
    assert steps[3]["model"] == "claude-sonnet-4-5-20250929" and steps[4]["model"] is None
    assert steps[3]["input_tokens"] is None  # Droid records no per-message usage
    assert steps[5]["tool_name"] == "Read" and steps[5]["tool_call_id"] == "toolu_1"
    assert json.loads(steps[5]["tool_input"]) == {"file_path": f"{ROOT}/src/client.py"}
    assert steps[6]["role"] == "tool" and steps[6]["tool_name"] == "Read" and "def fetch()" in steps[6]["tool_output"]
    assert steps[8]["is_error"] and steps[8]["tool_output"] == "1 failed"
    assert steps[10]["text"] == "/model gpt-5"
    assert steps[12]["model"] == "gpt-5"
    assert json.loads(steps[0]["raw"])["id"] == "m0"
    assert all(s["timestamp"] is not None for s in steps)


def test_subagent_session(home: Path):
    d = home / "sessions" / SLUG
    recs = [
        {"type": "session_start", "id": CHILD, "title": "Find retry config", "cwd": ROOT, "callingSessionId": SID, "callingToolUseId": "toolu_9"},
        _m("c1", "01:00", "user", "Find where retries are configured"),
        _m("c2", "01:02", "assistant", [{"type": "text", "text": "In src/client.py."}], modelId="claude-haiku-4-5"),
    ]
    p = _write(d / f"{CHILD}.jsonl", recs, junk=False)
    (d / f"{CHILD}.settings.json").write_text(json.dumps({"tokenUsage": {"inputTokens": 100, "outputTokens": 10}}))
    [parsed] = FactoryDroid().parse(p)
    assert parsed.meta["parent_session_id"] == SID and parsed.meta["model"] == "claude-haiku-4-5"
    assert parsed.steps[0]["prompt_source"] == "subagent"
    assert (parsed.meta["input_tokens"], parsed.meta["output_tokens"]) == (100, 10)
    assert json.loads(parsed.meta["extra"])["calling_tool_use_id"] == "toolu_9"


def test_flat_and_malformed_files(home: Path):
    flat = home / "sessions" / f"{GHOST}.jsonl"
    flat.write_text("{not json\n[1]\n")
    assert [s.key for s in FactoryDroid().discover()] == [f"droid:{GHOST}"]
    assert FactoryDroid().parse(flat) == []
    assert FactoryDroid().parse(home / "sessions" / "missing.jsonl") == []


def test_missing_home(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DROID_DATA_DIR", str(tmp_path / "nothing"))
    assert list(FactoryDroid().discover()) == []
