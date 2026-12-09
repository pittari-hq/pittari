"""End-to-end tests for git provenance, Parquet trace packaging, git bundle creation, and CLI upload."""

from __future__ import annotations

import io
import json
import subprocess
import tarfile
from pathlib import Path

import pyarrow.parquet as pq
import zstandard as zstd

from pittari import cli, collector, config, packager


def _init_git_repo(repo_dir: Path, email: str = "dev@gmail.com") -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test Dev"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", email], cwd=repo_dir, check=True)
    (repo_dir / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (repo_dir / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "initial commit"], cwd=repo_dir, check=True, capture_output=True)
    (repo_dir / "app.py").write_text("def add(a, b):\n    return int(a) + int(b)\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "coerce ints in add"], cwd=repo_dir, check=True, capture_output=True)
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True).stdout.strip()


def test_full_collect_package_and_git_bundle_roundtrip(tmp_path: Path, monkeypatch, capsys):
    repo = tmp_path / "my-rust-api"
    _init_git_repo(repo, email="alice@acmecorp.com")  # triggers corporate domain safety warning!

    # Write a Claude Code trace pointing at this git repo
    claude_dir = tmp_path / "claude" / "projects" / "demo"
    claude_dir.mkdir(parents=True)
    trace_file = claude_dir / "s-demo.jsonl"
    events = [
        {
            "type": "user",
            "sessionId": "s-demo",
            "cwd": str(repo),
            "timestamp": "2026-10-01T10:00:00Z",
            "promptSource": "typed",
            "message": {"content": "Fix add() for string inputs, key=sk-ant-api03-1234567890abcdefghijklmnop"},
        },
        {
            "type": "assistant",
            "sessionId": "s-demo",
            "timestamp": "2026-10-01T10:00:05Z",
            "message": {
                "id": "m1",
                "model": "claude-sonnet-4-5",
                "content": [
                    {"type": "tool_use", "id": "tc1", "name": "Bash", "input": {"command": "pytest tests/"}},
                ],
            },
        },
        {
            "type": "user",
            "sessionId": "s-demo",
            "timestamp": "2026-10-01T10:00:08Z",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "tc1", "content": "1 failed", "is_error": True}]},
        },
        {
            "type": "user",
            "sessionId": "s-demo",
            "timestamp": "2026-10-01T10:00:12Z",
            "promptSource": "typed",
            "message": {"content": "No, don't change the signature—coerce inside add() instead"},
        },
        {
            "type": "assistant",
            "sessionId": "s-demo",
            "timestamp": "2026-10-01T10:00:18Z",
            "message": {
                "id": "m2",
                "model": "claude-sonnet-4-5",
                "content": [
                    {"type": "tool_use", "id": "tc2", "name": "Bash", "input": {"command": "pytest tests/"}},
                    {"type": "text", "text": "Fixed and verified with pytest."},
                ],
            },
        },
        {
            "type": "user",
            "sessionId": "s-demo",
            "timestamp": "2026-10-01T10:00:20Z",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "tc2", "content": "3 passed", "is_error": False}]},
        },
    ]
    trace_file.write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("PITTARI_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("PITTARI_STATE_DIR", str(tmp_path / "state"))

    cfg = config.Config(output_dir=str(tmp_path / "out"), agents=["claude-code"])
    res = collector.collect_all(cfg)
    assert len(res.sessions) == 1
    assert len(res.repos) == 1
    assert res.repos[0]["work_repo_warning"] is True
    assert "acmecorp.com" in (res.repos[0]["work_repo_reason"] or "")
    assert res.redaction.secrets_redacted >= 1

    # Phase 1: Package trace bundle and verify zstd tar + Parquet readability
    pkg_path = tmp_path / "out" / "demo.pittari.tar.zst"
    art = packager.build_trace_bundle(res, pkg_path)
    assert pkg_path.exists()
    assert art.manifest["sessionCount"] == 1
    assert art.manifest["repoCount"] == 1

    dctx = zstd.ZstdDecompressor()
    with open(pkg_path, "rb") as f:
        with dctx.stream_reader(f) as reader:
            raw_tar = reader.read()
    with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:") as tar:
        names = set(tar.getnames())
        assert {"manifest.json", "sessions.parquet", "turns.parquet", "steps.parquet", "tool_runs.parquet", "repos.parquet"} <= names
        sess_bytes = tar.extractfile("sessions.parquet").read()
        sess_tbl = pq.read_table(io.BytesIO(sess_bytes))
        assert sess_tbl.num_rows == 1
        prompt = sess_tbl.to_pylist()[0]["first_user_prompt"]
        assert "sk-ant-api03" not in prompt
        assert "[REDACTED_SECRET]" in prompt

    # Phase 2: Package git repo bundle and verify git clone round-trip
    fp = res.repos[0]["repo_fingerprint"]
    repo_pkg = tmp_path / "out" / f"{fp[:12]}.repo.tar.zst"
    r_art, hygiene = packager.build_repo_bundle(str(repo), fp, repo_pkg)
    assert hygiene.verified is True
    assert hygiene.total_commits == 2
    assert r_art.manifest["bundleVerified"] is True

    # Extract repo.bundle and prove git can clone full commit history from it!
    with open(repo_pkg, "rb") as f:
        with dctx.stream_reader(f) as reader:
            raw_repo_tar = reader.read()
    extracted_bundle = tmp_path / "extracted.bundle"
    with tarfile.open(fileobj=io.BytesIO(raw_repo_tar), mode="r:") as tar:
        extracted_bundle.write_bytes(tar.extractfile("repo.bundle").read())
    restored = tmp_path / "restored-repo"
    subprocess.run(["git", "clone", str(extracted_bundle), str(restored)], check=True, capture_output=True)
    log_out = subprocess.run(["git", "-C", str(restored), "log", "--oneline"], check=True, capture_output=True, text=True).stdout
    assert "coerce ints in add" in log_out
    assert "initial commit" in log_out

    # Test CLI `pittari upload --local-preview --json` end-to-end
    rc = cli.main(["upload", "--agent", "claude-code", "--local-preview", "--out", str(tmp_path / "cli.tar.zst"), "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["claimUrl"].startswith("http://localhost:5173/claim/clm_")
    assert "#bundle=" in payload["claimUrl"]

    # Test CLI `pittari push-repos --local-preview --json` end-to-end
    rc2 = cli.main(["push-repos", "--agent", "claude-code", "--listing", payload["listingId"], "--local-preview", "--out-dir", str(tmp_path / "pushed"), "--json"])
    assert rc2 == 0
    pushed = json.loads(capsys.readouterr().out)
    assert len(pushed["repos"]) == 1
    assert pushed["repos"][0]["commits"] == 2
