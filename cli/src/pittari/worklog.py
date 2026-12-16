"""What a session changed: lines, files, commits and languages, read from its tool calls.

Every tool spells an edit differently, so an edit is recognized by the shape of its input
(a file path with old and new text, whole contents, or a patch), not by the tool's name.
Nothing is read from disk or from git.
"""

from __future__ import annotations

import difflib
import json
import os
import re
from dataclasses import dataclass, field

from . import schema as S

_PATH_KEYS = (
    "file_path", "path", "target_file", "filePath", "relativeWorkspacePath", "notebook_path",
    "filename", "TargetFile", "AbsolutePath", "Path", "file", "filepath",
)  # fmt: skip
_OLD_NEW = (
    ("old_string", "new_string"), ("old_str", "new_str"), ("oldText", "newText"), ("old_text", "new_text"),
    ("Target", "Replacement"), ("TargetContent", "ReplacementContent"), ("search", "replace"),
)  # fmt: skip
_CONTENT_KEYS = ("content", "contents", "file_text", "code_edit", "CodeContent", "streamingContent", "new_source", "text")
_PATCH_KEYS = ("patch", "diff", "input", "changes")
_COMMAND_KEYS = ("command", "cmd", "CommandLine", "script")
_EDIT_LISTS = ("edits", "ReplacementChunks", "replacements")

_PATCH_FILE = re.compile(r"^(?:\*\*\* (?:Update|Add|Delete) File: |\+\+\+ (?:b/)?)(?P<path>\S.*?)\s*$")
_PATCH_START = re.compile(r"^(?:\*\*\* Begin Patch|diff --git |--- (?:a/)?\S)", re.M)
_COMMIT = re.compile(r"\bgit\b(?:\s+-\S+(?:\s+\S+)?)*\s+commit\b")
# A command that runs tests, and a file that holds them. Either means a program can check the work.
_TEST_COMMAND = re.compile(
    r"\b(pytest|py\.test|unittest|tox|nox|jest|vitest|mocha|ava|playwright\s+test|cypress\s+run|rspec|phpunit|"
    r"ctest|(?:go|cargo|dotnet|mix|swift|deno|bun|zig|dart|flutter)\s+test|(?:npm|pnpm|yarn)\s+(?:run\s+)?test|"
    r"gradle\w*\s+test|mvn\w*\s+(?:\S+\s+)*test|make\s+(?:test|check))\b"
)
_TEST_FILE = re.compile(r"(?:^|[\\/])(?:tests?|__tests__|spec)[\\/]|(?:^|[\\/_.-])(?:test|spec)[_.-]|[_.-](?:test|spec)s?\.\w+$", re.I)
# Above this many lines on either side, a line-by-line comparison costs more than it tells.
_DIFF_LIMIT = 3000

LANGUAGES = {
    ".py": "Python", ".ts": "TypeScript", ".tsx": "TypeScript", ".mts": "TypeScript", ".js": "JavaScript",
    ".jsx": "JavaScript", ".mjs": "JavaScript", ".go": "Go", ".rs": "Rust", ".java": "Java", ".kt": "Kotlin",
    ".kts": "Kotlin", ".swift": "Swift", ".m": "Objective-C", ".mm": "Objective-C", ".c": "C", ".h": "C",
    ".cc": "C++", ".cpp": "C++", ".cxx": "C++", ".hpp": "C++", ".cs": "C#", ".rb": "Ruby", ".php": "PHP",
    ".scala": "Scala", ".ex": "Elixir", ".exs": "Elixir", ".erl": "Erlang", ".hs": "Haskell", ".ml": "OCaml",
    ".clj": "Clojure", ".lua": "Lua", ".r": "R", ".jl": "Julia", ".dart": "Dart", ".zig": "Zig", ".nim": "Nim",
    ".sh": "Shell", ".bash": "Shell", ".zsh": "Shell", ".ps1": "PowerShell", ".sql": "SQL", ".gd": "GDScript",
    ".sol": "Solidity", ".v": "Verilog", ".sv": "SystemVerilog", ".vhd": "VHDL", ".vhdl": "VHDL",
    ".html": "HTML", ".css": "CSS", ".scss": "CSS", ".vue": "Vue", ".svelte": "Svelte", ".tf": "Terraform",
    ".proto": "Protobuf", ".ipynb": "Jupyter", ".cob": "COBOL", ".cbl": "COBOL", ".f90": "Fortran",
    ".asm": "Assembly", ".s": "Assembly", ".cu": "CUDA", ".glsl": "GLSL", ".wgsl": "WGSL", ".nix": "Nix",
}  # fmt: skip


@dataclass
class Work:
    """Totals for one session."""

    lines_added: int = 0
    lines_removed: int = 0
    files: set[str] = field(default_factory=set)
    commits: int = 0
    lines_by_ext: dict[str, int] = field(default_factory=dict)
    tests: bool = False  # tests were run, or a test file was changed

    @property
    def lines(self) -> int:
        return self.lines_added + self.lines_removed

    def languages(self, limit: int = 3) -> list[str]:
        by_language: dict[str, int] = {}
        for ext, lines in self.lines_by_ext.items():
            if language := LANGUAGES.get(ext):
                by_language[language] = by_language.get(language, 0) + lines
        return sorted(by_language, key=lambda name: (-by_language[name], name))[:limit]


def _lines(text: str) -> list[str]:
    return text.splitlines()


def _compare(old: str, new: str) -> tuple[int, int]:
    """Lines added and removed going from `old` to `new`."""
    a, b = _lines(old), _lines(new)
    if not a:
        return len(b), 0
    if len(a) > _DIFF_LIMIT or len(b) > _DIFF_LIMIT:
        return max(len(b) - len(a), 0), max(len(a) - len(b), 0)
    added = removed = 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ("replace", "delete"):
            removed += i2 - i1
        if tag in ("replace", "insert"):
            added += j2 - j1
    return added, removed


def _patch(text: str) -> list[tuple[str, int, int]]:
    """(path, added, removed) for each file in an apply_patch or unified diff."""
    out: list[list] = []
    for line in text.splitlines():
        if m := _PATCH_FILE.match(line):
            path = m["path"]
            if path != "/dev/null" and not (out and out[-1][0] == path):
                out.append([path, 0, 0])
        elif line.startswith(("---", "***", "@@", "diff --git", "index ")) or not out:
            continue
        elif line.startswith("+"):
            out[-1][1] += 1
        elif line.startswith("-"):
            out[-1][2] += 1
    return [(p, a, r) for p, a, r in out]


def _text(value) -> str | None:
    return value if isinstance(value, str) else None


def _first(d: dict, keys: tuple[str, ...]) -> str | None:
    for k in keys:
        if (v := _text(d.get(k))) is not None:
            return v
    return None


def _edits(tool_input: str | None, written: dict[str, str]) -> tuple[list[tuple[str, int, int]], list[str]]:
    """The file changes and the shell commands in one tool call's input."""
    if not tool_input:
        return [], []
    try:
        d = json.loads(tool_input)
    except ValueError:
        d = tool_input
    if isinstance(d, str):
        return (_patch(d) if _PATCH_START.search(d) else []), [d]
    if not isinstance(d, dict):
        return [], []

    commands = [c for c in (_text(d.get(k)) for k in _COMMAND_KEYS) if c]
    changes: list[tuple[str, int, int]] = []
    for text in commands + [t for t in (_text(d.get(k)) for k in _PATCH_KEYS) if t]:
        if _PATCH_START.search(text):
            changes += _patch(text)
    path = _first(d, _PATH_KEYS)
    if not path or changes:
        return changes, commands

    pairs = [(d.get(old), d.get(new)) for old, new in _OLD_NEW if old in d or new in d]
    for key in _EDIT_LISTS:
        for item in d.get(key) or []:
            if isinstance(item, dict):
                pairs += [(item.get(old), item.get(new)) for old, new in _OLD_NEW if old in item or new in item]
    if pairs:
        added = removed = 0
        for old, new in pairs:
            a, r = _compare(_text(old) or "", _text(new) or "")
            added, removed = added + a, removed + r
        return [(path, added, removed)], commands
    content = _first(d, _CONTENT_KEYS)
    if content is not None:
        # A second write of the same file counts only what changed since the first.
        change = _compare(written.get(path, ""), content)
        written[path] = content
        return [(path, *change)], commands
    return [], commands


def read(steps: list[dict]) -> Work:
    """Add up what a session's successful tool calls changed."""
    failed = {s["tool_call_id"] for s in steps if s["kind"] == S.TOOL_RESULT and s.get("is_error") and s.get("tool_call_id")}
    work = Work()
    written: dict[str, str] = {}
    for s in steps:
        if s["kind"] != S.TOOL_CALL or s.get("tool_call_id") in failed:
            continue
        changes, commands = _edits(s.get("tool_input"), written)
        for path, added, removed in changes:
            work.lines_added += added
            work.lines_removed += removed
            work.files.add(os.path.normpath(path))
            work.tests = work.tests or bool(_TEST_FILE.search(path))
            ext = os.path.splitext(path)[1].lower()
            work.lines_by_ext[ext] = work.lines_by_ext.get(ext, 0) + added + removed
        work.commits += sum(len(_COMMIT.findall(c)) for c in commands)
        work.tests = work.tests or any(_TEST_COMMAND.search(c) for c in commands)
    return work
