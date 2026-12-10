"""Find build, test, lint, typecheck and EDA commands among a session's tool calls."""

from __future__ import annotations

import json
import os
import re
import shlex

from . import schema as S

_TOOLS: list[tuple[str, str, str, str | None]] = [
    ("pytest", "test", r"pytest|py\.test", None),
    ("go test", "test", r"go", r"test"),
    ("cargo test", "test", r"cargo", r"test|nextest"),
    ("js test", "test", r"npm|pnpm|yarn|bun", r"(?:run )?test\b.*"),
    ("js test", "test", r"jest|vitest|mocha|playwright", None),
    ("ctest", "test", r"ctest", None),
    ("rspec", "test", r"rspec", None),
    ("tsc", "lint", r"tsc", None),
    ("ruff", "lint", r"ruff", None),
    ("eslint", "lint", r"eslint", None),
    ("mypy", "lint", r"mypy|pyright", None),
    ("make", "build", r"g?make", None),
    ("cmake", "build", r"cmake|ninja", None),
    ("cargo build", "build", r"cargo", r"build|check"),
    ("js build", "build", r"npm|pnpm|yarn|bun", r"(?:run )?build\b.*"),
    ("bazel", "build", r"bazel(?:isk)?", r"build|test|run"),
    ("gradle/maven", "build", r"gradlew?|mvn", None),
    ("verilator", "eda", r"verilator(?:_bin)?", None),
    ("vivado", "eda", r"vivado", None),
    ("yosys", "eda", r"yosys", None),
]
_TOOL_RE = [(t, c, re.compile(e), re.compile(sub) if sub else None) for t, c, e, sub in _TOOLS]
_WRAPPERS = {"sudo", "time", "nohup", "env", "exec", "command", "nice", "npx", "bunx", "stdbuf"}
_RUNNERS = {("uv", "run"), ("poetry", "run"), ("pipx", "run"), ("pdm", "run"), ("hatch", "run")}
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_][\w-]*)\1[^\n]*\n.*?\n[ \t]*\2[ \t]*(?=\n|$)", re.S)
_OPERATORS = {"&&", "||", ";", "|", "&", "(", ")", ";;", "|&"}
_EXIT_RE = re.compile(r"(?:exit(?:ed with)?[ _]?code|exit status|returned non-zero exit status)[:=\s]+(-?\d+)", re.I)

_VERSIONS: dict[str, re.Pattern] = {
    "pytest": re.compile(r"pytest-(\d+\.\d+(?:\.\d+)?)"),
    "verilator": re.compile(r"Verilator (\d+\.\d+(?:\.\d+)?)"),
    "vivado": re.compile(r"Vivado v(\d{4}\.\d+(?:\.\d+)?)"),
}


def _simple_commands(cmd: str):
    cmd = _HEREDOC.sub("", cmd).replace("\\\n", " ").replace("$(", " ( ").replace("`", " ; ")
    for line in cmd.splitlines():
        lex = shlex.shlex(line, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        lex.commenters = "#"
        try:
            toks = list(lex)
        except ValueError:
            toks = line.split()
        cur: list[str] = []
        for t in toks + [";"]:
            if t in _OPERATORS or set(t) <= set("&|;()"):
                if cur:
                    i = 0
                    while i < len(cur) and _ASSIGN.match(cur[i]):
                        i += 1
                    yield cur[:i], cur[i:]
                cur = []
            else:
                cur.append(t)


def _programs(argv: list[str]):
    i = 0
    while i < len(argv):
        prog = os.path.basename(argv[i])
        rest = argv[i + 1 :]
        if prog in _WRAPPERS or (prog == "timeout" and rest):
            i += 1
            while i < len(argv) and (
                argv[i].startswith("-") or _ASSIGN.match(argv[i]) or (prog == "timeout" and argv[i][:1].isdigit())
            ):
                i += 1
            continue
        if rest and (prog, rest[0]) in _RUNNERS:
            i += 2
            continue
        if re.fullmatch(r"python[\d.]*", prog) and len(rest) >= 2 and rest[0] == "-m":
            yield rest[1], rest[2:]
            return
        yield prog, rest
        return


def _classify(cmd: str) -> list[tuple[str, str]]:
    tools: list[tuple[str, str]] = []
    for _env, argv in _simple_commands(cmd):
        for prog, rest in _programs(argv):
            for tool, cat, prog_re, sub_re in _TOOL_RE:
                if prog_re.fullmatch(prog) and (
                    sub_re is None
                    or (rest and sub_re.fullmatch(" ".join(rest[:2])))
                    or (rest and sub_re.fullmatch(rest[0]))
                ):
                    tools.append((tool, cat))
    return tools


def _command(tool_input: str | None) -> str | None:
    if not tool_input:
        return None
    try:
        d = json.loads(tool_input)
    except ValueError:
        return None
    if not isinstance(d, dict):
        return None
    v = next((d[k] for k in ("command", "cmd", "CommandLine", "commandLine", "script") if d.get(k)), None)
    if isinstance(v, list) and all(isinstance(x, str) for x in v):
        if len(v) >= 3 and os.path.basename(v[0]) in ("bash", "sh", "zsh") and v[1] in ("-c", "-lc"):
            return v[-1]
        return shlex.join(v)
    return v if isinstance(v, str) else None


def build_tool_runs(session_id: str, agent: str, steps: list[dict], cwd: str | None) -> list[dict]:
    results: dict[str, dict] = {}
    for s in steps:
        if s.get("kind") == S.TOOL_RESULT and s.get("tool_call_id"):
            results.setdefault(s["tool_call_id"], s)
    runs = []
    for s in steps:
        if s.get("kind") != S.TOOL_CALL:
            continue
        cmd = _command(s.get("tool_input"))
        if not cmd:
            continue
        tools = _classify(cmd)
        if not tools:
            continue
        res = results.get(s.get("tool_call_id") or "")
        output = (res or {}).get("tool_output") or ""
        start, end = s.get("timestamp"), (res or {}).get("timestamp")
        cats = [c for _, c in tools]
        category = next((c for c in ("test", "eda", "lint", "build") if c in cats), "build")
        names = list(dict.fromkeys(t for t, _ in tools))
        versions = []
        for t in names:
            if t in _VERSIONS and (m := _VERSIONS[t].search(output)):
                versions.append({"tool": t, "version": m.group(1)})
        exit_m = _EXIT_RE.search(output[-2000:])
        # Unknown stays unknown: only a reported exit code or an error flag sets it.
        exit_code = int(exit_m.group(1)) if exit_m else (1 if (res or {}).get("is_error") else None)
        runs.append(
            {
                "session_id": session_id,
                "agent": agent,
                "turn_index": s.get("turn_index"),
                "seq": s.get("seq"),
                "tool_call_id": s.get("tool_call_id"),
                "started_at": start,
                "ended_at": end,
                "duration_s": (end - start).total_seconds() if start and end else None,
                "category": category,
                "tools": names,
                "tool_versions": versions,
                "command": cmd,
                "cwd": cwd,
                "has_result": res is not None,
                "is_error": bool((res or {}).get("is_error")) or exit_code not in (0, None),
                "exit_code": exit_code,
            }
        )
    return runs
