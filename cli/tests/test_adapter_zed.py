"""Zed adapter tests. The database is built with the table definition and ALTERs from Zed's
``crates/agent/src/db.rs`` (v1.32.0); thread blobs are serialized the way Zed's serde types
serialize them. All content is made up."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
import zstandard

from pittari import schema as S
from pittari.adapters.zed import Zed

PARENT = "6f1c2a7e-3b9d-4e2a-9c1d-0a1b2c3d4e5f"
CHILD = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"
LEGACY = "1d2e3f4a-5b6c-4d7e-8f9a-0b1c2d3e4f5a"
BROKEN = "00000000-0000-4000-8000-000000000bad"
U1 = "4c2f0d1e-aaaa-4bbb-8ccc-111111111111"
U2 = "4c2f0d1e-aaaa-4bbb-8ccc-222222222222"
U3 = "4c2f0d1e-aaaa-4bbb-8ccc-333333333333"

SCHEMA = [
    "CREATE TABLE IF NOT EXISTS threads (id TEXT PRIMARY KEY, summary TEXT NOT NULL, updated_at TEXT NOT NULL, data_type TEXT NOT NULL, data BLOB NOT NULL)",
    "ALTER TABLE threads ADD COLUMN parent_id TEXT",
    "ALTER TABLE threads ADD COLUMN folder_paths TEXT",
    "ALTER TABLE threads ADD COLUMN folder_paths_order TEXT",
    "ALTER TABLE threads ADD COLUMN created_at TEXT",
    "CREATE INDEX IF NOT EXISTS threads_list_metadata ON threads (updated_at, created_at, id, parent_id, folder_paths, folder_paths_order, summary)",
]


def _zstd(obj: dict) -> bytes:
    # Zed uses a streaming encoder: the frame header carries no content size.
    cctx = zstandard.ZstdCompressor(level=3, write_content_size=False)
    return cctx.compress(json.dumps(obj).encode())


def _parent_thread() -> dict:
    return {
        "title": "Fix the retry helper",
        "updated_at": "2026-11-02T10:05:00Z",
        "version": "0.3.0",
        "model": {"provider": "anthropic", "model": "claude-sonnet-4-5"},
        "profile": "write",
        "thinking_enabled": True,
        "thinking_effort": "high",
        "initial_project_snapshot": {
            "timestamp": "2026-11-02T10:00:00Z",
            "worktree_snapshots": [
                {"worktree_path": "/work/acme/api", "git_state": {"remote_url": "git@github.com:acme/api.git", "head_sha": "abc123", "current_branch": "fix-retry", "diff": None}},
                {"worktree_path": "/work/acme/docs", "git_state": None},
            ],
        },
        "cumulative_token_usage": {"input_tokens": 3000, "output_tokens": 400},
        "request_token_usage": {
            U1: {"input_tokens": 1800, "output_tokens": 250, "cache_read_input_tokens": 1200, "cache_creation_input_tokens": 90},
            U2: {"input_tokens": 2100, "output_tokens": 60},
        },
        "messages": [
            {"User": {"id": U1, "content": [
                {"Text": "The retry in "},
                {"Mention": {"uri": {"File": {"abs_path": "/work/acme/api/src/retry.rs"}}, "content": "fn retry() { /* made up */ }"}},
                {"Text": " gives up too early. Fix it."},
            ]}},
            {"Agent": {
                "content": [
                    {"Thinking": {"text": "Look at the backoff loop first.", "signature": "sig"}},
                    {"RedactedThinking": "opaque"},
                    {"Text": "Let me run the tests."},
                    {"ToolUse": {"id": "toolu_01", "name": "terminal", "raw_input": "{\"command\":\"cargo test retry\"}",
                                 "input": {"type": "json", "value": {"command": "cargo test retry", "cd": "api"}},
                                 "is_input_complete": True, "thought_signature": None}},
                    {"ToolUse": {"id": "toolu_02", "name": "edit_file", "raw_input": "{}",
                                 "input": {"path": "api/src/retry.rs", "mode": "edit"},
                                 "is_input_complete": True, "thought_signature": None}},
                ],
                "tool_results": {
                    "toolu_01": {"tool_use_id": "toolu_01", "tool_name": "terminal", "is_error": True,
                                 "content": [{"Text": "test retry_gives_up ... FAILED"}], "output": None},
                    "toolu_02": {"tool_use_id": "toolu_02", "tool_name": "edit_file", "is_error": False,
                                 "content": "Edited api/src/retry.rs", "output": {"new_text": "..."}},
                },
                "reasoning_details": None,
            }},
            "Resume",
            {"User": {"id": U2, "content": [{"Text": "Now run them again"}, {"Image": {"source": "iVBORw0KGgo="}}]}},
            {"Agent": {"content": [{"Text": "All green now."}], "tool_results": {}, "reasoning_details": None}},
            {"Compaction": {"Summary": "Fixed the retry backoff; tests pass."}},
            {"User": {"id": U3, "content": [{"Text": "Thanks"}]}},
        ],
    }


def _child_thread() -> dict:
    return {
        "title": "Find the callers",
        "updated_at": "2026-11-02T10:03:00Z",
        "version": "0.3.0",
        "model": {"provider": "anthropic", "model": "claude-haiku-4-5"},
        "subagent_context": {"parent_thread_id": PARENT, "depth": 1},
        "messages": [
            {"User": {"id": "child-u1", "content": [{"Text": "List every caller of retry()"}]}},
            {"Agent": {"content": [{"Text": "Two callers: fetch.rs and sync.rs."}], "tool_results": {}}},
        ],
    }


def _legacy_thread() -> dict:
    return {
        "version": "0.2.0",
        "summary": "Rename the config loader",
        "updated_at": "2025-06-01T08:00:00Z",
        "model": {"provider": "openai", "model": "gpt-4.1"},
        "initial_project_snapshot": {"timestamp": "2025-06-01T07:58:00Z", "worktree_snapshots": [{"worktree_path": "/work/acme/cli", "git_state": None}]},
        "request_token_usage": [{}, {"input_tokens": 500, "output_tokens": 40}],
        "messages": [
            {"id": 0, "role": "user", "segments": [{"type": "text", "text": "Rename load_cfg to load_config"}], "tool_uses": [], "tool_results": [],
             "context": "<files>config.py</files>", "creases": [], "is_hidden": False},
            {"id": 1, "role": "assistant", "segments": [{"type": "thinking", "text": "Grep first."}, {"type": "text", "text": "Searching."}],
             "tool_uses": [{"id": "call_1", "name": "grep", "input": {"regex": "load_cfg"}}],
             "tool_results": [{"tool_use_id": "call_1", "is_error": False, "content": "config.py:3: def load_cfg():", "output": None}],
             "context": "", "creases": [], "is_hidden": False},
            {"id": 2, "role": "assistant", "text": "Renamed it in one place."},
        ],
    }


@pytest.fixture
def data(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("ZED_DATA_DIR", str(tmp_path / "zed"))
    db = tmp_path / "zed" / "threads" / "threads.db"
    db.parent.mkdir(parents=True)
    with closing(sqlite3.connect(db)) as c:
        for stmt in SCHEMA:
            c.execute(stmt)
        ins = "INSERT INTO threads (id, parent_id, folder_paths, folder_paths_order, summary, updated_at, data_type, data, created_at) VALUES (?,?,?,?,?,?,?,?,?)"
        # folder_paths are stored sorted; folder_paths_order gives each one's original position.
        c.execute(ins, (PARENT, None, "/work/acme/api\n/work/acme/docs", "0,1", "Fix the retry helper", "2026-11-02T10:05:00+00:00", "zstd", _zstd(_parent_thread()), "2026-11-02T10:00:00+00:00"))
        c.execute(ins, (CHILD, PARENT, "/work/acme/api", "0", "Find the callers", "2026-11-02T10:03:00+00:00", "json", json.dumps(_child_thread()).encode(), "2026-11-02T10:02:00+00:00"))
        c.execute(ins, (LEGACY, None, None, None, "Rename the config loader", "2025-06-01T08:00:00+00:00", "json", json.dumps(_legacy_thread()).encode(), None))
        c.execute(ins, (BROKEN, None, None, None, "Broken", "2026-11-03T00:00:00+00:00", "zstd", b"\x28\xb5\x2f\xfdnot really zstd", "2026-11-03T00:00:00+00:00"))
        c.commit()
    return db


def _sources(adapter: Zed) -> dict:
    return {s.key: s for s in adapter.discover()}


def test_discover_and_skip_broken(data: Path):
    a = Zed()
    srcs = _sources(a)
    assert set(srcs) == {f"zed:{x}" for x in (PARENT, CHILD, LEGACY, BROKEN)}
    assert a.parse(srcs[f"zed:{BROKEN}"].path) == []
    assert a.parse(Path(f"{data}#does-not-exist")) == []


def test_fingerprint_changes_on_update(data: Path):
    a = Zed()
    before = _sources(a)[f"zed:{CHILD}"].fingerprint
    with closing(sqlite3.connect(data)) as c:
        c.execute("UPDATE threads SET updated_at = ? WHERE id = ?", ("2026-11-02T11:00:00+00:00", CHILD))
        c.commit()
    assert _sources(a)[f"zed:{CHILD}"].fingerprint != before


def test_native_thread(data: Path):
    a = Zed()
    [p] = a.parse(_sources(a)[f"zed:{PARENT}"].path)
    m = p.meta
    assert m["agent"] == "zed" and m["session_id"] == PARENT
    assert m["title"] == "Fix the retry helper"
    assert m["cwd"] == "/work/acme/api"
    assert m["git_branch"] == "fix-retry" and m["git_repo_url"] == "git@github.com:acme/api.git"
    assert m["model"] == "claude-sonnet-4-5"
    assert m["started_at"] == S.parse_ts("2026-11-02T10:00:00Z")
    assert m["parent_session_id"] is None
    extra = json.loads(m["extra"])
    assert extra["provider"] == "anthropic" and extra["thinking_effort"] == "high"
    assert extra["folders"] == ["/work/acme/api", "/work/acme/docs"]

    kinds = [s["kind"] for s in p.steps]
    assert kinds == [
        S.USER_MESSAGE, S.SYSTEM,  # prompt, mentioned file
        S.REASONING, S.ASSISTANT_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT, S.TOOL_CALL, S.TOOL_RESULT,
        S.SYSTEM,  # resume
        S.USER_MESSAGE, S.ASSISTANT_MESSAGE,
        S.SYSTEM,  # compaction summary
        S.USER_MESSAGE,
    ]
    prompt = p.steps[0]
    assert prompt["text"] == "The retry in [@retry.rs] gives up too early. Fix it."
    assert prompt["prompt_source"] == "human" and prompt["step_id"] == U1 and prompt["raw"]
    assert p.steps[1]["text"].startswith("[@/work/acme/api/src/retry.rs]\nfn retry()")

    think = p.steps[2]
    assert think["text"] == "Look at the backoff loop first." and think["model"] == "claude-sonnet-4-5"
    assert (think["input_tokens"], think["output_tokens"], think["cache_read_tokens"], think["cache_write_tokens"]) == (1800, 250, 1200, 90)
    assert p.steps[3]["input_tokens"] is None

    call, res = p.steps[4], p.steps[5]
    assert call["tool_name"] == "terminal" and call["tool_call_id"] == "toolu_01"
    assert json.loads(call["tool_input"]) == {"command": "cargo test retry", "cd": "api"}
    assert res["role"] == "tool" and res["is_error"] is True and "FAILED" in res["tool_output"]
    assert json.loads(p.steps[6]["tool_input"]) == {"path": "api/src/retry.rs", "mode": "edit"}  # bare (older) input shape
    assert p.steps[7]["tool_output"] == "Edited api/src/retry.rs" and p.steps[7]["is_error"] is False

    assert p.steps[9]["text"] == "Now run them again[image]"
    assert p.steps[10]["input_tokens"] == 2100
    assert p.steps[11]["text"] == "Fixed the retry backoff; tests pass."


def test_subagent_thread(data: Path):
    a = Zed()
    [p] = a.parse(_sources(a)[f"zed:{CHILD}"].path)
    assert p.meta["parent_session_id"] == PARENT
    assert p.meta["cwd"] == "/work/acme/api"
    assert p.steps[0]["prompt_source"] == "subagent"
    assert json.loads(p.meta["extra"])["subagent_depth"] == 1


def test_legacy_thread(data: Path):
    a = Zed()
    [p] = a.parse(_sources(a)[f"zed:{LEGACY}"].path)
    m = p.meta
    assert m["title"] == "Rename the config loader"
    assert m["cwd"] == "/work/acme/cli"
    assert m["started_at"] == S.parse_ts("2025-06-01T07:58:00Z")
    assert m["model"] == "gpt-4.1"
    assert [s["kind"] for s in p.steps] == [
        S.USER_MESSAGE, S.SYSTEM, S.REASONING, S.ASSISTANT_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT, S.ASSISTANT_MESSAGE,
    ]
    assert p.steps[0]["text"] == "Rename load_cfg to load_config"
    assert p.steps[2]["input_tokens"] == 500
    assert p.steps[5]["tool_name"] == "grep" and p.steps[5]["tool_output"].startswith("config.py:3")
    assert all(s["step_id"] is None for s in p.steps)


def test_missing_root_yields_nothing(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ZED_DATA_DIR", str(tmp_path / "nowhere"))
    assert list(Zed().discover()) == []
