"""Codex CLI adapter tests. Synthetic content in the rollout record structure Codex
writes to ~/.codex/sessions/YYYY/MM/DD/rollout-<time>-<thread-id>.jsonl."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from surrender import schema as S
from surrender.adapters.codex import Codex

ROOT = "0199aaaa-0000-7000-8000-000000000001"
CHILD = "0199aaaa-0000-7000-8000-000000000002"
GUARD = "0199aaaa-0000-7000-8000-000000000003"
CWD = "/work/demo/widget"


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    return tmp_path


class Rollout:
    """Builds rollout lines: {ordinal, timestamp, type, payload[, metadata]}."""

    def __init__(self):
        self.lines: list[dict] = []

    def add(self, type_: str, payload: dict, *, ordinal: int | None = None, metadata: dict | None = None) -> "Rollout":
        n = len(self.lines)
        line = {"ordinal": n if ordinal is None else ordinal, "timestamp": f"2026-11-02T09:15:{n:02d}.000Z", "type": type_, "payload": payload}
        if metadata is not None:
            line["metadata"] = metadata
        self.lines.append(line)
        return self

    def item(self, payload: dict, **kw) -> "Rollout":
        return self.add("response_item", payload, **kw)

    def user(self, text: str, *, typed: bool = True, **kw) -> "Rollout":
        metadata = {"user_input_order": 1} if typed else {"turn_id": "t1"}
        return self.item({"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}, metadata=metadata, **kw)

    def assistant(self, text: str, **kw) -> "Rollout":
        return self.item({"type": "message", "role": "assistant", "phase": "final_answer", "content": [{"type": "output_text", "text": text}]}, **kw)

    def write(self, home: Path, thread: str, *, suffix: str = "", sub: str = "sessions") -> Path:
        d = home / sub / "2026" / "11" / "02"
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"rollout-2026-11-02T09-15-00-{thread}{suffix}.jsonl"
        p.write_text("\n".join(json.dumps(x) for x in self.lines) + "\n", encoding="utf-8")
        return p


def root_meta(thread: str = ROOT, source="cli", **kw) -> dict:
    return {
        "id": thread,
        "session_id": thread,
        "timestamp": "2026-11-02T09:15:00.000Z",
        "cwd": CWD,
        "originator": "codex_cli_rs",
        "cli_version": "0.99.0",
        "source": source,
        "thread_source": "user",
        "git": {"commit_hash": "abc1234", "branch": "main", "repository_url": "https://github.com/example-dev/widget.git"},
        **kw,
    }


def child_meta() -> dict:
    spawn = {"parent_thread_id": ROOT, "depth": 1, "agent_nickname": "Scout", "agent_role": "explorer", "agent_path": "/root/scout"}
    return root_meta(
        CHILD,
        source={"subagent": {"thread_spawn": spawn}},
        session_id=ROOT,
        cwd=f"{CWD}/pkg",
        thread_source="subagent",
        forked_from_id=ROOT,
        parent_thread_id=ROOT,
        agent_path="/root/scout",
        subagent_history_start_ordinal=4,
    )


def parse_one(path: Path):
    parsed = Codex().parse(path)
    assert len(parsed) == 1
    return parsed[0]


def test_root_thread(home: Path):
    r = Rollout()
    r.add("session_meta", root_meta())
    r.add("turn_context", {"cwd": CWD, "model": "gpt-5.5-codex", "effort": "high"})
    r.item({"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "<permissions instructions>...</permissions instructions>"}]})
    r.user("<environment_context><cwd>/work/demo/widget</cwd></environment_context>", typed=False)
    r.user("Make the parser faster")
    r.item({"type": "reasoning", "summary": [{"type": "summary_text", "text": "Profile first"}], "encrypted_content": "gAAAA..."})
    r.item({"type": "reasoning", "summary": [], "encrypted_content": "gAAAA..."})
    r.item({"type": "function_call", "name": "shell", "arguments": '{"command":["cargo","bench"]}', "call_id": "call_1"})
    r.item({"type": "function_call_output", "call_id": "call_1", "output": '{"output":"bench failed","metadata":{"exit_code":101}}'})
    r.item({"type": "custom_tool_call", "name": "exec", "input": "ls src", "call_id": "call_2", "status": "completed"})
    r.item({"type": "custom_tool_call_output", "call_id": "call_2", "output": [{"type": "input_text", "text": "parser.rs"}, {"type": "input_image", "image_url": "data:image/png;base64,AAAA"}]})
    r.item({"type": "function_call", "namespace": "mcp__docs", "name": "search", "arguments": "{}", "call_id": "call_3"})
    r.item({"type": "function_call_output", "call_id": "call_3", "output": "no results"})
    r.add("event_msg", {"type": "token_count", "info": {"total_token_usage": {"input_tokens": 900, "cached_input_tokens": 700, "output_tokens": 120, "reasoning_output_tokens": 40}}})
    r.assistant("It is 2x faster now.")
    r.add("event_msg", {"type": "task_complete", "last_agent_message": "It is 2x faster now."})
    r.add("compacted", {"message": "Summary of the work so far"})
    r.add("event_msg", {"type": "turn_aborted", "reason": "interrupted"})
    r.add("world_state", {"anything": 1})
    path = r.write(home, ROOT)
    (home / "session_index.jsonl").write_text(
        json.dumps({"id": ROOT, "thread_name": "Old name", "updated_at": "2026-11-02T09:16:00Z"})
        + "\n"
        + json.dumps({"id": ROOT, "thread_name": "Faster parser", "updated_at": "2026-11-02T09:20:00Z"})
        + "\n"
    )

    p = parse_one(path)
    m = p.meta
    assert (m["session_id"], m["cwd"], m["agent_version"], m["model"]) == (ROOT, CWD, "0.99.0", "gpt-5.5-codex")
    assert (m["git_branch"], m["git_repo_url"]) == ("main", "https://github.com/example-dev/widget.git")
    assert m["title"] == "Faster parser"
    assert m.get("parent_session_id") is None
    assert m["started_at"] == S.parse_ts("2026-11-02T09:15:00Z")
    assert (m["input_tokens"], m["cache_read_tokens"], m["output_tokens"], m["reasoning_tokens"]) == (900, 700, 120, 40)

    assert [s["kind"] for s in p.steps] == [
        S.SYSTEM,  # developer instructions
        S.SYSTEM,  # injected environment context
        S.USER_MESSAGE,
        S.REASONING,
        S.REASONING,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.ASSISTANT_MESSAGE,
        S.SYSTEM,  # compacted
        S.SYSTEM,  # turn aborted
    ]
    prompt = p.steps[2]
    assert (prompt["text"], prompt["prompt_source"]) == ("Make the parser faster", "human")
    assert p.steps[3]["text"] == "Profile first" and p.steps[4]["text"] == "[encrypted_reasoning]"
    call, result = p.steps[5], p.steps[6]
    assert (call["tool_name"], call["tool_call_id"], call["model"]) == ("shell", "call_1", "gpt-5.5-codex")
    assert (result["tool_call_id"], result["tool_name"], result["tool_output"], result["is_error"]) == ("call_1", "shell", "bench failed", True)
    assert (p.steps[7]["tool_name"], p.steps[7]["tool_input"]) == ("exec", "ls src")
    assert p.steps[8]["tool_output"] == "parser.rs\n[image]" and p.steps[8]["is_error"] is False
    assert p.steps[9]["tool_name"] == "mcp__docs__search"
    assert p.steps[0]["timestamp"] == S.parse_ts("2026-11-02T09:15:02Z")


def test_injected_user_role_text_is_not_a_prompt(home: Path):
    r = Rollout().add("session_meta", root_meta())
    r.user("A page the app had open", typed=False)  # no user_input_order: not typed
    r.user("Summarise it")
    p = parse_one(r.write(home, ROOT))
    assert [(s["kind"], s["prompt_source"]) for s in p.steps] == [(S.SYSTEM, None), (S.USER_MESSAGE, "human")]

    # older rollouts have no metadata at all: fall back to the known context wrappers
    old = Rollout().add("session_meta", root_meta())
    old.item({"type": "message", "role": "user", "content": [{"type": "input_text", "text": "<user_instructions>be brief</user_instructions>"}]})
    old.item({"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Summarise it"}]})
    p = parse_one(old.write(home, ROOT))
    assert [s["kind"] for s in p.steps] == [S.SYSTEM, S.USER_MESSAGE]


def test_non_interactive_prompt_is_not_human(home: Path):
    r = Rollout().add("session_meta", root_meta(source="exec")).user("Review this copy")
    p = parse_one(r.write(home, ROOT))
    assert p.steps[0]["prompt_source"] == "exec"


def forked_child() -> Rollout:
    r = Rollout()
    r.add("session_meta", child_meta())  # the thread itself
    r.add("session_meta", root_meta())  # its parent's meta, copied in by the fork
    r.add("turn_context", {"cwd": CWD, "model": "gpt-5.5-codex"}, ordinal=1)
    r.user("Make the parser faster", ordinal=2)  # the parent's history...
    r.assistant("Delegating the search.", ordinal=3)
    r.add("turn_context", {"cwd": f"{CWD}/pkg", "model": "gpt-5.5-codex-mini"}, ordinal=4)
    r.item(
        {"type": "agent_message", "author": "/root", "recipient": "/root/scout", "content": [{"type": "input_text", "text": "Find the slow loop"}, {"type": "encrypted_content", "encrypted_content": "gAAAA..."}]},
        ordinal=5,
    )
    r.item({"type": "function_call", "name": "shell", "arguments": "{}", "call_id": "call_9"}, ordinal=6)
    r.item({"type": "function_call_output", "call_id": "call_9", "output": "Exit code: 0\nloop at parser.rs:40"}, ordinal=7)
    r.assistant("It is in parser.rs:40.", ordinal=8)
    return r


def test_forked_subagent_keeps_its_own_identity(home: Path):
    p = parse_one(forked_child().write(home, CHILD))
    m = p.meta
    # the second session_meta is the parent's and must not win
    assert (m["session_id"], m["parent_session_id"], m["cwd"]) == (CHILD, ROOT, f"{CWD}/pkg")
    assert m["model"] == "gpt-5.5-codex-mini"
    extra = json.loads(m["extra"])
    assert extra["agent_nickname"] == "Scout" and extra["agent_role"] == "explorer" and extra["source"] == "subagent"
    assert extra["inherited_records_skipped"] == 3
    # the parent's history is left to the parent's own file
    assert [s["kind"] for s in p.steps] == [S.USER_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT, S.ASSISTANT_MESSAGE]
    task = p.steps[0]
    assert (task["text"], task["prompt_source"]) == ("Find the slow loop", "subagent")
    assert p.steps[2]["is_error"] is False


def test_parent_and_child_files_give_two_sessions(home: Path):
    parent = Rollout().add("session_meta", root_meta()).user("Make the parser faster").assistant("Delegating the search.")
    parent.item({"type": "agent_message", "author": "/root/scout", "recipient": "/root", "content": [{"type": "input_text", "text": "It is in parser.rs:40."}]})
    parent.write(home, ROOT)
    forked_child().write(home, CHILD)
    ad = Codex()
    sessions = [p for s in ad.discover() for p in ad.parse(s.path)]
    assert sorted(p.meta["session_id"] for p in sessions) == [ROOT, CHILD]
    human = [s for p in sessions for s in p.steps if s["kind"] == S.USER_MESSAGE and s["prompt_source"] == "human"]
    assert len(human) == 1  # not counted again in the child
    root = next(p for p in sessions if p.meta["session_id"] == ROOT)
    assert root.steps[-1]["kind"] == S.SYSTEM  # a subagent's report is not a user prompt


def test_guardian_review_thread(home: Path):
    meta = root_meta(GUARD, source={"subagent": {"other": "guardian"}}, thread_source="guardian_review", parent_thread_id=ROOT)
    r = Rollout().add("session_meta", meta).user("Is this command safe to run?").assistant("Yes.")
    p = parse_one(r.write(home, GUARD))
    assert p.meta["parent_session_id"] == ROOT
    assert p.steps[0]["prompt_source"] == "guardian"


def test_two_files_of_one_thread_get_different_ids(home: Path):
    first = Rollout().add("session_meta", root_meta()).user("Part one").write(home, ROOT)
    second = Rollout().add("session_meta", root_meta()).user("Part two").write(home, ROOT, suffix="_1")
    ad = Codex()
    assert len(list(ad.discover())) == 2
    a, b = parse_one(first), parse_one(second)
    assert a.meta["session_id"] == ROOT
    assert b.meta["session_id"] == f"{ROOT}_1"
    assert json.loads(b.meta["extra"])["thread_id"] == ROOT


def test_archived_copy_of_a_rollout_is_not_counted_twice(home: Path):
    r = Rollout().add("session_meta", root_meta()).user("Part one")
    r.write(home, ROOT)
    r.write(home, ROOT, sub="archived_sessions")
    Rollout().add("session_meta", root_meta(CHILD)).user("Other").write(home, CHILD, sub="archived_sessions")
    assert len(list(Codex().discover())) == 2


def test_odd_records_do_not_crash(home: Path):
    d = home / "sessions" / "2026" / "11" / "02"
    d.mkdir(parents=True)
    path = d / f"rollout-2026-11-02T09-15-00-{ROOT}.jsonl"
    lines = [
        "{broken",
        json.dumps({"type": "response_item"}),
        json.dumps({"type": "response_item", "payload": None}),
        json.dumps({"type": "response_item", "payload": {"type": None}}),
        json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": None}, "metadata": "x"}),
        json.dumps({"type": "response_item", "payload": {"type": "function_call_output", "output": {"content": [{"type": "input_text", "text": "x"}], "success": False}}}),
        json.dumps({"type": "response_item", "payload": {"type": "function_call_output", "output": None}}),
        json.dumps({"type": "response_item", "payload": {"type": "reasoning", "summary": [None, "x"]}}),
        json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": None}}),
        json.dumps({"type": "session_meta", "payload": {"id": ROOT, "git": None, "source": None}}),
        json.dumps({"type": "compacted", "payload": {"message": None}}),
        json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "ok"}]}}),
    ]
    path.write_text("\n".join(lines) + "\n")
    p = parse_one(path)
    assert p.meta["session_id"] == ROOT
    failed = [s for s in p.steps if s["kind"] == S.TOOL_RESULT and s["is_error"]]
    assert len(failed) == 1 and failed[0]["tool_call_id"] is None
