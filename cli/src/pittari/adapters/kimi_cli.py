"""Kimi CLI adapter (Kimi Code CLI, github.com/MoonshotAI/kimi-cli).

On-disk format, checked against the kimi-cli source at v1.52.0 (``src/kimi_cli/share.py``,
``metadata.py``, ``session.py``, ``session_state.py``, ``soul/context.py``, ``soul/kimisoul.py``,
``wire/file.py``, ``wire/types.py``, ``wire/__init__.py``, ``subagents/store.py``,
``packages/kosong/src/kosong/message.py``, ``kosong/tooling/__init__.py``,
``kosong/chat_provider/__init__.py``) and ``docs/en/configuration/data-locations.md``:

* Everything is under the share dir, ``~/.kimi`` or ``$KIMI_SHARE_DIR``. ``kimi.json`` lists the
  work dirs (``work_dirs[].path`` / ``.kaos``). A work dir's sessions are in
  ``sessions/<md5(path)>/`` (``<kaos>_<md5(path)>`` for a non-local KAOS), one folder per session:
  ``<session id>/wire.jsonl``, ``context.jsonl`` and ``state.json``. Before v0.4x the context was
  ``sessions/<md5>/<session id>.jsonl`` with no wire log.
* ``wire.jsonl`` is the append-only event log: a ``{"type":"metadata","protocol_version"}`` line,
  then ``{"timestamp": <epoch s>, "message": {"type": <event>, "payload": {...}}}`` records. Streamed
  deltas are merged before they are written. This adapter reads the wire log because it keeps
  every turn with timestamps and token usage, while ``context.jsonl`` is rewritten by ``/clear``,
  undo and compaction. ``context.jsonl`` (kosong ``Message`` lines plus ``_system_prompt``,
  ``_checkpoint`` and ``_usage`` records, no timestamps) is read only when there is no wire log.
* ``state.json``: ``custom_title`` (set by ``/title``, a fork, or generated), ``additional_dirs``.
* Subagents (the ``Agent`` tool, v1.2x+) keep their own ``subagents/<agent id>/wire.jsonl``,
  ``context.jsonl`` and ``meta.json`` (``subagent_type``, ``launch_spec.effective_model``) inside
  the parent session folder; each is read as a child session. The parent's wire log also relays
  them as ``SubagentEvent`` records, which are skipped here. Older ``Task`` subagents exist only as
  those relayed events and are not split out.
* The model is not recorded for main sessions. ``imported_sessions/`` (copies imported with
  ``kimi vis``) and ``/btw`` side questions are not read.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint

ABORTED = "turn_aborted"  # matches schema.INTERRUPT_MARKERS
_CHECKPOINT = re.compile(r"^<system>CHECKPOINT \d+</system>$")
_COMMAND = re.compile(r"^/[A-Za-z0-9_-]+")
_PART_TYPES = ("ContentPart", "TextPart", "ThinkPart", "ImageURLPart", "AudioURLPart", "VideoURLPart")


def kimi_share_dir() -> Path:
    """``KIMI_DATA_DIR`` is Pittari's override, ``KIMI_SHARE_DIR`` the tool's own."""
    env = os.environ.get("KIMI_DATA_DIR") or os.environ.get("KIMI_SHARE_DIR")
    return Path(env or "~/.kimi").expanduser()


def _read_json(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None


def _jsonl(p: Path) -> list[dict]:
    out = []
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line, strict=False)
                except ValueError:
                    continue
                if isinstance(d, dict):
                    out.append(d)
    except OSError:
        return []
    return out


def _work_dirs(share: Path) -> dict[str, str]:
    """Session folder name -> work dir path, from ``kimi.json``."""
    data = _read_json(share / "kimi.json")
    out: dict[str, str] = {}
    for wd in data.get("work_dirs") or [] if isinstance(data, dict) else []:
        if not isinstance(wd, dict) or not isinstance(wd.get("path"), str):
            continue
        digest = hashlib.md5(wd["path"].encode("utf-8")).hexdigest()
        kaos = wd.get("kaos") or "local"
        out[digest if kaos == "local" else f"{kaos}_{digest}"] = wd["path"]
    return out


def _text(content: Any) -> str | None:
    """Text of a str or a list of kosong content parts (thinking excluded)."""
    if isinstance(content, str):
        return content if content.strip() else None
    out = []
    for p in content if isinstance(content, list) else []:
        if isinstance(p, str):
            out.append(p)
        elif isinstance(p, dict):
            t = p.get("type")
            if t == "text" and isinstance(p.get("text"), str):
                out.append(p["text"])
            elif t in ("image_url", "audio_url", "video_url"):
                out.append(f"[{t.removesuffix('_url')}]")
    text = "\n".join(x for x in out if x)
    return text if text.strip() else None


def _args(v: Any) -> str | None:
    """Tool arguments as JSON text (they are stored as a JSON string)."""
    if isinstance(v, str):
        try:
            return dumps(json.loads(v))
        except ValueError:
            return v or None
    return dumps(v)


def _usage(u: Any) -> dict:
    if not isinstance(u, dict):
        return {}
    return dict(
        input_tokens=u.get("input_other"),
        output_tokens=u.get("output"),
        cache_read_tokens=u.get("input_cache_read"),
        cache_write_tokens=u.get("input_cache_creation"),
    )


def _slim(rec: dict) -> str | None:
    msg = rec.get("message")
    payload = msg.get("payload") if isinstance(msg, dict) else None
    if isinstance(payload, dict) and isinstance(payload.get("return_value"), dict):
        rv = {k: v for k, v in payload["return_value"].items() if k != "display"}
        rec = {**rec, "message": {**msg, "payload": {**payload, "return_value": rv}}}
    return dumps(rec)


class KimiCli(Adapter):
    name = "kimi"
    display_name = "Kimi CLI"

    # ---- discovery ---------------------------------------------------------

    def discover(self) -> Iterable[Source]:
        root = kimi_share_dir() / "sessions"
        if not root.is_dir():
            return
        for d in sorted(root.glob("*/*/")):
            wire, ctx = d / "wire.jsonl", d / "context.jsonl"
            if not (wire.is_file() or ctx.is_file()):
                continue
            yield Source(key=f"{self.name}:{d.name}", path=d, fingerprint=file_fingerprint(wire, ctx, d / "state.json"))
            for sub in sorted((d / "subagents").glob("*/")):
                sw, sc = sub / "wire.jsonl", sub / "context.jsonl"
                if sw.is_file() or sc.is_file():
                    yield Source(key=f"{self.name}:{d.name}-{sub.name}", path=sub, fingerprint=file_fingerprint(sw, sc, sub / "meta.json"))
        for p in sorted(root.glob("*/*.jsonl")):  # pre-folder layout: the context file only
            if not (p.parent / p.stem).is_dir():
                yield Source(key=f"{self.name}:{p.stem}", path=p, fingerprint=file_fingerprint(p))

    # ---- parsing -----------------------------------------------------------

    def parse(self, path: Path) -> list[Parsed]:
        path = Path(path)
        try:
            return self._parse(path)
        except (OSError, ValueError, TypeError, AttributeError):
            return []

    def _parse(self, path: Path) -> list[Parsed]:
        if path.is_file():  # legacy <md5>/<sid>.jsonl
            folder, sid, parent_sid, wire, ctx = path.parent, path.stem, None, None, path
            work_key, state, sub_meta = path.parent.name, {}, {}
        else:
            is_sub = path.parent.name == "subagents"
            session_dir = path.parent.parent if is_sub else path
            folder = session_dir.parent
            work_key = folder.name
            parent_sid = session_dir.name if is_sub else None
            sid = f"{session_dir.name}-{path.name}" if is_sub else path.name
            wire, ctx = path / "wire.jsonl", path / "context.jsonl"
            state = _read_json(session_dir / "state.json") if not is_sub else {}
            sub_meta = _read_json(path / "meta.json") if is_sub else {}
        state = state if isinstance(state, dict) else {}
        sub_meta = sub_meta if isinstance(sub_meta, dict) else {}

        records = _jsonl(wire) if wire is not None else []
        if any(isinstance(r.get("message"), dict) for r in records):
            steps = self._from_wire(records, subagent=parent_sid is not None)
            storage = "wire"
        else:
            steps = self._from_context(_jsonl(ctx), subagent=parent_sid is not None)
            storage = "context"
        if not steps:
            return []

        cwd = _work_dirs(folder.parent.parent).get(work_key)  # <share>/sessions/<work dir hash>/
        launch = sub_meta.get("launch_spec") if isinstance(sub_meta.get("launch_spec"), dict) else {}
        model = launch.get("effective_model") or launch.get("model_override")
        if model:
            for s in steps:
                if s["role"] == "assistant" and s["model"] is None:
                    s["model"] = model
        title = state.get("custom_title") if isinstance(state.get("custom_title"), str) else None
        if parent_sid and isinstance(sub_meta.get("description"), str):
            title = sub_meta["description"] or None
        started = next((s["timestamp"] for s in steps if s["timestamp"] is not None), None)
        if started is None and parent_sid:
            started = S.parse_ts(sub_meta.get("created_at"))
        extra = {
            "storage": storage,
            "work_dir_hash": work_key,
            "additional_dirs": state.get("additional_dirs") or None,
            "subagent_type": sub_meta.get("subagent_type"),
        }
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": sid,
            "started_at": started,
            "title": title,
            "cwd": cwd,
            "model": model if isinstance(model, str) else None,
            "parent_session_id": parent_sid,
            "extra": dumps({k: v for k, v in extra.items() if v is not None}),
        }
        return [Parsed(meta=meta, steps=steps)]

    # ---- wire.jsonl ----------------------------------------------------------

    def _from_wire(self, records: list[dict], subagent: bool) -> list[dict]:
        human = "subagent" if subagent else "human"
        steps: list[dict] = []
        calls: dict[str, str | None] = {}
        step_start = 0  # index of the first step of the current LLM step
        for rec in records:
            msg = rec.get("message")
            if not isinstance(msg, dict):
                continue
            mtype, p = msg.get("type"), msg.get("payload")
            if not isinstance(p, dict):
                continue
            ts = S.parse_ts(rec.get("timestamp"))
            raw: str | None = _slim(rec)

            def emit(**kw: Any) -> None:
                nonlocal raw
                steps.append(S.new_step(timestamp=ts, raw=raw, **kw))
                raw = None

            if mtype in ("TurnBegin", "SteerInput"):
                text = _text(p.get("user_input"))
                if text:
                    kind = S.USER_COMMAND if mtype == "TurnBegin" and _COMMAND.match(text.strip()) else S.USER_MESSAGE
                    emit(role="user", kind=kind, text=text, prompt_source=human)
                step_start = len(steps)
            elif mtype == "StepBegin":
                step_start = len(steps)
            elif mtype in _PART_TYPES:
                pt = p.get("type")
                if pt == "think":
                    if isinstance(p.get("think"), str) and p["think"].strip():
                        emit(role="assistant", kind=S.REASONING, text=p["think"])
                elif text := _text([p]):
                    emit(role="assistant", kind=S.ASSISTANT_MESSAGE, text=text)
            elif mtype == "ToolCall":
                fn = p.get("function") if isinstance(p.get("function"), dict) else {}
                cid = p.get("id") if isinstance(p.get("id"), str) else None
                calls[cid or ""] = fn.get("name")
                emit(role="assistant", kind=S.TOOL_CALL, tool_name=fn.get("name"), tool_call_id=cid, tool_input=fn.get("arguments"))
            elif mtype == "ToolCallPart":  # an unmerged argument delta for the last call
                last = next((s for s in reversed(steps) if s["kind"] == S.TOOL_CALL), None)
                if last is not None and isinstance(p.get("arguments_part"), str):
                    last["tool_input"] = (last["tool_input"] or "") + p["arguments_part"]
            elif mtype == "ToolResult":
                cid = p.get("tool_call_id") if isinstance(p.get("tool_call_id"), str) else None
                rv = p.get("return_value") if isinstance(p.get("return_value"), dict) else {}
                out = _text(rv.get("output"))
                if not out and isinstance(rv.get("message"), str):
                    out = rv["message"] or None
                emit(role="tool", kind=S.TOOL_RESULT, tool_name=calls.get(cid or ""), tool_call_id=cid, tool_output=out, is_error=bool(rv.get("is_error")))
            elif mtype == "StatusUpdate":
                usage = {k: v for k, v in _usage(p.get("token_usage")).items() if v is not None}
                first = next((s for s in steps[step_start:] if s["role"] == "assistant"), None)
                if usage and first is not None and first["output_tokens"] is None:
                    first.update(usage)
            elif mtype == "StepInterrupted":
                emit(role="system", kind=S.SYSTEM, text=ABORTED)
            # TurnEnd, StepRetry, Compaction*, MCP*, Hook*, Approval*, Question*, Notification,
            # PlanDisplay, Btw*, SubagentEvent (read from the subagent's own folder) are skipped.
        for s in steps:
            if s["kind"] == S.TOOL_CALL:
                s["tool_input"] = _args(s["tool_input"])
        return steps

    # ---- context.jsonl (no wire log) -----------------------------------------

    def _from_context(self, records: list[dict], subagent: bool) -> list[dict]:
        human = "subagent" if subagent else "human"
        steps: list[dict] = []
        calls: dict[str, str | None] = {}
        for m in records:
            role = m.get("role")
            raw: str | None = dumps(m)

            def emit(**kw: Any) -> None:
                nonlocal raw
                steps.append(S.new_step(raw=raw, **kw))
                raw = None

            if role == "user":
                text = _text(m.get("content"))
                if not text or _CHECKPOINT.match(text.strip()):
                    continue
                stripped = text.strip()
                if stripped.startswith("<system>"):
                    emit(role="system", kind=S.SYSTEM, text=text)
                else:
                    kind = S.USER_COMMAND if _COMMAND.match(stripped) else S.USER_MESSAGE
                    emit(role="user", kind=kind, text=text, prompt_source=human)
            elif role == "assistant":
                content = m.get("content")
                for part in content if isinstance(content, list) else [content]:
                    if isinstance(part, dict) and part.get("type") == "think":
                        if isinstance(part.get("think"), str) and part["think"].strip():
                            emit(role="assistant", kind=S.REASONING, text=part["think"])
                    elif text := _text([part] if isinstance(part, dict) else part):
                        emit(role="assistant", kind=S.ASSISTANT_MESSAGE, text=text)
                for tc in m.get("tool_calls") or []:
                    if not isinstance(tc, dict):
                        continue
                    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                    cid = tc.get("id") if isinstance(tc.get("id"), str) else None
                    calls[cid or ""] = fn.get("name")
                    emit(role="assistant", kind=S.TOOL_CALL, tool_name=fn.get("name"), tool_call_id=cid, tool_input=_args(fn.get("arguments")))
            elif role == "tool":
                cid = m.get("tool_call_id") if isinstance(m.get("tool_call_id"), str) else None
                emit(role="tool", kind=S.TOOL_RESULT, tool_name=calls.get(cid or ""), tool_call_id=cid, tool_output=_text(m.get("content")))
            # _system_prompt / _checkpoint / _usage / system records are skipped.
        return steps
