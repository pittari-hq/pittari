"""Claude Code adapter tests. Everything is synthetic content written in the record
structure Claude Code uses on disk (~/.claude/projects/<project>/...)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from surrender import schema as S
from surrender.adapters.claude_code import ClaudeCode

SID = "11111111-aaaa-4bbb-8ccc-000000000001"
FORK = "22222222-aaaa-4bbb-8ccc-000000000002"
OLD = "33333333-aaaa-4bbb-8ccc-000000000003"
CWD = "/work/demo/widget"


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    (tmp_path / "projects").mkdir()
    return tmp_path


def rec(type_: str, n: int, sid: str = SID, **kw) -> dict:
    return {
        "type": type_,
        "uuid": f"u-{sid[:4]}-{n}",
        "parentUuid": f"u-{sid[:4]}-{n - 1}" if n else None,
        "sessionId": sid,
        "timestamp": f"2026-11-02T09:00:{n:02d}.000Z",
        "cwd": CWD,
        "gitBranch": "main",
        "version": "2.1.300",
        "entrypoint": "cli",
        "isSidechain": False,
        **kw,
    }


def user(n: int, content, sid: str = SID, **kw) -> dict:
    return rec("user", n, sid, message={"role": "user", "content": content}, **kw)


def assistant(n: int, block: dict, mid: str = "msg_1", usage: dict | None = None, sid: str = SID, **kw) -> dict:
    message = {"id": mid, "role": "assistant", "model": "claude-opus-4-8", "content": [block], "usage": usage or {}}
    return rec("assistant", n, sid, message=message, requestId=f"req_{mid}", **kw)


def write(path: Path, records: list) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


def parse_one(path: Path):
    parsed = ClaudeCode().parse(path)
    assert len(parsed) == 1
    return parsed[0]


def kinds(p) -> list[str]:
    return [s["kind"] for s in p.steps]


def basic(sid: str = SID) -> list[dict]:
    return [
        user(0, "Add a retry to the fetch helper", sid, promptSource="typed"),
        assistant(1, {"type": "text", "text": "Done."}, sid=sid),
    ]


# ----------------------------------------------------------------------------- discovery


def test_discovers_main_subagent_and_workflow_transcripts(home: Path):
    proj = home / "projects" / "-work-demo-widget"
    main = write(proj / f"{SID}.jsonl", basic())
    sub = write(proj / SID / "subagents" / "agent-a1b2c3.jsonl", basic())
    wf = write(proj / SID / "subagents" / "workflows" / "wf_9z8y" / "agent-d4e5f6.jsonl", basic())
    # not transcripts: workflow journal, subagent sidecar, tool result dumps
    write(proj / SID / "subagents" / "workflows" / "wf_9z8y" / "journal.jsonl", [{"type": "launched"}])
    (proj / SID / "subagents" / "agent-a1b2c3.meta.json").write_text("{}")
    write(proj / SID / "tool-results" / "out.jsonl", [{"x": 1}])

    sources = list(ClaudeCode().discover())
    assert sorted(s.path for s in sources) == sorted([main, sub, wf])
    assert len({s.key for s in sources}) == 3


def test_session_present_in_two_project_dirs_is_found_once(home: Path):
    old = write(home / "projects" / "-work-demo-widget" / f"{SID}.jsonl", basic())
    new = write(home / "projects" / "-work-demo-widget-renamed" / f"{SID}.jsonl", basic() + [user(2, "And a test", promptSource="typed")])
    os.utime(old, (1_000_000, 1_000_000))
    os.utime(new, (2_000_000, 2_000_000))
    assert [s.path for s in ClaudeCode().discover()] == [new]


def test_subagent_transcript_copied_into_a_fork_is_found_once(home: Path):
    proj = home / "projects" / "-work-demo-widget"
    write(proj / f"{SID}.jsonl", basic())
    write(proj / f"{FORK}.jsonl", basic(FORK))
    original = write(proj / SID / "subagents" / "agent-a1b2c3.jsonl", basic())
    # forking a session copies its subagent transcripts; the records still name the original session
    write(proj / FORK / "subagents" / "agent-a1b2c3.jsonl", basic()[:1])
    own = write(proj / FORK / "subagents" / "agent-777777.jsonl", basic(FORK))

    subagents = [s.path for s in ClaudeCode().discover() if s.path.name.startswith("agent-")]
    assert sorted(subagents) == sorted([original, own])


def test_every_session_gets_a_unique_id(home: Path):
    proj = home / "projects" / "-work-demo-widget"
    write(proj / f"{SID}.jsonl", basic())
    write(proj / f"{FORK}.jsonl", basic(SID) + basic(FORK))  # a fork starts with its parent's records
    write(proj / SID / "subagents" / "agent-a1b2c3.jsonl", basic())
    write(proj / SID / "subagents" / "workflows" / "wf_1" / "agent-d4e5f6.jsonl", basic())
    ad = ClaudeCode()
    ids = [p.meta["session_id"] for s in ad.discover() for p in ad.parse(s.path)]
    assert len(ids) == 4 and len(set(ids)) == 4


# ----------------------------------------------------------------------------- subagents


def test_subagent_points_at_its_parent(home: Path):
    proj = home / "projects" / "-work-demo-widget"
    path = write(
        proj / SID / "subagents" / "agent-a1b2c3.jsonl",
        [
            user(0, "Find where retries are configured", agentId="a1b2c3", isSidechain=True),
            assistant(1, {"type": "text", "text": "In fetch.py."}, isSidechain=True),
        ],
    )
    path.with_name("agent-a1b2c3.meta.json").write_text(
        json.dumps({"agentType": "Explore", "description": "Locate retry config", "toolUseId": "toolu_01", "spawnDepth": 1})
    )
    p = parse_one(path)
    assert p.meta["parent_session_id"] == SID
    assert p.meta["session_id"] == f"{SID}:agent-a1b2c3"
    assert p.meta["title"] == "Locate retry config"
    assert p.meta["cwd"] == CWD
    extra = json.loads(p.meta["extra"])
    assert extra["agent_type"] == "Explore" and extra["parent_tool_call_id"] == "toolu_01" and extra["agent_id"] == "a1b2c3"
    # the prompt was written by the parent agent, not typed by a person
    assert p.steps[0]["kind"] == S.USER_MESSAGE and p.steps[0]["prompt_source"] == "subagent"
    assert all(s["is_sidechain"] for s in p.steps)


def test_workflow_subagent_points_at_its_parent(home: Path):
    path = write(
        home / "projects" / "-work-demo-widget" / SID / "subagents" / "workflows" / "wf_9z8y" / "agent-d4e5f6.jsonl",
        basic(),
    )
    p = parse_one(path)
    assert p.meta["parent_session_id"] == SID
    assert p.meta["session_id"] == f"{SID}:agent-d4e5f6"
    assert json.loads(p.meta["extra"])["workflow"] == "wf_9z8y"


def test_copied_subagent_keeps_the_session_that_ran_it(home: Path):
    # read directly (discovery would skip it): the parent is the session in the records, not the folder
    path = write(home / "projects" / "p" / FORK / "subagents" / "agent-a1b2c3.jsonl", basic(SID))
    assert parse_one(path).meta["parent_session_id"] == SID


# ----------------------------------------------------------------------------- session metadata


def test_session_id_is_the_file_not_the_inherited_records(home: Path):
    path = write(home / "projects" / "p" / f"{FORK}.jsonl", basic(OLD) + basic(FORK))
    p = parse_one(path)
    assert p.meta["session_id"] == FORK
    assert p.meta.get("parent_session_id") is None
    assert json.loads(p.meta["extra"])["history_from_session_ids"] == [OLD]


def test_metadata_records(home: Path):
    path = write(
        home / "projects" / "p" / f"{SID}.jsonl",
        [
            {"type": "summary", "summary": "Old summary", "leafUuid": "x"},
            {"type": "ai-title", "aiTitle": "Retry helper", "sessionId": SID},
            *basic(),
            {"type": "custom-title", "customTitle": "Fetch retries", "sessionId": SID},
            {"type": "derived-from", "sessions": [{"id": OLD, "type": "main", "via": "fork", "started": 1}], "sessionId": SID},
            {"type": "relocated", "relocatedCwd": "/work/demo/widget-moved", "sessionId": SID},
            {"type": "file-history-snapshot", "messageId": "m", "snapshot": {}},
            {"type": "queue-operation", "operation": "enqueue", "sessionId": SID},
        ],
    )
    p = parse_one(path)
    assert p.meta["title"] == "Fetch retries"
    assert p.meta["cwd"] == "/work/demo/widget-moved"
    assert p.meta["git_branch"] == "main"
    assert p.meta["agent_version"] == "2.1.300"
    assert json.loads(p.meta["extra"])["derived_from"] == [{"id": OLD, "type": "main", "via": "fork"}]
    assert kinds(p) == [S.USER_MESSAGE, S.ASSISTANT_MESSAGE]
    assert p.steps[0]["timestamp"] == S.parse_ts("2026-11-02T09:00:00Z")
    assert p.steps[1]["step_id"] == "u-1111-1" and p.steps[1]["parent_id"] == "u-1111-0"


# ----------------------------------------------------------------------------- prompts


def classify(home: Path, record: dict) -> list[tuple[str, str | None]]:
    p = parse_one(write(home / "projects" / "p" / f"{SID}.jsonl", [record, assistant(9, {"type": "text", "text": "ok"})]))
    return [(s["kind"], s["prompt_source"]) for s in p.steps[:-1]]


def test_who_wrote_a_prompt(home: Path):
    desktop = dict(promptSource="sdk", entrypoint="claude-desktop")
    assert classify(home, user(0, "Fix it", promptSource="typed")) == [(S.USER_MESSAGE, "human")]
    # the desktop app sends typed prompts through the SDK; origin says a person wrote it
    assert classify(home, user(0, "Fix it", origin={"kind": "human"}, **desktop)) == [(S.USER_MESSAGE, "human")]
    assert classify(home, user(0, "Fix it", turnOrigin="human", **desktop)) == [(S.USER_MESSAGE, "human")]
    # ...and without an origin it cannot be told apart from an automated SDK prompt
    assert classify(home, user(0, "Fix it", **desktop)) == [(S.USER_MESSAGE, None)]
    assert classify(home, user(0, "Fix it", promptSource="sdk", entrypoint="sdk-py")) == [(S.USER_MESSAGE, "sdk")]
    assert classify(home, user(0, "Nightly triage", turnOrigin="scheduled", **desktop)) == [(S.USER_MESSAGE, "scheduled")]


def test_injected_prompts_are_not_user_messages(home: Path):
    notification = "<task-notification><task-id>t1</task-id><status>completed</status></task-notification>"
    assert classify(home, user(0, notification, origin={"kind": "task-notification"})) == [(S.SYSTEM, "task-notification")]
    assert classify(home, user(0, "Status update from a teammate", origin={"kind": "peer", "from": "x"})) == [(S.SYSTEM, "peer")]
    assert classify(home, user(0, "Continue", turnOrigin="auto_continuation")) == [(S.SYSTEM, "auto_continuation")]
    assert classify(home, user(0, "<ci-monitor-event>build failed</ci-monitor-event>", promptSource="sdk")) == [(S.SYSTEM, "sdk")]
    assert classify(home, user(0, "Caveat: The messages below were generated by the user", isMeta=True)) == [(S.SYSTEM, None)]
    assert classify(home, user(0, "This session is being continued from...", isCompactSummary=True)) == [(S.SYSTEM, None)]
    assert classify(home, user(0, "<local-command-stdout>ok</local-command-stdout>", promptSource="typed")) == [(S.SYSTEM, None)]
    assert classify(home, user(0, "[Request interrupted by user]")) == [(S.SYSTEM, None)]


def test_commands_typed_by_the_user(home: Path):
    assert classify(home, user(0, "<command-name>/compact</command-name>", promptSource="typed")) == [(S.USER_COMMAND, "human")]
    assert classify(home, user(0, "<bash-input>git status</bash-input>", origin={"kind": "human"})) == [(S.USER_COMMAND, "human")]


def test_prompt_behind_a_system_reminder_is_still_a_prompt(home: Path):
    reminder = "<system-reminder>\nThe file a.py was read.\n</system-reminder>"
    blocks = [{"type": "text", "text": reminder}, {"type": "text", "text": "Rename the helper"}]
    assert classify(home, user(0, blocks, origin={"kind": "human"})) == [(S.SYSTEM, None), (S.USER_MESSAGE, "human")]
    assert classify(home, user(0, f"{reminder}\nRename the helper", promptSource="typed")) == [(S.SYSTEM, None), (S.USER_MESSAGE, "human")]
    # a reminder with nothing after it is only a reminder
    assert classify(home, user(0, reminder, promptSource="typed")) == [(S.SYSTEM, None)]

    with_image = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA" * 50}}, {"type": "text", "text": "What is this?"}]
    p = parse_one(write(home / "projects" / "p" / f"{SID}.jsonl", [user(0, with_image, promptSource="typed")]))
    assert p.steps[0]["text"] == "[image]\nWhat is this?"


def test_prompt_sent_while_busy_arrives_as_an_attachment(home: Path):
    def queued(n: int, **attachment) -> dict:
        return rec("attachment", n, attachment={"type": "queued_command", **attachment})

    path = write(
        home / "projects" / "p" / f"{SID}.jsonl",
        [
            *basic(),
            queued(2, prompt="Also update the changelog", commandMode="prompt", origin={"kind": "human"}),
            queued(3, prompt=[{"type": "text", "text": "And bump the version"}], commandMode="prompt", origin={"kind": "human"}),
            queued(4, prompt="<task-notification>done</task-notification>", commandMode="task-notification"),
            rec("attachment", 5, attachment={"type": "todo_reminder", "content": [], "itemCount": 0}),
        ],
    )
    p = parse_one(path)
    assert [(s["kind"], s["prompt_source"], s["text"]) for s in p.steps[2:]] == [
        (S.USER_MESSAGE, "human", "Also update the changelog"),
        (S.USER_MESSAGE, "human", "And bump the version"),
        (S.SYSTEM, "task-notification", "<task-notification>done</task-notification>"),
    ]


# ----------------------------------------------------------------------------- assistant turns


def test_assistant_blocks_tools_and_usage(home: Path):
    partial = {"input_tokens": 3, "output_tokens": 1, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 50}
    final = {**partial, "output_tokens": 240, "output_tokens_details": {"thinking_tokens": 90}}
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA" * 100}}
    path = write(
        home / "projects" / "p" / f"{SID}.jsonl",
        [
            user(0, "Run the tests", promptSource="typed"),
            # one API response is written as one record per content block, each repeating usage
            assistant(1, {"type": "thinking", "thinking": "", "signature": "sig"}, usage=partial),
            assistant(2, {"type": "text", "text": "Running them."}, usage=partial),
            assistant(3, {"type": "tool_use", "id": "toolu_A", "name": "Bash", "input": {"command": "pytest -q"}}, usage=partial),
            assistant(4, {"type": "tool_use", "id": "toolu_B", "name": "Read", "input": {"file_path": "a.png"}}, usage=final),
            user(5, [{"type": "tool_result", "tool_use_id": "toolu_A", "content": "1 failed", "is_error": True}]),
            user(6, [{"type": "tool_result", "tool_use_id": "toolu_B", "content": [{"type": "text", "text": "a.png"}, image]}]),
            assistant(7, {"type": "text", "text": "One test fails."}, mid="msg_2", usage={"input_tokens": 5, "output_tokens": 7}),
        ],
    )
    p = parse_one(path)
    assert kinds(p) == [S.USER_MESSAGE, S.REASONING, S.ASSISTANT_MESSAGE, S.TOOL_CALL, S.TOOL_CALL, S.TOOL_RESULT, S.TOOL_RESULT, S.ASSISTANT_MESSAGE]
    think, text, call_a, call_b, res_a, res_b, last = p.steps[1:]
    assert think["text"] is None  # only a signature is stored
    assert call_a["tool_name"] == "Bash" and call_a["tool_input"] == {"command": "pytest -q"}
    assert (res_a["tool_call_id"], res_a["tool_name"], res_a["tool_output"], res_a["is_error"]) == ("toolu_A", "Bash", "1 failed", True)
    assert (res_b["tool_call_id"], res_b["tool_name"], res_b["is_error"]) == ("toolu_B", "Read", False)
    assert res_b["tool_output"] == "a.png\n[image]"
    assert all(s["model"] == "claude-opus-4-8" for s in (think, text, call_a, call_b, last))
    # usage is counted once per response, with the final numbers
    assert (think["input_tokens"], think["output_tokens"], think["cache_read_tokens"], think["cache_write_tokens"]) == (3, 240, 1000, 50)
    assert think["reasoning_tokens"] == 90
    assert [s["output_tokens"] for s in (text, call_a, call_b)] == [None, None, None]
    assert last["output_tokens"] == 7
    assert sum(s["output_tokens"] or 0 for s in p.steps) == 247


def test_harness_written_assistant_records_are_system_steps(home: Path):
    synthetic = rec("assistant", 1, message={"id": "x", "role": "assistant", "model": "<synthetic>", "content": [{"type": "text", "text": "No response requested."}]})
    api_error = rec(
        "assistant",
        2,
        isApiErrorMessage=True,
        error="rate_limit",
        message={"id": "y", "role": "assistant", "model": "<synthetic>", "content": [{"type": "text", "text": "API Error: 429"}]},
    )
    system = rec("system", 3, subtype="api_error", content="Retrying in 5s", level="error")
    p = parse_one(write(home / "projects" / "p" / f"{SID}.jsonl", [user(0, "hi", promptSource="typed"), synthetic, api_error, system]))
    assert [(s["kind"], s["is_error"], s["model"]) for s in p.steps[1:]] == [
        (S.SYSTEM, False, None),
        (S.SYSTEM, True, None),
        (S.SYSTEM, True, None),
    ]


def test_odd_records_do_not_crash(home: Path):
    path = write(
        home / "projects" / "p" / f"{SID}.jsonl",
        [
            "{not json",
            "[1, 2, 3]",
            {"type": "user"},
            {"type": "user", "message": "just a string", "sessionId": SID},
            {"type": "user", "message": {"role": "user", "content": None}, "sessionId": SID},
            {"type": "user", "message": {"role": "user", "content": [None, 3, {"type": "tool_result"}]}, "sessionId": SID},
            {"type": "assistant", "message": None, "sessionId": SID},
            {"type": "assistant", "message": {"content": "plain string reply", "model": "claude-opus-4-8"}, "sessionId": SID},
            {"type": "assistant", "message": {"content": [None, "x", {"type": "mystery"}], "usage": "n/a"}, "sessionId": SID},
            {"type": "attachment", "attachment": None},
            {"type": "attachment", "attachment": {"type": "queued_command", "prompt": None}},
            {"type": "derived-from", "sessions": "nope"},
            {"type": "brand-new-record-type", "payload": {"a": 1}},
            {"timestamp": "not a time", "type": "system", "content": "note", "origin": "weird"},
        ],
    )
    p = parse_one(path)
    assert p.meta["session_id"] == SID
    assert S.ASSISTANT_MESSAGE in kinds(p)


def test_file_without_steps_yields_no_session(home: Path):
    path = write(home / "projects" / "p" / f"{SID}.jsonl", [{"type": "summary", "summary": "x"}, {"type": "file-history-snapshot"}])
    assert ClaudeCode().parse(path) == []
