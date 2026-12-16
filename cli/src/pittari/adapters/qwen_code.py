"""Qwen Code adapter (github.com/QwenLM/qwen-code, a Gemini CLI fork).

Checked against the Qwen Code source: v0.29.9 (``packages/core/src/config/storage.ts``,
``utils/paths.ts``, ``services/chatRecordingService.ts``, ``utils/transcript-records.ts``,
``services/session-title-sidecar.ts``, ``agents/agent-transcript.ts``), v0.4.0 (the first JSONL
release) and v0.3.0 (the last Gemini-style release, ``services/chatRecordingService.ts``).

* **JSONL (v0.4 and later)**: ``<runtime>/projects/<sanitized cwd>/chats/<sessionId>.jsonl``. The
  sanitized cwd is the project path with every non-alphanumeric character replaced by ``-``. Each
  line is a ``ChatRecord``: ``uuid``, ``parentUuid``, ``sessionId``, ``timestamp``, ``type``
  (``user`` / ``assistant`` / ``tool_result`` / ``system``), optional ``subtype``, ``cwd``,
  ``version``, ``gitBranch``, ``message`` (a Gemini API ``Content``: ``role`` + ``parts``),
  ``usageMetadata``, ``model``, ``toolCallResult`` and ``systemPayload``. Records form a tree via
  ``parentUuid``; the conversation is the chain from the last conversation record back to the root
  (``/rewind`` leaves abandoned branches in the file). Records sharing a ``uuid`` are fragments of
  one message. ``<sessionId>.title.json`` next to the transcript may hold a display title.
* **Subagents**: ``<runtime>/projects/<sanitized cwd>/subagents/<parentSessionId>/agent-<id>.jsonl``
  (same record shape, ``isSidechain: true``) with an ``agent-<id>.meta.json`` sidecar.
* **Legacy (up to v0.3)**: ``<runtime>/tmp/<sha256 of cwd>/chats/session-<time>-<id8>.json``, Gemini
  CLI's single-document format with assistant messages typed ``qwen`` instead of ``gemini``.

``<runtime>`` is ``QWEN_RUNTIME_DIR``, else ``advanced.runtimeOutputDir`` from the global settings,
else the global ``.qwen`` directory (``QWEN_HOME``, default ``~/.qwen``).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint
from .gemini_cli import _join, _part_text, _resolve_cwd, _thought_text, _tool_output

_SESSION_FILE = re.compile(r"^[0-9a-fA-F-]{32,36}$")
_COMMAND = re.compile(r"^(/[A-Za-z][\w:.-]*|\?)(\s|$)")
_DONE = ("success", "error", "cancelled")
# system records that are not part of the conversation chain (transcript-records.ts)
_NON_CONVERSATION = {
    "session_sources_snapshot",
    "generated_ui_state",
    "session_artifact_event",
    "session_artifact_snapshot",
    "managed_session_header_v1",
    "managed_session_event_v1",
    "managed_session_commit_v1",
    "managed_session_snapshot_base_v1",
}
_SYSTEM_USER_SUBTYPES = ("notification", "agent_mention", "agent_message", "goal_runtime")


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None


def qwen_dirs() -> list[Path]:
    """Every runtime directory Qwen Code may write sessions to, most specific first.

    ``QWEN_CODE_DATA_DIR`` (Pittari's own override) replaces the whole list.
    """
    if env := os.environ.get("QWEN_CODE_DATA_DIR"):
        return [Path(env).expanduser()]
    out: list[Path] = []
    if env := os.environ.get("QWEN_RUNTIME_DIR"):
        out.append(Path(env).expanduser())
    home = Path(os.environ.get("QWEN_HOME") or "~/.qwen").expanduser()
    settings = _read_json(home / "settings.json")
    advanced = settings.get("advanced") if isinstance(settings, dict) else None
    custom = advanced.get("runtimeOutputDir") if isinstance(advanced, dict) else None
    if isinstance(custom, str) and (custom.startswith("~") or os.path.isabs(custom)):
        out.append(Path(custom).expanduser())  # relative values resolve per project; not followed
    out.append(home)
    seen: set[str] = set()
    return [p for p in out if not (str(p) in seen or seen.add(str(p)))]


# ---- record loading ----------------------------------------------------------


def _load_records(path: Path) -> list[dict]:
    out = []
    try:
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
    except OSError:
        return []
    return out


def _is_conversation(r: dict) -> bool:
    return not (r.get("type") == "system" and r.get("subtype") in _NON_CONVERSATION)


def _merge(fragments: list[dict]) -> dict:
    """One message from its fragments, as aggregateTranscriptRecordFragments does."""
    base = dict(fragments[0])
    msg = base.get("message") if isinstance(base.get("message"), dict) else None
    parts = list(msg.get("parts") or []) if msg else []
    for r in fragments[1:]:
        m = r.get("message")
        if isinstance(m, dict):
            parts += m.get("parts") or []
            msg = msg or m
        if r.get("usageMetadata"):
            base["usageMetadata"] = r["usageMetadata"]
        for k in ("toolCallResult", "model"):
            if r.get(k) and not base.get(k):
                base[k] = r[k]
        if isinstance(r.get("timestamp"), str) and r["timestamp"] > str(base.get("timestamp") or ""):
            base["timestamp"] = r["timestamp"]
    if msg is not None:
        base["message"] = {**msg, "parts": parts}
    return base


def _active_chain(records: list[dict]) -> list[dict]:
    """The records on the active branch, oldest first. Falls back to file order."""
    keyed = [r for r in records if isinstance(r.get("uuid"), str)]
    if not keyed:
        return records
    fragments: dict[str, list[dict]] = {}
    for r in keyed:
        if _is_conversation(r):
            fragments.setdefault(r["uuid"], []).append(r)
    leaf = next((r["uuid"] for r in reversed(keyed) if _is_conversation(r)), None)
    chain: list[dict] = []
    seen: set[str] = set()
    cur = leaf
    while cur and cur not in seen and cur in fragments:
        seen.add(cur)
        merged = _merge(fragments[cur])
        chain.append(merged)
        cur = merged.get("parentUuid")
    chain.reverse()
    return chain or records


# ---- step building -------------------------------------------------------------


def _parts(r: dict) -> list:
    m = r.get("message")
    parts = m.get("parts") if isinstance(m, dict) else None
    return [p for p in parts if p is not None] if isinstance(parts, list) else []


def _text(parts: Iterable[Any]) -> str | None:
    return _join(
        _part_text(p)
        for p in parts
        if not (isinstance(p, dict) and (p.get("thought") or "functionCall" in p or "functionResponse" in p))
    )


def _display(r: dict) -> str | None:
    payload = r.get("systemPayload")
    if isinstance(payload, dict) and isinstance(payload.get("displayText"), str) and payload["displayText"].strip():
        return payload["displayText"]
    return None


def _usage(meta: Any) -> dict:
    if not isinstance(meta, dict):
        return {}
    tok = dict(
        input_tokens=meta.get("promptTokenCount"),
        output_tokens=meta.get("candidatesTokenCount"),
        cache_read_tokens=meta.get("cachedContentTokenCount"),
        reasoning_tokens=meta.get("thoughtsTokenCount"),
    )
    return {k: v for k, v in tok.items() if isinstance(v, (int, float))}


def _response(fr: dict) -> tuple[str | None, bool]:
    resp = fr.get("response")
    if isinstance(resp, dict):
        if isinstance(resp.get("output"), str):
            return resp["output"], False
        if resp.get("error") is not None:
            err = resp["error"]
            return (err if isinstance(err, str) else dumps(err)), True
    return dumps(resp), False


def _compression_text(payload: Any) -> str:
    history = payload.get("compressedHistory") if isinstance(payload, dict) else None
    first = history[0] if isinstance(history, list) and history else None
    parts = first.get("parts") if isinstance(first, dict) else None
    return _text(parts if isinstance(parts, list) else []) or "chat_compression"


def _steps(records: list[dict], human: str) -> list[dict]:
    steps: list[dict] = []
    names: dict[str, str | None] = {}
    for r in records:
        rtype, sub = r.get("type"), r.get("subtype")
        ts = S.parse_ts(r.get("timestamp"))
        rid = r.get("uuid") if isinstance(r.get("uuid"), str) else None
        parts = _parts(r)
        raw: str | None = dumps(r)

        def emit(**kw: Any) -> None:
            nonlocal raw
            kw.setdefault("timestamp", ts)
            kw.setdefault("parent_id", rid)
            steps.append(S.new_step(raw=raw, **kw))
            raw = None  # attached once, to the first step this record produces

        if rtype == "user":
            text = _display(r) or _text(parts)
            if not text:
                continue
            if sub in _SYSTEM_USER_SUBTYPES:
                emit(role="system", kind=S.SYSTEM, text=text, step_id=rid)
            elif sub == "cron":
                emit(role="user", kind=S.USER_MESSAGE, text=text, step_id=rid, prompt_source="scheduled")
            elif r.get("provenance") == "mod_prompt":
                emit(role="user", kind=S.USER_MESSAGE, text=text, step_id=rid, prompt_source="system")
            elif _COMMAND.match(text.strip()):
                emit(role="user", kind=S.USER_COMMAND, text=text, step_id=rid, prompt_source=human)
            else:
                emit(role="user", kind=S.USER_MESSAGE, text=text, step_id=rid, prompt_source=human)

        elif rtype == "assistant":
            model = r.get("model") if isinstance(r.get("model"), str) else None
            usage = _usage(r.get("usageMetadata"))

            def emit_model(**kw: Any) -> None:
                nonlocal usage
                emit(role="assistant", model=model, **usage, **kw)
                usage = {}  # per-message token counts go on its first step

            if thought := _join(p.get("text") for p in parts if isinstance(p, dict) and p.get("thought")):
                emit_model(kind=S.REASONING, text=thought)
            if text := _text(parts):
                emit_model(kind=S.ASSISTANT_MESSAGE, text=text, step_id=rid)
            for p in parts:
                fc = p.get("functionCall") if isinstance(p, dict) else None
                if isinstance(fc, dict):
                    cid = fc.get("id") if isinstance(fc.get("id"), str) else None
                    if cid:
                        names[cid] = fc.get("name")
                    emit_model(kind=S.TOOL_CALL, tool_name=fc.get("name"), tool_call_id=cid, tool_input=dumps(fc.get("args")))

        elif rtype == "tool_result":
            tcr = r.get("toolCallResult") if isinstance(r.get("toolCallResult"), dict) else {}
            status = tcr.get("status")
            failed = status in ("error", "cancelled")
            responses = [p["functionResponse"] for p in parts if isinstance(p, dict) and isinstance(p.get("functionResponse"), dict)]
            media = _join(_part_text(p) for p in parts if not (isinstance(p, dict) and "functionResponse" in p))
            if not responses:
                display = tcr.get("resultDisplay")
                emit(role="tool", kind=S.TOOL_RESULT, tool_call_id=tcr.get("callId"), tool_name=names.get(tcr.get("callId") or ""), tool_output=display if isinstance(display, str) else (media or dumps(display)), is_error=failed)
            for fr in responses:
                cid = fr.get("id") if isinstance(fr.get("id"), str) else tcr.get("callId")
                out, err = _response(fr)
                if media and len(responses) == 1:
                    out = "\n".join(x for x in (out, media) if x)
                emit(role="tool", kind=S.TOOL_RESULT, tool_name=fr.get("name") or names.get(cid or ""), tool_call_id=cid, tool_output=out, is_error=err or failed)

        elif rtype == "system":
            payload = r.get("systemPayload") if isinstance(r.get("systemPayload"), dict) else {}
            if sub == "slash_command" and payload.get("phase") == "invocation" and isinstance(payload.get("rawCommand"), str):
                emit(role="user", kind=S.USER_COMMAND, text=payload["rawCommand"], step_id=rid, prompt_source=human)
            elif sub == "chat_compression":
                emit(role="system", kind=S.SYSTEM, text=_compression_text(payload), step_id=rid)
            elif sub in ("notification", "background_task_completed", "agent_launch_prompt") and (text := _display(r)):
                emit(role="system", kind=S.SYSTEM, text=text, step_id=rid)
            # every other system subtype is bookkeeping (telemetry, snapshots, titles, settings)
    return steps


def _last_payload(records: list[dict], subtype: str, key: str) -> Any:
    for r in reversed(records):
        p = r.get("systemPayload")
        if r.get("subtype") == subtype and isinstance(p, dict) and p.get(key):
            return p[key]
    return None


def _first(records: list[dict], key: str) -> Any:
    return next((r[key] for r in records if isinstance(r.get(key), str) and r[key] and r[key] != "unknown"), None)


# ---- legacy Gemini-style sessions ----------------------------------------------------


def _legacy_steps(data: dict) -> list[dict]:
    steps: list[dict] = []
    for m in data.get("messages") or []:
        if not isinstance(m, dict):
            continue
        ts = S.parse_ts(m.get("timestamp"))
        mid = m.get("id") if isinstance(m.get("id"), str) else None
        content = m.get("content")
        parts = content if isinstance(content, list) else [content] if content is not None else []
        raw: str | None = dumps({k: v for k, v in m.items() if k != "toolCalls"})

        def emit(**kw: Any) -> None:
            nonlocal raw
            kw.setdefault("timestamp", ts)
            steps.append(S.new_step(raw=raw, **kw))
            raw = None

        mtype = m.get("type")
        if mtype == "user":
            if text := _text(parts):
                kind = S.USER_COMMAND if _COMMAND.match(text.strip()) else S.USER_MESSAGE
                emit(role="user", kind=kind, text=text, step_id=mid, prompt_source="human")
        elif mtype in ("qwen", "gemini", "model", "assistant"):
            model = m.get("model") if isinstance(m.get("model"), str) else None
            tok = m.get("tokens") if isinstance(m.get("tokens"), dict) else {}
            usage = {k: v for k, v in dict(input_tokens=tok.get("input"), output_tokens=tok.get("output"), cache_read_tokens=tok.get("cached"), reasoning_tokens=tok.get("thoughts")).items() if v is not None}

            def emit_model(**kw: Any) -> None:
                nonlocal usage
                emit(role="assistant", model=model, **usage, **kw)
                usage = {}

            for th in m.get("thoughts") or []:
                if txt := _thought_text(th):
                    emit_model(kind=S.REASONING, text=txt, timestamp=(S.parse_ts(th.get("timestamp")) if isinstance(th, dict) else None) or ts, parent_id=mid)
            if text := _text(parts):
                emit_model(kind=S.ASSISTANT_MESSAGE, text=text, step_id=mid)
            for tc in m.get("toolCalls") or []:
                if not isinstance(tc, dict):
                    continue
                tts = S.parse_ts(tc.get("timestamp")) or ts
                emit_model(kind=S.TOOL_CALL, tool_name=tc.get("name"), tool_call_id=tc.get("id"), tool_input=dumps(tc.get("args")), timestamp=tts, parent_id=mid)
                if tc.get("result") is None and tc.get("status") not in _DONE:
                    continue
                out, err = _tool_output(tc.get("result"))
                emit(role="tool", kind=S.TOOL_RESULT, tool_name=tc.get("name"), tool_call_id=tc.get("id"), tool_output=out if out is not None else dumps(tc.get("resultDisplay")), is_error=err or tc.get("status") in ("error", "cancelled"), timestamp=tts, parent_id=mid)
        elif (text := _text(parts)) and mtype in ("info", "warning", "error"):
            emit(role="system", kind=S.SYSTEM, text=text, step_id=mid, is_error=mtype == "error")
    return steps


class QwenCode(Adapter):
    name = "qwen-code"
    display_name = "Qwen Code"

    def discover(self):
        best: dict[str, tuple[int, Path, Path | None]] = {}

        def offer(key: str, path: Path, side: Path | None) -> None:
            try:
                mtime = path.stat().st_mtime_ns
            except OSError:
                return
            if key not in best or mtime > best[key][0]:
                best[key] = (mtime, path, side)

        for root in qwen_dirs():
            projects = root / "projects"
            if projects.is_dir():
                for p in projects.glob("*/chats/*.jsonl"):
                    if _SESSION_FILE.match(p.stem):
                        offer(p.stem, p, p.with_name(p.stem + ".title.json"))
                for p in projects.glob("*/subagents/*/agent-*.jsonl"):
                    offer(f"{p.parent.name}/{p.stem}", p, p.with_name(p.stem + ".meta.json"))
            tmp = root / "tmp"
            if tmp.is_dir():
                for p in tmp.glob("*/chats/session-*.json"):
                    offer(f"legacy/{p.stem}", p, None)
        for key, (_, p, side) in sorted(best.items()):
            yield Source(key=f"{self.name}:{key}", path=p, fingerprint=file_fingerprint(p, *([side] if side else [])))

    def parse(self, path: Path) -> list[Parsed]:
        path = Path(path)
        if path.suffix == ".json":
            return self._parse_legacy(path)
        records = _load_records(path)
        if not records:
            return []
        subagent = path.name.startswith("agent-") and path.parent.parent.name == "subagents"
        chain = _active_chain(records)
        steps = _steps(chain, "subagent" if subagent else "human")
        if not steps:
            return []
        sid = _first(records, "sessionId") or path.stem
        extra: dict[str, Any] = {"project_dir": path.parent.parent.name if not subagent else path.parents[2].name}
        title = _last_payload(records, "custom_title", "customTitle")
        parent = _last_payload(records, "parent_session", "parentSessionId")
        if subagent:
            info = _read_json(path.with_name(path.stem + ".meta.json"))
            info = info if isinstance(info, dict) else {}
            agent_id = info.get("agentId") or path.stem.removeprefix("agent-")
            parent = info.get("parentSessionId") or path.parent.name
            title = info.get("description") if isinstance(info.get("description"), str) else None
            extra.update(agent_id=agent_id, agent_type=info.get("agentType") or _first(records, "agentName"), tool_use_id=info.get("toolUseId"), parent_agent_id=info.get("parentAgentId"))
            sid = f"{path.parent.name}:{agent_id}"
        elif not title:
            side = _read_json(path.with_name(path.stem + ".title.json"))
            if isinstance(side, dict) and isinstance(side.get("displayName"), str):
                title = side["displayName"]
        forked = next((r["forkedFrom"] for r in records if isinstance(r.get("forkedFrom"), dict)), None)
        if forked:
            extra["forked_from"] = forked.get("sessionId")
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": sid,
            "started_at": S.parse_ts(_first(records, "timestamp")),
            "title": title if isinstance(title, str) and title.strip() else None,
            "cwd": _first(records, "cwd"),
            "model": _last_payload(records, "session_model", "modelId"),
            "agent_version": _first(records, "version"),
            "git_branch": _first(records, "gitBranch"),
            "parent_session_id": parent if isinstance(parent, str) else None,
            "extra": dumps({k: v for k, v in extra.items() if v is not None}),
        }
        return [Parsed(meta=meta, steps=steps)]

    def _parse_legacy(self, path: Path) -> list[Parsed]:
        data = _read_json(path)
        if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
            return []
        steps = _legacy_steps(data)
        if not steps:
            return []
        cwd, how = _resolve_cwd(path, data)
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": data.get("sessionId") if isinstance(data.get("sessionId"), str) else path.stem,
            "started_at": S.parse_ts(data.get("startTime")),
            "title": data.get("summary") if isinstance(data.get("summary"), str) else None,
            "cwd": cwd,
            "extra": dumps({k: v for k, v in {"storage": "legacy", "project_hash": data.get("projectHash"), "cwd_source": how}.items() if v}),
        }
        return [Parsed(meta=meta, steps=steps)]
