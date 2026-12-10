"""Google Antigravity adapter.

On-disk layout under ``~/.gemini/antigravity`` (one conversation = one session)::

    conversations/<id>.db                                    SQLite, one protobuf payload per step
    brain/<id>/.system_generated/logs/transcript_full.jsonl  the same steps as readable JSON
    brain/<id>/.system_generated/logs/transcript.jsonl       same again, long fields truncated
    conversation_summaries.db                                title, workspace folders, parent conversation

The JSONL transcript is the readable copy and is preferred for content: one
record per step with ``source`` / ``type`` / ``content`` / ``thinking`` /
``tool_calls``. The database supplies steps the transcript lacks, and is parsed
on its own (best effort, from protobuf field numbers) when there is no transcript.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint, flatten_content, iter_jsonl
from .cursor import connect_ro, uri_to_path

_TRANSCRIPTS = ("transcript_full.jsonl", "transcript.jsonl")  # best first
_USER_REQUEST = re.compile(r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.S)

# steps.step_type values
_USER_INPUT, _PLANNER, _ERROR, _CHECKPOINT, _SYSTEM_MESSAGE = 14, 15, 17, 23, 101
_STATUS_DONE = 3


def antigravity_roots() -> list[Path]:
    env = os.environ.get("ANTIGRAVITY_HOME")
    if env:
        return [Path(env).expanduser()]
    return [Path("~/.gemini/antigravity-cli").expanduser(), Path("~/.gemini/antigravity").expanduser()]


# --------------------------------------------------------------------------- protobuf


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
    """Schema-less protobuf decode to ``[(field, value)]``.

    A length-delimited value is ambiguous (string, bytes or nested message); it is
    returned as text when it looks like text. ``_get`` re-decodes such a value when a
    path continues into it, so a message that happens to look like text is still reachable.
    """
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


def _as_msg(v) -> list | None:
    if isinstance(v, list):
        return v
    if isinstance(v, str):
        v = v.encode("utf-8")
    if isinstance(v, bytes) and v:
        return decode_protobuf(v)
    return None


def _get(msg, *path):
    cur = [msg]
    for f in path:
        nxt = []
        for m in cur:
            m = _as_msg(m)
            if m:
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


# --------------------------------------------------------------------------- files


def _transcript_for(root: Path, cid: str) -> Path | None:
    logs = root / "brain" / cid / ".system_generated" / "logs"
    return next((logs / name for name in _TRANSCRIPTS if (logs / name).is_file()), None)


def _locate(path: Path) -> tuple[Path | None, str, Path | None, Path | None]:
    """(root, conversation id, database, transcript) for a database or transcript path."""
    if path.suffix == ".jsonl":
        if len(path.parents) >= 5 and path.parents[3].name == "brain":
            root, cid = path.parents[4], path.parents[2].name
            db = root / "conversations" / f"{cid}.db"
            return root, cid, db if db.is_file() else None, _transcript_for(root, cid) or path
        return None, path.parents[2].name if len(path.parents) >= 3 else path.stem, None, path
    root = path.parent.parent if path.parent.name == "conversations" else None
    return root, path.stem, path, _transcript_for(root, path.stem) if root else None


def _query(db: Path, sql: str, params: tuple = ()) -> list[tuple]:
    try:
        con = connect_ro(db)
    except sqlite3.Error:
        return []
    try:
        return list(con.execute(sql, params))
    except sqlite3.Error:
        return []
    finally:
        con.close()


def _paths(value: Any) -> list[str]:
    """Local paths from a workspace list stored as a JSON array (or a plain list) of file URIs."""
    if isinstance(value, str):
        text = value.strip()
        try:
            value = json.loads(text) if text.startswith("[") else [u for u in re.split(r"[\n,]", text) if u.strip()]
        except ValueError:
            value = []
    out = []
    for u in value if isinstance(value, list) else []:
        p = uri_to_path(u.strip()) if isinstance(u, str) else None
        if p and p not in out:
            out.append(p)
    return out


_summaries_cache: dict[str, tuple[str, dict[str, dict]]] = {}


def _summaries(root: Path | None) -> dict[str, dict]:
    """Rows of ``conversation_summaries.db`` by conversation id."""
    if root is None:
        return {}
    db = root / "conversation_summaries.db"
    if not db.is_file():
        return {}
    sig = file_fingerprint(db, Path(f"{db}-wal"))
    cached = _summaries_cache.get(str(db))
    if cached and cached[0] == sig:
        return cached[1]
    wanted = ("title", "workspace_uris", "parent_conversation_id", "agent_name", "nesting_depth", "status", "project_id")
    have = {r[1] for r in _query(db, "pragma table_info(conversation_summaries)")}
    cols = [c for c in wanted if c in have]
    rows: dict[str, dict] = {}
    if "conversation_id" in have:
        for r in _query(db, f"select conversation_id, {', '.join(cols) or 'null'} from conversation_summaries"):
            rows[r[0]] = dict(zip(cols, r[1:]))
    _summaries_cache[str(db)] = (sig, rows)
    return rows


def _pick_workspace(folders: list[str], files: list[str]) -> str | None:
    """The folder holding most of the files the conversation touched; the first one on a tie."""
    if not folders:
        return None
    votes = Counter()
    for p in files:
        hits = [f for f in folders if p == f or p.startswith(f.rstrip("/\\") + "/") or p.startswith(f.rstrip("/\\") + "\\")]
        if hits:
            votes[max(hits, key=len)] += 1
    return max(folders, key=lambda f: votes[f]) if votes else None


# --------------------------------------------------------------------------- adapter


class Antigravity(Adapter):
    name = "antigravity"
    display_name = "Antigravity"

    def discover(self):
        # One source per conversation: its database and its transcript are the same session.
        found: dict[str, tuple[Path, str]] = {}
        for root in antigravity_roots():
            ids: dict[str, Path | None] = {}
            conv_dir = root / "conversations"
            if conv_dir.is_dir():
                ids.update({p.stem: p for p in conv_dir.glob("*.db")})
            brain_dir = root / "brain"
            if brain_dir.is_dir():
                for d in brain_dir.iterdir():
                    if d.name not in ids and _transcript_for(root, d.name):
                        ids[d.name] = None
            summaries = root / "conversation_summaries.db"
            for cid, db in ids.items():
                if cid in found:
                    continue
                transcript = _transcript_for(root, cid)
                path = db or transcript
                parts = [db, Path(f"{db}-wal")] if db else []
                parts += [transcript] if transcript else []
                found[cid] = (path, file_fingerprint(*parts, summaries))
        for cid in sorted(found):
            path, fingerprint = found[cid]
            yield Source(key=f"{self.name}:{cid}", path=path, fingerprint=fingerprint)

    def parse(self, path: Path) -> list[Parsed]:
        path = Path(path)
        root, cid, db, transcript = _locate(path)
        info = _summaries(root).get(cid, {})
        parent = info.get("parent_conversation_id") or None

        meta: dict = {"agent": self.name, "session_id": cid, "source_path": str(path)}
        extra: dict = {}
        folders = _paths(info.get("workspace_uris"))
        files: list[str] = []
        groups: list[tuple[int | None, list[dict]]] = []  # (step index, steps), in order

        if transcript:
            groups = self._transcript_groups(transcript, parent, meta, files)
            extra["transcript"] = transcript.name
        if db:
            rows = _query(db, "select idx, step_type, status, step_payload from steps order by idx")
            have = {i for i, _ in groups}
            missing = [r for r in rows if r[0] not in have] if groups else rows
            db_groups = self._db_groups(rows if not groups else missing, parent, meta, files, standalone=not groups)
            if groups:
                for idx, steps in db_groups:  # put each step the transcript lacks after its predecessor
                    pos = max((n + 1 for n, (i, _) in enumerate(groups) if i is not None and i < idx), default=0)
                    groups.insert(pos, (idx, steps))
                if db_groups:
                    extra["steps_from_database"] = len(db_groups)
            else:
                groups = db_groups
            ids = _query(db, "select trajectory_id, cascade_id from trajectory_meta limit 1")
            if ids:
                extra["trajectory_id"], extra["cascade_id"] = ids[0]
            if not folders:
                for (blob,) in _query(db, "select data from trajectory_metadata_blob"):
                    folders += [p for p in _paths([v for v in _get(decode_protobuf(blob or b"") or [], 7) if isinstance(v, str)]) if p not in folders]

        steps = [s for _, group in groups for s in group]
        if not steps:
            return []

        if folders:
            meta["cwd"] = _pick_workspace(folders, files) or folders[0]
            extra["cwd_source"] = "workspace"
            if len(folders) > 1:
                extra["workspaces"] = folders
        elif not meta.get("cwd"):
            # No workspace recorded for this conversation: use a workspace of another
            # conversation, but only if this one's file paths fall inside it.
            known = [f for row in _summaries(root).values() for f in _paths(row.get("workspace_uris"))]
            if guess := _pick_workspace(list(dict.fromkeys(known)), files):
                meta["cwd"] = guess
                extra["cwd_source"] = "tool_paths"
        if parent:
            meta["parent_session_id"] = parent
        if info.get("title"):
            meta["title"] = info["title"]
        models = Counter(s["model"] for s in steps if s.get("model"))
        if models:
            meta["model"] = models.most_common(1)[0][0]
        for key in ("agent_name", "nesting_depth", "status", "project_id"):
            if info.get(key) not in (None, "", 0):
                extra[key] = info[key]
        if extra:
            meta["extra"] = json.dumps(extra, ensure_ascii=False, default=str)
        return [Parsed(meta=meta, steps=steps)]

    # ------------------------------------------------------------------ transcript

    def _transcript_groups(self, path: Path, parent: str | None, meta: dict, files: list[str]) -> list[tuple[int | None, list[dict]]]:
        groups: list[tuple[int | None, list[dict]]] = []
        pending: list[tuple[str, str | None]] = []  # tool calls of the last model step still waiting for a result
        seen: Counter = Counter()
        for n, d in enumerate(iter_jsonl(path)):
            raw = d.pop("__line__", None)
            if not isinstance(d.get("type"), str) or "source" not in d:
                steps = self._legacy_record(d, raw, meta)
                if steps:
                    groups.append((None, steps))
                continue
            idx = d.get("step_index") if isinstance(d.get("step_index"), int) else None
            # A rewound conversation logs the same step index again; keep step ids unique.
            key = idx if idx is not None else f"line{n}"
            seen[key] += 1
            uid = str(key) if seen[key] == 1 else f"{key}.{seen[key]}"
            typ, source = d["type"], d.get("source")
            content = d.get("content") if isinstance(d.get("content"), str) else flatten_content(d.get("content"))
            error = d.get("error") if isinstance(d.get("error"), str) and d.get("error") else None
            failed = d.get("status") == "ERROR" or bool(error)
            base = dict(timestamp=S.parse_ts(d.get("created_at")), step_id=uid, raw=raw)
            steps: list[dict] = []

            if typ == "USER_INPUT":
                # The prompt is wrapped: <USER_REQUEST>prompt</USER_REQUEST> plus metadata blocks.
                m = _USER_REQUEST.search(content or "")
                text = m.group(1).strip() if m else (content or "")
                rest = ((content or "")[: m.start()] + (content or "")[m.end() :]).strip() if m else ""
                who = "human" if source == "USER_EXPLICIT" else (str(source).lower() if source else None)
                if text:
                    steps.append(S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=text, prompt_source=who))
                if rest:
                    steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=rest))
            elif typ == "PLANNER_RESPONSE":
                model = d.get("model") or None
                common = dict(**base, role="assistant", model=model)
                if d.get("thinking"):
                    steps.append(S.new_step(**common, kind=S.REASONING, text=d["thinking"]))
                if content:
                    steps.append(S.new_step(**common, kind=S.ASSISTANT_MESSAGE, text=content))
                pending = []
                for i, call in enumerate(d.get("tool_calls") or []):
                    if not isinstance(call, dict):
                        continue
                    # Calls carry no id here. Results follow as GENERIC records, in call order.
                    call_id = f"{uid}:{i}"
                    pending.append((call_id, call.get("name")))
                    args = call.get("args")
                    if isinstance(args, dict):
                        files += [v for k, v in args.items() if k.lower().endswith("path") and isinstance(v, str)]
                    steps.append(S.new_step(**common, kind=S.TOOL_CALL, tool_name=call.get("name"), tool_call_id=call_id, tool_input=args))
                if error:
                    steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=error, is_error=True))
                usage = {
                    k: d.get(src)
                    for k, src in (("input_tokens", "input_tokens"), ("output_tokens", "output_tokens"), ("cache_read_tokens", "cache_read_tokens"))
                    if isinstance(d.get(src), (int, float))
                }
                if usage:
                    if not steps:
                        steps.append(S.new_step(**common, kind=S.OTHER))
                    steps[0].update(usage)
            elif typ == "GENERIC" and source == "MODEL":
                call_id, name = pending.pop(0) if pending else (None, None)
                out = content or ""
                if error and error not in out:
                    out = f"{out}\n{error}".strip()
                for m in d.get("media") or []:
                    if isinstance(m, dict):
                        out += f"\n[media: {m.get('mime_type') or 'file'}]"
                steps.append(S.new_step(**base, role="tool", kind=S.TOOL_RESULT, tool_call_id=call_id, tool_name=name, tool_output=out, is_error=failed))
            elif typ == "SYSTEM_MESSAGE" and parent and not groups:
                # A subagent conversation opens with the task its parent gave it.
                steps.append(S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=content, prompt_source="subagent"))
            elif content or error:
                steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=content or error, is_error=failed))
            if steps:
                groups.append((idx, steps))
        return groups

    @staticmethod
    def _legacy_record(d: dict, raw: str | None, meta: dict) -> list[dict]:
        """Older flat transcript records: ``{"role", "text", "timestamp"}`` (+ ``tool_name``, ``output``)."""
        ts = S.parse_ts(d.get("timestamp") or d.get("created_at"))
        role = d.get("role") or d.get("author") or "assistant"
        text = flatten_content(d.get("text") or d.get("content") or d.get("message"))
        if d.get("cwd") and not meta.get("cwd"):
            meta["cwd"] = d["cwd"]
        name = d.get("tool_name") or d.get("tool")
        if name:
            call_id = d.get("tool_call_id") or d.get("id")
            if d.get("kind") == "tool_result" or role == "tool" or "output" in d:
                out = dumps(d.get("output") or d.get("tool_output") or text)
                return [S.new_step(timestamp=ts, role="tool", kind=S.TOOL_RESULT, tool_name=name, tool_call_id=call_id, tool_output=out, is_error=bool(d.get("is_error") or d.get("error")), raw=raw)]
            args = dumps(d.get("args") or d.get("tool_input"))
            return [S.new_step(timestamp=ts, role="assistant", kind=S.TOOL_CALL, tool_name=name, tool_call_id=call_id, tool_input=args, model=d.get("model"), raw=raw)]
        if role == "user" and text:
            return [S.new_step(timestamp=ts, role="user", kind=S.USER_MESSAGE, text=text, prompt_source="human", raw=raw)]
        if role in ("assistant", "model") and text:
            return [S.new_step(timestamp=ts, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=d.get("model"), raw=raw)]
        return []

    # ------------------------------------------------------------------ database

    def _db_groups(self, rows: list[tuple], parent: str | None, meta: dict, files: list[str], *, standalone: bool) -> list[tuple[int, list[dict]]]:
        groups: list[tuple[int, list[dict]]] = []
        pending: list[tuple[str | None, str | None]] = []
        names: dict[str | None, str | None] = {}
        for idx, stype, status, payload in rows:
            msg = decode_protobuf(payload or b"") or []
            secs = next((v for v in _get(msg, 5, 1, 1) if isinstance(v, int)), None)
            base = dict(timestamp=S.parse_ts(secs) if secs else None, step_id=str(idx))
            steps: list[dict] = []
            if stype == _USER_INPUT:
                text = _first_str(msg, 19, 2)
                if text:
                    steps.append(S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=text, prompt_source="human"))
                uri = _first_str(msg, 19, 12, 12)
                if uri and not meta.get("cwd"):
                    meta["cwd"] = uri_to_path(uri)
            elif stype == _PLANNER:
                if thinking := _first_str(msg, 20, 3):
                    steps.append(S.new_step(**base, role="assistant", kind=S.REASONING, text=thinking))
                if text := _first_str(msg, 20, 1):
                    steps.append(S.new_step(**base, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text))
                pending = []
                for i, call in enumerate(_get(msg, 20, 7)):
                    if _as_msg(call) is None:
                        continue
                    call_id = _first_str(call, 1) or f"{idx}:{i}"
                    name, args = _first_str(call, 2), _first_str(call, 3)
                    pending.append((call_id, name))
                    names[call_id] = name
                    try:
                        parsed = json.loads(args) if args else None
                    except ValueError:
                        parsed = None
                    if isinstance(parsed, dict):
                        files += [v for k, v in parsed.items() if k.lower().endswith("path") and isinstance(v, str)]
                    steps.append(S.new_step(**base, role="assistant", kind=S.TOOL_CALL, tool_name=name, tool_call_id=call_id, tool_input=args))
            elif stype == _ERROR:
                steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text="\n".join(_strings(msg)) or "error", is_error=True))
            elif stype == _SYSTEM_MESSAGE:
                text = _first_str(msg, 114, 1) or "\n".join(_strings(msg))
                if parent and standalone and not groups:
                    steps.append(S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=text, prompt_source="subagent"))
                elif text:
                    steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=text))
            elif stype == _CHECKPOINT:
                if standalone and (text := "\n".join(_strings(msg))):
                    steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=text))
            else:
                # Anything else is the result of a tool call. It names its call (field 5.4.1); else take them in order.
                ref = _first_str(msg, 5, 4, 1)
                hit = next((n for n, (cid, _) in enumerate(pending) if cid == ref), None if ref else 0)
                call_id, name = pending.pop(hit) if pending and hit is not None else (ref, names.get(ref))
                out = "\n".join(s for s in _strings(msg) if not s.startswith(("type.googleapis.com/", "file:///")))
                steps.append(S.new_step(**base, role="tool", kind=S.TOOL_RESULT, tool_call_id=call_id, tool_name=name, tool_output=out, is_error=status not in (None, _STATUS_DONE)))
            if steps:
                groups.append((idx, steps))
        return groups
