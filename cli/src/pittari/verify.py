"""Pittari's own check of an upload: is each task's session the one its definition was made from, and what does it score?

A task definition is its sender's word until this has run. The check opens one uploaded bundle,
finds each task's session in it, confirms the session is the one the definition commits to, and
then does what `pittari quote` did on the seller's computer: the same facts, the same questions,
the same scoring, with Pittari's model answering instead of the seller's agent. For a buyer's
request it also judges the buyer's criteria against the session and the code, with the prompt
`pittari check` uses.

Nothing here reaches a network. `unpack` turns a bundle into a folder, `run` reads that folder,
and the model is whatever `ask` is: a function from a prompt to a reply.

A bundle is untrusted. `unpack` refuses anything that could write outside its folder, the git
history is only ever fetched into an empty bare repo and never checked out, and nothing a bundle
says can raise out of `run`: it becomes that task's `problem`, a sentence for the person who uploaded.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from typing import Callable

import pyarrow.compute as pc
import pyarrow.parquet as pq
import zstandard as zstd

from . import cards, criteria, gitdata, review
from . import rubric as R

REVIEWED_BY = "pittari"
# How many sessions are put to the model at once.
WORKERS = 4

# What a bundle may unpack to. A real one is session text and one repo's history per task.
MAX_UNPACKED_BYTES = 4 * 1024**3
MAX_FILES = 50_000
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
_CHUNK = 1024 * 1024

_CARD_ID = re.compile(r"^tc_[0-9a-f]{24}$")
_REPO = re.compile(r"^[0-9a-f]{16}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")

# What the uploader is told. Short, plain, and nothing about how the check works inside.
NOT_IN_UPLOAD = "This upload doesn't hold this task definition's session."
OTHER_DEFINITION = "This upload was made from a different version of this task definition."
OTHER_SESSION = "The session in this upload isn't the one this task definition was made from."
SESSION_GREW = "This session has more in it than when the task definition was made, so it can't be verified as it is."
NO_PROMPTS = "This session has no messages from a person, so there is nothing to review."
NO_REVIEW = "Pittari couldn't review this session. Upload it again to retry."
UNREADABLE_TASK = "Pittari couldn't read this task's session."
UNREADABLE_BUNDLE = "This upload couldn't be read."
NOT_WHOLE = "This upload didn't arrive whole. Upload it again."
FAILED = "Pittari couldn't check this upload. Upload it again to retry."


class BadBundle(ValueError):
    """A bundle that can't be opened safely. The message is a sentence for the person who uploaded it."""


# --- unpacking ------------------------------------------------------------------


class _Counted:
    """A stream that stops once more than `limit` bytes have come out of it, however small it was compressed."""

    def __init__(self, inner, limit: int) -> None:
        self.inner, self.left = inner, limit

    def read(self, n: int = -1) -> bytes:
        data = self.inner.read(_CHUNK if n is None or n < 0 else n)
        self.left -= len(data)
        if self.left < 0:
            raise BadBundle("This upload unpacks to more than Pittari accepts.")
        return data


def _safe_name(name: str) -> PurePosixPath:
    """A member's path, if it stays inside the folder it is unpacked to."""
    path = PurePosixPath(name)
    parts = path.parts
    if not parts or "\x00" in name or "\\" in name or path.is_absolute() or ".." in parts or ":" in parts[0]:
        raise BadBundle("This upload holds a file with a path Pittari won't unpack.")
    return path


def unpack(bundle: Path, folder: Path, max_bytes: int = MAX_UNPACKED_BYTES, max_files: int = MAX_FILES) -> None:
    """Unpack a `.tar.zst` bundle into `folder`, which must be empty. Raises BadBundle for anything unsafe.

    Only plain files and folders come out. A link, a device or a pipe, an absolute path, a path
    with `..` in it, the same path twice, too many files or too many bytes all stop the unpacking.
    Owners, modes and times in the archive are ignored.
    """
    root = Path(os.path.realpath(folder))
    root.mkdir(parents=True, exist_ok=True)
    files = 0
    try:
        with open(bundle, "rb") as raw, zstd.ZstdDecompressor().stream_reader(raw) as z:
            # The whole decompressed stream is counted, headers and padding too, so nothing in it is free.
            with tarfile.open(fileobj=_Counted(z, max_bytes), mode="r|") as tar:
                for member in tar:
                    path = _safe_name(member.name)
                    if member.isdir():
                        continue  # folders are made as files need them
                    if not member.isreg():
                        raise BadBundle("This upload holds a link or a special file, which Pittari won't unpack.")
                    files += 1
                    if files > max_files:
                        raise BadBundle("This upload holds more files than Pittari accepts.")
                    target = root.joinpath(*path.parts)
                    if os.path.commonpath([root, os.path.realpath(target.parent)]) != str(root):
                        raise BadBundle("This upload holds a file with a path Pittari won't unpack.")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    source = tar.extractfile(member)
                    with open(target, "xb") as out:  # never over a file already unpacked
                        shutil.copyfileobj(source, out, _CHUNK)
    except BadBundle:
        raise
    except (OSError, tarfile.TarError, zstd.ZstdError, EOFError, ValueError) as e:
        raise BadBundle(UNREADABLE_BUNDLE) from e


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def open_bundle(archive: Path, job: dict, folder: Path) -> None:
    """Unpack the bundle a job names into `folder`, once it is known to be the file that was uploaded.

    Its size and SHA-256 have to be the ones the server recorded when the upload was started.
    """
    size, digest = job.get("sizeBytes"), job.get("bundleSha256")
    if not isinstance(digest, str) or not _SHA256.match(digest) or not isinstance(size, int) or isinstance(size, bool):
        raise BadBundle(UNREADABLE_BUNDLE)
    try:
        same = archive.stat().st_size == size and sha256_of(archive) == digest
    except OSError as e:
        raise BadBundle(UNREADABLE_BUNDLE) from e
    if not same:
        raise BadBundle(NOT_WHOLE)
    unpack(archive, folder)


# --- reading an unpacked bundle ---------------------------------------------------


class _Problem(Exception):
    """Why one task couldn't be verified, as a sentence for the uploader."""


class _Bundle:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        manifest = folder / "manifest.json"
        if not manifest.is_file() or manifest.stat().st_size > MAX_MANIFEST_BYTES:
            raise _Problem(UNREADABLE_BUNDLE)
        data = json.loads(manifest.read_text(encoding="utf-8"))
        rows = data.get("tasks") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise _Problem(UNREADABLE_BUNDLE)
        self.rows = {r["id"]: r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str)}
        self.sessions = pq.read_table(folder / "sessions.parquet").to_pylist()

    def session(self, agent: str, session_id: str) -> dict | None:
        return next((s for s in self.sessions if s.get("agent") == agent and str(s.get("session_id")) == session_id), None)

    def steps(self, agent: str, session_id: str) -> list[dict]:
        """One session's steps, in the order they happened. Only its rows are read into memory."""
        table = pq.read_table(self.folder / "steps.parquet", filters=[("agent", "=", agent), ("session_id", "=", session_id)])
        return table.take(pc.sort_indices(table, sort_keys=[("seq", "ascending")])).to_pylist()

    def subagent_work(self, agent: str, session_id: str) -> list[int] | None:
        """What the session's subagents did, added up the way a quote adds it."""
        total: list[int] | None = None
        for s in self.sessions:
            if s.get("agent") != agent or str(s.get("parent_session_id") or "") != session_id:
                continue
            f = cards.facts_of(s, self.steps(agent, str(s["session_id"])))
            total = total or [0, 0, 0, 0, 0, 0]
            for i, n in enumerate((f.lines_added, f.lines_removed, f.files, f.tool_errors, f.recoveries, int(f.tests))):
                total[i] += n
        return total


def _starts_with(steps: list[dict], fingerprint: str) -> bool:
    """True when some earlier part of the session, from its start, is what `fingerprint` commits to."""
    h = hashlib.sha256()
    for s in steps[:-1]:
        row = [s.get("role"), s.get("kind"), s.get("text"), s.get("tool_name"), s.get("tool_input"), s.get("tool_output")]
        h.update(json.dumps(row, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8", "replace"))
        h.update(b"\n")
        if h.copy().hexdigest() == fingerprint:
            return True
    return False


def _session_of(bundle: _Bundle, wanted: dict) -> tuple[dict, dict, list[dict]]:
    """The manifest row, session and steps for one task of the job, once the session is known to be the right one.

    Three things have to agree: the fingerprint Pittari holds for the task definition (the job's),
    the one the upload says it was made for (the manifest's), and the one worked out here from the
    session text in the bundle. The last is the check that counts: the first two are only claims.
    """
    row = bundle.rows.get(wanted["cardId"])
    if row is None or not isinstance(row.get("agent"), str) or not isinstance(row.get("sessionId"), str):
        raise _Problem(NOT_IN_UPLOAD)
    if row.get("fingerprint") != wanted["fingerprint"]:
        raise _Problem(OTHER_DEFINITION)
    session = bundle.session(row["agent"], row["sessionId"])
    if session is None:
        raise _Problem(NOT_IN_UPLOAD)
    steps = bundle.steps(row["agent"], row["sessionId"])
    if cards.fingerprint(steps) != wanted["fingerprint"]:
        raise _Problem(SESSION_GREW if _starts_with(steps, wanted["fingerprint"]) else OTHER_SESSION)
    return row, session, steps


def _findings(bundle: _Bundle, session: dict, steps: list[dict], rub: R.Rubric, ask: Callable[[str], str]) -> dict:
    """What a quote would say about this session, with Pittari's model as the reviewer."""
    outline = review.outline(steps)
    if not outline.prompts:
        raise _Problem(NO_PROMPTS)
    agent, session_id = session["agent"], str(session["session_id"])
    facts = cards.with_subagents(cards.facts_of(session, steps), bundle.subagent_work(agent, session_id))
    try:
        reply = ask(review.prompt(outline, rub))
    except Exception as e:
        raise _Problem(NO_REVIEW) from e
    answered = review.parse(reply, len(outline.prompts) - 1, REVIEWED_BY, review.asked(rub)) if isinstance(reply, str) else None
    if answered is None:
        raise _Problem(NO_REVIEW)
    card = cards.build(facts, answered, rub=rub)
    return {key: card[key] for key in ("work", "scores", "rubric", "counts", "estimate", "reviewedBy")}


# --- the code, for a buyer's criteria ---------------------------------------------


def _git_env(home: str) -> dict:
    """An environment in which git reads no configuration but the repo's own, and asks nobody anything."""
    return {
        "PATH": os.environ.get("PATH") or "/usr/local/bin:/usr/bin:/bin",
        "HOME": home,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        "LC_ALL": "C",
    }


def _code(bundle: _Bundle, row: dict) -> criteria.Code | None:
    """The task's code as a judge is shown it, read from the bundle's git history without checking anything out."""
    card_id, repo = row.get("id"), row.get("repoFingerprint")
    if not (isinstance(card_id, str) and _CARD_ID.match(card_id) and isinstance(repo, str) and _REPO.match(repo)):
        return None
    history = bundle.folder / "code" / repo / "history.bundle"
    if not history.is_file():
        return None
    work = tempfile.mkdtemp(prefix="pittari-verify-git-")
    try:
        env = _git_env(work)
        bare = os.path.join(work, "repo.git")

        def git(*args: str, timeout: float = 600) -> subprocess.CompletedProcess | None:
            try:
                return subprocess.run(["git", *args], capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout, env=env)
            except (OSError, subprocess.SubprocessError):
                return None

        made = git("init", "--bare", "-q", bare)
        if not made or made.returncode != 0:
            return None
        ref = f"refs/tasks/{card_id}"
        fetched = git("-C", bare, "fetch", "-q", "--no-tags", str(history), f"{ref}:{ref}")
        if not fetched or fetched.returncode != 0:
            return None
        found = git("-C", bare, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}")
        end = found.stdout.decode("ascii", "replace").strip() if found and found.returncode == 0 else None
        base = row.get("baseCommit") if gitdata.is_commit_id(row.get("baseCommit")) else None
        uncommitted = ""
        patch = bundle.folder / "code" / repo / "changes.patch"
        if row.get("uncommittedChanges") is True and patch.is_file():
            with open(patch, "rb") as f:
                uncommitted = f.read(gitdata.MAX_VIEW_BYTES).decode("utf-8", "replace")
        return gitdata.code_view(bare, base, end, uncommitted, env=env)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _judge(bundle: _Bundle, row: dict, steps: list[dict], texts: list[str], ask: Callable[[str], str]) -> list[bool | None]:
    """The buyer's criteria against the session and the code. A criterion nobody could judge is None."""
    try:
        reply = ask(criteria.prompt(texts, criteria.evidence(review.outline(steps), _code(bundle, row))))
    except Exception:
        return [None] * len(texts)
    return criteria.parse(reply, len(texts))


# --- the check ------------------------------------------------------------------


def run(folder: Path, job: dict, ask: Callable[[str], str]) -> dict:
    """Check an unpacked bundle against a job and return the report.

    `job` is the server's VerifyJob: `{uploadId, tasks: [{cardId, fingerprint}], request?: {cardId, criteria}}`.
    `ask` puts one prompt to a model and returns its reply; it may be called from several threads
    at once and may raise. The report is the server's VerifyReport. A task that can't be verified
    carries `problem` and no `findings`; a bundle that can't be read at all carries only a top-level `problem`.
    """
    report: dict = {"uploadId": job.get("uploadId")}
    wanted = [
        {"cardId": t["cardId"], "fingerprint": t["fingerprint"]}
        for t in job.get("tasks") or []
        if isinstance(t, dict) and isinstance(t.get("cardId"), str) and isinstance(t.get("fingerprint"), str)
    ]
    try:
        bundle = _Bundle(Path(folder))
    except Exception:
        return {**report, "problem": UNREADABLE_BUNDLE}
    rub = R.bundled()
    request = job.get("request") if isinstance(job.get("request"), dict) else None
    texts = [c for c in (request or {}).get("criteria") or [] if isinstance(c, str)]
    kept: dict[str, tuple[dict, list[dict]]] = {}  # the request's task: its manifest row and steps

    def one(task: dict) -> dict:
        out = dict(task)
        try:
            row, session, steps = _session_of(bundle, task)
            if request and task["cardId"] == request.get("cardId"):
                kept[task["cardId"]] = (row, steps)
            out["findings"] = _findings(bundle, session, steps, rub, ask)
        except _Problem as e:
            out["problem"] = str(e)
        except Exception:
            out["problem"] = UNREADABLE_TASK
        return out

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        report["tasks"] = list(pool.map(one, wanted))
    if request:
        # Judged only against a session known to be the task's own. Otherwise nobody can tell.
        held = kept.get(request.get("cardId"))
        try:
            report["criteria"] = _judge(bundle, held[0], held[1], texts, ask) if held and texts else [None] * len(texts)
        except Exception:
            report["criteria"] = [None] * len(texts)
    return report
