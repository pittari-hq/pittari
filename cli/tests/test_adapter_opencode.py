"""OpenCode adapter tests. Fixtures are synthetic content in the three real storage layouts:
v1 JSON files (opencode <= 1.1), v1 SQLite tables (1.2 - 1.x) and v2 SQLite tables (2.x).
Table definitions in fixtures/opencode/*.sql are taken from the tool's own migrations."""

from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from surrender import schema as S
from surrender.adapters import opencode as oc
from surrender.adapters.opencode import OpenCode

FIX = Path(__file__).parent / "fixtures" / "opencode"
ROOT = "/work/demo/widget-service"
PID = "3f9a1c0de4b2a7718c5d6e9f0a1b2c3d4e5f6071"
SID = "ses_5d01aaaaffffAbCdEfGh012345"
CHILD = "ses_5d01bbbbffffZyXwVuTs543210"
V2 = "ses_7e02ccccffffQwErTyUi678901"
T = 1762076100000

V1_KINDS = [
    S.USER_MESSAGE,
    S.SYSTEM,  # synthetic text part
    S.REASONING,
    S.ASSISTANT_MESSAGE,
    S.TOOL_CALL,
    S.TOOL_RESULT,
    S.TOOL_CALL,
    S.TOOL_RESULT,
    S.TOOL_CALL,  # still running
    S.SYSTEM,  # aborted
    S.USER_MESSAGE,
    S.ASSISTANT_MESSAGE,
]


@pytest.fixture
def data(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.delenv("OPENCODE_DB", raising=False)
    monkeypatch.setenv("OPENCODE_DATA_DIR", str(tmp_path))
    return tmp_path


def _load_json(p: Path) -> dict:
    return json.loads(p.read_text())


def _build_v1_db(db: Path, storage: Path = FIX / "storage") -> None:
    """Import the JSON storage tree the way OpenCode 1.2's json-migration.ts does."""
    with closing(sqlite3.connect(db)) as c:
        c.executescript((FIX / "schema_v1.sql").read_text())
        for f in storage.glob("project/*.json"):
            d = _load_json(f)
            c.execute("insert into project values (?,?,?,?,?,?,?,?,?,?)", (f.stem, d.get("worktree", "/"), d.get("vcs"), None, None, None, T, T, None, "[]"))
        for f in storage.glob("session/*/*.json"):
            d = _load_json(f)
            c.execute(
                "insert into session (id, project_id, parent_id, slug, directory, title, version, time_created, time_updated) values (?,?,?,?,?,?,?,?,?)",
                (f.stem, f.parent.name, d.get("parentID"), d.get("slug", ""), d.get("directory", ""), d.get("title", ""), d.get("version", ""), d["time"]["created"], d["time"]["updated"]),
            )
        for f in storage.glob("message/*/*.json"):
            d = _load_json(f)
            created = d["time"]["created"]
            rest = {k: v for k, v in d.items() if k not in ("id", "sessionID")}
            c.execute("insert into message values (?,?,?,?,?)", (f.stem, f.parent.name, created, created, json.dumps(rest)))
        for f in storage.glob("part/*/*.json"):
            d = _load_json(f)
            rest = {k: v for k, v in d.items() if k not in ("id", "sessionID", "messageID")}
            c.execute("insert into part values (?,?,?,?,?,?)", (f.stem, f.parent.name, d["sessionID"], T, T, json.dumps(rest)))
        c.commit()


def _add_v2(db: Path, sid: str | None = None) -> dict:
    rows = _load_json(FIX / "v2_rows.json")
    s = rows["session"]
    sid = sid or s["id"]
    with closing(sqlite3.connect(db)) as c:
        c.executescript((FIX / "schema_v2.sql").read_text())
        p = rows["project"]
        c.execute("insert or ignore into project (id, worktree, time_created, time_updated, sandboxes) values (?,?,?,?,?)", (p["id"], p["worktree"], T, T, "[]"))
        c.execute(
            "insert into session_v2 (id, project_id, parent_id, slug, directory, path, title, version, agent, model, time_created, time_updated) values (?,?,?,?,?,?,?,?,?,?,?,?)",
            (sid, s["project_id"], s["parent_id"], s["slug"], s["directory"], s["path"], s["title"], s["version"], s["agent"], json.dumps(s["model"]), s["time_created"], s["time_updated"]),
        )
        for seq, m in enumerate(rows["messages"]):
            mid = f"{m['id']}_{sid[-4:]}"
            created = m["data"]["time"]["created"]
            c.execute("insert into session_message values (?,?,?,?,?,?,?)", (mid, sid, m["type"], seq, created, created, json.dumps(m["data"])))
            for ordinal, part in enumerate(m.get("parts", [])):
                c.execute(
                    "insert into session_part values (?,?,?,?,?,?,?,?)",
                    (mid, sid, ordinal, part["type"], part.get("call_id"), created, created, json.dumps({"type": part["type"], **part["data"]})),
                )
        c.commit()
    return rows


def _kinds(parsed) -> list[str]:
    return [s["kind"] for s in parsed.steps]


def _check_v1_main(parsed, storage_label: str = "v1") -> None:
    meta, steps = parsed.meta, parsed.steps
    assert meta["agent"] == "opencode" and meta["session_id"] == SID
    assert meta["cwd"] == ROOT + "/api"
    assert meta["title"] == "Add retry to widget client"
    assert meta["agent_version"] == "1.1.65"
    assert meta["started_at"] == S.parse_ts(T)
    assert meta["parent_session_id"] is None
    assert json.loads(meta["extra"]) == {"storage": storage_label, "project_id": PID}
    assert _kinds(parsed) == V1_KINDS

    prompts = [s for s in steps if s["kind"] == S.USER_MESSAGE]
    assert [s["text"] for s in prompts] == ["Add a retry to the widget client", "No, don't sleep. Use the existing backoff helper."]
    assert all(s["prompt_source"] == "human" for s in prompts)
    assert steps[1]["role"] == "system" and steps[1]["prompt_source"] is None

    reasoning = steps[2]
    assert reasoning["text"] == "Read the client module first."
    assert reasoning["timestamp"] == S.parse_ts(T + 2100) and reasoning["model"] == "claude-sonnet-4-5"
    # per-message tokens on the first step of the assistant message only
    assert (reasoning["input_tokens"], reasoning["output_tokens"], reasoning["reasoning_tokens"]) == (1200, 80, 40)
    assert (reasoning["cache_read_tokens"], reasoning["cache_write_tokens"]) == (300, 50)
    assert steps[3]["input_tokens"] is None

    read_call, read_res, bash_call, bash_res, running = steps[4:9]
    assert read_call["tool_name"] == "read" and read_call["tool_call_id"] == read_res["tool_call_id"] == "toolu_read_1"
    assert json.loads(read_call["tool_input"]) == {"filePath": "src/client.py"}
    assert read_res["tool_output"] == "def fetch():\n    return 1\n" and read_res["is_error"] is False
    assert read_res["timestamp"] == S.parse_ts(T + 2700)
    assert json.loads(bash_call["tool_input"])["command"] == "pytest -q"
    assert bash_res["tool_call_id"] == "toolu_bash_1" and bash_res["is_error"] is True and bash_res["tool_output"] == "1 failed"
    assert running["tool_call_id"] == "toolu_bash_2"
    assert steps[9]["text"] == oc.ABORTED and any(m in steps[9]["text"] for m in S.INTERRUPT_MARKERS)
    assert steps[-1]["text"] == "Done. The client now retries with backoff."
    assert all(s["timestamp"] is not None for s in steps)

    S.assign_sequence(steps)
    row = S.finalize_session(meta, steps, S.build_turns(SID, "opencode", steps))
    assert row["num_human_prompts"] == 2 and row["num_tool_calls"] == 3 and row["num_tool_errors"] == 1
    assert row["num_interruptions"] == 1 and row["model"] == "claude-sonnet-4-5" and row["input_tokens"] == 2700


def test_v1_json_storage(data: Path):
    shutil.copytree(FIX / "storage", data / "storage")
    ad = OpenCode()
    srcs = {s.key: s for s in ad.discover()}
    assert set(srcs) == {f"opencode:{SID}", f"opencode:{CHILD}"}
    assert srcs[f"opencode:{SID}"].path == data / "storage" / "session" / PID / f"{SID}.json"

    (parsed,) = ad.parse(srcs[f"opencode:{SID}"].path)
    _check_v1_main(parsed)

    (child,) = ad.parse(srcs[f"opencode:{CHILD}"].path)
    assert child.meta["parent_session_id"] == SID
    assert child.meta["cwd"] == ROOT  # empty session directory: taken from the assistant message path
    assert _kinds(child) == [S.USER_MESSAGE, S.ASSISTANT_MESSAGE]
    assert child.steps[0]["prompt_source"] == "subagent"

    # a new part under the last message changes the fingerprint
    before = srcs[f"opencode:{SID}"].fingerprint
    (data / "storage" / "part" / "msg_0005" / "prt_0005z.json").write_text(json.dumps({"type": "text", "text": "More."}))
    after = {s.key: s for s in ad.discover()}[f"opencode:{SID}"].fingerprint
    assert before != after


def test_v1_json_falls_back_to_project_worktree(data: Path):
    shutil.copytree(FIX / "storage", data / "storage")
    msg = data / "storage" / "message" / CHILD / "msg_0102.json"
    d = _load_json(msg)
    del d["path"]
    msg.write_text(json.dumps(d))
    (child,) = OpenCode().parse(data / "storage" / "session" / PID / f"{CHILD}.json")
    assert child.meta["cwd"] == ROOT


def test_v1_sqlite(data: Path):
    _build_v1_db(data / "opencode.db")
    ad = OpenCode()
    srcs = {s.key: s for s in ad.discover()}
    assert set(srcs) == {f"opencode:{SID}", f"opencode:{CHILD}"}
    assert str(srcs[f"opencode:{SID}"].path) == f"{data / 'opencode.db'}#{SID}"
    assert srcs[f"opencode:{SID}"].fingerprint == f"v1:{T + 60000}:5:14"

    (parsed,) = ad.parse(srcs[f"opencode:{SID}"].path)
    _check_v1_main(parsed)
    (child,) = ad.parse(srcs[f"opencode:{CHILD}"].path)
    assert child.meta["parent_session_id"] == SID and child.meta["cwd"] == ROOT
    assert ad.parse(Path(f"{data / 'opencode.db'}#ses_missing")) == []


def test_json_and_sqlite_copies_yield_each_session_once(data: Path):
    # 1.2 imports the JSON files into SQLite and leaves them on disk
    shutil.copytree(FIX / "storage", data / "storage")
    _build_v1_db(data / "opencode.db")
    srcs = list(OpenCode().discover())
    assert sorted(s.key for s in srcs) == sorted([f"opencode:{SID}", f"opencode:{CHILD}"])
    assert all("#" in str(s.path) for s in srcs)  # the database copy wins


def test_v2_sqlite(data: Path):
    db = data / "opencode.db"
    _add_v2(db)
    ad = OpenCode()
    (src,) = list(ad.discover())
    assert src.key == f"opencode:{V2}" and src.fingerprint.startswith("v2:")
    (parsed,) = ad.parse(src.path)
    meta, steps = parsed.meta, parsed.steps

    assert meta["session_id"] == V2 and meta["cwd"] == ROOT + "/api"
    assert meta["agent_version"] == "2.5.1" and meta["model"] == "claude-sonnet-4-5"
    assert meta["title"] == "Add retry to widget client"
    assert meta["started_at"] == S.parse_ts(1765271700000)
    assert _kinds(parsed) == [
        S.SYSTEM,
        S.USER_MESSAGE,
        S.REASONING,
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.SYSTEM,  # idle: interrupted
        S.USER_COMMAND,  # shell
        S.SYSTEM,  # synthetic
        S.USER_MESSAGE,
        S.ASSISTANT_MESSAGE,  # content inline in the message row
        S.SYSTEM,  # compaction summary
    ]
    prompts = [s for s in steps if s["kind"] == S.USER_MESSAGE]
    assert [s["text"] for s in prompts] == ["Add a retry to the widget client", "No, don't sleep. Use the existing backoff helper."]
    assert all(s["prompt_source"] == "human" for s in prompts)

    reasoning = steps[2]
    assert reasoning["model"] == "claude-sonnet-4-5" and reasoning["input_tokens"] == 1200
    assert reasoning["cache_write_tokens"] == 50 and steps[3]["input_tokens"] is None
    assert reasoning["timestamp"] == S.parse_ts(1765271700000 + 2100)
    read_call, read_res, bash_call, bash_res, running = steps[4:9]
    assert read_call["tool_name"] == "read" and read_call["tool_call_id"] == read_res["tool_call_id"] == "toolu_read_1"
    assert read_res["tool_output"] == "def fetch():\n    return 1\n" and not read_res["is_error"]
    assert read_res["timestamp"] == S.parse_ts(1765271700000 + 2700)
    assert bash_res["is_error"] is True and bash_res["tool_output"] == "exit code 1\n1 failed"
    assert json.loads(bash_call["tool_input"]) == {"command": "pytest -q"}
    assert running["tool_call_id"] == "toolu_bash_2"
    assert steps[9]["text"] == oc.ABORTED
    shell = steps[10]
    assert shell["text"] == "!git status --short" and shell["tool_output"] == " M src/client.py\n" and shell["is_error"] is False
    assert steps[13]["text"] == "Done. The client now retries with backoff." and steps[13]["input_tokens"] == 1500

    S.assign_sequence(steps)
    row = S.finalize_session(meta, steps, S.build_turns(V2, "opencode", steps))
    assert row["num_human_prompts"] == 2 and row["num_tool_errors"] == 1 and row["num_interruptions"] == 1


def test_v2_database_keeps_v1_rows_and_other_channel_dbs(data: Path):
    # a 2.x database still holds the v1 tables; a session imported into v2 is read from v2 only
    db = data / "opencode.db"
    _build_v1_db(db)
    _add_v2(db, sid=SID)  # SID exists in both `session` and `session_v2`
    _add_v2(data / "opencode-next.db", sid=SID)  # and again in a pre-release database
    shutil.copytree(FIX / "storage", data / "storage")

    ad = OpenCode()
    srcs = {s.key: s for s in ad.discover()}
    assert set(srcs) == {f"opencode:{SID}", f"opencode:{CHILD}"}
    assert srcs[f"opencode:{SID}"].fingerprint.startswith("v2:")
    assert str(srcs[f"opencode:{SID}"].path).startswith(str(db))
    assert json.loads(ad.parse(srcs[f"opencode:{SID}"].path)[0].meta["extra"])["storage"] == "v2"
    assert json.loads(ad.parse(srcs[f"opencode:{CHILD}"].path)[0].meta["extra"])["storage"] == "v1"

    # a v2 row with no imported history falls back to the v1 rows
    with closing(sqlite3.connect(db)) as c:
        c.execute("delete from session_part")
        c.execute("delete from session_message")
        c.commit()
    assert json.loads(ad.parse(srcs[f"opencode:{SID}"].path)[0].meta["extra"])["storage"] == "v1"


def test_v2_empty_directory_uses_project_worktree(data: Path):
    db = data / "opencode.db"
    _add_v2(db)
    with closing(sqlite3.connect(db)) as c:
        c.execute("update session_v2 set directory = ''")
        c.commit()
    assert OpenCode().parse(Path(f"{db}#{V2}"))[0].meta["cwd"] == ROOT


def test_database_is_opened_read_only_and_closed(data: Path, monkeypatch):
    db = data / "opencode.db"
    _add_v2(db)
    opened: list[sqlite3.Connection] = []
    real = oc._connect

    def tracking(path: Path) -> sqlite3.Connection:
        c = real(path)
        opened.append(c)
        return c

    monkeypatch.setattr(oc, "_connect", tracking)
    ad = OpenCode()
    for s in ad.discover():
        ad.parse(s.path)
    assert len(opened) == 2
    with pytest.raises(sqlite3.OperationalError):  # read-only
        with closing(real(db)) as c:
            c.execute("delete from session_v2")
    for c in opened:
        with pytest.raises(sqlite3.ProgrammingError):  # closed
            c.execute("select 1")


def test_odd_records_do_not_crash(data: Path):
    # not a database, and a database with unrelated tables
    (data / "opencode-broken.db").write_bytes(b"this is not sqlite")
    with closing(sqlite3.connect(data / "opencode-other.db")) as c:
        c.execute("create table unrelated (id text)")
        c.commit()
    db = data / "opencode.db"
    _build_v1_db(db)
    with closing(sqlite3.connect(db)) as c:
        c.execute("insert into message values ('msg_bad1', ?, ?, ?, 'not json')", (SID, T + 100, T + 100))
        c.execute("insert into part values ('prt_bad1', 'msg_0005', ?, ?, ?, '[1,2]')", (SID, T, T))
        c.execute("insert into part values ('prt_bad2', 'msg_0005', ?, ?, ?, ?)", (SID, T, T, json.dumps({"type": "tool", "state": "oops"})))
        c.execute("insert into part values ('prt_bad3', 'msg_0005', ?, ?, ?, ?)", (SID, T, T, json.dumps({"type": "text", "text": None})))
        c.execute("insert into session (id, project_id, slug, directory, title, version, time_created, time_updated) values ('ses_empty', ?, '', '', '', '', 1, 1)", (PID,))
        c.commit()
    ad = OpenCode()
    srcs = list(ad.discover())
    assert len(srcs) == 3
    parsed = [p for s in srcs for p in ad.parse(s.path)]
    assert sorted(p.meta["session_id"] for p in parsed) == sorted([SID, CHILD])  # the empty session yields nothing
    main = next(p for p in parsed if p.meta["session_id"] == SID)
    assert _kinds(main).count(S.TOOL_CALL) == 4  # the malformed tool part still becomes a call

    # missing / corrupt JSON files
    storage = data / "storage"
    (storage / "session" / "p1").mkdir(parents=True)
    (storage / "session" / "p1" / "ses_corrupt.json").write_text("{nope")
    (storage / "session" / "p1" / "ses_nomsgs.json").write_text(json.dumps({"id": "ses_nomsgs", "time": {"created": 1}}))
    assert ad.parse(storage / "session" / "p1" / "ses_corrupt.json") == []
    assert ad.parse(storage / "session" / "p1" / "ses_nomsgs.json") == []
    assert OpenCode().parse(data / "nope" / "x" / "y" / "z.json") == []


def test_no_data_dir(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENCODE_DATA_DIR", str(tmp_path / "missing"))
    assert list(OpenCode().discover()) == []
