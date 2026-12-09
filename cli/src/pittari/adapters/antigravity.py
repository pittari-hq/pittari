"""Google Antigravity adapter (SQLite protobuf conversations + JSONL transcripts)."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint, flatten_content, iter_jsonl
from .cursor import connect_ro


def antigravity_roots() -> list[Path]:
    env = os.environ.get("ANTIGRAVITY_HOME")
    if env:
        return [Path(env).expanduser()]
    return [Path("~/.gemini/antigravity-cli").expanduser(), Path("~/.gemini/antigravity").expanduser()]


def _varint(b: bytes, i: int) -> tuple[int, int]:
    v = s = 0
    while True:
        x = b[i]
        i += 1
        v |= (x & 0x7F) << s
        s += 7
        if x < 0x80:
            return v, i


def decode_protobuf(b: bytes, depth: int = 0) -> list | None:
    out: list = []
    i, n = 0, len(b)
    try:
        while i < n:
            key, i = _varint(b, i)
            f, w = key >> 3, key & 7
            if f == 0:
                return None
            if w == 0:
                v, i = _varint(b, i)
                out.append((f, v))
            elif w == 1:
                i += 8
            elif w == 5:
                i += 4
            elif w == 2:
                ln, i = _varint(b, i)
                sub = b[i : i + ln]
                i += ln
                if i > n:
                    return None
                nested = decode_protobuf(sub, depth + 1) if depth < 20 and ln else None
                text = None
                try:
                    t = sub.decode("utf-8")
                    if t and sum(c.isprintable() or c in "\n\r\t" for c in t) / len(t) > 0.97:
                        text = t
                except UnicodeDecodeError:
                    pass
                if text is not None and (nested is None or len(text) > 3):
                    out.append((f, text))
                elif nested is not None:
                    out.append((f, nested))
                else:
                    out.append((f, sub))
            else:
                return None
        return out
    except IndexError:
        return None


def _get(msg, *path):
    cur = [msg]
    for f in path:
        nxt = []
        for m in cur:
            if isinstance(m, list):
                nxt += [v for k, v in m if k == f]
        cur = nxt
    return cur


def _first_str(msg, *path) -> str | None:
    return next((v for v in _get(msg, *path) if isinstance(v, str)), None)


def _strings(msg, skip=(5,)) -> list[str]:
    out = []
    for k, v in msg or []:
        if k in skip:
            continue
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, list):
            out += _strings(v, ())
    return out


class Antigravity(Adapter):
    name = "antigravity"
    display_name = "Antigravity"

    def discover(self):
        for root in antigravity_roots():
            conv_dir = root / "conversations"
            if conv_dir.exists():
                for p in conv_dir.glob("*.db"):
                    yield Source(key=f"{self.name}:db:{p}", path=p, fingerprint=file_fingerprint(p, Path(f"{p}-wal")))
            brain_dir = root / "brain"
            if brain_dir.exists():
                for p in brain_dir.glob("*/.system_generated/logs/transcript.jsonl"):
                    yield Source(key=f"{self.name}:jsonl:{p}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        if path.suffix == ".jsonl":
            return self._parse_jsonl(path)
        return self._parse_db(path)

    def _parse_jsonl(self, path: Path) -> list[Parsed]:
        sid = path.parents[2].name if len(path.parents) >= 3 else path.stem
        meta: dict = {"agent": self.name, "session_id": sid, "source_path": str(path)}
        steps: list[dict] = []
        for d in iter_jsonl(path):
            raw = d.pop("__line__", None)
            ts = S.parse_ts(d.get("timestamp") or d.get("created_at"))
            role = d.get("role") or d.get("author") or "assistant"
            text = flatten_content(d.get("text") or d.get("content") or d.get("message"))
            if d.get("cwd") and not meta.get("cwd"):
                meta["cwd"] = d["cwd"]
            if d.get("tool_name") or d.get("tool"):
                name = d.get("tool_name") or d.get("tool")
                if d.get("kind") == "tool_result" or role == "tool" or "output" in d:
                    steps.append(
                        S.new_step(
                            timestamp=ts,
                            role="tool",
                            kind=S.TOOL_RESULT,
                            tool_name=name,
                            tool_call_id=d.get("tool_call_id") or d.get("id"),
                            tool_output=dumps(d.get("output") or d.get("tool_output") or text),
                            is_error=bool(d.get("is_error") or d.get("error")),
                            raw=raw,
                        )
                    )
                else:
                    steps.append(
                        S.new_step(
                            timestamp=ts,
                            role="assistant",
                            kind=S.TOOL_CALL,
                            tool_name=name,
                            tool_call_id=d.get("tool_call_id") or d.get("id"),
                            tool_input=dumps(d.get("args") or d.get("tool_input")),
                            model=d.get("model"),
                            raw=raw,
                        )
                    )
            elif role == "user" and text:
                steps.append(S.new_step(timestamp=ts, role="user", kind=S.USER_MESSAGE, text=text, prompt_source="human", raw=raw))
            elif role in ("assistant", "model") and text:
                steps.append(S.new_step(timestamp=ts, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=d.get("model"), raw=raw))
        return [Parsed(meta=meta, steps=steps)] if steps else []

    def _parse_db(self, path: Path) -> list[Parsed]:
        try:
            con = connect_ro(path)
            rows = list(con.execute("select idx, step_type, status, step_payload from steps order by idx"))
            meta_row = None
            try:
                meta_row = con.execute("select trajectory_id, cascade_id from trajectory_meta limit 1").fetchone()
            except sqlite3.Error:
                pass
            con.close()
        except sqlite3.Error:
            return []
        meta: dict = {"agent": self.name, "session_id": path.stem, "source_path": str(path)}
        if meta_row:
            meta["extra"] = json.dumps({"trajectory_id": meta_row[0], "cascade_id": meta_row[1]})
        steps: list[dict] = []
        pending_calls: list[tuple[str | None, str | None]] = []
        for idx, stype, status, payload in rows:
            msg = decode_protobuf(payload or b"") or []
            secs = next((v for v in _get(msg, 5, 1, 1) if isinstance(v, int)), None)
            ts = S.parse_ts(secs) if secs else None
            base = dict(timestamp=ts, step_id=str(idx))
            if stype == 14:
                text = _first_str(msg, 19, 2)
                steps.append(S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=text, prompt_source="human"))
                if not meta.get("cwd"):
                    uri = next((v for v in _get(msg, 19, 12, 12) if isinstance(v, str)), None)
                    if uri:
                        meta["cwd"] = uri.removeprefix("file://")
            elif stype == 15:
                thinking = _first_str(msg, 20, 3)
                if thinking:
                    steps.append(S.new_step(**base, role="assistant", kind=S.REASONING, text=thinking))
                text = _first_str(msg, 20, 1)
                if text:
                    steps.append(S.new_step(**base, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text))
                for call in _get(msg, 20, 7):
                    if not isinstance(call, list):
                        continue
                    cid, name, args = _first_str(call, 1), _first_str(call, 2), _first_str(call, 3)
                    pending_calls.append((cid, name))
                    steps.append(S.new_step(**base, role="assistant", kind=S.TOOL_CALL, tool_name=name, tool_call_id=cid, tool_input=args))
            elif stype == 17:
                steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text="\n".join(_strings(msg)), is_error=True))
            elif stype == 101:
                steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=_first_str(msg, 114, 1) or "\n".join(_strings(msg))))
            elif stype in (23,):
                continue
            else:
                cid, name = pending_calls.pop(0) if pending_calls else (None, None)
                out = "\n".join(s for s in _strings(msg) if not s.startswith(("type.googleapis.com/", "file:///")))
                steps.append(
                    S.new_step(
                        **base,
                        role="tool",
                        kind=S.TOOL_RESULT,
                        tool_call_id=cid,
                        tool_name=name,
                        tool_output=out,
                        is_error=status not in (None, 3),
                    )
                )
        return [Parsed(meta=meta, steps=steps)] if steps else []
