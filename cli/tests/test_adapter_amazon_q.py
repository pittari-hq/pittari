"""Amazon Q Developer CLI and Kiro CLI adapter tests, on synthetic ``data.sqlite3`` stores built
from the published schema (migration 007 plus Kiro's ``conversations_v2``)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters.amazon_q import AmazonQ, KiroCli

CWD = "/work/demo/billing-api"
T0 = 1777000635200


@pytest.fixture
def roots(tmp_path: Path, monkeypatch) -> dict[str, Path]:
    out = {"q": tmp_path / "amazon-q", "kiro": tmp_path / "kiro-cli"}
    monkeypatch.setenv("AMAZON_Q_DATA_DIR", str(out["q"]))
    monkeypatch.setenv("KIRO_CLI_DATA_DIR", str(out["kiro"]))
    return out


def _user(content: dict, ts: str | None = None, ctx: str = "") -> dict:
    env = {"env_state": {"operating_system": "linux", "current_working_directory": CWD, "environment_variables": []}}
    return {"additional_context": ctx, "env_context": env, "content": content, "timestamp": ts, "images": None}


def _md(mid: str, start: int, model: str = "claude-sonnet-4") -> dict:
    return {
        "request_id": f"req-{mid}",
        "message_id": mid,
        "request_start_timestamp_ms": start,
        "stream_end_timestamp_ms": start + 1500,
        "time_to_first_chunk": None,
        "time_between_chunks": [],
        "user_prompt_length": 10,
        "response_size": 20,
        "chat_conversation_type": "NotToolUse",
        "tool_use_ids_and_names": [],
        "model_id": model,
        "message_meta_tags": [],
    }


def _state(cid: str, history: list, **kw) -> dict:
    return {
        "conversation_id": cid,
        "next_message": None,
        "history": history,
        "valid_history_range": [0, len(history)],
        "transcript": [],
        "tools": {"native___": []},
        "context_manager": None,
        "context_message_length": None,
        "latest_summary": None,
        "model_info": {"model_id": "claude-sonnet-4", "model_name": "Claude Sonnet 4", "context_window_tokens": 200000},
        "file_line_tracker": {},
        "checkpoint_manager": None,
        "mcp_enabled": True,
        **kw,
    }


HISTORY = [
    {
        "user": _user({"Prompt": {"prompt": "list the migrations"}}, "2026-04-23T14:17:15.123456789-07:00", ctx="--- CONTEXT ENTRY BEGIN ---\nrules\n--- CONTEXT ENTRY END ---\n\n"),
        "assistant": {
            "ToolUse": {
                "message_id": "msg-001",
                "content": "Listing the folder.",
                "tool_uses": [{"id": "tooluse_a1", "name": "execute_bash", "orig_name": "execute_bash", "args": {"command": "ls migrations"}, "orig_args": {"command": "ls migrations"}}],
            }
        },
        "request_metadata": _md("msg-001", T0),
    },
    {
        "user": _user({"ToolUseResults": {"tool_use_results": [{"tool_use_id": "tooluse_a1", "content": [{"Json": {"exit_status": "0", "stdout": "001_init.sql"}}], "status": "Success"}]}}),
        "assistant": {
            "ToolUse": {
                "message_id": "msg-002",
                "content": "",
                "tool_uses": [{"id": "tooluse_a2", "name": "fs_write", "orig_name": "fs_write", "args": {"path": "x"}, "orig_args": {"path": "x"}}],
            }
        },
        "request_metadata": _md("msg-002", T0 + 2000),
    },
    {
        "user": _user({"CancelledToolUses": {"prompt": "stop, do not write files", "tool_use_results": [{"tool_use_id": "tooluse_a2", "content": [{"Text": "Tool use was cancelled by the user"}], "status": "Error"}]}}, "2026-04-23T14:18:00-07:00"),
        "assistant": {"Response": {"message_id": "msg-003", "content": "Stopped."}},
        "request_metadata": _md("msg-003", T0 + 50000, model="claude-opus-4"),
    },
]


def _db(folder: Path, v1: list[tuple[str, str]], v2: list[tuple] | None = None) -> Path:
    folder.mkdir(parents=True)
    db = folder / "data.sqlite3"
    with closing(sqlite3.connect(db)) as c:
        c.execute("create table state (key text primary key, value blob)")
        c.execute("create table auth_kv (key text primary key, value text)")
        c.execute("create table conversations (key text primary key, value text)")
        c.executemany("insert into conversations values (?, ?)", v1)
        if v2 is not None:
            c.execute(
                "create table conversations_v2 (key text not null, conversation_id text not null, value text not null,"
                " created_at integer not null, updated_at integer not null, primary key (key, conversation_id))"
            )
            c.executemany("insert into conversations_v2 values (?, ?, ?, ?, ?)", v2)
        c.commit()
    return db


def test_amazon_q(roots):
    db = _db(
        roots["q"],
        [
            (CWD, json.dumps(_state("conv-q1", HISTORY))),
            ("/work/demo/empty", json.dumps(_state("conv-empty", []))),  # nothing said yet
            ("/work/demo/broken", "{not json"),
        ],
    )
    q = AmazonQ()
    sources = list(q.discover())
    assert {s.key for s in sources} == {"amazon-q:conv-q1", "amazon-q:conv-empty"}
    by_key = {s.key: s for s in sources}
    assert q.parse(by_key["amazon-q:conv-empty"].path) == []
    assert q.parse(Path(f"{db}#v1:missing")) == []

    [p] = q.parse(by_key["amazon-q:conv-q1"].path)
    meta, steps = p.meta, p.steps
    assert meta["agent"] == "amazon-q" and meta["session_id"] == "conv-q1" and meta["cwd"] == CWD
    assert meta["model"] == "claude-sonnet-4" and meta["title"] is None
    assert meta["started_at"] == S.parse_ts("2026-04-23T21:17:15.123456Z")
    assert [s["kind"] for s in steps] == [
        S.SYSTEM,  # additional context
        S.USER_MESSAGE,
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.SYSTEM,  # cancelled
        S.TOOL_RESULT,
        S.USER_MESSAGE,
        S.ASSISTANT_MESSAGE,
    ]
    assert steps[0]["raw"] and steps[1]["raw"] is None
    assert steps[1]["text"] == "list the migrations" and steps[1]["prompt_source"] == "human"
    assert steps[2]["model"] == "claude-sonnet-4" and steps[2]["step_id"] == "msg-001"
    assert steps[2]["timestamp"] == S.parse_ts(T0 + 1500)
    assert json.loads(steps[3]["tool_input"]) == {"command": "ls migrations"} and steps[3]["tool_call_id"] == "tooluse_a1"
    assert steps[4]["tool_name"] == "execute_bash" and steps[4]["is_error"] is False
    assert json.loads(steps[4]["tool_output"]) == {"exit_status": "0", "stdout": "001_init.sql"}
    assert steps[6]["text"] == "turn_aborted"
    assert steps[7]["is_error"] is True and steps[7]["tool_name"] == "fs_write"
    assert steps[8]["text"] == "stop, do not write files"
    assert steps[9]["model"] == "claude-opus-4"


def test_kiro_cli_v2_and_v1(roots):
    pending = _state("conv-k2", HISTORY[:1], next_message=_user({"Prompt": {"prompt": "/compact"}}, "2026-04-23T14:20:00-07:00"))
    summarized = _state("conv-k1", HISTORY[2:], latest_summary=["Earlier: listed migrations.", _md("sum", T0 - 9000)])
    _db(
        roots["kiro"],
        [(CWD, json.dumps(_state("conv-k2", HISTORY)))],  # legacy row of a conversation also in v2
        [(CWD, "conv-k2", json.dumps(pending), T0 - 1000, T0 + 9000), (CWD, "conv-k1", json.dumps(summarized), T0 - 60000, T0 + 60000)],
    )
    assert list(AmazonQ().discover()) == []  # its folder does not exist

    k = KiroCli()
    sources = {s.key: s for s in k.discover()}
    assert set(sources) == {"kiro-cli:conv-k2", "kiro-cli:conv-k1"}
    assert str(sources["kiro-cli:conv-k2"].path).endswith("#v2:conv-k2")

    [p] = k.parse(sources["kiro-cli:conv-k2"].path)
    assert p.meta["agent"] == "kiro-cli" and p.meta["started_at"] == S.parse_ts(T0 - 1000)
    assert json.loads(p.meta["extra"])["table"] == "conversations_v2"
    assert p.steps[-1]["kind"] == S.USER_COMMAND and p.steps[-1]["text"] == "/compact"

    [p] = k.parse(sources["kiro-cli:conv-k1"].path)
    assert p.steps[0]["kind"] == S.SYSTEM and p.steps[0]["text"] == "Earlier: listed migrations."


def test_garbage_db(roots):
    roots["kiro"].mkdir(parents=True)
    (roots["kiro"] / "data.sqlite3").write_bytes(b"not a database")
    assert list(KiroCli().discover()) == []
    assert KiroCli().parse(Path(f"{roots['kiro'] / 'data.sqlite3'}#v2:x")) == []
