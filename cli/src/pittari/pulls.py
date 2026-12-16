"""The pull requests a task's commits are in, read with the person's own `gh` sign-in.

Nothing goes through Pittari to get them: `gh` asks GitHub directly, with the access the
person already has, and only for the pull requests that contain the task's commits.
Without `gh`, or signed out of it, a task goes without them.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any

from . import scrub

# Each commit is one request, so only the newest are looked up.
MAX_COMMIT_LOOKUPS = 30
MAX_PULLS = 20
_TIMEOUT = 30


def available() -> bool:
    """True when `gh` is installed and signed in to github.com."""
    if not shutil.which("gh"):
        return False
    try:
        r = subprocess.run(
            ["gh", "auth", "status", "--hostname", "github.com"],
            capture_output=True,
            timeout=15,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def _values(text: str) -> list[Any]:
    """Every JSON value in `text`. `gh api --paginate` prints one array per page, back to back."""
    decoder, at, out = json.JSONDecoder(), 0, []
    text = text.strip()
    while at < len(text):
        value, at = decoder.raw_decode(text, at)
        out.append(value)
        while at < len(text) and text[at].isspace():
            at += 1
    return out


def _api(path: str, pages: bool = False) -> Any:
    argv = ["gh", "api", "-H", "Accept: application/vnd.github+json", path]
    if pages:
        argv.insert(2, "--paginate")
    try:
        r = subprocess.run(argv, capture_output=True, timeout=_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    try:
        values = _values(r.stdout.decode("utf-8", "replace"))
    except ValueError:
        return None
    if not pages:
        return values[0] if values else None
    return [item for page in values if isinstance(page, list) for item in page]


def _who(user: Any) -> str | None:
    return user.get("login") if isinstance(user, dict) else None


def _pull(repo: str, number: int) -> dict | None:
    p = _api(f"repos/{repo}/pulls/{number}")
    if not isinstance(p, dict):
        return None
    comments = _api(f"repos/{repo}/issues/{number}/comments", pages=True) or []
    reviews = _api(f"repos/{repo}/pulls/{number}/reviews", pages=True) or []
    inline = _api(f"repos/{repo}/pulls/{number}/comments", pages=True) or []
    commits = _api(f"repos/{repo}/pulls/{number}/commits", pages=True) or []
    return {
        "number": number,
        "title": p.get("title"),
        "body": p.get("body"),
        "state": p.get("state"),
        "merged": bool(p.get("merged_at")),
        "author": _who(p.get("user")),
        "createdAt": p.get("created_at"),
        "closedAt": p.get("closed_at"),
        "mergedAt": p.get("merged_at"),
        "base": {"ref": (p.get("base") or {}).get("ref"), "sha": (p.get("base") or {}).get("sha")},
        "head": {"ref": (p.get("head") or {}).get("ref"), "sha": (p.get("head") or {}).get("sha")},
        "mergeCommit": p.get("merge_commit_sha"),
        "commits": [c.get("sha") for c in commits if isinstance(c, dict)],
        "comments": [
            {"author": _who(c.get("user")), "body": c.get("body"), "createdAt": c.get("created_at")}
            for c in comments
            if isinstance(c, dict)
        ],
        "reviews": [
            {"author": _who(r.get("user")), "state": r.get("state"), "body": r.get("body"), "submittedAt": r.get("submitted_at"), "commit": r.get("commit_id")}
            for r in reviews
            if isinstance(r, dict)
        ],
        "reviewComments": [
            {
                "id": c.get("id"),
                "inReplyTo": c.get("in_reply_to_id"),
                "author": _who(c.get("user")),
                "body": c.get("body"),
                "path": c.get("path"),
                "line": c.get("line") or c.get("original_line"),
                "side": c.get("side"),
                "diffHunk": c.get("diff_hunk"),
                "commit": c.get("commit_id"),
                "createdAt": c.get("created_at"),
            }
            for c in inline
            if isinstance(c, dict)
        ],
    }


def for_commits(repo: str, commits: list[str], found: dict[str, int] | None = None) -> list[dict]:
    """The pull requests in `repo` ("owner/name") that hold any of `commits`, with secrets removed."""
    numbers: list[int] = []
    for sha in commits[-MAX_COMMIT_LOOKUPS:]:
        for p in _api(f"repos/{repo}/commits/{sha}/pulls", pages=True) or []:
            n = p.get("number") if isinstance(p, dict) else None
            if isinstance(n, int) and n not in numbers:
                numbers.append(n)
    out = []
    for n in numbers[:MAX_PULLS]:
        pull = _pull(repo, n)
        if pull:
            out.append(scrub.clean(pull, found if found is not None else {}))
    return out
