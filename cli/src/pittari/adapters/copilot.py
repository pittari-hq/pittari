"""GitHub Copilot adapters: Copilot Chat / agent mode in VS Code, and the GitHub Copilot CLI.

**Copilot in VS Code** (``CopilotVSCode``). Checked against the VS Code source (microsoft/vscode 1.152.0,
commit 594bc34, which now also holds the Copilot Chat extension under ``extensions/copilot``):
``src/vs/workbench/contrib/chat/common/model/chatSessionStore.ts``, ``chatSessionOperationLog.ts``,
``objectMutationLog.ts``, ``chatModel.ts`` (``ISerializableChatData`` v1-v3),
``chatService/chatService.ts`` (response part types), ``tools/promptTsxTypes.ts``, and
``extensions/copilot/src/extension/prompt/common/conversation.ts`` / ``intents.ts`` (``result.metadata``).

* Local chat sessions live in ``<editor>/User/workspaceStorage/<workspace id>/chatSessions/<sessionId>.json``
  (VS Code < 1.109: one JSON document) or ``<sessionId>.jsonl`` (>= 1.109: an append-only mutation log), and,
  for windows with no folder open, in ``<editor>/User/globalStorage/emptyWindowChatSessions/``.
* A ``.jsonl`` log is ``{"kind":0,"v":<whole session>}`` followed by ``{"kind":1,"k":[path],"v":...}`` (set),
  ``{"kind":2,"k":[path],"v":[items],"i":n}`` (truncate the array to ``n``, then push) and
  ``{"kind":3,"k":[path]}`` (delete). Replaying it gives the same object as the ``.json`` file.
* Moving a window into a workspace *copies* its session files, so one session can sit in two folders; the
  newest copy is read. ``workspace.json`` next to ``chatSessions`` names the folder (``folder`` URI) or the
  ``.code-workspace`` file (``workspace`` URI). Titles the model generated are in the window's
  ``state.vscdb`` (``chat.ChatSessionStore.index``).
* Each request has ``message.text``, a ``response`` list of parts (markdown strings, ``thinking``,
  ``toolInvocationSerialized``, ``textEditGroup`` ...), ``modelId``, token counts and ``result.metadata``,
  where the Copilot extension keeps the model-level ``toolCallRounds`` (exact tool arguments) and
  ``toolCallResults``. Subagent tool calls carry ``subAgentInvocationId``; they become child sessions.
* Not read: the pre-2024 ``interactive.sessions`` key in ``state.vscdb`` (VS Code copies it into
  ``chatSessions`` on first open and never deletes it) and the transient ``transferredChatSessions``.

**Copilot CLI** (``CopilotCli``, npm ``@github/copilot``). Checked against the published bundle of
v1.0.63 (``app.js`` and ``sdk/index.d.ts``, the last release shipping readable JavaScript; later releases
ship a native binary) and v0.0.330 / v0.0.347 / v0.0.371 (``index.js``) for the older layouts.

* State lives in ``$COPILOT_HOME`` (default ``~/.copilot``). Versions before the XDG migration wrote to
  ``$XDG_STATE_HOME/.copilot`` when that variable was set; the CLI moves it into ``~/.copilot`` on start.
* Current: ``session-state/<sessionId>/events.jsonl`` (one event per line: ``type``, ``data``, ``id``,
  ``timestamp``, ``parentId``) plus ``workspace.yaml`` (``cwd``, ``repository``, ``branch``, ``name``/``summary``).
* Older (late 2025): flat ``session-state/<sessionId>.jsonl`` with the same events but no ``cwd``.
* Oldest (Sept-Oct 2025): ``history-session-state/<id>.json`` with OpenAI-style ``chatMessages`` and a
  timestamped ``timeline``.
* Ephemeral events (``assistant.usage``, ``session.title_changed`` ...) are not written to disk, so per-call
  input/cache token counts are usually absent; ``assistant.message.outputTokens`` and the per-model totals
  in ``session.shutdown`` are kept. Subagent events carry ``agentId`` or ``data.parentToolCallId``; they
  become child sessions.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint

ABORTED = "turn_aborted"  # matches schema.INTERRUPT_MARKERS
REJECTED = "[rejected by user]"  # matches schema.INTERRUPT_MARKERS


# ---------------------------------------------------------------------------------------------------------
# shared helpers
# ---------------------------------------------------------------------------------------------------------


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None


def _obj(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _str(v: Any) -> str | None:
    return v if isinstance(v, str) and v else None


def _uri_path(uri: Any) -> str | None:
    """Filesystem path of a ``file:`` URI (string or VS Code ``UriComponents``); the path part of a remote one."""
    if isinstance(uri, dict):
        path = uri.get("fsPath") or uri.get("path")
        return path if isinstance(path, str) and path else None
    if not isinstance(uri, str) or not uri:
        return None
    if "://" not in uri and not uri.startswith("file:"):
        return uri
    parts = urlsplit(uri)
    path = unquote(parts.path or "")
    if re.match(r"^/[A-Za-z]:", path):  # file:///c:/work -> c:/work
        path = path[1:]
    return path or None


def _slim(record: dict, drop: tuple[str, ...] = ()) -> str | None:
    return dumps({k: v for k, v in record.items() if k not in drop})


# ---------------------------------------------------------------------------------------------------------
# Copilot in VS Code
# ---------------------------------------------------------------------------------------------------------

_EDITORS = (
    "Code",
    "Code - Insiders",
    "Code - Exploration",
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
)


def vscode_user_dirs() -> list[Path]:
    """Every editor ``User`` folder that may hold VS Code chat sessions.

    ``COPILOT_VSCODE_USER_DIR`` (Pittari's own; ``os.pathsep``-separated) replaces the whole list.
    """
    if env := os.environ.get("COPILOT_VSCODE_USER_DIR"):
        return [Path(p).expanduser() for p in env.split(os.pathsep) if p]
    if sys.platform == "darwin":
        bases = [Path("~/Library/Application Support")]
    elif os.name == "nt":
        bases = [Path(os.environ.get("APPDATA") or "~/AppData/Roaming")]
    else:
        bases = [
            Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config"),
            Path("~/snap/code/current/.config"),
            Path("~/snap/code-insiders/current/.config"),
            Path("~/.var/app/com.visualstudio.code/config"),
            Path("~/.var/app/com.vscodium.codium/config"),
        ]
    out = [b.expanduser() / name / "User" for b in bases for name in _EDITORS]
    if portable := os.environ.get("VSCODE_PORTABLE"):
        out.insert(0, Path(portable).expanduser() / "user-data" / "User")
    return out


def _editor_name(user_dir: Path) -> str:
    return user_dir.parent.name if user_dir.name == "User" else user_dir.name


# ---- the .jsonl mutation log ------------------------------------------------------------------------------


def _container(state: Any, path: list) -> Any:
    cur = state
    for key in path[:-1]:
        if isinstance(cur, dict) and isinstance(key, str):
            cur = cur.get(key)
        elif isinstance(cur, list) and isinstance(key, int) and 0 <= key < len(cur):
            cur = cur[key]
        else:
            return None
    return cur


def _apply_set(state: Any, path: Any, value: Any, delete: bool = False) -> None:
    if not isinstance(path, list) or not path:
        return
    c, last = _container(state, path), path[-1]
    if isinstance(c, dict) and isinstance(last, str):
        if delete:
            c.pop(last, None)
        else:
            c[last] = value
    elif isinstance(c, list) and isinstance(last, int):
        if 0 <= last < len(c):
            c[last] = None if delete else value
        elif last == len(c) and not delete:
            c.append(value)


def _apply_push(state: Any, path: Any, values: Any, start: Any) -> None:
    if not isinstance(path, list) or not path:
        return
    c, last = _container(state, path), path[-1]
    if isinstance(c, dict) and isinstance(last, str):
        arr = c.get(last)
    elif isinstance(c, list) and isinstance(last, int) and 0 <= last < len(c):
        arr = c[last]
    else:
        return
    if not isinstance(arr, list):
        arr = []
    if isinstance(start, int) and start >= 0:
        del arr[start:]
    if isinstance(values, list):
        arr.extend(values)
    c[last] = arr


def _replay_log(text: str) -> Any:
    state: Any = None
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        kind = e.get("kind")
        if kind == 0:
            state = e.get("v")
        elif state is None:
            continue  # VS Code refuses a log without an initial entry; skip the stray update
        elif kind == 1:
            _apply_set(state, e.get("k"), e.get("v"))
        elif kind == 2:
            _apply_push(state, e.get("k"), e.get("v"), e.get("i"))
        elif kind == 3:
            _apply_set(state, e.get("k"), None, delete=True)
    return state


def _load_vscode_session(path: Path) -> dict | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if path.suffix == ".jsonl":
        data = _replay_log(text)
    else:
        try:
            data = json.loads(text)
        except ValueError:
            data = None
    if not isinstance(data, dict) or not isinstance(data.get("requests"), list):
        return None
    return data


# ---- workspace folder and generated titles -----------------------------------------------------------------


def _code_workspace_folder(ws_file: str) -> str | None:
    """First folder of a ``.code-workspace`` file (JSON with comments), resolved against the file."""
    p = Path(ws_file)
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    folder: Any = None
    try:
        data = json.loads(text)
        folders = data.get("folders") if isinstance(data, dict) else None
        if isinstance(folders, list) and folders and isinstance(folders[0], dict):
            folder = folders[0].get("path") or _uri_path(folders[0].get("uri"))
    except ValueError:
        m = re.search(r'"path"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
        folder = m.group(1).replace("\\\\", "\\") if m else None
    if not isinstance(folder, str) or not folder:
        return None
    return str(p.parent / folder) if not os.path.isabs(folder) else folder


def _workspace_cwd(ws_dir: Path) -> tuple[str | None, str | None]:
    """(folder path, workspace URI) for a ``workspaceStorage/<id>`` directory."""
    data = _read_json(ws_dir / "workspace.json")
    if not isinstance(data, dict):
        return None, None
    if isinstance(data.get("folder"), str):
        return _uri_path(data["folder"]), data["folder"]
    if isinstance(data.get("workspace"), str):
        uri = data["workspace"]
        path = _uri_path(uri)
        if path and uri.startswith("file:") and path.endswith(".code-workspace"):
            return _code_workspace_folder(path), uri
        return None, uri
    return None, None


_TITLE_CACHE: dict[str, tuple[str, dict]] = {}
_INDEX_KEY = "chat.ChatSessionStore.index"


def _index_titles(db: Path) -> dict:
    """sessionId -> generated title, from a window's ``state.vscdb``."""
    stamp = file_fingerprint(db)
    cached = _TITLE_CACHE.get(str(db))
    if cached and cached[0] == stamp:
        return cached[1]
    titles: dict = {}
    if db.is_file():
        try:
            with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=2)) as c:
                row = c.execute("select value from ItemTable where key = ?", (_INDEX_KEY,)).fetchone()
            value = row[0] if row else None
            if isinstance(value, (bytes, bytearray)):
                value = value.decode("utf-8", errors="replace")
            index = json.loads(value) if isinstance(value, str) else None
            entries = index.get("entries") if isinstance(index, dict) else None
            for sid, entry in entries.items() if isinstance(entries, dict) else []:
                if isinstance(entry, dict) and isinstance(entry.get("title"), str) and entry["title"].strip():
                    titles[sid] = entry["title"].strip()
        except (sqlite3.Error, ValueError, OSError):
            titles = {}
    _TITLE_CACHE[str(db)] = (stamp, titles)
    return titles


# ---- response parts --------------------------------------------------------------------------------------


def _md_text(v: Any) -> str | None:
    """Text of a markdown string (plain str or ``IMarkdownString``)."""
    if isinstance(v, str):
        return v
    if isinstance(v, dict) and isinstance(v.get("value"), str):
        return v["value"]
    return None


def _inline_ref_name(part: dict) -> str | None:
    if isinstance(part.get("name"), str) and part["name"]:
        return part["name"]
    ref = part.get("inlineReference")
    if isinstance(ref, dict):
        if isinstance(ref.get("name"), str):  # a workspace symbol
            return ref["name"]
        path = _uri_path(ref.get("uri") if isinstance(ref.get("uri"), dict) else ref)
        if path:
            return os.path.basename(path.rstrip("/\\")) or path
    return None


def _tsx_text(node: Any, out: list[str]) -> None:
    """Flatten a prompt-tsx JSON tree the way VS Code's ``stringifyPromptElementJSON`` does."""
    if not isinstance(node, dict):
        return
    if node.get("type") == 2:
        if node.get("lineBreakBefore"):
            out.append("\n")
        if isinstance(node.get("text"), str):
            out.append(node["text"])
    elif node.get("ctor") == 3:
        out.append("<image>")
    else:
        for child in node.get("children") or []:
            _tsx_text(child, out)


def _lm_result_text(res: Any) -> str | None:
    """Text of a serialized ``LanguageModelToolResult`` from ``result.metadata.toolCallResults``."""
    if res is None:
        return None
    if isinstance(res, str):
        return res
    content = res.get("content") if isinstance(res, dict) else res
    if not isinstance(content, list):
        return dumps(res)
    out: list[str] = []
    for part in content:
        if isinstance(part, str):
            out.append(part)
            continue
        if not isinstance(part, dict):
            continue
        v = part.get("value")
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, dict) and isinstance(v.get("node"), dict):
            buf: list[str] = []
            _tsx_text(v["node"], buf)
            out.append("".join(buf))
        elif isinstance(part.get("text"), str):
            out.append(part["text"])
        elif part.get("mimeType"):
            out.append(f"[{part['mimeType']}]")
    text = "\n".join(t for t in out if t)
    return text or None


def _thinking_text(part: dict) -> str:
    v = part.get("value")
    if isinstance(v, list):
        return "".join(x for x in v if isinstance(x, str))
    return v if isinstance(v, str) else ""


def _norm_call_id(cid: Any) -> str | None:
    return cid.split("__vscode")[0] if isinstance(cid, str) and cid else None


def _parse_args(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    return raw


def _invocation_input(part: dict) -> Any:
    """Tool input recoverable from a serialized tool invocation alone."""
    tsd = _obj(part.get("toolSpecificData"))
    kind = tsd.get("kind")
    if kind == "terminal":
        cl = _obj(tsd.get("commandLine"))
        cmd = cl.get("userEdited") or cl.get("toolEdited") or cl.get("original")
        return {"command": cmd} if cmd else None
    if kind == "input" and "rawInput" in tsd:
        return tsd.get("rawInput")
    if kind == "simpleToolInvocation":
        return tsd.get("input")
    if kind == "subagent":
        return {k: tsd[k] for k in ("description", "agentName", "prompt") if tsd.get(k)} or None
    details = _obj(part.get("resultDetails"))
    if isinstance(details.get("input"), str):
        return _parse_args(details["input"])
    return None


def _invocation_output(part: dict) -> str | None:
    tsd = _obj(part.get("toolSpecificData"))
    kind = tsd.get("kind")
    if kind == "terminal":
        out = _obj(tsd.get("terminalCommandOutput"))
        if isinstance(out.get("text"), str):
            return out["text"]
    if kind == "simpleToolInvocation" and isinstance(tsd.get("output"), str):
        return tsd["output"]
    if kind == "subagent" and isinstance(tsd.get("result"), str):
        return tsd["result"]
    details = part.get("resultDetails")
    if isinstance(details, dict) and isinstance(details.get("output"), list):
        texts = []
        for o in details["output"]:
            if isinstance(o, dict) and o.get("type") == "embed" and isinstance(o.get("value"), str):
                texts.append(o["value"] if o.get("isText") else f"[{o.get('mimeType') or 'data'}]")
        if texts:
            return "\n".join(texts)
    return _md_text(part.get("pastTenseMessage")) or _md_text(part.get("invocationMessage"))


def _invocation_error(part: dict) -> bool:
    if part.get("resultError"):
        return True
    if _obj(part.get("resultDetails")).get("isError"):
        return True
    tsd = _obj(part.get("toolSpecificData"))
    if tsd.get("kind") == "terminal":
        code = _obj(tsd.get("terminalCommandState")).get("exitCode")
        if isinstance(code, int) and code != 0:
            return True
    return tsd.get("kind") == "subagent" and bool(tsd.get("isError"))


def _denied(part: dict) -> bool:
    c = part.get("isConfirmed")
    return c is False or (isinstance(c, dict) and c.get("type") in (0, 5))


def _model_name(v: Any) -> str | None:
    if not isinstance(v, str) or not v:
        return None
    return v.split("/", 1)[1] if v.startswith("copilot/") else v


class CopilotVSCode(Adapter):
    name = "copilot-vscode"
    display_name = "GitHub Copilot (VS Code)"

    def discover(self):
        best: dict[str, tuple[tuple, Path]] = {}
        for user in vscode_user_dirs():
            files: list[Path] = []
            ws = user / "workspaceStorage"
            if ws.is_dir():
                files += ws.glob("*/chatSessions/*.json")
                files += ws.glob("*/chatSessions/*.jsonl")
            empty = user / "globalStorage" / "emptyWindowChatSessions"
            if empty.is_dir():
                files += empty.glob("*.json")
                files += empty.glob("*.jsonl")
            for p in files:
                try:
                    st = p.stat()
                except OSError:
                    continue
                if not st.st_size:
                    continue
                rank = (st.st_mtime_ns, p.suffix == ".jsonl", str(p))
                if p.stem not in best or rank > best[p.stem][0]:
                    best[p.stem] = (rank, p)
        for sid, (_, p) in sorted(best.items()):
            yield Source(key=f"{self.name}:{sid}", path=p, fingerprint=file_fingerprint(p))

    # ---- parse ----------------------------------------------------------------------------------------

    def parse(self, path: Path) -> list[Parsed]:
        path = Path(path)
        data = _load_vscode_session(path)
        if data is None:
            return []
        sid = data.get("sessionId") if isinstance(data.get("sessionId"), str) else path.stem
        store = path.parent  # .../chatSessions or .../emptyWindowChatSessions
        user_dir: Path | None = None
        cwd = workspace_uri = None
        if store.name == "chatSessions":
            cwd, workspace_uri = _workspace_cwd(store.parent)
            db = store.parent / "state.vscdb"
            user_dir = store.parent.parent.parent
        else:
            db = store.parent / "state.vscdb"
            user_dir = store.parent.parent
        if isinstance(data.get("workingDirectory"), str):
            cwd = _uri_path(data["workingDirectory"]) or cwd
        title = data.get("customTitle") if isinstance(data.get("customTitle"), str) else None
        title = title or (data.get("computedTitle") if isinstance(data.get("computedTitle"), str) else None)
        if not title:
            title = _index_titles(db).get(sid)
        repo = _obj(data.get("repoData"))

        self._sid = sid
        self._children: dict[str, dict] = {}
        steps: list[dict] = []
        models: list[str] = []
        for req in data["requests"]:
            if isinstance(req, dict):
                steps += self._request_steps(req, models)

        extra = {
            "editor": _editor_name(user_dir) if user_dir else None,
            "workspace_uri": workspace_uri,
            "storage": path.suffix.lstrip("."),
            "format_version": data.get("version"),
            "responder": data.get("responderUsername"),
            "initial_location": data.get("initialLocation"),
            "repo_remote": repo.get("remoteUrl"),
            "repo_branch": repo.get("localBranch"),
            "repo_head": repo.get("localHeadCommit"),
        }
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": sid,
            "started_at": S.parse_ts(data.get("creationDate")),
            "title": title,
            "cwd": cwd,
            "model": models[-1] if models else None,
            "extra": dumps({k: v for k, v in extra.items() if v not in (None, "")}),
        }
        out = [Parsed(meta=meta, steps=steps)] if steps else []
        for cid, child in self._children.items():
            if child.get("final") is not None:
                child["steps"].append(child["final"])
            if not child["steps"]:
                continue
            cmeta = {
                **meta,
                "session_id": f"{sid}:{cid}",
                "title": child.get("title"),
                "started_at": next((s["timestamp"] for s in child["steps"] if s.get("timestamp")), None),
                "model": child.get("model") or meta["model"],
                "parent_session_id": sid,
                "extra": dumps({"editor": extra["editor"], "subagent_invocation_id": cid, "agent_name": child.get("agent_name")}),
            }
            out.append(Parsed(meta=cmeta, steps=child["steps"]))
        return out

    def _child(self, cid: str) -> dict:
        return self._children.setdefault(_norm_call_id(cid) or cid, {"steps": []})

    def _request_steps(self, req: dict, models: list[str]) -> list[dict]:
        steps: list[dict] = []
        rid = req.get("requestId") if isinstance(req.get("requestId"), str) else None
        ts = S.parse_ts(req.get("timestamp"))
        resp_ts = S.parse_ts(req.get("responseTimestamp") or req.get("timeSpentWaiting")) or ts
        raw: str | None = _slim(req, ("response", "result", "variableData", "contentReferences", "codeCitations", "followups"))

        def emit(target: list[dict], **kw: Any) -> None:
            nonlocal raw
            kw.setdefault("timestamp", resp_ts)
            target.append(S.new_step(raw=raw, **kw))
            raw = None

        # -- the prompt
        msg = req.get("message")
        text = msg if isinstance(msg, str) else _obj(msg).get("text")
        if isinstance(text, str) and text.strip():
            if req.get("isSystemInitiated"):
                emit(steps, role="system", kind=S.SYSTEM, text=text, timestamp=ts, step_id=rid)
            elif text.lstrip().startswith("/"):
                emit(steps, role="user", kind=S.USER_COMMAND, text=text, timestamp=ts, step_id=rid, prompt_source="human")
            else:
                emit(steps, role="user", kind=S.USER_MESSAGE, text=text, timestamp=ts, step_id=rid, prompt_source="human")

        result = _obj(req.get("result"))
        md = _obj(result.get("metadata"))
        rounds = [r for r in md.get("toolCallRounds") or [] if isinstance(r, dict)]
        tool_results = _obj(md.get("toolCallResults"))
        calls: dict[str, tuple[str, dict]] = {}  # normalized id -> (round call id, call)
        for r in rounds:
            for tc in r.get("toolCalls") or []:
                if isinstance(tc, dict) and (n := _norm_call_id(tc.get("id"))):
                    calls[n] = (tc["id"], tc)

        model = _model_name(md.get("resolvedModel")) or _model_name(req.get("modelId"))
        if model:
            models.append(model)
        latest = _obj(req.get("latestModelCall"))
        usage = dict(
            input_tokens=req.get("promptTokens") if req.get("promptTokens") is not None else md.get("promptTokens"),
            output_tokens=req.get("completionTokens") if req.get("completionTokens") is not None else md.get("outputTokens"),
            reasoning_tokens=latest.get("reasoningTokens"),
            cache_write_tokens=latest.get("cacheWriteTokens"),
        )
        usage = {k: v for k, v in usage.items() if isinstance(v, (int, float))}
        first_assistant = len(steps)

        response = req.get("response")
        if isinstance(response, str):
            response = [response]
        parts = [p for p in response or [] if p is not None]
        has_invocations = any(isinstance(p, dict) and p.get("kind") == "toolInvocationSerialized" for p in parts)
        if calls and not has_invocations:
            self._round_steps(rounds, tool_results, model, resp_ts, rid, steps, emit)
        else:
            self._part_steps(parts, calls, tool_results, model, resp_ts, rid, steps, emit, edits=not has_invocations and not calls)

        if len(steps) > first_assistant and usage:
            for s in steps[first_assistant:]:
                if s["role"] == "assistant":
                    s.update(usage)
                    break

        state = _obj(req.get("modelState")).get("value")
        done_ts = S.parse_ts(_obj(req.get("modelState")).get("completedAt")) or resp_ts
        err = _obj(result.get("errorDetails"))
        if isinstance(err.get("message"), str) and err["message"].strip():
            emit(steps, role="system", kind=S.SYSTEM, text=err["message"], is_error=True, timestamp=done_ts, parent_id=rid)
        elif state == 2 or req.get("isCanceled") is True:
            emit(steps, role="system", kind=S.SYSTEM, text=ABORTED, timestamp=done_ts, parent_id=rid)
        return steps

    def _round_steps(self, rounds, tool_results, model, ts, rid, steps, emit) -> None:
        """Older sessions whose response kept no tool invocations: rebuild from ``toolCallRounds``."""
        for r in rounds:
            rts = S.parse_ts(r.get("timestamp")) or ts
            rmodel = _model_name(r.get("modelId")) or model
            th = _obj(r.get("thinking"))
            think = th.get("text")
            think = "".join(x for x in think if isinstance(x, str)) if isinstance(think, list) else think
            if isinstance(think, str) and think.strip():
                emit(steps, role="assistant", kind=S.REASONING, text=think, model=rmodel, timestamp=rts, parent_id=rid)
            if isinstance(r.get("response"), str) and r["response"].strip():
                emit(steps, role="assistant", kind=S.ASSISTANT_MESSAGE, text=r["response"], model=rmodel, timestamp=rts, step_id=r.get("id"), parent_id=rid)
            for tc in r.get("toolCalls") or []:
                if not isinstance(tc, dict):
                    continue
                cid = tc.get("id") if isinstance(tc.get("id"), str) else None
                args = _parse_args(tc.get("arguments"))
                emit(steps, role="assistant", kind=S.TOOL_CALL, tool_name=tc.get("name"), tool_call_id=cid, tool_input=dumps(args), model=rmodel, timestamp=rts, parent_id=rid)
                if cid in tool_results:
                    emit(steps, role="tool", kind=S.TOOL_RESULT, tool_name=tc.get("name"), tool_call_id=cid, tool_output=_lm_result_text(tool_results[cid]), timestamp=rts, parent_id=rid)

    def _part_steps(self, parts, calls, tool_results, model, ts, rid, steps, emit, *, edits: bool) -> None:
        text_buf: list[str] = []
        think_buf: list[str] = []

        def flush_text() -> None:
            text = "".join(text_buf)
            text_buf.clear()
            if text.strip():
                emit(steps, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=model, parent_id=rid)

        def flush_think() -> None:
            text = "".join(think_buf)
            think_buf.clear()
            if text.strip():
                emit(steps, role="assistant", kind=S.REASONING, text=text, model=model, parent_id=rid)

        for part in parts:
            kind = part.get("kind") if isinstance(part, dict) else None
            if kind == "thinking":
                flush_text()
                think_buf.append(_thinking_text(part))
                continue
            flush_think()
            if kind is None or kind in ("markdownContent", "markdownVuln"):
                t = _md_text(part.get("content") if kind else part)
                if t:
                    text_buf.append(t)
                continue
            if kind == "inlineReference":
                if name := _inline_ref_name(part):
                    text_buf.append(f"`{name}`")
                continue
            if kind == "toolInvocationSerialized":
                flush_text()
                self._invocation(part, calls, tool_results, model, ts, rid, steps, emit)
                continue
            if kind == "textEditGroup" and edits:
                flush_text()
                path = _uri_path(part.get("uri"))
                batches = [[{"range": e.get("range"), "text": e.get("text")} for e in b if isinstance(e, dict)] for b in part.get("edits") or [] if isinstance(b, list)]
                emit(steps, role="assistant", kind=S.TOOL_CALL, tool_name="textEdit", tool_input=dumps({"path": path, "edits": batches}), model=model, parent_id=rid)
                continue
            if kind in ("warning", "info"):
                flush_text()
                t = _md_text(part.get("content"))
                if t and t.strip():
                    emit(steps, role="system", kind=S.SYSTEM, text=t, is_error=kind == "warning", parent_id=rid)
                continue
            # progress messages, code block URIs, undo stops, confirmations, references ... carry no transcript text
        flush_think()
        flush_text()

    def _invocation(self, part, calls, tool_results, model, ts, rid, steps, emit) -> None:
        cid = part.get("toolCallId") if isinstance(part.get("toolCallId"), str) else None
        round_id, call = calls.get(_norm_call_id(cid) or "", (None, None))
        name = (call or {}).get("name") or part.get("toolId")
        args = _parse_args(call.get("arguments")) if call else _invocation_input(part)
        start = S.parse_ts(part.get("startedAt")) or ts
        end = S.parse_ts(part.get("completedAt")) or start
        sub = part.get("subAgentInvocationId") if isinstance(part.get("subAgentInvocationId"), str) else None
        tsd = _obj(part.get("toolSpecificData"))
        target = steps
        extra_kw: dict = {}
        if sub:
            child = self._child(sub)
            target = child["steps"]
            extra_kw = {"is_sidechain": True}
        raw = _slim(part, ("toolSpecificData",)) if not sub else None
        target.append(S.new_step(timestamp=start, role="assistant", kind=S.TOOL_CALL, tool_name=name, tool_call_id=cid, tool_input=dumps(args), model=model, parent_id=sub or rid, raw=raw, **extra_kw))
        output = _lm_result_text(tool_results.get(round_id)) if round_id in tool_results else None
        if output is None:
            output = _invocation_output(part)
        denied = _denied(part)
        if denied:
            output = REJECTED if not output else f"{REJECTED} {output}"
        if part.get("isComplete") or denied or round_id in tool_results:
            target.append(S.new_step(timestamp=end, role="tool", kind=S.TOOL_RESULT, tool_name=name, tool_call_id=cid, tool_output=output, is_error=denied or _invocation_error(part), parent_id=sub or rid, **extra_kw))
        if tsd.get("kind") == "subagent" and cid:
            # The subagent's own trajectory: its prompt, the tool calls tagged with this id, its answer.
            child = self._child(cid)
            child["title"] = tsd.get("description") or tsd.get("agentDisplayName")
            child["agent_name"] = tsd.get("agentName")
            child["model"] = _model_name(tsd.get("modelId"))
            prompt = tsd.get("prompt") or (args.get("prompt") if isinstance(args, dict) else None)
            if isinstance(prompt, str) and prompt.strip():
                child["steps"].insert(0, S.new_step(timestamp=S.parse_ts(tsd.get("startedAt")) or start, role="user", kind=S.USER_MESSAGE, text=prompt, prompt_source="subagent", is_sidechain=True))
            if isinstance(tsd.get("result"), str) and tsd["result"].strip():
                child["final"] = S.new_step(timestamp=end, role="assistant", kind=S.ASSISTANT_MESSAGE, text=tsd["result"], model=child["model"] or model, is_sidechain=True)


# ---------------------------------------------------------------------------------------------------------
# Copilot CLI
# ---------------------------------------------------------------------------------------------------------


def copilot_cli_dirs() -> list[Path]:
    """Every ``.copilot`` state directory, most specific first.

    ``COPILOT_CLI_DATA_DIR`` (Pittari's own; ``os.pathsep``-separated) replaces the whole list.
    ``COPILOT_HOME`` is the tool's own variable and points at the ``.copilot`` directory itself.
    """
    if env := os.environ.get("COPILOT_CLI_DATA_DIR"):
        return [Path(p).expanduser() for p in env.split(os.pathsep) if p]
    out: list[Path] = []
    if env := os.environ.get("COPILOT_HOME"):
        out.append(Path(env).expanduser())
    out.append(Path("~/.copilot").expanduser())
    if xdg := os.environ.get("XDG_STATE_HOME"):  # before the XDG migration
        out.append(Path(xdg).expanduser() / ".copilot")
    seen: set[str] = set()
    return [p for p in out if not (str(p) in seen or seen.add(str(p)))]


_LEGACY_NAME = re.compile(r"^session_(.+)_(\d+)$")
_REMINDER = re.compile(r"<reminder>.*$", re.S)
_NON_HUMAN_SOURCES = {"system", "thinking-exhausted-continuation", "tasks", "autopilot", "schedule", "scheduled"}


def _read_yaml_flat(path: Path) -> dict:
    """Top-level ``key: value`` pairs of a small YAML file (``workspace.yaml``)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    out: dict = {}
    for line in text.splitlines():
        m = re.match(r"^([A-Za-z_][\w-]*):\s?(.*)$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if val in ("", "|", ">", "|-", ">-", "~", "null"):
            continue
        if len(val) >= 2 and val[0] == val[-1] == '"':
            try:
                val = json.loads(val)
            except ValueError:
                val = val[1:-1]
        elif len(val) >= 2 and val[0] == val[-1] == "'":
            val = val[1:-1].replace("''", "'")
        out[key] = val
    return out


def _cli_result_text(result: Any) -> str | None:
    r = _obj(result)
    if isinstance(r.get("content"), str):
        return r["content"]
    texts = [c.get("text") for c in r.get("contents") or [] if isinstance(c, dict) and isinstance(c.get("text"), str)]
    return "\n".join(texts) or (dumps(result) if result else None)


def _content_text(content: Any) -> str | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for c in content:
            if isinstance(c, dict):
                if isinstance(c.get("text"), str):
                    out.append(c["text"])
                elif isinstance(c.get("refusal"), str):
                    out.append(c["refusal"])
                elif c.get("type") == "image_url":
                    out.append("[image]")
            elif isinstance(c, str):
                out.append(c)
        return "\n".join(out) or None
    return None


class CopilotCli(Adapter):
    name = "copilot-cli"
    display_name = "GitHub Copilot CLI"

    def discover(self):
        best: dict[str, tuple[tuple, Path]] = {}

        def offer(sid: str, p: Path, layout: int) -> None:
            try:
                mtime = p.stat().st_mtime_ns
            except OSError:
                return
            rank = (layout, mtime, str(p))  # the newest layout wins, then the newest file
            if sid not in best or rank > best[sid][0]:
                best[sid] = (rank, p)

        for root in copilot_cli_dirs():
            state = root / "session-state"
            if state.is_dir():
                for p in state.glob("*/events.jsonl"):
                    offer(p.parent.name, p, 2)
                for p in state.glob("*.jsonl"):
                    offer(p.stem, p, 1)
            hist = root / "history-session-state"
            if hist.is_dir():
                for p in hist.glob("*.json"):
                    m = _LEGACY_NAME.match(p.stem)
                    offer(m.group(1) if m else p.stem, p, 0)
        for sid, (_, p) in sorted(best.items()):
            extra = [p.parent / "workspace.yaml"] if p.name == "events.jsonl" else []
            yield Source(key=f"{self.name}:{sid}", path=p, fingerprint=file_fingerprint(p, *extra))

    def parse(self, path: Path) -> list[Parsed]:
        path = Path(path)
        try:
            if path.suffix == ".json":
                return self._parse_history(path)
            return self._parse_events(path)
        except (OSError, UnicodeError):
            return []

    # ---- events.jsonl (current and flat legacy) ---------------------------------------------------------

    def _parse_events(self, path: Path) -> list[Parsed]:
        events: list[dict] = []
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip().strip("\x00")
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict) and isinstance(e.get("type"), str):
                    events.append(e)
        if not events:
            return []

        folder = path.parent if path.name == "events.jsonl" else None
        ws = _read_yaml_flat(folder / "workspace.yaml") if folder else {}
        sid = folder.name if folder else path.stem
        started = None
        cwd = ws.get("cwd")
        model = None
        version = None
        parent_session = None
        ctx_extra: dict = {}
        shutdown: dict = {}

        main: list[dict] = []
        children: dict[str, dict] = {}
        call_names: dict[str, str] = {}
        call_args: dict[str, Any] = {}
        emitted_calls: set[str] = set()
        state = {"reasoned": False, "last_msg": None}

        def ctx(e: dict) -> tuple[list[dict], str | None]:
            d = _obj(e.get("data"))
            key = e.get("agentId") or d.get("parentToolCallId")
            if isinstance(key, str) and key:
                return children.setdefault(key, {"steps": []})["steps"], key
            return main, None

        for e in events:
            etype = e["type"]
            d = _obj(e.get("data"))
            ts = S.parse_ts(e.get("timestamp"))
            eid = e.get("id") if isinstance(e.get("id"), str) else None
            target, sub = ctx(e)
            side = {"is_sidechain": True} if sub else {}
            source = "subagent" if sub else "human"
            raw = _slim(e)

            def emit(**kw: Any) -> dict:
                nonlocal raw
                kw.setdefault("timestamp", ts)
                step = S.new_step(raw=raw, **side, **kw)
                raw = None
                target.append(step)
                return step

            if etype in ("session.start", "session.resume"):
                c = _obj(d.get("context"))
                if etype == "session.start":
                    sid = _str(d.get("sessionId")) or sid
                    started = S.parse_ts(d.get("startTime")) or ts
                    version = _str(d.get("copilotVersion")) or version
                    parent_session = _str(d.get("detachedFromSpawningParentSessionId"))
                cwd = cwd or _str(c.get("cwd"))
                model = _str(d.get("selectedModel")) or model
                for k, v in (("repository", c.get("repository")), ("branch", c.get("branch")), ("git_root", c.get("gitRoot")), ("head_commit", c.get("headCommit"))):
                    if v:
                        ctx_extra[k] = v
            elif etype == "session.model_change":
                model = _str(d.get("newModel")) or model
            elif etype == "user.message":
                state["reasoned"] = False
                text = d.get("content") if isinstance(d.get("content"), str) else None
                if not text or not text.strip():
                    continue
                src = d.get("source") if isinstance(d.get("source"), str) else ""
                if src in _NON_HUMAN_SOURCES or d.get("isAutopilotContinuation"):
                    emit(role="system", kind=S.SYSTEM, text=text, step_id=eid)
                elif text.lstrip().startswith("/"):
                    emit(role="user", kind=S.USER_COMMAND, text=text, step_id=eid, prompt_source=source)
                else:
                    emit(role="user", kind=S.USER_MESSAGE, text=text, step_id=eid, prompt_source=source)
            elif etype == "assistant.turn_start":
                state["reasoned"] = False
            elif etype == "assistant.reasoning":
                if isinstance(d.get("content"), str) and d["content"].strip():
                    emit(role="assistant", kind=S.REASONING, text=d["content"], model=model, step_id=eid)
                    state["reasoned"] = True
            elif etype == "assistant.message":
                m = _str(d.get("model")) or model
                first: dict | None = None
                rt = d.get("reasoningText")
                if isinstance(rt, str) and rt.strip() and not state["reasoned"]:
                    first = emit(role="assistant", kind=S.REASONING, text=rt, model=m)
                state["reasoned"] = False
                content = d.get("content")
                if isinstance(content, str) and content.strip():
                    step = emit(role="assistant", kind=S.ASSISTANT_MESSAGE, text=content, model=m, step_id=_str(d.get("messageId")) or eid)
                    first = first or step
                for tr in d.get("toolRequests") or []:
                    if not isinstance(tr, dict):
                        continue
                    cid = _str(tr.get("toolCallId"))
                    if cid:
                        call_names[cid] = tr.get("name")
                        call_args[cid] = tr.get("arguments")
                        emitted_calls.add(cid)
                    step = emit(role="assistant", kind=S.TOOL_CALL, tool_name=tr.get("name"), tool_call_id=cid, tool_input=dumps(_parse_args(tr.get("arguments"))), model=m)
                    first = first or step
                if first is not None and isinstance(d.get("outputTokens"), int):
                    first["output_tokens"] = d["outputTokens"]
                state["last_msg"] = first
            elif etype == "assistant.usage":  # ephemeral; kept only if a version wrote it
                step = state["last_msg"]
                if step is not None and step.get("input_tokens") is None:
                    fields = {"input_tokens": "inputTokens", "cache_read_tokens": "cacheReadTokens", "cache_write_tokens": "cacheWriteTokens", "reasoning_tokens": "reasoningTokens"}
                    if step.get("output_tokens") is None:
                        fields["output_tokens"] = "outputTokens"
                    step.update({ours: d[theirs] for ours, theirs in fields.items() if isinstance(d.get(theirs), int)})
            elif etype == "tool.execution_start":
                cid = _str(d.get("toolCallId"))
                if cid:
                    call_names.setdefault(cid, d.get("toolName"))
                    call_args.setdefault(cid, d.get("arguments"))
                if cid and cid in emitted_calls:
                    continue
                if cid:
                    emitted_calls.add(cid)
                emit(role="assistant", kind=S.TOOL_CALL, tool_name=d.get("toolName"), tool_call_id=cid, tool_input=dumps(_parse_args(d.get("arguments"))), model=_str(d.get("model")) or model)
            elif etype == "tool.execution_complete":
                cid = _str(d.get("toolCallId"))
                ok = d.get("success") is not False
                err = _obj(d.get("error"))
                out = _cli_result_text(d.get("result")) if d.get("result") is not None else None
                if not ok and err.get("message"):
                    out = f"{out}\n{err['message']}" if out else err["message"]
                emit(role="tool", kind=S.TOOL_RESULT, tool_name=call_names.get(cid or ""), tool_call_id=cid, tool_output=out, is_error=not ok)
            elif etype == "abort":
                emit(role="system", kind=S.SYSTEM, text=ABORTED)
            elif etype in ("session.error", "session.warning"):
                if isinstance(d.get("message"), str) and d["message"].strip():
                    emit(role="system", kind=S.SYSTEM, text=d["message"], is_error=etype == "session.error")
            elif etype in ("system.notification", "skill.invoked"):
                if isinstance(d.get("content"), str) and d["content"].strip():
                    emit(role="system", kind=S.SYSTEM, text=d["content"])
            elif etype == "session.compaction_complete":
                if isinstance(d.get("summaryContent"), str) and d["summaryContent"].strip():
                    emit(role="system", kind=S.SYSTEM, text=d["summaryContent"])
            elif etype in ("subagent.started", "custom_agent.started"):
                cid = _str(d.get("toolCallId"))
                if cid:
                    ch = children.setdefault(cid, {"steps": []})
                    ch.update(title=d.get("agentDisplayName") or d.get("agentName"), agent_name=d.get("agentName"), model=_str(d.get("model")))
            elif etype in ("subagent.failed", "custom_agent.failed"):
                cid = _str(d.get("toolCallId"))
                if cid and isinstance(d.get("error"), str):
                    children.setdefault(cid, {"steps": []})["steps"].append(S.new_step(timestamp=ts, role="system", kind=S.SYSTEM, text=d["error"], is_error=True, is_sidechain=True))
            elif etype == "session.shutdown":
                shutdown = {k: d.get(k) for k in ("codeChanges", "modelMetrics", "totalPremiumRequests", "currentModel") if d.get(k) is not None}
                model = _str(d.get("currentModel")) or model
            # session.info / hook.* / permission.* / system.message (the system prompt) and the
            # remaining bookkeeping events carry no transcript text and are skipped.

        title = ws.get("name") or ws.get("summary")
        extra = {
            "layout": "session-folder" if folder else "flat-jsonl",
            **ctx_extra,
            "repository": ws.get("repository") or ctx_extra.get("repository"),
            "branch": ws.get("branch") or ctx_extra.get("branch"),
            "git_root": ws.get("git_root") or ctx_extra.get("git_root"),
            **{k: v for k, v in shutdown.items()},
        }
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": sid,
            "started_at": started or S.parse_ts(ws.get("created_at")),
            "title": title if isinstance(title, str) and title.strip() else None,
            "cwd": cwd,
            "model": model,
            "agent_version": version,
            "parent_session_id": parent_session,
            "extra": dumps({k: v for k, v in extra.items() if v not in (None, "")}),
        }
        out = [Parsed(meta=meta, steps=main)] if main else []
        for key, ch in children.items():
            steps = ch["steps"]
            if not steps:
                continue
            if not any(s["kind"] == S.USER_MESSAGE for s in steps):
                prompt = _parse_args(call_args.get(key))
                prompt = prompt.get("prompt") if isinstance(prompt, dict) else None
                if isinstance(prompt, str) and prompt.strip():
                    steps.insert(0, S.new_step(timestamp=steps[0].get("timestamp"), role="user", kind=S.USER_MESSAGE, text=prompt, prompt_source="subagent", is_sidechain=True))
            cmeta = {
                **meta,
                "session_id": f"{sid}:{key}",
                "title": ch.get("title"),
                "model": ch.get("model") or next((s["model"] for s in steps if s.get("model")), None) or model,
                "started_at": next((s["timestamp"] for s in steps if s.get("timestamp")), None),
                "parent_session_id": sid,
                "extra": dumps({k: v for k, v in {"parent_tool_call_id": key, "agent_name": ch.get("agent_name"), "parent_tool_name": call_names.get(key)}.items() if v}),
            }
            out.append(Parsed(meta=cmeta, steps=steps))
        return out

    # ---- history-session-state/*.json (Sept - Oct 2025) ---------------------------------------------------

    def _parse_history(self, path: Path) -> list[Parsed]:
        data = _read_json(path)
        if not isinstance(data, dict) or not isinstance(data.get("chatMessages"), list):
            return []
        m = _LEGACY_NAME.match(path.stem)
        sid = _str(data.get("sessionId")) or (m.group(1) if m else path.stem)
        start = S.parse_ts(data.get("startTime")) or (S.parse_ts(int(m.group(2))) if m else None)
        model = data.get("selectedModel") if isinstance(data.get("selectedModel"), str) else None

        # Timestamps come from the timeline: user entries in order, tool calls by id.
        timeline = [t for t in data.get("timeline") or [] if isinstance(t, dict)]
        user_ts = [S.parse_ts(t.get("timestamp")) for t in timeline if t.get("type") == "user"]
        reply_ts = [S.parse_ts(t.get("timestamp")) for t in timeline if t.get("type") == "copilot"]
        call_ts: dict[str, tuple] = {}
        for t in timeline:
            cid = t.get("callId")
            if isinstance(cid, str):
                req, done = call_ts.get(cid, (None, None))
                if t.get("type") == "tool_call_requested":
                    req = S.parse_ts(t.get("timestamp"))
                elif t.get("type") == "tool_call_completed":
                    done = S.parse_ts(t.get("timestamp"))
                    if _obj(t.get("result")).get("type") in ("failure", "rejected", "denied"):
                        call_ts[cid + "\0err"] = (True, _obj(t.get("result")).get("type"))
                call_ts[cid] = (req, done)
        ui, ri = iter(user_ts), iter(reply_ts)
        names: dict[str, str] = {}
        steps: list[dict] = []
        last_ts = start
        for msg in data["chatMessages"]:
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            text = _content_text(msg.get("content"))
            raw = _slim(msg)
            if role == "user":
                ts = next(ui, None) or last_ts
                if text:
                    rm = _REMINDER.search(text)
                    body = (text[: rm.start()] if rm else text).strip()
                    reminder = rm.group(0).strip() if rm else None
                    if body:
                        kind = S.USER_COMMAND if body.startswith("/") else S.USER_MESSAGE
                        steps.append(S.new_step(timestamp=ts, role="user", kind=kind, text=body, prompt_source="human", raw=raw))
                        raw = None
                    if reminder:
                        steps.append(S.new_step(timestamp=ts, role="system", kind=S.SYSTEM, text=reminder, raw=raw))
                last_ts = ts
            elif role == "assistant":
                calls = [c for c in msg.get("tool_calls") or [] if isinstance(c, dict)]
                first_call = _str(calls[0].get("id")) if calls else None
                ts = (call_ts.get(first_call or "", (None, None))[0] if first_call else None) or (next(ri, None) if text else None) or last_ts
                if text and text.strip():
                    steps.append(S.new_step(timestamp=ts, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=model, raw=raw))
                    raw = None
                for c in calls:
                    fn = _obj(c.get("function"))
                    cid = _str(c.get("id"))
                    if cid:
                        names[cid] = fn.get("name")
                    cts = call_ts.get(cid or "", (None, None))[0] or ts
                    steps.append(S.new_step(timestamp=cts, role="assistant", kind=S.TOOL_CALL, tool_name=fn.get("name"), tool_call_id=cid, tool_input=dumps(_parse_args(fn.get("arguments"))), model=model, raw=raw))
                    raw = None
                last_ts = ts
            elif role == "tool":
                cid = _str(msg.get("tool_call_id"))
                ts = call_ts.get(cid or "", (None, None))[1] or last_ts
                err = call_ts.get((cid or "") + "\0err")
                out = text
                if err and err[1] in ("rejected", "denied"):
                    out = f"{REJECTED} {text}" if text else REJECTED
                steps.append(S.new_step(timestamp=ts, role="tool", kind=S.TOOL_RESULT, tool_name=names.get(cid or ""), tool_call_id=cid, tool_output=out, is_error=bool(err), raw=raw))
                last_ts = ts
            # system / developer messages (the system prompt) are skipped
        for t in timeline:  # errors shown to the person are only in the timeline; slot each in by time
            if t.get("type") == "error" and isinstance(t.get("text"), str) and t["text"].strip():
                ets = S.parse_ts(t.get("timestamp"))
                at = next((i for i, s in enumerate(steps) if ets and s["timestamp"] and s["timestamp"] > ets), len(steps))
                steps.insert(at, S.new_step(timestamp=ets, role="system", kind=S.SYSTEM, text=t["text"], is_error=True))
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": sid,
            "started_at": start,
            "title": None,
            "cwd": None,
            "model": model,
            "extra": dumps({"layout": "history-session-state"}),
        }
        return [Parsed(meta=meta, steps=steps)] if steps else []
