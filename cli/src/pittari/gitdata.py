"""A task's code, read from the checkout its session ran in.

For each task: the commit the session started from, the commit it ended on, and the
commits in between. The history goes as a git bundle with one ref per task, and
changes nobody committed go as a patch. Secrets are taken out of both. For the history
that means a copy with the commits rewritten, so a commit that held a secret, and every
commit after it, has a different id in the bundle than in the checkout.

The person's repo is never changed: the bundle is made in throwaway repos, the first of
which borrows the checkout's objects.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

from . import criteria, scrub

# Commits made a little after the session's last message still belong to it.
GRACE = dt.timedelta(minutes=10)
MAX_COMMITS = 500
# Uncommitted files: the most that go, and the largest one.
MAX_CHANGED_FILES = 500
MAX_CHANGED_FILE_BYTES = 1024 * 1024
# How much of the history is read for secrets. Larger files are rarely written by hand.
MAX_SCAN_BLOB_BYTES = 1024 * 1024
MAX_SCAN_BYTES = 256 * 1024 * 1024
# The most text a history can hold and still have its secrets removed. Past this it doesn't go.
MAX_CLEAN_BYTES = 1024 * 1024 * 1024
REWRITE_TIMEOUT_S = 1800
# Why a repo's history isn't in the upload.
HAS_SECRETS = "secrets"  # it holds secrets that couldn't be taken out
TOO_LARGE = "large"

_REFLOG_TIME = re.compile(r"@\{(\d+)\}$")


@dataclass
class TaskCode:
    root: str
    base: str | None  # where the session started; None when the repo had no commits yet
    end: str | None  # where it ended; None when it never had a commit
    commits: list[str] = field(default_factory=list)  # base..end, oldest first
    current: bool = False  # the checkout is still on `end`, so its uncommitted changes may be the task's


@dataclass
class History:
    """A repo's history as it goes in an upload."""

    path: Path | None = None  # the git bundle, or None when the history doesn't go
    removed: int = 0  # secrets taken out of it
    paths: list[str] = field(default_factory=list)  # the files they were in
    # Commits whose id changed because a secret was taken out of them or of one before them:
    # the id in the checkout -> the id in the bundle.
    renamed: dict[str, str] = field(default_factory=dict)
    left_out: str = ""  # HAS_SECRETS or TOO_LARGE when there is no bundle for that reason


@dataclass
class HistoryScan:
    secrets: int = 0
    paths: list[str] = field(default_factory=list)  # files in the history with a secret in some version
    complete: bool = True  # False when the history was too large to read all of


def _git(root: str, *args: str, timeout: float = 60, data: bytes | None = None, env: dict | None = None) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            ["git", "-C", root, *args],
            input=data,
            capture_output=True,
            timeout=timeout,
            stdin=None if data is not None else subprocess.DEVNULL,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _out(root: str, *args: str, timeout: float = 60, env: dict | None = None) -> str | None:
    r = _git(root, *args, timeout=timeout, env=env)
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


def task_code(root: str, started: dt.datetime | None, ended: dt.datetime | None, to_head: bool = False) -> TaskCode:
    """Where a task's code starts and ends. With `to_head`, it ends where the checkout is now, not where the session left it.

    A buyer's request is checked against the code as it is, so work done after the session counts.
    """
    head = _out(root, "rev-parse", "--verify", "-q", "HEAD")
    if not head:
        return TaskCode(root, None, None)
    reflog = _reflog(root)
    base = head_at(root, started, reflog) if started else None
    end = head if to_head else ((head_at(root, ended + GRACE, reflog) if ended else None) or head)
    span = f"{base}..{end}" if base else end
    listed = _out(root, "rev-list", "--reverse", span) or ""
    commits = listed.split()[-MAX_COMMITS:]
    return TaskCode(root, base, end, commits, current=end == head)


def write_history(root: str, refs: dict[str, str], out: Path) -> History:
    """Write a git bundle holding every commit up to each ref's commit, with secrets removed, and nothing else.

    `refs` maps a name to a commit; the bundle gets `refs/tasks/<name>` for each. When a secret
    is found, the bundle holds rewritten commits and `renamed` says which ids changed. A history
    whose secrets can't be removed is left out: it never goes as it is.
    """
    common = _out(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common or not refs:
        return History()
    tmp = Path(tempfile.mkdtemp(prefix="pittari-git-"))
    source, clean = str(tmp / "source"), str(tmp / "clean")
    try:
        if not _ok(_git(str(tmp), "init", "--bare", "-q", source)):
            return History()
        (Path(source) / "objects" / "info" / "alternates").write_text(os.path.join(common, "objects") + "\n")
        shallow = Path(common) / "shallow"
        if shallow.is_file():
            shutil.copyfile(shallow, Path(source) / "shallow")
        for name, sha in refs.items():
            if not _ok(_git(source, "update-ref", f"refs/tasks/{name}", sha)):
                return History()
        history = _without_secrets(source, clean)
        if history is None:
            # The copy couldn't be made. The history still goes if reading it finds nothing to remove.
            scan = scan_history(root, sorted(set(refs.values())))
            if scan.secrets or not scan.complete:
                return History(left_out=HAS_SECRETS if scan.secrets else TOO_LARGE)
            history = History()
        if history.left_out:
            return history
        repo = clean if history.removed else source
        # So a clone of the bundle checks out the first task's last commit.
        if not _ok(_git(repo, "symbolic-ref", "HEAD", f"refs/tasks/{next(iter(refs))}")):
            return History()
        out.parent.mkdir(parents=True, exist_ok=True)
        if _ok(_git(repo, "bundle", "create", "-q", str(out), "--all", timeout=1800)) and out.is_file():
            history.path = out
            return history
        return History()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class _TooLarge(Exception):
    pass


def _without_secrets(source: str, clean: str) -> History | None:
    """Copy the repo at `source` into a new one at `clean`, taking secrets out of every file and message.

    Git writes the history out as a stream, `_clean_stream` edits it on the way, and git reads it
    back in. None when git couldn't do that. With nothing removed, `clean` is left unused.
    """
    marks = Path(clean) / "pittari-marks"
    # Newer gits stop at a signed commit unless told what to do with the signature; older ones don't know the flag.
    for extra in (["--signed-commits=strip"], []):
        shutil.rmtree(clean, ignore_errors=True)
        if not _ok(_git(os.path.dirname(clean), "init", "--bare", "-q", clean)):
            return None
        export = ["git", "-C", source, "fast-export", "--all", "--show-original-ids", "--reencode=yes", "--signed-tags=strip", "--tag-of-filtered-object=drop", *extra]
        load = ["git", "-C", clean, "fast-import", "--quiet", "--force", f"--export-marks={marks}"]
        try:
            with (
                subprocess.Popen(export, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as reader,
                subprocess.Popen(load, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as writer,
            ):
                killer = threading.Timer(REWRITE_TIMEOUT_S, lambda: (reader.kill(), writer.kill()))
                killer.start()
                try:
                    history, commits = _clean_stream(reader.stdout, writer.stdin)
                    writer.stdin.close()
                except _TooLarge:
                    reader.kill()
                    writer.kill()
                    return History(left_out=TOO_LARGE)
                except (OSError, ValueError):
                    reader.kill()
                    writer.kill()
                    continue
                finally:
                    killer.cancel()
        except OSError:
            return None
        if reader.returncode or writer.returncode:
            continue
        if history.removed:
            try:
                new = dict(line.split() for line in marks.read_text().splitlines() if line.strip())
            except (OSError, ValueError):
                return None
            history.renamed = {old: new[mark] for mark, old in commits.items() if mark in new and new[mark] != old}
        return history
    return None


def _clean_stream(src, dst) -> tuple[History, dict[str, str]]:
    """Pass a `git fast-export` stream on with secrets removed from file contents and commit messages.

    Returns what was removed, and each commit's mark with the id it had. Files that aren't text, or
    are larger than anyone writes by hand, go through as they are.
    """
    history, commits = History(), {}
    kind, mark, checked = b"", b"", 0
    changed: set[bytes] = set()  # the marks of the files a secret was taken out of
    hits: set[str] = set()
    for line in iter(src.readline, b""):
        if line.startswith(b"data "):
            size = int(line[5:])
            body = src.read(size)
            if len(body) != size:
                raise ValueError("The stream ended early.")
            if size <= MAX_SCAN_BLOB_BYTES and b"\0" not in body[:8192]:
                checked += size
                if checked > MAX_CLEAN_BYTES:
                    raise _TooLarge
                found: dict[str, int] = {}
                # Bytes that aren't UTF-8 come back out exactly as they went in.
                text = scrub.clean_text(body.decode("utf-8", "surrogateescape"), found)
                if found:
                    body = text.encode("utf-8", "surrogateescape")
                    history.removed += sum(found.values())
                    if kind == b"blob":
                        changed.add(mark)
            dst.write(b"data %d\n" % len(body))
            dst.write(body)
            continue
        word = line.split(b" ", 1)[0].strip()
        if word in (b"blob", b"commit", b"tag", b"reset"):
            kind, mark = word, b""
        elif word == b"mark":
            mark = line[5:].strip()
        elif word == b"original-oid" and kind == b"commit" and mark:
            commits[mark.decode()] = line.split()[1].decode()
        elif word == b"M" and changed:
            parts = line.rstrip(b"\n").split(b" ", 3)
            if len(parts) == 4 and parts[2] in changed:
                hits.add(parts[3].decode("utf-8", "replace").strip('"'))
        dst.write(line)
    history.paths = sorted(hits)
    return history, commits


def _ok(r: subprocess.CompletedProcess | None) -> bool:
    return bool(r) and r.returncode == 0


def changes(root: str) -> tuple[str, int, int]:
    """What isn't committed, as a patch with secrets removed. Returns (patch, files, secrets removed).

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
        return "", 0, 0
    found: dict[str, int] = {}
    return _clean_patch(text, found), files, sum(found.values())


def _clean_patch(text: str, found: dict[str, int]) -> str:
    """A patch with secrets removed. Each changed line is also read without its + or -, which can hide where a secret starts."""
    lines = scrub.clean_text(text, found).split("\n")
    for i, line in enumerate(lines):
        if line[:1] in ("+", "-") and not line.startswith(("+++", "---")):
            lines[i] = line[0] + scrub.clean_text(line[1:], found)
    return "\n".join(lines)


def write_changes(root: str, out: Path) -> tuple[int, int]:
    """Write what isn't committed as a patch, with secrets removed. Returns (files, secrets removed)."""
    text, files, removed = changes(root)
    if not text:
        return 0, 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return files, removed


# --- a view of the code, for judging a buyer's criteria -------------------------------

# How much of a diff is read before it is cut down to what a judge is shown (`criteria.CODE_CHARS`).
MAX_VIEW_BYTES = 2 * 1024 * 1024
_SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")


def is_commit_id(value) -> bool:
    """True for a full commit id. Anything else must never reach git as an argument."""
    return isinstance(value, str) and bool(_SHA.match(value))


def _head_of(root: str, args: list[str], limit: int, timeout: float = 120, env: dict | None = None) -> tuple[str, bool]:
    """The first `limit` bytes git prints, and whether there was more. A diff can be far larger than anyone reads."""
    try:
        with subprocess.Popen(["git", "-C", root, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env) as proc:
            killer = threading.Timer(timeout, proc.kill)
            killer.start()
            try:
                data = proc.stdout.read(limit + 1)
            finally:
                killer.cancel()
                proc.kill()
    except (OSError, subprocess.SubprocessError):
        return "", False
    return data[:limit].decode("utf-8", "replace"), len(data) > limit


def code_view(root: str, base: str | None, end: str | None, uncommitted: str = "", env: dict | None = None) -> criteria.Code | None:
    """The code a judge is shown: the files at `end`, and what changed from `base` to `end`. Secrets are removed.

    `root` is a checkout or a bare repo; nothing is checked out or changed. `base` and `end` are
    full commit ids. With no `base`, or one the repo doesn't hold, everything at `end` counts as
    changed. None when there is no `end`. `env` is the environment git runs in.
    """
    if not is_commit_id(end) or (base is not None and not is_commit_id(base)):
        return None
    if not _ok(_git(root, "cat-file", "-e", f"{end}^{{commit}}", env=env)):
        return None
    if base is None or not _ok(_git(root, "cat-file", "-e", f"{base}^{{commit}}", env=env)):
        base = _out(root, "hash-object", "-t", "tree", os.devnull, env=env)  # the empty tree
        if not base:
            return None
    listed, more = _head_of(root, ["ls-tree", "-r", "--name-only", "-z", end], MAX_VIEW_BYTES, env=env)
    files = [name for name in listed.split("\0") if name]
    if more:
        files = files[:-1]  # the last name may be half of one
    diff, more = _head_of(root, ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", base, end, "--"], MAX_VIEW_BYTES, env=env)
    if more:
        diff = diff[: diff.rfind("\n") + 1] + "[cut: the rest of the changes]\n"
    return criteria.Code(files=files, diff=scrub.clean_text(diff), uncommitted=uncommitted)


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
