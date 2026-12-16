"""Goose adapter tests. Fixtures are synthetic content in goose's two storage layouts: the SQLite
sessions.db (table definitions in fixtures/goose/schema.sql come from goose v1.63.0) and the older
one-file-per-session JSONL."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters import goose as g
from pittari.adapters.goose import Goose

FIX = Path(__file__).parent / "fixtures" / "goose"
ROOT = "/work/demo/widget-service"
T = 1762076100  # seconds


@pytest.fixture
def data(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.delenv("GOOSE_PATH_ROOT", raising=False)
    monkeypatch.setenv("GOOSE_DATA_DIR", str(tmp_path / "goose"))
    (tmp_path / "goose" / "sessions").mkdir(parents=True)
    return tmp_path / "goose"


def _msg(role: str, created: int, content: list, mid: str, **meta) -> dict:
    return {"id": mid, "role": role, "created": created, "content": content, "metadata": {"userVisible": True, "agentVisible": True, **meta}}


def _main_messages() -> list[dict]:
    secret = "ghp_" + "Zq8xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
    usage = {"inputTokens": 2100, "outputTokens": 64, "totalTokens": 2164, "cacheReadTokens": 1500, "cacheWriteTokens": 300}
    inference = {"provider": "anthropic", "requestedModel": "claude-sonnet-4-5", "resolvedModel": "claude-sonnet-4-5-20250929"}
    return [
        _msg("user", T, [{"type": "text", "text": "Add a retry to the widget client"}], "m1"),
        _msg(
            "assistant",
            T + 4,
            [
                {"type": "thinking", "thinking": "Read the client first.", "signature": "sig"},
                {"type": "text", "text": "Reading the client."},
                {"type": "toolRequest", "id": "toolu_1", "toolCall": {"status": "success", "value": {"name": "developer__text_editor", "arguments": {"command": "view", "path": f"{ROOT}/src/client.py"}}}},
            ],
            "m2",
            usage=usage,
            inference=inference,
        ),
        _msg("user", T + 5, [{"type": "toolResponse", "id": "toolu_1", "toolResult": {"status": "success", "value": {"content": [{"type": "text", "text": f"TOKEN = '{secret}'\ndef fetch(): ..."}], "isError": False}}}], "m3", userVisible=False),
        _msg(
            "assistant",
            T + 8,
            [{"type": "toolRequest", "id": "toolu_2", "toolCall": {"status": "success", "value": {"name": "developer__shell", "arguments": {"command": "pytest -q"}}}}],
            "m4",
            usage={"inputTokens": 2300, "outputTokens": 20},
            inference=inference,
        ),
        _msg("user", T + 12, [{"type": "toolResponse", "id": "toolu_2", "toolResult": {"status": "error", "error": "-32603: command exited with 1", "error_data": {"code": -32603, "message": "command exited with 1"}}}], "m5"),
        _msg("assistant", T + 13, [{"type": "systemNotification", "notificationType": "thinkingMessage", "msg": "Thinking..."}], "m6"),
        _msg("user", T + 20, [{"type": "text", "text": "No, don't sleep. Use the existing backoff helper."}], "m7"),
        _msg("user", T + 21, [{"type": "text", "text": "<info-msg>Current date: 2026-11-02</info-msg>"}], "m8", userVisible=False, turnContext=True),
        _msg("assistant", T + 25, [{"type": "text", "text": "Switched to the backoff helper."}], "m9", usage={"inputTokens": 900, "outputTokens": 30}),
        _msg("assistant", T + 26, [{"type": "error", "kind": "contextLengthExceeded", "message": "context limit reached"}], "m10"),
    ]


def _db(sessions_dir: Path) -> Path:
    db = sessions_dir / g.DB_NAME
    with closing(sqlite3.connect(db)) as c:
        c.executescript((FIX / "schema.sql").read_text())
        c.commit()
    return db


def _add_session(db: Path, sid: str, messages: list[dict], **cols) -> None:
    row = {"id": sid, "working_dir": ROOT, "created_at": "2026-11-02 09:35:00", "updated_at": "2026-11-02 09:40:00", **cols}
    with closing(sqlite3.connect(db)) as c:
        c.execute(f"insert into sessions ({', '.join(row)}) values ({', '.join('?' * len(row))})", tuple(row.values()))
        for m in messages:
            c.execute(
                "insert into messages (message_id, session_id, role, content_json, created_timestamp, metadata_json) values (?,?,?,?,?,?)",
                (m["id"], sid, m["role"], json.dumps(m["content"]), m["created"], json.dumps(m["metadata"])),
            )
        c.commit()


def _kinds(parsed) -> list[str]:
    return [s["kind"] for s in parsed.steps]


def test_sqlite_session(data: Path):
    db = _db(data / "sessions")
    config = json.dumps({"model_name": "claude-sonnet-4-5", "temperature": None, "max_tokens": None, "toolshim": False, "toolshim_model": None})
    _add_session(db, "20261102_1", _main_messages(), name="Widget retry", description="retry", model_config_json=config, provider_name="anthropic", session_type="user")
    _add_session(db, "20261102_2", [_msg("user", T, [{"type": "text", "text": "title this"}], "h1")], session_type="hidden")
    _add_session(db, "20261102_3", [], session_type="user")

    srcs = list(Goose().discover())
    assert [s.key for s in srcs] == ["goose:20261102_1"]
    assert str(srcs[0].path) == f"{db}#20261102_1" and srcs[0].fingerprint.startswith("db:")

    [parsed] = Goose().parse(srcs[0].path)
    meta, steps = parsed.meta, parsed.steps
    assert meta["agent"] == "goose" and meta["session_id"] == "20261102_1"
    assert meta["title"] == "Widget retry" and meta["cwd"] == ROOT
    assert meta["model"] == "claude-sonnet-4-5"
    assert meta["started_at"] == S.parse_ts("2026-11-02T09:35:00Z")
    assert meta["parent_session_id"] is None
    assert json.loads(meta["extra"]) == {"storage": "sqlite", "session_type": "user", "provider": "anthropic", "goose_mode": "auto"}
    assert "input_tokens" not in meta  # messages carry their own usage

    assert _kinds(parsed) == [
        S.USER_MESSAGE,
        S.REASONING,
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.USER_MESSAGE,
        S.SYSTEM,  # per-turn context injected by goose
        S.ASSISTANT_MESSAGE,
        S.SYSTEM,  # provider error
    ]
    prompts = [s for s in steps if s["kind"] == S.USER_MESSAGE]
    assert [s["text"] for s in prompts] == ["Add a retry to the widget client", "No, don't sleep. Use the existing backoff helper."]
    assert all(s["prompt_source"] == "human" for s in prompts)

    first = steps[1]
    assert first["model"] == "claude-sonnet-4-5-20250929"
    assert (first["input_tokens"], first["output_tokens"], first["cache_read_tokens"], first["cache_write_tokens"]) == (2100, 64, 1500, 300)
    assert steps[2]["input_tokens"] is None
    call, result = steps[3], steps[4]
    assert call["tool_name"] == "developer__text_editor" and call["tool_call_id"] == "toolu_1"
    assert json.loads(call["tool_input"])["command"] == "view"
    assert result["role"] == "tool" and result["tool_name"] == "developer__text_editor" and not result["is_error"]
    assert "def fetch()" in result["tool_output"]
    assert steps[6]["is_error"] and "command exited with 1" in steps[6]["tool_output"]
    assert steps[10]["is_error"] and "context limit reached" in steps[10]["text"]
    assert json.loads(steps[0]["raw"])["id"] == "m1"
    assert all(s["timestamp"] is not None for s in steps)


def test_subagent_session_and_session_totals(data: Path):
    db = _db(data / "sessions")
    _add_session(db, "20261102_1", _main_messages()[:1], session_type="user")
    msgs = [
        _msg("user", T + 30, [{"type": "text", "text": "Find where retries are configured"}], "s1"),
        {"id": "s2", "role": "assistant", "created": T + 31, "content": [{"type": "text", "text": "In src/client.py."}], "metadata": {}},
    ]
    _add_session(db, "20261102_4", msgs, session_type="sub_agent", parent_session_id="20261102_1", accumulated_input_tokens=400, accumulated_output_tokens=12)

    parsed = {p.meta["session_id"]: p for s in Goose().discover() for p in Goose().parse(s.path)}
    sub = parsed["20261102_4"]
    assert sub.meta["parent_session_id"] == "20261102_1"
    assert sub.steps[0]["prompt_source"] == "subagent"
    assert (sub.meta["input_tokens"], sub.meta["output_tokens"]) == (400, 12)  # no per-message usage
    assert _kinds(sub) == [S.USER_MESSAGE, S.ASSISTANT_MESSAGE]


def test_legacy_jsonl_and_import_dedupe(data: Path):
    sessions = data / "sessions"
    head = {"description": "fix the tests", "working_dir": ROOT, "message_count": 3, "input_tokens": 11, "output_tokens": 22, "accumulated_input_tokens": 111, "accumulated_output_tokens": 222}
    lines = [
        head,
        {"id": "l1", "role": "user", "created": T, "content": [{"type": "text", "text": "Run the tests"}]},
        {"role": "assistant", "created": T + 1, "content": [{"type": "toolRequest", "id": "c1", "toolCall": {"status": "success", "value": {"name": "developer__shell", "arguments": {"command": "pytest"}}}}]},
        {"role": "user", "created": T + 2, "content": [{"type": "toolResponse", "id": "c1", "toolResult": {"status": "success", "value": [{"type": "text", "text": "2 passed"}]}}]},
        {"role": "assistant", "created": T + 3, "content": [{"type": "text", "text": "All green."}]},
    ]
    p = sessions / "20250101_120000.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in lines) + "\n{broken\n")
    bad = sessions / "20250102_090000.jsonl"
    bad.write_text("{oops\n")

    srcs = list(Goose().discover())
    assert [s.key for s in srcs] == ["goose:20250101_120000", "goose:20250102_090000"]
    assert Goose().parse(bad) == []

    [parsed] = Goose().parse(p)
    assert parsed.meta["session_id"] == "20250101_120000" and parsed.meta["cwd"] == ROOT
    assert parsed.meta["title"] == "fix the tests"
    assert (parsed.meta["input_tokens"], parsed.meta["output_tokens"]) == (111, 222)
    assert _kinds(parsed) == [S.USER_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT, S.ASSISTANT_MESSAGE]
    assert parsed.steps[2]["tool_output"] == "2 passed" and parsed.steps[2]["tool_name"] == "developer__shell"

    # once goose has imported the file into SQLite, only the database copy is read
    db = _db(sessions)
    _add_session(db, "20250101_120000", [_msg("user", T, [{"type": "text", "text": "Run the tests"}], "l1")])
    keys = [s.key for s in Goose().discover()]
    assert keys.count("goose:20250101_120000") == 1
    assert any(str(s.path).endswith(".db#20250101_120000") for s in Goose().discover())


def test_old_schema_and_broken_db(data: Path):
    db = data / "sessions" / g.DB_NAME
    with closing(sqlite3.connect(db)) as c:  # schema version 1: no session_type, message_id or metadata_json
        c.executescript(
            "create table sessions (id text primary key, description text not null default '', working_dir text not null, created_at timestamp, updated_at timestamp);"
            "create table messages (id integer primary key autoincrement, session_id text not null, role text not null, content_json text not null, created_timestamp integer not null, timestamp timestamp, tokens integer);"
        )
        c.execute("insert into sessions values ('s1', 'old', ?, '2025-10-01 10:00:00', '2025-10-01 10:05:00')", (ROOT,))
        c.execute("insert into messages (session_id, role, content_json, created_timestamp) values ('s1', 'user', ?, ?)", (json.dumps([{"type": "text", "text": "hello"}]), T))
        c.execute("insert into messages (session_id, role, content_json, created_timestamp) values ('s1', 'assistant', 'not json', ?)", (T + 1,))
        c.commit()
    [src] = Goose().discover()
    [parsed] = Goose().parse(src.path)
    assert parsed.meta["title"] == "old" and _kinds(parsed) == [S.USER_MESSAGE]

    db.write_bytes(b"not a database")
    assert list(Goose().discover()) == []
    assert Goose().parse(Path(f"{db}#s1")) == []


def test_data_dir(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GOOSE_DATA_DIR", raising=False)
    monkeypatch.setenv("GOOSE_PATH_ROOT", str(tmp_path / "root"))
    assert g.goose_data() == tmp_path / "root" / "data"
    monkeypatch.setenv("GOOSE_PATH_ROOT", "relative/ignored")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    if g.os.name != "nt":
        assert g.goose_data() == tmp_path / "xdg" / "goose"
    monkeypatch.setenv("GOOSE_DATA_DIR", str(tmp_path / "missing"))
    assert list(Goose().discover()) == []
