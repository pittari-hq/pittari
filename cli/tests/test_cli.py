from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from rich.console import Console
import zstandard as zstd
from conftest import basic_steps, write_sessions
from fake_api import FakeApi

from pittari import cli, client, config

# conftest swaps this out so no test reaches a web app that happens to be running.
REAL_HANDOFF = client._hand_to_local_web_app


FAKE_KEY = "sk" + "_live_" + "a1B2c3D4e5F6g7H8i9J0k1L2"


@pytest.fixture
def sessions_file(tmp_path: Path, checkout: Path) -> Path:
    return write_sessions(
        tmp_path / "sessions.jsonl",
        [
            {"id": "one", "cwd": str(checkout), "steps": basic_steps()},
            {"id": "two", "steps": basic_steps(prompt="[/INST] why does [bold this break")},
        ],
    )


@pytest.fixture
def three_projects(tmp_path: Path, checkout: Path) -> Path:
    """A repo on GitHub, a plain folder, and a session with no folder. One prompt holds a key."""
    notes = tmp_path / "work" / "notes"
    notes.mkdir(parents=True)
    (checkout / "src").mkdir()
    return write_sessions(
        tmp_path / "three.jsonl",
        [
            {"id": "one", "cwd": str(checkout), "steps": basic_steps(prompt=f"Deploy with STRIPE_KEY={FAKE_KEY} please")},
            {"id": "two", "cwd": str(checkout / "src"), "steps": basic_steps()},
            {"id": "three", "cwd": str(notes), "steps": basic_steps(prompt="Tidy my notes")},
            {"id": "four", "steps": basic_steps(prompt="What is a monad")},
        ],
    )


def bundle_sessions(path: Path) -> set[str]:
    return {s["session_id"] for s in pq.read_table(io.BytesIO(read_bundle(path)["sessions.parquet"])).to_pylist()}


def run(*argv: str) -> int:
    return cli.main(list(argv))


def source(path: Path) -> list[str]:
    # `--agent generic` reads nothing on its own, so only the file below is used.
    return ["--tool", "generic", "--import-format", "generic", "--import-file", str(path)]


def read_bundle(path: Path) -> dict[str, bytes]:
    with open(path, "rb") as f, zstd.ZstdDecompressor().stream_reader(f) as z:
        with tarfile.open(fileobj=z, mode="r|") as tar:
            return {m.name: tar.extractfile(m).read() for m in tar}


def test_scan_reports_tokens_and_no_prices(sessions_file: Path, capsys):
    assert run("scan", "--json", *source(sessions_file)) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["sessionCount"] == 2
    assert out["tokenCount"] > 0
    assert "usd" not in json.dumps(out).lower()
    assert [r["normalizedRemote"] for r in out["repos"]] == ["github.com/example-dev/widget"]
    assert out["secretsRemoved"] == 0
    assert [t["name"] for t in out["tools"]] == ["generic"]
    # Every session is in exactly one project, so an agent can leave any of them out by name or id.
    assert {p["name"]: p["sessionCount"] for p in out["projects"]} == {"example-dev/widget": 1, "No folder": 1}
    assert all(p["id"].startswith("p_") for p in out["projects"])


def test_scan_and_inspect_render_prompts_with_square_brackets(sessions_file: Path, capsys):
    assert run("scan", *source(sessions_file)) == 0
    assert "$" not in capsys.readouterr().out
    assert run("inspect", *source(sessions_file)) == 0
    assert "[/INST] why does [bold this break" in capsys.readouterr().out


def test_package_writes_a_private_bundle_with_every_table(sessions_file: Path, tmp_path: Path, capsys):
    out = tmp_path / "out" / "b.pittari.tar.zst"
    assert run("package", "--json", "--out", str(out), *source(sessions_file)) == 0
    assert out.stat().st_mode & 0o777 == 0o600

    files = read_bundle(out)
    assert set(files) == {
        "manifest.json",
        "sessions.parquet",
        "turns.parquet",
        "steps.parquet",
        "tool_runs.parquet",
        "repos.parquet",
        "files.parquet",
    }
    manifest = json.loads(files["manifest.json"])
    assert manifest["sessionCount"] == 2
    assert manifest["files"]["steps.parquet"]["rows"] == 8

    sessions = pq.read_table(io.BytesIO(files["sessions.parquet"])).to_pylist()
    assert {s["session_id"] for s in sessions} == {"one", "two"}
    assert sum(s["content_tokens"] for s in sessions) == manifest["tokenCount"]
    steps = pq.read_table(io.BytesIO(files["steps.parquet"])).to_pylist()
    assert steps[0]["text"] == "Add a retry to the fetch helper"  # text without secrets is not touched


def test_local_preview_never_sends_the_summary_off_this_machine(monkeypatch):
    asked = []
    monkeypatch.setattr("urllib.request.build_opener", lambda *a: asked.append(a) or pytest.fail("opened a connection"))
    for url in ("https://app.pittari.com", "http://192.168.1.20:5173", "http://localhost.example.com:5173"):
        assert REAL_HANDOFF(url, "clm_abcdefgh", b"{}") is False
    assert asked == []


def test_unknown_tool_names_and_missing_files_fail_cleanly(sessions_file: Path, tmp_path: Path, capsys):
    assert run("scan", "--agent", "not-a-tool") == 2
    assert "Unknown tool" in capsys.readouterr().err
    assert run("scan", "--agent", "generic", "--import-agent", "nope", "--import-file", str(sessions_file)) == 2
    assert run("scan", "--agent", "generic", "--import-file", str(tmp_path / "missing.json")) == 2


def test_there_is_no_command_that_uploads_repos():
    choices = cli.build_parser()._subparsers._group_actions[0].choices  # type: ignore[union-attr]
    assert "push-repos" not in choices
    assert "--no-redact" not in cli.build_parser().format_help()


def test_secrets_are_removed_before_anything_is_written(three_projects: Path, tmp_path: Path, capsys):
    out = tmp_path / "b.pittari.tar.zst"
    assert run("package", "--json", "--out", str(out), *source(three_projects)) == 0
    files = read_bundle(out)
    assert json.loads(files["manifest.json"])["secretsRemoved"] == 1
    assert FAKE_KEY.encode() not in zstd.ZstdDecompressor().stream_reader(open(out, "rb")).read()
    sessions = {s["session_id"]: s for s in pq.read_table(io.BytesIO(files["sessions.parquet"])).to_pylist()}
    assert sessions["one"]["first_user_prompt"] == "Deploy with STRIPE_KEY=[REDACTED_SECRET] please"
    turns = pq.read_table(io.BytesIO(files["turns.parquet"])).to_pylist()
    assert not any(FAKE_KEY in (t["user_prompt"] or "") for t in turns)

    assert run("scan", *source(three_projects)) == 0
    assert FAKE_KEY not in capsys.readouterr().out


def test_scan_lists_every_project_and_says_what_to_run_next(three_projects: Path, capsys):
    assert run("scan", *source(three_projects)) == 0
    out = capsys.readouterr().out
    for name in ("example-dev/widget", "notes", "No folder", "Agent", "Files", "On GitHub"):
        assert name in out
    assert "Nothing left this machine" in out
    assert "pittari quote" in out and "upload" not in out.split("Nothing left this machine")[1]


def test_scan_hides_no_project_in_a_terminal(tmp_path: Path, monkeypatch, capsys):
    # Some agents run commands in a real terminal, and still need every project listed.
    rows = []
    for i in range(45):
        folder = tmp_path / f"folder-{i:02}"
        folder.mkdir()
        rows.append({"id": f"s{i}", "cwd": str(folder), "steps": basic_steps(prompt=f"Task {i}")})
    many = write_sessions(tmp_path / "many.jsonl", rows)
    monkeypatch.setattr(cli, "console", Console(force_terminal=True, width=160))
    assert run("scan", *source(many)) == 0
    out = capsys.readouterr().out
    assert all(f"folder-{i:02}" in out for i in range(45))


def test_no_command_lists_projects_when_nobody_is_at_the_keyboard(three_projects: Path, monkeypatch, capsys):
    monkeypatch.setattr(config, "DEFAULT_AGENTS", [])
    with FakeApi() as api:
        monkeypatch.setenv("PITTARI_API_URL", api.url)
        assert run() == 0
        assert api.init_calls == 0
    assert "No AI sessions found" in capsys.readouterr().out


def test_excluded_projects_are_left_out_of_the_bundle(three_projects: Path, tmp_path: Path, capsys):
    out = tmp_path / "b.pittari.tar.zst"
    args = ["package", "--json", "--out", str(out), *source(three_projects)]
    assert run(*args, "--exclude", "notes", "--exclude", "No folder") == 0
    manifest = json.loads(capsys.readouterr().out)["manifest"]
    assert bundle_sessions(out) == {"one", "two"}  # both sessions in the repo, one from a subfolder
    assert manifest["sessionCount"] == 2
    assert manifest["files"]["steps.parquet"]["rows"] == 8
    assert manifest["files"]["sessions.parquet"]["rows"] == 2
    steps = pq.read_table(io.BytesIO(read_bundle(out)["steps.parquet"])).to_pylist()
    assert {s["session_id"] for s in steps} == {"one", "two"}

    # A repo can be named the way GitHub writes it, and --only is the reverse of --exclude.
    assert run(*args, "--exclude", "example-dev/widget") == 0
    assert bundle_sessions(out) == {"three", "four"}
    assert json.loads(capsys.readouterr().out)["manifest"]["repoCount"] == 0
    assert run(*args, "--only", "github.com/example-dev/widget") == 0
    assert bundle_sessions(out) == {"one", "two"}


