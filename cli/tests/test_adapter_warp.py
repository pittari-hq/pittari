"""Warp adapter tests. The database uses the tables from Warp's ``crates/persistence/src/schema.rs``
and the task blobs are protobuf ``warp.multi_agent.v1.Task`` messages, encoded here by hand with
the field numbers from warp-proto-apis. All content is made up."""

from __future__ import annotations

import json
import sqlite3
import struct
from contextlib import closing
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters.warp import Warp

CONV = "3f2a1b0c-1111-4aaa-8bbb-000000000001"
CHILD = "3f2a1b0c-2222-4aaa-8bbb-000000000002"
BROKEN = "3f2a1b0c-3333-4aaa-8bbb-000000000003"
EMPTY = "3f2a1b0c-4444-4aaa-8bbb-000000000004"
T0 = 1_793_000_000  # 2026-10-26


# --- a minimal protobuf encoder ------------------------------------------------------------


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def f(num: int, v) -> bytes:
    """One field: int -> varint, float -> double, str/bytes -> length-delimited."""
    if isinstance(v, bool) or isinstance(v, int):
        return _varint(num << 3) + _varint(int(v))
    if isinstance(v, float):
        return _varint(num << 3 | 1) + struct.pack("<d", v)
    b = v.encode() if isinstance(v, str) else v
    return _varint(num << 3 | 2) + _varint(len(b)) + b


def msg(*fields: bytes) -> bytes:
    return b"".join(fields)


def ts(sec: int) -> bytes:
    return msg(f(1, T0 + sec), f(2, 500))


def message(mid: str, sec: int, kind: int, body: bytes, request: str = "", task: str = "") -> bytes:
    return msg(f(1, mid), f(11, task), f(13, request), f(14, ts(sec)), f(kind, body))


def context(pwd: str, branch: str) -> bytes:
    return msg(f(1, msg(f(1, pwd))), f(11, msg(f(1, branch), f(2, branch))))


def entry(key: str, value: bytes) -> bytes:
    return msg(f(1, key), f(2, value))


def charges(model: str, inp: int, out: int, cread: int = 0, cwrite: int = 0) -> bytes:
    tokens = msg(f(1, inp), f(2, out), f(3, cread), f(4, cwrite))
    inference = msg(f(1, tokens))
    usage = msg(f(1, entry(model, inference)))
    return msg(f(2, msg(f(1, entry("primary_agent", usage)))), f(4, 1))


def struct_value(v) -> bytes:
    if isinstance(v, str):
        return f(3, v)
    if isinstance(v, bool):
        return f(4, v)
    return f(2, float(v))


def root_task() -> bytes:
    msgs = [
        message("m-01", 0, 2, msg(f(1, "Why does the retry test fail?"), f(2, context("/work/acme/api", "fix-retry"))), "req-1"),
        message("m-02", 1, 25, msg(f(1, "claude-4-5-sonnet"), f(2, "Claude Sonnet 4.5")), "req-1"),
        message("m-03", 2, 15, msg(f(1, "Run the test first.")), "req-1"),
        message("m-04", 3, 3, msg(f(1, "Running the test.")), "req-1"),
        message("m-05", 4, 4, msg(f(1, "call-1"), f(2, msg(f(1, "pytest tests/test_retry.py -q"), f(2, True)))), "req-1"),
        message("m-06", 5, 4, msg(f(1, "call-2"), f(9, msg(f(1, "def retry"), f(1, "backoff"), f(2, "src")))), "req-1"),
        message("m-07", 6, 4, msg(f(1, "call-3"), f(12, msg(f(1, "list_issues"), f(2, msg(f(1, entry("state", struct_value("open"))), f(1, entry("limit", struct_value(5)))))))), "req-1"),
        message("m-08", 7, 30, charges("claude-4-5-sonnet", 5200, 300, 4000, 150), "req-1"),
        message("m-09", 8, 5, msg(f(1, "call-1"), f(2, msg(f(3, "pytest tests/test_retry.py -q"), f(5, msg(f(1, "1 failed in 0.21s"), f(2, 1))))), f(11, context("/work/acme/api", "fix-retry")))),
        message("m-10", 9, 5, msg(f(1, "call-2"), f(9, msg(f(2, msg(f(1, "path not found: src"))))))),
        message("m-11", 10, 5, msg(f(1, "call-3"), f(14, b""))),
        message("m-12", 11, 4, msg(f(1, "call-4"), f(19, msg(f(1, "task-sub"), f(2, "Find callers of retry()")))), "req-2"),
        message("m-13", 20, 3, msg(f(1, "The backoff never sleeps; fixed it.")), "req-2"),
        message("m-14", 21, 30, charges("claude-4-5-sonnet", 6100, 80), "req-2"),
        message("m-15", 22, 16, msg(f(1, msg(f(1, "User asked about the retry test; fixed the backoff."), f(2, 42))))),
        message("m-16", 23, 2, msg(f(1, "thanks, stop there")), "req-3"),
        message("m-17", 24, 30, msg(f(4, 2)), "req-3"),
    ]
    return msg(f(1, "task-root"), f(2, "Fix the retry test"), *[f(5, m) for m in msgs])


def sub_task() -> bytes:
    msgs = [
        message("s-01", 12, 3, msg(f(1, "Searching for callers.")), "req-s", "task-sub"),
        message("s-02", 13, 4, msg(f(1, "call-s1"), f(15, msg(f(1, "**/*.py"), f(2, "/work/acme/api")))), "req-s", "task-sub"),
        message("s-03", 14, 5, msg(f(1, "call-s1"), f(19, msg(f(1, msg(f(1, msg(f(1, "fetch.py")))))))), "", "task-sub"),
        message("s-04", 15, 30, charges("gpt-5-mini", 900, 40), "req-s", "task-sub"),
    ]
    return msg(f(1, "task-sub"), f(2, "Find callers"), f(3, msg(f(1, "task-root"))), *[f(5, m) for m in msgs])


def child_task() -> bytes:
    msgs = [
        message("c-01", 30, 2, msg(f(1, "Review the retry fix")), "req-c"),
        message("c-02", 31, 3, msg(f(1, "Looks right.")), "req-c"),
    ]
    return msg(f(1, "task-child"), *[f(5, m) for m in msgs])


@pytest.fixture
def db(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "warp"
    root.mkdir()
    monkeypatch.setenv("WARP_DATA_DIR", str(root))
    path = root / "warp.sqlite"
    with closing(sqlite3.connect(path)) as c:
        c.executescript(
            """
            CREATE TABLE agent_conversations (id INTEGER PRIMARY KEY NOT NULL, conversation_id TEXT NOT NULL,
              conversation_data TEXT NOT NULL, last_modified_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, summary TEXT);
            CREATE TABLE agent_tasks (id INTEGER PRIMARY KEY NOT NULL, conversation_id TEXT NOT NULL, task_id TEXT NOT NULL,
              task BLOB NOT NULL, last_modified_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE ai_queries (id INTEGER PRIMARY KEY NOT NULL, exchange_id TEXT NOT NULL, conversation_id TEXT NOT NULL,
              start_ts DATETIME NOT NULL, input TEXT NOT NULL, working_directory TEXT, output_status TEXT NOT NULL,
              model_id TEXT NOT NULL DEFAULT '', planning_model_id TEXT NOT NULL DEFAULT '', coding_model_id TEXT NOT NULL DEFAULT '');
            """
        )
        conv = "INSERT INTO agent_conversations (conversation_id, conversation_data, last_modified_at, summary) VALUES (?,?,?,?)"
        task = "INSERT INTO agent_tasks (conversation_id, task_id, task, last_modified_at) VALUES (?,?,?,?)"
        usage = {"was_summarized": True, "context_window_usage": 0.4, "credits_spent": 3.5,
                 "token_usage": [{"model_id": "claude-4-5-sonnet", "warp_tokens": 11300, "byok_tokens": 0}]}
        c.execute(conv, (CONV, json.dumps({"server_conversation_token": "srv-" + "conv-9f8e7d", "conversation_usage_metadata": usage}),
                         "2026-10-26 08:00:30.000000",
                         json.dumps({"initial_query": "Why does the retry test fail?", "title": "Fix the retry test",
                                     "initial_working_directory": "/work/acme/api", "is_restorable": True})))
        c.execute(task, (CONV, "task-root", root_task(), "2026-10-26 08:00:30"))
        c.execute(task, (CONV, "task-sub", sub_task(), "2026-10-26 08:00:20"))
        c.execute(conv, (CHILD, json.dumps({"server_conversation_token": None, "parent_conversation_id": CONV, "agent_name": "reviewer"}),
                         "2026-10-26 08:01:00", None))
        c.execute(task, (CHILD, "task-child", child_task(), "2026-10-26 08:01:00"))
        c.execute("INSERT INTO ai_queries (exchange_id, conversation_id, start_ts, input, working_directory, output_status, model_id) VALUES (?,?,?,?,?,?,?)",
                  ("ex-1", CHILD, "2026-10-26 08:00:30", "[]", "/work/acme/review", "Succeeded", "gpt-5"))
        c.execute(conv, (BROKEN, "{not json", "2026-10-26 09:00:00", "nope"))
        c.execute(task, (BROKEN, "task-x", b"\x0a\xff\xff\xff", "2026-10-26 09:00:00"))
        c.execute(conv, (EMPTY, "{}", "2026-10-26 09:00:00", None))
        c.commit()
    return path


def _sources() -> dict:
    return {s.key: s for s in Warp().discover()}


def test_discover(db: Path):
    srcs = _sources()
    assert set(srcs) == {f"warp:{x}" for x in (CONV, CHILD, BROKEN)}  # no tasks: nothing to read
    assert Warp().parse(srcs[f"warp:{BROKEN}"].path) == []
    assert Warp().parse(Path(f"{db}#missing")) == []


def test_fingerprint_changes_with_tasks(db: Path):
    before = _sources()[f"warp:{CHILD}"].fingerprint
    with closing(sqlite3.connect(db)) as c:
        c.execute("UPDATE agent_tasks SET last_modified_at = '2026-10-26 08:05:00' WHERE conversation_id = ?", (CHILD,))
        c.commit()
    assert _sources()[f"warp:{CHILD}"].fingerprint != before


def test_conversation(db: Path):
    [p] = Warp().parse(_sources()[f"warp:{CONV}"].path)
    m = p.meta
    assert m["agent"] == "warp" and m["session_id"] == CONV
    assert m["title"] == "Fix the retry test"
    assert m["cwd"] == "/work/acme/api" and m["git_branch"] == "fix-retry"
    assert m["model"] == "claude-4-5-sonnet"
    assert m["started_at"] == S.parse_ts(T0 + 0.0000005)
    assert m["parent_session_id"] is None
    extra = json.loads(m["extra"])
    assert extra["credits_spent"] == 3.5 and extra["tasks"] == 2
    assert "server_conversation_token" not in m["extra"] and "srv-conv" not in m["extra"]

    kinds = [s["kind"] for s in p.steps]
    assert kinds == [
        S.USER_MESSAGE, S.REASONING, S.ASSISTANT_MESSAGE,
        S.TOOL_CALL, S.TOOL_CALL, S.TOOL_CALL,  # shell, grep, MCP tool
        S.TOOL_RESULT, S.TOOL_RESULT, S.TOOL_RESULT,  # shell output, grep error, cancelled
        S.TOOL_CALL,  # subagent
        S.ASSISTANT_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT,  # the sub-agent task, in time order
        S.ASSISTANT_MESSAGE,
        S.SYSTEM,  # conversation summary
        S.USER_MESSAGE, S.SYSTEM,  # cancelled request
    ]
    prompt = p.steps[0]
    assert prompt["text"] == "Why does the retry test fail?" and prompt["prompt_source"] == "human"
    assert prompt["step_id"] == "m-01" and prompt["raw"] and prompt["input_tokens"] is None
    assert prompt["timestamp"] == S.parse_ts(T0 + 0.0000005)

    think = p.steps[1]
    assert think["text"] == "Run the test first." and think["model"] == "claude-4-5-sonnet"
    assert (think["input_tokens"], think["output_tokens"], think["cache_read_tokens"], think["cache_write_tokens"]) == (5200, 300, 4000, 150)
    assert p.steps[2]["input_tokens"] is None

    shell, grep, mcp = p.steps[3:6]
    assert shell["tool_name"] == "run_shell_command" and shell["tool_call_id"] == "call-1"
    assert json.loads(shell["tool_input"]) == {"command": "pytest tests/test_retry.py -q", "is_read_only": 1}
    assert json.loads(grep["tool_input"]) == {"queries": ["def retry", "backoff"], "path": "src"}
    assert json.loads(mcp["tool_input"]) == {"name": "list_issues", "args": {"state": "open", "limit": 5.0}}

    out, err, cancelled = p.steps[6:9]
    assert out["tool_output"] == "1 failed in 0.21s" and out["is_error"] is False and out["tool_name"] == "run_shell_command"
    assert err["tool_output"] == "path not found: src" and err["is_error"] is True and err["tool_name"] == "grep"
    assert cancelled["tool_output"].startswith("[Request interrupted by user") and cancelled["tool_name"] == "call_mcp_tool"

    assert p.steps[9]["tool_name"] == "subagent" and p.steps[9]["input_tokens"] == 6100  # first step of req-2
    assert p.steps[10]["text"] == "Searching for callers." and p.steps[10]["model"] == "gpt-5-mini"
    assert p.steps[10]["input_tokens"] == 900
    assert json.loads(p.steps[11]["tool_input"])["patterns"] == ["**/*.py"]
    assert p.steps[12]["tool_output"] == "fetch.py"
    assert p.steps[13]["input_tokens"] is None
    assert p.steps[14]["text"].startswith("User asked about the retry test")
    assert p.steps[-1]["text"].startswith("[Request interrupted by user")


def test_child_conversation(db: Path):
    [p] = Warp().parse(_sources()[f"warp:{CHILD}"].path)
    m = p.meta
    assert m["parent_session_id"] == CONV
    assert m["title"] == "Review the retry fix"
    assert m["cwd"] == "/work/acme/review" and m["model"] == "gpt-5"  # from ai_queries
    assert json.loads(m["extra"])["agent_name"] == "reviewer"
    assert p.steps[0]["prompt_source"] == "subagent"


def test_missing_database(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("WARP_DATA_DIR", str(tmp_path / "nowhere"))
    assert list(Warp().discover()) == []
    (tmp_path / "other").mkdir()
    sqlite3.connect(tmp_path / "other" / "warp.sqlite").close()  # a database without the tables
    monkeypatch.setenv("WARP_DATA_DIR", str(tmp_path / "other"))
    assert list(Warp().discover()) == []
