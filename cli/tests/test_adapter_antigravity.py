"""Antigravity adapter tests. Synthetic content in the layout Antigravity keeps under
~/.gemini/antigravity: conversations/<id>.db (protobuf step payloads),
brain/<id>/.system_generated/logs/transcript[_full].jsonl and conversation_summaries.db."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from surrender import schema as S
from surrender.adapters import antigravity as ag
from surrender.adapters.antigravity import Antigravity

CONV = "aaaaaaaa-1111-4222-8333-000000000001"
CHILD = "aaaaaaaa-1111-4222-8333-000000000002"
T0 = 1762076100  # 2026-11-02T09:35:00Z


@pytest.fixture
def root(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("ANTIGRAVITY_HOME", str(tmp_path))
    return tmp_path


# ----------------------------------------------------------------------------- transcript records


def step(i: int, source: str, type_: str, status: str = "DONE", **kw) -> dict:
    return {"step_index": i, "source": source, "type": type_, "status": status, "created_at": f"2026-11-02T09:35:{i:02d}Z", **kw}


def user_input(i: int, text: str) -> dict:
    content = (
        f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n"
        "<ADDITIONAL_METADATA>\nThe current local time is: 2026-11-02T10:35:00+01:00.\n</ADDITIONAL_METADATA>\n"
        "<USER_SETTINGS_CHANGE>\nmode changed\n</USER_SETTINGS_CHANGE>"
    )
    return step(i, "USER_EXPLICIT", "USER_INPUT", content=content)


def planner(i: int, *, content: str | None = None, thinking: str | None = None, calls: list[tuple[str, dict]] = (), **kw) -> dict:
    d = step(i, "MODEL", "PLANNER_RESPONSE", model="gemini-4-neon-high", input_tokens=900, output_tokens=40, cache_read_tokens=700, **kw)
    if content:
        d["content"] = content
    if thinking:
        d["thinking"] = thinking
    if calls:
        d["tool_calls"] = [{"name": name, "args": args} for name, args in calls]
    return d


def result(i: int, content: str, status: str = "DONE", **kw) -> dict:
    return step(i, "MODEL", "GENERIC", status, content=content, **kw)


def write_transcript(root: Path, cid: str, records: list, name: str = "transcript_full.jsonl") -> Path:
    p = root / "brain" / cid / ".system_generated" / "logs" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return p


def conversation(repo: str = "/work/demo/widget") -> list[dict]:
    return [
        user_input(0, "Why is the build slow?"),
        planner(1, thinking="Check the build config first", calls=[("read_file", {"Path": f"{repo}/build.toml"}), ("run_command", {"CommandLine": "make -n", "WaitMsBeforeAsync": 500})]),
        result(2, "[build]\njobs = 1"),
        result(3, "make: *** No rule", "ERROR", error="exit status 2"),
        planner(4, calls=[("webview_browser", {"intention": "open docs", "script": "go()"})]),
        result(5, "Opened the page", media=[{"mime_type": "image/png", "uri": "file:///tmp/shot.png"}]),
        step(6, "SYSTEM", "SYSTEM_MESSAGE", content="<SYSTEM_MESSAGE>\nThe user changed a file.\n</SYSTEM_MESSAGE>"),
        step(7, "SYSTEM", "CHECKPOINT", content="Conversation summary so far"),
        planner(8, content="It runs with one job. Set jobs = 8.", thinking="Done"),
    ]


# ----------------------------------------------------------------------------- database builders


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        out.append((n & 0x7F) | (0x80 if n > 0x7F else 0))
        n >>= 7
        if not n:
            return bytes(out)


def msg(field: int, payload: bytes) -> bytes:
    return _varint((field << 3) | 2) + _varint(len(payload)) + payload


def text(field: int, value: str) -> bytes:
    return msg(field, value.encode("utf-8"))


def num(field: int, value: int) -> bytes:
    return _varint(field << 3) + _varint(value)


def header(i: int, call_ref: str | None = None) -> bytes:
    """Fields every step payload starts with; 5.1.1 is the time, 5.4.1 the call a result answers."""
    info = msg(1, num(1, T0 + i) + num(2, 0)) + num(3, 1)
    if call_ref:
        info += msg(4, text(1, call_ref))
    return num(1, 132 if call_ref else 15) + num(4, 3) + msg(5, info)


def pb_user(i: int, prompt: str) -> bytes:
    return header(i) + msg(19, text(2, prompt) + num(3, 1))


def pb_planner(i: int, *, reply: str | None = None, thinking: str | None = None, calls: list[tuple[str, str, dict]] = ()) -> bytes:
    body = (text(1, reply) if reply else b"") + (text(3, thinking) if thinking else b"")
    for call_id, name, args in calls:
        body += msg(7, text(1, call_id) + text(2, name) + text(3, json.dumps(args)))
    return header(i) + msg(20, body + num(6, 1))


def pb_result(i: int, call_id: str, output: str) -> bytes:
    return header(i, call_id) + msg(140, msg(2, text(1, output)))


def write_db(root: Path, cid: str, rows: list[tuple[int, int, int, bytes]], workspaces: list[str] = ()) -> Path:
    db = root / "conversations" / f"{cid}.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as c:
        c.execute(
            "CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER, status INTEGER, has_subtrajectory INTEGER, metadata BLOB,"
            " error_details BLOB, permissions BLOB, task_details BLOB, render_info BLOB, step_payload BLOB, step_format INTEGER)"
        )
        c.execute("CREATE TABLE trajectory_meta (trajectory_id TEXT, cascade_id TEXT, trajectory_type INTEGER, source INTEGER)")
        c.execute("CREATE TABLE trajectory_metadata_blob (id INTEGER PRIMARY KEY, data BLOB)")
        c.execute("INSERT INTO trajectory_meta VALUES ('traj-1', ?, 4, 1)", (cid,))
        c.execute("INSERT INTO trajectory_metadata_blob VALUES (1, ?)", (text(3, "x") + b"".join(text(7, w) for w in workspaces) + num(25, 1),))
        for idx, step_type, status, payload in rows:
            c.execute("INSERT INTO steps (idx, step_type, status, step_payload) VALUES (?, ?, ?, ?)", (idx, step_type, status, payload))
        c.commit()
    return db


def write_summaries(root: Path, rows: list[dict]) -> None:
    with closing(sqlite3.connect(root / "conversation_summaries.db")) as c:
        c.execute(
            "CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, step_count INTEGER,"
            " last_modified_time TEXT, workspace_uris TEXT, status TEXT, source TEXT, project_id TEXT, agent_name TEXT,"
            " parent_conversation_id TEXT, nesting_depth INTEGER, app_data_dir TEXT, raw_summary BLOB)"
        )
        for r in rows:
            c.execute(
                "INSERT INTO conversation_summaries (conversation_id, title, workspace_uris, status, source, project_id, agent_name, parent_conversation_id, nesting_depth, app_data_dir)"
                " VALUES (?, ?, ?, 'CASCADE_RUN_STATUS_IDLE', '', 'proj-1', ?, ?, ?, 'antigravity')",
                (r["id"], r.get("title", ""), json.dumps(r["workspaces"]) if r.get("workspaces") else "", r.get("agent", ""), r.get("parent", ""), 1 if r.get("parent") else 0),
            )
        c.commit()


def db_rows() -> list[tuple[int, int, int, bytes]]:
    # a call whose bytes are almost all printable: a schema-less decode takes the whole message for a string
    long_args = {"Path": "/work/demo/widget/notes.md", "Content": "plain words only, plain words only, plain words only"}
    return [
        (0, 14, 3, pb_user(0, "Why is the build slow?")),
        (1, 15, 3, pb_planner(1, thinking="Check the build config first", calls=[("call-a", "read_file", {"Path": "/work/demo/widget/build.toml"}), ("call-b", "write_file", long_args)])),
        (2, 132, 3, pb_result(2, "call-a", "[build] jobs = 1")),
        (3, 132, 7, pb_result(3, "call-b", "permission denied")),
        (4, 17, 3, header(4) + msg(24, msg(3, text(1, "model overloaded")) + num(5, 2))),
        (5, 101, 3, header(5) + msg(114, text(1, "The user changed a file."))),
        (6, 23, 3, header(6) + msg(30, text(1, "Conversation summary so far"))),
        (7, 15, 3, pb_planner(7, reply="It runs with one job. Set jobs = 8.")),
    ]


def parse_only(root: Path):
    ad = Antigravity()
    sources = list(ad.discover())
    assert len(sources) == 1
    parsed = ad.parse(sources[0].path)
    assert len(parsed) == 1
    return parsed[0]


def kinds(p) -> list[str]:
    return [s["kind"] for s in p.steps]


# ----------------------------------------------------------------------------- transcript


def test_transcript_record_shape(root: Path):
    write_transcript(root, CONV, conversation())
    p = parse_only(root)
    assert p.meta["session_id"] == CONV and p.meta["model"] == "gemini-4-neon-high"
    assert kinds(p) == [
        S.USER_MESSAGE,
        S.SYSTEM,  # metadata the app appended to the prompt
        S.REASONING,
        S.TOOL_CALL,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.SYSTEM,
        S.SYSTEM,
        S.REASONING,
        S.ASSISTANT_MESSAGE,
    ]
    prompt, appended, think, read, run, read_out, run_out, browse, browse_out, _, _, _, answer = p.steps
    assert (prompt["text"], prompt["prompt_source"]) == ("Why is the build slow?", "human")
    assert "ADDITIONAL_METADATA" in appended["text"] and "Why is the build slow?" not in appended["text"]
    assert prompt["timestamp"] == S.parse_ts("2026-11-02T09:35:00Z")
    # usage is recorded once per model step
    assert (think["input_tokens"], think["output_tokens"], think["cache_read_tokens"]) == (900, 40, 700)
    assert read["input_tokens"] is None
    # calls have no ids on disk; results follow in call order
    assert (read["tool_name"], read["tool_input"]) == ("read_file", {"Path": "/work/demo/widget/build.toml"})
    assert read["tool_call_id"] and read["tool_call_id"] != run["tool_call_id"]
    assert (read_out["tool_call_id"], read_out["tool_name"], read_out["is_error"]) == (read["tool_call_id"], "read_file", False)
    assert (run_out["tool_call_id"], run_out["tool_name"], run_out["is_error"]) == (run["tool_call_id"], "run_command", True)
    assert run_out["tool_output"] == "make: *** No rule\nexit status 2"
    assert browse_out["tool_call_id"] == browse["tool_call_id"] and browse_out["tool_output"].endswith("[media: image/png]")
    assert (answer["text"], answer["model"]) == ("It runs with one job. Set jobs = 8.", "gemini-4-neon-high")
    assert len({s["tool_call_id"] for s in p.steps if s["kind"] == S.TOOL_CALL}) == 3


def test_tool_results_never_pair_across_model_steps(root: Path):
    write_transcript(
        root,
        CONV,
        [
            user_input(0, "go"),
            planner(1, calls=[("read_file", {"Path": "a"}), ("read_file", {"Path": "b"})]),
            result(2, "a contents"),  # the second call never returned
            planner(3, calls=[("read_file", {"Path": "c"})]),
            result(4, "c contents"),
            result(5, "stray"),
        ],
    )
    p = parse_only(root)
    calls = [s for s in p.steps if s["kind"] == S.TOOL_CALL]
    results = [s for s in p.steps if s["kind"] == S.TOOL_RESULT]
    assert [r["tool_call_id"] for r in results] == [calls[0]["tool_call_id"], calls[2]["tool_call_id"], None]


def test_rewound_conversation_keeps_ids_unique(root: Path):
    first = [user_input(0, "Try plan A"), planner(1, calls=[("read_file", {"Path": "a"})]), result(2, "a")]
    again = [user_input(0, "Try plan B"), planner(1, calls=[("read_file", {"Path": "b"})]), result(2, "b")]
    write_transcript(root, CONV, first + again)
    p = parse_only(root)
    assert [s["text"] for s in p.steps if s["kind"] == S.USER_MESSAGE] == ["Try plan A", "Try plan B"]
    calls = [s["tool_call_id"] for s in p.steps if s["kind"] == S.TOOL_CALL]
    assert len(set(calls)) == 2
    assert [s["tool_call_id"] for s in p.steps if s["kind"] == S.TOOL_RESULT] == calls
    prompts = [s["step_id"] for s in p.steps if s["kind"] == S.USER_MESSAGE]
    assert len(set(prompts)) == 2


def test_older_flat_transcript_still_parses(root: Path):
    write_transcript(
        root,
        CONV,
        [
            {"role": "user", "text": "Add retry logic", "timestamp": "2026-10-01T12:00:00Z", "cwd": "/work/demo/widget"},
            {"role": "assistant", "tool_name": "shell", "id": "t1", "args": {"cmd": "pytest"}, "timestamp": "2026-10-01T12:00:02Z"},
            {"role": "tool", "tool_name": "shell", "id": "t1", "output": "2 passed", "timestamp": "2026-10-01T12:00:03Z"},
            {"role": "assistant", "text": "Added exponential backoff", "timestamp": "2026-10-01T12:00:05Z"},
        ],
        name="transcript.jsonl",
    )
    p = parse_only(root)
    assert kinds(p) == [S.USER_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT, S.ASSISTANT_MESSAGE]
    assert p.meta["cwd"] == "/work/demo/widget"


def test_odd_records_do_not_crash(root: Path):
    write_transcript(
        root,
        CONV,
        [
            "{broken",
            {"source": "MODEL", "type": "PLANNER_RESPONSE"},
            {"source": "MODEL", "type": "PLANNER_RESPONSE", "tool_calls": [None, "x", {"name": "read_file"}], "content": None, "step_index": "7"},
            {"source": "MODEL", "type": "GENERIC", "content": None, "media": [None, "x"]},
            {"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "no wrapper here", "created_at": "garbage"},
            {"source": None, "type": "SOMETHING_NEW", "content": "note"},
            {"source": "SYSTEM", "type": 5},
            {},
        ],
    )
    p = parse_only(root)
    assert kinds(p) == [S.TOOL_CALL, S.TOOL_RESULT, S.USER_MESSAGE, S.SYSTEM]


# ----------------------------------------------------------------------------- one session per conversation


def test_database_and_transcripts_are_one_session(root: Path):
    write_db(root, CONV, db_rows())
    write_transcript(root, CONV, conversation())
    write_transcript(root, CONV, [dict(r, content="cut...", truncated_fields=["content"]) if "content" in r else r for r in conversation()], name="transcript.jsonl")
    chunks = root / "brain" / CONV / ".system_generated" / "logs" / "chunks" / "transcript"
    chunks.mkdir(parents=True)
    (chunks / "0.jsonl").write_text("not line json\n")

    ad = Antigravity()
    sources = list(ad.discover())
    assert [s.key for s in sources] == [f"antigravity:{CONV}"]
    p = ad.parse(sources[0].path)[0]
    assert p.meta["session_id"] == CONV
    extra = json.loads(p.meta["extra"])
    assert extra["transcript"] == "transcript_full.jsonl"  # not the truncated copy
    assert (extra["trajectory_id"], extra["cascade_id"]) == ("traj-1", CONV)
    assert p.steps[0]["text"] == "Why is the build slow?"
    assert sum(s["kind"] == S.USER_MESSAGE for s in p.steps) == 1  # not once per file
    # either file of the conversation gives the same session
    for other in (root / "brain" / CONV / ".system_generated" / "logs" / "transcript.jsonl", root / "conversations" / f"{CONV}.db"):
        again = ad.parse(other)[0]
        assert again.meta["session_id"] == CONV and kinds(again) == kinds(p)


def test_step_missing_from_the_transcript_comes_from_the_database(root: Path):
    rows = [
        (0, 14, 3, pb_user(0, "go")),
        (1, 15, 3, pb_planner(1, reply="Working on it.")),
        (2, 17, 3, header(2) + msg(24, msg(3, text(1, "model overloaded")) + num(5, 2))),  # errors are not logged to the transcript
        (3, 15, 3, pb_planner(3, reply="Done.")),
    ]
    write_db(root, CONV, rows)
    write_transcript(root, CONV, [user_input(0, "go"), planner(1, content="Working on it."), planner(3, content="Done.")])
    p = parse_only(root)
    assert [(s["kind"], s["is_error"]) for s in p.steps if s["kind"] != S.SYSTEM or s["is_error"]] == [
        (S.USER_MESSAGE, None),
        (S.ASSISTANT_MESSAGE, None),
        (S.SYSTEM, True),
        (S.ASSISTANT_MESSAGE, None),
    ]
    assert json.loads(p.meta["extra"])["steps_from_database"] == 1


def test_database_only_conversation(root: Path):
    write_db(root, CONV, db_rows(), workspaces=["file:///work/demo/My%20Widget"])
    decoded_calls = ag._get(ag.decode_protobuf(db_rows()[1][3]), 20, 7)
    assert [type(c) for c in decoded_calls] == [list, str]  # the second call is the text look-alike
    p = parse_only(root)
    assert kinds(p) == [S.USER_MESSAGE, S.REASONING, S.TOOL_CALL, S.TOOL_CALL, S.TOOL_RESULT, S.TOOL_RESULT, S.SYSTEM, S.SYSTEM, S.SYSTEM, S.ASSISTANT_MESSAGE]
    prompt, _, read, write, read_out, write_out, error, *_ = p.steps
    assert (prompt["text"], prompt["prompt_source"]) == ("Why is the build slow?", "human")
    assert prompt["timestamp"] == S.parse_ts(T0)
    assert (read["tool_call_id"], read["tool_name"]) == ("call-a", "read_file")
    assert (write["tool_call_id"], write["tool_name"]) == ("call-b", "write_file")  # long text-only call message
    assert json.loads(write["tool_input"])["Path"] == "/work/demo/widget/notes.md"
    assert (read_out["tool_call_id"], read_out["tool_name"], read_out["tool_output"], read_out["is_error"]) == ("call-a", "read_file", "[build] jobs = 1", False)
    assert (write_out["tool_call_id"], write_out["is_error"]) == ("call-b", True)
    assert error["is_error"] and "model overloaded" in error["text"]
    assert p.meta["cwd"] == "/work/demo/My Widget"


def test_database_results_pair_by_the_call_they_name(root: Path):
    rows = [
        (0, 15, 3, pb_planner(0, calls=[("call-a", "read_file", {"Path": "a"}), ("call-b", "read_file", {"Path": "b"})])),
        (1, 132, 3, pb_result(1, "call-b", "b first")),
        (2, 132, 3, pb_result(2, "call-a", "a second")),
    ]
    write_db(root, CONV, rows)
    p = parse_only(root)
    assert [(s["tool_call_id"], s["tool_output"]) for s in p.steps if s["kind"] == S.TOOL_RESULT] == [("call-b", "b first"), ("call-a", "a second")]


# ----------------------------------------------------------------------------- summaries: cwd, title, parent


def test_cwd_title_and_parent_come_from_the_summaries(root: Path):
    repo, other = "/work/demo/My Widget", "/work/demo/gadget"
    write_transcript(root, CONV, conversation(other))
    child = [
        step(0, "SYSTEM", "SYSTEM_MESSAGE", content="<SYSTEM_MESSAGE>\nYou are a subagent. Find the slow build step.\n</SYSTEM_MESSAGE>"),
        planner(1, calls=[("read_file", {"Path": f"{repo}/Makefile"})]),
        result(2, "all:"),
        step(3, "SYSTEM", "SYSTEM_MESSAGE", content="<SYSTEM_MESSAGE>\nReminder\n</SYSTEM_MESSAGE>"),
        planner(4, content="The link step."),
    ]
    write_transcript(root, CHILD, child)
    workspaces = ["file:///work/demo/My%20Widget", "file:///work/demo/gadget"]
    write_summaries(
        root,
        [
            {"id": CONV, "title": "Slow build", "workspaces": workspaces},
            {"id": CHILD, "workspaces": workspaces, "parent": CONV, "agent": "build-scout"},
        ],
    )
    ad = Antigravity()
    by_id = {p.meta["session_id"]: p for s in ad.discover() for p in ad.parse(s.path)}
    assert sorted(by_id) == [CONV, CHILD]
    top, sub = by_id[CONV], by_id[CHILD]
    # two workspace folders are recorded; the one whose files were touched is the cwd
    assert (top.meta["cwd"], sub.meta["cwd"]) == (other, repo)
    assert json.loads(top.meta["extra"])["workspaces"] == [repo, other]
    assert (top.meta["title"], top.meta.get("parent_session_id")) == ("Slow build", None)
    assert sub.meta["parent_session_id"] == CONV
    assert json.loads(sub.meta["extra"])["agent_name"] == "build-scout"
    # a subagent conversation opens with its task, written by the parent agent
    assert [(s["kind"], s["prompt_source"]) for s in sub.steps if s["kind"] in (S.USER_MESSAGE, S.SYSTEM)] == [(S.USER_MESSAGE, "subagent"), (S.SYSTEM, None)]
    assert [s["prompt_source"] for s in top.steps if s["kind"] == S.USER_MESSAGE] == ["human"]


def test_cwd_defaults_to_the_first_workspace(root: Path):
    write_transcript(root, CONV, [user_input(0, "hi"), planner(1, content="hello")])
    write_summaries(root, [{"id": CONV, "workspaces": ["file:///work/demo/widget", "file:///work/demo/gadget"]}])
    assert parse_only(root).meta["cwd"] == "/work/demo/widget"


def test_cwd_without_a_recorded_workspace(root: Path):
    inside = [user_input(0, "hi"), planner(1, calls=[("read_file", {"Path": "/work/demo/gadget/src/a.py"})]), result(2, "x")]
    write_transcript(root, CONV, inside)
    write_transcript(root, CHILD, [user_input(0, "hi"), planner(1, calls=[("read_file", {"Path": "/elsewhere/a.py"})]), result(2, "x")])
    write_summaries(root, [{"id": CONV}, {"id": CHILD}, {"id": "other", "workspaces": ["file:///work/demo/gadget"]}])
    ad = Antigravity()
    by_id = {p.meta["session_id"]: p for s in ad.discover() for p in ad.parse(s.path)}
    # no workspace on record: only a known workspace that holds the touched files is used
    assert by_id[CONV].meta["cwd"] == "/work/demo/gadget"
    assert json.loads(by_id[CONV].meta["extra"])["cwd_source"] == "tool_paths"
    assert by_id[CHILD].meta.get("cwd") is None


# ----------------------------------------------------------------------------- databases are only read


def test_databases_are_opened_read_only_and_closed(root: Path, monkeypatch):
    db = write_db(root, CONV, db_rows(), workspaces=["file:///work/demo/widget"])
    write_summaries(root, [{"id": CONV, "title": "Slow build"}])
    opened: list[sqlite3.Connection] = []
    real = ag.connect_ro

    def tracking(path: Path) -> sqlite3.Connection:
        con = real(path)
        opened.append(con)
        return con

    monkeypatch.setattr(ag, "connect_ro", tracking)
    before = db.read_bytes()
    p = parse_only(root)
    assert p.meta["title"] == "Slow build" and p.meta["cwd"] == "/work/demo/widget"
    assert opened
    for con in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            con.execute("select 1")
    assert db.read_bytes() == before
    assert not Path(f"{db}-wal").exists() and not Path(f"{db}-journal").exists()
