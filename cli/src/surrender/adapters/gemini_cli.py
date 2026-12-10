"""Gemini CLI adapter.

On-disk format, checked against the Gemini CLI source (google-gemini/gemini-cli v0.73.0:
``packages/core/src/services/chatRecordingService.ts``, ``chatRecordingTypes.ts``,
``config/storage.ts``, ``config/projectRegistry.ts``, ``config/storageMigration.ts``):

* Sessions live in ``~/.gemini/tmp/<project>/chats/``. ``<project>`` is a short slug in current
  versions and the sha256 of the project root in older ones. Starting the current CLI in a project
  *copies* the old hash directory to the slug directory and leaves the original behind, so the same
  session can sit in two directories.
* Main sessions are ``session-<YYYY-MM-DDTHH-MM>-<id8>.jsonl`` (older: one pretty-printed
  ``.json`` document with the same fields). Resuming a ``.json`` session rewrites it as ``.jsonl``
  next to the original. Subagent sessions are ``chats/<parentSessionId>/<sessionId>.jsonl``.
* A ``.jsonl`` file is an append-only log: a metadata line (``sessionId``, ``projectHash``,
  ``startTime``, ...), message records (same ``id`` again replaces the earlier one), and
  ``$set`` / ``$patch`` / ``$rewindTo`` update records.
* The project directory is never written into the session. It is recovered from the
  ``.project_root`` marker in the slug directory, from ``~/.gemini/projects.json`` (path -> slug),
  or, for hash directories, by finding a known path whose sha256 equals ``projectHash``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps, file_fingerprint

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_COMMAND = re.compile(r"^(/[A-Za-z][\w:.-]*|\?)(\s|$)")
_CONTEXT_PREFIXES = ("<session_context>", "<hook_context>")
_DONE_STATUSES = ("success", "error", "cancelled")
_PROJECT_ROOT_FILE = ".project_root"


def gemini_home() -> Path:
    """The primary ``.gemini`` directory (kept for callers that want a single path)."""
    return gemini_dirs()[0]


def gemini_dirs() -> list[Path]:
    """Every directory Gemini CLI may keep runtime state in, most specific first.

    ``GEMINI_HOME`` points straight at a ``.gemini`` directory (Surrender AI's own override).
    ``GEMINI_CLI_HOME`` is the tool's variable and replaces the *home* directory.
    Under macOS seatbelt sandboxing the CLI writes to ``~/.cache/.gemini`` instead.
    """
    out: list[Path] = []
    if env := os.environ.get("GEMINI_HOME"):
        out.append(Path(env).expanduser())
    home = Path(os.environ.get("GEMINI_CLI_HOME") or "~").expanduser()
    out += [home / ".gemini", home / ".cache" / ".gemini"]
    seen: set[str] = set()
    return [p for p in out if not (str(p) in seen or seen.add(str(p)))]


def _sha(path: str) -> str:
    return hashlib.sha256(path.encode("utf-8")).hexdigest()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None


_INDEX_CACHE: dict[str, tuple[str, tuple[dict[str, str], dict[str, str]]]] = {}


def _project_index(runtime: Path) -> tuple[dict[str, str], dict[str, str]]:
    """(slug -> project path, sha256(project path) -> project path) for one ``.gemini`` dir."""
    registry = runtime / "projects.json"
    bases = [runtime / "tmp", runtime / "history"]
    stamp = file_fingerprint(registry, *bases)
    cached = _INDEX_CACHE.get(str(runtime))
    if cached and cached[0] == stamp:
        return cached[1]
    by_slug: dict[str, str] = {}
    by_hash: dict[str, str] = {}

    def add(path: Any, slug: str | None = None) -> None:
        if isinstance(path, str) and path.strip():
            path = path.strip()
            by_hash.setdefault(_sha(path), path)
            if slug:
                by_slug.setdefault(slug, path)

    data = _read_json(registry)
    projects = data.get("projects") if isinstance(data, dict) else None
    if isinstance(projects, dict):
        for path, slug in projects.items():
            add(path, slug if isinstance(slug, str) else None)
    for base in bases:
        try:
            children = list(base.iterdir())
        except OSError:
            continue
        for child in children:
            try:
                owner = (child / _PROJECT_ROOT_FILE).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            add(owner, child.name)
    trusted = _read_json(runtime / "trustedFolders.json")
    if isinstance(trusted, dict):
        for path in trusted:
            add(path)
    _INDEX_CACHE[str(runtime)] = (stamp, (by_slug, by_hash))
    return by_slug, by_hash


def _locate(path: Path) -> tuple[Path | None, Path | None, str | None]:
    """(project dir, .gemini dir, parent session id) for a session file path."""
    for anc in path.parents:
        if anc.name == "chats":
            project = anc.parent
            runtime = project.parent.parent if project.parent.name == "tmp" else None
            parent_sid = path.parent.name if path.parent != anc else None
            return project, runtime, parent_sid
    return None, None, None


def _path_candidates(data: dict) -> Iterable[str]:
    """Absolute paths the session itself mentions, and their ancestors."""
    seen: set[str] = set()

    def expand(p: str) -> Iterable[str]:
        p = p.strip()
        if not p or len(p) > 4096 or "\n" in p:
            return
        if not (p.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", p)):
            return
        cur = p.rstrip("/\\") or p
        for _ in range(40):
            if cur in seen:
                break
            seen.add(cur)
            yield cur
            parent = os.path.dirname(cur)
            if not parent or parent == cur:
                break
            cur = parent

    for d in data.get("directories") or []:
        if isinstance(d, str):
            yield from expand(d)
    for m in data.get("messages") or []:
        if not isinstance(m, dict):
            continue
        for tc in m.get("toolCalls") or []:
            args = tc.get("args") if isinstance(tc, dict) else None
            if isinstance(args, dict):
                for v in args.values():
                    if isinstance(v, str):
                        yield from expand(v)


def _resolve_cwd(path: Path, data: dict) -> tuple[str | None, str | None]:
    """Return (cwd, how it was found). The hash checks are exact: sha256(path) == projectHash."""
    project, runtime, _ = _locate(path)
    if project is None:
        return None, None
    try:
        owner = (project / _PROJECT_ROOT_FILE).read_text(encoding="utf-8", errors="replace").strip()
        if owner:
            return owner, "project_root_marker"
    except OSError:
        pass
    by_slug, by_hash = _project_index(runtime) if runtime else ({}, {})
    if project.name in by_slug:
        return by_slug[project.name], "projects_registry"
    targets = {h for h in (data.get("projectHash"), project.name) if isinstance(h, str) and _HEX64.match(h)}
    for h in targets:
        if h in by_hash:
            return by_hash[h], "project_hash_registry"
    if targets:
        for cand in _path_candidates(data):
            if _sha(cand) in targets:
                return cand, "project_hash_session_paths"
    return None, None


def _apply_patch(msgs: dict[str, dict], patch: Any) -> None:
    if not isinstance(patch, dict) or not isinstance(patch.get("id"), str):
        return
    existing = msgs.get(patch["id"])
    if existing is None:
        return
    if patch.get("content") is not None:
        existing["content"] = patch["content"]
    calls = existing.get("toolCalls")
    if isinstance(patch.get("toolCalls"), list) and existing.get("type") == "gemini" and isinstance(calls, list):
        for tp in patch["toolCalls"]:
            if not isinstance(tp, dict) or "result" not in tp:
                continue
            for tc in calls:
                if isinstance(tc, dict) and tc.get("id") == tp.get("id"):
                    tc["result"] = tp["result"]
                    break


def _load_session(path: Path) -> dict | None:
    """Replay a session file the way the CLI's own loader does. Returns the ConversationRecord."""
    text = path.read_text(encoding="utf-8", errors="replace")
    meta: dict = {}
    msgs: dict[str, dict] = {}  # insertion ordered; re-assigning an id keeps its position
    anon = 0

    def add_messages(items: Any) -> None:
        nonlocal anon
        for m in items if isinstance(items, list) else []:
            if not isinstance(m, dict):
                continue
            mid = m.get("id")
            if not isinstance(mid, str):
                anon += 1
                mid = f"\0anon-{anon}"
            msgs[mid] = m

    def process(rec: Any) -> None:
        if not isinstance(rec, dict):
            return
        if isinstance(rec.get("$rewindTo"), str):
            ids = list(msgs)
            if rec["$rewindTo"] in msgs:
                for mid in ids[ids.index(rec["$rewindTo"]) :]:
                    del msgs[mid]
            else:
                msgs.clear()
        elif isinstance(rec.get("$patch"), dict):
            patch = rec["$patch"]
            _apply_patch(msgs, patch)
            for up in patch.get("updates") if isinstance(patch.get("updates"), list) else []:
                _apply_patch(msgs, up)
            for rid in patch.get("removeIds") if isinstance(patch.get("removeIds"), list) else []:
                if isinstance(rid, str):
                    msgs.pop(rid, None)
            if isinstance(patch.get("orderIds"), list):
                ordered = [i for i in dict.fromkeys(patch["orderIds"]) if isinstance(i, str) and i in msgs]
                tail = {i: msgs[i] for i in ordered}
                head = {i: m for i, m in msgs.items() if i not in tail}
                msgs.clear()
                msgs.update(head)
                msgs.update(tail)
        elif isinstance(rec.get("id"), str):
            msgs[rec["id"]] = rec
        elif isinstance(rec.get("$set"), dict):
            upd = rec["$set"]
            if isinstance(upd.get("messages"), list):
                msgs.clear()
                add_messages(upd["messages"])
            meta.update({k: v for k, v in upd.items() if k != "messages"})
        elif isinstance(rec.get("sessionId"), str):
            meta.update({k: v for k, v in rec.items() if k != "messages"})
            add_messages(rec.get("messages"))

    whole: Any = None
    if text.lstrip().startswith(("{", "[")):
        try:
            whole = json.loads(text)
        except ValueError:
            whole = None
    if isinstance(whole, list):  # a bare message array
        add_messages(whole)
    elif isinstance(whole, dict):  # legacy single JSON document, or a one-line log
        process(whole)
    else:
        for line in text.split("\n"):  # not splitlines(): U+2028 etc. are legal inside JSON strings
            line = line.strip()
            if not line:
                continue
            try:
                process(json.loads(line))
            except ValueError:
                continue
    if not meta and not msgs:
        return None
    return {**meta, "messages": list(msgs.values())}


def _parts(content: Any) -> list:
    if content is None:
        return []
    return content if isinstance(content, list) else [content]


def _part_text(part: Any) -> str | None:
    """Readable text for one non-tool content part."""
    if isinstance(part, str):
        return part
    if not isinstance(part, dict):
        return None
    if isinstance(part.get("text"), str):
        return part["text"]
    blob = part.get("inlineData") or part.get("fileData")
    if isinstance(blob, dict):
        return f"[{blob.get('mimeType') or 'file'}]"
    return None


def _join(texts: Iterable[str | None]) -> str | None:
    out = "".join(t for t in texts if t)
    return out if out.strip() else None


def _response_output(part: Any) -> tuple[str | None, bool]:
    """(output text, is_error) for one part of a tool result."""
    fr = part.get("functionResponse") if isinstance(part, dict) else None
    if not isinstance(fr, dict):
        return _part_text(part), False
    resp = fr.get("response")
    if isinstance(resp, dict):
        if isinstance(resp.get("output"), str):
            return resp["output"], False
        if resp.get("error") is not None:
            return dumps(resp["error"]), True
    return dumps(resp), False


def _tool_output(result: Any) -> tuple[str | None, bool]:
    outs, err = [], False
    for part in _parts(result):
        text, is_err = _response_output(part)
        err = err or is_err
        if text:
            outs.append(text)
    return ("\n".join(outs) or None), err


def _thought_text(th: Any) -> str | None:
    if not isinstance(th, dict):
        return str(th) if th else None
    subject, desc = (th.get("subject") or "").strip(), (th.get("description") or "").strip()
    return (f"**{subject}** {desc}".strip() if subject else desc) or None


def _slim(record: dict, drop: tuple[str, ...]) -> str | None:
    return dumps({k: v for k, v in record.items() if k not in drop})


class GeminiCli(Adapter):
    name = "gemini-cli"
    display_name = "Gemini CLI"

    def discover(self):
        # One source per session. The same session can exist as .json and .jsonl, and in both the
        # old hash directory and the new slug directory; keep the most recently written copy.
        best: dict[tuple[str, str], tuple[tuple, Path]] = {}
        for runtime in gemini_dirs():
            tmp = runtime / "tmp"
            if not tmp.is_dir():
                continue
            files: list[Path] = []
            for pattern in ("*/chats/*.json", "*/chats/*.jsonl", "*/chats/*/*.json", "*/chats/*/*.jsonl"):
                files += tmp.glob(pattern)
            for p in files:
                try:
                    st = p.stat()
                except OSError:
                    continue
                sub = p.parent.name if p.parent.name != "chats" else ""
                project = p.parent.parent if sub else p.parent
                project = project.parent
                rank = (
                    st.st_mtime_ns,
                    p.suffix == ".jsonl",
                    (project / _PROJECT_ROOT_FILE).exists(),
                    str(p),
                )
                key = (sub, p.stem)
                if key not in best or rank > best[key][0]:
                    best[key] = (rank, p)
        for _, p in sorted(best.values(), key=lambda x: str(x[1])):
            yield Source(key=f"{self.name}:{p}", path=p, fingerprint=file_fingerprint(p))

    def parse(self, path: Path) -> list[Parsed]:
        try:
            data = _load_session(path)
        except OSError:
            return []
        if not data:
            return []
        _, _, parent_sid = _locate(path)
        is_subagent = data.get("kind") == "subagent" or parent_sid is not None
        cwd, cwd_source = _resolve_cwd(path, data)
        extra = {
            "project_hash": data.get("projectHash"),
            "kind": data.get("kind"),
            "directories": data.get("directories"),
            "cwd_source": cwd_source,
        }
        meta = {
            "agent": self.name,
            "source_path": str(path),
            "session_id": data.get("sessionId") or path.stem,
            "started_at": S.parse_ts(data.get("startTime")),
            "title": data.get("summary") if isinstance(data.get("summary"), str) else None,
            "cwd": cwd,
            "parent_session_id": parent_sid if is_subagent else None,
            "extra": dumps({k: v for k, v in extra.items() if v is not None}),
        }
        human = "subagent" if is_subagent else "human"
        steps: list[dict] = []
        results_seen: set[str] = set()
        calls_seen: dict[str, str | None] = {}

        for m in data.get("messages") or []:
            if not isinstance(m, dict):
                continue
            ts = S.parse_ts(m.get("timestamp"))
            mtype = m.get("type") or m.get("role")
            mid = m.get("id") if isinstance(m.get("id"), str) else None
            parts = _parts(m.get("content"))
            raw: str | None = _slim(m, ("toolCalls",))

            def emit(**kw: Any) -> None:
                nonlocal raw
                kw.setdefault("timestamp", ts)
                steps.append(S.new_step(raw=raw, **kw))
                raw = None  # the source record is attached once, to the first step it produces

            if mtype == "user":
                # Tool responses are recorded as synthetic user messages; they are not prompts.
                for part in parts:
                    fr = part.get("functionResponse") if isinstance(part, dict) else None
                    if not isinstance(fr, dict):
                        continue
                    cid = fr.get("id") if isinstance(fr.get("id"), str) else None
                    if cid and cid in results_seen:
                        continue
                    if cid:
                        results_seen.add(cid)
                    out, err = _response_output(part)
                    emit(role="tool", kind=S.TOOL_RESULT, tool_name=fr.get("name") or calls_seen.get(cid or ""), tool_call_id=cid, tool_output=out, is_error=err, parent_id=mid)
                text = _join(_part_text(p) for p in parts if not (isinstance(p, dict) and "functionResponse" in p))
                if not text:
                    continue
                stripped = text.strip()
                if stripped.startswith(_CONTEXT_PREFIXES):
                    emit(role="system", kind=S.SYSTEM, text=text, step_id=mid)
                elif _COMMAND.match(stripped):
                    emit(role="user", kind=S.USER_COMMAND, text=text, step_id=mid, prompt_source=human)
                else:
                    emit(role="user", kind=S.USER_MESSAGE, text=text, step_id=mid, prompt_source=human)
                continue

            if mtype in ("gemini", "model", "assistant"):
                model = m.get("model") if isinstance(m.get("model"), str) else None
                tok = m.get("tokens") if isinstance(m.get("tokens"), dict) else {}
                usage = dict(
                    input_tokens=tok.get("input"),
                    output_tokens=tok.get("output"),
                    cache_read_tokens=tok.get("cached"),
                    reasoning_tokens=tok.get("thoughts"),
                )

                def emit_model(**kw: Any) -> None:
                    nonlocal usage
                    emit(role="assistant", model=model, **usage, **kw)
                    usage = {}  # token counts are per message: attach them to its first step only

                thoughts = [t for t in m.get("thoughts") or [] if t]
                for th in thoughts:
                    if txt := _thought_text(th):
                        tts = S.parse_ts(th.get("timestamp")) if isinstance(th, dict) else None
                        emit_model(kind=S.REASONING, text=txt, timestamp=tts or ts, parent_id=mid)
                if not thoughts:  # newer sessions may keep thoughts inline in the content parts
                    if txt := _join(p.get("text") for p in parts if isinstance(p, dict) and p.get("thought")):
                        emit_model(kind=S.REASONING, text=txt, parent_id=mid)
                text = _join(
                    _part_text(p)
                    for p in parts
                    if not (isinstance(p, dict) and (p.get("thought") or "functionCall" in p or "functionResponse" in p))
                )
                if text:
                    emit_model(kind=S.ASSISTANT_MESSAGE, text=text, step_id=mid)

                tool_calls = [tc for tc in m.get("toolCalls") or [] if isinstance(tc, dict)]
                recorded = {tc.get("id") for tc in tool_calls}
                for part in parts:  # calls present only in the content parts
                    fc = part.get("functionCall") if isinstance(part, dict) else None
                    if isinstance(fc, dict) and fc.get("id") not in recorded:
                        tool_calls.append({"id": fc.get("id"), "name": fc.get("name"), "args": fc.get("args")})
                for tc in tool_calls:
                    cid = tc.get("id") if isinstance(tc.get("id"), str) else None
                    name = tc.get("name")
                    tts = S.parse_ts(tc.get("timestamp")) or ts
                    if cid:
                        calls_seen[cid] = name
                    raw = _slim(tc, ("result", "resultDisplay")) if "status" in tc else raw
                    emit_model(kind=S.TOOL_CALL, tool_name=name, tool_call_id=cid, tool_input=dumps(tc.get("args")), timestamp=tts, parent_id=mid)
                    status = tc.get("status")
                    if tc.get("result") is None and status not in _DONE_STATUSES:
                        continue  # still running, or interrupted before a result was recorded
                    out, err = _tool_output(tc.get("result"))
                    if out is None:
                        out = dumps(tc.get("resultDisplay"))
                    if cid:
                        results_seen.add(cid)
                    emit(role="tool", kind=S.TOOL_RESULT, tool_name=name, tool_call_id=cid, tool_output=out, is_error=err or status in ("error", "cancelled"), timestamp=tts, parent_id=mid)
                continue

            text = _join(_part_text(p) for p in parts)
            if not text:
                continue
            if mtype in ("info", "warning", "error"):
                emit(role="system", kind=S.SYSTEM, text=text, step_id=mid, is_error=mtype == "error")
            else:
                emit(role=str(mtype or "other"), kind=S.OTHER, text=text, step_id=mid)

        return [Parsed(meta=meta, steps=steps)] if steps else []
