"""OpenAI Codex CLI adapter: ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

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
)
_EXIT = re.compile(r'(?:"exit_code"\s*:\s*|Exit code:?\s*|exited with code\s*)(-?\d+)')


def _exit_error(text: str | None) -> bool:
    if not text:
        return False
    return any(int(c) != 0 for c in _EXIT.findall(text[:4000]))


def _output_text(out) -> tuple[str | None, bool]:
    is_error = False
    if isinstance(out, str):
        try:
            j = json.loads(out)
            if isinstance(j, dict) and "output" in j:
                code = (j.get("metadata") or {}).get("exit_code")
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


class Codex(Adapter):
    name = "codex"
    display_name = "OpenAI Codex CLI"

    def discover(self):
        for sub in ("sessions", "archived_sessions"):
            root = codex_home() / sub
            if root.exists():
                for p in root.rglob("rollout-*.jsonl"):
                    yield Source(key=f"{self.name}:{p}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        meta: dict = {"agent": self.name, "source_path": str(path)}
        steps: list[dict] = []
        model = None
        call_names: dict[str, str] = {}
        totals = None
        extra: dict = {}
        prompt_source = None

        for d in iter_jsonl(path):
            raw = d.pop("__line__", None)
            typ = d.get("type")
            p = d.get("payload") if isinstance(d.get("payload"), dict) else d
            ts = S.parse_ts(d.get("timestamp"))

            if typ == "session_meta":
                meta["session_id"] = p.get("id") or p.get("session_id")
                meta["cwd"] = p.get("cwd")
                meta["agent_version"] = p.get("cli_version")
                meta["started_at"] = S.parse_ts(p.get("timestamp"))
                git = p.get("git") or {}
                meta["git_commit_start"] = git.get("commit_hash")
                meta["git_branch"] = git.get("branch")
                meta["git_repo_url"] = git.get("repository_url")
                src = p.get("source")
                src = src if isinstance(src, str) else (next(iter(src), None) if isinstance(src, dict) else None)
                prompt_source = "human" if src in ("cli", "vscode", "tui") else (src or None)
                continue
            if typ == "turn_context":
                model = p.get("model") or model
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
            if typ not in ("response_item", None):
                continue

            it = p.get("type")
            base = dict(timestamp=ts, step_id=p.get("id"), raw=raw)
            if it == "message":
                role = p.get("role")
                text = flatten_content(p.get("content"))
                if role == "assistant":
                    steps.append(S.new_step(**base, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=model))
                elif role == "user":
                    stripped = (text or "").lstrip()
                    kind = S.SYSTEM if stripped.startswith(_CONTEXT_PREFIXES) else S.USER_MESSAGE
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
            elif it == "reasoning":
                summary = "\n".join(b.get("text", "") for b in (p.get("summary") or []) if isinstance(b, dict)) or flatten_content(p.get("content"))
                steps.append(S.new_step(**base, role="assistant", kind=S.REASONING, text=summary or "[encrypted_reasoning]", model=model))
            elif it in ("function_call", "custom_tool_call", "local_shell_call", "web_search_call"):
                name = p.get("name") or it.replace("_call", "")
                args = p.get("arguments") if it == "function_call" else p.get("input") or p.get("action")
                cid = p.get("call_id") or p.get("id")
                if cid:
                    call_names[cid] = name
                steps.append(S.new_step(**base, role="assistant", kind=S.TOOL_CALL, tool_name=name, tool_call_id=cid, tool_input=args, model=model))
            elif it in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
                out, err = _output_text(p.get("output"))
                cid = p.get("call_id")
                steps.append(S.new_step(**base, role="tool", kind=S.TOOL_RESULT, tool_call_id=cid, tool_name=call_names.get(cid), tool_output=out, is_error=err))

        if totals:
            meta["input_tokens"] = totals.get("input_tokens")
            meta["output_tokens"] = totals.get("output_tokens")
            meta["cache_read_tokens"] = totals.get("cached_input_tokens")
            meta["reasoning_tokens"] = totals.get("reasoning_output_tokens")
        meta["model"] = model
        if extra:
            meta["extra"] = json.dumps(extra)
        if not meta.get("session_id"):
            meta["session_id"] = path.stem.split("-", 6)[-1] if path.stem.startswith("rollout-") else path.stem
        return [Parsed(meta=meta, steps=steps)] if steps else []
