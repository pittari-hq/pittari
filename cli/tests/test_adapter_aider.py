"""Aider adapter tests. The fixture is synthetic text built with the same string formatting as
aider/io.py (v0.86.2): `#### ` user lines and `> ` tool lines, each ending in two spaces."""

from __future__ import annotations

import datetime as dt
import os
import shutil
import time
from pathlib import Path

import pytest

from surrender import schema as S
from surrender.adapters import aider as aider_mod
from surrender.adapters.aider import Aider, find_history_files

FIX = Path(__file__).parent / "fixtures" / "aider"
NAME = ".aider.chat.history.md"
MULTILINE = "Add a retry to the widget client.\n\nKeep the public API the same."


def _local(y, mo, d, h, mi, s, us=0) -> dt.datetime:
    """A local wall-clock time as UTC, the way the adapter reads Aider's zone-less stamps."""
    return dt.datetime(y, mo, d, h, mi, s, us).astimezone(dt.timezone.utc)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "widget-service"
    r.mkdir()
    shutil.copy(FIX / "chat_history.md", r / NAME)
    return r


def _kinds(parsed) -> list[str]:
    return [s["kind"] for s in parsed.steps]


def test_sessions_prompts_and_metadata(repo: Path):
    first, third = Aider().parse(repo / NAME)  # the launch with no conversation is dropped

    assert first.meta["agent"] == "aider" and first.meta["cwd"] == str(repo)
    assert first.meta["source_path"] == str(repo / NAME)
    assert first.meta["started_at"] == _local(2026, 11, 2, 9, 15, 0)
    assert first.meta["agent_version"] == "0.86.2" and first.meta["model"] == "gpt-5"
    assert first.meta["session_id"].startswith("aider-") and first.meta["session_id"] != third.meta["session_id"]

    assert _kinds(first) == [
        S.SYSTEM,  # version / model / repo announcements
        S.USER_COMMAND,  # /add
        S.SYSTEM,
        S.USER_MESSAGE,
        S.ASSISTANT_MESSAGE,
        S.SYSTEM,  # tokens, applied edit, commit
        S.USER_MESSAGE,
        S.ASSISTANT_MESSAGE,
        S.SYSTEM,
    ]
    steps = first.steps
    # a prompt typed over several lines is one prompt, blank line included
    assert steps[3]["text"] == MULTILINE and steps[3]["prompt_source"] == "human" and steps[3]["role"] == "user"
    assert steps[6]["text"] == "No, don't sleep. Use the existing backoff helper."
    # a heading and a block quote inside the reply stay in the reply
    reply = steps[4]["text"]
    assert "#### Plan" in reply and "> Keep `fetch` as the entry point." in reply and ">>>>>>> REPLACE" in reply
    assert reply.startswith("I will add a retry loop.") and steps[4]["model"] == "gpt-5"
    assert steps[1]["text"] == "/add src/client.py" and steps[1]["prompt_source"] == "human"
    assert steps[0]["text"].startswith("Aider v0.86.2\nMain model: gpt-5 with diff edit format")
    assert "Commit 1a2b3c4 feat: add retry to widget client" in steps[5]["text"]
    # token report lines fill the reply they follow
    assert (steps[4]["input_tokens"], steps[4]["output_tokens"], steps[4]["cache_write_tokens"]) == (2400, 812, 1100)
    assert (steps[7]["input_tokens"], steps[7]["output_tokens"], steps[7]["cache_read_tokens"]) == (12000, 96, 9800)

    assert third.meta["started_at"] == _local(2026, 11, 3, 14, 0, 5)
    assert third.meta["model"] == "claude-sonnet-4-5"
    assert _kinds(third) == [
        S.SYSTEM,
        S.USER_MESSAGE,  # /ask <question> goes to the model
        S.ASSISTANT_MESSAGE,
        S.SYSTEM,
        S.USER_COMMAND,  # !pytest -q   (the "<blank>" input before it is dropped)
        S.SYSTEM,
        S.SYSTEM,  # auto-answered confirmation logged as input
        S.USER_COMMAND,  # /model
        S.SYSTEM,
        S.USER_MESSAGE,
        S.ASSISTANT_MESSAGE,
    ]
    assert third.steps[1]["text"] == "/ask how does backoff work?"
    assert third.steps[2]["model"] == "claude-sonnet-4-5" and third.steps[2]["input_tokens"] == 950
    assert third.steps[6]["role"] == "system" and third.steps[6]["prompt_source"] is None
    assert third.steps[-1]["model"] == "gpt-5"  # after /model
    assert not any("<blank>" in (s["text"] or "") for s in third.steps)

    for p in (first, third):
        S.assign_sequence(p.steps)
        turns = S.build_turns(p.meta["session_id"], "aider", p.steps)
        row = S.finalize_session(p.meta, p.steps, turns)
        assert row["num_human_prompts"] == 2 and row["num_turns"] == 2
    assert turns[1]["user_prompt"] == "Rename the helper to retry_with_backoff"


def test_timestamps_without_and_with_input_history(repo: Path):
    first, third = Aider().parse(repo / NAME)
    # only the session header carries a time
    assert {s["timestamp"] for s in first.steps} == {_local(2026, 11, 2, 9, 15, 0)}

    shutil.copy(FIX / "input_history.txt", repo / ".aider.input.history")
    first, third = Aider().parse(repo / NAME)
    ts = [s["timestamp"] for s in first.steps]
    assert ts[0] == _local(2026, 11, 2, 9, 15, 0)
    assert ts[1] == ts[2] == _local(2026, 11, 2, 9, 15, 20, 123456)
    # the identical prompt typed the day before is outside this session's window
    assert ts[3] == ts[4] == ts[5] == _local(2026, 11, 2, 9, 16, 0, 500000)
    assert ts[6] == ts[7] == _local(2026, 11, 2, 9, 20, 30, 250000)
    assert third.steps[1]["timestamp"] == _local(2026, 11, 3, 14, 1, 0)
    assert third.steps[4]["timestamp"] == _local(2026, 11, 3, 14, 1, 0)  # not in the input history: keeps the last known time
    assert third.steps[-1]["timestamp"] == _local(2026, 11, 3, 14, 5, 0)
    assert all(a <= b for a, b in zip(ts, ts[1:]))


def test_session_ids_are_stable_and_unique(repo: Path):
    path = repo / NAME
    before = [p.meta["session_id"] for p in Aider().parse(path)]
    assert before == [p.meta["session_id"] for p in Aider().parse(path)]

    text = path.read_text()
    # a new session is appended, and the oldest one is trimmed away
    appended = text + "\n# aider chat started at 2026-11-04 08:00:00\n\n\n#### One more thing  \n\nSure.\n\n"
    path.write_text(appended)
    after = [p.meta["session_id"] for p in Aider().parse(path)]
    assert after[:2] == before and len(after) == 3 and len(set(after)) == 3
    trimmed = appended[appended.index("# aider chat started at 2026-11-02 10:30:00") :]
    path.write_text("\n" + trimmed)
    assert [p.meta["session_id"] for p in Aider().parse(path)] == after[1:]

    # two launches in the same second still get different ids
    twice = "\n# aider chat started at 2026-11-05 08:00:00\n\n\n#### a  \n\nA.\n\n" * 2
    path.write_text(twice)
    ids = [p.meta["session_id"] for p in Aider().parse(path)]
    assert len(ids) == 2 and len(set(ids)) == 2

    # the same header in another repository is a different session
    other = repo.parent / "other"
    other.mkdir()
    (other / NAME).write_text(twice)
    assert not set(ids) & {p.meta["session_id"] for p in Aider().parse(other / NAME)}


def test_file_without_trailing_spaces_still_parses(repo: Path):
    # e.g. saved by an editor that strips trailing whitespace
    path = repo / NAME
    path.write_text("\n".join(line.rstrip() for line in path.read_text().split("\n")))
    first, third = Aider().parse(path)
    prompts = [s["text"] for s in first.steps if s["kind"] == S.USER_MESSAGE]
    assert prompts[0] == MULTILINE and "No, don't sleep. Use the existing backoff helper." in prompts
    assert first.meta["model"] == "gpt-5"


def test_odd_files_do_not_crash(tmp_path: Path):
    ad = Aider()
    empty = tmp_path / "empty.md"
    empty.write_text("")
    assert ad.parse(empty) == []
    assert ad.parse(tmp_path / "missing.md") == []
    binary = tmp_path / "binary.md"
    binary.write_bytes(b"\xff\xfe\x00\n# aider chat started at not-a-date\n\n#### hi  \n\nhello\n")
    (parsed,) = ad.parse(binary)
    assert parsed.meta["started_at"] is None and _kinds(parsed) == [S.USER_MESSAGE, S.ASSISTANT_MESSAGE]
    headerless = tmp_path / "headerless.md"
    headerless.write_text("#### hi  \n\nhello\n\n# aider chat started at 2026-11-05 08:00:00\n\n#### again  \n\nok\n")
    assert len(ad.parse(headerless)) == 2
    (tmp_path / ".aider.input.history").write_text("garbage\n# not a date\n+x\n+\n# 2026-11-05 08:00:01\n")
    assert len(ad.parse(headerless)) == 2


# ---- discovery ---------------------------------------------------------------


def _history(d: Path) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIX / "chat_history.md", d / NAME)
    return d / NAME


def test_search_finds_repos_and_skips_noise(tmp_path: Path, monkeypatch):
    root = tmp_path / "home"
    a = _history(root / "code" / "alpha")
    (root / "code" / "alpha" / ".git").mkdir()
    b = _history(root / "Documents" / "work" / "client" / "beta")
    c = _history(root / "notes")  # not a repository: Aider wrote into the working directory
    top = _history(root)
    # never found: inside a repository, dependency / hidden / system folders, too deep
    _history(root / "code" / "alpha" / "packages" / "inner")
    _history(root / "code" / "node_modules" / "pkg")
    _history(root / ".cache" / "thing")
    _history(root / "Library" / "App")
    _history(root / "1" / "2" / "3" / "4" / "5" / "6" / "7")
    os.symlink(root, root / "code" / "loop")

    monkeypatch.delenv("AIDER_CHAT_HISTORY_FILE", raising=False)
    monkeypatch.setenv("AIDER_SEARCH_DIRS", str(root))
    srcs = list(Aider().discover())
    assert sorted(s.path for s in srcs) == sorted([a, b, c, top])
    assert len({s.key for s in srcs}) == 4 and all(s.fingerprint for s in srcs)

    monkeypatch.setenv("AIDER_SEARCH_DEPTH", "1")
    assert sorted(s.path for s in Aider().discover()) == sorted([c, top])


def test_default_roots_are_home_and_current_directory(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    in_home = _history(home / "projects" / "gamma")
    outside = _history(tmp_path / "srv" / "delta")
    (tmp_path / "srv" / "delta" / ".git").mkdir()
    sub = tmp_path / "srv" / "delta" / "src" / "deep"
    sub.mkdir(parents=True)
    elsewhere = _history(tmp_path / "opt" / "epsilon")

    monkeypatch.delenv("AIDER_SEARCH_DIRS", raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("AIDER_CHAT_HISTORY_FILE", str(elsewhere))  # Aider's own override
    monkeypatch.chdir(sub)  # inside a repository outside the home directory
    srcs = list(Aider().discover())
    assert sorted(s.path.resolve() for s in srcs) == sorted(p.resolve() for p in [in_home, outside, elsewhere])

    monkeypatch.chdir(tmp_path)  # an ancestor of home: do not walk everything above it
    monkeypatch.delenv("AIDER_CHAT_HISTORY_FILE")
    assert aider_mod.aider_search_roots() == [home]
    assert [s.path for s in Aider().discover()] == [in_home]


def test_search_stops_at_the_time_limit(tmp_path: Path, monkeypatch, caplog):
    for i in range(30):
        _history(tmp_path / f"d{i}" / "repo")
    assert list(find_history_files([tmp_path], 6, time.monotonic() - 1)) == []
    assert "Some Aider chats may be missing" in caplog.text
    assert len(list(find_history_files([tmp_path], 6, time.monotonic() + 30))) == 30

    monkeypatch.setenv("AIDER_SEARCH_DIRS", str(tmp_path))
    monkeypatch.setenv("AIDER_SEARCH_SECONDS", "0")
    monkeypatch.delenv("AIDER_CHAT_HISTORY_FILE", raising=False)
    time.sleep(0.01)
    assert list(Aider().discover()) == []


def test_running_out_of_time_is_silent_without_any_sign_of_aider(tmp_path: Path, monkeypatch, caplog):
    home = tmp_path / "home"
    (home / "projects").mkdir(parents=True)
    for name in ("AIDER_SEARCH_DIRS", "AIDER_CHAT_HISTORY_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("AIDER_SEARCH_SECONDS", "-1")
    monkeypatch.chdir(home)
    installed: list[str] = []
    monkeypatch.setattr(aider_mod.shutil, "which", lambda name: installed[0] if installed else None)

    def warned() -> bool:
        caplog.clear()
        list(Aider().discover())
        return "Some Aider chats may be missing" in caplog.text

    assert not warned()

    (home / ".aider").mkdir()  # its data folder
    assert warned()
    (home / ".aider").rmdir()
    assert not warned()

    installed.append("/usr/local/bin/aider")  # the command
    assert warned()
    installed.clear()

    _history(home / "projects")  # a chat in the repository the command was started in
    monkeypatch.chdir(home / "projects")
    assert warned()


def test_existing_env_contract_root_holds_the_file(tmp_path: Path, monkeypatch):
    path = _history(tmp_path / "repo")
    monkeypatch.setenv("AIDER_SEARCH_DIRS", os.pathsep.join([str(tmp_path / "repo"), str(tmp_path / "missing")]))
    (src,) = list(Aider().discover())
    assert src.path == path and len(Aider().parse(src.path)) == 2
