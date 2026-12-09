"""Package Phase-1 trace bundles (.pittari.tar.zst) and Phase-2 git repo bundles (.repo.tar.zst)."""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import zstandard as zstd

from . import __version__, schema, vcs
from .collector import CollectionResult
from .redact import redact_text

_SENSITIVE_FILENAMES = re.compile(
    r"(?i)(?:^|/)(?:\.env(?:\.(?!example$|sample$|template$|dist$)[^/]+)?|id_rsa|id_ed25519|.*\.(?:pem|key|p12|pfx|jks|keystore)|credentials\.json|secrets?\.(?:ya?ml|json|toml))$"
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_parquet(rows: list[dict], sch: pa.Schema, path: Path) -> None:
    if rows:
        table = pa.Table.from_pylist(rows, schema=sch)
    else:
        table = pa.Table.from_pylist([], schema=sch)
    pq.write_table(table, path, compression="zstd")


@dataclass
class BundleArtifact:
    path: Path
    sha256: str
    size_bytes: int
    manifest: dict


def build_trace_bundle(result: CollectionResult, output_path: Path) -> BundleArtifact:
    """Create a Phase-1 .pittari.tar.zst archive containing Parquet tables + manifest.json."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pittari-pkg-") as tmpdir:
        tmp = Path(tmpdir)
        files = {
            "sessions.parquet": (result.sessions, schema.SESSION_SCHEMA),
            "turns.parquet": (result.turns, schema.TURN_SCHEMA),
            "steps.parquet": (result.steps, schema.STEP_SCHEMA),
            "tool_runs.parquet": (result.tool_runs, schema.TOOL_RUN_SCHEMA),
            "repos.parquet": (result.repos, schema.REPO_SCHEMA),
        }
        checksums: dict[str, dict] = {}
        for fname, (rows, sch) in files.items():
            p = tmp / fname
            _write_parquet(rows, sch, p)
            checksums[fname] = {"sha256": _sha256_file(p), "size_bytes": p.stat().st_size, "rows": len(rows)}

        # Lightweight preview-safe repo summaries for manifest (no source code, no local paths)
        repo_summaries = [
            {
                "repoFingerprint": r["repo_fingerprint"],
                "displayName": r["display_name"],
                "normalizedRemote": r["normalized_remote"],
                "primaryLanguage": r["primary_language"],
                "languages": json.loads(r["languages_json"]),
                "totalCommits": r["total_commits"],
                "sessionCount": r["session_count"],
                "turnCount": r["turn_count"],
                "correctionTurnCount": r["correction_turn_count"],
                "verifiedTestSessions": r["verified_test_sessions"],
                "agentsUsed": r["agents_used"],
                "hasDockerfile": r["has_dockerfile"],
                "hasLockfile": r["has_lockfile"],
                "workRepoWarning": r["work_repo_warning"],
                "workRepoReason": r["work_repo_reason"],
                "estimatedValueMinUsd": r["estimated_value_min_usd"],
                "estimatedValueMaxUsd": r["estimated_value_max_usd"],
            }
            for r in result.repos
        ]

        manifest = {
            "format": "pittari-trace-bundle",
            "schemaVersion": schema.SCHEMA_VERSION,
            "cliVersion": __version__,
            "createdAt": dt.datetime.now(dt.timezone.utc).isoformat(),
            "sessionCount": len(result.sessions),
            "turnCount": len(result.turns),
            "stepCount": len(result.steps),
            "toolRunCount": len(result.tool_runs),
            "repoCount": len(result.repos),
            "agents": sorted(a for a, n in result.agent_counts.items() if n > 0),
            "agentCounts": {a: n for a, n in result.agent_counts.items() if n > 0},
            "redaction": result.redaction.to_dict(),
            "valuation": result.valuation.to_dict(),
            "repos": repo_summaries,
            "files": checksums,
        }
        manifest_path = tmp / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        cctx = zstd.ZstdCompressor(level=6)
        with open(output_path, "wb") as raw_out:
            with cctx.stream_writer(raw_out) as zout:
                with tarfile.open(fileobj=zout, mode="w|") as tar:
                    tar.add(manifest_path, arcname="manifest.json")
                    for fname in files:
                        tar.add(tmp / fname, arcname=fname)

    return BundleArtifact(
        path=output_path,
        sha256=_sha256_file(output_path),
        size_bytes=output_path.stat().st_size,
        manifest=manifest,
    )


@dataclass
class RepoHygieneReport:
    sensitive_files_found: list[str]
    large_blobs_found: list[dict]
    total_commits: int
    verified: bool


def scan_repo_hygiene(repo_root: str, max_blob_mb: float = 10.0) -> RepoHygieneReport:
    """Inspect tracked files and git objects for sensitive files or oversized binaries before bundling."""
    tracked_raw = vcs._git(repo_root, "ls-files", timeout=15) or ""
    sensitive = [f for f in tracked_raw.splitlines() if f.strip() and _SENSITIVE_FILENAMES.search(f)]

    max_bytes = int(max_blob_mb * 1024 * 1024)
    large: list[dict] = []
    root_p = Path(repo_root)
    for rel in tracked_raw.splitlines():
        if not rel.strip():
            continue
        p = root_p / rel
        try:
            sz = p.stat().st_size
            if sz > max_bytes:
                large.append({"path": rel, "size_mb": round(sz / (1024 * 1024), 2)})
        except OSError:
            continue

    cnt_str = (vcs._git(repo_root, "rev-list", "--count", "HEAD") or "0").strip()
    return RepoHygieneReport(
        sensitive_files_found=sensitive[:50],
        large_blobs_found=large[:50],
        total_commits=int(cnt_str) if cnt_str.isdigit() else 0,
        verified=True,
    )


def _detect_env_manifest(repo_root: str) -> dict:
    root = Path(repo_root)
    markers = [
        "package.json",
        "pnpm-lock.yaml",
        "package-lock.json",
        "yarn.lock",
        "pyproject.toml",
        "requirements.txt",
        "Cargo.toml",
        "go.mod",
        "Dockerfile",
        "docker-compose.yml",
        "Makefile",
        ".devcontainer/devcontainer.json",
    ]
    present = [m for m in markers if (root / m).is_file()]
    return {"repoFilesPresent": present}


def build_repo_bundle(
    repo_root: str,
    repo_fingerprint: str,
    output_path: Path,
    *,
    max_blob_mb: float = 10.0,
    extra_patches: dict[str, str] | None = None,
) -> tuple[BundleArtifact, RepoHygieneReport]:
    """Create a Phase-2 verified native git bundle + env manifest + redacted dirty patches."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    hygiene = scan_repo_hygiene(repo_root, max_blob_mb=max_blob_mb)

    with tempfile.TemporaryDirectory(prefix="pittari-repo-") as tmpdir:
        tmp = Path(tmpdir)
        bundle_file = tmp / "repo.bundle"

        r = subprocess.run(
            ["git", "-C", repo_root, "bundle", "create", str(bundle_file), "--all"],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if r.returncode != 0:
            raise RuntimeError(f"git bundle create failed for {repo_root}: {r.stderr.strip()}")

        v = subprocess.run(
            ["git", "-C", repo_root, "bundle", "verify", str(bundle_file)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        hygiene.verified = v.returncode == 0
        if not hygiene.verified:
            raise RuntimeError(f"git bundle verify failed for {repo_root}: {v.stderr.strip()}")

        env_manifest = _detect_env_manifest(repo_root)
        repo_info = vcs.inspect_repo(repo_root)
        snap = vcs.snapshot_working_tree(repo_root)

        manifest = {
            "format": "pittari-repo-bundle",
            "schemaVersion": schema.SCHEMA_VERSION,
            "cliVersion": __version__,
            "createdAt": dt.datetime.now(dt.timezone.utc).isoformat(),
            "repoFingerprint": repo_fingerprint,
            "displayName": repo_info["display_name"],
            "normalizedRemote": repo_info["normalized_remote"],
            "primaryLanguage": repo_info["primary_language"],
            "totalCommits": hygiene.total_commits,
            "bundleSha256": _sha256_file(bundle_file),
            "bundleSizeBytes": bundle_file.stat().st_size,
            "bundleVerified": hygiene.verified,
            "hygiene": {
                "sensitiveFilesFound": hygiene.sensitive_files_found,
                "largeBlobsFound": hygiene.large_blobs_found,
            },
            "environment": env_manifest,
        }

        cctx = zstd.ZstdCompressor(level=6)
        with open(output_path, "wb") as raw_out:
            with cctx.stream_writer(raw_out) as zout:
                with tarfile.open(fileobj=zout, mode="w|") as tar:
                    for name, payload in (
                        ("repo_manifest.json", json.dumps(manifest, indent=2).encode("utf-8")),
                        ("env_manifest.json", json.dumps(env_manifest, indent=2).encode("utf-8")),
                    ):
                        ti = tarfile.TarInfo(name=name)
                        ti.size = len(payload)
                        tar.addfile(ti, io.BytesIO(payload))

                    tar.add(bundle_file, arcname="repo.bundle")

                    # Include redacted current dirty diff if any
                    patches = dict(extra_patches or {})
                    if snap and snap.get("diff"):
                        patches["working_tree_head.patch"] = redact_text(snap["diff"]) or ""
                    for pname, pcontent in patches.items():
                        b = pcontent.encode("utf-8")
                        ti = tarfile.TarInfo(name=f"patches/{pname}")
                        ti.size = len(b)
                        tar.addfile(ti, io.BytesIO(b))

    return (
        BundleArtifact(
            path=output_path,
            sha256=_sha256_file(output_path),
            size_bytes=output_path.stat().st_size,
            manifest=manifest,
        ),
        hygiene,
    )
