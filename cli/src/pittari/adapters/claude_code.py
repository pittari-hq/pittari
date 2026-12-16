"""Claude Code adapter.

On-disk layout under ``~/.claude/projects/<project>/``::

    <session-id>.jsonl                                       main transcript
    <session-id>/subagents/agent-<id>.jsonl                  subagent transcript
    <session-id>/subagents/agent-<id>.meta.json              subagent sidecar (type, description, ...)
    <session-id>/subagents/workflows/<wf>/agent-<id>.jsonl   workflow subagent transcript

Every transcript becomes one session. Subagent transcripts carry
``meta["parent_session_id"]`` (the session that spawned them) and the id
``<parent-session-id>:agent-<id>``.
"""

from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from .. import schema as S
from .base import Adapter, Parsed, Source, file_fingerprint, flatten_content, iter_jsonl


def claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser()


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_REMINDER = re.compile(r"\s*<system-reminder>.*?</system-reminder>\s*", re.S)
_EVENT_TAG = re.compile(r"<[a-z][a-z-]*-event>")  # <ci-monitor-event>, <side-sessions-event>, ...

# Text a person typed that runs a command instead of prompting the model.
_COMMAND_PREFIXES = (
    "<command-name>",
    "<command-message>",
    "<bash-input>",
    "<create-pr-command>",
)
# Text the harness injects in the user role.
_SYSTEMISH_PREFIXES = (
    "<system-reminder>",
    "Caveat: The messages below were generated",
    "<user-prompt-submit-hook>",
    "<task-notification>",
    "<local-command-",  # caveat / stdout / stderr of a slash command
    "<bash-stdout>",
    "<bash-stderr>",
    "[Request interrupted by user",
    "[Image: ",
    "Base directory for this skill",
)
# turnOrigin values that mean "nobody typed this" when no origin record says otherwise.
_AUTOMATED_TURN_ORIGINS = {"task_notification", "peer", "system", "host_synthetic", "auto_continuation", "coordinator"}


def _origin_kind(origin: Any) -> str | None:
    if isinstance(origin, dict):
        kind = origin.get("kind")
        return kind if isinstance(kind, str) and kind else None
    return origin if isinstance(origin, str) and origin else None


def _prompt_source(d: dict) -> tuple[str | None, bool]:
    """(who wrote a prompt record, whether it was injected rather than asked).

    Uses the fields Claude Code stamps on the record. A source of None means unknown.
    """
    origin = _origin_kind(d.get("origin"))
    turn = d.get("turnOrigin") if isinstance(d.get("turnOrigin"), str) else None
    src = d.get("promptSource") if isinstance(d.get("promptSource"), str) else None
    entry = d.get("entrypoint") if isinstance(d.get("entrypoint"), str) else ""
    if origin == "human":
        return "human", False
    if turn == "scheduled":
        return "scheduled", False  # a scheduled task's instructions: automated, but still the task prompt
    if origin:
        return origin, True
    if turn == "human" or src == "typed":
        return "human", False
    if turn in _AUTOMATED_TURN_ORIGINS or src == "system":
        return turn or "system", True
    if turn:
        return turn, False
    if entry.startswith("sdk"):
        return "sdk", False
    if src == "sdk":
        # The desktop app drives Claude Code through the SDK, so its human prompts
        # also say "sdk". Older versions wrote no origin, so this cannot be decided.
        return (None if entry == "claude-desktop" else "sdk"), False
    return src, False


def _classify(text: str, source: str | None, automated: bool, *, is_meta: bool, is_compact: bool, subagent: bool) -> tuple[str, str | None]:
    """Map one prompt to (step kind, prompt_source)."""
    stripped = text.lstrip()
    if automated or is_compact or is_meta or stripped.startswith(_SYSTEMISH_PREFIXES) or _EVENT_TAG.match(stripped):
        return S.SYSTEM, source if source != "human" else None
    kind = S.USER_COMMAND if stripped.startswith(_COMMAND_PREFIXES) else S.USER_MESSAGE
    return kind, "subagent" if subagent else source


def _peel_reminders(text: str) -> tuple[list[str], str]:
    """Split leading ``<system-reminder>`` blocks off a prompt."""
    reminders: list[str] = []
    pos = 0
    while m := _REMINDER.match(text, pos):
        reminders.append(m.group().strip())
        pos = m.end()
    return reminders, text[pos:]


def _split_prompt(content: Any) -> tuple[list[str], str]:
    """Return (harness reminders, the prompt itself) for a user record's content."""
    if isinstance(content, str):
        reminders, rest = _peel_reminders(content)
        return (reminders, rest) if rest.strip() else ([], content)
    if isinstance(content, list):
        reminders: list[str] = []
        rest_blocks: list[Any] = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str):
                found, rest = _peel_reminders(b["text"])
                reminders += found
                if rest.strip():
                    rest_blocks.append({**b, "text": rest})
            else:
                rest_blocks.append(b)
        if reminders and rest_blocks:
            return reminders, _blocks_text(rest_blocks) or ""
        return [], _blocks_text(content) or ""
    return [], flatten_content(content) or ""


def _blocks_text(content: Any) -> str | None:
    """flatten_content, but binary blocks (images, PDFs) become a short marker."""
    if not isinstance(content, list):
        return flatten_content(content)
    out = []
    for b in content:
        if isinstance(b, dict) and "text" not in b and isinstance(b.get("source"), dict):
            out.append({"type": "text", "text": f"[{b.get('type') or 'attachment'}]"})
        elif isinstance(b, dict) and b.get("type") == "tool_reference":
            out.append({"type": "text", "text": f"[tool_reference: {b.get('tool_name') or b.get('name') or ''}]"})
        else:
            out.append(b)
    return flatten_content(out)


def _tokens(usage: Any) -> dict:
    if not isinstance(usage, dict):
        return {}
    details = usage.get("output_tokens_details")
    tok = {
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cache_read_tokens": usage.get("cache_read_input_tokens"),
        "cache_write_tokens": usage.get("cache_creation_input_tokens"),
        "reasoning_tokens": details.get("thinking_tokens") if isinstance(details, dict) else None,
    }
    return {k: v for k, v in tok.items() if isinstance(v, (int, float))}


def _subagent_location(path: Path) -> tuple[str, str | None] | None:
    """(session directory name, workflow name) when ``path`` is a subagent transcript."""
    parts = path.parent.parts
    if not path.name.startswith("agent-") or "subagents" not in parts:
        return None
    i = len(parts) - 1 - parts[::-1].index("subagents")
    if i == 0:
        return None
    rest = parts[i + 1 :]
    workflow = rest[1] if len(rest) >= 2 and rest[0] == "workflows" else None
    return parts[i - 1], workflow


def _first_session_id(path: Path) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for n, line in enumerate(f):
                if n > 50:
                    break
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict) and isinstance(d.get("sessionId"), str) and d["sessionId"]:
                    return d["sessionId"]
    except OSError:
        pass
    return None


def _rank(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return 0, 0


def _read_sidecar(path: Path) -> dict:
    try:
        d = json.loads(path.with_name(path.stem + ".meta.json").read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


class ClaudeCode(Adapter):
    name = "claude-code"
    display_name = "Claude Code"

    def project_dirs(self) -> list[Path]:
        root = claude_home() / "projects"
        return sorted(root.iterdir()) if root.is_dir() else []

    def discover(self):
        # A session that moved between project directories leaves the same file in both;
        # keep the newest copy of each <session>/... relative path.
        best: dict[str, Path] = {}
        for proj in self.project_dirs():
            if not proj.is_dir():
                continue
            found = list(proj.glob("*.jsonl")) + list(proj.glob("*/subagents/**/agent-*.jsonl"))
            for p in found:
                key = p.relative_to(proj).as_posix()
                cur = best.get(key)
                if cur is None or _rank(p) > _rank(cur):
                    best[key] = p
        # Forking a session copies its subagent transcripts into the fork's directory.
        # The original is the copy whose records still name the directory it sits in.
        by_agent: dict[str, list[str]] = defaultdict(list)
        for key in best:
            if "/" in key:
                by_agent[key.rsplit("/", 1)[-1]].append(key)
        for keys in by_agent.values():
            if len(keys) < 2:
                continue
            originals = [k for k in keys if _first_session_id(best[k]) == k.split("/", 1)[0]]
            keep = set(originals or [max(keys, key=lambda k: _rank(best[k]))])
            for k in keys:
                if k not in keep:
                    del best[k]
        for key in sorted(best):
            p = best[key]
            yield Source(key=f"{self.name}:{p}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        path = Path(path)
        steps: list[dict] = []
        meta: dict = {"agent": self.name, "source_path": str(path)}
        extra: dict = {}
        location = _subagent_location(path)
        is_subagent = location is not None

        session_ids: list[str] = []
        cwds: list[str] = []
        titles: dict[str, str] = {}
        relocated: str | None = None
        call_names: dict[str, str] = {}
        usage_step: dict[str, dict] = {}

        for d in iter_jsonl(path):
            t = d.get("type")
            raw = d.pop("__line__", None)
            sid = d.get("sessionId")
            if isinstance(sid, str) and sid and sid not in session_ids:
                session_ids.append(sid)
            cwd = d.get("cwd")
            if isinstance(cwd, str) and cwd and cwd not in cwds:
                cwds.append(cwd)
            if d.get("gitBranch") and not meta.get("git_branch"):
                meta["git_branch"] = d["gitBranch"]
            if d.get("version"):
                meta["agent_version"] = d["version"]
            if d.get("entrypoint") and "entrypoint" not in extra:
                extra["entrypoint"] = d["entrypoint"]

            if t == "summary":
                if d.get("summary"):
                    titles["summary"] = d["summary"]
                continue
            if t in ("custom-title", "ai-title", "agent-name"):
                value = d.get("customTitle") or d.get("aiTitle") or d.get("agentName") or d.get("title")
                if isinstance(value, str) and value:
                    titles[t] = value
                continue
            if t == "relocated":
                if isinstance(d.get("relocatedCwd"), str) and d["relocatedCwd"]:
                    relocated = d["relocatedCwd"]
                continue
            if t == "derived-from":
                if isinstance(d.get("sessions"), list):
                    extra["derived_from"] = [
                        {k: s.get(k) for k in ("id", "type", "via") if s.get(k)} for s in d["sessions"] if isinstance(s, dict)
                    ]
                continue
            if t == "fork-context-ref":
                if d.get("parentSessionId"):
                    extra["fork_context_from"] = d["parentSessionId"]
                continue

            base = dict(
                timestamp=S.parse_ts(d.get("timestamp")),
                step_id=d.get("uuid"),
                parent_id=d.get("parentUuid"),
                is_sidechain=bool(d.get("isSidechain")) or is_subagent,
                raw=raw,
            )

            if t == "user":
                msg = d.get("message") if isinstance(d.get("message"), dict) else {}
                content = msg.get("content")
                if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                    for b in content:
                        if not isinstance(b, dict):
                            continue
                        if b.get("type") == "tool_result":
                            cid = b.get("tool_use_id")
                            steps.append(
                                S.new_step(
                                    **base,
                                    role="tool",
                                    kind=S.TOOL_RESULT,
                                    tool_call_id=cid,
                                    tool_name=call_names.get(cid),
                                    tool_output=_blocks_text(b.get("content")),
                                    is_error=bool(b.get("is_error")),
                                )
                            )
                        elif b.get("type") == "text" and b.get("text"):
                            steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=b["text"]))
                    continue
                source, automated = _prompt_source(d)
                self._add_prompt(
                    steps,
                    base,
                    content,
                    source,
                    automated,
                    is_meta=bool(d.get("isMeta")),
                    is_compact=bool(d.get("isCompactSummary")),
                    subagent=is_subagent,
                )

            elif t == "attachment":
                # A prompt sent while the agent was busy is delivered as a queued_command
                # attachment and never gets a "user" record of its own.
                a = d.get("attachment")
                if not isinstance(a, dict) or a.get("type") != "queued_command":
                    continue
                source, automated = _prompt_source({"origin": a.get("origin"), "entrypoint": d.get("entrypoint")})
                if _origin_kind(a.get("origin")) is None and a.get("commandMode") not in (None, "prompt"):
                    source, automated = str(a["commandMode"]), True
                self._add_prompt(
                    steps,
                    base,
                    a.get("prompt"),
                    source,
                    automated,
                    is_meta=bool(a.get("isMeta")),
                    is_compact=False,
                    subagent=is_subagent,
                )

            elif t == "assistant":
                msg = d.get("message") if isinstance(d.get("message"), dict) else {}
                model = msg.get("model")
                content = msg.get("content")
                if isinstance(content, str):
                    content = [{"type": "text", "text": content}]
                if model == "<synthetic>" or d.get("isApiErrorMessage"):
                    # Written by the harness (API errors, "no response requested"), not by a model.
                    text = flatten_content(content)
                    if text:
                        steps.append(
                            S.new_step(**base, role="system", kind=S.SYSTEM, text=text, is_error=bool(d.get("isApiErrorMessage") or d.get("error")))
                        )
                    continue
                # One API response is written as several records (one per content block) that
                # repeat its usage; count it once, on the first step, with the final numbers.
                mid = msg.get("id") or d.get("requestId") or d.get("uuid")
                tok = _tokens(msg.get("usage"))
                if mid in usage_step:
                    usage_step[mid].update(tok)
                    tok = {}
                for b in content or []:
                    if not isinstance(b, dict):
                        continue
                    bt = b.get("type")
                    common = dict(**base, role="assistant", model=model)
                    step = None
                    if bt == "text":
                        step = S.new_step(**common, kind=S.ASSISTANT_MESSAGE, text=b.get("text"))
                    elif bt == "thinking":
                        step = S.new_step(**common, kind=S.REASONING, text=b.get("thinking") or None)
                    elif bt == "redacted_thinking":
                        step = S.new_step(**common, kind=S.REASONING, text="[redacted_thinking]")
                    elif bt in ("tool_use", "server_tool_use"):
                        if b.get("id"):
                            call_names[b["id"]] = b.get("name")
                        step = S.new_step(
                            **common, kind=S.TOOL_CALL, tool_name=b.get("name"), tool_call_id=b.get("id"), tool_input=b.get("input")
                        )
                    elif isinstance(bt, str) and bt.endswith("_tool_result"):
                        cid = b.get("tool_use_id")
                        step = S.new_step(
                            **{**common, "role": "tool"},
                            kind=S.TOOL_RESULT,
                            tool_call_id=cid,
                            tool_name=call_names.get(cid),
                            tool_output=_blocks_text(b.get("content")),
                        )
                    if step is None:
                        continue
                    if tok:
                        step.update(tok)
                        usage_step[mid] = step
                        tok = {}
                    steps.append(step)

            elif t == "system":
                text = d.get("content") or d.get("subtype")
                if text:
                    steps.append(
                        S.new_step(**base, role="system", kind=S.SYSTEM, text=str(text), is_error=d.get("level") == "error")
                    )

        if not steps:
            return []

        if is_subagent:
            parent_dir, workflow = location
            # Records name the session that ran the agent; the directory can be a fork's copy.
            parent = session_ids[0] if session_ids else parent_dir
            meta["parent_session_id"] = parent
            meta["session_id"] = f"{parent}:{path.stem}"
            side = _read_sidecar(path)
            extra["agent_id"] = path.stem.removeprefix("agent-")
            for src_key, dst_key in (
                ("agentType", "agent_type"),
                ("toolUseId", "parent_tool_call_id"),
                ("parentAgentId", "parent_agent_id"),
                ("spawnDepth", "spawn_depth"),
                ("workflowPhase", "workflow_phase"),
            ):
                if side.get(src_key) not in (None, ""):
                    extra[dst_key] = side[src_key]
            if workflow:
                extra["workflow"] = workflow
            if isinstance(side.get("description"), str) and side["description"]:
                meta["title"] = side["description"]
        else:
            # The file name is the session id. A resumed or forked session starts with records
            # copied from the session it came from, which still carry that session's id.
            stem = path.stem
            if stem in session_ids or _UUID.fullmatch(stem) or not session_ids:
                meta["session_id"] = stem
            else:
                meta["session_id"] = session_ids[-1]
            others = [s for s in session_ids if s != meta["session_id"]]
            if others:
                extra["history_from_session_ids"] = others
            for key in ("custom-title", "ai-title", "agent-name", "summary"):
                if titles.get(key):
                    meta["title"] = titles[key]
                    break

        if relocated or cwds:
            meta["cwd"] = relocated or cwds[0]
        if len(cwds) > 1:
            extra["cwds"] = cwds[:20]
        if extra:
            meta["extra"] = json.dumps(extra, ensure_ascii=False, default=str)
        return [Parsed(meta=meta, steps=steps)]

    @staticmethod
    def _add_prompt(
        steps: list[dict],
        base: dict,
        content: Any,
        source: str | None,
        automated: bool,
        *,
        is_meta: bool,
        is_compact: bool,
        subagent: bool,
    ) -> None:
        if is_meta or is_compact:
            reminders, text = [], (_blocks_text(content) or "")
        else:
            reminders, text = _split_prompt(content)
        for r in reminders:
            steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=r))
        if not text.strip():
            return
        kind, prompt_source = _classify(text, source, automated, is_meta=is_meta, is_compact=is_compact, subagent=subagent)
        steps.append(
            S.new_step(**base, role="system" if kind == S.SYSTEM else "user", kind=kind, text=text, prompt_source=prompt_source)
        )
