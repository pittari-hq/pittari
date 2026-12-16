"""Crush adapter tests. Fixtures are synthetic sessions in a crush.db built from Crush's own
migrations (fixtures/crush/schema.sql), found through a projects.json like the one Crush keeps."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters.crush import Crush

FIX = Path(__file__).parent / "fixtures" / "crush"
SID = "5b7c1e9a-2f4d-4c8b-9a1e-3d6f0b2c4e8a"
CHILD = "msg-a2$$call_agent"
T = 1762076100


@pytest.fixture
def env(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.delenv("CRUSH_GLOBAL_DATA", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("CRUSH_DATA_DIR", str(tmp_path / "global"))
    (tmp_path / "global").mkdir()
    return tmp_path


def _parts(*parts: tuple[str, dict]) -> str:
    return json.dumps([{"type": t, "data": d} for t, d in parts])


def _make_db(project: Path) -> Path:
    db = project / ".crush" / "crush.db"
    db.parent.mkdir(parents=True)
    with closing(sqlite3.connect(db)) as c:
        c.executescript((FIX / "schema.sql").read_text())
        sess = "insert into sessions (id, parent_session_id, title, prompt_tokens, completion_tokens, cost, updated_at, created_at) values (?,?,?,?,?,?,?,?)"
        c.execute(sess, (SID, None, "Add retry to widget client", 5200, 310, 0.042, T + 60, T))
        c.execute(sess, (CHILD, SID, "Find callers", 800, 40, 0.004, T + 30, T + 20))
        c.execute(sess, (f"title-{SID}", SID, "Generate a title", 0, 0, 0, T, T))
        c.execute(sess, ("empty", None, "New Session", 0, 0, 0, T, T))
        msg = "insert into messages (id, session_id, role, parts, model, provider, is_summary_message, created_at, updated_at) values (?,?,?,?,?,?,?,?,?)"
        rows = [
            ("msg-u1", SID, "user", _parts(("text", {"text": "Add a retry to the widget client", "context": "<env>macOS</env>"}), ("binary", {"Path": "shot.png", "MIMEType": "image/png", "Data": "aGk="})), None, None, 0, T),
            (
                "msg-a1",
                SID,
                "assistant",
                _parts(
                    ("reasoning", {"thinking": "Read the client first.", "signature": "sig", "started_at": (T + 1) * 1000}),
                    ("text", {"text": "Reading the client."}),
                    ("tool_call", {"id": "call_1", "name": "view", "input": '{"file_path": "src/client.go"}', "finished": True, "started_at_ms": (T + 2) * 1000}),
                    ("finish", {"reason": "tool_use", "time": T + 3}),
                ),
                "claude-sonnet-4-5",
                "anthropic",
                0,
                T + 1,
            ),
            ("msg-t1", SID, "tool", _parts(("tool_result", {"tool_call_id": "call_1", "name": "view", "content": "package client", "is_error": False, "finished_at_ms": (T + 4) * 1000})), None, None, 0, T + 4),
            (
                "msg-a2",
                SID,
                "assistant",
                _parts(
                    ("tool_call", {"id": "call_2", "name": "bash", "input": '{"command": "go test ./..."}', "finished": True}),
                    ("tool_call", {"id": "call_agent", "name": "agent", "input": '{"prompt": "Find callers"}', "finished": True}),
                    ("finish", {"reason": "tool_use", "time": T + 5}),
                ),
                "gpt-5",
                "openai",
                0,
                T + 5,
            ),
            (
                "msg-t2",
                SID,
                "tool",
                _parts(
                    ("tool_result", {"tool_call_id": "call_2", "name": "bash", "content": "", "is_error": False, "outcome": "denied"}),
                    ("tool_result", {"tool_call_id": "call_agent", "name": "agent", "content": "Two callers.", "is_error": False}),
                ),
                None,
                None,
                0,
                T + 6,
            ),
            ("msg-u2", SID, "user", _parts(("shell_command", {"command": "git status", "output": "clean", "exit_code": 0})), None, None, 0, T + 7),
            ("msg-u3", SID, "user", _parts(("text", {"text": "/review"})), None, None, 0, T + 8),
            ("msg-a3", SID, "assistant", _parts(("text", {"text": "Partial"}), ("finish", {"reason": "canceled", "time": T + 9})), "gpt-5", "openai", 0, T + 9),
            ("msg-s1", SID, "assistant", _parts(("text", {"text": "Summary: added retry."}), ("finish", {"reason": "end_turn", "time": T + 10})), "gpt-5", "openai", 1, T + 10),
            ("msg-u4", SID, "user", _parts(("text", {"text": "Continue.", "hidden": True})), None, None, 0, T + 11),
            ("msg-a4", SID, "assistant", _parts(("finish", {"reason": "error", "time": T + 12, "message": "Rate limited", "details": "429"})), "gpt-5", "openai", 0, T + 12),
            ("msg-c1", CHILD, "user", _parts(("text", {"text": "Find callers"})), None, None, 0, T + 20),
            ("msg-c2", CHILD, "assistant", _parts(("text", {"text": "Two callers."}), ("finish", {"reason": "end_turn", "time": T + 21})), "claude-haiku-4-5", "anthropic", 0, T + 21),
            ("msg-t9", f"title-{SID}", "user", _parts(("text", {"text": "Generate a title"})), None, None, 0, T),
        ]
        for r in rows:
            c.execute(msg, (*r, r[-1]))
        c.commit()
    return db


def test_discover_and_parse(env: Path):
    project = env / "work" / "widget-service"
    db = _make_db(project)
    (env / "global" / "projects.json").write_text(
        json.dumps(
            {
                "projects": [
                    {"path": str(project / "api"), "data_dir": str(project / ".crush"), "last_accessed": "2026-11-02T10:15:00Z"},
                    {"path": str(project), "data_dir": str(project / ".crush"), "last_accessed": "2026-11-01T10:15:00Z"},
                    {"path": str(env / "gone"), "data_dir": str(env / "gone" / ".crush"), "last_accessed": "2026-11-01T10:15:00Z"},
                ]
            }
        )
    )
    adapter = Crush()
    sources = {s.key: s for s in adapter.discover()}
    assert set(sources) == {f"crush:{SID}", f"crush:{CHILD}"}
    assert sources[f"crush:{SID}"].path == Path(f"{db}#{SID}")

    [main] = adapter.parse(sources[f"crush:{SID}"].path)
    meta, steps = main.meta, main.steps
    assert meta["agent"] == "crush" and meta["session_id"] == SID
    assert meta["cwd"] == str(project) and meta["title"] == "Add retry to widget client"
    assert meta["started_at"] == S.parse_ts(T) and meta["parent_session_id"] is None
    assert meta["model"] == "gpt-5"
    assert json.loads(meta["extra"]) == {"prompt_tokens": 5200, "completion_tokens": 310, "cost": 0.042, "database": str(db)}
    assert [s["kind"] for s in steps] == [
        S.SYSTEM,  # text context
        S.USER_MESSAGE,
        S.USER_MESSAGE,  # [image/png]
        S.REASONING,
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_RESULT,
        S.USER_COMMAND,  # !git status
        S.SYSTEM,
        S.USER_COMMAND,  # /review
        S.ASSISTANT_MESSAGE,
        S.SYSTEM,  # canceled
        S.SYSTEM,  # summary
        S.SYSTEM,  # hidden continuation
        S.SYSTEM,  # error
    ]
    assert steps[1]["text"] == "Add a retry to the widget client" and steps[1]["prompt_source"] == "human"
    assert steps[2]["text"] == "[image/png]" and "aGk=" not in steps[2]["raw"]
    assert steps[3]["timestamp"] == S.parse_ts(T + 1) and steps[3]["model"] == "claude-sonnet-4-5" and "sig" not in steps[3]["raw"]
    assert json.loads(steps[5]["tool_input"]) == {"file_path": "src/client.go"} and steps[5]["timestamp"] == S.parse_ts(T + 2)
    assert steps[6]["tool_call_id"] == "call_1" and steps[6]["tool_output"] == "package client" and steps[6]["is_error"] is False
    assert steps[9]["is_error"] is True  # denied
    assert steps[12]["text"] == "clean" and steps[13]["text"] == "/review"
    assert steps[15]["text"] == "turn_aborted"
    assert steps[18]["is_error"] is True and steps[18]["text"] == "Rate limited: 429"

    [child] = adapter.parse(sources[f"crush:{CHILD}"].path)
    assert child.meta["parent_session_id"] == SID and child.meta["cwd"] == str(project)
    assert [s["kind"] for s in child.steps] == [S.USER_MESSAGE, S.ASSISTANT_MESSAGE]
    assert child.steps[0]["prompt_source"] == "subagent" and child.meta["model"] == "claude-haiku-4-5"

    assert adapter.parse(Path(f"{db}#missing")) == []
    assert adapter.parse(Path(f"{env}/nope.db#{SID}")) == []


def test_malformed_and_missing(env: Path):
    assert list(Crush().discover()) == []  # no projects.json
    bad = env / "bad" / ".crush"
    bad.mkdir(parents=True)
    (bad / "crush.db").write_bytes(b"not a database")
    (env / "global" / "projects.json").write_text(json.dumps({"projects": [{"path": str(env / "bad"), "data_dir": str(bad)}]}))
    assert list(Crush().discover()) == []
    (env / "global" / "projects.json").write_text("{oops")
    assert list(Crush().discover()) == []
