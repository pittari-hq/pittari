"""Grok adapter tests.

Fixtures are synthetic content in the record structure written by Grok Build v1.0.45
(xai-org/grok-build: session/storage/mod.rs, session/persistence.rs,
extensions/notification.rs). The SQLite database is built here with the tables of
superagent-ai/grok-cli v1.1.7 (src/storage/migrations.ts)."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from surrender import schema as S
from surrender.adapters.grok import GrokCli

FIX = Path(__file__).parent / "fixtures" / "grok" / "home"
GROUP = "%2Fwork%2Fdemo-app"
MAIN = "0198aaaa-0000-7000-8000-000000000001"
SUB = "0198aaaa-0000-7000-8000-000000000002"


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    """An isolated ~ whose .grok holds a copy of the fixture sessions."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("GROK_HOME", raising=False)
    shutil.copytree(FIX, tmp_path / ".grok")
    return tmp_path


def _session_dir(home: Path, sid: str = MAIN) -> Path:
    return home / ".grok" / "sessions" / GROUP / sid


def _parse(path: Path):
    parsed = GrokCli().parse(path)
    assert len(parsed) == 1
    return parsed[0]


def _line(update: dict, method: str = "session/update", ts: int = 1790000100, meta: dict | None = None) -> str:
    params = {"sessionId": "s", "update": update, "_meta": meta or {}}
    return json.dumps({"timestamp": ts, "method": method, "params": params}) + "\n"


def _user(text: str, **meta) -> dict:
    u = {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": text}}
    if meta:
        u["_meta"] = meta
    return u


def _agent(text: str) -> dict:
    return {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}


def _write_session(root: Path, cwd_dir: str, sid: str, lines: list[str], summary: dict | None = None) -> Path:
    d = root / "sessions" / cwd_dir / sid
    d.mkdir(parents=True)
    (d / "updates.jsonl").write_text("".join(lines), encoding="utf-8")
    if summary is not None:
        (d / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    return d


# -- Grok Build ----------------------------------------------------------------


def test_discover_finds_one_source_per_session(home: Path):
    sources = list(GrokCli().discover())
    assert [s.key for s in sources] == [f"grok:{GROUP}/{MAIN}", f"grok:{GROUP}/{SUB}"]
    assert all(s.path.name == "updates.jsonl" and s.path.is_file() for s in sources)


def test_discover_honours_grok_home_and_finds_nothing_elsewhere(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))
    monkeypatch.setenv("GROK_HOME", str(tmp_path / "nope"))
    assert list(GrokCli().discover()) == []
    monkeypatch.setenv("GROK_HOME", str(FIX))
    assert len(list(GrokCli().discover())) == 2


def test_fingerprint_changes_when_the_log_grows(home: Path):
    before = {s.key: s.fingerprint for s in GrokCli().discover()}
    with open(_session_dir(home) / "updates.jsonl", "a", encoding="utf-8") as f:
        f.write(_line(_agent("more")))
    after = {s.key: s.fingerprint for s in GrokCli().discover()}
    assert after[f"grok:{GROUP}/{MAIN}"] != before[f"grok:{GROUP}/{MAIN}"]
    assert after[f"grok:{GROUP}/{SUB}"] == before[f"grok:{GROUP}/{SUB}"]


def test_session_metadata_comes_from_summary(home: Path):
    meta = _parse(_session_dir(home) / "updates.jsonl").meta
    assert meta["agent"] == "grok"
    assert meta["session_id"] == MAIN
    assert meta["cwd"] == "/work/demo-app"
    assert meta["title"] == "Fix parser newline test"
    assert meta["model"] == "grok-fixture-max"
    assert meta["started_at"] == S.parse_ts("2026-09-21T14:13:20Z")
    assert meta["git_branch"] == "fix/parser-newline"
    assert meta["git_repo_url"] == "https://example.com/acme/demo-app.git"
    assert meta["parent_session_id"] is None
    assert "agent_version" not in meta  # the CLI does not record its version in a session
    extra = json.loads(meta["extra"])
    assert extra["product"] == "grok-build"
    assert extra["head_commit"].startswith("0123456789")


def test_parse_accepts_the_session_directory_or_any_file_in_it(home: Path):
    d = _session_dir(home)
    by_dir, by_summary = _parse(d), _parse(d / "summary.json")
    assert by_dir.meta["session_id"] == by_summary.meta["session_id"] == MAIN
    assert len(by_dir.steps) == len(by_summary.steps)


def test_streamed_chunks_become_whole_steps(home: Path):
    steps = _parse(_session_dir(home)).steps
    first = steps[:8]
    assert [s["kind"] for s in first] == [
        S.USER_MESSAGE,
        S.REASONING,
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.ASSISTANT_MESSAGE,
    ]
    assert first[0]["text"] == "Fix the failing parser test."
    assert first[0]["prompt_source"] == "human"
    assert first[1]["text"] == "The test expects a trailing newline."
    assert first[2]["text"] == "I'll run the tests first."
    # The time is the agent's millisecond clock, not the envelope's whole seconds.
    assert first[0]["timestamp"] == S.parse_ts(1790000001250)


def test_tool_calls_and_results(home: Path):
    steps = _parse(_session_dir(home)).steps
    call, result, call2, result2 = steps[3:7]
    assert call["tool_name"] == "run_command"  # the first title, not the later display title
    assert call["tool_call_id"] == result["tool_call_id"] == "call-1"
    assert json.loads(call["tool_input"]) == {"command": "python -m pytest tests/test_parser.py -q"}
    assert result["tool_output"] == "1 failed, 4 passed in 0.31s"
    assert result["is_error"] is False
    # Input that only arrives on a later update is still attached to the call.
    assert json.loads(call2["tool_input"])["path"] == "/work/demo-app/src/parser.py"
    assert result2["is_error"] is True
    assert json.loads(result2["tool_output"]) == {"error": "old text not found"}
    assert sum(1 for s in steps if s["kind"] == S.TOOL_RESULT) == 2  # one result per call


def test_model_is_read_per_turn_never_assumed(home: Path):
    steps = _parse(_session_dir(home)).steps
    models = {s["text"]: s["model"] for s in steps if s["kind"] == S.ASSISTANT_MESSAGE}
    assert models["I'll run the tests first."] == "grok-fixture-fast"
    assert models["Adding the newline."] == "grok-fixture-max"
    assert all(s["model"] is None for s in steps if s["role"] != "assistant")


def test_turn_usage_lands_on_the_last_assistant_step_of_the_turn(home: Path):
    steps = _parse(_session_dir(home)).steps
    s = next(s for s in steps if s["text"] == "The edit did not apply.")
    # inputTokens (1000) includes the cache read (600) and the cache write (100).
    assert (s["input_tokens"], s["cache_read_tokens"], s["cache_write_tokens"]) == (300, 600, 100)
    assert (s["output_tokens"], s["reasoning_tokens"]) == (120, 30)
    assert sum(1 for x in steps if x["input_tokens"] is not None) == 1


def test_only_typed_prompts_count_as_human(home: Path):
    steps = _parse(_session_dir(home)).steps
    by_text = {s["text"]: s for s in steps}
    hidden = by_text["Background task 7 finished with exit code 0."]
    scheduled = by_text["Scheduled check: is the branch still green?"]
    for s in (hidden, scheduled):
        assert (s["kind"], s["role"], s["prompt_source"]) == (S.SYSTEM, "system", "system")
    command = by_text["/goal ship the parser fix"]
    assert (command["kind"], command["prompt_source"]) == (S.USER_COMMAND, "human")
    assert by_text["Goal set."]["kind"] == S.SYSTEM  # printed by the CLI, not by the model
    human = [s["text"] for s in steps if s["kind"] == S.USER_MESSAGE and s["prompt_source"] == "human"]
    assert human == ["Fix the failing parser test.", "Only add the newline.", "and update the test"]


def test_interjection_keeps_what_was_typed_not_the_model_frame(home: Path):
    steps = _parse(_session_dir(home)).steps
    s = next(s for s in steps if s["text"] == "and update the test")
    assert "user_interjection" not in s["text"]
    assert s["kind"] == S.USER_MESSAGE


def test_rewound_turns_are_dropped(home: Path):
    texts = [s["text"] for s in _parse(_session_dir(home)).steps]
    assert "Rewrite the whole parser." not in texts
    assert "Rewriting everything." not in texts
    assert "Only add the newline." in texts


def test_cancelled_turn_is_marked(home: Path):
    last = _parse(_session_dir(home)).steps[-1]
    assert (last["kind"], last["text"]) == (S.SYSTEM, "turn_aborted")
    assert last["text"] in S.INTERRUPT_MARKERS


def test_pipeline_counts(home: Path):
    parsed = _parse(_session_dir(home))
    steps = [dict(s, session_id=MAIN, agent="grok") for s in parsed.steps]
    S.assign_sequence(steps)
    turns = S.build_turns(MAIN, "grok", steps)
    row = S.finalize_session(parsed.meta, steps, turns)
    assert row["num_human_prompts"] == 3
    assert row["num_tool_calls"] == 2
    assert row["num_tool_errors"] == 1
    assert row["num_interruptions"] == 1
    assert row["models_used"] == ["grok-fixture-fast", "grok-fixture-max"]
    assert row["first_user_prompt"] == "Fix the failing parser test."


def test_subagent_session_links_to_its_parent(home: Path):
    parsed = _parse(_session_dir(home, SUB))
    assert parsed.meta["parent_session_id"] == MAIN
    assert parsed.meta["title"] is None
    assert json.loads(parsed.meta["extra"])["session_kind"] == "subagent"
    # No cwd in this summary: it is recovered from the URL-encoded directory name.
    assert parsed.meta["cwd"] == "/work/demo-app"
    prompt = parsed.steps[0]
    assert (prompt["kind"], prompt["prompt_source"]) == (S.USER_MESSAGE, "subagent")


def test_long_cwd_is_read_from_the_dot_cwd_file(tmp_path: Path):
    d = _write_session(tmp_path, "work-deep-path-1a2b3c4d", "sid-1", [_line(_user("hi")), _line(_agent("hello"))])
    (d.parent / ".cwd").write_text("/work/a/very/deep/path\n", encoding="utf-8")
    parsed = _parse(d)
    assert parsed.meta["cwd"] == "/work/a/very/deep/path"
    assert parsed.meta["session_id"] == "sid-1"
    assert parsed.meta["model"] is None  # nothing recorded, nothing invented
    assert all(s["model"] is None for s in parsed.steps)


def test_removed_worktree_session_points_at_its_source_repository(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    gone = tmp_path / "worktrees" / "gone"
    summary = {
        "info": {"id": "wt-1", "cwd": str(gone)},
        "created_at": "2026-09-21T14:13:20Z",
        "session_kind": "worktree",
        "source_workspace_dir": str(repo),
    }
    d = _write_session(tmp_path, "wt", "wt-1", [_line(_user("hi", promptIndex=0)), _line(_agent("ok"))], summary)
    meta = _parse(d).meta
    assert meta["cwd"] == str(repo)
    assert json.loads(meta["extra"])["worktree_cwd"] == str(gone)
    gone.mkdir(parents=True)  # while the worktree exists, it is the place the session ran in
    assert _parse(d).meta["cwd"] == str(gone)


def test_old_logs_without_the_envelope(tmp_path: Path):
    bare = [
        json.dumps({"sessionId": "s", "update": _user("first prompt")}) + "\n",
        json.dumps({"sessionId": "s", "update": _agent("first answer")}) + "\n",
        json.dumps({"sessionId": "s", "update": _user("second prompt")}) + "\n",
        "not json\n",
        json.dumps({"sessionId": "s", "update": _agent("second answer")}) + "\n",
    ]
    steps = _parse(_write_session(tmp_path, "%2Fwork%2Fold", "old-1", bare)).steps
    assert [(s["kind"], s["text"]) for s in steps] == [
        (S.USER_MESSAGE, "first prompt"),
        (S.ASSISTANT_MESSAGE, "first answer"),
        (S.USER_MESSAGE, "second prompt"),
        (S.ASSISTANT_MESSAGE, "second answer"),
    ]
    assert all(s["prompt_source"] == "human" for s in steps if s["kind"] == S.USER_MESSAGE)
    assert all(s["timestamp"] is None for s in steps)


def test_unnumbered_prompt_in_a_numbered_session_is_not_called_human(tmp_path: Path):
    lines = [
        _line(_user("typed", promptIndex=0)),
        _line(_agent("answer")),
        _line(_user("written by the CLI")),
        _line(_agent("answer 2")),
    ]
    steps = _parse(_write_session(tmp_path, "%2Fwork%2Fx", "x-1", lines)).steps
    s = next(s for s in steps if s["text"] == "written by the CLI")
    assert (s["kind"], s["prompt_source"]) == (S.SYSTEM, None)


def test_rewind_to_the_first_prompt_and_past_the_end(tmp_path: Path):
    rewind = {"sessionUpdate": "rewind_marker", "target_prompt_index": 0, "created_at": "2026-09-21T14:14:00Z"}
    lines = [
        _line(_user("dead", promptIndex=0)),
        _line(_agent("dead answer")),
        _line(rewind, method="_x.ai/session/update"),
        _line(_user("kept", promptIndex=0)),
        _line(_agent("kept answer")),
        # A target beyond the last prompt removes nothing.
        _line(dict(rewind, target_prompt_index=5), method="_x.ai/session/update"),
    ]
    steps = _parse(_write_session(tmp_path, "%2Fwork%2Fy", "y-1", lines)).steps
    assert [s["text"] for s in steps] == ["kept", "kept answer"]


def test_empty_or_missing_log_gives_no_session(tmp_path: Path):
    d = _write_session(tmp_path, "%2Fwork%2Fz", "z-1", [], {"info": {"id": "z-1", "cwd": "/work/z"}})
    assert GrokCli().parse(d) == []
    assert GrokCli().parse(tmp_path / "sessions" / "%2Fwork%2Fz" / "missing") == []


# -- superagent-ai/grok-cli (~/.grok/grok.db) -------------------------------------

DB_SCHEMA = """
create table workspaces (id text primary key, scope_key text, canonical_path text, git_root text,
  display_name text, last_seen_at text);
create table sessions (id text primary key, workspace_id text, title text, recap_text text, recap_model text,
  recap_updated_at text, model text, mode text, cwd_at_start text, cwd_last text, status text,
  created_at text, updated_at text);
create table messages (session_id text, seq integer, role text, message_json text, created_at text,
  primary key (session_id, seq));
create table usage_events (id integer primary key, session_id text, message_seq integer, source text, model text,
  input_tokens integer, output_tokens integer, total_tokens integer, cost_micros integer, created_at text);
"""

DB_MESSAGES = [
    {"role": "user", "content": "why does the build fail?"},
    {
        "role": "assistant",
        "content": [
            {"type": "reasoning", "text": "Check the build log."},
            {"type": "text", "text": "Let me look."},
            {"type": "tool-call", "toolCallId": "tc-1", "toolName": "bash", "input": {"command": "npm run build"}},
        ],
    },
    {
        "role": "tool",
        "content": [
            {
                "type": "tool-result",
                "toolCallId": "tc-1",
                "toolName": "bash",
                "output": {"type": "error-text", "value": "exit 1: missing module"},
            }
        ],
    },
    {"role": "assistant", "content": "A module is missing."},
]


@pytest.fixture
def grok_db(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("GROK_HOME", raising=False)
    db = tmp_path / ".grok" / "grok.db"
    db.parent.mkdir()
    c = sqlite3.connect(db)
    c.executescript(DB_SCHEMA)
    c.execute("insert into workspaces values ('w1', 'k', '/work/web-shop', '/work/web-shop', 'web-shop', '2026-10-01T09:00:00.000Z')")
    c.execute(
        "insert into sessions values ('db-1', 'w1', 'Build failure', null, null, null, 'grok-fixture-db', 'agent',"
        " '/work/web-shop', '/work/web-shop/app', 'active', '2026-10-01T09:00:00.000Z', '2026-10-01T09:01:00.000Z')"
    )
    c.execute(
        "insert into sessions values ('db-empty', 'w1', null, null, null, null, null, 'agent',"
        " '/work/web-shop', null, 'active', '2026-10-01T10:00:00.000Z', '2026-10-01T10:00:00.000Z')"
    )
    for seq, msg in enumerate(DB_MESSAGES, start=1):
        c.execute(
            "insert into messages values ('db-1', ?, ?, ?, ?)",
            (seq, msg["role"], json.dumps(msg), f"2026-10-01T09:00:{seq:02d}.000Z"),
        )
    c.execute(
        "insert into usage_events (session_id, message_seq, source, model, input_tokens, output_tokens, total_tokens,"
        " cost_micros, created_at) values ('db-1', 2, 'chat', 'grok-fixture-db', 900, 40, 940, 0, '2026-10-01T09:00:02.000Z')"
    )
    c.commit()
    c.close()
    return db


def test_database_sessions_are_discovered(grok_db: Path):
    sources = list(GrokCli().discover())
    assert [s.key for s in sources] == ["grok:db:db-1", "grok:db:db-empty"]
    assert str(sources[0].path) == f"{grok_db}#db-1"


def test_database_session_is_parsed(grok_db: Path):
    parsed = _parse(Path(f"{grok_db}#db-1"))
    meta = parsed.meta
    assert (meta["session_id"], meta["title"], meta["model"]) == ("db-1", "Build failure", "grok-fixture-db")
    assert meta["cwd"] == "/work/web-shop"
    assert meta["started_at"] == S.parse_ts("2026-10-01T09:00:00.000Z")
    assert json.loads(meta["extra"])["product"] == "superagent-ai/grok-cli"
    assert [(s["kind"], s["role"]) for s in parsed.steps] == [
        (S.USER_MESSAGE, "user"),
        (S.REASONING, "assistant"),
        (S.ASSISTANT_MESSAGE, "assistant"),
        (S.TOOL_CALL, "assistant"),
        (S.TOOL_RESULT, "tool"),
        (S.ASSISTANT_MESSAGE, "assistant"),
    ]
    prompt, _, _, call, result, _ = parsed.steps
    assert (prompt["text"], prompt["prompt_source"]) == ("why does the build fail?", "human")
    assert (call["tool_name"], call["tool_call_id"]) == ("bash", "tc-1")
    assert json.loads(call["tool_input"]) == {"command": "npm run build"}
    assert (result["tool_output"], result["is_error"]) == ("exit 1: missing module", True)
    assert (call["input_tokens"], call["output_tokens"]) == (900, 40)
    assert prompt["timestamp"] == S.parse_ts("2026-10-01T09:00:01.000Z")


def test_whole_database_can_be_passed_explicitly(grok_db: Path):
    parsed = GrokCli().parse(grok_db)
    assert [p.meta["session_id"] for p in parsed] == ["db-1"]


def test_database_session_without_messages_or_unknown_id(grok_db: Path):
    assert GrokCli().parse(Path(f"{grok_db}#db-empty")) == []
    assert GrokCli().parse(Path(f"{grok_db}#nope")) == []


def test_unreadable_database_is_skipped(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("GROK_HOME", raising=False)
    (tmp_path / ".grok").mkdir()
    (tmp_path / ".grok" / "grok.db").write_text("not a database", encoding="utf-8")
    assert list(GrokCli().discover()) == []
