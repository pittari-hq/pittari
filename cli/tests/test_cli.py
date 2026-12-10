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

from surrender import cli, client, collector, config, picker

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
    out = tmp_path / "out" / "b.surrender.tar.zst"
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
    }
    manifest = json.loads(files["manifest.json"])
    assert manifest["sessionCount"] == 2
    assert manifest["files"]["steps.parquet"]["rows"] == 8

    sessions = pq.read_table(io.BytesIO(files["sessions.parquet"])).to_pylist()
    assert {s["session_id"] for s in sessions} == {"one", "two"}
    assert sum(s["content_tokens"] for s in sessions) == manifest["tokenCount"]
    steps = pq.read_table(io.BytesIO(files["steps.parquet"])).to_pylist()
    assert steps[0]["text"] == "Add a retry to the fetch helper"  # text without secrets is not touched


def test_local_preview_makes_a_link_and_contacts_nothing(sessions_file: Path, capsys):
    with FakeApi() as api:
        assert run("upload", "--local-preview", "--json", "--api-url", api.url, *source(sessions_file)) == 0
        assert api.init_calls == 0
    out = json.loads(capsys.readouterr().out)
    assert out["claimUrl"].startswith("http://localhost:5173/claim/clm_")
    assert "#bundle=" in out["claimUrl"]


class _DevServer:
    """Stands in for the web app's dev server: takes a PUT of the summary, like web/previewHandoff.ts."""

    def __init__(self, status: int = 204):
        import http.server
        import threading

        received = self.received = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_PUT(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                received.append((self.path, self.headers.get("Origin"), json.loads(body)))
                self.send_response(status)
                self.end_headers()

            def log_message(self, *_):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()


def test_local_preview_link_is_short_when_the_web_app_is_running(sessions_file: Path, monkeypatch, capsys):
    monkeypatch.setattr(client, "_hand_to_local_web_app", REAL_HANDOFF)
    with _DevServer() as web:
        assert run("upload", "--local-preview", "--json", "--web-url", web.url, *source(sessions_file)) == 0
    out = json.loads(capsys.readouterr().out)
    token = out["claimToken"]
    assert out["claimUrl"] == f"{web.url}/claim/{token}"
    [(path, origin, summary)] = web.received
    assert path == f"/__surrender/preview/{token}" and origin is None
    assert summary["listingId"] == out["listingId"] and summary["sessionCount"] == 2
    # Folders count as projects too, and only their names are sent, never their paths.
    assert {(p["name"], p["remote"]) for p in summary["projects"]} == {
        ("example-dev/widget", "github.com/example-dev/widget"),
        ("No folder", None),
    }
    assert all("path" not in p for p in summary["projects"])
    # Counts and project names only: no session text.
    assert "Add a retry" not in json.dumps(summary)


def test_local_preview_falls_back_to_the_long_link(sessions_file: Path, monkeypatch, capsys):
    monkeypatch.setattr(client, "_hand_to_local_web_app", REAL_HANDOFF)
    # Something else is on that port and does not take the summary.
    with _DevServer(status=404) as web:
        assert run("upload", "--local-preview", "--json", "--web-url", web.url, *source(sessions_file)) == 0
    assert "#bundle=" in json.loads(capsys.readouterr().out)["claimUrl"]
    # Nothing is listening at all.
    assert run("upload", "--local-preview", "--json", "--web-url", web.url, *source(sessions_file)) == 0
    assert "#bundle=" in json.loads(capsys.readouterr().out)["claimUrl"]


def test_local_preview_never_sends_the_summary_off_this_machine(monkeypatch):
    asked = []
    monkeypatch.setattr("urllib.request.build_opener", lambda *a: asked.append(a) or pytest.fail("opened a connection"))
    for url in ("https://app.surrender.ai", "http://192.168.1.20:5173", "http://localhost.example.com:5173"):
        assert REAL_HANDOFF(url, "clm_abcdefgh", b"{}") is False
    assert asked == []


def test_upload_asks_first_and_sends_nothing_without_a_yes(sessions_file: Path, monkeypatch, capsys):
    with FakeApi() as api:
        monkeypatch.setattr("sys.stdin", io.StringIO(""))  # not a terminal
        assert run("upload", "--api-url", api.url, *source(sessions_file)) == 1
        assert api.init_calls == 0
    out = capsys.readouterr()
    assert "--yes" in out.err
    assert "example-dev/widget" in out.out  # an agent still sees the projects it could leave out
    # A declined upload leaves no bundle behind.
    assert not list(config.load().out.glob("*.surrender.tar.zst"))


def test_upload_with_yes_still_says_what_is_sent(sessions_file: Path, capsys):
    with FakeApi() as api:
        assert run("upload", "--yes", "--api-url", api.url, *source(sessions_file)) == 0
    out = capsys.readouterr()
    assert cli.WARNING in " ".join(out.err.split())
    assert "Continue setup in your browser:\nhttps://app.example.test/claim/clm_1" in out.out


def test_the_upload_notice_warns_about_secrets_once():
    def notice(found: int) -> str:
        res = collector.CollectionResult()
        res.secrets_found = found
        return cli._upload_notice("api.example.test", res)

    assert cli.WARNING in notice(0) and "Secrets found" not in notice(0)
    assert "Secrets found: 3. We remove them on your computer" in notice(3)
    assert cli.WARNING not in notice(3)
    for text in (notice(0), notice(3)):
        assert text.count("Only upload projects you're authorized to share.") == 1


def test_upload_sends_the_bundle_and_remembers_the_link(sessions_file: Path, capsys):
    with FakeApi(part_size=512) as api:
        assert run("upload", "--yes", "--json", "--api-url", api.url, *source(sessions_file)) == 0
        assert api.completed is not None
        assert api.manifest["sessionCount"] == 2
    out = json.loads(capsys.readouterr().out)
    assert out["claimUrl"] == "https://app.example.test/claim/clm_1"
    assert not (config.load().out / "upload.surrender.tar.zst").exists()  # nothing private is left behind

    assert run("link") == 0
    assert "https://app.example.test/claim/clm_1" in capsys.readouterr().out


def test_a_second_run_continues_the_unfinished_upload(sessions_file: Path, tmp_path: Path, capsys):
    with FakeApi(part_size=512) as api:
        api.outage_after = 1
        assert run("upload", "--yes", "--api-url", api.url, *source(sessions_file)) == 1
        assert "again to continue" in capsys.readouterr().err

        api.outage_after = None
        api.put_calls.clear()
        # No source flags: the saved bundle is used, so nothing is scanned or re-sent.
        assert run("upload", "--json", "--api-url", api.url, "--agent", "generic") == 0
        assert 1 not in api.put_calls
        assert api.init_calls == 1
    assert json.loads(capsys.readouterr().out)["resumed"] is True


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
    out = tmp_path / "b.surrender.tar.zst"
    assert run("package", "--json", "--out", str(out), *source(three_projects)) == 0
    files = read_bundle(out)
    assert json.loads(files["manifest.json"])["secretsRemoved"] == 1
    assert FAKE_KEY.encode() not in zstd.ZstdDecompressor().stream_reader(open(out, "rb")).read()
    sessions = {s["session_id"]: s for s in pq.read_table(io.BytesIO(files["sessions.parquet"])).to_pylist()}
    assert sessions["one"]["first_user_prompt"] == "Deploy with STRIPE_KEY=[REDACTED_SECRET] please"
    turns = pq.read_table(io.BytesIO(files["turns.parquet"])).to_pylist()
    assert not any(FAKE_KEY in (t["user_prompt"] or "") for t in turns)

    assert run("scan", *source(three_projects)) == 0
    shown = capsys.readouterr().out
    assert "Secrets found: 1." in shown
    assert FAKE_KEY not in shown


def test_scan_lists_every_project_and_says_what_to_run_next(three_projects: Path, capsys):
    assert run("scan", *source(three_projects)) == 0
    out = capsys.readouterr().out
    for name in ("example-dev/widget", "notes", "No folder", "Agent", "On GitHub"):
        assert name in out
    assert "Nothing was uploaded" in out
    assert "surrender upload --yes --exclude NAME" in out
    # Choosing from a list needs a keyboard, so this reader is only offered what works without one.
    assert "from a list" not in out


def test_scan_hides_no_project_in_a_terminal(tmp_path: Path, monkeypatch, capsys):
    # Some agents run commands in a real terminal, and the command scan prints uploads all that aren't left out.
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
    assert "choose projects from a list" in out


def test_no_command_lists_projects_when_nobody_is_at_the_keyboard(three_projects: Path, monkeypatch, capsys):
    monkeypatch.setattr(config, "DEFAULT_AGENTS", [])
    with FakeApi() as api:
        monkeypatch.setenv("SURRENDER_API_URL", api.url)
        assert run() == 0
        assert api.init_calls == 0
    assert "No AI coding sessions found" in capsys.readouterr().out


def test_excluded_projects_are_left_out_of_the_bundle(three_projects: Path, tmp_path: Path, capsys):
    out = tmp_path / "b.surrender.tar.zst"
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


def test_project_names_that_match_nothing_stop_the_upload(three_projects: Path, capsys):
    with FakeApi() as api:
        base = ["upload", "--yes", "--api-url", api.url, *source(three_projects)]
        assert run(*base, "--exclude", "nope") == 2
        assert "No project named 'nope'" in capsys.readouterr().err
        assert run(*base, "--exclude", "notes", "--only", "notes") == 2
        assert run(*base, "--exclude", "notes", "--exclude", "No folder", "--exclude", "example-dev/widget") == 2
        assert "nothing was uploaded" in capsys.readouterr().err
        assert api.init_calls == 0
    assert not list(config.load().out.glob("*.surrender.tar.zst"))


def test_upload_with_exclude_sends_only_the_rest(three_projects: Path, capsys):
    with FakeApi(part_size=512) as api:
        args = ["upload", "--yes", "--json", "--api-url", api.url, *source(three_projects)]
        assert run(*args, "--exclude", "notes") == 0
        assert api.manifest["sessionCount"] == 3
        assert api.manifest["secretsRemoved"] == 1
        assert FAKE_KEY.encode() not in zstd.ZstdDecompressor().decompressobj().decompress(api.completed)
    out = json.loads(capsys.readouterr().out)
    assert out["claimUrl"] == "https://app.example.test/claim/clm_1"
    assert "claimUrl" in out["next"]


def test_a_person_picks_projects_from_a_list_then_gets_the_link(three_projects: Path, monkeypatch, capsys):
    seen: dict = {}

    def choose(console, items, **kw):
        seen["names"] = [i.cells[0] for i in items]
        seen["footer"] = kw["footer"]({i.id for i in items})
        seen["question"] = kw["question"]({i.id for i in items})
        return {i.id for i in items if i.cells[0] != "notes"}

    opened: list[str] = []
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    monkeypatch.setattr(picker, "choose", choose)
    monkeypatch.setattr(cli.err, "input", lambda *a, **k: "")  # Enter at "Press Enter to open it"
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    with FakeApi(part_size=512) as api:
        assert run("upload", "--api-url", api.url, *source(three_projects)) == 0
        assert api.manifest["sessionCount"] == 3
    assert set(seen["names"]) == {"example-dev/widget", "notes", "No folder"}
    assert "4 sessions" in seen["footer"] and "3 of 3 projects" in seen["footer"]
    assert seen["question"] == "Upload 4 sessions from 3 projects?"
    out = capsys.readouterr()
    assert "Found 4 sessions" in out.err
    assert "Upload complete." in out.out and "https://app.example.test/claim/clm_1" in out.out
    assert opened == ["https://app.example.test/claim/clm_1"]


def test_quitting_the_list_uploads_nothing(three_projects: Path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    monkeypatch.setattr(picker, "choose", lambda *a, **k: None)
    with FakeApi() as api:
        assert run("upload", "--api-url", api.url, *source(three_projects)) == 1
        assert api.init_calls == 0
    assert "Nothing was uploaded" in capsys.readouterr().err
    assert not list(config.load().out.glob("*.surrender.tar.zst"))
