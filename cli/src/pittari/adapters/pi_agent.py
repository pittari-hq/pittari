"""Pi coding agent adapter (``pi``, github.com/badlogic/pi-mono, ``packages/coding-agent``).

On-disk format, checked against the pi-mono source at @earendil-works/pi-coding-agent v1.9.1
(``packages/coding-agent/src/core/session-manager.ts``, ``core/messages.ts``, ``src/config.ts``,
``src/main.ts``, ``core/agent-session.ts``, ``core/agent-session-runtime.ts`` and
``packages/ai/src/types.ts``):

* Sessions live in ``<agent dir>/sessions/--<cwd with / \\ : replaced by ->--/<timestamp>_<id>.jsonl``.
  The agent dir is ``~/.pi/agent`` or ``$PI_CODING_AGENT_DIR``. A custom session folder
  (``$PI_CODING_AGENT_SESSION_DIR``, ``--session-dir`` or ``sessionDir`` in the agent dir's
  ``settings.json``) holds the ``.jsonl`` files directly, without the per-cwd folders.
* Line 1 is the header ``{"type":"session","version":3,"id","timestamp","cwd","parentSession"?}``.
  Every other line is an entry with ``id`` / ``parentId``: the entries form a tree. Moving back in
  the tree (``/tree``, edit an earlier prompt) only moves an in-memory leaf pointer, so a file can
  hold abandoned branches. Pi itself resumes at the path from the *last* entry back to the root;
  this adapter reads that same active path and counts the rest in ``extra.off_branch_entries``.
  Version 1 files have no ids; their entries are one linear chain, as in pi's own migration.
* ``message`` entries hold ``user`` / ``assistant`` / ``toolResult`` / ``system`` messages
  (pi-ai types) and pi's own ``bashExecution`` (``!cmd``), ``custom``, ``branchSummary`` and
  ``compactionSummary`` messages. Other entries: ``compaction``, ``branch_summary``,
  ``custom_message`` (extension text sent to the model), ``session_info`` (the session name),
  ``model_change``, ``thinking_level_change``, ``label``, ``custom``, ``usage``, ``context_edit``.
* ``parentSession`` is the file a session was forked or cloned from. A fork copies the earlier
  entries, so it is not a subagent: it is kept as ``extra.forked_from``. Pi has no built-in subagents.
* System prompts (``system`` messages and ``compaction.systemMessage``) are not emitted.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterable

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint

ABORTED = "turn_aborted"  # matches schema.INTERRUPT_MARKERS


def pi_agent_dir() -> Path:
    """The agent dir (``~/.pi/agent``). ``PI_DATA_DIR`` is Pittari's override, ``PI_CODING_AGENT_DIR`` pi's."""
    env = os.environ.get("PI_DATA_DIR") or os.environ.get("PI_CODING_AGENT_DIR")
    return Path(env or "~/.pi/agent").expanduser()


def session_roots() -> list[Path]:
    """Every folder pi may have written sessions to."""
    agent = pi_agent_dir()
    out = [agent / "sessions"]
    if env := os.environ.get("PI_CODING_AGENT_SESSION_DIR"):
        out.append(Path(env).expanduser())
    try:
        settings = json.loads((agent / "settings.json").read_text(encoding="utf-8", errors="replace"))
        custom = settings.get("sessionDir") if isinstance(settings, dict) else None
        if isinstance(custom, str) and custom.strip():
            out.append(Path(custom.strip()).expanduser())
    except (OSError, ValueError):
        pass
    seen: set[str] = set()
    return [p for p in out if not (str(p) in seen or seen.add(str(p)))]


def _read_entries(path: Path) -> list[dict]:
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict):
                out.append(d)
    return out


def _active_path(entries: list[dict]) -> tuple[list[dict], int]:
    """(entries on the path from the last entry back to the root, entries left off it)."""
    if not entries:
        return [], 0
    if not any(isinstance(e.get("id"), str) for e in entries):  # version 1: linear
        return entries, 0
    by_id = {e["id"]: e for e in entries if isinstance(e.get("id"), str)}
    path: list[dict] = []
    seen: set[str] = set()
    cur: dict | None = entries[-1]
    while cur is not None:
        cid = cur.get("id")
        if isinstance(cid, str):
            if cid in seen:  # a cycle in a hand-edited file
                break
            seen.add(cid)
        path.append(cur)
        pid = cur.get("parentId")
        cur = by_id.get(pid) if isinstance(pid, str) else None
    path.reverse()
    return path, len(entries) - len(path)


def _text(content: Any) -> str | None:
    if isinstance(content, str):
        return content if content.strip() else None
    out = []
    for b in content if isinstance(content, list) else []:
        if isinstance(b, str):
            out.append(b)
        elif isinstance(b, dict):
            if b.get("type") == "text" and isinstance(b.get("text"), str):
                out.append(b["text"])
            elif b.get("type") == "image":
                out.append(f"[{b.get('mimeType') or 'image'}]")
    text = "\n".join(t for t in out if t)
    return text if text.strip() else None


def _usage(u: Any) -> dict:
    if not isinstance(u, dict):
        return {}
    return dict(
        input_tokens=u.get("input"),
        output_tokens=u.get("output"),
        cache_read_tokens=u.get("cacheRead"),
        cache_write_tokens=u.get("cacheWrite"),
        reasoning_tokens=u.get("reasoning"),
    )


def _slim(entry: dict) -> str | None:
    """The source entry without bulky payloads (images, signatures)."""
    msg = entry.get("message")
    if not isinstance(msg, dict):
        return dumps(entry)
    content = msg.get("content")
    if isinstance(content, list):
        slim = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "image":
                slim.append({"type": "image", "mimeType": b.get("mimeType")})
            elif isinstance(b, dict):
                slim.append({k: v for k, v in b.items() if k not in ("thinkingSignature", "textSignature", "thoughtSignature")})
            else:
                slim.append(b)
        msg = {**msg, "content": slim}
    return dumps({**entry, "message": msg})


def _sid_from_file(name: str) -> str:
    stem = name[: -len(".jsonl")] if name.endswith(".jsonl") else name
    return stem.split("_", 1)[1] if "_" in stem else stem


class PiAgent(Adapter):
    name = "pi"
    display_name = "Pi"

    def discover(self) -> Iterable[Source]:
        seen: set[str] = set()
        for root in session_roots():
            if not root.is_dir():
                continue
            for p in sorted([*root.glob("*.jsonl"), *root.glob("*/*.jsonl")]):
                key = str(p.resolve()) if p.exists() else str(p)
                if key in seen:
                    continue
                seen.add(key)
                yield Source(key=f"{self.name}:{_sid_from_file(p.name)}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        try:
            entries = _read_entries(Path(path))
        except OSError:
            return []
        header = next((e for e in entries if e.get("type") == "session"), None)
        if header is None:
            return []
        body = [e for e in entries if e.get("type") != "session"]
        active, off_branch = _active_path(body)

        title = None
        for e in body:  # the latest name wins, including an explicit clear
            if e.get("type") == "session_info":
                name = e.get("name")
                title = name.strip() if isinstance(name, str) and name.strip() else None

        steps: list[dict] = []
        models: list[str] = []
        for e in active:
            self._entry(e, steps, models)

        parent_file = header.get("parentSession")
        extra = {
            "version": header.get("version") or 1,
            "forked_from": _sid_from_file(os.path.basename(parent_file)) if isinstance(parent_file, str) and parent_file else None,
            "off_branch_entries": off_branch or None,
        }
        cwd = header.get("cwd")
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": header.get("id") or _sid_from_file(Path(path).name),
            "started_at": S.parse_ts(header.get("timestamp")),
            "title": title,
            "cwd": cwd if isinstance(cwd, str) and cwd else None,
            "model": models[-1] if models else None,
            "parent_session_id": None,
            "extra": dumps({k: v for k, v in extra.items() if v is not None}),
        }
        return [Parsed(meta=meta, steps=steps)] if steps else []

    # ---- one entry -----------------------------------------------------------

    def _entry(self, e: dict, steps: list[dict], models: list[str]) -> None:
        etype = e.get("type")
        eid = e.get("id") if isinstance(e.get("id"), str) else None
        ts = S.parse_ts(e.get("timestamp"))
        raw: str | None = _slim(e)

        def emit(**kw: Any) -> None:
            nonlocal raw
            kw.setdefault("timestamp", ts)
            kw.setdefault("parent_id", eid)
            steps.append(S.new_step(raw=raw, **kw))
            raw = None  # the source entry is attached once, to the first step it produces

        if etype == "message":
            msg = e.get("message")
            if isinstance(msg, dict):
                self._message(msg, eid, ts, emit, models)
        elif etype == "custom_message":
            if text := _text(e.get("content")):
                emit(role="system", kind=S.SYSTEM, text=text, step_id=eid)
        elif etype == "compaction":
            if isinstance(e.get("summary"), str) and e["summary"].strip():
                emit(role="system", kind=S.SYSTEM, text=e["summary"], step_id=eid)
        elif etype == "branch_summary":
            if isinstance(e.get("summary"), str) and e["summary"].strip():
                emit(role="system", kind=S.SYSTEM, text=e["summary"], step_id=eid)
        # session_info / model_change / thinking_level_change / label / custom / usage / context_edit
        # entries change state, not the conversation.

    def _message(self, msg: dict, eid: str | None, entry_ts: Any, emit: Any, models: list[str]) -> None:
        role = msg.get("role")
        ts = S.parse_ts(msg.get("timestamp")) or entry_ts
        if role == "user":
            text = _text(msg.get("content"))
            if not text:
                return
            stripped = text.lstrip()
            kind = S.USER_COMMAND if stripped.startswith(("/", "<skill ")) else S.USER_MESSAGE
            emit(role="user", kind=kind, text=text, step_id=eid, timestamp=ts, prompt_source="human")
        elif role == "assistant":
            model = msg.get("responseModel") or msg.get("model")
            model = model if isinstance(model, str) and model else None
            if model and (not models or models[-1] != model):
                models.append(model)
            usage = {k: v for k, v in _usage(msg.get("usage")).items() if v is not None}

            def emit_model(**kw: Any) -> None:
                nonlocal usage
                emit(**{"role": "assistant", "model": model, "timestamp": ts, **usage, **kw})
                usage = {}  # token counts go on the message's first step only

            content = msg.get("content")
            for b in content if isinstance(content, list) else []:
                if not isinstance(b, dict):
                    continue
                bt = b.get("type")
                if bt == "thinking":
                    text = b.get("thinking")
                    if isinstance(text, str) and text.strip():
                        emit_model(kind=S.REASONING, text=text)
                    elif b.get("redacted"):
                        emit_model(kind=S.REASONING, text="[redacted]")
                elif bt == "text":
                    if isinstance(b.get("text"), str) and b["text"].strip():
                        emit_model(kind=S.ASSISTANT_MESSAGE, text=b["text"], step_id=eid)
                elif bt == "toolCall":
                    args = b.get("arguments")
                    if b.get("argumentsError") and not args:
                        args = {"argumentsError": b["argumentsError"]}
                    emit_model(kind=S.TOOL_CALL, tool_name=b.get("name"), tool_call_id=b.get("id"), tool_input=dumps(args))
            stop = msg.get("stopReason")
            if stop == "aborted":
                emit_model(role="system", kind=S.SYSTEM, text=ABORTED)
            elif stop == "error":
                emit_model(role="system", kind=S.SYSTEM, text=msg.get("errorMessage") or "error", is_error=True)
        elif role == "toolResult":
            emit(
                role="tool",
                kind=S.TOOL_RESULT,
                tool_name=msg.get("toolName"),
                tool_call_id=msg.get("toolCallId"),
                tool_output=_text(msg.get("content")),
                is_error=bool(msg.get("isError")),
                timestamp=ts,
            )
        elif role == "bashExecution":  # the person ran `!cmd` themselves
            cmd = msg.get("command")
            if not isinstance(cmd, str) or not cmd.strip():
                return
            emit(role="user", kind=S.USER_COMMAND, text=f"!{cmd}", step_id=eid, timestamp=ts, prompt_source="human")
            code = msg.get("exitCode")
            out = msg.get("output") if isinstance(msg.get("output"), str) else ""
            failed = bool(msg.get("cancelled")) or (isinstance(code, int) and code != 0)
            emit(role="system", kind=S.SYSTEM, text=out or f"exit code {code}", is_error=failed, timestamp=ts)
        elif role == "custom":
            if text := _text(msg.get("content")):
                emit(role="system", kind=S.SYSTEM, text=text, step_id=eid, timestamp=ts)
        elif role in ("branchSummary", "compactionSummary"):
            if isinstance(msg.get("summary"), str) and msg["summary"].strip():
                emit(role="system", kind=S.SYSTEM, text=msg["summary"], step_id=eid, timestamp=ts)
        # role "system" (the system prompt) is not emitted.
