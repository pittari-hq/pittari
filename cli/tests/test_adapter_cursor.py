"""Cursor adapter tests. Synthetic content in the layout Cursor keeps under its User
directory: globalStorage/state.vscdb (cursorDiskKV, composerHeaders) and one
workspaceStorage/<id>/ folder per workspace (workspace.json + its own state.vscdb)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from surrender import schema as S
from surrender.adapters import cursor as cur
from surrender.adapters.cursor import Cursor, connect_ro, uri_to_path


class Store:
    """A fake Cursor User directory."""

    def __init__(self, user_dir: Path):
        self.user_dir = user_dir
        self.db = user_dir / "globalStorage" / "state.vscdb"
        self.db.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.db)) as c:
            c.execute("CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB)")
            c.execute("CREATE TABLE cursorDiskKV (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB)")
            c.execute("CREATE TABLE composerHeaders (composerId TEXT PRIMARY KEY, workspaceId TEXT, isSubagent INTEGER, value TEXT)")
            c.commit()

    def kv(self, key, value) -> None:
        with closing(sqlite3.connect(self.db)) as c:
            c.execute("INSERT INTO cursorDiskKV VALUES (?, ?)", (key, value if value is None or isinstance(value, str) else json.dumps(value)))
            c.commit()

    def composer(self, cid: str, bubbles: list[dict] | None = None, *, inline: bool = False, **fields) -> None:
        bubbles = [user_bubble("b1", "Fix the flaky test"), ai_bubble("b2", text="Fixed.")] if bubbles is None else bubbles
        data = {"_v": 10, "composerId": cid, "name": f"Chat {cid}", "createdAt": 1762076100000, "lastUpdatedAt": 1762076200000, **fields}
        if inline:
            data["conversation"] = bubbles
        else:
            data["fullConversationHeadersOnly"] = [{"bubbleId": b["bubbleId"], "type": b["type"]} for b in bubbles]
            for b in bubbles:
                self.kv(f"bubbleId:{cid}:{b['bubbleId']}", b)
        self.kv(f"composerData:{cid}", data)

    def header(self, cid: str, workspace_id: str | None, value: dict) -> None:
        with closing(sqlite3.connect(self.db)) as c:
            c.execute("INSERT INTO composerHeaders VALUES (?, ?, 0, ?)", (cid, workspace_id, json.dumps(value)))
            c.commit()

    def workspace(self, ws_id: str, *, folder: str | None = None, workspace_file: str | None = None, composers: list[str] = ()) -> None:
        d = self.user_dir / "workspaceStorage" / ws_id
        d.mkdir(parents=True)
        (d / "workspace.json").write_text(json.dumps({"folder": folder} if folder else {"workspace": workspace_file}))
        with closing(sqlite3.connect(d / "state.vscdb")) as c:
            c.execute("CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB)")
            value = {"allComposers": [{"type": "head", "composerId": cid, "name": "x"} for cid in composers], "selectedComposerIds": list(composers)}
            c.execute("INSERT INTO ItemTable VALUES ('composer.composerData', ?)", (json.dumps(value),))
            c.commit()


def user_bubble(bid: str, text: str, **kw) -> dict:
    return {"_v": 3, "type": 1, "bubbleId": bid, "text": text, **kw}


def ai_bubble(bid: str, **kw) -> dict:
    return {"_v": 3, "type": 2, "bubbleId": bid, "text": "", **kw}


@pytest.fixture
def store(tmp_path: Path, monkeypatch) -> Store:
    user_dir = tmp_path / "Cursor" / "User"
    monkeypatch.setenv("CURSOR_USER_DIR", str(user_dir))
    return Store(user_dir)


def sessions(ad: Cursor | None = None) -> dict[str, object]:
    ad = ad or Cursor()
    return {p.meta["session_id"]: p for s in ad.discover() for p in ad.parse(s.path)}


def cwd_of(cid: str) -> tuple[str | None, str | None]:
    p = sessions()[cid]
    return p.meta["cwd"], json.loads(p.meta["extra"]).get("cwd_source")


# ----------------------------------------------------------------------------- file URIs


def test_uri_to_path():
    assert uri_to_path("file:///work/demo/widget") == "/work/demo/widget"
    assert uri_to_path("file:///work/My%20Project/caf%C3%A9") == "/work/My Project/café"
    assert uri_to_path("file:///c%3A/Users/dev/widget") == "c:/Users/dev/widget"
    assert uri_to_path("file://server/share/widget") == "//server/share/widget"
    assert uri_to_path("/work/demo/widget") == "/work/demo/widget"
    assert uri_to_path({"$mid": 1, "fsPath": "/work/demo/widget", "path": "/work/demo/widget", "scheme": "file"}) == "/work/demo/widget"
    for not_local in ("vscode-remote://ssh-remote%2Bbox/home/dev/widget", {"scheme": "vscode-remote", "path": "/x"}, "", None, 3):
        assert uri_to_path(not_local) is None


# ----------------------------------------------------------------------------- working directory


def test_cwd_from_the_conversation_itself(store: Store):
    store.composer("c1", workspaceIdentifier={"id": "ws1", "uri": {"fsPath": "/work/demo/widget", "scheme": "file"}})
    assert cwd_of("c1") == ("/work/demo/widget", "composer")


def test_cwd_from_the_composer_headers_table(store: Store):
    store.composer("c1")
    store.header("c1", "ws1", {"composerId": "c1", "workspaceIdentifier": {"id": "ws1", "uri": {"fsPath": "/work/demo/widget", "scheme": "file"}}})
    store.composer("c2")
    store.header("c2", "ws2", {"composerId": "c2"})  # only the workspace id: look the folder up
    store.workspace("ws2", folder="file:///work/demo/gadget")
    assert cwd_of("c1") == ("/work/demo/widget", "composer_headers")
    assert cwd_of("c2") == ("/work/demo/gadget", "composer_headers")


def test_cwd_from_the_workspace_that_lists_the_conversation(store: Store):
    store.composer("c1")
    store.composer("c2")
    store.workspace("ws1", folder="file:///work/My%20Project", composers=["c1"])  # percent-encoded on disk
    store.workspace("ws2", folder="file:///work/demo/gadget", composers=["c2"])
    assert cwd_of("c1") == ("/work/My Project", "workspace_storage")
    assert cwd_of("c2") == ("/work/demo/gadget", "workspace_storage")


def test_cwd_from_a_multi_root_workspace_file(store: Store, tmp_path: Path):
    ws_file = tmp_path / "work" / "demo" / "all.code-workspace"
    ws_file.parent.mkdir(parents=True)
    ws_file.write_text('{\n  // the two repos\n  "folders": [{"path": "api"}, {"path": "../shared/web app"},],\n  "settings": {}\n}')
    api, web = str(tmp_path / "work" / "demo" / "api"), str(tmp_path / "work" / "shared" / "web app")
    store.workspace("ws1", workspace_file=ws_file.as_uri(), composers=["c1", "c2"])
    # c1 only touched files of the second folder; c2 touched nothing we can see
    store.composer("c1", originalFileStates={Path(web, "src", "a.ts").as_uri(): {}, Path(web, "b.ts").as_uri(): {}, Path(api, "x.py").as_uri(): {}})
    store.composer("c2")
    assert cwd_of("c1") == (web, "workspace_storage")
    assert cwd_of("c2") == (api, "workspace_storage")


def test_cwd_from_bubbles_worktree_and_terminal(store: Store):
    store.composer("c1", [user_bubble("b1", "hi", workspaceUris=["file:///work/demo/caf%C3%A9"])])
    store.composer("c2", gitWorktree={"worktreePath": "/work/trees/feature-x", "branchName": "feature-x"})
    store.composer("c3", [user_bubble("b1", "hi"), ai_bubble("b2", text="ok", lastTerminalCwd="/work/demo/widget")])
    assert cwd_of("c1") == ("/work/demo/café", "bubble_workspace_uri")
    assert cwd_of("c2") == ("/work/trees/feature-x", "git_worktree")
    assert sessions()["c2"].meta["git_branch"] == "feature-x"
    assert cwd_of("c3") == ("/work/demo/widget", "terminal_cwd")


def test_cwd_last_resort_is_a_known_workspace_holding_its_files(store: Store):
    store.workspace("ws1", folder="file:///work/demo/widget")
    store.workspace("ws2", folder="file:///work/demo/widget/packages/core")
    store.composer("c1", codeBlockData={"file:///work/demo/widget/packages/core/a.ts": {}, "file:///work/demo/widget/packages/core/b.ts": {}})
    store.composer("c2", codeBlockData={"file:///elsewhere/a.ts": {}})
    assert cwd_of("c1") == ("/work/demo/widget/packages/core", "file_paths")
    assert cwd_of("c2") == (None, None)


# ----------------------------------------------------------------------------- content


def test_bubbles_stored_separately(store: Store):
    store.composer(
        "c1",
        [
            user_bubble("b1", "Fix the flaky test", createdAt="2026-11-02T09:35:00.000Z"),
            ai_bubble("b2", thinking={"text": "Look at the retry loop", "signature": "sig"}, modelInfo={"modelName": "claude-4.5-sonnet"}, timingInfo={"clientStartTime": 1200.5, "clientRpcSendTime": 1762076105000}),
            ai_bubble("b3", toolFormerData={"toolCallId": "tool_1", "name": "run_terminal_cmd", "status": "completed", "rawArgs": '{"command":"pytest"}', "params": "{}", "result": '{"output":"1 failed"}'}),
            ai_bubble("b4", toolFormerData={"toolCallId": "tool_2", "name": "edit_file", "status": "error", "rawArgs": "{}", "error": {"clientVisibleErrorMessage": "no such file"}}),
            ai_bubble("b5", toolFormerData={"toolCallId": "tool_3", "name": "run_terminal_cmd", "status": "completed", "rawArgs": "{}", "userDecision": "rejected"}),
            ai_bubble("b6", toolFormerData={"toolCallId": "tool_4", "name": "read_file", "status": "loading", "rawArgs": "{}"}),
            ai_bubble("b7", toolFormerData={"additionalData": {}}),  # placeholder without a call
            ai_bubble("b8", errorDetails={"message": "Connection failed", "requestId": "r1", "extraButtons": []}),
            ai_bubble("b9", text="The retry loop was off by one.", tokenCount={"inputTokens": 1200, "outputTokens": 80}),
        ],
        modelConfig={"modelName": "default"},
        usageData={"claude-4.5-sonnet": {"amount": 4, "costInCents": 12}, "gpt-5": {"amount": 1, "costInCents": 3}},
        createdOnBranch="fix/flaky",
        unifiedMode="agent",
    )
    p = sessions()["c1"]
    assert [s["kind"] for s in p.steps] == [
        S.USER_MESSAGE,
        S.REASONING,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,  # still loading: no result
        S.SYSTEM,
        S.ASSISTANT_MESSAGE,
    ]
    prompt, think, call, result, _, failed, _, rejected, _, error, answer = p.steps
    assert (prompt["text"], prompt["prompt_source"]) == ("Fix the flaky test", "human")
    assert prompt["timestamp"] == S.parse_ts("2026-11-02T09:35:00Z")
    assert think["timestamp"] == S.parse_ts(1762076105000) and think["model"] == "claude-4.5-sonnet"
    assert call["timestamp"] == think["timestamp"]  # bubbles without a time keep the previous one
    assert (call["tool_name"], call["tool_call_id"], call["tool_input"]) == ("run_terminal_cmd", "tool_1", '{"command":"pytest"}')
    assert (result["tool_call_id"], result["tool_output"], result["is_error"]) == ("tool_1", '{"output":"1 failed"}', False)
    assert failed["is_error"] and "no such file" in failed["tool_output"]
    assert rejected["is_error"] and rejected["tool_output"] == "[rejected by user]"
    assert (error["text"], error["is_error"]) == ("Connection failed", True)
    assert (answer["input_tokens"], answer["output_tokens"], answer["model"]) == (1200, 80, "claude-4.5-sonnet")
    assert (p.meta["model"], p.meta["title"], p.meta["git_branch"]) == ("claude-4.5-sonnet", "Chat c1", "fix/flaky")
    assert p.meta["started_at"] == S.parse_ts(1762076100000)
    assert json.loads(p.meta["extra"])["mode"] == "agent"


def test_bubbles_stored_inline(store: Store):
    store.composer("c1", inline=True)
    p = sessions()["c1"]
    assert [(s["kind"], s["text"]) for s in p.steps] == [(S.USER_MESSAGE, "Fix the flaky test"), (S.ASSISTANT_MESSAGE, "Fixed.")]
    assert p.steps[0]["timestamp"] == S.parse_ts(1762076100000)  # falls back to the conversation's start


def test_subagent_conversation_points_at_its_parent(store: Store):
    store.composer("parent")
    store.composer("child", [user_bubble("b1", "Search the repo for retry helpers"), ai_bubble("b2", text="Found two.")], subagentInfo={"parentComposerId": "parent", "subagentType": "explore"})
    by_id = sessions()
    assert by_id["child"].meta["parent_session_id"] == "parent"
    assert by_id["child"].steps[0]["prompt_source"] == "subagent"
    assert by_id["parent"].meta["parent_session_id"] is None


# ----------------------------------------------------------------------------- robustness


def test_null_and_broken_rows_are_skipped(store: Store):
    store.composer("good")
    store.composer("empty", [])
    store.composer("gaps", [user_bubble("b1", "hi"), ai_bubble("b2", text="ok")])
    store.kv("bubbleId:gaps:b2", None)  # a bubble whose row was nulled out
    store.kv(None, json.dumps({"composerId": "ghost"}))
    store.kv("composerData:nullvalue", None)
    store.kv("composerData:notjson", "{oops")
    store.kv("composerData:notdict", "[1, 2]")
    ad = Cursor()
    keys = sorted(s.key for s in ad.discover())
    assert keys == ["cursor:empty", "cursor:gaps", "cursor:good", "cursor:notdict"]
    by_id = sessions(ad)
    assert sorted(by_id) == ["gaps", "good"]
    assert [s["kind"] for s in by_id["gaps"].steps] == [S.USER_MESSAGE]
    for missing in ("nullvalue", "notjson", "nope"):
        assert ad.parse(Path(f"{store.db}#{missing}")) == []


def test_works_without_the_newer_tables(tmp_path: Path, monkeypatch):
    # older Cursor: no composerHeaders table, no workspaceStorage folder
    user_dir = tmp_path / "User"
    (user_dir / "globalStorage").mkdir(parents=True)
    db = user_dir / "globalStorage" / "state.vscdb"
    with closing(sqlite3.connect(db)) as c:
        c.execute("CREATE TABLE cursorDiskKV (key TEXT, value BLOB)")
        conversation = [user_bubble("b1", "hi"), ai_bubble("b2", text="hello")]
        c.execute("INSERT INTO cursorDiskKV VALUES (?, ?)", ("composerData:c1", json.dumps({"composerId": "c1", "conversation": conversation})))
        c.commit()
    monkeypatch.setenv("CURSOR_USER_DIR", str(user_dir))
    p = sessions()["c1"]
    assert len(p.steps) == 2 and p.meta["cwd"] is None


def test_databases_are_opened_read_only_and_closed(store: Store, monkeypatch):
    store.composer("c1")
    store.workspace("ws1", folder="file:///work/demo/widget", composers=["c1"])
    opened: list[sqlite3.Connection] = []

    def tracking(db: Path) -> sqlite3.Connection:
        con = connect_ro(db)
        opened.append(con)
        return con

    monkeypatch.setattr(cur, "connect_ro", tracking)
    before = store.db.read_bytes()
    assert cwd_of("c1")[0] == "/work/demo/widget"
    assert len(opened) >= 3  # discover, parse, workspace index
    for con in opened:
        with pytest.raises(sqlite3.ProgrammingError):  # "Cannot operate on a closed database"
            con.execute("select 1")
    assert store.db.read_bytes() == before

    with closing(connect_ro(store.db)) as con, pytest.raises(sqlite3.OperationalError):
        con.execute("CREATE TABLE scratch (a)")


def test_read_only_open_handles_odd_paths(tmp_path: Path):
    db = tmp_path / "dir with spaces & #hash?" / "state.vscdb"
    db.parent.mkdir()
    with closing(sqlite3.connect(db)) as c:
        c.execute("CREATE TABLE t (a)")
        c.commit()
    with closing(connect_ro(db)) as con:
        assert con.execute("select count(*) from t").fetchone() == (0,)
    with pytest.raises(sqlite3.Error):
        connect_ro(tmp_path / "missing.vscdb")
    assert not (tmp_path / "missing.vscdb").exists()  # never created
