"""Git provenance, repository fingerprinting, language detection, and work-repo safety checks."""

from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

COMMIT_GRACE_S = 120
_CLOCK_SKEW_S = 2
_IDENTITY_TTL_S = 300

_CREDS_RE = re.compile(r"(://)[^/@\s]+@")
_SCP_RE = re.compile(r"^(?:[^@/]+@)?([^:/]+):(?!//)(.+)$")
_REFLOG_SEL = re.compile(r"@\{(\d+)")

_COMMIT_ACTIONS = (
    "commit",
    "cherry-pick",
    "revert",
    "rebase (pick)",
    "rebase (squash)",
    "rebase (fixup)",
    "rebase (reword)",
    "rebase (continue)",
    "rebase (edit)",
    "rebase -i (pick)",
    "rebase -i (squash)",
    "rebase -i (fixup)",
    "rebase -i (reword)",
    "rebase -i (continue)",
)

_EXT_LANG: dict[str, str] = {
    ".py": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".rs": "Rust",
    ".go": "Go",
    ".cpp": "C++",
    ".cc": "C++",
    ".cxx": "C++",
    ".c": "C",
    ".h": "C/C++",
    ".hpp": "C++",
    ".java": "Java",
    ".kt": "Kotlin",
    ".swift": "Swift",
    ".rb": "Ruby",
    ".cs": "C#",
    ".sol": "Solidity",
    ".cu": "CUDA",
    ".v": "Verilog",
    ".sv": "SystemVerilog",
    ".zig": "Zig",
    ".sql": "SQL",
    ".sh": "Shell",
}

_LOCKFILES = {
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "bun.lock",
    "bun.lockb",
    "poetry.lock",
    "uv.lock",
    "Pipfile.lock",
    "Cargo.lock",
    "go.sum",
    "Gemfile.lock",
    "requirements.txt",
}

_PERSONAL_EMAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "outlook.com",
    "hotmail.com",
    "icloud.com",
    "me.com",
    "proton.me",
    "protonmail.com",
    "fastmail.com",
    "yahoo.com",
    "hey.com",
    "users.noreply.github.com",
}

_CORPORATE_HOST_HINTS = ("ghe.", "enterprise.", "corp.", "internal.", "gitlab.internal")

_identity_cache: dict[str, tuple[float, dict | None]] = {}
_reflog_cache: dict[str, tuple[tuple, list[tuple[float, str, str]]]] = {}


def strip_credentials(url: str | None) -> str | None:
    return _CREDS_RE.sub(r"\1", url) if url else url


def normalize_remote(url: str | None) -> str | None:
    if not url:
        return None
    u = url.strip()
    if "://" in u:
        scheme, rest = u.split("://", 1)
        if scheme == "file":
            return None
        rest = rest.split("@", 1)[-1]
        host, _, path = rest.partition("/")
        if scheme.startswith("ssh") or scheme == "git":
            host = host.split(":", 1)[0]
    elif m := _SCP_RE.match(u):
        host, path = m.group(1), m.group(2)
    else:
        return None
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    return f"{host}/{path}".lower() if host and path else None


def _git(cwd: str, *args: str, timeout: float = 10) -> str | None:
    try:
        r = subprocess.run(
            ["git", "-C", cwd, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


@dataclass
class Change:
    revision: str
    timestamp: dt.datetime
    action: str
    subject: str | None


def _to_dt(sec: float) -> dt.datetime:
    return dt.datetime.fromtimestamp(sec, tz=dt.timezone.utc)


def git_identity(cwd: str) -> dict | None:
    if not cwd or not os.path.isdir(cwd):
        return None
    hit = _identity_cache.get(cwd)
    if hit and time.monotonic() - hit[0] < _IDENTITY_TTL_S:
        return hit[1]
    top = (_git(cwd, "rev-parse", "--show-toplevel") or "").strip()
    ident = None
    if top:
        remotes = (_git(cwd, "remote") or "").split()
        remote = "origin" if "origin" in remotes else (remotes[0] if remotes else None)
        url = (_git(cwd, "config", "--get", f"remote.{remote}.url") or "").strip() if remote else ""
        roots = sorted((_git(cwd, "rev-list", "--max-parents=0", "HEAD") or "").split())
        ident = {
            "vcs": "git",
            "repo_id": normalize_remote(url),
            "repo_fingerprint": roots[0] if roots else None,
            "repo_root": top,
            "git_repo_url": strip_credentials(url) or None,
        }
    _identity_cache[cwd] = (time.monotonic(), ident)
    return ident


def _reflog(cwd: str) -> list[tuple[float, str, str]]:
    logp = (_git(cwd, "rev-parse", "--path-format=absolute", "--git-path", "logs/HEAD") or "").strip()
    try:
        st = os.stat(logp)
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        return []
    hit = _reflog_cache.get(logp)
    if hit and hit[0] == key:
        return hit[1]
    out = _git(cwd, "log", "-g", "--date=unix", "--format=%gd%x09%H%x09%gs", "-n", "50000", "HEAD", timeout=30) or ""
    entries = []
    for line in out.splitlines():
        sel, _, rest = line.partition("\t")
        sha, _, msg = rest.partition("\t")
        m = _REFLOG_SEL.search(sel)
        if m and sha:
            entries.append((float(m.group(1)), sha, msg))
    _reflog_cache[logp] = (key, entries)
    return entries


def _assign(changes: list[Change], started_at, ended_at, turn_starts, rev_at) -> tuple[list[dict], dict]:
    if not started_at:
        return [], {}
    lo = started_at - dt.timedelta(seconds=_CLOCK_SKEW_S)
    hi = (ended_at or started_at) + dt.timedelta(seconds=COMMIT_GRACE_S)
    inside = sorted((c for c in changes if lo <= c.timestamp <= hi), key=lambda c: c.timestamp)
    starts = [(ti, ts) for ti, ts in turn_starts if ts is not None]
    turns: dict[int, dict] = {}
    for i, (ti, ts) in enumerate(starts):
        end = starts[i + 1][1] if i + 1 < len(starts) else hi
        turns[ti] = {"commits": [], "vcs_revision_end": rev_at(end) if rev_at else None, "_lo": ts, "_hi": end}
    out, seen = [], set()
    for c in inside:
        if c.revision in seen:
            continue
        seen.add(c.revision)
        owner = None
        for ti, t in turns.items():
            if t["_lo"] - dt.timedelta(seconds=_CLOCK_SKEW_S) <= c.timestamp < t["_hi"]:
                owner = ti
        if owner is None and starts:
            owner = starts[0][0]
        if owner is not None:
            turns[owner]["commits"].append(c.revision)
        out.append(
            {
                "revision": c.revision,
                "timestamp": c.timestamp,
                "action": c.action,
                "subject": c.subject,
                "turn_index": owner,
            }
        )
    for t in turns.values():
        t.pop("_lo", None)
        t.pop("_hi", None)
    return out, turns


def provenance(
    cwd: str | None,
    started_at: dt.datetime | None,
    ended_at: dt.datetime | None,
    turn_starts: list[tuple[int, dt.datetime | None]],
) -> dict | None:
    ident = git_identity(cwd) if cwd else None
    if not ident:
        return None
    entries = _reflog(cwd)  # type: ignore[arg-type]

    def rev_at(when: dt.datetime | None) -> str | None:
        if when is None:
            return None
        t = when.timestamp()
        return next((sha for ts, sha, _ in entries if ts <= t), None)

    changes = []
    for ts, sha, msg in entries:
        action, _, subject = msg.partition(": ")
        is_merge = action.startswith("merge ") and "Merge made" in subject
        if action.startswith(_COMMIT_ACTIONS) or is_merge:
            changes.append(Change(sha, _to_dt(ts), "merge" if is_merge else action, subject or None))
    commits, turns = _assign(changes, started_at, ended_at, turn_starts, rev_at)
    end = (ended_at + dt.timedelta(seconds=COMMIT_GRACE_S)) if ended_at else None
    head = (_git(cwd, "rev-parse", "HEAD") or "").strip() or None  # type: ignore[arg-type]
    session = {
        **ident,
        "vcs_revision_start": rev_at(started_at) or head,
        "vcs_revision_end": rev_at(end) or head,
        "session_commits": commits,
    }
    return {"session": session, "turns": turns}


def inspect_repo(repo_root: str) -> dict:
    """Compute language breakdown, commit count, env flags, and work-repo ownership warnings."""
    root = Path(repo_root)
    files_raw = _git(repo_root, "ls-files", timeout=15) or ""
    tracked = [f for f in files_raw.splitlines() if f.strip()]
    lang_counts: Counter[str] = Counter()
    has_dockerfile = False
    has_lockfile = False
    for rel in tracked:
        name = os.path.basename(rel)
        if name.lower().startswith("dockerfile") or rel.endswith("devcontainer.json"):
            has_dockerfile = True
        if name in _LOCKFILES:
            has_lockfile = True
        ext = os.path.splitext(name)[1].lower()
        if ext in _EXT_LANG:
            lang_counts[_EXT_LANG[ext]] += 1
    primary_lang = lang_counts.most_common(1)[0][0] if lang_counts else "Unknown"

    commit_count_str = (_git(repo_root, "rev-list", "--count", "HEAD") or "0").strip()
    total_commits = int(commit_count_str) if commit_count_str.isdigit() else 0

    ident = git_identity(repo_root) or {}
    remote = ident.get("repo_id") or ""
    email = (_git(repo_root, "config", "--get", "user.email") or "").strip().lower()

    work_warning = False
    reasons: list[str] = []
    if any(h in remote for h in _CORPORATE_HOST_HINTS):
        work_warning = True
        reasons.append("Enterprise/corporate git host detected")
    if email and "@" in email:
        domain = email.split("@", 1)[1]
        if domain not in _PERSONAL_EMAIL_DOMAINS and not domain.endswith(".edu"):
            work_warning = True
            reasons.append(f"Non-personal git author domain (@{domain})")
    # Check if multiple distinct authors exist (possible team/company repo)
    authors_raw = _git(repo_root, "shortlog", "-sne", "HEAD", timeout=10) or ""
    author_lines = [ln for ln in authors_raw.splitlines() if ln.strip()]
    if len(author_lines) >= 5 and remote and not remote.startswith("github.com/"):
        work_warning = True
        reasons.append(f"Multi-author repository ({len(author_lines)} contributors)")

    return {
        "display_name": remote.split("/", 1)[1] if "/" in remote else root.name,
        "normalized_remote": remote or None,
        "primary_language": primary_lang,
        "languages": dict(lang_counts.most_common(8)),
        "total_commits": total_commits,
        "has_dockerfile": has_dockerfile,
        "has_lockfile": has_lockfile,
        "work_repo_warning": work_warning,
        "work_repo_reason": "; ".join(reasons) if reasons else None,
        "tracked_file_count": len(tracked),
    }


def snapshot_working_tree(cwd: str | None, max_diff_chars: int = 250_000) -> dict | None:
    if not cwd or _git(cwd, "rev-parse", "--is-inside-work-tree") is None:
        return None
    head = (_git(cwd, "rev-parse", "HEAD") or "").strip() or None
    status = _git(cwd, "status", "--porcelain") or ""
    stat = _git(cwd, "diff", "HEAD", "--stat") or ""
    diff = _git(cwd, "diff", "HEAD", timeout=15) or ""
    if max_diff_chars and len(diff) > max_diff_chars:
        diff = diff[:max_diff_chars] + f"\n... [truncated {len(diff) - max_diff_chars} chars]"
    return {
        "head": head,
        "dirty_files": len([line for line in status.splitlines() if line.strip()]),
        "diff_stat": stat or None,
        "diff": diff or None,
    }
