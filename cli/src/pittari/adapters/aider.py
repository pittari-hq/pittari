"""Aider adapter: parses .aider.chat.history.md files inside local repositories."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from .. import schema as S
from .base import Adapter, Parsed, Source, file_fingerprint

_SESSION_HEADER = re.compile(r"^#\s*aider chat started at\s+(.+)$", re.M)


def aider_search_roots() -> list[Path]:
    if env := os.environ.get("AIDER_SEARCH_DIRS"):
        return [Path(p).expanduser() for p in env.split(os.pathsep) if p.strip()]
    return [Path.cwd()]


class Aider(Adapter):
    name = "aider"
    display_name = "Aider"

    def discover(self):
        seen: set[Path] = set()
        for root in aider_search_roots():
            if not root.exists():
                continue
            cand = root / ".aider.chat.history.md"
            if cand.is_file() and cand not in seen:
                seen.add(cand)
                yield Source(key=f"{self.name}:{cand}", path=cand, fingerprint=file_fingerprint(cand))

    def parse(self, path: Path) -> list[Parsed]:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        matches = list(_SESSION_HEADER.finditer(text))
        if not matches:
            return []
        out: list[Parsed] = []
        for idx, m in enumerate(matches):
            start_ts = S.parse_ts(m.group(1).strip().replace(" ", "T"))
            body_start = m.end()
            body_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            body = text[body_start:body_end]
            steps: list[dict] = []
            cur_role: str | None = None
            buf: list[str] = []

            def flush():
                nonlocal buf
                joined = "\n".join(buf).strip()
                if joined and cur_role:
                    if cur_role == "user":
                        steps.append(S.new_step(timestamp=start_ts, role="user", kind=S.USER_MESSAGE, text=joined, prompt_source="human"))
                    else:
                        steps.append(S.new_step(timestamp=start_ts, role="assistant", kind=S.ASSISTANT_MESSAGE, text=joined))
                buf = []

            for line in body.splitlines():
                if line.startswith("#### "):
                    flush()
                    cur_role = "user"
                    buf.append(line[5:])
                elif line.startswith("> "):
                    continue
                else:
                    if cur_role == "user" and not line.startswith("#### ") and line.strip() == "":
                        flush()
                        cur_role = "assistant"
                    elif cur_role is None and line.strip():
                        cur_role = "assistant"
                        buf.append(line)
                    elif cur_role is not None:
                        buf.append(line)
            flush()
            if steps:
                sid = hashlib.sha1(f"{path}:{idx}:{m.group(1)}".encode()).hexdigest()[:16]
                meta = {
                    "agent": self.name,
                    "session_id": f"aider-{sid}",
                    "cwd": str(path.parent),
                    "source_path": str(path),
                    "started_at": start_ts,
                }
                out.append(Parsed(meta=meta, steps=steps))
        return out
