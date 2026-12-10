"""Write sessions to a `.surrender.tar.zst` bundle: Parquet tables plus a manifest.

Rows are written in batches as sessions arrive, so a large history never has to
fit in memory.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import zstandard as zstd

from . import __version__, estimate, schema
from .collector import CollectionResult

# Flush buffered rows once they hold roughly this many characters of text.
_FLUSH_CHARS = 16 * 1024 * 1024


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class BundleArtifact:
    path: Path
    sha256: str
    size_bytes: int
    manifest: dict


class _Table:
    """One Parquet file written a batch at a time."""

    def __init__(self, path: Path, sch: pa.Schema):
        self.path = path
        self.schema = sch
        self.rows = 0
        self._buffer: list[dict] = []
        self._writer = pq.ParquetWriter(path, sch, compression="zstd")

    def add(self, rows: list[dict]) -> None:
        self._buffer.extend(rows)

    def flush(self) -> None:
        if self._buffer:
            names = self.schema.names
            batch = [{k: r.get(k) for k in names} for r in self._buffer]
            self._writer.write_table(pa.Table.from_pylist(batch, schema=self.schema))
            self.rows += len(batch)
            self._buffer = []

    def close(self) -> None:
        self.flush()
        self._writer.close()


class TraceBundleWriter:
    """A collector sink. Call `finish` once collection is done to get the bundle."""

    def __init__(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="surrender-pkg-"))
        self._tables = {
            "sessions.parquet": _Table(self._tmp / "sessions.parquet", schema.SESSION_SCHEMA),
            "turns.parquet": _Table(self._tmp / "turns.parquet", schema.TURN_SCHEMA),
            "steps.parquet": _Table(self._tmp / "steps.parquet", schema.STEP_SCHEMA),
            "tool_runs.parquet": _Table(self._tmp / "tool_runs.parquet", schema.TOOL_RUN_SCHEMA),
        }
        self._pending_chars = 0

    def write(self, session: dict, turns: list[dict], steps: list[dict], runs: list[dict]) -> None:
        self._tables["sessions.parquet"].add([session])
        self._tables["turns.parquet"].add(turns)
        self._tables["steps.parquet"].add(steps)
        self._tables["tool_runs.parquet"].add(runs)
        self._pending_chars += int(session.get("content_tokens") or 0) * estimate.CHARS_PER_TOKEN
        if self._pending_chars >= _FLUSH_CHARS:
            for t in self._tables.values():
                t.flush()
            self._pending_chars = 0

    def abort(self) -> None:
        for t in self._tables.values():
            try:
                t.close()
            except Exception:
                pass
        shutil.rmtree(self._tmp, ignore_errors=True)

    def finish(
        self, result: CollectionResult, output_path: Path, keep: set[tuple[str, str]] | None = None
    ) -> BundleArtifact:
        """Write the bundle. `keep` names the (tool, session id) pairs to include; None keeps all."""
        try:
            return self._finish(result, output_path, keep)
        finally:
            shutil.rmtree(self._tmp, ignore_errors=True)

    def _finish(self, result: CollectionResult, output_path: Path, keep: set[tuple[str, str]] | None) -> BundleArtifact:
        for t in self._tables.values():
            t.close()
            if keep is not None:
                t.rows = _keep_sessions(t.path, t.schema, keep)
        repos_path = self._tmp / "repos.parquet"
        pq.write_table(pa.Table.from_pylist(result.repos, schema=schema.REPO_SCHEMA), repos_path, compression="zstd")

        files = {name: t.path for name, t in self._tables.items()}
        files["repos.parquet"] = repos_path
        rows = {name: t.rows for name, t in self._tables.items()}
        rows["repos.parquet"] = len(result.repos)
        checksums = {
            name: {"sha256": sha256_file(p), "sizeBytes": p.stat().st_size, "rows": rows[name]}
            for name, p in files.items()
        }

        manifest = build_manifest(result)
        manifest["files"] = checksums
        manifest_path = self._tmp / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        # Sessions are private: the bundle is readable by its owner only.
        fd = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as raw_out:
            with zstd.ZstdCompressor(level=6).stream_writer(raw_out) as zout:
                with tarfile.open(fileobj=zout, mode="w|") as tar:
                    tar.add(manifest_path, arcname="manifest.json")
                    for name, p in files.items():
                        tar.add(p, arcname=name)
        os.chmod(output_path, 0o600)

        return BundleArtifact(
            path=output_path,
            sha256=sha256_file(output_path),
            size_bytes=output_path.stat().st_size,
            manifest=manifest,
        )


def _keep_sessions(path: Path, sch: pa.Schema, keep: set[tuple[str, str]]) -> int:
    """Rewrite one table with only the rows of the sessions in `keep`. Returns the rows left."""
    wanted = pa.array([f"{agent}\x1f{sid}" for agent, sid in keep], pa.string())
    out = path.with_suffix(".kept")
    rows = 0
    source = pq.ParquetFile(path)
    try:
        with pq.ParquetWriter(out, sch, compression="zstd") as writer:
            for batch in source.iter_batches(batch_size=20_000):
                key = pc.binary_join_element_wise(batch["agent"], batch["session_id"], "\x1f")
                table = pa.Table.from_batches([batch.filter(pc.is_in(key, value_set=wanted))], schema=sch)
                rows += table.num_rows
                writer.write_table(table)
    finally:
        source.close()
    os.replace(out, path)
    return rows


def build_manifest(result: CollectionResult) -> dict:
    """The summary sent with an upload and shown on the claim page. Counts only, no session text."""
    return {
        "format": "surrender-trace-bundle",
        "schemaVersion": schema.SCHEMA_VERSION,
        "cliVersion": __version__,
        "createdAt": dt.datetime.now(dt.timezone.utc).isoformat(),
        "sessionCount": sum(result.agent_counts.values()),
        "subagentSessionCount": sum(result.subagent_counts.values()),
        "turnCount": result.turn_count,
        "stepCount": result.step_count,
        "toolRunCount": result.tool_run_count,
        "projectCount": len(result.projects),
        "repoCount": len(result.repos),
        "tokenCount": result.content_tokens,
        "secretsRemoved": result.secrets_removed,
        "agents": sorted(a for a, n in result.agent_counts.items() if n > 0),
        "agentCounts": {a: n for a, n in result.agent_counts.items() if n > 0},
        # Every session is in exactly one project. A folder's path stays out: only its name is here.
        "projects": [
            {
                "id": p["id"],
                "name": p["name"],
                "remote": p["remote"],
                "onGitHub": p["on_github"],
                "sessionCount": p["session_count"],
                "tokenCount": p["content_tokens"],
            }
            for p in result.projects
        ],
        "repos": [
            {
                "repoFingerprint": r["repo_fingerprint"],
                "displayName": r["display_name"],
                "normalizedRemote": r["normalized_remote"],
                "host": r["host"],
                "onGitHub": r["on_github"],
                "sessionCount": r["session_count"],
                "turnCount": r["turn_count"],
                "correctionTurnCount": r["correction_turn_count"],
                "agentsUsed": r["agents_used"],
                "tokenCount": r["content_tokens"],
            }
            for r in result.repos
        ],
    }
