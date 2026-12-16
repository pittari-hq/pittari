"""Work out which repo a session ran in, from the checkout's remote URL.

This reads git config only: the top-level folder and the remote URL. A task's
commits and history are read by `gitdata`, and only for an upload.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path

_CREDS_RE = re.compile(r"(://)[^/@\s]+@")
_SCP_RE = re.compile(r"^(?:[^@/]+@)?([^:/]+):(?!//)(.+)$")

_cache: dict[str, dict | None] = {}


def strip_credentials(url: str | None) -> str | None:
    """Drop `user:token@` from a remote URL."""
    return _CREDS_RE.sub(r"\1", url) if url else url


def normalize_remote(url: str | None) -> str | None:
    """`git@github.com:Owner/Repo.git` and `https://github.com/owner/repo` both become `github.com/owner/repo`."""
    if not url:
        return None
    u = url.strip()
    if "://" in u:
        scheme, rest = u.split("://", 1)
        if scheme == "file":
            return None
        rest = rest.split("@", 1)[-1]
        host, _, path = rest.partition("/")
        host = host.split(":", 1)[0]
    elif m := _SCP_RE.match(u):
        host, path = m.group(1), m.group(2)
    else:
        return None
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    return f"{host}/{path}".lower() if host and path else None


def _git(cwd: str, *args: str) -> str | None:
    try:
        r = subprocess.run(
            ["git", "-C", cwd, *args],
            capture_output=True,
            text=True,
            timeout=10,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def in_checkout(cwd: str) -> bool:
    """True when a folder or one above it is a git checkout. Looks without running git."""
    here = os.path.abspath(cwd)
    while True:
        if os.path.exists(os.path.join(here, ".git")):
            return True
        above = os.path.dirname(here)
        if above == here:
            return False
        here = above


def fingerprint(normalized_remote: str | None, repo_root: str) -> str:
    """Stable id for a repo: its remote when it has one, else its local folder."""
    key = normalized_remote or f"local:{repo_root}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def identify(cwd: str | None) -> dict | None:
    """Return the repo a working directory belongs to, or None if it is not a git checkout."""
    if not cwd:
        return None
    if cwd in _cache:
        return _cache[cwd]
    ident: dict | None = None
    # Checked first because on a Mac without developer tools, running git opens an install prompt.
    if os.path.isdir(cwd) and in_checkout(cwd):
        root = _git(cwd, "rev-parse", "--show-toplevel")
        if root:
            ident = _cache.get(f"root:{root}")
            if ident is None:
                remotes = (_git(root, "remote") or "").split()
                remote = "origin" if "origin" in remotes else (remotes[0] if remotes else None)
                url = _git(root, "config", "--get", f"remote.{remote}.url") if remote else None
                normalized = normalize_remote(url)
                host = normalized.split("/", 1)[0] if normalized else None
                ident = {
                    "repo_root": root,
                    "git_repo_url": strip_credentials(url) or None,
                    "repo_id": normalized,
                    "repo_fingerprint": fingerprint(normalized, root),
                    "host": host,
                    "on_github": host == "github.com",
                    "display_name": normalized.split("/", 1)[1] if normalized else Path(root).name,
                }
                _cache[f"root:{root}"] = ident
    _cache[cwd] = ident
    return ident


def clear_cache() -> None:
    _cache.clear()
