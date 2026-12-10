"""Gemini CLI adapter tests. Fixtures are synthetic content in the record structure written by
gemini-cli v0.73.0 (chatRecordingService.ts) and by the older single-document .json versions."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from surrender import schema as S
from surrender.adapters import gemini_cli
from surrender.adapters.gemini_cli import GeminiCli

FIX = Path(__file__).parent / "fixtures" / "gemini_cli"
ROOT = "/work/demo/widget-service"
ROOT_HASH = hashlib.sha256(ROOT.encode()).hexdigest()
MAIN = "session-2026-11-02T09-15-a1b2c3d4.jsonl"
LEGACY = "session-2025-09-01T10-00-0f0e0d0c.json"
SUB = "codebase_investigator-7x9k2_0.jsonl"
MAIN_SID = "a1b2c3d4-1111-4222-8333-444455556666"


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    """An isolated ~ with an empty .gemini directory."""
    monkeypatch.delenv("GEMINI_HOME", raising=False)
    monkeypatch.setenv("GEMINI_CLI_HOME", str(tmp_path))
    gemini_cli._INDEX_CACHE.clear()
    (tmp_path / ".gemini" / "tmp").mkdir(parents=True)
    return tmp_path


def _put(home: Path, project: str, fixture: str, sub: str = "", name: str | None = None) -> Path:
    chats = home / ".gemini" / "tmp" / project / "chats"
    if sub:
        chats = chats / sub
    chats.mkdir(parents=True, exist_ok=True)
    dest = chats / (name or fixture)
    shutil.copy(FIX / fixture, dest)
    return dest


def _kinds(parsed) -> list[str]:
    return [s["kind"] for s in parsed.steps]


def test_fixture_hash_matches_root():
    first = json.loads((FIX / MAIN).read_text().split("\n")[0])
    assert first["projectHash"] == ROOT_HASH


def test_current_jsonl_session(home: Path):
    p = _put(home, "widget-service", MAIN)
    (p.parent.parent / ".project_root").write_text(ROOT)

    srcs = list(GeminiCli().discover())
    assert [s.path for s in srcs] == [p]
    (parsed,) = GeminiCli().parse(p)
    meta, steps = parsed.meta, parsed.steps

    assert meta["agent"] == "gemini-cli"
    assert meta["session_id"] == MAIN_SID
    assert meta["cwd"] == ROOT
    assert meta["title"] == "Add retry to widget client"
    assert meta["started_at"] == S.parse_ts("2026-11-02T09:15:00.000Z")
    assert meta["parent_session_id"] is None
    assert json.loads(meta["extra"])["cwd_source"] == "project_root_marker"

    assert _kinds(parsed) == [
        S.SYSTEM,  # <session_context>
        S.USER_MESSAGE,
        S.REASONING,
        S.ASSISTANT_MESSAGE,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,
        S.TOOL_RESULT,
        S.TOOL_CALL,  # still executing: no result
        S.SYSTEM,  # info
        S.USER_COMMAND,
        S.USER_MESSAGE,
        S.ASSISTANT_MESSAGE,
    ]
    texts = [s["text"] for s in steps if s["text"]]
    assert not any("rewound" in t for t in texts)  # $rewindTo removed that turn

    # only real prompts are human user messages; tool responses recorded as user records are not
    prompts = [s for s in steps if s["kind"] == S.USER_MESSAGE]
    assert [s["text"] for s in prompts] == [
        "Add a retry to the widget client",
        "No, don't sleep. Use the existing backoff helper.",
    ]
    assert all(s["prompt_source"] == "human" and s["role"] == "user" for s in prompts)

    reasoning = steps[2]
    assert reasoning["text"] == "**Plan** Read the client module."
    assert reasoning["timestamp"] == S.parse_ts("2026-11-02T09:15:06.000Z")
    # token counts sit on the first step of the model message only
    assert (reasoning["input_tokens"], reasoning["output_tokens"]) == (1200, 80)
    assert (reasoning["cache_read_tokens"], reasoning["reasoning_tokens"]) == (300, 40)
    assert steps[3]["input_tokens"] is None and steps[3]["model"] == "gemini-3-pro"

    call, result = steps[4], steps[5]
    assert call["tool_name"] == "read_file" and call["tool_call_id"] == "call-read-1"
    assert json.loads(call["tool_input"]) == {"file_path": "src/client.py"}
    assert result["tool_call_id"] == "call-read-1" and result["is_error"] is False
    assert result["tool_output"] == "def fetch():\n    return 1\n"
    # the duplicate result in the synthetic user record is not emitted twice
    assert sum(1 for s in steps if s["kind"] == S.TOOL_RESULT and s["tool_call_id"] == "call-read-1") == 1

    failed = steps[7]
    assert failed["tool_call_id"] == "call-sh-1" and failed["is_error"] is True
    assert failed["tool_output"] == "1 failed"
    assert json.loads(steps[6]["tool_input"])["command"] == "pytest -q"
    assert steps[8]["tool_call_id"] == "call-sh-2"

    assert steps[-1]["text"] == "Done. The client now retries with backoff."  # $patch applied
    assert steps[-1]["model"] == "gemini-3-flash"
    assert all(s["timestamp"] is not None for s in steps)

    S.assign_sequence(steps)
    row = S.finalize_session(meta, steps, S.build_turns(meta["session_id"], "gemini-cli", steps))
    assert row["num_human_prompts"] == 2 and row["num_tool_calls"] == 3 and row["num_tool_errors"] == 1
    assert row["model"] == "gemini-3-pro" and row["input_tokens"] == 2700


def test_cwd_from_projects_registry(home: Path):
    p = _put(home, "widget-service", MAIN)
    (home / ".gemini" / "projects.json").write_text(json.dumps({"projects": {ROOT: "widget-service", "/other": "other"}}))
    (parsed,) = GeminiCli().parse(p)
    assert parsed.meta["cwd"] == ROOT
    assert json.loads(parsed.meta["extra"])["cwd_source"] == "projects_registry"


def test_legacy_json_in_hash_dir_recovers_cwd_from_session_paths(home: Path):
    p = _put(home, ROOT_HASH, LEGACY)
    (parsed,) = GeminiCli().parse(p)
    meta, steps = parsed.meta, parsed.steps
    assert meta["session_id"] == "0f0e0d0c-aaaa-4bbb-8ccc-ddddeeeeffff"
    # no registry and no marker: the tool call path's ancestor hashes to projectHash
    assert meta["cwd"] == ROOT
    assert json.loads(meta["extra"])["cwd_source"] == "project_hash_session_paths"
    assert _kinds(parsed) == [S.USER_MESSAGE, S.REASONING, S.ASSISTANT_MESSAGE, S.TOOL_CALL, S.TOOL_RESULT]
    assert steps[0]["text"] == "List the source files" and steps[0]["prompt_source"] == "human"
    assert steps[1]["text"] == "Listing the directory."
    assert steps[4]["tool_output"] == "app.py\nclient.py" and steps[4]["tool_call_id"] == "list-1"
    assert steps[3]["model"] == "gemini-2.5-pro"


def test_hash_dir_cwd_from_registry_and_unknown_hash(home: Path):
    p = _put(home, ROOT_HASH, MAIN)  # this session has no absolute paths in it
    assert GeminiCli().parse(p)[0].meta["cwd"] is None
    assert json.loads(GeminiCli().parse(p)[0].meta["extra"])["project_hash"] == ROOT_HASH

    (home / ".gemini" / "trustedFolders.json").write_text(json.dumps({ROOT: "TRUST_FOLDER"}))
    os.utime(home / ".gemini" / "tmp")  # registry inputs changed
    gemini_cli._INDEX_CACHE.clear()
    assert GeminiCli().parse(p)[0].meta["cwd"] == ROOT


def test_each_session_found_once(home: Path):
    # the CLI copies the old hash directory to the slug directory and leaves the original
    old = _put(home, ROOT_HASH, LEGACY)
    new = _put(home, "widget-service", LEGACY)
    (new.parent.parent / ".project_root").write_text(ROOT)
    os.utime(old, (1_700_000_000, 1_700_000_000))
    os.utime(new, (1_700_000_000, 1_700_000_000))
    # resuming a .json session rewrites it as .jsonl beside the original
    main_json = _put(home, "widget-service", MAIN, name=MAIN[:-1])
    main_jsonl = _put(home, "widget-service", MAIN)
    os.utime(main_json, (1_700_000_000, 1_700_000_000))
    os.utime(main_jsonl, (1_700_000_500, 1_700_000_500))

    srcs = list(GeminiCli().discover())
    assert sorted(s.path for s in srcs) == sorted([new, main_jsonl])
    assert len({s.key for s in srcs}) == 2 and all(s.fingerprint for s in srcs)
    ids = [p.meta["session_id"] for s in srcs for p in GeminiCli().parse(s.path)]
    assert len(ids) == len(set(ids)) == 2
    # the session read from the slug directory still links to the project
    assert {p.meta["cwd"] for s in srcs for p in GeminiCli().parse(s.path)} == {ROOT}


def test_subagent_session(home: Path):
    _put(home, "widget-service", MAIN)
    sub = _put(home, "widget-service", SUB, sub=MAIN_SID)
    (sub.parent.parent.parent / ".project_root").write_text(ROOT)

    srcs = list(GeminiCli().discover())
    assert sub in [s.path for s in srcs] and len(srcs) == 2
    (parsed,) = GeminiCli().parse(sub)
    assert parsed.meta["session_id"] == "codebase_investigator-7x9k2#0"
    assert parsed.meta["parent_session_id"] == MAIN_SID
    assert parsed.meta["cwd"] == ROOT
    assert _kinds(parsed) == [S.USER_MESSAGE, S.REASONING, S.TOOL_CALL, S.TOOL_RESULT, S.ASSISTANT_MESSAGE]
    assert parsed.steps[0]["prompt_source"] == "subagent"  # written by the parent agent, not a person
    assert parsed.steps[1]["text"] == "Checking config."
    assert parsed.steps[2]["tool_call_id"] == parsed.steps[3]["tool_call_id"] == "sub-call-1"
    assert parsed.steps[3]["tool_output"] == "config.py:3: retry = 2"


def test_odd_files_do_not_crash(home: Path):
    chats = home / ".gemini" / "tmp" / "odd" / "chats"
    chats.mkdir(parents=True)
    (chats / "session-empty.jsonl").write_text("")
    (chats / "session-garbage.jsonl").write_text("not json\n{broken\n[1, 2]\n42\n")
    (chats / "session-meta-only.jsonl").write_text(json.dumps({"sessionId": "s", "projectHash": "x"}) + "\n")
    (chats / "session-weird.json").write_text(
        json.dumps(
            {
                "sessionId": "weird",
                "messages": [
                    None,
                    "text",
                    {"id": "a", "type": "user", "content": None},
                    {"id": "b", "type": "gemini", "content": [{"inlineData": {"mimeType": "image/png", "data": "AAAA"}}], "toolCalls": [None, {"name": "x"}], "thoughts": [None, "bare"]},
                    {"id": "c", "type": "mystery", "content": "??"},
                    {"type": "user", "content": {"text": "no id"}, "timestamp": "not a date"},
                ],
            }
        )
    )
    ad = GeminiCli()
    srcs = list(ad.discover())
    assert len(srcs) == 4
    parsed = [p for s in srcs for p in ad.parse(s.path)]
    assert [p.meta["session_id"] for p in parsed] == ["weird"]
    assert S.USER_MESSAGE in _kinds(parsed[0]) and S.TOOL_CALL in _kinds(parsed[0])
    assert ad.parse(chats / "does-not-exist.jsonl") == []


def test_gemini_home_override_and_missing_dir(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("GEMINI_CLI_HOME", str(tmp_path / "nowhere"))
    monkeypatch.setenv("GEMINI_HOME", str(tmp_path / "custom"))
    assert list(GeminiCli().discover()) == []
    chats = tmp_path / "custom" / "tmp" / "p" / "chats"
    chats.mkdir(parents=True)
    shutil.copy(FIX / MAIN, chats / MAIN)
    assert [s.path for s in GeminiCli().discover()] == [chats / MAIN]
