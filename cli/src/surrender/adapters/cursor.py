"""Cursor IDE composer/agent chat adapter.

Conversations live in ``User/globalStorage/state.vscdb`` (table ``cursorDiskKV``):

* ``composerData:<composerId>``        one JSON document per conversation
* ``bubbleId:<composerId>:<bubbleId>`` one JSON document per message ("bubble");
  older conversations keep their bubbles inline in ``composerData.conversation``

A conversation does not store its working directory. It is recovered from, in
order: the conversation's ``workspaceIdentifier``; its row in the
``composerHeaders`` table; ``workspaceUris`` on its bubbles; the workspace whose
own ``workspaceStorage/<id>/state.vscdb`` lists the conversation; and, last,
the terminal cwd or file paths it touched.
"""

from __future__ import annotations

import json
import os
import platform
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from .. import schema as S
from .base import Adapter, Parsed, Source, dumps

_PREFIX_LO, _PREFIX_HI = "composerData:", "composerData;"
_WIN_DRIVE = re.compile(r"^/[A-Za-z]:")
_COMMENT_LINE = re.compile(r"^\s*//.*$", re.M)
_TRAILING_COMMA = re.compile(r",(\s*[}\]])")


def cursor_user_dir() -> Path:
    if env := os.environ.get("CURSOR_USER_DIR"):
        return Path(env).expanduser()
    system = platform.system()
    if system == "Darwin":
        return Path("~/Library/Application Support/Cursor/User").expanduser()
    if system == "Windows":
        return Path(os.environ.get("APPDATA", "~")).expanduser() / "Cursor" / "User"
    return Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser() / "Cursor" / "User"


def cursor_db() -> Path:
    return cursor_user_dir() / "globalStorage" / "state.vscdb"


def connect_ro(db: Path) -> sqlite3.Connection:
    """Open another tool's SQLite database read-only. The caller must close it.

    ``mode=ro`` means SQLite can never create, write or take a write lock on the
    file. If that fails (for example a WAL database in a directory we cannot
    write the ``-shm`` file to), fall back to ``immutable=1``, which touches
    nothing at all.
    """
    uri = Path(db).absolute().as_uri()
    con = sqlite3.connect(f"{uri}?mode=ro", uri=True, timeout=10)
    try:
        con.execute("select 1 from sqlite_master limit 1").fetchall()
        return con
    except sqlite3.Error:
        con.close()
    return sqlite3.connect(f"{uri}?mode=ro&immutable=1", uri=True)


def uri_to_path(uri: Any) -> str | None:
    """Local path for a VS Code URI: a ``file://`` string (percent-encoded) or a URI object."""
    if isinstance(uri, dict):
        if uri.get("scheme") not in (None, "file"):
            return None
        path = uri.get("fsPath") or uri.get("path")
        return path if isinstance(path, str) and path else None
    if not isinstance(uri, str) or not uri:
        return None
    if uri.startswith("file:"):
        parts = urlsplit(uri)
        path = unquote(parts.path)
        if parts.netloc and parts.netloc != "localhost":
            return f"//{parts.netloc}{path}"
        if _WIN_DRIVE.match(path):
            path = path[1:]
        return path or None
    if "://" in uri:
        return None  # remote workspace (ssh, wsl, dev container): not a local path
    return uri


def _loads(value: Any) -> Any:
    if value is None:
        return None
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return None


def _workspace_file_folders(path: str) -> list[str]:
    """Folders of a multi-root ``.code-workspace`` file, resolved against its directory."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    d = _loads(text)
    if d is None:  # workspace files may carry comments and trailing commas
        d = _loads(_TRAILING_COMMA.sub(r"\1", _COMMENT_LINE.sub("", text)))
    out = []
    for f in (d.get("folders") if isinstance(d, dict) else None) or []:
        if not isinstance(f, dict):
            continue
        p = uri_to_path(f.get("uri")) or f.get("path")
        if isinstance(p, str) and p:
            out.append(os.path.normpath(os.path.join(os.path.dirname(path), p)))
    return out


class _Workspaces:
    """Which folder(s) each Cursor workspace is, and which conversations each workspace lists."""

    def __init__(self, user_dir: Path):
        self.folders: dict[str, list[str]] = {}
        self.of_composer: dict[str, list[str]] = {}
        root = user_dir / "workspaceStorage"
        if not root.is_dir():
            return
        for wd in sorted(root.iterdir()):
            d = None
            try:
                d = _loads((wd / "workspace.json").read_text(encoding="utf-8", errors="replace"))
            except OSError:
                pass
            if isinstance(d, dict):
                folder = uri_to_path(d.get("folder"))
                if folder:
                    self.folders[wd.name] = [folder]
                elif ws_file := uri_to_path(d.get("workspace")):
                    self.folders[wd.name] = _workspace_file_folders(ws_file)
            db = wd / "state.vscdb"
            if not db.is_file():
                continue
            try:
                con = connect_ro(db)
            except sqlite3.Error:
                continue
            try:
                row = con.execute("select value from ItemTable where key = 'composer.composerData'").fetchone()
            except sqlite3.Error:
                row = None
            finally:
                con.close()
            data = _loads(row[0]) if row else None
            if not isinstance(data, dict):
                continue
            ids = [c.get("composerId") for c in data.get("allComposers") or [] if isinstance(c, dict)]
            ids += list(data.get("selectedComposerIds") or []) + list(data.get("lastFocusedComposerIds") or [])
            for cid in ids:
                if isinstance(cid, str) and wd.name not in self.of_composer.setdefault(cid, []):
                    self.of_composer[cid].append(wd.name)

    def all_folders(self) -> list[str]:
        return [f for fs in self.folders.values() for f in fs]


_workspaces_cache: dict[str, tuple[tuple, _Workspaces]] = {}


def _workspaces(user_dir: Path) -> _Workspaces:
    root = user_dir / "workspaceStorage"
    sig: list = []
    try:
        for wd in root.iterdir():
            for name in ("workspace.json", "state.vscdb"):
                try:
                    st = (wd / name).stat()
                    sig.append((wd.name, name, st.st_mtime_ns, st.st_size))
                except OSError:
                    pass
    except OSError:
        pass
    key = tuple(sorted(sig))
    cached = _workspaces_cache.get(str(user_dir))
    if cached and cached[0] == key:
        return cached[1]
    ws = _Workspaces(user_dir)
    _workspaces_cache[str(user_dir)] = (key, ws)
    return ws


def _ts(v):
    return S.parse_ts(v) if v not in (None, "", 0) else None


def _bubble_ts(b: dict):
    ts = _ts(b.get("createdAt"))
    if ts:
        return ts
    timing = b.get("timingInfo") if isinstance(b.get("timingInfo"), dict) else {}
    for key in ("clientRpcSendTime", "clientStartTime", "clientEndTime"):
        v = timing.get(key)
        if isinstance(v, (int, float)) and v > 1e11:  # epoch ms; smaller values are relative timers
            return S.parse_ts(v)
    return None


def _session_files(comp: dict, bubbles: list[dict]) -> list[str]:
    """Absolute paths of files the conversation edited or attached."""
    uris: list[Any] = []
    for key in ("codeBlockData", "originalFileStates"):
        if isinstance(comp.get(key), dict):
            uris += list(comp[key])
    uris += [u for u in comp.get("allAttachedFileCodeChunksUris") or []]
    uris += [f.get("uri") for f in comp.get("newlyCreatedFiles") or [] if isinstance(f, dict)]
    for holder in [comp, *bubbles]:
        ctx = holder.get("context") if isinstance(holder.get("context"), dict) else {}
        for sel in (ctx.get("fileSelections") or []) + (ctx.get("folderSelections") or []):
            if isinstance(sel, dict):
                uris.append(sel.get("uri"))
    for b in bubbles:
        uris += [f for f in b.get("relevantFiles") or []]
        uris += [u for u in b.get("attachedFileCodeChunksUris") or []]
        uris += [cb.get("uri") for cb in b.get("codeBlocks") or [] if isinstance(cb, dict)]
    paths = (uri_to_path(u) for u in uris)
    return [p for p in paths if p and (os.path.isabs(p) or _WIN_DRIVE.match("/" + p))]


def _containing(folders: list[str], path: str) -> str | None:
    hits = [f for f in folders if path == f or path.startswith(f.rstrip("/\\") + "/") or path.startswith(f.rstrip("/\\") + "\\")]
    return max(hits, key=len) if hits else None


def _pick_folder(folders: list[str], files: list[str], *, default_first: bool) -> str | None:
    """The folder holding most of the conversation's files."""
    folders = [f for f in folders if f]
    if not folders:
        return None
    if len(folders) == 1 and default_first:
        return folders[0]
    votes = Counter(hit for p in files if (hit := _containing(folders, p)))
    if votes:
        return votes.most_common(1)[0][0]
    return folders[0] if default_first else None


def _resolve_cwd(cid: str, comp: dict, bubbles: list[dict], header: tuple | None, ws: _Workspaces) -> tuple[str | None, str | None]:
    """(cwd, where it came from)."""
    ident = comp.get("workspaceIdentifier") if isinstance(comp.get("workspaceIdentifier"), dict) else {}
    if p := uri_to_path(ident.get("uri")):
        return p, "composer"
    files: list[str] | None = None

    def session_files() -> list[str]:
        nonlocal files
        if files is None:
            files = _session_files(comp, bubbles)
        return files

    if header:
        ws_id, value = header
        hident = value.get("workspaceIdentifier") if isinstance(value.get("workspaceIdentifier"), dict) else {}
        if p := uri_to_path(hident.get("uri")):
            return p, "composer_headers"
        folders = ws.folders.get(ws_id or hident.get("id") or "", [])
        if p := _pick_folder(folders, session_files() if len(folders) > 1 else [], default_first=True):
            return p, "composer_headers"
    for b in bubbles:
        for u in b.get("workspaceUris") or []:
            if p := uri_to_path(u):
                return p, "bubble_workspace_uri"
    candidates = [ws.folders.get(w, []) for w in ws.of_composer.get(cid, [])]
    candidates = [c for c in candidates if c]
    if candidates:
        folders = candidates[0] if len(candidates) == 1 else [f for c in candidates for f in c]
        if p := _pick_folder(folders, session_files() if len(folders) > 1 else [], default_first=True):
            return p, "workspace_storage"
    worktree = comp.get("gitWorktree") if isinstance(comp.get("gitWorktree"), dict) else {}
    if isinstance(worktree.get("worktreePath"), str) and worktree["worktreePath"]:
        return worktree["worktreePath"], "git_worktree"
    for b in bubbles:
        if isinstance(b.get("lastTerminalCwd"), str) and b["lastTerminalCwd"]:
            return b["lastTerminalCwd"], "terminal_cwd"
    if p := _pick_folder(ws.all_folders(), session_files(), default_first=False):
        return p, "file_paths"
    return None, None


class Cursor(Adapter):
    name = "cursor"
    display_name = "Cursor"

    def discover(self):
        db = cursor_db()
        if not db.exists():
            return
        try:
            con = connect_ro(db)
        except sqlite3.Error:
            return
        try:
            rows = list(
                con.execute(
                    "select key, length(value), json_extract(value, '$.lastUpdatedAt') from cursorDiskKV "
                    "where key >= ? and key < ? and json_valid(value)",
                    (_PREFIX_LO, _PREFIX_HI),
                )
            )
        except sqlite3.Error:
            return
        finally:
            con.close()
        for key, size, updated in rows:
            cid = key[len(_PREFIX_LO) :]
            yield Source(key=f"{self.name}:{cid}", path=Path(f"{db}#{cid}"), fingerprint=f"{size}:{updated}")

    def parse(self, path: Path) -> list[Parsed]:
        db, _, cid = str(path).rpartition("#")
        if not db or not cid:
            return []
        header: tuple | None = None
        con = connect_ro(Path(db))
        try:
            row = con.execute("select value from cursorDiskKV where key = ?", (_PREFIX_LO + cid,)).fetchone()
            comp = _loads(row[0]) if row else None
            if not isinstance(comp, dict):
                return []
            headers = [h for h in comp.get("fullConversationHeadersOnly") or [] if isinstance(h, dict)]
            if headers:
                lo = f"bubbleId:{cid}:"
                stored = {
                    k[len(lo) :]: _loads(v)
                    for k, v in con.execute("select key, value from cursorDiskKV where key >= ? and key < ?", (lo, lo[:-1] + ";"))
                }
                inline = comp.get("conversationMap") if isinstance(comp.get("conversationMap"), dict) else {}
                bubbles = [stored.get(h.get("bubbleId")) or inline.get(h.get("bubbleId")) for h in headers]
            else:
                bubbles = comp.get("conversation") or []
            bubbles = [b for b in bubbles if isinstance(b, dict)]
            try:
                hr = con.execute("select workspaceId, value from composerHeaders where composerId = ?", (cid,)).fetchone()
                if hr:
                    value = _loads(hr[1])
                    header = (hr[0], value if isinstance(value, dict) else {})
            except sqlite3.Error:
                pass  # older Cursor versions have no composerHeaders table
        finally:
            con.close()

        sub = comp.get("subagentInfo") if isinstance(comp.get("subagentInfo"), dict) else {}
        if not sub and header and isinstance(header[1].get("subagentInfo"), dict):
            sub = header[1]["subagentInfo"]
        parent = sub.get("parentComposerId")
        cwd, cwd_source = _resolve_cwd(cid, comp, bubbles, header, _workspaces(Path(db).parent.parent))

        default_model = (comp.get("modelConfig") or {}).get("modelName") if isinstance(comp.get("modelConfig"), dict) else None
        if default_model in (None, "", "default") and isinstance(comp.get("usageData"), dict):
            # usageData maps each model used to its usage; take the most used one
            usage = {
                k: (v.get("amount") or 0) if isinstance(v, dict) else 0
                for k, v in comp["usageData"].items()
                if isinstance(k, str) and k != "default"
            }
            default_model = max(usage, key=usage.get) if usage else None
        if default_model == "default":
            default_model = None
        worktree = comp.get("gitWorktree") if isinstance(comp.get("gitWorktree"), dict) else {}
        created = _ts(comp.get("createdAt"))
        extra = {
            "cwd_source": cwd_source,
            "mode": comp.get("unifiedMode") or comp.get("forceMode"),
            "status": comp.get("status"),
            "worktree_path": worktree.get("worktreePath"),
        }
        meta = {
            "agent": self.name,
            "session_id": cid,
            "source_path": str(path),
            "title": comp.get("name"),
            "cwd": cwd,
            "model": default_model,
            "started_at": created,
            "git_branch": comp.get("createdOnBranch") or worktree.get("branchName") or None,
            "parent_session_id": parent or None,
            "extra": json.dumps({k: v for k, v in extra.items() if v not in (None, "")}, ensure_ascii=False, default=str),
        }
        prompt_source = "subagent" if parent else "human"
        steps: list[dict] = []
        last_ts = created
        for b in bubbles:
            ts = _bubble_ts(b) or last_ts
            last_ts = ts
            base = dict(timestamp=ts, step_id=b.get("bubbleId"), raw=dumps(b))
            text = b.get("text") or None
            if b.get("type") == 1:
                if text:
                    steps.append(S.new_step(**base, role="user", kind=S.USER_MESSAGE, text=text, prompt_source=prompt_source))
                continue
            if b.get("type") != 2:
                continue
            model = (b.get("modelInfo") or {}).get("modelName") if isinstance(b.get("modelInfo"), dict) else None
            if model in (None, "", "default"):
                model = default_model
            tok = b.get("tokenCount") if isinstance(b.get("tokenCount"), dict) else {}
            usage = {k: v for k, v in {"input_tokens": tok.get("inputTokens"), "output_tokens": tok.get("outputTokens")}.items() if v}
            thinking = b.get("thinking")
            thinking = thinking.get("text") if isinstance(thinking, dict) else thinking
            if thinking:
                steps.append(S.new_step(**base, role="assistant", kind=S.REASONING, text=thinking, model=model, **usage))
                usage = {}
            if text:
                steps.append(S.new_step(**base, role="assistant", kind=S.ASSISTANT_MESSAGE, text=text, model=model, **usage))
                usage = {}
            t = b.get("toolFormerData")
            if isinstance(t, dict) and (t.get("name") or t.get("toolCallId")):
                cidt = t.get("toolCallId")
                args = t.get("rawArgs") if t.get("rawArgs") not in (None, "") else t.get("params")
                steps.append(S.new_step(**base, role="assistant", kind=S.TOOL_CALL, tool_name=t.get("name"), tool_call_id=cidt, tool_input=args, model=model, **usage))
                usage = {}
                status, decision = t.get("status"), t.get("userDecision")
                result = t.get("result")
                if result is not None or t.get("error") or status in ("completed", "error", "cancelled") or decision == "rejected":
                    out = dumps(result) if result is not None else dumps(t.get("error"))
                    if decision == "rejected":
                        out = "[rejected by user]" + (f"\n{out}" if out else "")
                    elif status == "cancelled" and not out:
                        out = "[cancelled]"
                    steps.append(
                        S.new_step(
                            timestamp=ts,
                            role="tool",
                            kind=S.TOOL_RESULT,
                            tool_name=t.get("name"),
                            tool_call_id=cidt,
                            tool_output=out,
                            is_error=status in ("error", "cancelled") or decision == "rejected" or bool(t.get("error")),
                        )
                    )
            err = b.get("errorDetails")
            if isinstance(err, dict) and (err.get("message") or err.get("error")):
                steps.append(S.new_step(**base, role="system", kind=S.SYSTEM, text=str(err.get("message") or err.get("error")), is_error=True))
            if usage:
                steps.append(S.new_step(**base, role="assistant", kind=S.OTHER, model=model, **usage))
        return [Parsed(meta=meta, steps=steps)] if steps else []
