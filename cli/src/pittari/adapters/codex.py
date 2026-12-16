"""OpenAI Codex CLI adapter: ``~/.codex/sessions/YYYY/MM/DD/rollout-<time>-<thread-id>.jsonl``.

Each rollout file is one thread. Its first ``session_meta`` record describes the
thread itself. A subagent thread forked from a parent then repeats the parent's
``session_meta`` and history: those records have an ``ordinal`` below the
thread's ``subagent_history_start_ordinal`` and belong to the parent's file, so
they are skipped here.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any

from .. import schema as S
from .base import Adapter, Parsed, Source, file_fingerprint, flatten_content, iter_jsonl


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser()


_CONTEXT_PREFIXES = (
    "<environment_context>",
    "<user_instructions>",
    "# AGENTS.md instructions",
    "<permissions instructions>",
    "<turn_aborted>",
    "<user_shell_command>",
    "<collaboration_mode>",
    "<skill>",
    "<external_codex_apps_open_page>",
)
_HUMAN_SOURCES = ("cli", "vscode", "tui")
_EXIT = re.compile(r'(?:"exit_code"\s*:\s*|Exit code:?\s*|exited with code\s*)(-?\d+)')
_ROLLOUT_STEM = re.compile(r"^rollout-\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d-(.+)$")
_ITEM_TYPES = ("message", "reasoning", "agent_message")

_index_cache: dict[str, tuple[tuple[int, int], dict[str, str]]] = {}


def _exit_error(text: str | None) -> bool:
    if not text:
        return False
    return any(int(c) != 0 for c in _EXIT.findall(text[:4000]))


def _text(content: Any) -> str | None:
    """Readable text of a message's content blocks (encrypted blocks carry none)."""
    if isinstance(content, list):
        content = [b for b in content if not (isinstance(b, dict) and b.get("type") == "encrypted_content")]
    return flatten_content(content)


def _output_text(out) -> tuple[str | None, bool]:
    is_error = False
    if isinstance(out, str):
        try:
            j = json.loads(out)
            if isinstance(j, dict) and "output" in j:
                code = (j.get("metadata") or {}).get("exit_code") if isinstance(j.get("metadata"), dict) else None
                return str(j["output"]), (code not in (None, 0)) or _exit_error(str(j["output"]))
        except ValueError:
            pass
        return out, _exit_error(out)
    if isinstance(out, dict):
        if out.get("success") is False:
            is_error = True
        txt = flatten_content(out.get("content") or out.get("output") or out)
        return txt, is_error or _exit_error(txt)
    txt = flatten_content(out)
    return txt, _exit_error(txt)


def _stem_id(path: Path) -> str:
    m = _ROLLOUT_STEM.match(path.stem)
    if m:
        return m.group(1)
    return path.stem.split("-", 6)[-1] if path.stem.startswith("rollout-") else path.stem


def _home_of(path: Path) -> Path:
    for parent in path.parents:
        if parent.name in ("sessions", "archived_sessions"):
            return parent.parent
    return codex_home()


def _thread_names(home: Path) -> dict[str, str]:
    """Thread titles from ``session_index.jsonl`` (later rows win)."""
    idx = home / "session_index.jsonl"
    try:
        st = idx.stat()
    except OSError:
        return {}
    sig = (st.st_mtime_ns, st.st_size)
    cached = _index_cache.get(str(idx))
    if cached and cached[0] == sig:
        return cached[1]
    names: dict[str, str] = {}
    try:
        for d in iter_jsonl(idx):
            if isinstance(d.get("id"), str) and isinstance(d.get("thread_name"), str) and d["thread_name"]:
                names[d["id"]] = d["thread_name"]
    except OSError:
        pass
    _index_cache[str(idx)] = (sig, names)
    return names


def _subagent_info(p: dict) -> dict | None:
    """The ``source.subagent`` object of a session_meta payload, if this thread is a subagent."""
    src = p.get("source")
    sub = src.get("subagent") if isinstance(src, dict) else None
    if sub is not None:
        return sub if isinstance(sub, dict) else {"other": sub}
    if p.get("parent_thread_id") or p.get("thread_source") in ("subagent", "guardian_review"):
        return {}
    return None


class Codex(Adapter):
    name = "codex"
    display_name = "OpenAI Codex CLI"

    def discover(self):
        best: dict[str, Path] = {}
        for sub in ("sessions", "archived_sessions"):
            root = codex_home() / sub
            if not root.exists():
                continue
            for p in root.rglob("rollout-*.jsonl"):
                cur = best.get(p.name)  # archiving moves a rollout; never count one twice
                if cur is None or p.stat().st_mtime_ns > cur.stat().st_mtime_ns:
                    best[p.name] = p
        for name in sorted(best):
            p = best[name]
            yield Source(key=f"{self.name}:{p}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        path = Path(path)
        meta: dict = {"agent": self.name, "source_path": str(path)}
        steps: list[dict] = []
        extra: dict = {}
        model = None
        call_names: dict[str, str] = {}
        totals = None
        prompt_source = None
        have_meta = False
        is_subagent = False
        own_path = None
        history_start = None
        inherited = 0
        turn_cwd = None

        for d in iter_jsonl(path):
            raw = d.pop("__line__", None)
            typ = d.get("type")
            has_payload = isinstance(d.get("payload"), dict)
            p = d["payload"] if has_payload else d
            ts = S.parse_ts(d.get("timestamp"))

            legacy_meta = typ is None and not has_payload and not have_meta and "id" in d and "timestamp" in d
            if typ == "session_meta" or legacy_meta:
                if have_meta:
                    continue  # the parent thread's meta, copied into a forked subagent
                have_meta = True
                meta["session_id"] = p.get("id") or p.get("session_id")
                meta["cwd"] = p.get("cwd")
                meta["agent_version"] = p.get("cli_version")
                meta["started_at"] = S.parse_ts(p.get("timestamp"))
                git = p.get("git") if isinstance(p.get("git"), dict) else {}
                meta["git_commit_start"] = git.get("commit_hash")
                meta["git_branch"] = git.get("branch")
                meta["git_repo_url"] = git.get("repository_url")
                src = p.get("source")
                sub = _subagent_info(p)
                if sub is not None:
                    is_subagent = True
                    spawn = sub.get("thread_spawn") if isinstance(sub.get("thread_spawn"), dict) else {}
                    guardian = sub.get("other") == "guardian" or p.get("thread_source") == "guardian_review"
                    prompt_source = "guardian" if guardian else "subagent"
                    meta["parent_session_id"] = p.get("parent_thread_id") or spawn.get("parent_thread_id")
                    own_path = p.get("agent_path") or spawn.get("agent_path")
                    for key in ("agent_nickname", "agent_role", "depth"):
                        value = p.get(key, spawn.get(key))
                        if value not in (None, ""):
                            extra[key] = value
                    extra["source"] = "guardian" if guardian else "subagent"
                elif isinstance(src, str):
                    prompt_source = "human" if src in _HUMAN_SOURCES else (src or None)
                    extra["source"] = src
                for key in ("originator", "thread_source", "forked_from_id", "agent_path"):
                    if p.get(key) not in (None, ""):
                        extra[key] = p[key]
                if isinstance(p.get("subagent_history_start_ordinal"), int):
                    history_start = p["subagent_history_start_ordinal"]
                continue

            if history_start is not None and isinstance(d.get("ordinal"), int) and d["ordinal"] < history_start:
                inherited += 1  # parent history copied into the fork; it is in the parent's own file
                continue

            if typ == "turn_context":
                model = p.get("model") or model
                turn_cwd = turn_cwd or p.get("cwd")
                continue
            if typ == "compacted":
                msg = p.get("message")
                steps.append(S.new_step(timestamp=ts, role="system", kind=S.SYSTEM, text=msg if isinstance(msg, str) and msg else "[context compacted]", raw=raw))
                continue
            if typ == "event_msg":
                et = p.get("type")
                if et == "token_count" and isinstance(p.get("info"), dict):
                    totals = p["info"].get("total_token_usage") or totals
                elif et == "task_complete" and p.get("last_agent_message"):
                    meta["final_assistant_message"] = p["last_agent_message"]
                elif et in ("turn_aborted", "task_aborted"):
                    steps.append(S.new_step(timestamp=ts, role="system", kind=S.SYSTEM, text="turn_aborted", raw=raw))
                elif et == "error":
                    steps.append(S.new_step(timestamp=ts, role="system", kind=S.SYSTEM, text=p.get("message"), is_error=True, raw=raw))
                continue

            it = p.get("type") if has_payload else typ
            if has_payload and typ not in ("response_item", None):
                continue
            if not isinstance(it, str):
                continue
            if not has_payload and not (it in _ITEM_TYPES or it.endswith(("_call", "_output"))):
                continue

            base = dict(timestamp=ts, step_id=p.get("id"), raw=raw)
            if it == "message":
                role = p.get("role")
                text = _text(p.get("content"))
                if role == "assistant":
                    steps.append(S.new_step(**base, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=model))
                elif role == "user":
                    md = d.get("metadata") if isinstance(d.get("metadata"), dict) else None
                    # Newer rollouts number real user input; injected context has no number.
                    injected = bool(md) and "user_input_order" not in md
                    stripped = (text or "").lstrip()
                    kind = S.SYSTEM if injected or stripped.startswith(_CONTEXT_PREFIXES) else S.USER_MESSAGE
                    steps.append(
                        S.new_step(
                            **base,
                            role="user" if kind == S.USER_MESSAGE else "system",
                            kind=kind,
                            text=text,
                            prompt_source=prompt_source if kind == S.USER_MESSAGE else None,
                        )
                    )
                else:
                    steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=text))
            elif it == "agent_message":
                # Messages between agents. For a subagent, the one addressed to it is its task.
                text = _text(p.get("content"))
                to_me = is_subagent and (p.get("recipient") == own_path if own_path else p.get("author") != p.get("recipient"))
                if to_me:
                    steps.append(S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=text, prompt_source="subagent"))
                else:
                    steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=text))
            elif it == "reasoning":
                summary = "\n".join(b.get("text", "") for b in (p.get("summary") or []) if isinstance(b, dict)) or _text(p.get("content"))
                steps.append(S.new_step(**base, role="assistant", kind=S.REASONING, text=summary or "[encrypted_reasoning]", model=model))
            elif it.endswith("_call"):
                name = p.get("name") or it.removesuffix("_call")
                namespace = p.get("namespace")
                if isinstance(namespace, str) and namespace.startswith("mcp__"):
                    name = f"{namespace}__{name}"
                args = p.get("arguments") if it == "function_call" else p.get("input") or p.get("action") or p.get("arguments")
                cid = p.get("call_id") or p.get("id")
                if cid:
                    call_names[cid] = name
                steps.append(S.new_step(**base, role="assistant", kind=S.TOOL_CALL, tool_name=name, tool_call_id=cid, tool_input=args, model=model))
            elif it.endswith("_call_output"):
                out, err = _output_text(p.get("output"))
                cid = p.get("call_id")
                steps.append(
                    S.new_step(**base, role="tool", kind=S.TOOL_RESULT, tool_call_id=cid, tool_name=call_names.get(cid) or p.get("name"), tool_output=out, is_error=err)
                )

        if totals:
            meta["input_tokens"] = totals.get("input_tokens")
            meta["output_tokens"] = totals.get("output_tokens")
            meta["cache_read_tokens"] = totals.get("cached_input_tokens")
            meta["cache_write_tokens"] = totals.get("cache_write_input_tokens")
            meta["reasoning_tokens"] = totals.get("reasoning_output_tokens")
        used = Counter(s["model"] for s in steps if s.get("model"))
        meta["model"] = used.most_common(1)[0][0] if used else model
        if not meta.get("cwd"):
            meta["cwd"] = turn_cwd

        # One thread can be written as several rollout files: "<id>.jsonl" plus "<id>_<n>.jsonl".
        # The file name keeps them apart, so it wins when it extends the thread id.
        thread_id = meta.get("session_id")
        stem_id = _stem_id(path)
        if not thread_id:
            meta["session_id"] = stem_id
        elif stem_id != thread_id and stem_id.startswith(str(thread_id)):
            meta["session_id"] = stem_id
            extra["thread_id"] = thread_id
        title = _thread_names(_home_of(path)).get(str(thread_id)) if thread_id else None
        if title:
            meta["title"] = title
        if inherited:
            extra["inherited_records_skipped"] = inherited
        if extra:
            meta["extra"] = json.dumps(extra, ensure_ascii=False, default=str)
        return [Parsed(meta=meta, steps=steps)] if steps else []
