"""Windsurf (now Devin Desktop) adapter for Cascade conversations.

Cascade keeps its history in ``~/.codeium/windsurf/cascade/``. Those files are not
a documented format and are reported to be encrypted, so they are not read here.

The one documented, readable record is the transcript Cascade writes when a
``post_cascade_response_with_transcript`` hook is configured, for example in
``~/.codeium/windsurf/hooks.json``::

    {"hooks": {"post_cascade_response_with_transcript": [{"command": "true"}]}}

After each response Cascade then writes the whole conversation to
``~/.windsurf/transcripts/<trajectory_id>.jsonl`` and keeps the newest 100 files.
Each line is one step: ``{"type": ..., "status": ..., "<type>": {...}}``. Windsurf
documents three step types (``user_input``, ``planner_response``, ``code_action``)
and says the others may change, so any other step is kept as-is under its own type
name instead of being interpreted.

A transcript has no timestamps, model or working directory.
"""

from __future__ import annotations

import datetime as dt
import json
from collections import Counter
from pathlib import Path

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint, iter_jsonl


def transcripts_dir() -> Path:
    return Path("~/.windsurf/transcripts").expanduser()


def _repo_root(file_path: str) -> str | None:
    """The nearest directory above ``file_path`` that holds a ``.git`` entry."""
    p = Path(file_path)
    if not p.is_absolute():
        return None
    for parent in p.parents:
        try:
            if (parent / ".git").exists():
                return str(parent)
        except OSError:
            return None
    return None


def _infer_cwd(edited_paths: list[str]) -> str | None:
    """The repository most of the session's edited files live in, if still on disk."""
    roots = Counter(r for r in map(_repo_root, edited_paths) if r)
    return roots.most_common(1)[0][0] if roots else None


class Windsurf(Adapter):
    name = "windsurf"
    display_name = "Windsurf"
    notes = "Needs a transcript hook. See the README."

    def discover(self):
        root = transcripts_dir()
        if not root.is_dir():
            return
        for p in sorted(root.glob("*.jsonl")):
            yield Source(key=f"{self.name}:{p.stem}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        try:
            mtime = dt.datetime.fromtimestamp(path.stat().st_mtime, tz=dt.timezone.utc)
        except OSError:
            return []
        steps: list[dict] = []
        edited: list[str] = []
        for d in iter_jsonl(path):
            raw = d.pop("__line__", None)
            typ = d.get("type")
            if not isinstance(typ, str) or not typ:
                continue
            body = d.get(typ)
            data = body if isinstance(body, dict) else {}
            if typ == "user_input":
                text = data.get("user_response")
                if isinstance(text, str) and text:
                    steps.append(S.new_step(role="user", kind=S.USER_MESSAGE, text=text, prompt_source="human", raw=raw))
            elif typ == "planner_response":
                text = data.get("response")
                if isinstance(text, str) and text:
                    steps.append(S.new_step(role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, raw=raw))
            elif typ == "code_action":
                if isinstance(data.get("path"), str):
                    edited.append(data["path"])
                steps.append(S.new_step(role="assistant", kind=S.TOOL_CALL, tool_name=typ, tool_input=dumps(data), raw=raw))
            else:
                # A step type Windsurf does not document. Keep its data, claim nothing about it.
                steps.append(
                    S.new_step(role="assistant", kind=S.OTHER, tool_name=typ, tool_input=dumps(body) if body is not None else None, raw=raw)
                )
        if not any(s["kind"] in (S.USER_MESSAGE, S.ASSISTANT_MESSAGE) for s in steps):
            return []
        cwd = _infer_cwd(edited)
        extra = {
            "source": "post_cascade_response_with_transcript",
            "transcript_modified_at": mtime.isoformat(),
            "step_types": dict(Counter(s["tool_name"] for s in steps if s["kind"] == S.OTHER)),
        }
        if cwd:
            extra["cwd_source"] = "git root of files edited in the session"
        meta = {
            "agent": self.name,
            "session_id": path.stem,
            "source_path": str(path),
            "cwd": cwd,
            "extra": json.dumps(extra, ensure_ascii=False),
        }
        return [Parsed(meta=meta, steps=steps)]


__all__ = ["Windsurf", "transcripts_dir"]
