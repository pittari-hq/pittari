"""Cursor CLI adapter tests. Fixtures are synthetic stores in the publicly described layout:
``chats/<md5>/<id>/store.db`` (meta row ``0`` as hex JSON, sha256-addressed JSON message blobs,
protobuf root nodes listing them), plus ``meta.json``."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from pittari import schema as S
from pittari.adapters.cursor_cli import CursorCli

CWD = "/work/demo/widget-service"
SID = "0c9a7e52-6d1b-4f3a-9e8c-2b4d6f8a1c3e"
IDE_SID = "7f00aa11-2b3c-4d5e-8f90-a1b2c3d4e5f6"
T_MS = 1762076100000


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("CURSOR_CLI_DATA_DIR", str(tmp_path / "cursor-home"))
    monkeypatch.setenv("CURSOR_USER_DIR", str(tmp_path / "ide" / "User"))
    return tmp_path / "cursor-home"


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _field(num: int, value: int | bytes) -> bytes:
    if isinstance(value, int):
        return _varint(num << 3) + _varint(value)
    return _varint(num << 3 | 2) + _varint(len(value)) + value


def _store(folder: Path, messages_by_root: list[list[dict]], meta: dict, workspace: str | None = None) -> Path:
    folder.mkdir(parents=True)
    db = folder / "store.db"
    with closing(sqlite3.connect(db)) as c:
        c.execute("create table blobs (id text primary key, data blob)")
        c.execute("create table meta (key text primary key, value text)")
        c.execute("insert into meta values ('0', ?)", (json.dumps(meta).encode().hex(),))
        stored: set[str] = set()
        for n, msgs in enumerate(messages_by_root):
            ids = []
            for m in msgs:
                data = json.dumps(m).encode()
                bid = hashlib.sha256(data).hexdigest()
                ids.append(bid)
                if bid not in stored:
                    stored.add(bid)
                    c.execute("insert into blobs values (?, ?)", (bid, data))
            # A state node that is not a root (no field 26), then the root itself.
            other = _field(1, bytes.fromhex(ids[0])) + _field(4, b"state")
            c.execute("insert into blobs values (?, ?)", (hashlib.sha256(other + bytes([n])).hexdigest(), other))
            root = b"".join(_field(1, bytes.fromhex(i)) for i in ids)
            if workspace:
                root += _field(9, workspace.encode())
            root += _field(26, T_MS + n * 60_000)
            c.execute("insert into blobs values (?, ?)", (hashlib.sha256(root).hexdigest(), root))
        c.commit()
    return db


def _prompt(text: str, minute: int) -> dict:
    stamp = f"<timestamp>Sunday, Nov 2, 2025, 4:{minute:02d} AM (UTC-5)</timestamp>"
    return {"role": "user", "content": [{"type": "text", "text": f"{stamp}\n<user_query>{text}</user_query>"}], "providerOptions": {"cursor": {"requestId": "r1"}}}


SYSTEM = {"role": "system", "content": "You are an agent.", "providerOptions": {}}
CONTEXT = {"role": "user", "content": "<user_info>OS: darwin</user_info>", "providerOptions": {}}
P1 = _prompt("Add a retry to the widget client", 15)
A1 = {
    "role": "assistant",
    "id": "msg_1",
    "content": [
        {"type": "reasoning", "text": "Read the client first.", "signature": "c2ln", "providerOptions": {"cursor": {"modelName": "claude-4.5-sonnet-thinking"}}},
        {"type": "text", "text": "Reading the client."},
        {"type": "tool-call", "toolCallId": "toolu_01", "toolName": "Read", "args": {"path": "src/client.go"}},
    ],
}
R1 = {
    "role": "tool",
    "id": "toolu_01",
    "content": [{"type": "tool-result", "toolCallId": "toolu_01", "toolName": "Read", "result": "package client"}],
    "providerOptions": {"cursor": {"highLevelToolCallResult": {"isError": False, "output": {"success": {"path": "src/client.go", "beforeFullFileContent": "x"}}}}},
}
A2 = {"role": "assistant", "content": [{"type": "tool-call", "toolCallId": "toolu_02", "toolName": "Shell", "args": {"command": "go test ./..."}}]}
R2 = {
    "role": "tool",
    "content": [{"type": "tool-result", "toolCallId": "toolu_02", "toolName": "Shell", "result": "User skipped this"}],
    "providerOptions": {"cursor": {"highLevelToolCallResult": {"isError": True, "output": {"rejected": {"command": "go test ./...", "reason": ""}}}}},
}
P2 = _prompt("/review", 20)
A3 = {"role": "assistant", "content": [{"type": "text", "text": "Looks good."}]}


def test_discover_and_parse(home: Path, tmp_path: Path):
    folder = home / "chats" / hashlib.md5(CWD.encode()).hexdigest() / SID
    # The second root drops the first exchange (summarized away); both roots are merged.
    db = _store(
        folder,
        [[SYSTEM, CONTEXT, P1, A1, R1], [SYSTEM, CONTEXT, A2, R2, P2, A3]],
        {"agentId": SID, "createdAt": T_MS, "lastUsedModel": "default", "name": "Widget retry", "mode": "default", "blobEncryptionKey": "00" * 32},
        workspace="file:///work/demo/other",
    )
    (folder / "meta.json").write_text(json.dumps({"createdAtMs": T_MS, "updatedAtMs": T_MS + 9, "cwd": CWD, "hasConversation": True, "schemaVersion": 1, "title": "Widget client retry"}))
    (folder / "prompt_history.json").write_text(json.dumps(["Add a retry to the widget client", "/review"]))
    # An IDE chat's store is read by the cursor adapter, not this one.
    _store(home / "chats" / "abc" / IDE_SID, [[_prompt("ide chat", 1)]], {"agentId": IDE_SID})
    ide = tmp_path / "ide" / "User" / "globalStorage"
    ide.mkdir(parents=True)
    with closing(sqlite3.connect(ide / "state.vscdb")) as c:
        c.execute("create table cursorDiskKV (key text unique on conflict replace, value blob)")
        c.execute("insert into cursorDiskKV values (?, ?)", (f"composerData:{IDE_SID}", "{}"))
        c.commit()
    # Not a database.
    bad = home / "chats" / "abc" / "broken"
    bad.mkdir(parents=True)
    (bad / "store.db").write_bytes(b"garbage")

    adapter = CursorCli()
    sources = {s.key: s for s in adapter.discover()}
    assert set(sources) == {f"cursor-cli:{SID}", "cursor-cli:broken"}
    assert adapter.parse(sources["cursor-cli:broken"].path) == []

    [p] = adapter.parse(db)
    meta, steps = p.meta, p.steps
    assert meta["agent"] == "cursor-cli" and meta["session_id"] == SID
    assert meta["cwd"] == CWD and meta["title"] == "Widget client retry"
    assert meta["started_at"] == S.parse_ts(T_MS) and meta["model"] == "claude-4.5-sonnet-thinking"
    assert json.loads(meta["extra"]) == {"mode": "default", "last_used_model": "default"}
    assert [s["kind"] for s in steps] == [
        S.SYSTEM,  # context prompt
        S.USER_MESSAGE,
        S.REASONING,
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.USER_COMMAND,
        S.ASSISTANT_MESSAGE,
    ]
    assert steps[1]["text"] == "Add a retry to the widget client" and steps[1]["prompt_source"] == "human"
    assert steps[1]["timestamp"] == S.parse_ts("2025-11-02T09:15:00Z")
    assert steps[2]["model"] == "claude-4.5-sonnet-thinking" and "c2ln" not in steps[2]["raw"]
    assert steps[4]["timestamp"] == S.parse_ts(T_MS)  # from the first root that lists it
    assert json.loads(steps[4]["tool_input"]) == {"path": "src/client.go"}
    assert steps[5]["tool_call_id"] == "toolu_01" and steps[5]["tool_output"] == "package client" and steps[5]["is_error"] is False
    assert "beforeFullFileContent" not in steps[5]["raw"]
    assert steps[6]["timestamp"] == S.parse_ts(T_MS + 60_000)
    assert steps[7]["is_error"] is True and steps[7]["tool_name"] == "Shell"
    assert steps[8]["text"] == "/review"


def test_no_root_and_no_meta_json(home: Path):
    folder = home / "chats" / "h" / "s2"
    folder.mkdir(parents=True)
    db = folder / "store.db"
    with closing(sqlite3.connect(db)) as c:
        c.execute("create table blobs (id text primary key, data blob)")
        c.execute("create table meta (key text primary key, value text)")
        c.execute("insert into meta values ('0', ?)", (json.dumps({"agentId": "s2", "lastUsedModel": "gpt-5", "name": "Old"}),))
        for m in (P1, A3):
            data = json.dumps(m).encode()
            c.execute("insert into blobs values (?, ?)", (hashlib.sha256(data).hexdigest(), data))
        c.commit()
    [p] = CursorCli().parse(db)
    assert p.meta["cwd"] is None and p.meta["title"] == "Old" and p.meta["model"] == "gpt-5"
    assert [s["kind"] for s in p.steps] == [S.USER_MESSAGE, S.ASSISTANT_MESSAGE]


def test_missing_root(home: Path):
    assert list(CursorCli().discover()) == []
