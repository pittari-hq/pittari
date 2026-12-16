"""OpenHands adapter, for conversations run by the OpenHands CLI or Agent Canvas on this computer.

Both run the OpenHands Software Agent SDK, which persists each conversation as a folder.
Checked against the source: OpenHands/software-agent-sdk v1.68.0
(``openhands-sdk/openhands/sdk/conversation/{state,event_store,persistence_const,base}.py``,
``event/{base,types,user_action,condenser,conversation_error,acp_tool_call,ask_user}.py``,
``event/llm_convertible/{message,action,observation,system}.py``, ``llm/message.py``,
``llm/utils/metrics.py``, ``tool/schema.py``, ``openhands-tools/openhands/tools/task/manager.py``,
``openhands-agent-server/openhands/agent_server/{conversation_service,models}.py``; the
``Observation`` shape is the same back to v1.1.0), OpenHands/OpenHands-CLI 1.16.0
(``openhands_cli/locations.py``, ``conversations/store/local.py``) and OpenHands/OpenHands
(Agent Canvas, ``docker/entrypoint.sh``).

* Where: the CLI writes to ``~/.openhands/conversations`` (``OPENHANDS_CONVERSATIONS_DIR``, or
  ``OPENHANDS_PERSISTENCE_DIR``/conversations). Agent Canvas writes to
  ``~/.openhands/agent-canvas/conversations`` (``OH_CONVERSATIONS_PATH``).
* Each conversation is ``<conversation id hex>/`` with ``base_state.json`` (the agent and its
  LLM, the workspace folder, token usage per LLM response in ``stats``, the branch HEAD
  ``leaf_event_id``), ``events/event-<index:05d>-<event id>.json`` (one event per file, a
  pydantic model tagged by ``kind``) and, from Agent Canvas, ``meta.json`` (title, created_at).
* Sub-agents started with the task tool persist under the parent: ``<parent>/subagents/<hex>/``.
* Events form a tree (``parent_id``); only the active branch, walked back from the HEAD, is read.
  Events without ``parent_id`` (older SDKs) chain to the previous file, as in the SDK.
* Event timestamps are ``datetime.now().isoformat()``: local time without a zone. They are read
  as local time of the machine running this adapter.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path
from typing import Any

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint

ABORTED = "turn_aborted"  # matches schema.INTERRUPT_MARKERS
_EVENT_RE = re.compile(r"^event-(?P<idx>\d{5,})-(?P<eid>[0-9a-fA-F\-]{8,})\.json$")
_ARTIFACTS = ("ConversationStateUpdateEvent", "ConversationErrorEvent")
_ROOT = "__root__"


def openhands_roots() -> list[Path]:
    """Conversation folders to scan. ``OPENHANDS_DATA_DIR`` (ours) stands in for ``~/.openhands``
    and then the tool's own per-store variables are ignored."""
    ours = os.environ.get("OPENHANDS_DATA_DIR")
    home = Path(ours or os.environ.get("OPENHANDS_PERSISTENCE_DIR") or "~/.openhands").expanduser()
    cli = None if ours else os.environ.get("OPENHANDS_CONVERSATIONS_DIR")
    canvas = None if ours else os.environ.get("OH_CONVERSATIONS_PATH")
    out = [Path(cli).expanduser() if cli else home / "conversations", Path(canvas).expanduser() if canvas else home / "agent-canvas" / "conversations"]
    seen: set[str] = set()
    return [p for p in out if not (str(p) in seen or seen.add(str(p)))]


def _read_json(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None


def _obj(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _ts(v: Any) -> dt.datetime | None:
    """Event timestamps are naive local times; anything with a zone goes through ``parse_ts``."""
    if isinstance(v, str) and v and not v.isdigit():
        try:
            d = dt.datetime.fromisoformat(v[:-1] + "+00:00" if v.endswith("Z") else v)
        except ValueError:
            return None
        if d.tzinfo is None:
            try:
                d = d.astimezone()  # interpret as local time
            except (OverflowError, OSError, ValueError):
                d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(dt.timezone.utc)
    return S.parse_ts(v)


def _content_text(items: Any) -> str | None:
    out = []
    for it in items if isinstance(items, list) else []:
        if isinstance(it, str):
            out.append(it)
        elif isinstance(it, dict):
            if isinstance(it.get("text"), str):
                out.append(it["text"])
            elif it.get("type") == "image" or "image_urls" in it:
                out.append("[image]")
    text = "".join(out)
    return text if text.strip() else None


def _is_conversation(d: Path) -> bool:
    return (d / "events").is_dir() or (d / "base_state.json").is_file()


def _walk(root: Path, parent: str | None, depth: int = 0):
    """(folder, parent conversation id) for each conversation under ``root``."""
    try:
        children = sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        return
    for d in children:
        if not _is_conversation(d):
            continue
        yield d, parent
        if depth < 4 and (d / "subagents").is_dir():
            yield from _walk(d / "subagents", d.name, depth + 1)


def _load_events(events_dir: Path) -> list[dict]:
    found: list[tuple[int, Path]] = []
    try:
        for p in events_dir.iterdir():
            if m := _EVENT_RE.match(p.name):
                found.append((int(m["idx"]), p))
    except OSError:
        return []
    out = []
    for _, p in sorted(found):
        e = _read_json(p)
        if isinstance(e, dict) and isinstance(e.get("id"), str):
            out.append(e)
    return out


def _active_branch(events: list[dict], state: dict) -> list[dict]:
    """The events on the conversation's active branch, oldest first (``ConversationState.active_branch``)."""
    if not events:
        return []
    if state.get("head_is_empty") and not state.get("leaf_event_id"):
        return []
    index = {e["id"]: i for i, e in enumerate(events)}
    leaf = state.get("leaf_event_id")
    if not isinstance(leaf, str) or leaf not in index:
        leaf = next((e["id"] for e in reversed(events) if e.get("kind") not in _ARTIFACTS), None)
    chain: list[dict] = []
    seen: set[str] = set()
    cur = leaf
    while cur is not None:
        if cur in seen or cur not in index:
            return [e for e in events if e.get("kind") not in _ARTIFACTS]  # broken tree: read the log as written
        seen.add(cur)
        i = index[cur]
        e = events[i]
        chain.append(e)
        pid = e.get("parent_id")
        if pid == _ROOT:
            cur = None
        elif isinstance(pid, str) and pid in index:
            cur = pid
        else:
            cur = events[i - 1]["id"] if i > 0 else None
    return chain[::-1]


def _token_usage(state: dict) -> tuple[dict[str, dict], str | None]:
    """(LLM response id -> token usage, model name) from ``base_state.stats``."""
    by_response: dict[str, dict] = {}
    model = None
    metrics = _obj(_obj(state.get("stats")).get("usage_to_metrics"))
    for usage_id, m in metrics.items():
        m = _obj(m)
        if not str(usage_id).startswith("task:") and isinstance(m.get("model_name"), str) and m["model_name"] != "default":
            model = model or m["model_name"]
        for u in m.get("token_usages") or []:
            u = _obj(u)
            rid = u.get("response_id")
            if isinstance(rid, str) and rid and rid not in by_response:
                by_response[rid] = u
    return by_response, model


def _usage_fields(u: dict) -> dict:
    out = dict(
        input_tokens=u.get("prompt_tokens"),
        output_tokens=u.get("completion_tokens"),
        cache_read_tokens=u.get("cache_read_tokens"),
        cache_write_tokens=u.get("cache_write_tokens"),
        reasoning_tokens=u.get("reasoning_tokens"),
    )
    return {k: v for k, v in out.items() if isinstance(v, int)}


def _reasoning(src: dict) -> list[str]:
    """Readable reasoning of an LLM message or action: reasoning_content, thinking blocks, Responses summary."""
    out: list[str] = []
    if isinstance(src.get("reasoning_content"), str) and src["reasoning_content"].strip():
        out.append(src["reasoning_content"])
    for b in src.get("thinking_blocks") or []:
        if isinstance(b, dict) and isinstance(b.get("thinking"), str) and b["thinking"].strip():
            out.append(b["thinking"])
    item = _obj(src.get("responses_reasoning_item"))
    parts = [x for x in (item.get("summary") or []) + (item.get("content") or []) if isinstance(x, str) and x.strip()]
    if parts:
        out.append("\n".join(parts))
    # Some providers repeat the same reasoning in two fields.
    return list(dict.fromkeys(out))


def _observation_text(obs: dict) -> str | None:
    text = _content_text(obs.get("content"))
    if text is None:
        for k in ("output", "text", "message"):
            if isinstance(obs.get(k), str) and obs[k].strip():
                return obs[k]
        rest = {k: v for k, v in obs.items() if k not in ("kind", "content", "is_error")}
        return dumps(rest) if rest else None
    return text


class OpenHands(Adapter):
    name = "openhands"
    display_name = "OpenHands"

    def discover(self):
        seen: set[str] = set()
        for root in openhands_roots():
            for d, parent in _walk(root, None):
                key = f"{self.name}:{d.name}"
                if key in seen:
                    continue
                seen.add(key)
                fp = file_fingerprint(d / "base_state.json", d / "events", d / "meta.json")
                yield Source(key=key, path=d, fingerprint=fp)

    def parse(self, path: Path) -> list[Parsed]:
        path = Path(path)
        try:
            return self._parse(path)
        except Exception:  # an event shape we did not expect; never fail the whole scan
            return []

    def _parse(self, path: Path) -> list[Parsed]:
        state = _obj(_read_json(path / "base_state.json"))
        meta_file = _obj(_read_json(path / "meta.json"))
        events = _active_branch(_load_events(path / "events"), state)
        if not events:
            return []
        parent = path.parent.parent.name if path.parent.name == "subagents" else None
        human = "subagent" if parent else "human"
        usage, metrics_model = _token_usage(state)
        agent = _obj(state.get("agent"))
        llm = _obj(agent.get("llm"))
        model = llm.get("model") if isinstance(llm.get("model"), str) else metrics_model
        used_responses: set[str] = set()
        steps: list[dict] = []
        calls: dict[str, str] = {}
        acp_last: dict[str, dict] = {}
        for e in events:
            if e.get("kind") == "ACPToolCallEvent" and isinstance(e.get("tool_call_id"), str):
                acp_last[e["tool_call_id"]] = e
        acp_done: set[str] = set()

        for e in events:
            kind = e.get("kind")
            ts = _ts(e.get("timestamp"))
            first = len(steps)
            eid = e.get("id")
            rid = e.get("llm_response_id") if isinstance(e.get("llm_response_id"), str) else None

            def add(**kw: Any) -> None:
                kw.setdefault("timestamp", ts)
                steps.append(S.new_step(**kw))

            if kind == "MessageEvent":
                msg = _obj(e.get("llm_message"))
                text = _content_text(msg.get("content"))
                if e.get("source") == "user":
                    src = "subagent" if (parent or e.get("sender")) else human
                    if text:
                        add(role="user", kind=S.USER_MESSAGE, text=text, prompt_source=src, step_id=eid)
                    if ext := _content_text(e.get("extended_content")):
                        add(role="system", kind=S.SYSTEM, text=ext, parent_id=eid)
                else:
                    for r in _reasoning(msg):
                        add(role="assistant", kind=S.REASONING, text=r, model=model, parent_id=eid)
                    if text:
                        add(role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=model, step_id=eid)
            elif kind == "ActionEvent":
                for r in _reasoning(e):
                    add(role="assistant", kind=S.REASONING, text=r, model=model, parent_id=eid)
                if thought := _content_text(e.get("thought")):
                    add(role="assistant", kind=S.ASSISTANT_MESSAGE, text=thought, model=model, parent_id=eid)
                tc = _obj(e.get("tool_call"))
                cid = e.get("tool_call_id") or tc.get("id")
                name = e.get("tool_name") or tc.get("name")
                action = _obj(e.get("action"))
                args = tc.get("arguments") if isinstance(tc.get("arguments"), str) else dumps({k: v for k, v in action.items() if k != "kind"} or None)
                if isinstance(cid, str):
                    calls[cid] = name
                add(role="assistant", kind=S.TOOL_CALL, tool_name=name, tool_call_id=cid, tool_input=args, model=model, step_id=eid)
                if action.get("kind") == "FinishAction" and isinstance(action.get("message"), str) and action["message"].strip():
                    add(role="assistant", kind=S.ASSISTANT_MESSAGE, text=action["message"], model=model, parent_id=eid)
            elif kind == "ObservationEvent":
                obs = _obj(e.get("observation"))
                add(role="tool", kind=S.TOOL_RESULT, tool_name=e.get("tool_name"), tool_call_id=e.get("tool_call_id"), tool_output=_observation_text(obs), is_error=bool(obs.get("is_error")), step_id=eid)
            elif kind == "UserRejectObservation":
                reason = e.get("rejection_reason") or ""
                add(role="tool", kind=S.TOOL_RESULT, tool_name=e.get("tool_name"), tool_call_id=e.get("tool_call_id"), tool_output=f"[rejected by user] {reason}".strip(), is_error=True, step_id=eid)
            elif kind == "AgentErrorEvent":
                cid = e.get("tool_call_id")
                err = e.get("error") if isinstance(e.get("error"), str) else dumps(e.get("error"))
                if isinstance(cid, str) and cid in calls:
                    add(role="tool", kind=S.TOOL_RESULT, tool_name=e.get("tool_name") or calls[cid], tool_call_id=cid, tool_output=err, is_error=True, step_id=eid)
                else:
                    add(role="system", kind=S.SYSTEM, text=err, is_error=True, step_id=eid)
            elif kind == "ACPToolCallEvent":
                cid = e.get("tool_call_id")
                if cid in acp_done:
                    continue
                acp_done.add(cid)
                last = acp_last.get(cid, e)
                raw_in = next((x.get("raw_input") for x in (e, last) if x.get("raw_input") is not None), None)
                add(role="assistant", kind=S.TOOL_CALL, tool_name=e.get("tool_kind") or e.get("title"), tool_call_id=cid, tool_input=dumps(raw_in), model=model, step_id=eid)
                if str(last.get("status") or "").lower() in ("completed", "failed") or last.get("raw_output") is not None:
                    out = dumps(last.get("raw_output")) if last.get("raw_output") is not None else _content_text(last.get("content")) or dumps(last.get("content"))
                    add(role="tool", kind=S.TOOL_RESULT, tool_name=e.get("tool_kind") or e.get("title"), tool_call_id=cid, tool_output=out, is_error=bool(last.get("is_error")) or str(last.get("status")).lower() == "failed", timestamp=_ts(last.get("timestamp")) or ts)
            elif kind == "AskUserAnswerEvent":
                text = "\n".join(x for x in (e.get("option_label"), e.get("text")) if isinstance(x, str) and x.strip())
                if text:
                    add(role="user", kind=S.USER_MESSAGE, text=text, prompt_source=human, step_id=eid)
            elif kind in ("CondensationSummaryEvent", "Condensation"):
                if isinstance(e.get("summary"), str) and e["summary"].strip():
                    add(role="system", kind=S.SYSTEM, text=e["summary"], step_id=eid)
            elif kind in ("PauseEvent", "InterruptEvent"):
                add(role="system", kind=S.SYSTEM, text=ABORTED, step_id=eid)
            elif kind == "ConversationErrorEvent":
                add(role="system", kind=S.SYSTEM, text=f"{e.get('code') or 'error'}: {e.get('detail') or ''}".strip(), is_error=True, step_id=eid)
            # SystemPromptEvent (the system prompt and tool list), state updates, token/log/hook/
            # streaming/reaction/edit/security events carry no conversation turns and are skipped.

            if len(steps) > first:
                steps[first]["raw"] = dumps({k: v for k, v in e.items() if k not in ("tools", "system_prompt")})
                if rid and rid not in used_responses and rid in usage:
                    used_responses.add(rid)  # one LLM response can produce several events
                    steps[first].update(_usage_fields(usage[rid]))
                    steps[first]["model"] = usage[rid].get("model") or steps[first].get("model")

        if not steps:
            return []
        workspace = _obj(state.get("workspace"))
        cwd = workspace.get("working_dir") if isinstance(workspace.get("working_dir"), str) else None
        extra = {
            "agent_kind": agent.get("kind"),
            "workspace_kind": workspace.get("kind"),
            "execution_status": state.get("execution_status"),
            "store": path.parent.parent.name if path.parent.name == "conversations" and path.parent.parent.name == "agent-canvas" else None,
            "forked_from": meta_file.get("forked_from_conversation_id"),
            "tags": state.get("tags") or meta_file.get("tags") or None,
        }
        title = meta_file.get("title") if isinstance(meta_file.get("title"), str) else None
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": path.name,
            "started_at": S.parse_ts(meta_file.get("created_at")) or _ts(events[0].get("timestamp")),
            "title": title or None,
            "cwd": cwd,
            "model": model,
            "parent_session_id": parent,
            "extra": dumps({k: v for k, v in extra.items() if v}),
        }
        return [Parsed(meta=meta, steps=steps)]
