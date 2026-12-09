"""Fixture tests for all Pittari AI tool adapters."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from pittari import adapters, schema


def _encode_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _pb_bytes(field: int, data: bytes) -> bytes:
    return _encode_varint((field << 3) | 2) + _encode_varint(len(data)) + data


def _pb_str(field: int, s: str) -> bytes:
    return _pb_bytes(field, s.encode("utf-8"))


def test_claude_code_adapter(tmp_path: Path, monkeypatch):
    proj = tmp_path / "projects" / "my-proj"
    proj.mkdir(parents=True)
    log = proj / "sess-001.jsonl"
    records = [
        {
            "type": "user",
            "sessionId": "sess-001",
            "cwd": str(tmp_path),
            "timestamp": "2026-10-01T10:00:00Z",
            "promptSource": "typed",
            "message": {"content": "Fix race condition in rate limiter"},
        },
        {
            "type": "assistant",
            "sessionId": "sess-001",
            "timestamp": "2026-10-01T10:00:10Z",
            "message": {
                "id": "m1",
                "model": "claude-sonnet-4-5",
                "usage": {"input_tokens": 1200, "output_tokens": 300},
                "content": [
                    {"type": "thinking", "thinking": "Inspecting redis lock"},
                    {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "pytest tests/test_rl.py"}},
                ],
            },
        },
        {
            "type": "user",
            "sessionId": "sess-001",
            "timestamp": "2026-10-01T10:00:15Z",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "FAILED 1 test", "is_error": True}]},
        },
        {
            "type": "user",
            "sessionId": "sess-001",
            "timestamp": "2026-10-01T10:00:30Z",
            "promptSource": "typed",
            "message": {"content": "No, don't mock Redis here—use the existing Lua token bucket script"},
        },
        {
            "type": "assistant",
            "sessionId": "sess-001",
            "timestamp": "2026-10-01T10:00:45Z",
            "message": {
                "id": "m2",
                "model": "claude-sonnet-4-5",
                "content": [
                    {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "pytest tests/test_rl.py"}},
                    {"type": "text", "text": "Updated to use the Lua script and all tests pass."},
                ],
            },
        },
        {
            "type": "user",
            "sessionId": "sess-001",
            "timestamp": "2026-10-01T10:00:50Z",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "t2", "content": "5 passed", "is_error": False}]},
        },
    ]
    log.write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))

    ad = adapters.get("claude")
    sources = list(ad.discover())
    assert len(sources) == 1
    parsed = ad.parse(sources[0].path)
    assert len(parsed) == 1
    p = parsed[0]
    schema.assign_sequence(p.steps)
    turns = schema.build_turns(p.meta["session_id"], p.meta["agent"], p.steps)
    assert len(turns) == 2
    assert turns[0]["next_user_message"].startswith("No, don't mock Redis")
    assert turns[1]["is_correction_turn"] is True


def test_codex_adapter(tmp_path: Path, monkeypatch):
    sdir = tmp_path / "sessions" / "2026" / "10" / "01"
    sdir.mkdir(parents=True)
    f = sdir / "rollout-2026-10-01-abc123.jsonl"
    lines = [
        {"type": "session_meta", "timestamp": "2026-10-01T11:00:00Z", "payload": {"id": "codex-1", "cwd": str(tmp_path), "source": "cli"}},
        {"type": "turn_context", "timestamp": "2026-10-01T11:00:01Z", "payload": {"model": "gpt-5-codex"}},
        {"type": "response_item", "timestamp": "2026-10-01T11:00:02Z", "payload": {"type": "message", "role": "user", "content": "Refactor parser"}},
        {"type": "response_item", "timestamp": "2026-10-01T11:00:05Z", "payload": {"type": "function_call", "call_id": "c1", "name": "shell", "arguments": '{"cmd":"cargo test"}'}},
        {"type": "response_item", "timestamp": "2026-10-01T11:00:08Z", "payload": {"type": "function_call_output", "call_id": "c1", "output": '{"output":"ok","metadata":{"exit_code":0}}'}},
        {"type": "response_item", "timestamp": "2026-10-01T11:00:10Z", "payload": {"type": "message", "role": "assistant", "content": "Done."}},
    ]
    f.write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))

    ad = adapters.get("codex")
    srcs = list(ad.discover())
    assert len(srcs) == 1
    parsed = ad.parse(srcs[0].path)
    assert parsed[0].meta["model"] == "gpt-5-codex"
    assert len(parsed[0].steps) == 4


def test_cursor_sqlite_adapter(tmp_path: Path, monkeypatch):
    gs = tmp_path / "globalStorage"
    gs.mkdir(parents=True)
    db = gs / "state.vscdb"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value TEXT)")
    comp = {
        "name": "Fix auth bug",
        "createdAt": 1759316400000,
        "lastUpdatedAt": 1759316500000,
        "modelConfig": {"modelName": "claude-3.7-sonnet"},
        "fullConversationHeadersOnly": [{"bubbleId": "b1"}, {"bubbleId": "b2"}],
    }
    con.execute("INSERT INTO cursorDiskKV VALUES (?, ?)", ("composerData:comp1", json.dumps(comp)))
    con.execute("INSERT INTO cursorDiskKV VALUES (?, ?)", ("bubbleId:comp1:b1", json.dumps({"type": 1, "bubbleId": "b1", "text": "Fix JWT verification"})))
    con.execute(
        "INSERT INTO cursorDiskKV VALUES (?, ?)",
        (
            "bubbleId:comp1:b2",
            json.dumps(
                {
                    "type": 2,
                    "bubbleId": "b2",
                    "text": "Updated verification",
                    "toolFormerData": {"name": "run_terminal_cmd", "toolCallId": "tc1", "rawArgs": '{"command":"npm test"}', "status": "completed", "result": "ok"},
                }
            ),
        ),
    )
    con.commit()
    con.close()
    monkeypatch.setenv("CURSOR_USER_DIR", str(tmp_path))

    ad = adapters.get("cursor")
    srcs = list(ad.discover())
    assert len(srcs) == 1
    parsed = ad.parse(srcs[0].path)
    assert parsed[0].meta["session_id"] == "comp1"
    assert len(parsed[0].steps) == 4


def test_antigravity_protobuf_and_jsonl(tmp_path: Path, monkeypatch):
    cdir = tmp_path / "conversations"
    cdir.mkdir(parents=True)
    db = cdir / "conv-42.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE steps (idx INT, step_type INT, status INT, step_payload BLOB)")
    con.execute("CREATE TABLE trajectory_meta (trajectory_id TEXT, cascade_id TEXT)")
    con.execute("INSERT INTO trajectory_meta VALUES ('tr1', 'cs1')")
    user_pb = _pb_bytes(19, _pb_str(2, "Optimize SQL query"))
    model_pb = _pb_bytes(20, _pb_str(1, "Added composite index") + _pb_str(3, "Checking EXPLAIN ANALYZE"))
    con.execute("INSERT INTO steps VALUES (0, 14, 3, ?)", (user_pb,))
    con.execute("INSERT INTO steps VALUES (1, 15, 3, ?)", (model_pb,))
    con.commit()
    con.close()

    jlog = tmp_path / "brain" / "conv-99" / ".system_generated" / "logs" / "transcript.jsonl"
    jlog.parent.mkdir(parents=True)
    jlog.write_text(
        json.dumps({"role": "user", "text": "Add retry logic", "timestamp": "2026-10-01T12:00:00Z"}) + "\n"
        + json.dumps({"role": "assistant", "text": "Added exponential backoff", "timestamp": "2026-10-01T12:00:05Z"}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ANTIGRAVITY_HOME", str(tmp_path))

    ad = adapters.get("antigravity")
    srcs = list(ad.discover())
    assert len(srcs) == 2
    parsed_all = [p for s in srcs for p in ad.parse(s.path)]
    assert len(parsed_all) == 2


def test_grok_windsurf_aider_exports_generic(tmp_path: Path, monkeypatch):
    # Grok
    gdir = tmp_path / "grok" / "sessions"
    gdir.mkdir(parents=True)
    (gdir / "g1.json").write_text(
        json.dumps({"id": "g1", "messages": [{"role": "user", "content": "Debug segfault"}, {"role": "assistant", "content": "Fixed null deref"}]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("GROK_HOME", str(tmp_path / "grok"))
    assert len(adapters.get("grok").parse(list(adapters.get("grok").discover())[0].path)) == 1

    # Windsurf
    wdir = tmp_path / "windsurf" / "cascade"
    wdir.mkdir(parents=True)
    (wdir / "w1.json").write_text(
        json.dumps({"id": "w1", "steps": [{"role": "user", "text": "Add caching"}, {"role": "assistant", "text": "Added LRU cache"}]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("WINDSURF_HOME", str(tmp_path / "windsurf"))
    assert len(adapters.get("windsurf").parse(list(adapters.get("windsurf").discover())[0].path)) == 1

    # Aider
    adir = tmp_path / "repo"
    adir.mkdir()
    (adir / ".aider.chat.history.md").write_text(
        "# aider chat started at 2026-10-01 12:00:00\n\n#### Fix linting error\n\nFixed unused import.\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AIDER_SEARCH_DIRS", str(adir))
    assert len(adapters.get("aider").parse(list(adapters.get("aider").discover())[0].path)) == 1

    # ChatGPT Export
    cgpt = tmp_path / "chatgpt.json"
    cgpt.write_text(
        json.dumps(
            [
                {
                    "id": "conv-1",
                    "title": "SQL deadlock",
                    "current_node": "n2",
                    "mapping": {
                        "n1": {"parent": None, "message": {"author": {"role": "user"}, "content": {"parts": ["Why is this deadlocking?"]}}},
                        "n2": {"parent": "n1", "message": {"author": {"role": "assistant"}, "content": {"parts": ["Lock ordering mismatch."]}}},
                    },
                }
            ]
        ),
        encoding="utf-8",
    )
    assert len(adapters.get("chatgpt").parse(cgpt)) == 1

    # Claude.ai Export
    cexp = tmp_path / "claude_exp.json"
    cexp.write_text(
        json.dumps([{"uuid": "c-1", "name": "Design", "chat_messages": [{"sender": "human", "text": "Hi"}, {"sender": "assistant", "text": "Hello"}]}]),
        encoding="utf-8",
    )
    assert len(adapters.get("claude-export").parse(cexp)) == 1
