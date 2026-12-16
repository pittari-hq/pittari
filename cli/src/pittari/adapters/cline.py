"""Cline, Roo Code and Kilo Code adapters.

The three VS Code extensions share one on-disk task format (Roo Code forked Cline, Kilo Code forked
Roo Code). Checked against the public source:

* Cline ``cline/cline`` v3.89.2 (the last release before the SDK rewrite):
  ``apps/vscode/src/core/storage/disk.ts``, ``core/task/index.ts``, ``core/task/message-state.ts``,
  ``shared/ExtensionMessage.ts``, ``shared/HistoryItem.ts``, ``shared/messages/{content,metrics,constants}.ts``,
  ``core/context/context-tracking/ContextTrackerTypes.ts``, ``core/prompts/responses.ts``,
  ``core/slash-commands/index.ts``.
* Cline v4.1.28 (main at e75f316, Dec 2026): ``sdk/packages/shared/src/storage/paths.ts``,
  ``sdk/packages/shared/src/llms/messages.ts``, ``sdk/packages/shared/src/prompt/format.ts``,
  ``sdk/packages/core/src/services/{session-artifacts,session-data}.ts``,
  ``sdk/packages/core/src/session/{models/session-manifest,models/session-graph}.ts``,
  ``apps/vscode/src/sdk/{legacy-state-reader,sdk-task-history}.ts``.
* Roo Code ``RooCodeInc/Roo-Code`` 3.53.0 (b867ec9): ``src/core/task-persistence/*``,
  ``src/utils/storage.ts``, ``packages/types/src/history.ts``, ``packages/vscode-shim`` (CLI storage),
  ``src/core/environment/getEnvironmentDetails.ts``.
* Kilo Code ``Kilo-Org/kilocode-legacy`` 5.16.2 (ae046ac, the Roo-based extension) and
  ``packages/agent-runtime/src/utils/paths.ts`` (its CLI); ``Kilo-Org/kilocode`` 7.8.44
  ``packages/kilo-vscode/src/legacy-migration/*`` reads the same folders.

Task folder format (all three, every version)::

    <storage>/tasks/<taskId>/api_conversation_history.json   Anthropic-style messages (older: claude_messages.json)
    <storage>/tasks/<taskId>/ui_messages.json                the chat as shown; ``say: api_req_started`` rows
                                                             carry tokensIn/tokensOut/cacheReads/cacheWrites/cost
    <storage>/tasks/<taskId>/task_metadata.json              Cline: model_usage [{ts, model_id, model_provider_id}]
    <storage>/tasks/<taskId>/history_item.json               Roo >= 3.5x: id, parentTaskId, rootTaskId, workspace, mode
    <storage>/state/taskHistory.json                         Cline >= 3.3x: [HistoryItem] with cwdOnTaskInitialization
    <storage>/global-state.json                              Roo / Kilo CLIs: their memento, ``taskHistory`` key

``<storage>`` is the editor's ``User/globalStorage/<extension id>`` folder, a Roo/Kilo
``customStoragePath`` setting, or a CLI folder: ``~/.cline/data`` (Cline CLI, JetBrains and the SDK
extension), ``~/.vscode-mock/global-storage`` (Roo CLI), ``~/.kilocode/cli/global`` (Kilo CLI 0.x).

* Tool calls are ``tool_use`` / ``tool_result`` blocks (native tool calling) or, in the XML era
  (Cline 2.x-3.x, Roo < 3.3x), ``<tool_name><param>..</param></tool_name>`` inside assistant text, answered by a
  user text block starting ``[tool_name for 'x'] Result:``.
* What the person typed is inside ``<task>``, ``<feedback>``, ``<answer>`` or ``<user_message>`` (Cline's own
  ``USER_CONTENT_TAGS``); everything else in a user message (environment details, file contents,
  ``[TASK RESUMPTION]``, error nudges) is injected by the extension.
* Token counts: each ``api_req_started`` row maps to one assistant message (Cline: its
  ``conversationHistoryIndex`` + 2; otherwise the first assistant message after it by timestamp). Cline 3.x
  assistant messages also carry ``modelInfo`` and ``metrics``.

Cline 4 (the SDK rewrite) keeps new sessions in ``~/.cline/data/sessions/<id>/``: ``<id>.json`` (manifest:
cwd, model, title) and ``<id>.messages.json`` (``{"messages": [...]}`` with ``ts``, ``modelInfo`` and
``metrics`` per message); subagents are ``<id>/<agentId>.messages.json``. A legacy task resumed in Cline 4
keeps its id and moves to the SDK store, so the SDK copy wins. Kilo Code 7.x is OpenCode-based and keeps its
sessions elsewhere (``~/.local/share/kilo``); this adapter reads only the Roo-format Kilo tasks.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Iterable

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint

# --- where the data lives -----------------------------------------------------------------------

# Every VS Code-family editor that can host these extensions (folder names under the app-data dir).
EDITORS = (
    "Code",
    "Code - Insiders",
    "Code - OSS",
    "VSCodium",
    "VSCodium - Insiders",
    "Cursor",
    "Windsurf",
    "Windsurf - Next",
    "Kiro",
    "Trae",
    "Trae CN",
    "Positron",
    "Void",
    "Antigravity",
    "Qoder",
    "CodeBuddy",
    "PearAI",
)
# Remote-SSH / WSL / dev-container servers keep extension data in the home folder of the remote machine.
_SERVER_DIRS = (
    ".vscode-server",
    ".vscode-server-insiders",
    ".vscode-oss-server",
    ".vscodium-server",
    ".cursor-server",
    ".windsurf-server",
    ".kiro-server",
    ".trae-server",
    ".positron-server",
)
_FLATPAK = (("com.visualstudio.code", "Code"), ("com.vscodium.codium", "VSCodium"))

# One folder (or several, os.pathsep-separated) that stands in for every editor's globalStorage folder.
GLOBAL_STORAGE_ENV = "PITTARI_VSCODE_GLOBAL_STORAGE"


def _app_data() -> Path:
    if sys.platform == "darwin":
        return Path("~/Library/Application Support").expanduser()
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or "~/AppData/Roaming").expanduser()
    return Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser()


def editor_user_dirs() -> list[tuple[str, Path]]:
    """(editor label, ``.../User`` folder) for every editor that may host an extension."""
    if os.environ.get(GLOBAL_STORAGE_ENV):
        return []
    base = _app_data()
    out = [(e, base / e / "User") for e in EDITORS]
    home = Path("~").expanduser()
    out += [(d.lstrip("."), home / d / "data" / "User") for d in _SERVER_DIRS]
    if sys.platform.startswith("linux"):
        out += [(f"{e} (flatpak)", home / ".var" / "app" / app / "config" / e / "User") for app, e in _FLATPAK]
    return out


def global_storage_dirs() -> list[tuple[str, Path]]:
    """(editor label, ``globalStorage`` folder). The env var replaces the whole list."""
    if env := os.environ.get(GLOBAL_STORAGE_ENV):
        return [("globalStorage", Path(p).expanduser()) for p in env.split(os.pathsep) if p.strip()]
    return [(label, user / "globalStorage") for label, user in editor_user_dirs()]


def _custom_storage_paths(setting: str) -> list[tuple[str, Path]]:
    """Roo / Kilo let people move task storage with ``<ext>.customStoragePath`` in settings.json."""
    pat = re.compile(r'"' + re.escape(setting) + r'"\s*:\s*("(?:[^"\\]|\\.)*")')
    out = []
    for label, user in editor_user_dirs():
        try:
            text = (user / "settings.json").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if m := pat.search(text):
            try:
                value = json.loads(m.group(1))
            except ValueError:
                continue
            if isinstance(value, str) and value.strip():
                out.append((f"{label} (custom)", Path(value.strip()).expanduser()))
    return out


def cline_data_dir() -> Path:
    """Cline's own resolution: ``CLINE_DATA_DIR``, else ``$CLINE_DIR/data``, else ``~/.cline/data``."""
    if env := os.environ.get("CLINE_DATA_DIR", "").strip():
        return Path(env).expanduser()
    base = os.environ.get("CLINE_DIR", "").strip() or "~/.cline"
    return Path(base).expanduser() / "data"


def cline_sessions_dir() -> Path:
    if env := os.environ.get("CLINE_SESSION_DATA_DIR", "").strip():
        return Path(env).expanduser()
    return cline_data_dir() / "sessions"


# --- small helpers ------------------------------------------------------------------------------

_API_FILES = ("api_conversation_history.json", "claude_messages.json")
_TASK_FILES = ("ui_messages.json", "task_metadata.json", "history_item.json")
_SDK_SUFFIX = ".messages.json"

_USER_TAG = re.compile(r"<(task|feedback|answer|user_message)>([\s\S]*?)</\1>", re.I)
_EXPLICIT = re.compile(r'<explicit_instructions type="([^"]+)">[\s\S]*?</explicit_instructions>')
_RESULT_HEADER = re.compile(r"^\s*\[([A-Za-z_][\w.:-]*)(?: for '.*?')?\] Result:")
_COMMAND = re.compile(r"^(/[A-Za-z][\w:.-]*)(\s|$)")
_CWD = re.compile(r"# Current (?:Working|Workspace) Directory \(([^)\n]+)\) Files")
_MODEL = re.compile(r"<model>([^<\n]+)</model>")
_SYSTEM_PREFIXES = (
    "<environment_details>",
    "[TASK RESUMPTION]",
    "<hook_context",
    "[Response interrupted",
    "Task was interrupted",
    "[ERROR]",
)
_ERROR_HINTS = ("The tool execution failed", "The user denied this operation", "[ERROR]", "<error>")
_INTERRUPTED = "[Response interrupted by user]"
_API_ERROR = "[Response interrupted by API Error]"
_LEGACY_RESUME = "Warning: this is a legacy conversation"
_USER_INPUT = re.compile(r"<user_input\b[^>]*>([\s\S]*?)</user_input>")
_USER_COMMAND = re.compile(r'^\s*<user_command\b[^>]*\bslash="([^"]+)"[^>]*>([\s\S]*?)</user_command>\s*$', re.I)
_MODE_NOTICE = re.compile(r"<mode_notice>[\s\S]*?</mode_notice>")

# Tool names of the XML era (Cline ClineDefaultTool, Roo toolNames, Kilo additions).
XML_TOOLS = frozenset(
    {
        "execute_command", "read_file", "write_to_file", "replace_in_file", "search_files", "list_files",
        "list_code_definition_names", "browser_action", "use_mcp_tool", "access_mcp_resource",
        "ask_followup_question", "attempt_completion", "new_task", "plan_mode_respond", "act_mode_respond",
        "load_mcp_documentation", "web_fetch", "web_search", "condense", "summarize_task", "report_bug",
        "new_rule", "apply_patch", "focus_chain", "generate_explanation", "use_skill", "use_subagents",
        "apply_diff", "insert_content", "search_and_replace", "search_replace", "edit_file", "edit",
        "switch_mode", "fetch_instructions", "codebase_search", "update_todo_list", "run_slash_command",
        "generate_image", "read_command_output", "skill", "custom_tool", "delete_file",
    }
)  # fmt: skip
_LONG_PARAMS = ("content", "diff")


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None


def _str(v: Any) -> str | None:
    return v.strip() if isinstance(v, str) and v.strip() else None


def _int(v: Any) -> int | None:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _looks_like_path(p: str) -> bool:
    return p.startswith(("/", "~", "\\\\")) or bool(re.match(r"^[A-Za-z]:[\\/]", p))


def _title(text: Any) -> str | None:
    if not isinstance(text, str):
        return None
    for line in text.strip().splitlines():
        if line.strip():
            return line.strip()[:200]
    return None


def _is_error(text: str | None) -> bool:
    head = (text or "")[:400]
    return any(h in head for h in _ERROR_HINTS)


def _flatten(content: Any) -> str | None:
    """Text of a tool_result's content (a string or a list of text/image blocks)."""
    if isinstance(content, str):
        return content
    out = []
    for b in content if isinstance(content, list) else []:
        if isinstance(b, str):
            out.append(b)
        elif isinstance(b, dict):
            if isinstance(b.get("text"), str):
                out.append(b["text"])
            elif b.get("type") == "image":
                out.append("[image]")
            elif b.get("type") == "file" and isinstance(b.get("content"), str):
                out.append(b["content"])
    return "\n".join(out) if out else None


def _strip_tags(text: str) -> str:
    """What is left of a user text block once the person's own words are taken out."""
    return _USER_TAG.sub("", text).strip()


def _human_parts(text: str) -> list[tuple[str, str]]:
    """(kind, text) for what the person typed inside the known wrapper tags."""
    out = []
    cmd = _EXPLICIT.search(text)
    for i, m in enumerate(_USER_TAG.finditer(text)):
        inner = m.group(2).strip()
        if i == 0 and cmd:  # a built-in slash command, expanded by Cline into explicit_instructions
            out.append((S.USER_COMMAND, f"/{cmd.group(1)} {inner}".strip()))
            continue
        if inner:
            out.append((S.USER_COMMAND if _COMMAND.match(inner) else S.USER_MESSAGE, inner))
    if cmd and not out:
        out.append((S.USER_COMMAND, f"/{cmd.group(1)}"))
    return out


def _split_assistant_text(text: str, xml_tools: bool = True) -> list[tuple[str, Any]]:
    """Split assistant text into ("text", str) / ("thinking", str) / ("tool", (name, params)) segments.

    ``xml_tools`` is off for messages that already use native tool calls, so tags in prose stay text."""
    out: list[tuple[str, Any]] = []
    pos = 0
    opener = re.compile(r"<([a-z_][a-z0-9_]*)>")
    while True:
        m = opener.search(text, pos)
        while m and m.group(1) != "thinking" and not (xml_tools and m.group(1) in XML_TOOLS):
            m = opener.search(text, m.end())
        if not m:
            break
        name, start = m.group(1), m.end()
        close = f"</{name}>"
        end = text.find(close, start)
        if name != "thinking":
            for p in _LONG_PARAMS:  # file content may itself contain the closing tag
                o = text.find(f"<{p}>", start, end if end != -1 else len(text))
                if o != -1:
                    pc = text.rfind(f"</{p}>")
                    if pc > o and (end == -1 or pc > end):
                        end = text.find(close, pc)
        body = text[start:] if end == -1 else text[start:end]
        if before := text[pos : m.start()].strip():
            out.append(("text", before))
        if name == "thinking":
            if body.strip():
                out.append(("thinking", body.strip()))
        else:
            out.append(("tool", (name, _xml_params(body))))
        pos = len(text) if end == -1 else end + len(close)
    if rest := text[pos:].strip():
        out.append(("text", rest))
    return out


def _xml_params(body: str) -> dict:
    params: dict[str, str] = {}
    pos = 0
    tag = re.compile(r"<([a-z_][a-z0-9_]*)>")
    while m := tag.search(body, pos):
        p = m.group(1)
        close = f"</{p}>"
        end = body.rfind(close) if p in _LONG_PARAMS else body.find(close, m.end())
        if end < m.end():
            params[p] = body[m.end() :].strip("\n")  # cut off mid-stream
            break
        params[p] = body[m.end() : end].strip("\n")
        pos = end + len(close)
    return params


class _Steps:
    """Collects steps; the source record goes on the first step it produces."""

    def __init__(self) -> None:
        self.steps: list[dict] = []
        self.raw: str | None = None

    def add(self, **kw: Any) -> dict:
        step = S.new_step(raw=self.raw, **kw)
        self.raw = None
        self.steps.append(step)
        return step


def _slim(msg: dict) -> str | None:
    return dumps({k: v for k, v in msg.items() if k not in ("content", "summary", "encrypted_content")})


# --- api_req_started alignment ------------------------------------------------------------------


def _api_requests(ui: list) -> list[dict]:
    reqs = []
    for m in ui:
        if not isinstance(m, dict) or m.get("say") != "api_req_started":
            continue
        try:
            info = json.loads(m.get("text") or "{}")
        except ValueError:
            info = {}
        if not isinstance(info, dict):
            info = {}
        reqs.append({"ts": _int(m.get("ts")), "chi": _int(m.get("conversationHistoryIndex")), **info})
    return reqs


def _req_usage(r: dict) -> dict:
    usage = {
        "input_tokens": _int(r.get("tokensIn")),
        "output_tokens": _int(r.get("tokensOut")),
        "cache_read_tokens": _int(r.get("cacheReads")),
        "cache_write_tokens": _int(r.get("cacheWrites")),
    }
    return usage if any(v is not None for v in usage.values()) else {}


def _align_requests(api: list, reqs: list[dict]) -> dict[int, dict]:
    """api message index -> the api_req_started row of the request that produced it."""
    assistant = [i for i, m in enumerate(api) if isinstance(m, dict) and m.get("role") == "assistant" and m.get("type") != "reasoning"]
    aset, taken, out = set(assistant), set(), {}
    if any(r["chi"] is not None for r in reqs):
        # Cline adds api_req_started before the user message: chi is the message before that user message.
        for r in reqs:
            if r["chi"] is None:
                continue
            for cand in (r["chi"] + 2, r["chi"] + 1):
                if cand in aset and cand not in taken:
                    out[cand] = r
                    taken.add(cand)
                    break
        return out
    timed = [r for r in reqs if r["ts"] is not None]
    if timed and all(_int(api[i].get("ts")) is not None for i in assistant):
        timed.sort(key=lambda r: r["ts"])
        for k, r in enumerate(timed):
            hi = timed[k + 1]["ts"] if k + 1 < len(timed) else None
            for i in assistant:
                ts = _int(api[i].get("ts"))
                if i not in taken and ts >= r["ts"] and (hi is None or ts < hi):
                    out[i] = r
                    taken.add(i)
                    break
        return out
    return dict(zip(assistant, reqs))


# --- the adapters -------------------------------------------------------------------------------


class _TaskFolderAdapter(Adapter):
    """Shared reader for the Cline-format ``tasks/<id>/`` folders."""

    extension_ids: tuple[str, ...] = ()
    custom_storage_setting: str | None = None

    def cli_roots(self) -> list[tuple[str, Path]]:
        return []

    def storage_roots(self) -> list[tuple[str, Path]]:
        if getattr(self, "_roots", None) is not None:
            return self._roots
        self._roots = self._find_roots()
        return self._roots

    def _find_roots(self) -> list[tuple[str, Path]]:
        roots = self.cli_roots()
        for label, gs in global_storage_dirs():
            roots += [(label, gs / ext) for ext in self.extension_ids]
        if self.custom_storage_setting:
            roots += _custom_storage_paths(self.custom_storage_setting)
        seen: set[str] = set()
        return [(lbl, p) for lbl, p in roots if not (str(p) in seen or seen.add(str(p)))]

    # discover ------------------------------------------------------------------

    def _task_dirs(self) -> dict[str, tuple[int, Path]]:
        """task id -> (mtime, folder). The same id in two places keeps the newest copy."""
        self._roots = None  # settings and env may have changed since the last scan
        best: dict[str, tuple[int, Path]] = {}
        for _, root in self.storage_roots():
            try:
                children = list((root / "tasks").iterdir())
            except OSError:
                continue
            for d in children:
                if d.name.startswith((".", "_")):
                    continue
                for f in _API_FILES:
                    try:
                        mtime = (d / f).stat().st_mtime_ns
                    except OSError:
                        continue
                    if d.name not in best or mtime > best[d.name][0]:
                        best[d.name] = (mtime, d)
                    break
        return best

    def discover(self) -> Iterable[Source]:
        for tid, (_, d) in sorted(self._task_dirs().items()):
            files = [d / f for f in _API_FILES + _TASK_FILES]
            yield Source(key=f"{self.name}:{tid}", path=d, fingerprint=file_fingerprint(*files))

    # history -------------------------------------------------------------------

    _history_cache: dict[str, tuple[str, dict[str, dict]]] = {}

    def _history(self, root: Path) -> dict[str, dict]:
        files = (root / "state" / "taskHistory.json", root / "global-state.json")
        stamp = file_fingerprint(*files)
        cached = _TaskFolderAdapter._history_cache.get(str(root))
        if cached and cached[0] == stamp:
            return cached[1]
        items: dict[str, dict] = {}
        for f in files:
            data = _read_json(f)
            if isinstance(data, dict):
                data = data.get("taskHistory")
            for it in data if isinstance(data, list) else []:
                if isinstance(it, dict) and isinstance(it.get("id"), str):
                    items.setdefault(it["id"], it)
        _TaskFolderAdapter._history_cache[str(root)] = (stamp, items)
        return items

    def _history_item(self, task_dir: Path) -> dict:
        item = _read_json(task_dir / "history_item.json")
        item = dict(item) if isinstance(item, dict) else {}
        for k, v in self._history(task_dir.parent.parent).get(task_dir.name, {}).items():
            item.setdefault(k, v)
        return item

    def _host_label(self, task_dir: Path) -> str | None:
        root = task_dir.parent.parent
        for label, r in self.storage_roots():
            if r == root:
                return label
        return None

    # parse ---------------------------------------------------------------------

    def parse(self, path: Path) -> list[Parsed]:
        try:
            return self._parse_task(Path(path))
        except (OSError, RecursionError):
            return []

    def _parse_task(self, task_dir: Path) -> list[Parsed]:
        api_path = next((task_dir / f for f in _API_FILES if (task_dir / f).is_file()), None)
        api = _read_json(api_path) if api_path else None
        if not isinstance(api, list) or not api:
            return []
        ui = _read_json(task_dir / "ui_messages.json")
        ui = [m for m in ui if isinstance(m, dict)] if isinstance(ui, list) else []
        tmeta = _read_json(task_dir / "task_metadata.json")
        model_usage = sorted(
            (e for e in (tmeta.get("model_usage") or []) if isinstance(e, dict) and _str(e.get("model_id")))
            if isinstance(tmeta, dict) and isinstance(tmeta.get("model_usage"), list)
            else [],
            key=lambda e: _int(e.get("ts")) or 0,
        )
        item = self._history_item(task_dir)
        tid = task_dir.name
        parent = _str(item.get("parentTaskId"))

        reqs = _api_requests(ui)
        by_msg = _align_requests(api, reqs)
        req_ts = sorted(r["ts"] for r in reqs if r["ts"] is not None)
        ui_ts = sorted(t for t in (_int(m.get("ts")) for m in ui) if t is not None)

        def window_end(start: int | None) -> int | None:
            """Last UI timestamp before the next API request: when this response finished showing."""
            if start is None:
                return None
            nxt = next((t for t in req_ts if t > start), None)
            inside = [t for t in ui_ts if t >= start and (nxt is None or t < nxt)]
            return inside[-1] if inside else start

        out = _Steps()
        cwd = _str(item.get("cwdOnTaskInitialization")) or _str(item.get("workspace"))
        env_model: str | None = None
        last_ts: int | None = ui_ts[0] if ui_ts else None
        user_n = assistant_n = 0
        pending: list[tuple[str, str | None]] = []  # XML-era calls awaiting a "[name] Result:" block
        calls: dict[str, str | None] = {}
        first_human = True

        for idx, m in enumerate(api):
            if not isinstance(m, dict):
                continue
            role = m.get("role")
            req = by_msg.get(idx)
            ts = _int(m.get("ts"))
            if ts is None:  # older tasks: borrow the matching UI rows' times
                if role == "user":
                    ts = (ui_ts[0] if user_n == 0 and ui_ts else None) or (req_ts[user_n] if user_n < len(req_ts) else None)
                else:
                    start = req["ts"] if req else (req_ts[assistant_n] if assistant_n < len(req_ts) else None)
                    ts = window_end(start)
            ts = ts if ts is not None else last_ts
            last_ts = ts
            when = S.parse_ts(ts)
            out.raw = _slim(m)

            if m.get("type") == "reasoning":  # Roo: OpenAI Responses reasoning item
                summary = m.get("summary")
                texts = [s.get("text") for s in summary if isinstance(s, dict) and isinstance(s.get("text"), str)] if isinstance(summary, list) else []
                if text := "\n".join(t for t in texts if t).strip() or _str(m.get("text")):
                    out.add(role="assistant", kind=S.REASONING, text=text, timestamp=when)
                continue

            if role == "user":
                user_n += 1
                if m.get("isSummary") or m.get("isTruncationMarker"):
                    if text := _flatten(m.get("content")):
                        out.add(role="system", kind=S.SYSTEM, text=text, timestamp=when)
                    continue
                for blk_text in _texts(m.get("content")):
                    if cwd is None and (c := _CWD.search(blk_text)) and _looks_like_path(c.group(1).strip()):
                        cwd = c.group(1).strip()
                    if mm := _MODEL.findall(blk_text):
                        env_model = mm[-1].strip()
                src = "subagent" if (parent and first_human) else "human"
                n_before = len(out.steps)
                _emit_user(out, m.get("content"), when, pending, calls, src, plain_is_human=idx == 0)
                if any(s["kind"] in (S.USER_MESSAGE, S.USER_COMMAND) for s in out.steps[n_before:]):
                    first_human = False
                continue

            if role != "assistant":
                if text := _flatten(m.get("content")):
                    out.add(role="system", kind=S.SYSTEM, text=text, timestamp=when)
                continue

            assistant_n += 1
            if m.get("isSummary"):
                if text := _flatten(m.get("content")):
                    out.add(role="system", kind=S.SYSTEM, text=text, timestamp=when)
                continue
            mi = m.get("modelInfo") if isinstance(m.get("modelInfo"), dict) else {}
            model = _str(mi.get("modelId")) or _str(mi.get("id"))
            if not model and model_usage:
                usable = [e for e in model_usage if (_int(e.get("ts")) or 0) <= (ts or 0)] or model_usage[:1]
                model = _str(usable[-1].get("model_id"))
            model = model or env_model or _str(item.get("modelId"))
            usage = _req_usage(req) if req else {}
            metrics = m.get("metrics") if isinstance(m.get("metrics"), dict) else {}
            tok = metrics.get("tokens") if isinstance(metrics.get("tokens"), dict) else {}
            if not usage and tok:
                usage = {"input_tokens": _int(tok.get("prompt")), "output_tokens": _int(tok.get("completion")), "cache_read_tokens": _int(tok.get("cached"))}
            _emit_assistant(out, m, idx, when, model, usage, pending, calls)

        if not out.steps:
            return []
        first_ui = ui_ts[0] if ui_ts else None
        started = first_ui or next((_int(m.get("ts")) for m in api if isinstance(m, dict) and _int(m.get("ts"))), None)
        if started is None and tid.isdigit():
            started = int(tid)  # Cline task ids are Date.now() at creation
        task_say = next((m.get("text") for m in ui if m.get("say") == "task"), None)
        title = _title(item.get("task")) or _title(task_say)
        if not title:
            title = next((_title(s["text"]) for s in out.steps if s["kind"] in (S.USER_MESSAGE, S.USER_COMMAND)), None)
        extra = {
            "format": "task_folder",
            "host": self._host_label(task_dir),
            "mode": _str(item.get("mode")),
            "api_config": _str(item.get("apiConfigName")),
            "api_provider": _str(item.get("apiProvider")),
            "status": _str(item.get("status")),
            "root_task_id": _str(item.get("rootTaskId")) if item.get("rootTaskId") not in (tid, parent) else None,
            "total_cost": item.get("totalCost") if isinstance(item.get("totalCost"), (int, float)) else None,
        }
        meta = {
            "agent": self.name,
            "source_path": str(task_dir),
            "session_id": tid,
            "started_at": S.parse_ts(started),
            "title": title,
            "cwd": cwd,
            "model": _str(item.get("modelId")),
            "parent_session_id": parent if parent != tid else None,
            "extra": dumps({k: v for k, v in extra.items() if v is not None}),
        }
        return [Parsed(meta=meta, steps=out.steps)]


def _texts(content: Any) -> list[str]:
    if isinstance(content, str):
        return [content]
    out = []
    for b in content if isinstance(content, list) else []:
        if isinstance(b, dict):
            if isinstance(b.get("text"), str):
                out.append(b["text"])
            elif b.get("type") == "tool_result":
                out += _texts(b.get("content"))
    return out


def _emit_humans(out: _Steps, text: str, when: Any, src: str) -> list[dict]:
    return [
        out.add(role="user", kind=kind, text=t, timestamp=when, prompt_source=src)
        for kind, t in _human_parts(text)
    ]


def _emit_user(
    out: _Steps,
    content: Any,
    when: Any,
    pending: list[tuple[str, str | None]],
    calls: dict[str, str | None],
    src: str,
    plain_is_human: bool,
    sdk: bool = False,
) -> None:
    """One user message: prompts, tool results and injected context, in block order."""
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
    if not isinstance(blocks, list):
        return
    result: dict | None = None  # an XML-era "[tool] Result:" spanning several text blocks
    humans: list[dict] = []
    images = 0

    def flush() -> None:
        nonlocal result
        if result is None:
            return
        text = "\n\n".join(result["parts"])
        out.add(role="tool", kind=S.TOOL_RESULT, tool_name=result["name"], tool_call_id=result["id"], tool_output=text, is_error=_is_error(text), timestamp=when)
        humans.extend(_emit_humans(out, text, when, src))
        result = None

    for b in blocks:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "tool_result":
            flush()
            cid = b.get("tool_use_id") if isinstance(b.get("tool_use_id"), str) else None
            text = _flatten(b.get("content"))
            err = b.get("is_error") is True or (b.get("is_error") is None and _is_error(text))
            out.add(role="tool", kind=S.TOOL_RESULT, tool_name=_str(b.get("name")) or calls.get(cid or ""), tool_call_id=cid, tool_output=text, is_error=err, timestamp=when)
            humans.extend(_emit_humans(out, text or "", when, src))
            continue
        if t == "image":
            images += 1
            continue
        if t == "file":  # Cline 4: a file the person attached or mentioned
            path = b.get("path") if isinstance(b.get("path"), str) else ""
            out.add(role="system", kind=S.SYSTEM, text=f'<file_content path="{path}">\n{b.get("content") or ""}\n</file_content>', timestamp=when)
            continue
        text = b.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        if h := _RESULT_HEADER.match(text):
            flush()
            name = h.group(1)
            hit = next((i for i, (_, n) in enumerate(pending) if n == name), 0 if pending else None)
            cid = pending.pop(hit)[0] if hit is not None else None
            result = {"name": name, "id": cid, "parts": [text]}
            continue
        stripped = text.lstrip()
        if result is not None and not stripped.startswith(_SYSTEM_PREFIXES):
            result["parts"].append(text)
            continue
        flush()
        if sdk:
            text = _MODE_NOTICE.sub("", text).strip()
            if not text:
                continue
            if cm := _USER_COMMAND.match(text):
                body = cm.group(2).strip()
                humans.append(out.add(role="user", kind=S.USER_COMMAND, text=f"/{cm.group(1)} {body}".strip(), timestamp=when, prompt_source=src))
                continue
            if ui := _USER_INPUT.search(text):
                inner = ui.group(1).strip()
                if inner:
                    kind = S.USER_COMMAND if _COMMAND.match(inner) else S.USER_MESSAGE
                    humans.append(out.add(role="user", kind=kind, text=inner, timestamp=when, prompt_source=src))
                if rest := _USER_INPUT.sub("", text).strip():
                    out.add(role="system", kind=S.SYSTEM, text=rest, timestamp=when)
                continue
        if _USER_TAG.search(text) or _EXPLICIT.search(text):
            humans.extend(_emit_humans(out, text, when, src))
            if rest := _strip_tags(text):
                out.add(role="system", kind=S.SYSTEM, text=rest, timestamp=when)
            continue
        if plain_is_human and not stripped.startswith(_SYSTEM_PREFIXES) and _LEGACY_RESUME not in text:
            kind = S.USER_COMMAND if _COMMAND.match(stripped) else S.USER_MESSAGE
            humans.append(out.add(role="user", kind=kind, text=text.strip(), timestamp=when, prompt_source=src))
            continue
        out.add(role="system", kind=S.SYSTEM, text=text, timestamp=when, is_error=stripped.startswith("[ERROR]") or None)
    flush()
    if images and humans:
        humans[0]["text"] = (humans[0]["text"] + "\n" + "[image]" * images).strip()


def _emit_assistant(
    out: _Steps,
    m: dict,
    idx: int,
    when: Any,
    model: str | None,
    usage: dict,
    pending: list[tuple[str, str | None]],
    calls: dict[str, str | None],
) -> None:
    def add(**kw: Any) -> None:
        nonlocal usage
        out.add(role="assistant", model=model, timestamp=when, **usage, **kw)
        usage = {}  # per-message token counts go on its first step only

    if rc := _str(m.get("reasoning_content")):  # Roo / Kilo: DeepSeek-style interleaved reasoning
        add(kind=S.REASONING, text=rc)
    content = m.get("content")
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
    blocks = blocks if isinstance(blocks, list) else []
    native = any(isinstance(b, dict) and b.get("type") == "tool_use" for b in blocks)
    n = 0
    for b in blocks:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "thinking":
            if text := _str(b.get("thinking")):
                add(kind=S.REASONING, text=text)
        elif t == "tool_use":
            cid = b.get("id") if isinstance(b.get("id"), str) else None
            name = b.get("name") if isinstance(b.get("name"), str) else None
            if cid:
                calls[cid] = name
            add(kind=S.TOOL_CALL, tool_name=name, tool_call_id=cid, tool_input=dumps(b.get("input")))
        elif t == "text" and isinstance(b.get("text"), str):
            text = b["text"]
            note = None
            for marker in (_INTERRUPTED, _API_ERROR):
                if text.rstrip().endswith(marker):
                    text, note = text.rstrip()[: -len(marker)], marker
            for kind, seg in _split_assistant_text(text, xml_tools=not native):
                if kind == "thinking":
                    add(kind=S.REASONING, text=seg)
                elif kind == "tool":
                    name, params = seg
                    n += 1
                    cid = f"xml_{idx}_{n}"
                    pending.append((cid, name))
                    calls[cid] = name
                    add(kind=S.TOOL_CALL, tool_name=name, tool_call_id=cid, tool_input=dumps(params))
                else:
                    add(kind=S.ASSISTANT_MESSAGE, text=seg)
            if note == _INTERRUPTED:
                out.add(role="system", kind=S.SYSTEM, text="[Request interrupted by user]", timestamp=when)
            elif note:
                out.add(role="system", kind=S.SYSTEM, text=note, timestamp=when, is_error=True)
        elif t == "image":
            add(kind=S.ASSISTANT_MESSAGE, text="[image]")


# --- Cline 4 SDK sessions -----------------------------------------------------------------------


def _sdk_session_id(path: Path, payload: dict) -> tuple[str, str | None]:
    """(session id, parent session id) for a ``*.messages.json`` file."""
    root = path.parent.name
    stem = path.name[: -len(_SDK_SUFFIX)]
    sid = _str(payload.get("sessionId"))
    if stem == root:
        return sid or root, None
    origin = payload.get("origin") if isinstance(payload.get("origin"), dict) else {}
    parent = _str(origin.get("parentThreadId")) or root
    if not sid:
        sid = f"{root}__teamtask__{stem}" if "__" in stem else f"{root}__{stem}"
    return sid, parent


def _sdk_files() -> list[Path]:
    try:
        return sorted(cline_sessions_dir().glob(f"*/*{_SDK_SUFFIX}"))
    except OSError:
        return []


def _parse_sdk(name: str, path: Path) -> list[Parsed]:
    payload = _read_json(path)
    if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
        return []
    sid, parent = _sdk_session_id(path, payload)
    manifest = _read_json(path.parent / f"{path.parent.name}.json")
    manifest = manifest if isinstance(manifest, dict) else {}
    md = manifest.get("metadata") if isinstance(manifest.get("metadata"), dict) else {}
    is_sub = parent is not None or payload.get("agent") in ("subagent", "teammate")
    src = "subagent" if is_sub else "human"
    out = _Steps()
    pending: list[tuple[str, str | None]] = []
    calls: dict[str, str | None] = {}
    last = None
    for idx, m in enumerate(payload["messages"]):
        if not isinstance(m, dict):
            continue
        ts = _int(m.get("ts"))
        ts = ts if ts is not None else last
        last = ts
        when = S.parse_ts(ts)
        out.raw = _slim(m)
        meta_m = m.get("metadata") if isinstance(m.get("metadata"), dict) else {}
        if meta_m.get("displayOnly") is True:
            if text := _flatten(m.get("content")):
                out.add(role="system", kind=S.SYSTEM, text=text, timestamp=when, is_error=meta_m.get("displayRole") == "error" or None)
            continue
        if m.get("role") == "user":
            _emit_user(out, m.get("content"), when, pending, calls, src, plain_is_human=True, sdk=True)
            continue
        if m.get("role") != "assistant":
            continue
        mi = m.get("modelInfo") if isinstance(m.get("modelInfo"), dict) else {}
        mt = m.get("metrics") if isinstance(m.get("metrics"), dict) else {}
        usage = {
            "input_tokens": _int(mt.get("inputTokens")),
            "output_tokens": _int(mt.get("outputTokens")),
            "cache_read_tokens": _int(mt.get("cacheReadTokens")),
            "cache_write_tokens": _int(mt.get("cacheWriteTokens")),
        }
        model = _str(mi.get("id")) or (None if is_sub else _str(manifest.get("model")))
        _emit_assistant(out, m, idx, when, model, usage if any(v is not None for v in usage.values()) else {}, pending, calls)
    if not out.steps:
        return []
    started = (None if is_sub else manifest.get("started_at")) or next((s["timestamp"] for s in out.steps if s["timestamp"]), None)
    title = None if is_sub else (_title(md.get("title")) or _title(manifest.get("prompt")))
    extra = {
        "format": "sdk",
        "source": _str(manifest.get("source")),
        "provider": _str(manifest.get("provider")),
        "status": None if is_sub else _str(manifest.get("status")),
        "agent_kind": _str(payload.get("agent")),
        "total_cost": md.get("totalCost") if isinstance(md.get("totalCost"), (int, float)) and not is_sub else None,
    }
    meta = {
        "agent": name,
        "source_path": str(path),
        "session_id": sid,
        "started_at": S.parse_ts(started),
        "title": title,
        "cwd": _str(manifest.get("cwd")) or _str(manifest.get("workspace_root")),
        "model": None if is_sub else _str(manifest.get("model")),
        "parent_session_id": parent,
        "extra": dumps({k: v for k, v in extra.items() if v is not None}),
    }
    return [Parsed(meta=meta, steps=out.steps)]


class Cline(_TaskFolderAdapter):
    name = "cline"
    display_name = "Cline"
    extension_ids = ("saoudrizwan.claude-dev",)

    def cli_roots(self) -> list[tuple[str, Path]]:
        return [("cline-data", cline_data_dir())]

    def discover(self) -> Iterable[Source]:
        sdk_ids: set[str] = set()
        for p in _sdk_files():
            payload_id = p.parent.name if p.name == p.parent.name + _SDK_SUFFIX else None
            stem = p.name[: -len(_SDK_SUFFIX)]
            sid = payload_id or (f"{p.parent.name}__teamtask__{stem}" if "__" in stem else f"{p.parent.name}__{stem}")
            sdk_ids.add(sid)
            manifest = p.parent / f"{p.parent.name}.json"
            yield Source(key=f"{self.name}:{sid}", path=p, fingerprint=file_fingerprint(p, manifest))
        for src in super().discover():
            if src.key.split(":", 1)[1] not in sdk_ids:  # a resumed legacy task lives on in the SDK store
                yield src

    def parse(self, path: Path) -> list[Parsed]:
        path = Path(path)
        if path.name.endswith(_SDK_SUFFIX):
            try:
                return _parse_sdk(self.name, path)
            except (OSError, RecursionError):
                return []
        return super().parse(path)


class RooCode(_TaskFolderAdapter):
    name = "roo-code"
    display_name = "Roo Code"
    extension_ids = ("rooveterinaryinc.roo-cline",)
    custom_storage_setting = "roo-cline.customStoragePath"

    def cli_roots(self) -> list[tuple[str, Path]]:
        env = os.environ.get("ROO_CODE_DATA_DIR", "").strip()
        return [("roo-cli", Path(env or "~/.vscode-mock/global-storage").expanduser())]


class KiloCode(_TaskFolderAdapter):
    name = "kilo-code"
    display_name = "Kilo Code"
    extension_ids = ("kilocode.kilo-code",)
    custom_storage_setting = "kilo-code.customStoragePath"

    def cli_roots(self) -> list[tuple[str, Path]]:
        env = os.environ.get("KILO_CODE_DATA_DIR", "").strip()
        return [("kilo-cli", Path(env or "~/.kilocode/cli/global").expanduser())]
