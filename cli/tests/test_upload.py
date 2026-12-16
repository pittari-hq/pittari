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


def cfg_for(api: FakeApi) -> config.Config:
    """The settings a run against this API has."""
    cfg = config.load()
    cfg.api_url = api.url
    return cfg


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


def history_of(files: dict[str, bytes], manifest: dict, tmp_path: Path) -> tuple[Path, str]:
    """The uploaded git history, cloned: the clone, and everything in it as text (every version of every file, and every message)."""
    bundle = tmp_path / "sent.bundle"
    bundle.write_bytes(files[manifest["code"][0]["history"]])
    clone = tmp_path / "sent"
    subprocess.run(["git", "clone", "-q", str(bundle), str(clone)], check=True, capture_output=True)
    return clone, git(clone, "log", "--all", "-p", "--format=%H %B")


def test_a_secret_in_the_history_is_removed_before_it_goes(saved: Path, repo: dict, tmp_path: Path, capsys):
    root = repo["root"]
    git(root, "reset", "-q", "--hard", repo["base"], when=DURING[0])
    oops = commit(root, DURING[0], {"config/prod.env": f"STRIPE_KEY={FAKE_KEY}\n"}, "oops")
    end = commit(root, DURING[1], {"config/prod.env": "STRIPE_KEY=\n"}, f"remove {FAKE_KEY}")
    before = (git(root, "for-each-ref"), git(root, "status", "--porcelain"))
    capsys.readouterr()
    with FakeApi(part_size=4096) as api:
        assert run("upload", "--api-url", api.url, *source(saved)) == 0  # nothing is asked
        files, manifest = unpack(api.completed), api.manifest
    said = " ".join(capsys.readouterr().err.split())
    assert "Uploaded example-dev/widget" in said and "2 secrets removed" in said and FAKE_KEY not in said

    [task], [code] = manifest["tasks"], manifest["code"]
    assert code["secretsRemovedFromHistory"] == 2 and code["historyLeftOut"] is None
    clone, text = history_of(files, manifest, tmp_path)
    assert FAKE_KEY not in text and "STRIPE_KEY=[REDACTED_SECRET]" in text and "remove [REDACTED_SECRET]" in text
    # The commits that held it, and those after, have new ids. The manifest names both.
    assert task["baseCommit"] == repo["base"]  # before the secret: unchanged
    assert task["sourceEndCommit"] == end and task["endCommit"] != end
    assert git(clone, "rev-parse", "HEAD") == task["endCommit"]
    assert oops not in git(clone, "rev-list", "--all").split()
    assert task["commitCount"] == 2
    # The person's own repo still has its history as it was.
    assert (git(root, "for-each-ref"), git(root, "status", "--porcelain")) == before
    assert git(root, "rev-parse", "HEAD") == end


def test_a_history_without_secrets_keeps_its_commit_ids(saved: Path, repo: dict):
    with FakeApi(part_size=4096) as api:
        assert upload(api, saved) == 0
        [task], [code] = api.manifest["tasks"], api.manifest["code"]
    assert task["endCommit"] == repo["commits"][-1] and "sourceEndCommit" not in task
    assert code["secretsRemovedFromHistory"] == 0


def test_files_that_arent_text_go_through_the_history_as_they_are(tmp_path: Path):
    root = tmp_path / "work" / "assets"
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    blob, latin = b"\0\1\2" + FAKE_KEY.encode(), "caf\xe9 ".encode("latin-1") + f"KEY={FAKE_KEY}\n".encode()
    (root / "model.bin").write_bytes(blob)
    (root / "notes.txt").write_bytes(latin)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "assets")
    found = gitdata.write_history(str(root), {"tc_one": git(root, "rev-parse", "HEAD")}, tmp_path / "h.bundle")
    assert found.removed == 1 and found.paths == ["notes.txt"]
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(found.path), str(clone)], check=True, capture_output=True)
    assert (clone / "model.bin").read_bytes() == blob  # binary: not read, not changed
    assert (clone / "notes.txt").read_bytes() == "caf\xe9 ".encode("latin-1") + b"KEY=[REDACTED_SECRET]\n"  # other bytes kept exactly


def test_a_history_whose_secrets_cant_be_removed_stays_behind(saved: Path, repo: dict, monkeypatch, capsys):
    root = repo["root"]
    commit(root, DURING[1], {"config/prod.env": f"STRIPE_KEY={FAKE_KEY}\n"}, "oops")
    monkeypatch.setattr(gitdata, "_without_secrets", lambda source, clean: None)  # git couldn't rewrite it
    capsys.readouterr()
    with FakeApi(part_size=4096) as api:
        assert run("upload", "--api-url", api.url, *source(saved)) == 0
        files, manifest = unpack(api.completed), api.manifest
    [code] = manifest["code"]
    assert code["history"] is None and code["historyLeftOut"] == "secrets"
    assert not any(name.endswith("history.bundle") for name in files)
    assert all(FAKE_KEY.encode() not in data for data in files.values())
    said = " ".join(capsys.readouterr().err.split())
    assert "Git history of example-dev/widget left out · its secrets couldn't be removed" in said


def test_a_changed_line_starting_with_a_secret_is_cleaned_in_the_patch(saved: Path, repo: dict):
    (repo["root"] / "token.txt").write_text(FAKE_KEY + "\n")  # the patch line is "+" then the key
    with FakeApi(part_size=4096) as api:
        assert upload(api, saved) == 0
        files, manifest = unpack(api.completed), api.manifest
    assert FAKE_KEY not in files[manifest["code"][0]["changes"]].decode()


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


def test_signing_in_comes_first_and_then_it_uploads_without_asking(saved: Path, repo: dict, monkeypatch, capsys):
    folder = config.load().out.parent / "tasks"
    [first] = list(folder.glob("tc_*.json"))
    card = json.loads(first.read_text())
    second = {**card, "id": "tc_" + "0" * 24, "task": {**card["task"], "title": "A task whose session is gone"}}
    (folder / f"{second['id']}.json").write_text(json.dumps(second))
    opened: list[str] = []
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    monkeypatch.setattr(cli.err, "input", lambda *a, **k: pytest.fail("an upload asked a question"))
    monkeypatch.setattr(picker, "choose", lambda *a, **k: pytest.fail("an upload showed a list"))
    capsys.readouterr()
    with FakeApi(part_size=4096) as api:
        assert run("upload", "--api-url", api.url, *source(saved)) == 0
        assert api.sign_ins == 1 and api.upload_auth == ["Bearer clt_made_up_1"]
        assert len(api.manifest["tasks"]) == 1
        link = f"{api.web_url}/cli/cli_Zk3vQ9made-up_1"
        shown = capsys.readouterr()
        said = " ".join(shown.err.split())
        # The link, then the code the page shows, then who it is, then the upload.
        order = ["Sign in to upload", link, "Code ZK3-VQ9", "✓ Signed in as sam-rivera", "Session not found · 1 task definition left out", "✓ Uploaded example-dev/widget · 1 task definition"]
        assert [said.index(part) for part in order] == sorted(said.index(part) for part in order)
        assert opened == [link]
        assert "claim/" not in shown.out + shown.err and "clt_made_up" not in shown.out + shown.err
        assert "Uploaded" in shown.out and card["task"]["title"] in " ".join(shown.out.split())

        # The sign-in is kept, readable only by this user, so the next run doesn't ask for it.
        kept = config.state_dir() / "credentials.json"
        assert kept.stat().st_mode & 0o777 == 0o600 and "clt_made_up_1" in kept.read_text()
        assert run("upload", "--fresh", "--api-url", api.url, *source(saved)) == 0
        assert api.sign_ins == 1 and len(api.uploads) == 2
        assert "Sign in to upload" not in capsys.readouterr().err


def test_someone_who_never_signs_in_uploads_nothing(saved: Path, monkeypatch, capsys):
    monkeypatch.setattr(client, "SIGN_IN_TIMEOUT_S", 0)
    capsys.readouterr()
    with FakeApi() as api:
        api.approve_on = None
        assert run("upload", "--api-url", api.url, *source(saved)) == 1
        assert api.init_calls == 0 and api.token_polls == 1
    said = " ".join(capsys.readouterr().err.split())
    assert "Sign-in timed out · run pittari upload again for a new link" in said
    assert client.saved_sign_in(cfg_for(api)) is None
    assert not list(config.load().out.glob("*.pittari.tar.zst"))


def test_waiting_for_the_sign_in_asks_until_it_is_there():
    with FakeApi() as api:
        api.approve_on = 3
        cfg = config.load()
        cfg.api_url = api.url
        slept: list[float] = []
        held = client.wait_for_sign_in(cfg, client.start_sign_in(cfg), sleep=slept.append)
        assert held == {"token": "clt_made_up_1", "name": "sam-rivera"} and slept == [2, 2]
        assert client.signed_in_as(cfg) == held


def test_a_sign_in_the_server_no_longer_takes_is_replaced(saved: Path, capsys):
    with FakeApi(part_size=4096) as api:
        assert upload(api, saved) == 0
        api.tokens.clear()  # signed out everywhere, or 90 days on
        assert upload(api, saved, "--fresh") == 0
        assert api.sign_ins == 2 and api.upload_auth == ["Bearer clt_made_up_1", "Bearer clt_made_up_2"]


def test_signing_out_ends_the_sign_in_here_and_at_pittari(saved: Path, capsys):
    with FakeApi(part_size=4096) as api:
        assert upload(api, saved) == 0
        capsys.readouterr()
        assert run("logout", "--api-url", api.url) == 0
        assert api.signed_out == ["clt_made_up_1"] and client.saved_sign_in(cfg_for(api)) is None
        assert "Signed out" in capsys.readouterr().err
        assert run("logout", "--api-url", api.url) == 0
        assert "Not signed in" in capsys.readouterr().err and len(api.signed_out) == 1


def test_what_already_went_isnt_sent_again(saved: Path, capsys):
    with FakeApi(part_size=4096) as api:
        assert upload(api, saved) == 0
        capsys.readouterr()
        assert run("upload", "--api-url", api.url, *source(saved)) == 0
        assert len(api.uploads) == 1
        assert "Already uploaded 1 task definition" in " ".join(capsys.readouterr().err.split())
        assert upload(api, saved) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["uploads"] == [] and len(out["alreadyUploaded"]) == 1 and len(api.uploads) == 1
        assert upload(api, saved, "--fresh") == 0 and len(api.uploads) == 2


def test_each_repo_goes_as_its_own_upload_as_soon_as_it_is_ready(tmp_path: Path, repo: dict, capsys):
    other = tmp_path / "work" / "gadget"
    other.mkdir(parents=True)
    git(other, "init", "-q", "-b", "main")
    git(other, "remote", "add", "origin", "git@github.com:Example-Dev/Gadget.git")
    commit(other, BEFORE, {"src/parse.py": "def parse():\n    pass\n"}, "start")
    commit(other, DURING[0], {"src/parse.py": BODY}, f"add parser {FAKE_KEY}")
    steps = session_steps(other)
    steps[0] = {**steps[0], "text": "Write a parser for the config format"}
    steps[1] = {**steps[1], "tool_input": {"file_path": str(other / "src/parse.py"), "content": BODY}}
    path = write_sessions(
        tmp_path / "two.jsonl",
        [
            {"id": "one", "cwd": str(repo["root"]), "steps": session_steps(repo["root"])},
            {"id": "helper", "cwd": str(repo["root"]), "parent_session_id": "one", "steps": session_steps(repo["root"])[:3]},
            {"id": "two", "cwd": str(other), "steps": steps},
        ],
    )
    assert run("quote", "--review", "none", "--no-upload", "--json", *source(path)) == 0
    capsys.readouterr()
    with FakeApi(part_size=4096) as api:
        assert run("upload", "--json", "--api-url", api.url, *source(path)) == 0
        out = json.loads(capsys.readouterr().out)
        sent = {u["manifest"]["code"][0]["remote"]: (u["manifest"], unpack(u["completed"])) for u in api.uploads}
    assert out["taskCount"] == 2 and [u["uploadId"] for u in out["uploads"]] == ["upl_1", "upl_2"]
    assert all(len(u["taskIds"]) == 1 and "uploadToken" not in u for u in out["uploads"])
    assert set(sent) == {"github.com/example-dev/widget", "github.com/example-dev/gadget"}
    widget, gadget = sent["github.com/example-dev/widget"], sent["github.com/example-dev/gadget"]
    # Each holds its own sessions, task definition and history, and nothing of the other's.
    assert widget[0]["sessionCount"] == 2 and gadget[0]["sessionCount"] == 1
    assert widget[0]["tasks"][0]["id"] != gadget[0]["tasks"][0]["id"]
    for manifest, files in (widget, gadget):
        assert [n for n in files if n.startswith("task-definitions/")] == [f"task-definitions/{manifest['tasks'][0]['id']}.json"]
        assert len(manifest["code"]) == 1 and sum(n.endswith("history.bundle") for n in files) == 1
    assert gadget[0]["code"][0]["secretsRemovedFromHistory"] == 1 and widget[0]["code"][0]["secretsRemovedFromHistory"] == 0
    assert not list(config.load().out.glob("*.pittari.tar.zst"))  # nothing is left behind once it has gone


def test_a_sign_in_that_ends_mid_upload_says_to_run_it_again(saved: Path, monkeypatch, capsys):
    def refuse(*a, **k):
        raise client.ApiError(401, "Sign in again.")

    with FakeApi(part_size=4096) as api:
        assert upload(api, saved) == 0
        monkeypatch.setattr(client, "upload_trace_bundle", refuse)
        capsys.readouterr()
        assert run("upload", "--fresh", "--api-url", api.url, *source(saved)) == 1
    assert "Signed out · run pittari upload again to sign in" in " ".join(capsys.readouterr().err.split())
    assert client.saved_sign_in(cfg_for(api)) is None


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
        assert run("upload", "--api-url", api.url, *source(saved)) == 1
        assert client.uploaded(cfg_for(api)) == {}  # not remembered as sent until it is whole
        api.outage_after = None
        api.put_calls.clear()
        assert run("upload", "--json", "--api-url", api.url, "--agent", "generic") == 0
        assert 1 not in api.put_calls and api.init_calls == 1 and api.sign_ins == 1
        assert api.completed is not None and len(client.uploaded(cfg_for(api))) == 1


def test_a_local_preview_sends_nothing(saved: Path, capsys):
    capsys.readouterr()
    assert run("upload", "--local-preview", "--json", *source(saved)) == 0
    shown = capsys.readouterr()
    out = json.loads(shown.out)
    [bundle] = out["bundles"]
    assert out["taskCount"] == 1 and Path(bundle["path"]).is_file()  # packed and kept, to look at
    assert "Sign in" not in shown.err and not (config.state_dir() / "uploaded.json").exists()


def test_a_repo_with_no_commits_still_sends_the_session(tmp_path: Path, monkeypatch):
    root = tmp_path / "work" / "empty"
    root.mkdir(parents=True)
    git(root, "init", "-q")
    code = gitdata.task_code(str(root), None, None)
    assert code.end is None and code.commits == []
    assert gitdata.write_history(str(root), {}, tmp_path / "x.bundle").path is None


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
