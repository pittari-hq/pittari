"""`pittari upload`: each task definition goes with its sessions, its code and its pull requests."""

from __future__ import annotations

import io
import json
import os
import subprocess
import tarfile
from pathlib import Path

import pytest
import zstandard as zstd
from conftest import write_sessions
from fake_api import FakeApi

from pittari import cli, client, config, gitdata, picker, pulls

# Made up, and built from pieces so no scanner mistakes this file for a leak.
FAKE_KEY = "sk" + "_live_" + "Q9w8E7r6T5y4U3i2O1p0A9s8"
BODY = "\n".join(f"line {i}" for i in range(60))

BEFORE = "2026-10-01T09:00:00Z"  # before the session
DURING = ("2026-10-01T10:00:02Z", "2026-10-01T10:00:04Z")
AFTER = "2026-10-03T12:00:00Z"  # long after it


def git(root: Path, *args: str, when: str | None = None) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "Dev", "GIT_AUTHOR_EMAIL": "dev@example.test", "GIT_COMMITTER_NAME": "Dev", "GIT_COMMITTER_EMAIL": "dev@example.test"}
    if when:
        env |= {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
    r = subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True, env=env)
    return r.stdout.strip()


def commit(root: Path, when: str, files: dict[str, str], message: str = "work") -> str:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    git(root, "add", "-A", when=when)
    git(root, "commit", "-q", "-m", message, when=when)
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> dict:
    """A checkout with a commit before the session and two made during it."""
    root = tmp_path / "work" / "widget"
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "remote", "add", "origin", "git@github.com:Example-Dev/Widget.git")
    base = commit(root, BEFORE, {"src/fetch.py": "def fetch():\n    pass\n"}, "start")
    one = commit(root, DURING[0], {"src/fetch.py": BODY}, "add retry")
    two = commit(root, DURING[1], {"tests/test_fetch.py": "def test_fetch():\n    assert True\n"}, "test retry")
    return {"root": root, "base": base, "commits": [one, two]}


def session_steps(root: Path) -> list[dict]:
    return [
        {"role": "user", "kind": "user_message", "text": "Add a retry to the fetch helper", "prompt_source": "human"},
        {"role": "assistant", "kind": "tool_call", "tool_name": "Write", "tool_call_id": "c1", "tool_input": {"file_path": str(root / "src/fetch.py"), "content": BODY}},
        {"role": "tool", "kind": "tool_result", "tool_call_id": "c1", "tool_output": "ok"},
        {"role": "assistant", "kind": "tool_call", "tool_name": "Bash", "tool_call_id": "c2", "tool_input": {"command": "git commit -am 'add retry'"}},
        {"role": "tool", "kind": "tool_result", "tool_call_id": "c2", "tool_output": "ok"},
        {"role": "assistant", "kind": "assistant_message", "text": "Done. Added a retry with backoff."},
    ]


@pytest.fixture
def saved(tmp_path: Path, repo: dict) -> Path:
    """A session in the repo, a subagent it started, one elsewhere, and a task definition saved for the first."""
    path = write_sessions(
        tmp_path / "sessions.jsonl",
        [
            {"id": "one", "cwd": str(repo["root"]), "steps": session_steps(repo["root"])},
            {"id": "helper", "cwd": str(repo["root"]), "parent_session_id": "one", "steps": session_steps(repo["root"])[:3]},
            {"id": "other", "steps": [{"role": "user", "kind": "user_message", "text": "What is a monad", "prompt_source": "human"}]},
        ],
    )
    assert run("quote", "--review", "none", "--no-upload", "--json", *source(path)) == 0
    return path


def run(*argv: str) -> int:
    return cli.main(list(argv))


def source(path: Path) -> list[str]:
    return ["--tool", "generic", "--import-format", "generic", "--import-file", str(path)]


def unpack(data: bytes) -> dict[str, bytes]:
    with zstd.ZstdDecompressor().stream_reader(io.BytesIO(data)) as z, tarfile.open(fileobj=z, mode="r|") as tar:
        return {m.name: tar.extractfile(m).read() for m in tar if m.isfile()}


def upload(api: FakeApi, path: Path, *more: str) -> int:
    return run("upload", "--yes", "--json", "--api-url", api.url, *more, *source(path))


def test_a_task_goes_with_its_sessions_history_and_starting_commit(saved: Path, repo: dict, tmp_path: Path, capsys):
    capsys.readouterr()
    with FakeApi(part_size=4096) as api:
        assert upload(api, saved) == 0
        files, manifest = unpack(api.completed), api.manifest
    [task] = manifest["tasks"]
    assert task["sessionMatches"] is True and task["subagentSessionCount"] == 1
    assert task["baseCommit"] == repo["base"]
    assert task["endCommit"] == repo["commits"][-1]
    assert task["commitCount"] == 2
    assert manifest["sessionCount"] == 2  # the session and its subagent, not the unrelated one
    assert json.loads(files[f"task-definitions/{task['id']}.json"])["id"] == task["id"]
    assert task["pullRequestCount"] is None and manifest["pullRequestsChecked"] is False

    # The history is a git bundle a buyer can clone, with a ref at the task's last commit.
    [code] = manifest["code"]
    bundle = tmp_path / "history.bundle"
    bundle.write_bytes(files[code["history"]])
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(bundle), str(clone)], check=True, capture_output=True)
    assert git(clone, "rev-parse", "HEAD") == repo["commits"][-1]  # the clone checks out where the task ended
    refs = git(clone, "ls-remote", str(bundle))
    assert f"{repo['commits'][-1]}\trefs/tasks/{task['id']}" in refs
    assert manifest["files"][code["history"]]["sizeBytes"] == len(files[code["history"]])
    out = json.loads(capsys.readouterr().out)
    assert out["taskCount"] == 1


def test_commits_after_the_session_are_left_out_and_so_are_other_branches(saved: Path, repo: dict, tmp_path: Path):
    root = repo["root"]
    git(root, "checkout", "-q", "-b", "private-idea", when=AFTER)
    secret_branch = commit(root, AFTER, {"idea.txt": "not for sharing"})
    git(root, "checkout", "-q", "main", when=AFTER)
    later = commit(root, AFTER, {"README.md": "later"})
    with FakeApi(part_size=4096) as api:
        assert upload(api, saved) == 0
        files, manifest = unpack(api.completed), api.manifest
    [task] = manifest["tasks"]
    assert task["endCommit"] == repo["commits"][-1]
    assert task["uncommittedChanges"] is False  # the checkout moved on, so what's uncommitted isn't this task's
    bundle = tmp_path / "h.bundle"
    bundle.write_bytes(files[manifest["code"][0]["history"]])
    clone = tmp_path / "c"
    subprocess.run(["git", "clone", "-q", "--mirror", str(bundle), str(clone)], check=True, capture_output=True)
    held = git(clone, "rev-list", "--all").split()
    assert repo["commits"][-1] in held and repo["base"] in held
    assert later not in held and secret_branch not in held


def test_uncommitted_changes_go_as_a_patch_with_secrets_removed(saved: Path, repo: dict):
    root = repo["root"]
    (root / "src/fetch.py").write_text(BODY + "\nretries = 3\n")
    (root / "deploy.sh").write_text(f"export STRIPE_KEY={FAKE_KEY}\n")
    (root / ".gitignore").write_text("build/\n")
    (root / "build").mkdir()
    (root / "build/out.js").write_text("ignored")
    with FakeApi(part_size=4096) as api:
        assert upload(api, saved) == 0
        files, manifest = unpack(api.completed), api.manifest
    [task], [code] = manifest["tasks"], manifest["code"]
    assert task["uncommittedChanges"] is True and code["changedFiles"] == 3
    patch = files[code["changes"]].decode()
    assert "retries = 3" in patch and "deploy.sh" in patch
    assert FAKE_KEY not in patch and "[REDACTED_SECRET]" in patch
    assert "out.js" not in patch  # git ignores it, so it stays
    assert manifest["secretsRemovedFromCode"] == 1


def test_a_secret_in_the_history_is_named_and_asked_about(saved: Path, repo: dict, monkeypatch, capsys):
    root = repo["root"]
    git(root, "reset", "-q", "--hard", repo["base"], when=DURING[0])
    commit(root, DURING[0], {"config/prod.env": f"STRIPE_KEY={FAKE_KEY}\n"}, "oops")
    commit(root, DURING[1], {"config/prod.env": "STRIPE_KEY=\n"}, "remove it")
    capsys.readouterr()
    monkeypatch.setattr("sys.stdin", io.StringIO(""))  # nobody at the keyboard
    with FakeApi() as api:
        assert run("upload", "--api-url", api.url, *source(saved)) == 1
        assert api.init_calls == 0
    err = capsys.readouterr().err
    assert "1 secret in the git history of example-dev/widget" in err
    assert "config/prod.env" in err and FAKE_KEY not in err
    assert not list(config.load().out.glob("*.pittari.tar.zst"))

    with FakeApi(part_size=4096) as api:
        assert upload(api, saved) == 0  # --yes sends it as it is
        assert api.manifest["code"][0]["secretsInHistory"] == 1


def test_pull_requests_holding_the_tasks_commits_are_included(saved: Path, repo: dict, monkeypatch):
    commits = repo["commits"]
    asked: list[str] = []

    def api(path: str, pages: bool = False):
        asked.append(path)
        if path.endswith(f"commits/{commits[0]}/pulls") or path.endswith(f"commits/{commits[1]}/pulls"):
            return [{"number": 7}]
        if path.endswith("/pulls/7"):
            return {"title": "Add retry", "body": f"key {FAKE_KEY}", "state": "closed", "merged_at": "2026-10-02T00:00:00Z", "user": {"login": "dev"}}
        if path.endswith("/pulls/7/comments"):
            return [{"id": 1, "user": {"login": "reviewer"}, "body": "Cap the retries", "path": "src/fetch.py", "line": 3, "diff_hunk": "@@"}]
        if path.endswith("/pulls/7/reviews"):
            return [{"user": {"login": "reviewer"}, "state": "CHANGES_REQUESTED", "body": "One thing"}]
        return []

    monkeypatch.setattr(pulls, "available", lambda: True)
    monkeypatch.setattr(pulls, "_api", api)
    with FakeApi(part_size=4096) as api_server:
        assert upload(api_server, saved) == 0
        files, manifest = unpack(api_server.completed), api_server.manifest
    [task] = manifest["tasks"]
    assert task["pullRequestCount"] == 1
    [pull] = json.loads(files[f"pulls/{task['id']}.json"])
    assert pull["number"] == 7 and pull["merged"] is True
    assert pull["reviewComments"][0]["body"] == "Cap the retries"
    assert pull["reviews"][0]["state"] == "CHANGES_REQUESTED"
    assert FAKE_KEY not in json.dumps(pull)
    assert all("example-dev/widget" in p for p in asked)
    assert sum(p.endswith("/pulls/7") for p in asked) == 1  # one pull request, read once

    with FakeApi(part_size=4096) as api_server:
        assert upload(api_server, saved, "--no-pull-requests") == 0
        assert api_server.manifest["tasks"][0]["pullRequestCount"] is None


def test_the_list_picks_which_task_definitions_go(saved: Path, repo: dict, tmp_path: Path, monkeypatch, capsys):
    folder = config.load().out.parent / "tasks"
    [first] = list(folder.glob("tc_*.json"))
    card = json.loads(first.read_text())
    second = {**card, "id": "tc_" + "0" * 24, "task": {**card["task"], "title": "A task whose session is gone"}}
    (folder / f"{second['id']}.json").write_text(json.dumps(second))
    seen: dict = {}

    def choose(console, items, **kw):
        seen["names"] = [i.cells[0] for i in items]
        seen["question"] = kw["question"]({i.id for i in items})
        return {i.id for i in items}

    monkeypatch.setattr(cli, "_interactive", lambda: True)
    monkeypatch.setattr(picker, "choose", choose)
    monkeypatch.setattr(cli.err, "input", lambda *a, **k: "")
    capsys.readouterr()
    with FakeApi(part_size=4096) as api:
        assert run("upload", "--api-url", api.url, *source(saved)) == 0
        assert len(api.manifest["tasks"]) == 1
    assert "A task whose session is gone" in seen["names"]
    assert seen["question"] == "Upload 2 task definitions with their sessions and code?"
    out = capsys.readouterr()
    assert "Session not found" in out.err and "1 task definition left out" in out.err
    assert "Uploaded 1 task definition" in out.err and "https://app.example.test/claim/clm_1" in out.out

    monkeypatch.setattr(picker, "choose", lambda *a, **k: None)
    with FakeApi() as api:
        assert run("upload", "--api-url", api.url, *source(saved)) == 1
        assert api.init_calls == 0
    assert "Nothing was uploaded" in capsys.readouterr().err


def test_a_task_can_be_named_and_an_unknown_one_stops_the_upload(saved: Path, capsys):
    [card] = list((config.load().out.parent / "tasks").glob("tc_*.json"))
    with FakeApi(part_size=4096) as api:
        assert upload(api, saved, "--task", card.stem) == 0
        assert upload(api, saved, "--task", "tc_" + "f" * 24) == 2
    assert "No saved task definition" in capsys.readouterr().err


def test_nothing_to_upload_before_a_quote(tmp_path: Path, capsys):
    assert run("upload", "--yes", "--agent", "generic") == 1
    assert "Run pittari to get a quote first" in capsys.readouterr().err


def test_a_second_run_continues_the_unfinished_upload(saved: Path, monkeypatch):
    real = client.upload_trace_bundle
    monkeypatch.setattr(client, "upload_trace_bundle", lambda *a, **k: real(*a, **k, sleep=lambda _s: None))  # no waits between retries
    with FakeApi(part_size=4096) as api:
        api.outage_after = 1
        assert run("upload", "--yes", "--api-url", api.url, *source(saved)) == 1
        api.outage_after = None
        api.put_calls.clear()
        assert run("upload", "--json", "--api-url", api.url, "--agent", "generic") == 0
        assert 1 not in api.put_calls and api.init_calls == 1


def test_a_local_preview_sends_nothing(saved: Path, capsys):
    capsys.readouterr()
    assert run("upload", "--local-preview", "--json", "--web-url", "http://localhost:5173", *source(saved)) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["claimUrl"].startswith("http://localhost:5173/") and out["taskCount"] == 1


def test_a_repo_with_no_commits_still_sends_the_session(tmp_path: Path, monkeypatch):
    root = tmp_path / "work" / "empty"
    root.mkdir(parents=True)
    git(root, "init", "-q")
    code = gitdata.task_code(str(root), None, None)
    assert code.end is None and code.commits == []
    assert gitdata.write_history(str(root), {}, tmp_path / "x.bundle") is False


def test_the_users_repo_is_left_as_it_was(saved: Path, repo: dict):
    root = repo["root"]
    before = (git(root, "for-each-ref"), git(root, "status", "--porcelain"), git(root, "count-objects", "-v"))
    with FakeApi(part_size=4096) as api:
        assert upload(api, saved) == 0
    assert (git(root, "for-each-ref"), git(root, "status", "--porcelain"), git(root, "count-objects", "-v")) == before


def test_every_page_gh_prints_is_read():
    assert pulls._values('[{"number": 1}]\n[{"number": 2}][]') == [[{"number": 1}], [{"number": 2}], []]


def test_a_copy_of_the_session_is_not_sent_in_place_of_the_one_quoted(saved: Path, repo: dict, tmp_path: Path):
    """A resumed or forked copy has the same task definition id. The upload still sends the session that was quoted."""
    later = [*session_steps(repo["root"]), {"role": "user", "kind": "user_message", "text": "Now log each retry", "prompt_source": "human"}]
    both = write_sessions(
        tmp_path / "both.jsonl",
        [
            {"id": "copy", "cwd": str(repo["root"]), "steps": later},
            {"id": "one", "cwd": str(repo["root"]), "steps": session_steps(repo["root"])},
            {"id": "helper", "cwd": str(repo["root"]), "parent_session_id": "one", "steps": session_steps(repo["root"])[:3]},
        ],
    )
    with FakeApi() as api:
        assert upload(api, both) == 0
        manifest = api.manifest
    [task] = manifest["tasks"]
    assert task["sessionMatches"] is True and task["subagentSessionCount"] == 1
    assert manifest["sessionCount"] == 2
    # Saved before the quote kept which session it was: the copy that still matches is chosen.
    (config.load().out.parent / "tasks" / "sessions.json").unlink()
    with FakeApi() as api:
        assert upload(api, both, "--fresh") == 0
        [task] = api.manifest["tasks"]
    assert task["sessionMatches"] is True


def test_a_new_quote_replaces_the_saved_task_definitions(saved: Path, repo: dict, tmp_path: Path, capsys):
    capsys.readouterr()
    second = write_sessions(
        tmp_path / "second.jsonl",
        [{"id": "two", "cwd": str(repo["root"]), "steps": [{**session_steps(repo["root"])[0], "text": "Add a timeout to the fetch helper"}, *session_steps(repo["root"])[1:]]}],
    )
    assert run("quote", "--review", "none", "--no-upload", "--json", *source(second)) == 0
    [made] = json.loads(capsys.readouterr().out)
    folder = config.load().out.parent / "tasks"
    assert sorted(p.name for p in folder.glob("tc_*.json")) == [f"{made['id']}.json"]
    assert json.loads((folder / "sessions.json").read_text()) == {made["id"]: {"agent": "generic", "sessionId": "two"}}
