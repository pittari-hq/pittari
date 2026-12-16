"""Continue adapter (the VS Code / JetBrains extension and the ``cn`` CLI).

Checked against the Continue source (``continuedev/continue`` main at 5522c6f, VS Code extension
1.3.40): ``core/util/paths.ts``, ``core/util/history.ts``, ``core/index.d.ts`` (``Session``,
``ChatHistoryItem``, ``ChatMessage``, ``ToolCallState``, ``Usage``), ``extensions/cli/src/session.ts``,
``extensions/cli/src/stream/{handleToolCalls,streamChatResponse.helpers}.ts``,
``gui/src/redux/thunks/streamResponseAfterToolCall.ts``.

* Sessions are ``<global dir>/sessions/<sessionId>.json`` (``{sessionId, title, workspaceDirectory,
  history, mode?, chatModelTitle?, usage?}``); ``sessions/sessions.json`` is the IDE's index
  (``[{sessionId, title, dateCreated, workspaceDirectory}]``, ``dateCreated`` is epoch ms as a string).
  The global dir is ``$CONTINUE_GLOBAL_DIR`` or ``~/.continue`` on every OS. The CLI writes the same
  session files but no index entry; it dates a session by the file's creation time.
* ``history`` is a list of ``{message, contextItems, toolCallStates?, reasoning?, promptLogs?,
  conversationSummary?}``. Messages have roles user / assistant / thinking / system / tool; assistant
  ``toolCalls`` are OpenAI-style (``function.arguments`` is a JSON string) and may carry ``usage``.
* Tool results are ``role: "tool"`` messages (``toolCallId``); the CLI may instead keep them only as
  ``toolCallStates[].output`` (a list of context items) with ``status`` done / errored / canceled.
* ``workspaceDirectory`` is a URI in the IDEs (``file:///...``, or ``vscode-remote://...``) and a plain
  path in the CLI.
* Messages carry no timestamps. Only reasoning has ``startAt`` / ``endAt``; the session start comes from
  the index (or the file's creation time, as the CLI does).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint

_COMMAND = re.compile(r"^(/[A-Za-z][\w:.-]*)(\s|$)")
_INDEX = "sessions.json"
_DONE = ("done", "errored", "canceled")
_PLACEHOLDER_TITLES = ("New Session", "Untitled Session")  # core NEW_SESSION_TITLE, CLI DEFAULT_SESSION_TITLE


def continue_home() -> Path:
    """``CONTINUE_DATA_DIR`` (Pittari's override), then Continue's ``CONTINUE_GLOBAL_DIR``, then ``~/.continue``."""
    for var in ("CONTINUE_DATA_DIR", "CONTINUE_GLOBAL_DIR"):
        if env := os.environ.get(var, "").strip():
            return Path(env).expanduser().absolute()
    return Path("~/.continue").expanduser()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None


def _str(v: Any) -> str | None:
    return v.strip() if isinstance(v, str) and v.strip() else None


def _int(v: Any) -> int | None:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _text(content: Any) -> str | None:
    """Text of a MessageContent: a string or a list of text / imageUrl parts."""
    if isinstance(content, str):
        return content
    out = []
    for p in content if isinstance(content, list) else []:
        if isinstance(p, str):
            out.append(p)
        elif isinstance(p, dict):
            if isinstance(p.get("text"), str):
                out.append(p["text"])
            elif p.get("type") == "imageUrl":
                out.append("[image]")
    return "\n".join(out) if out else None


def _context_text(items: Any) -> str | None:
    """Context items (attached files, tool output) as text."""
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        body = it.get("content") if isinstance(it.get("content"), str) else ""
        name = _str(it.get("name"))
        out.append(f"{name}\n{body}".strip() if name and name not in body[:200] else body)
    text = "\n\n".join(x for x in out if x)
    return text or None


def _cwd(ws: Any) -> tuple[str | None, str | None]:
    """(path, original URI when it isn't a local file URI)."""
    ws = _str(ws)
    if not ws:
        return None, None
    if "://" not in ws:
        return ws, None
    u = urlparse(ws)
    path = unquote(u.path)
    if re.match(r"^/[A-Za-z]:[/\\]", path):  # file:///c%3A/Users/... on Windows
        path = path[1:]
    return (path or None), (None if u.scheme == "file" else ws)


_INDEX_CACHE: dict[str, tuple[str, dict[str, dict]]] = {}


def _index(sessions_dir: Path) -> dict[str, dict]:
    f = sessions_dir / _INDEX
    stamp = file_fingerprint(f)
    cached = _INDEX_CACHE.get(str(f))
    if cached and cached[0] == stamp:
        return cached[1]
    data = _read_json(f)
    items = {
        it["sessionId"]: it
        for it in (data if isinstance(data, list) else [])
        if isinstance(it, dict) and isinstance(it.get("sessionId"), str)
    }
    _INDEX_CACHE[str(f)] = (stamp, items)
    return items


def _created(path: Path, entry: dict) -> Any:
    raw = entry.get("dateCreated")
    if isinstance(raw, str) and raw.strip().isdigit():
        return int(raw.strip())
    if raw:
        return raw
    try:
        st = path.stat()
    except OSError:
        return None
    return getattr(st, "st_birthtime", None) or (st.st_ctime if os.name == "nt" else None)


class ContinueDev(Adapter):
    name = "continue"
    display_name = "Continue"

    def discover(self):
        sessions = continue_home() / "sessions"
        try:
            files = sorted(p for p in sessions.glob("*.json") if p.name != _INDEX)
        except OSError:
            return
        for p in files:
            yield Source(key=f"{self.name}:{p.stem}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        path = Path(path)
        data = _read_json(path)
        if not isinstance(data, dict) or not isinstance(data.get("history"), list):
            return []
        sid = _str(data.get("sessionId")) or path.stem
        entry = _index(path.parent).get(sid, {})
        history = [h for h in data["history"] if isinstance(h, dict)]
        session_model = _str(data.get("chatModelTitle"))
        answered = {
            m.get("toolCallId")
            for m in (h.get("message") if isinstance(h.get("message"), dict) else h for h in history)
            if isinstance(m, dict) and m.get("role") == "tool"
        }
        states: dict[str, dict] = {}
        names: dict[str, str | None] = {}
        steps: list[dict] = []
        start = S.parse_ts(_created(path, entry))

        for item in history:
            msg = item.get("message") if isinstance(item.get("message"), dict) else item
            role = msg.get("role")
            raw: str | None = dumps({k: v for k, v in msg.items() if k != "content"})

            def emit(**kw: Any) -> dict:
                nonlocal raw
                step = S.new_step(raw=raw, **kw)
                raw = None
                steps.append(step)
                return step

            if role == "user":
                text = _text(msg.get("content"))
                if text and text.strip():
                    kind = S.USER_COMMAND if _COMMAND.match(text.strip()) else S.USER_MESSAGE
                    emit(role="user", kind=kind, text=text, prompt_source="human", timestamp=start if not steps else None)
                if ctx := _context_text(item.get("contextItems")):
                    emit(role="system", kind=S.SYSTEM, text=ctx)
            elif role == "assistant":
                logs = item.get("promptLogs") if isinstance(item.get("promptLogs"), list) else []
                log = next((lg for lg in reversed(logs) if isinstance(lg, dict) and _str(lg.get("modelTitle"))), {})
                model = _str(log.get("modelTitle")) or session_model
                u = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
                pd = u.get("promptTokensDetails") if isinstance(u.get("promptTokensDetails"), dict) else {}
                cd = u.get("completionTokensDetails") if isinstance(u.get("completionTokensDetails"), dict) else {}
                usage = {
                    "input_tokens": _int(u.get("promptTokens")),
                    "output_tokens": _int(u.get("completionTokens")),
                    "cache_read_tokens": _int(pd.get("cachedTokens")),
                    "cache_write_tokens": _int(pd.get("cacheWriteTokens")),
                    "reasoning_tokens": _int(cd.get("reasoningTokens")),
                }
                usage = usage if any(v is not None for v in usage.values()) else {}

                def emit_model(**kw: Any) -> None:
                    nonlocal usage
                    emit(role="assistant", model=model, **usage, **kw)
                    usage = {}

                reasoning = item.get("reasoning") if isinstance(item.get("reasoning"), dict) else {}
                if (rtext := _str(reasoning.get("text"))) and not (steps and steps[-1]["kind"] == S.REASONING and steps[-1]["text"] == rtext):
                    emit_model(kind=S.REASONING, text=rtext, timestamp=S.parse_ts(reasoning.get("startAt")))
                if (text := _text(msg.get("content"))) and text.strip():
                    emit_model(kind=S.ASSISTANT_MESSAGE, text=text, timestamp=S.parse_ts(reasoning.get("endAt")))
                item_states = {
                    st["toolCallId"]: st
                    for st in (item.get("toolCallStates") if isinstance(item.get("toolCallStates"), list) else [])
                    if isinstance(st, dict) and isinstance(st.get("toolCallId"), str)
                }
                states.update(item_states)
                calls = [c for c in (msg.get("toolCalls") or []) if isinstance(c, dict)] if isinstance(msg.get("toolCalls"), list) else []
                if not calls:
                    calls = [st["toolCall"] for st in item_states.values() if isinstance(st.get("toolCall"), dict)]
                for c in calls:
                    fn = c.get("function") if isinstance(c.get("function"), dict) else {}
                    cid = c.get("id") if isinstance(c.get("id"), str) else None
                    name = fn.get("name") if isinstance(fn.get("name"), str) else None
                    names[cid or ""] = name
                    emit_model(kind=S.TOOL_CALL, tool_name=name, tool_call_id=cid, tool_input=dumps(fn.get("arguments")))
                    st = item_states.get(cid or "")
                    if st and cid not in answered and st.get("status") in _DONE:  # result kept only on the state
                        out = _context_text(st.get("output"))
                        if out is None and st.get("status") == "canceled":
                            out = "[rejected by user]"
                        emit(role="tool", kind=S.TOOL_RESULT, tool_name=name, tool_call_id=cid, tool_output=out, is_error=st.get("status") != "done")
            elif role == "thinking":
                if (text := _text(msg.get("content"))) and text.strip():
                    emit(role="assistant", kind=S.REASONING, text=text)
            elif role == "tool":
                cid = msg.get("toolCallId") if isinstance(msg.get("toolCallId"), str) else None
                st = states.get(cid or "", {})
                out = msg.get("content") if isinstance(msg.get("content"), str) else _text(msg.get("content"))
                emit(role="tool", kind=S.TOOL_RESULT, tool_name=names.get(cid or ""), tool_call_id=cid, tool_output=out, is_error=st.get("status") in ("errored", "canceled"))
            elif role == "system":
                if text := _text(msg.get("content")):
                    emit(role="system", kind=S.SYSTEM, text=text)
            if summary := _str(item.get("conversationSummary")):
                steps.append(S.new_step(role="system", kind=S.SYSTEM, text=summary))

        if not steps:
            return []
        cwd, uri = _cwd(data.get("workspaceDirectory") or entry.get("workspaceDirectory"))
        title = _str(data.get("title")) or _str(entry.get("title"))
        sess_usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        extra = {
            "mode": _str(data.get("mode")),
            "workspace_uri": uri,
            "total_cost": sess_usage.get("totalCost") if isinstance(sess_usage.get("totalCost"), (int, float)) else None,
        }
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": sid,
            "started_at": start,
            "title": None if title in _PLACEHOLDER_TITLES else title,
            "cwd": cwd,
            "model": session_model,
            "extra": dumps({k: v for k, v in extra.items() if v is not None}),
        }
        return [Parsed(meta=meta, steps=steps)]
