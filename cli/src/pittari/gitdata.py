"""A task's code, read from the checkout its session ran in.

For each task: the commit the session started from, the commit it ended on, and the
commits in between. The history goes as a git bundle with one ref per task, and
changes nobody committed go as a patch. Git history can't have secrets taken out
without rewriting every commit after them, so `scan_history` only finds them, and the
person decides whether to send it.

The person's repo is never changed: the bundle is made in a throwaway repo that
borrows the checkout's objects.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import scrub

# Commits made a little after the session's last message still belong to it.
GRACE = dt.timedelta(minutes=10)
MAX_COMMITS = 500
# Uncommitted files: the most that go, and the largest one.
MAX_CHANGED_FILES = 500
MAX_CHANGED_FILE_BYTES = 1024 * 1024
# How much of the history is read for secrets. Larger files are rarely written by hand.
MAX_SCAN_BLOB_BYTES = 1024 * 1024
MAX_SCAN_BYTES = 256 * 1024 * 1024

_REFLOG_TIME = re.compile(r"@\{(\d+)\}$")


@dataclass
class TaskCode:
    root: str
    base: str | None  # where the session started; None when the repo had no commits yet
    end: str | None  # where it ended; None when it never had a commit
    commits: list[str] = field(default_factory=list)  # base..end, oldest first
    current: bool = False  # the checkout is still on `end`, so its uncommitted changes may be the task's


@dataclass
class HistoryScan:
    secrets: int = 0
    paths: list[str] = field(default_factory=list)  # files in the history with a secret in some version
    complete: bool = True  # False when the history was too large to read all of


def _git(root: str, *args: str, timeout: float = 60, data: bytes | None = None) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            ["git", "-C", root, *args],
            input=data,
            capture_output=True,
            timeout=timeout,
            stdin=None if data is not None else subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _out(root: str, *args: str, timeout: float = 60) -> str | None:
    r = _git(root, *args, timeout=timeout)
    return r.stdout.decode("utf-8", "replace").strip() if r and r.returncode == 0 else None


def _reflog(root: str) -> list[tuple[int, str]]:
    """Where HEAD pointed and since when, newest first. Git keeps 90 days of it by default."""
    text = _out(root, "reflog", "show", "--date=unix", "--format=%H%x09%gd", "HEAD") or ""
    entries = []
    for line in text.splitlines():
        sha, _, ref = line.partition("\t")
        if m := _REFLOG_TIME.search(ref):
            entries.append((int(m.group(1)), sha))
    return entries


def head_at(root: str, when: dt.datetime, reflog: list[tuple[int, str]] | None = None) -> str | None:
    """The commit the checkout was on at `when`."""
    reflog = _reflog(root) if reflog is None else reflog
    ts = int(when.timestamp())
    for at, sha in reflog:
        if at <= ts:
            return sha
    # No record that old: the newest commit on the current branch made by then.
    return _out(root, "rev-list", "-1", f"--before={ts}", "HEAD") or None


def task_code(root: str, started: dt.datetime | None, ended: dt.datetime | None) -> TaskCode:
    head = _out(root, "rev-parse", "--verify", "-q", "HEAD")
    if not head:
        return TaskCode(root, None, None)
    reflog = _reflog(root)
    base = head_at(root, started, reflog) if started else None
    end = (head_at(root, ended + GRACE, reflog) if ended else None) or head
    span = f"{base}..{end}" if base else end
    listed = _out(root, "rev-list", "--reverse", span) or ""
    commits = listed.split()[-MAX_COMMITS:]
    return TaskCode(root, base, end, commits, current=end == head)


def write_history(root: str, refs: dict[str, str], out: Path) -> bool:
    """Write a git bundle holding every commit up to each ref's commit, and nothing else.

    `refs` maps a name to a commit; the bundle gets `refs/tasks/<name>` for each.
    """
    common = _out(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common or not refs:
        return False
    tmp = tempfile.mkdtemp(prefix="pittari-git-")
    try:
        if not _ok(_git(tmp, "init", "--bare", "-q")):
            return False
        (Path(tmp) / "objects" / "info" / "alternates").write_text(os.path.join(common, "objects") + "\n")
        shallow = Path(common) / "shallow"
        if shallow.is_file():
            shutil.copyfile(shallow, Path(tmp) / "shallow")
        for name, sha in refs.items():
            if not _ok(_git(tmp, "update-ref", f"refs/tasks/{name}", sha)):
                return False
        # So a clone of the bundle checks out the first task's last commit.
        if not _ok(_git(tmp, "symbolic-ref", "HEAD", f"refs/tasks/{next(iter(refs))}")):
            return False
        out.parent.mkdir(parents=True, exist_ok=True)
        return _ok(_git(tmp, "bundle", "create", "-q", str(out), "--all", timeout=1800)) and out.is_file()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _ok(r: subprocess.CompletedProcess | None) -> bool:
    return bool(r) and r.returncode == 0


def write_changes(root: str, out: Path) -> tuple[int, int]:
    """Write what isn't committed as a patch, with secrets removed. Returns (files, secrets removed).

    Files git ignores stay out, and so do binary files: the patch says only that they changed.
    """
    pieces: list[str] = []
    tracked = _git(root, "diff", "HEAD", "--no-color", "--no-ext-diff", "--no-textconv")
    if _ok(tracked):
        pieces.append(tracked.stdout.decode("utf-8", "replace"))
    files = len([n for n in (_out(root, "diff", "HEAD", "--name-only") or "").splitlines() if n])
    listed = _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    untracked = [p for p in (listed.stdout.decode("utf-8", "replace").split("\0") if _ok(listed) else []) if p]
    for path in untracked[:MAX_CHANGED_FILES]:
        full = os.path.join(root, path)
        if os.path.islink(full) or not os.path.isfile(full) or os.path.getsize(full) > MAX_CHANGED_FILE_BYTES:
            continue
        r = _git(root, "diff", "--no-index", "--no-color", "--", os.devnull, path)
        if r and r.returncode == 1 and r.stdout:  # 1 means the files differ
            pieces.append(r.stdout.decode("utf-8", "replace"))
            files += 1
    text = "".join(pieces)
    if not text.strip():
        return 0, 0
    found: dict[str, int] = {}
    text = scrub.clean_text(text, found)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return files, sum(found.values())


def scan_history(root: str, ends: list[str]) -> HistoryScan:
    """Look for secrets in every version of every file up to these commits. Changes nothing."""
    scan = HistoryScan()
    listed = _git(root, "rev-list", "--objects", *ends, timeout=600)
    if not _ok(listed):
        scan.complete = False
        return scan
    paths: dict[str, str] = {}
    for line in listed.stdout.decode("utf-8", "replace").splitlines():
        sha, _, path = line.partition(" ")
        if path:
            paths.setdefault(sha, path)
    if not paths:
        return scan
    checked = _git(root, "cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)", data="\n".join(paths).encode(), timeout=600)
    if not _ok(checked):
        scan.complete = False
        return scan
    blobs, total = [], 0
    for line in checked.stdout.decode().splitlines():
        sha, kind, size = (line.split() + ["", ""])[:3]
        if kind != "blob" or not size.isdigit():
            continue
        if int(size) > MAX_SCAN_BLOB_BYTES:
            continue
        if total + int(size) > MAX_SCAN_BYTES:
            scan.complete = False
            break
        blobs.append(sha)
        total += int(size)
    if not blobs:
        return scan
    read = _git(root, "cat-file", "--batch", data="\n".join(blobs).encode(), timeout=1800)
    if not _ok(read):
        scan.complete = False
        return scan
    data, at, hits = read.stdout, 0, set()
    while at < len(data):
        newline = data.index(b"\n", at)
        sha, _, size = data[at:newline].decode().split(" ")
        start = newline + 1
        body = data[start : start + int(size)]
        at = start + int(size) + 1
        if b"\0" in body[:8192]:
            continue
        found: dict[str, int] = {}
        scrub.clean_text(body.decode("utf-8", "replace"), found)
        if found:
            scan.secrets += sum(found.values())
            hits.add(paths[sha])
    scan.paths = sorted(hits)
    return scan
