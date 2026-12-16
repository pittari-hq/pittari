"""Zed adapter, for threads in Zed's agent panel (the native Zed agent).

Checked against the Zed source (zed-industries/zed v1.32.0): ``crates/agent/src/db.rs``
(``ThreadsDatabase``, ``DbThread``), ``crates/agent/src/thread.rs`` (``Message``,
``UserMessageContent``, ``AgentMessageContent``, ``SubagentContext``),
``crates/agent/src/legacy_thread.rs`` (the older ``SerializedThread`` 0.1.0 / 0.2.0 shapes),
``crates/language_model_core/src/{language_model_core,request}.rs`` (``TokenUsage``,
``LanguageModelToolUse``, ``LanguageModelToolResult``), ``crates/util/src/path_list.rs`` and
``crates/paths/src/paths.rs``.

* Threads live in one SQLite file, ``<data dir>/threads/threads.db``. The data dir is
  ``~/Library/Application Support/Zed`` (macOS), ``$XDG_DATA_HOME/zed`` (Linux; Flatpak:
  ``~/.var/app/dev.zed.Zed/data/zed``) or ``%LOCALAPPDATA%\\Zed`` (Windows).
* Table ``threads``: ``id``, ``summary`` (title), ``updated_at`` / ``created_at`` (RFC 3339),
  ``parent_id`` (subagent threads), ``folder_paths`` (newline-separated, sorted) with
  ``folder_paths_order`` (comma-separated original positions), ``data_type`` (``zstd`` or
  ``json``) and ``data``: the thread as JSON, zstd-compressed when ``data_type`` is ``zstd``.
* Thread JSON ``version`` ``0.3.0``: ``messages`` is a list of serde externally-tagged enums:
  ``{"User": {"id", "content": [{"Text"}, {"Mention": {"uri", "content"}}, {"Image"}]}}``,
  ``{"Agent": {"content": [{"Text"}, {"Thinking": {"text"}}, {"RedactedThinking"}, {"ToolUse": {...}}],
  "tool_results": {<tool use id>: {...}}}}``, ``"Resume"`` and ``{"Compaction": ...}``.
  ``request_token_usage`` maps a user message id to the usage of the last request of that turn.
* Older threads (``0.1.0``, ``0.2.0`` or no version, from Zed's first agent panel) keep
  ``{"id", "role", "segments" | "text", "tool_uses", "tool_results", "context"}`` messages and a
  ``request_token_usage`` list indexed by message. Zed still reads these from the same table.

Messages carry no timestamps, so steps have none. Text threads (the older "assistant" chat
documents, no tools) are not agent sessions and are not read.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps

_DB = Path("threads") / "threads.db"


def zed_data_dirs() -> list[Path]:
    """Zed data directories to look in. ``ZED_DATA_DIR`` (ours) replaces the list."""
    if env := os.environ.get("ZED_DATA_DIR"):
        return [Path(env).expanduser()]
    if sys.platform == "darwin":
        return [Path("~/Library/Application Support/Zed").expanduser()]
    if os.name == "nt":
        return [Path(os.environ.get("LOCALAPPDATA") or "~/AppData/Local").expanduser() / "Zed"]
    base = Path(os.environ.get("XDG_DATA_HOME") or "~/.local/share").expanduser()
    return [base / "zed", Path("~/.var/app/dev.zed.Zed/data/zed").expanduser()]


def _connect(db: Path) -> sqlite3.Connection:
    """Read-only connection. Callers close it (``contextlib.closing``)."""
    return sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=5)


def _columns(c: sqlite3.Connection) -> set[str]:
    return {r[1] for r in c.execute("pragma table_info(threads)")}


def _decode(data_type: Any, data: Any) -> dict | None:
    if isinstance(data, str):
        data = data.encode("utf-8")
    if not isinstance(data, (bytes, bytearray)):
        return None
    try:
        if data_type == "zstd":
            import zstandard

            # Zed writes with a streaming encoder, so the frame has no content size.
            data = zstandard.ZstdDecompressor().decompressobj().decompress(bytes(data))
        d = json.loads(bytes(data).decode("utf-8", errors="replace"))
    except Exception:  # zstd errors, bad JSON, truncated frames
        return None
    return d if isinstance(d, dict) else None


def _ordered_paths(paths: Any, order: Any) -> list[str]:
    """``PathList`` back in the order the folders were opened (``PathList::ordered_paths``)."""
    if not isinstance(paths, str) or not paths:
        return []
    items = paths.split("\n")
    idx: list[int] = []
    for x in (order or "").split(",") if isinstance(order, str) else []:
        try:
            idx.append(int(x))
        except ValueError:
            pass
    if len(idx) != len(items):
        return items
    return [p for _, p in sorted(zip(idx, items), key=lambda t: t[0])]


def _variant(v: Any) -> tuple[str | None, Any]:
    """(variant name, payload) for a serde externally-tagged enum value."""
    if isinstance(v, str):
        return v, None
    if isinstance(v, dict) and len(v) == 1:
        k = next(iter(v))
        return k, v[k]
    return None, v


def _mention_label(uri: Any) -> str:
    name, body = _variant(uri)
    if isinstance(body, dict):
        for k in ("abs_path", "name", "url", "file_path", "base_ref"):
            if isinstance(body.get(k), str) and body[k]:
                return body[k]
    return (name or "mention").lower()


def _result_text(content: Any) -> str | None:
    """Text of a ``LanguageModelToolResult.content`` (a list, or one legacy item)."""
    items = content if isinstance(content, list) else [content]
    out = []
    for it in items:
        if isinstance(it, str):
            out.append(it)
        elif isinstance(it, dict):
            low = {str(k).lower(): v for k, v in it.items()}
            if isinstance(low.get("text"), str):
                out.append(low["text"])
            elif "image" in low or "source" in low:
                out.append("[image]")
    return "\n".join(out) if out else None


def _tool_input(tu: dict) -> str | None:
    inp = tu.get("input")
    if isinstance(inp, dict) and set(inp) == {"type", "value"} and inp.get("type") in ("json", "text"):
        inp = inp["value"]
    if inp is None:
        return tu.get("raw_input") if isinstance(tu.get("raw_input"), str) else None
    return dumps(inp)


def _usage(u: Any) -> dict:
    if not isinstance(u, dict):
        return {}
    out = dict(
        input_tokens=u.get("input_tokens"),
        output_tokens=u.get("output_tokens"),
        cache_read_tokens=u.get("cache_read_input_tokens"),
        cache_write_tokens=u.get("cache_creation_input_tokens"),
    )
    return {k: v for k, v in out.items() if isinstance(v, int)}


class Zed(Adapter):
    name = "zed"
    display_name = "Zed"

    def discover(self):
        seen: set[str] = set()
        for root in zed_data_dirs():
            db = root / _DB
            if not db.is_file():
                continue
            try:
                with closing(_connect(db)) as c:
                    rows = c.execute("select id, updated_at, length(data) from threads").fetchall()
            except sqlite3.Error:
                continue
            for tid, updated, size in rows:
                if not isinstance(tid, str) or tid in seen:
                    continue
                seen.add(tid)
                yield Source(key=f"{self.name}:{tid}", path=Path(f"{db}#{tid}"), fingerprint=f"{updated}:{size}")

    def parse(self, path: Path) -> list[Parsed]:
        head, sep, tid = str(path).partition(".db#")
        if not sep or not tid:
            return []
        db = Path(head + ".db")
        try:
            with closing(_connect(db)) as c:
                cols = _columns(c)
                want = [x for x in ("summary", "updated_at", "created_at", "parent_id", "folder_paths", "folder_paths_order", "data_type", "data") if x in cols]
                cur = c.execute(f"select {', '.join(want)} from threads where id = ?", (tid,))
                r = cur.fetchone()
        except sqlite3.Error:
            return []
        if r is None:
            return []
        row = dict(zip(want, r))
        thread = _decode(row.get("data_type"), row.get("data"))
        if thread is None:
            return []
        try:
            return self._build(tid, row, thread, str(path))
        except Exception:  # malformed thread JSON of a shape we did not expect
            return []

    # ---- building ------------------------------------------------------------

    def _build(self, tid: str, row: dict, thread: dict, source: str) -> list[Parsed]:
        sub = thread.get("subagent_context") if isinstance(thread.get("subagent_context"), dict) else {}
        parent = row.get("parent_id") or sub.get("parent_thread_id") or None
        human = "subagent" if parent else "human"
        lm = thread.get("model") if isinstance(thread.get("model"), dict) else {}
        model = lm.get("model") if isinstance(lm.get("model"), str) else None

        messages = [m for m in thread.get("messages") or [] if isinstance(m, (dict, str))]
        legacy = any(isinstance(m, dict) and "role" in m for m in messages)
        steps = self._legacy_steps(messages, thread, model, human) if legacy else self._steps(messages, thread, model, human)
        if not steps:
            return []

        folders = _ordered_paths(row.get("folder_paths"), row.get("folder_paths_order"))
        snap = thread.get("initial_project_snapshot") if isinstance(thread.get("initial_project_snapshot"), dict) else {}
        worktrees = [w for w in snap.get("worktree_snapshots") or [] if isinstance(w, dict)]
        cwd = folders[0] if folders else next((w["worktree_path"] for w in worktrees if isinstance(w.get("worktree_path"), str)), None)
        git = next((w.get("git_state") for w in worktrees if w.get("worktree_path") == cwd and isinstance(w.get("git_state"), dict)), None) or {}

        extra = {
            "provider": lm.get("provider"),
            "profile": thread.get("profile"),
            "thinking_effort": thread.get("thinking_effort") if thread.get("thinking_enabled") else None,
            "subagent_depth": sub.get("depth"),
            "folders": folders if len(folders) > 1 else None,
            "format": thread.get("version") or ("legacy" if legacy else None),
            "cumulative_token_usage": thread.get("cumulative_token_usage") or None,
        }
        meta = {
            "agent": self.name,
            "source_path": source,
            "session_id": tid,
            "started_at": S.parse_ts(row.get("created_at")) or S.parse_ts(snap.get("timestamp")) or S.parse_ts(row.get("updated_at")),
            "title": row.get("summary") or thread.get("title") or thread.get("summary") or None,
            "cwd": cwd,
            "model": model,
            "git_branch": git.get("current_branch"),
            "git_repo_url": git.get("remote_url"),
            "parent_session_id": parent,
            "extra": dumps({k: v for k, v in extra.items() if v is not None}),
        }
        return [Parsed(meta=meta, steps=steps)]

    def _steps(self, messages: list, thread: dict, model: str | None, human: str) -> list[dict]:
        usage_by_prompt = thread.get("request_token_usage") if isinstance(thread.get("request_token_usage"), dict) else {}
        steps: list[dict] = []
        pending_usage: dict = {}
        for m in messages:
            kind, body = _variant(m)
            raw = dumps(m)
            first = len(steps)
            if kind == "User" and isinstance(body, dict):
                texts, mentions = [], []
                for item in body.get("content") or []:
                    ik, ib = _variant(item)
                    if ik == "Text" and isinstance(ib, str):
                        texts.append(ib)
                    elif ik == "Mention" and isinstance(ib, dict):
                        label = _mention_label(ib.get("uri"))
                        short = os.path.basename(label.rstrip("/\\")) or label
                        texts.append(f"[@{short}]")
                        if isinstance(ib.get("content"), str) and ib["content"].strip():
                            mentions.append(f"[@{label}]\n{ib['content']}")
                    elif ik == "Image":
                        texts.append("[image]")
                text = "".join(texts)
                if text.strip():
                    steps.append(S.new_step(role="user", kind=S.USER_MESSAGE, text=text, prompt_source=human, step_id=body.get("id")))
                for mt in mentions:
                    steps.append(S.new_step(role="system", kind=S.SYSTEM, text=mt, parent_id=body.get("id")))
                pending_usage = _usage(usage_by_prompt.get(body.get("id")))
            elif kind == "Agent" and isinstance(body, dict):
                results = body.get("tool_results") if isinstance(body.get("tool_results"), dict) else {}
                done: set[str] = set()
                for item in body.get("content") or []:
                    ik, ib = _variant(item)
                    if ik == "Text" and isinstance(ib, str) and ib.strip():
                        steps.append(S.new_step(role="assistant", kind=S.ASSISTANT_MESSAGE, text=ib, model=model))
                    elif ik == "Thinking" and isinstance(ib, dict) and isinstance(ib.get("text"), str) and ib["text"].strip():
                        steps.append(S.new_step(role="assistant", kind=S.REASONING, text=ib["text"], model=model))
                    elif ik == "ToolUse" and isinstance(ib, dict):
                        cid = ib.get("id") if isinstance(ib.get("id"), str) else None
                        steps.append(S.new_step(role="assistant", kind=S.TOOL_CALL, tool_name=ib.get("name"), tool_call_id=cid, tool_input=_tool_input(ib), model=model))
                        if cid and isinstance(results.get(cid), dict):
                            done.add(cid)
                            steps.append(self._result(results[cid], cid))
                    # RedactedThinking holds no readable text.
                for cid, res in results.items():
                    if cid not in done and isinstance(res, dict):
                        steps.append(self._result(res, cid))
                if len(steps) > first and pending_usage:
                    steps[first].update(pending_usage)  # the turn's request usage goes on its first assistant step
                    pending_usage = {}
            elif kind == "Resume":
                steps.append(S.new_step(role="system", kind=S.SYSTEM, text="Continue where you left off"))
            elif kind == "Compaction":
                ck, cb = _variant(body)
                text = cb if ck == "Summary" and isinstance(cb, str) else "[context compacted]"
                steps.append(S.new_step(role="system", kind=S.SYSTEM, text=text))
            if len(steps) > first:
                steps[first]["raw"] = raw
        return steps

    @staticmethod
    def _result(res: dict, cid: str) -> dict:
        out = _result_text(res.get("content"))
        if out is None and res.get("output") is not None:
            out = dumps(res.get("output"))
        return S.new_step(role="tool", kind=S.TOOL_RESULT, tool_name=res.get("tool_name"), tool_call_id=cid, tool_output=out, is_error=bool(res.get("is_error")))

    def _legacy_steps(self, messages: list, thread: dict, model: str | None, human: str) -> list[dict]:
        usage_list = thread.get("request_token_usage") if isinstance(thread.get("request_token_usage"), list) else []
        steps: list[dict] = []
        names: dict[str, Any] = {}
        for ix, m in enumerate(messages):
            if not isinstance(m, dict):
                continue
            role = m.get("role")
            first = len(steps)
            segs = m.get("segments")
            if not isinstance(segs, list):
                segs = [{"type": "text", "text": m["text"]}] if isinstance(m.get("text"), str) else []
            for seg in segs:
                if not isinstance(seg, dict) or not isinstance(seg.get("text"), str) or not seg["text"].strip():
                    continue
                if seg.get("type") == "thinking":
                    steps.append(S.new_step(role="assistant", kind=S.REASONING, text=seg["text"], model=model))
                elif role == "assistant":
                    steps.append(S.new_step(role="assistant", kind=S.ASSISTANT_MESSAGE, text=seg["text"], model=model))
                elif role == "user" and not m.get("is_hidden"):
                    steps.append(S.new_step(role="user", kind=S.USER_MESSAGE, text=seg["text"], prompt_source=human))
                else:
                    steps.append(S.new_step(role="system", kind=S.SYSTEM, text=seg["text"]))
            if role == "user" and isinstance(m.get("context"), str) and m["context"].strip():
                steps.append(S.new_step(role="system", kind=S.SYSTEM, text=m["context"]))
            for tu in m.get("tool_uses") or []:
                if isinstance(tu, dict):
                    names[str(tu.get("id"))] = tu.get("name")
                    steps.append(S.new_step(role="assistant", kind=S.TOOL_CALL, tool_name=tu.get("name"), tool_call_id=tu.get("id"), tool_input=dumps(tu.get("input")), model=model))
            for tr in m.get("tool_results") or []:
                if isinstance(tr, dict):
                    cid = tr.get("tool_use_id")
                    out = _result_text(tr.get("content"))
                    if out is None and tr.get("output") is not None:
                        out = dumps(tr.get("output"))
                    steps.append(S.new_step(role="tool", kind=S.TOOL_RESULT, tool_name=names.get(str(cid)), tool_call_id=cid, tool_output=out, is_error=bool(tr.get("is_error"))))
            if len(steps) > first:
                steps[first]["raw"] = dumps(m)  # legacy message ids are per-thread counters, not step ids
                if role == "assistant" and ix < len(usage_list):
                    steps[first].update(_usage(usage_list[ix]))
        return steps
