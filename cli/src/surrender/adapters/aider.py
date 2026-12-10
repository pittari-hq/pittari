"""Aider adapter: reads the ``.aider.chat.history.md`` file Aider keeps in each repository.

Format, checked against the Aider source (Aider-AI/aider v0.86.2: ``aider/io.py``
``append_chat_history`` / ``user_input`` / ``ai_output`` / ``tool_output``, ``aider/utils.py``
``split_chat_history_markdown``, ``aider/args.py``, ``aider/coders/base_coder.py``):

* The file sits at the git root (or the working directory when there is no repository) and is
  append-only. ``--chat-history-file`` / ``AIDER_CHAT_HISTORY_FILE`` can move it.
* Every launch appends ``# aider chat started at YYYY-MM-DD HH:MM:SS`` (local time, no zone).
  There are no session ids.
* What the user typed is written with ``#### `` in front of *every* line, so a multi-line prompt
  is a run of consecutive ``#### `` lines. Aider's own messages (version, model, token counts,
  confirmations, applied edits) are ``> `` lines. Everything else is the model's reply.
* Aider ends each ``#### `` and ``> `` line it writes with two spaces (a markdown line break).
  A reply that merely contains a level-4 heading or a block quote does not, which is how the
  two are told apart here (unless the file has lost its trailing spaces altogether).
* The only timestamps are the session headers. ``.aider.input.history`` next to the chat history
  stamps each typed input (prompt_toolkit ``FileHistory``: ``# <datetime>`` then ``+line`` rows);
  when a prompt is found there its time is used.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
import os
import re
import shutil
import time
from collections import deque
from pathlib import Path
from typing import Iterable, Iterator

from .. import schema as S
from .base import Adapter, Parsed, Source, file_fingerprint

log = logging.getLogger(__name__)

HISTORY_NAME = ".aider.chat.history.md"
INPUT_HISTORY_NAME = ".aider.input.history"

_SESSION_HEADER = re.compile(r"^# aider chat started at[ \t]+(.+?)[ \t]*$", re.M)
_MARKED_INPUT = re.compile(r"^#### .*  \r?$", re.M)
_VERSION = re.compile(r"^Aider v(\S+)")
_MODEL = re.compile(r"^(?:Main model|Model): (\S+)")
_NUM = r"([\d.,]+k?)"
_TOKENS = re.compile(rf"^Tokens: {_NUM} sent(?:, {_NUM} cache write)?(?:, {_NUM} cache hit)?, {_NUM} received")
_CONFIRM = re.compile(r"\(Y\)es/\(N\)o.*\[(?:Yes|No)\]: ?\w*$")
# Slash commands that send their argument to the model; the rest only steer Aider itself.
_PROMPT_COMMANDS = ("/ask", "/code", "/architect", "/context")

# Directory names never worth descending into when looking for repositories.
_SKIP_DIRS = frozenset(
    {
        "node_modules", "Library", "Applications", "Pictures", "Music", "Movies", "Public",
        "venv", "env", "__pycache__", "site-packages", "miniconda3", "anaconda3", "miniforge3",
        "AppData", "Windows", "Program Files", "Program Files (x86)", "ProgramData",
        "proc", "sys", "dev", "System", "Volumes", "snap", "lost+found",
    }
)  # fmt: skip
DEFAULT_SEARCH_DEPTH = 6
DEFAULT_SEARCH_SECONDS = 8.0


def aider_search_roots() -> list[Path]:
    """Directories searched for history files. ``AIDER_SEARCH_DIRS`` replaces the defaults."""
    if env := os.environ.get("AIDER_SEARCH_DIRS"):
        return [Path(p).expanduser() for p in env.split(os.pathsep) if p.strip()]
    home, cwd = Path.home(), Path.cwd()
    # the current directory too, unless searching it would mean walking everything above home
    return [home] if cwd == home or cwd in home.parents else [cwd, home]


def _env_number(name: str, default: float) -> float:
    try:
        return float(os.environ[name])
    except (KeyError, ValueError):
        return default


def _aider_is_used() -> bool:
    """Whether this computer shows any sign of Aider: the command, its settings or its data."""
    if os.environ.get("AIDER_SEARCH_DIRS") or shutil.which("aider"):
        return True
    try:
        return any(Path.home().glob(".aider*"))
    except OSError:
        return False


def find_history_files(
    roots: Iterable[Path], max_depth: int, deadline: float, *, expected: bool = True
) -> Iterator[Path]:
    """Breadth-first search for chat history files, bounded in depth and time.

    Hidden directories, dependency and system folders and symlinks are skipped. Aider writes the
    file at the repository root, so a directory that is a git repository is not searched deeper
    (the search roots themselves always are).

    Running out of time is reported only if there may be something to miss: Aider is ``expected``
    here, or the search had already found a file.
    """
    queue: deque[tuple[str, int]] = deque((str(root), 0) for root in roots)
    visited: set[str] = set()
    timed_out = False
    while queue:
        if time.monotonic() > deadline:
            timed_out = True
            break
        path, depth = queue.popleft()
        if path in visited:  # overlapping roots
            continue
        visited.add(path)
        subdirs: list[str] = []
        found = is_repo = False
        try:
            with os.scandir(path) as it:
                for entry in it:
                    name = entry.name
                    if name == HISTORY_NAME:
                        found = entry.is_file()
                    elif name == ".git":
                        is_repo = True
                    elif not name.startswith(".") and name not in _SKIP_DIRS:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                subdirs.append(entry.path)
                        except OSError:
                            continue
        except OSError:
            continue
        if found:
            expected = True
            yield Path(path) / HISTORY_NAME
        if depth >= max_depth or (is_repo and depth > 0):
            continue
        queue.extend((d, depth + 1) for d in sorted(subdirs))
    if timed_out and expected:
        log.warning("Some Aider chats may be missing. Set AIDER_SEARCH_DIRS to the folder that holds your repos.")


def _local_naive(value: str) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(value.strip())
    except ValueError:
        return None


def _to_utc(naive: dt.datetime | None) -> dt.datetime | None:
    """Aider writes local wall-clock time; read it in this machine's time zone."""
    if naive is None:
        return None
    try:
        return naive.astimezone(dt.timezone.utc)
    except (ValueError, OverflowError, OSError):
        return naive.replace(tzinfo=dt.timezone.utc)


def _norm(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.split("\n")).strip()


def _read_input_history(path: Path) -> list[tuple[dt.datetime, str]]:
    """(local time, text) for each typed input, oldest first."""
    out: list[tuple[dt.datetime, str]] = []
    stamp: dt.datetime | None = None
    lines: list[str] = []

    def flush() -> None:
        if stamp is not None and lines:
            out.append((stamp, _norm("\n".join(lines))))

    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.rstrip("\n")
                if line.startswith("+"):
                    lines.append(line[1:])
                elif line.startswith("# "):
                    flush()
                    stamp, lines = _local_naive(line[2:]), []
    except OSError:
        return []
    flush()
    return out


def _count(text: str | None) -> int | None:
    """Aider prints rounded counts: ``850``, ``2.4k``, ``12k``."""
    if not text:
        return None
    try:
        t = text.replace(",", "")
        return round(float(t[:-1]) * 1000) if t.endswith("k") else int(float(t))
    except ValueError:
        return None


def _blocks(body: str, strict: bool) -> Iterator[tuple[str, str]]:
    """Split a session body into (role, text) blocks: ``user``, ``tool`` or ``assistant``.

    Mirrors Aider's own ``split_chat_history_markdown``: consecutive ``#### `` lines are one user
    message, consecutive ``> `` lines one block of tool output, anything else is the reply.
    With ``strict`` a marker line must also end with the two spaces Aider appends.
    """
    role: str | None = None
    buf: list[str] = []

    def flush() -> Iterator[tuple[str, str]]:
        text = "\n".join(buf).strip("\n")
        if role and text.strip():
            yield role, text
        buf.clear()

    for line in body.split("\n"):
        line = line.rstrip("\r")
        stripped = line.rstrip()
        marked = line.endswith("  ") or not strict
        if marked and (line.startswith("#### ") or stripped == "####"):
            kind, content = "user", stripped[5:]
        elif marked and (line.startswith("> ") or stripped == ">"):
            kind, content = "tool", stripped[2:]
        elif not stripped and role != "assistant":
            yield from flush()  # a blank line ends a prompt or a run of tool output
            role = None
            continue
        else:
            kind, content = "assistant", line
        if kind != role:
            yield from flush()
            role = kind
        buf.append(content)
    yield from flush()


class Aider(Adapter):
    name = "aider"
    display_name = "Aider"

    def discover(self):
        seen: set[str] = set()
        candidates: list[Path] = []
        if env := os.environ.get("AIDER_CHAT_HISTORY_FILE"):
            candidates.append(Path(env).expanduser())
        roots = [r for r in aider_search_roots() if r.is_dir()]
        if not os.environ.get("AIDER_SEARCH_DIRS"):
            # the repository the command was started in, even if it is outside the home directory
            cwd = Path.cwd()
            candidates += [d / HISTORY_NAME for d in (cwd, *cwd.parents)]
        depth = int(_env_number("AIDER_SEARCH_DEPTH", DEFAULT_SEARCH_DEPTH))
        deadline = time.monotonic() + _env_number("AIDER_SEARCH_SECONDS", DEFAULT_SEARCH_SECONDS)
        expected = _aider_is_used() or any(c.is_file() for c in candidates)
        for cand in (*candidates, *find_history_files(roots, depth, deadline, expected=expected)):
            try:
                if not cand.is_file():
                    continue
                key = os.path.realpath(cand)
            except OSError:
                continue
            if key in seen:
                continue
            seen.add(key)
            yield Source(key=f"{self.name}:{cand}", path=cand, fingerprint=file_fingerprint(cand))

    def parse(self, path: Path) -> list[Parsed]:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        headers = list(_SESSION_HEADER.finditer(text))
        # (header text, body); content before the first header is kept as a session of its own
        chunks: list[tuple[str | None, str]] = []
        if not headers or text[: headers[0].start()].strip():
            chunks.append((None, text[: headers[0].start()] if headers else text))
        for i, m in enumerate(headers):
            end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
            chunks.append((m.group(1), text[m.end() : end]))

        strict = bool(_MARKED_INPUT.search(text))
        typed = _read_input_history(path.parent / INPUT_HISTORY_NAME)
        starts = [_local_naive(h) if h else None for h, _ in chunks]
        resolved = os.path.realpath(path)
        repeats: dict[str, int] = {}
        out: list[Parsed] = []
        for i, (header, body) in enumerate(chunks):
            # Stable id: the file plus the header time (plus a counter for identical headers), so
            # it survives appended sessions and removal of older ones.
            label = header or "no-header"
            n = repeats[label] = repeats.get(label, 0) + 1
            sid = hashlib.sha1(f"{resolved}\0{label}\0{n}".encode()).hexdigest()[:16]
            start = starts[i]
            later = [s for s in starts[i + 1 :] if s and start and s >= start]
            window = [e for e in typed if start and e[0] >= start - dt.timedelta(seconds=5) and (not later or e[0] <= later[0])]
            parsed = self._parse_session(body, _to_utc(start), window, strict)
            if parsed is None:
                continue
            meta, steps = parsed
            meta.update({"agent": self.name, "session_id": f"aider-{sid}", "cwd": str(path.parent), "source_path": str(path)})
            out.append(Parsed(meta=meta, steps=steps))
        return out

    @staticmethod
    def _parse_session(body: str, started: dt.datetime | None, typed: list[tuple[dt.datetime, str]], strict: bool) -> tuple[dict, list[dict]] | None:
        steps: list[dict] = []
        meta: dict = {"started_at": started, "model": None, "agent_version": None}
        model: str | None = None
        ts = started
        cursor = 0  # position in the typed-input list
        last_reply: dict | None = None
        for role, text in _blocks(body, strict):
            if role == "user":
                if text.strip() == "<blank>":
                    continue
                if _CONFIRM.search(text):  # an auto-answered confirmation, logged like input
                    steps.append(S.new_step(timestamp=ts, role="system", kind=S.SYSTEM, text=text))
                    continue
                wanted = _norm(text)
                for j in range(cursor, len(typed)):
                    if typed[j][1] == wanted:
                        ts, cursor = _to_utc(typed[j][0]) or ts, j + 1
                        break
                first = text.lstrip()
                is_command = first.startswith(("/", "!"))
                if is_command:
                    word, _, rest = first.partition(" ")
                    is_command = not (word in _PROMPT_COMMANDS and rest.strip())
                kind = S.USER_COMMAND if is_command else S.USER_MESSAGE
                steps.append(S.new_step(timestamp=ts, role="user", kind=kind, text=text, prompt_source="human"))
            elif role == "assistant":
                last_reply = S.new_step(timestamp=ts, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text.strip(), model=model)
                steps.append(last_reply)
            else:
                for line in text.split("\n"):
                    if m := _VERSION.match(line):
                        meta["agent_version"] = meta["agent_version"] or m.group(1)
                    elif m := _MODEL.match(line):
                        model = m.group(1)
                        meta["model"] = meta["model"] or model
                    elif (m := _TOKENS.match(line)) and last_reply is not None and last_reply["input_tokens"] is None:
                        sent, cache_write, cache_hit, received = (_count(g) for g in m.groups())
                        last_reply.update(input_tokens=sent, output_tokens=received, cache_write_tokens=cache_write, cache_read_tokens=cache_hit)
                steps.append(S.new_step(timestamp=ts, role="system", kind=S.SYSTEM, text=text))
        if not any(s["kind"] in (S.USER_MESSAGE, S.USER_COMMAND) for s in steps):
            return None  # launched and closed without typing anything
        return meta, steps
