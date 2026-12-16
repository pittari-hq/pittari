"""The files agents worked on, for projects with no repo: which are taken, and how secrets come out."""

from __future__ import annotations

import io
import json
import os
import tarfile
from pathlib import Path

import pyarrow.parquet as pq
import pytest
import zstandard as zstd
from conftest import basic_steps, git, write_sessions

from pittari import cli, collector, config, workfiles

# Made up, and built from pieces so no scanner mistakes this file for a leak.
KEY = "sk-" + "proj-" + "Zq8Lm2Xv9Rt4Ws6Yu1Pa3Sd5Fg7Hj0Kl"
STRIPE = "sk" + "_live_" + "a1B2c3D4e5F6g7H8i9J0k1L2"


def write(path: Path, text: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return path


def edit_step(path: str) -> list[dict]:
    """A session that wrote one file and ran one command naming another."""
    return [
        {"role": "user", "kind": "user_message", "text": "Write up the plan", "prompt_source": "human"},
        {"role": "assistant", "kind": "tool_call", "tool_name": "Write", "tool_call_id": "w", "tool_input": {"file_path": path, "content": "x"}},
        {"role": "tool", "kind": "tool_result", "tool_call_id": "w", "tool_output": "ok"},
        {"role": "assistant", "kind": "tool_call", "tool_name": "Bash", "tool_call_id": "b", "tool_input": {"command": "wc -l 'notes/draft two.md'"}},
        {"role": "tool", "kind": "tool_result", "tool_call_id": "b", "tool_output": "3"},
    ]


# Office and PDF files go as they are, so these only need to look like them.
DOCX = b"PK\x03\x04 a Word file"
PDF = b"%PDF-1.4 a report"


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A project folder with no repo, holding what people keep next to their work."""
    root = tmp_path / "work" / "launch-plan"
    write(root / "plan.md", f"# Plan\n\nOPENAI_API_KEY={KEY}\n")
    write(root / "notes" / "draft two.md", "Second draft\n")
    write(root / "data" / "survey.csv", "q,a\n1,2\n")
    write(root / "brief.docx", DOCX)
    write(root / "report.pdf", PDF)
    write(root / "photo.jpg", b"\xff\xd8\xff")
    write(root / ".env", f"STRIPE_KEY={STRIPE}\n")
    write(root / ".env.local", "DEBUG=1\n")
    write(root / "credentials.json", json.dumps({"api_key": KEY}))
    write(root / "game" / "player.gd", "extends Node2D\n")
    write(root / "scripts" / "deploy", "#!/bin/sh\necho deploy\n")
    write(root / "passwords.txt", "hunter2")
    write(root / "server.pem", "-----BEGIN CERTIFICATE-----\n")
    write(root / "id_ed25519", "-----BEGIN OPENSSH PRIVATE KEY-----\n")
    write(root / "yarn.lock", "# lock")
    write(root / "cache.sqlite", b"SQLite format 3\x00")
    write(root / ".npmrc", "registry=x")
    write(root / ".hidden" / "x.md", "hidden")
    write(root / "node_modules" / "pkg" / "index.js", "module.exports = 1")
    write(root / "package-lock.json", "{}")
    write(root / "vendor-repo" / "README.md", "someone else's")
    git(root / "vendor-repo", "init", "-q")
    os.symlink(tmp_path, root / "link-out")
    return root


def collect(tmp_path: Path, sessions: list[dict]) -> collector.CollectionResult:
    path = write_sessions(tmp_path / "s.jsonl", sessions)
    return collector.collect_all(config.load(), ["generic"], [("generic", path)])


def names(project: dict) -> set[str]:
    return {f.name for f in project.get("files") or []}


def test_a_folder_without_a_repo_lists_its_work_and_skips_the_rest(tmp_path: Path, folder: Path):
    res = collect(tmp_path, [{"id": "a", "cwd": str(folder), "steps": edit_step(str(folder / "plan.md"))}])
    (project,) = res.projects
    assert names(project) == {
        "plan.md",
        "notes/draft two.md",
        "data/survey.csv",
        "brief.docx",
        "report.pdf",
        ".env",
        ".env.local",
        "credentials.json",
        "game/player.gd",
        "scripts/deploy",
    }
    used = {f.name for f in project["files"] if f.used}
    assert used == {"plan.md", "notes/draft two.md"}
    assert {f.name for f in project["files"][:2]} == used  # the files a session used come first


def test_a_repo_on_github_brings_no_files(tmp_path: Path, checkout: Path):
    write(checkout / "README.md", "hello")
    res = collect(tmp_path, [{"id": "a", "cwd": str(checkout), "steps": basic_steps()}])
    assert res.projects[0]["on_github"] and not res.projects[0].get("files")


def test_a_local_repo_with_no_remote_uses_its_gitignore(tmp_path: Path):
    root = tmp_path / "local"
    write(root / "app.py", "print(1)")
    write(root / "out.log.txt", "noise")
    write(root / ".gitignore", "*.log.txt\n")
    git(root, "init", "-q")
    res = collect(tmp_path, [{"id": "a", "cwd": str(root), "steps": basic_steps()}])
    assert names(res.projects[0]) == {"app.py"}


def test_a_shared_folder_gives_only_the_files_sessions_used(tmp_path: Path, folder: Path):
    # The work folder holds two projects, so only what a session named is taken from it.
    other = tmp_path / "work" / "other"
    write(other / "x.md", "x")
    git(other, "init", "-q")
    root = tmp_path / "work"
    write(root / "loose.md", "not named")
    write(root / "named.md", "named")
    steps = edit_step(str(root / "named.md"))
    res = collect(tmp_path, [{"id": "a", "cwd": str(root), "steps": steps}, {"id": "b", "cwd": str(folder), "steps": basic_steps()}])
    by_name = {p["name"]: p for p in res.projects}
    assert names(by_name["work"]) == {"named.md"}
    # A file in another project's folder goes with that project only.
    assert "plan.md" not in names(by_name["work"]) and "plan.md" in names(by_name["launch-plan"])


def test_files_outside_the_folder_are_never_taken(tmp_path: Path, folder: Path):
    outside = write(tmp_path / "elsewhere" / "secret-plan.md", "outside")
    steps = edit_step(str(outside)) + edit_step("../../elsewhere/secret-plan.md")
    res = collect(tmp_path, [{"id": "a", "cwd": str(folder), "steps": steps}])
    assert not any("secret-plan" in n for n in names(res.projects[0]))


def test_mentioned_reads_paths_from_tool_inputs_and_commands():
    steps = [
        {"kind": "tool_call", "tool_input": json.dumps({"target_file": "a/b.md"})},
        {"kind": "tool_call", "tool_input": {"command": 'pandoc "My Report.docx" -o out.pdf && cat data\\ set.csv'}},
        {"kind": "tool_call", "tool_input": "*** Begin Patch\n*** Update File: src/app.ts\n@@"},
        {"kind": "tool_result", "tool_output": "ignore.md"},
    ]
    assert workfiles.mentioned(steps) == {"a/b.md", "My Report.docx", "out.pdf", "data set.csv", "src/app.ts"}


def test_secrets_come_out_of_text_files_including_env_and_json(tmp_path: Path):
    found: dict[str, int] = {}
    md = write(tmp_path / "plan.md", f"OPENAI_API_KEY={KEY}\n")
    assert workfiles.clean(str(md), found) == b"OPENAI_API_KEY=[REDACTED_SECRET]\n"
    env = write(tmp_path / ".env", f"STRIPE_KEY={STRIPE}\nDEBUG=1\n")
    assert workfiles.clean(str(env), found) == b"STRIPE_KEY=[REDACTED_SECRET]\nDEBUG=1\n"
    creds = write(tmp_path / "credentials.json", json.dumps({"api_key": KEY}))
    assert KEY.encode() not in workfiles.clean(str(creds), found)
    plain = write(tmp_path / "notes.md", "nothing here\n")
    assert workfiles.clean(str(plain)) == plain.read_bytes()  # untouched when nothing is found
    assert sum(found.values()) == 3


def test_office_and_pdf_files_go_as_they_are(tmp_path: Path):
    for name, data in (("a.docx", DOCX), ("b.pdf", PDF), ("c.xlsx", b"PK\x03\x04 cells")):
        assert workfiles.clean(str(write(tmp_path / name, data))) == data


def test_binary_files_with_a_text_name_are_left_out(tmp_path: Path):
    with pytest.raises(workfiles.Unchecked):
        workfiles.clean(str(write(tmp_path / "x.txt", b"\x00\x01\x02binary")))
    # No zero byte, but mostly control bytes: still not text.
    with pytest.raises(workfiles.Unchecked):
        workfiles.clean(str(write(tmp_path / "y.dat", bytes(range(1, 32)) * 50)))
    assert workfiles.clean(str(write(tmp_path / "z.gd", "func _ready():\n\tpass\n"))) == b"func _ready():\n\tpass\n"


def test_every_code_file_is_taken_and_media_keys_and_binaries_are_not():
    for name in ("player.gd", "scene.tscn", "util.mts", "build.gradle.kts", "flake.nix", "fix.patch", "a.test.ts.snap",
                 "app.properties", "Procfile", "deploy", "query.scm", "Makefile", "notes.weird-extension"):  # fmt: skip
        assert workfiles._wanted_file(name), name
    for name in ("icon.png", "logo.svg", "clip.mp4", "font.woff2", "app.zip", "lib.so", "data.parquet", "model.safetensors",
                 "server.pem", "tls.key", "id_rsa", "yarn.lock", "bundle.js.map", "run.log", "go.sum", "app.min.js"):  # fmt: skip
        assert not workfiles._wanted_file(name), name


def test_a_binary_file_of_an_unknown_type_is_dropped_quietly(tmp_path: Path, capsys):
    root = tmp_path / "work" / "game"
    write(root / "main.gd", "extends Node\n")
    write(root / "level.blob", b"\x00\x01binary level data")
    path = write_sessions(tmp_path / "s.jsonl", [{"id": "a", "cwd": str(root), "steps": basic_steps()}])
    out = tmp_path / "b.pittari.tar.zst"
    src = ["--tool", "generic", "--import-format", "generic", "--import-file", str(path)]
    assert cli.main(["package", "--json", "--out", str(out), *src]) == 0
    with open(out, "rb") as f, zstd.ZstdDecompressor().stream_reader(f) as z, tarfile.open(fileobj=z, mode="r|") as tar:
        shipped = {m.name.rsplit("/", 1)[-1] for m in tar if m.name.startswith("files/")}
    assert shipped == {"main.gd"}
    assert "Left out" not in capsys.readouterr().err


def test_the_bundle_holds_the_cleaned_files_and_their_index(tmp_path: Path, folder: Path, capsys):
    path = write_sessions(tmp_path / "s.jsonl", [{"id": "a", "cwd": str(folder), "steps": edit_step(str(folder / "plan.md"))}])
    out = tmp_path / "b.pittari.tar.zst"
    args = ["package", "--json", "--out", str(out), "--tool", "generic", "--import-format", "generic", "--import-file", str(path)]
    assert cli.main(args) == 0
    raw = zstd.ZstdDecompressor().stream_reader(open(out, "rb")).read()
    assert KEY.encode() not in raw and STRIPE.encode() not in raw

    with open(out, "rb") as f, zstd.ZstdDecompressor().stream_reader(f) as z, tarfile.open(fileobj=z, mode="r|") as tar:
        members = {m.name: tar.extractfile(m).read() for m in tar}
    manifest = json.loads(members["manifest.json"])
    (project,) = manifest["projects"]
    pid = project["id"]
    shipped = {n.removeprefix(f"files/{pid}/") for n in members if n.startswith("files/")}
    assert shipped == {
        "plan.md",
        "notes/draft two.md",
        "data/survey.csv",
        "brief.docx",
        "report.pdf",
        ".env",
        ".env.local",
        "credentials.json",
        "game/player.gd",
        "scripts/deploy",
    }
    assert members[f"files/{pid}/.env"] == b"STRIPE_KEY=[REDACTED_SECRET]\n"
    assert members[f"files/{pid}/plan.md"] == b"# Plan\n\nOPENAI_API_KEY=[REDACTED_SECRET]\n"
    rows = pq.read_table(io.BytesIO(members["files.parquet"])).to_pylist()
    assert {r["path"] for r in rows} == shipped
    assert {r["path"] for r in rows if r["used_in_session"]} == {"plan.md", "notes/draft two.md"}
    assert project["fileCount"] == manifest["fileCount"] == 10
    assert manifest["secretsRemoved"] == 3
    assert "Left out" not in capsys.readouterr().err


def test_no_files_flag_and_the_files_column(tmp_path: Path, folder: Path, capsys):
    path = write_sessions(tmp_path / "s.jsonl", [{"id": "a", "cwd": str(folder), "steps": basic_steps()}])
    src = ["--tool", "generic", "--import-format", "generic", "--import-file", str(path)]
    assert cli.main(["scan", "--json", *src]) == 0
    (p,) = json.loads(capsys.readouterr().out)["projects"]
    assert p["fileCount"] == 10
    assert cli.main(["scan", "--json", "--no-files", *src]) == 0
    assert json.loads(capsys.readouterr().out)["projects"][0]["fileCount"] == 0
    assert cli.main(["scan", *src]) == 0
    assert "10 (" in capsys.readouterr().out


def test_many_files_are_cleaned_on_several_cores(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(workfiles, "_POOL_BYTES", 1)
    jobs = []
    for i in range(6):
        p = write(tmp_path / f"f{i}.md", f"KEY {i}: OPENAI_API_KEY={KEY}\n")
        jobs.append((workfiles.WorkFile(str(p), p.name, p.stat().st_size, 0.0, False), tmp_path / f"out{i}"))
    done: list[int] = []
    packed = workfiles.clean_all(jobs, done.append)
    assert [p.secrets for p in packed] == [1] * 6 and len(done) == 6
    assert all(KEY.encode() not in out.read_bytes() for _, out in jobs)
