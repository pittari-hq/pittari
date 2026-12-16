"""Factory Droid adapter (the ``droid`` CLI from factory.ai).

Droid is closed source and Factory publishes no schema for its session files. The format below
comes from public descriptions (December 2026): kenn-io/agentsview (``internal/parser/factory.go``,
``factory_provider.go`` and ``docs/internal/session-format-sources.md``, which records ``version: 2``
transcripts rechecked against Droid output on 2026-11-16), ryoppippi/ccusage (``rust/adapters/droid``)
and Factory's hooks documentation (``transcript_path`` under ``~/.factory``).

* One ``<uuid>.jsonl`` per session under ``~/.factory/sessions/<cwd slug>/`` (the working folder
  with ``/`` replaced by ``-``; older files sit directly in ``sessions/``), plus a
  ``<uuid>.settings.json`` sidecar.
* Lines: ``session_start`` (``id``, ``title``, ``cwd``, and ``callingSessionId`` /
  ``callingToolUseId`` when another session's tool call started it), ``message`` (``id``,
  ``timestamp``, ``parentId``, ``message: {role, content, modelId, reasoningEffort, visibility,
  apiProvider}`` with Anthropic-style ``text`` / ``thinking`` / ``tool_use`` / ``tool_result`` /
  ``image`` blocks), and bookkeeping lines (``todo_state``, ``agent_turn_outcome``,
  ``compaction_state``, ``session_end``).
* ``visibility: "llm_only"`` on a user message is injected ``<system-reminder>`` context;
  ``"user_only"`` on user text is a UI notice. Nested Script tool calls also carry ``user_only``
  and are kept.
* No per-message usage. The sidecar holds session totals: ``tokenUsage`` (``inputTokens``,
  ``outputTokens``, ``cacheCreationTokens``, ``cacheReadTokens``, ``thinkingTokens``), ``model``,
  ``providerLock`` (``apiProviderLock`` before) and ``childInclusiveTokenUsageBySessionId`` (totals
  of the subagents it started, most of which leave no transcript).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint, flatten_content

_SESSION_ID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_REMINDER = re.compile(r"\s*<system-reminder>.*?</system-reminder>\s*", re.S)
_COMMAND = re.compile(r"^/[A-Za-z][\w:.-]*(\s|$)")
_SIDECAR = ".settings.json"


def factory_home() -> Path:
    if env := os.environ.get("DROID_DATA_DIR"):  # Pittari's own override
        return Path(env).expanduser()
    return Path("~/.factory").expanduser()  # %USERPROFILE%\.factory on Windows


def _sidecar(path: Path) -> Path:
    return path.with_name(path.stem + _SIDECAR)


def _read_json(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _tokens(usage: Any) -> dict:
    if not isinstance(usage, dict):
        return {}
    tok = dict(
        input_tokens=usage.get("inputTokens"),
        output_tokens=usage.get("outputTokens"),
        cache_write_tokens=usage.get("cacheCreationTokens"),
        cache_read_tokens=usage.get("cacheReadTokens"),
        reasoning_tokens=usage.get("thinkingTokens"),
    )
    return {k: v for k, v in tok.items() if isinstance(v, (int, float))}


def _peel(text: str) -> tuple[list[str], str]:
    """Split leading ``<system-reminder>`` blocks off a prompt."""
    found: list[str] = []
    pos = 0
    while m := _REMINDER.match(text, pos):
        found.append(m.group().strip())
        pos = m.end()
    return found, text[pos:]


def _result_text(content: Any) -> str | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        marked = [{"type": "text", "text": "[image]"} if isinstance(b, dict) and b.get("type") == "image" else b for b in content]
        return flatten_content(marked)
    return dumps(content) if content is not None else None


class FactoryDroid(Adapter):
    name = "droid"
    display_name = "Factory Droid"

    def discover(self):
        home = factory_home()
        best: dict[str, tuple[int, Path]] = {}
        for pattern in ("sessions/*.jsonl", "sessions/*/*.jsonl", "projects/*/*.jsonl"):
            for p in home.glob(pattern):
                if not _SESSION_ID.match(p.stem):
                    continue
                try:
                    mtime = p.stat().st_mtime_ns
                except OSError:
                    continue
                if p.stem not in best or mtime > best[p.stem][0]:
                    best[p.stem] = (mtime, p)
        for sid, (_, p) in sorted(best.items()):
            side = _sidecar(p)
            yield Source(key=f"{self.name}:{sid}", path=p, fingerprint=file_fingerprint(p, side))

    def parse(self, path: Path) -> list[Parsed]:
        path = Path(path)
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        head: dict = {}
        records: list[dict] = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            if d.get("type") == "session_start":
                head = d
            elif d.get("type") == "message" and isinstance(d.get("message"), dict):
                records.append(d)

        sid = path.stem
        parent = head.get("callingSessionId")
        parent = parent if isinstance(parent, str) and parent and parent != sid else None
        human = "subagent" if parent else "human"
        steps: list[dict] = []
        names: dict[str, Any] = {}
        last_ts = S.parse_ts(head.get("timestamp"))
        models: list[str] = []
        providers: list[str] = []
        for rec in records:
            msg = rec["message"]
            role = msg.get("role")
            if role not in ("user", "assistant"):
                continue
            ts = S.parse_ts(rec.get("timestamp")) or last_ts
            last_ts = ts
            rid = rec.get("id") if isinstance(rec.get("id"), str) else None
            visibility = msg.get("visibility")
            model = msg.get("modelId") if isinstance(msg.get("modelId"), str) and msg["modelId"] else None
            if model:
                models.append(model)
            if isinstance(msg.get("apiProvider"), str):
                providers.append(msg["apiProvider"])
            content = msg.get("content")
            blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content if isinstance(content, list) else []
            has_tools = any(isinstance(b, dict) and b.get("type") in ("tool_use", "tool_result") for b in blocks)
            raw: str | None = dumps(rec)
            first_model = model

            def emit(**kw: Any) -> None:
                nonlocal raw, first_model
                kw.setdefault("timestamp", ts)
                kw.setdefault("parent_id", rid)
                if kw.get("role") == "assistant":
                    kw.setdefault("model", first_model)
                    first_model = None  # the model goes on the message's first step
                steps.append(S.new_step(raw=raw, **kw))
                raw = None  # attached once, to the first step this record produces

            texts: list[str] = []

            def flush() -> None:
                text = "\n".join(t for t in texts if t)
                texts.clear()
                if not text.strip():
                    return
                if role == "assistant":
                    emit(role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, step_id=rid)
                    return
                if visibility == "llm_only" or (visibility == "user_only" and not has_tools):
                    emit(role="system", kind=S.SYSTEM, text=text, step_id=rid)
                    return
                reminders, rest = _peel(text)
                for r in reminders:
                    emit(role="system", kind=S.SYSTEM, text=r)
                if not rest.strip():
                    return
                if rest.lstrip().startswith("<system-reminder>"):  # unterminated reminder
                    emit(role="system", kind=S.SYSTEM, text=rest, step_id=rid)
                elif _COMMAND.match(rest.strip()):
                    emit(role="user", kind=S.USER_COMMAND, text=rest, step_id=rid, prompt_source=human)
                else:
                    emit(role="user", kind=S.USER_MESSAGE, text=rest, step_id=rid, prompt_source=human)

            for b in blocks:
                if not isinstance(b, dict):
                    continue
                t = b.get("type")
                if t == "text" and isinstance(b.get("text"), str):
                    texts.append(b["text"])
                elif t == "image":
                    texts.append("[image]")
                elif t == "thinking":
                    flush()
                    if isinstance(b.get("thinking"), str) and b["thinking"].strip():
                        emit(role="assistant", kind=S.REASONING, text=b["thinking"])
                elif t == "tool_use":
                    flush()
                    cid = b.get("id") if isinstance(b.get("id"), str) else None
                    if cid:
                        names[cid] = b.get("name")
                    emit(role="assistant", kind=S.TOOL_CALL, tool_name=b.get("name"), tool_call_id=cid, tool_input=dumps(b.get("input")))
                elif t == "tool_result":
                    flush()
                    cid = b.get("tool_use_id")
                    emit(role="tool", kind=S.TOOL_RESULT, tool_name=names.get(cid), tool_call_id=cid, tool_output=_result_text(b.get("content")), is_error=bool(b.get("is_error")))
            flush()

        if not steps:
            return []
        settings = _read_json(_sidecar(path))
        tokens = _tokens(settings.get("tokenUsage"))
        unrecorded = []
        children = settings.get("childInclusiveTokenUsageBySessionId")
        if isinstance(children, dict):
            # Most subagents leave no transcript; count those here. One with its own
            # transcript reports its own totals.
            for child, usage in children.items():
                if not path.with_name(f"{child}.jsonl").exists():
                    unrecorded.append(child)
                    for k, v in _tokens(usage).items():
                        tokens[k] = tokens.get(k, 0) + v
        provider = settings.get("providerLock") or settings.get("apiProviderLock") or (providers[-1] if providers else None)
        title = head.get("title")
        extra = {
            "provider": provider,
            "reasoning_effort": next((r["message"].get("reasoningEffort") for r in reversed(records) if r["message"].get("reasoningEffort")), None),
            "calling_tool_use_id": head.get("callingToolUseId"),
            "subagents_without_transcript": unrecorded or None,
            "project_dir": path.parent.name if path.parent.name not in ("sessions", "projects") else None,
        }
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": sid,
            "started_at": S.parse_ts(head.get("timestamp")) or next((s["timestamp"] for s in steps if s.get("timestamp")), None),
            "title": title.strip() if isinstance(title, str) and title.strip() else None,
            "cwd": head.get("cwd") if isinstance(head.get("cwd"), str) and head["cwd"] else None,
            "model": settings.get("model") if isinstance(settings.get("model"), str) and settings["model"] else (models[-1] if models else None),
            "parent_session_id": parent,
            "extra": dumps({k: v for k, v in extra.items() if v}),
            **tokens,
        }
        return [Parsed(meta=meta, steps=steps)]
