"""Amp adapter (ampcode.com, formerly Sourcegraph Amp), for thread files kept on this computer.

Amp is closed source and publishes no schema for its thread files. The format below comes from
public descriptions, cross-checked against each other (December 2026): the ``ampcode`` Rust crate
(``src/types/thread.rs``, which documents the ``~/.local/share/amp/threads/T-<uuid>.json`` schema),
the open-source readers in kenn-io/agentsview (``internal/parser/amp.go`` and its fixtures, plus
``docs/internal/session-format-sources.md``), ryoppippi/ccusage (``rust/adapters/amp``),
tonhowtf/omniget (``sessions/parsers/amp.rs``) and Amp's security page (data under
``~/.local/share/amp``, also on Windows under ``%USERPROFILE%``).

* One JSON document per thread: ``<data>/threads/T-<uuid>.json`` with ``v``, ``id``, ``created``
  (epoch ms), ``title``, ``agentMode``, ``messages``, ``relationships`` (handoff / fork links, the
  thread's own ``role`` in each), ``env.initial.trees[]`` (``uri`` of the workspace folder,
  ``repository.ref``) and, in older threads, ``usageLedger.events`` (tokens per ``toMessageId``).
* A message has ``role`` (``user`` / ``assistant`` / ``info``), ``messageId``, ``content`` blocks
  (``text``, ``thinking``, ``redacted_thinking``, ``tool_use``, ``tool_result`` with ``toolUseID``
  and ``run: {status, result, error}``, ``image``), ``usage`` on assistant messages (``model``,
  ``inputTokens``, ``outputTokens``, ``cacheCreationInputTokens``, ``cacheReadInputTokens``,
  ``timestamp``), ``state`` and ``meta.sentAt``.

Newer Amp versions keep threads on Amp's servers only, so recent threads may have no local file.
Subagent (Task, oracle) runs are not stored as threads of their own.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint

_FAILED = ("error", "cancelled", "rejected-by-user")


def amp_dirs() -> list[Path]:
    """Amp data directories, most likely first. ``AMP_DATA_DIR`` replaces the whole list."""
    if env := os.environ.get("AMP_DATA_DIR"):
        return [Path(env).expanduser()]
    out: list[Path] = []
    if xdg := os.environ.get("XDG_DATA_HOME"):
        out.append(Path(xdg).expanduser() / "amp")
    out.append(Path("~/.local/share/amp").expanduser())
    if sys.platform == "darwin":
        out.append(Path("~/Library/Application Support/amp").expanduser())
    elif os.name == "nt":
        out.append(Path(os.environ.get("APPDATA") or "~/AppData/Roaming").expanduser() / "amp")
    seen: set[str] = set()
    return [p for p in out if not (str(p) in seen or seen.add(str(p)))]


def _uri_path(uri: Any) -> str | None:
    if not isinstance(uri, str) or not uri:
        return None
    if not uri.startswith("file:"):
        return uri if os.path.isabs(uri) else None
    u = urlparse(uri)
    path = unquote(u.path)
    if u.netloc == "~":
        return os.path.expanduser("~") + path
    if u.netloc and u.netloc != "localhost":
        return f"//{u.netloc}{path}"
    if len(path) > 2 and path[0] == "/" and path[2] == ":":  # /C:/Users/... on Windows
        path = path[1:]
    return path or None


def _result_text(result: Any) -> str | None:
    if result is None:
        return None
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        for key in ("output", "content", "diff"):  # Bash, Read and edit tools
            if key in result:
                text = _result_text(result[key])
                if text:
                    return text
        return dumps(result)
    if isinstance(result, list):
        if all(isinstance(x, str) for x in result):
            return "\n".join(result)
        texts = [x.get("text") for x in result if isinstance(x, dict) and isinstance(x.get("text"), str)]
        if texts and len(texts) == len(result):
            return "\n".join(texts)
        return dumps(result)
    return dumps(result)


def _tool_result(b: dict) -> tuple[str | None, bool, bool]:
    """(output, is_error, finished) of a ``tool_result`` block in either known shape."""
    run = b.get("run")
    if not isinstance(run, dict):  # Anthropic-style block: tool_use_id + content
        content = b.get("content")
        text = content if isinstance(content, str) else _result_text(content)
        return text, bool(b.get("is_error")), True
    status = run.get("status")
    result = run.get("result")
    failed = status in _FAILED or (isinstance(result, dict) and result.get("success") is False)
    out = _result_text(result)
    if out is None:
        err = run.get("error")
        if status == "rejected-by-user":
            out = "[rejected by user]"
        elif status == "cancelled":
            out = "[cancelled]"
        elif err is not None:
            out = err.get("message") if isinstance(err, dict) and isinstance(err.get("message"), str) else dumps(err)
    finished = status in ("done", *_FAILED) or result is not None
    return out, failed, finished


def _tokens(usage: Any) -> dict:
    if not isinstance(usage, dict):
        return {}
    tok = dict(
        input_tokens=usage.get("inputTokens", usage.get("input")),
        output_tokens=usage.get("outputTokens", usage.get("output")),
        cache_write_tokens=usage.get("cacheCreationInputTokens"),
        cache_read_tokens=usage.get("cacheReadInputTokens"),
    )
    return {k: v for k, v in tok.items() if isinstance(v, (int, float))}


def _ledger(thread: dict) -> dict[Any, dict]:
    """Older threads: usage per assistant message from ``usageLedger.events``."""
    ledger = thread.get("usageLedger")
    events = ledger.get("events") if isinstance(ledger, dict) else None
    out: dict[Any, dict] = {}
    for ev in events if isinstance(events, list) else []:
        if not isinstance(ev, dict) or "toMessageId" not in ev:
            continue
        entry = out.setdefault(ev["toMessageId"], {"tokens": {}, "model": None, "timestamp": None})
        for k, v in _tokens(ev.get("tokens")).items():
            entry["tokens"][k] = entry["tokens"].get(k, 0) + v
        entry["model"] = ev.get("model") or entry["model"]
        entry["timestamp"] = ev.get("timestamp") or entry["timestamp"]
    return out


def _message_ts(m: dict, usage: dict) -> Any:
    meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
    for v in (meta.get("sentAt"), usage.get("timestamp"), m.get("timestamp"), m.get("created")):
        if ts := S.parse_ts(v):
            return ts
    return None


class Amp(Adapter):
    name = "amp"
    display_name = "Amp"

    def discover(self):
        seen: set[str] = set()
        for root in amp_dirs():
            threads = root / "threads"
            if not threads.is_dir():
                continue
            for p in sorted(threads.glob("T-*.json")):
                if p.stem in seen:
                    continue
                seen.add(p.stem)
                yield Source(key=f"{self.name}:{p.stem}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        try:
            thread = json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return []
        if not isinstance(thread, dict) or not isinstance(thread.get("messages"), list):
            return []
        started = S.parse_ts(thread.get("created"))
        ledger = _ledger(thread)
        steps: list[dict] = []
        names: dict[str, Any] = {}
        last_ts = started
        for m in thread["messages"]:
            if not isinstance(m, dict):
                continue
            role = m.get("role")
            mid = m.get("messageId")
            usage = m.get("usage") if isinstance(m.get("usage"), dict) else {}
            led = ledger.get(mid) if mid is not None and not usage else None
            ts = _message_ts(m, usage) or S.parse_ts((led or {}).get("timestamp")) or last_ts
            last_ts = ts
            step_id = f"{thread.get('id')}:{mid}" if mid is not None else None
            blocks = m.get("content") if isinstance(m.get("content"), list) else []
            if isinstance(m.get("content"), str):
                blocks = [{"type": "text", "text": m["content"]}]
            raw: str | None = dumps(m)
            model = usage.get("model") or (led or {}).get("model")
            tok = _tokens(usage) or (led or {}).get("tokens") or {}
            texts: list[str] = []

            def emit(**kw: Any) -> None:
                nonlocal raw, tok
                kw.setdefault("timestamp", ts)
                kw.setdefault("parent_id", step_id)
                if kw.get("role") == "assistant":
                    kw = {"model": model, **tok, **kw}
                    tok = {}  # per-message token counts go on its first step
                steps.append(S.new_step(raw=raw, **kw))
                raw = None  # attached once, to the first step this message produces

            def flush() -> None:
                text = "\n".join(t for t in texts if t)
                texts.clear()
                if not text.strip():
                    return
                if role == "assistant":
                    emit(role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, step_id=step_id)
                elif role == "user":
                    emit(role="user", kind=S.USER_MESSAGE, text=text, step_id=step_id, prompt_source="human")
                else:
                    emit(role="system", kind=S.SYSTEM, text=text, step_id=step_id)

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
                    cid = b.get("toolUseID") or b.get("tool_use_id")
                    out, err, finished = _tool_result(b)
                    if finished:
                        emit(role="tool", kind=S.TOOL_RESULT, tool_name=names.get(cid), tool_call_id=cid, tool_output=out, is_error=err)
                # redacted_thinking and unknown blocks carry no readable text
            flush()

        if not steps:
            return []
        env = thread.get("env") if isinstance(thread.get("env"), dict) else {}
        initial = env.get("initial") if isinstance(env.get("initial"), dict) else {}
        trees = initial.get("trees")
        tree = trees[0] if isinstance(trees, list) and trees and isinstance(trees[0], dict) else {}
        repo = tree.get("repository") if isinstance(tree.get("repository"), dict) else {}
        ref = repo.get("ref") if isinstance(repo.get("ref"), str) else None
        rels = [r for r in thread.get("relationships") or [] if isinstance(r, dict)]
        parent = next((r.get("threadID") for r in rels if r.get("role") == "child" and r.get("type") in ("handoff", "fork")), None)
        thread_meta = thread.get("meta") if isinstance(thread.get("meta"), dict) else {}
        extra = {
            "agent_mode": thread.get("agentMode") or thread_meta.get("agentMode"),
            "relationships": [{k: r.get(k) for k in ("threadID", "type", "role")} for r in rels] or None,
            "workspace": tree.get("displayName"),
            "repository_url": repo.get("url"),
            "commit": repo.get("sha"),
        }
        title = thread.get("title")
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": thread.get("id") if isinstance(thread.get("id"), str) else Path(path).stem,
            "started_at": started,
            "title": title if isinstance(title, str) and title.strip() else None,
            "cwd": _uri_path(tree.get("uri")),
            "git_branch": ref.removeprefix("refs/heads/") if ref else None,
            "git_repo_url": repo.get("url") if isinstance(repo.get("url"), str) else None,
            "parent_session_id": parent if isinstance(parent, str) else None,
            "extra": dumps({k: v for k, v in extra.items() if v}),
        }
        return [Parsed(meta=meta, steps=steps)]
