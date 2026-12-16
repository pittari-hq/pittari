"""What `pittari upload` sends for each task definition: its sessions, its code and its pull requests.

A task definition names one session. The upload holds that session and the subagent
sessions it started, the history of the repo it ran in up to the task's last commit,
the commit it started from, what was left uncommitted, and the pull requests its
commits are in. That is what's needed to set the task up again and check it.
Secrets are taken out of all of it before anything is packed.

Bundle paths, next to the session tables:

    task-definitions/<task id>.json     the definition, as saved
    code/<repo fingerprint>/history.bundle   git bundle with refs/tasks/<task id> per task
    code/<repo fingerprint>/changes.patch    uncommitted changes, when the checkout is still on the task's commit
    pulls/<task id>.json                pull requests holding the task's commits
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import cards, gitdata, pulls

SESSION_FIELDS = ("agent", "session_id", "started_at", "ended_at", "repo_root", "repo_id", "repo_fingerprint")


@dataclass
class Task:
    card: dict
    session: dict | None = None  # the fields in SESSION_FIELDS, once the session is found
    matches: bool = False  # the session still holds what the definition was made from
    subagents: int = 0
    code: gitdata.TaskCode | None = None  # `base` and `end` are the ids in the bundle
    # The same two commits as the checkout names them, when taking a secret out changed their ids.
    source_base: str | None = None
    source_end: str | None = None
    pulls: list[dict] | None = None  # None when they weren't looked up

    @property
    def id(self) -> str:
        return self.card["id"]


@dataclass
class Repo:
    fingerprint: str
    root: str
    remote: str | None
    tasks: list[Task]
    history: Path | None = None
    changes: Path | None = None
    changed_files: int = 0
    removed: int = 0  # secrets taken out of the history
    secret_paths: list[str] = field(default_factory=list)  # the files they were in
    left_out: str = ""  # gitdata.HAS_SECRETS or gitdata.TOO_LARGE when the history doesn't go

    @property
    def name(self) -> str:
        return self.remote.split("/", 1)[1] if self.remote and "/" in self.remote else Path(self.root).name


@dataclass
class Prepared:
    tasks: list[Task]
    repos: list[Repo]
    pulls_checked: bool
    secrets_removed: int = 0  # from pull requests and uncommitted changes


class TaskSink:
    """A collector sink that passes on only the sessions of the given task definitions."""

    def __init__(self, definitions: list[dict], inner, sessions: dict[str, tuple[str, str]] | None = None) -> None:
        self.tasks = {d["id"]: Task(d) for d in definitions}
        self.inner = inner
        self.keys: set[tuple[str, str]] = set()
        # The session each definition was made from, as the quote saved it.
        self.named = {key: self.tasks[i] for i, key in (sessions or {}).items() if i in self.tasks}
        self.parents: dict[tuple[str, str], Task] = dict(self.named)
        # Every session passed on, and the task it goes with.
        self.owner: dict[tuple[str, str], Task] = {}

    def write(self, session: dict, turns: list[dict], steps: list[dict], runs: list[dict]) -> None:
        agent, sid = session["agent"], str(session["session_id"])
        parent = session.get("parent_session_id")
        if parent:
            task = self.parents.get((agent, str(parent)))
            if task is None:
                return
            task.subagents += 1
        else:
            task = self.named.get((agent, sid)) or self._by_opening(agent, sid, steps)
            if task is None:
                return
            matches = cards.fingerprint(steps) == task.card.get("fingerprint")
            if task.session:
                # Another copy of the same session: keep the one the definition was made from.
                if task.matches or not matches:
                    return
                old = (task.session["agent"], str(task.session["session_id"]))
                self.keys.discard(old)
                self.parents.pop(old, None)
                self.owner.pop(old, None)
            task.session = {k: session.get(k) for k in SESSION_FIELDS}
            task.matches = matches
            self.parents[(agent, sid)] = task
        self.keys.add((agent, sid))
        self.owner[(agent, sid)] = task
        self.inner.write(session, turns, steps, runs)

    def _by_opening(self, agent: str, sid: str, steps: list[dict]) -> Task | None:
        """For definitions saved without their session: any copy of the session will do, the exact one best."""
        task = self.tasks.get(cards.card_id(agent, cards.opening(steps))) or self.tasks.get(cards.session_card_id(agent, sid))
        if task is None or task in self.named.values():
            return None
        return task

    def found(self) -> list[Task]:
        return [t for t in self.tasks.values() if t.session]

    def keys_of(self, tasks: list[Task]) -> set[tuple[str, str]]:
        """The sessions that go with these tasks: each one's own and the subagent sessions it started."""
        wanted = {id(t) for t in tasks}
        return {key for key, task in self.owner.items() if id(task) in wanted and key in self.keys}


def groups(tasks: list[Task]) -> list[list[Task]]:
    """The tasks that go in one upload together: those in the same repo, whose history is sent once. A task with no repo goes alone."""
    out: dict[str, list[Task]] = {}
    for t in tasks:
        s = t.session or {}
        key = s["repo_fingerprint"] if s.get("repo_root") and s.get("repo_fingerprint") else f"task:{t.id}"
        out.setdefault(key, []).append(t)
    return list(out.values())


def read_code(
    tasks: list[Task],
    folder: Path,
    with_pulls: bool,
    on_step: Callable[[str], None] = lambda _: None,
    to_head: bool = False,
) -> Prepared:
    """Read each task's commits, write its repo's history and changes into `folder`, and fetch its pull requests.

    With `to_head`, a task's code runs up to the commit its checkout is on now: an upload for a
    buyer's request, where work done after the session counts.
    """
    repos: dict[str, Repo] = {}
    for t in tasks:
        s = t.session or {}
        if s.get("repo_root") and s.get("repo_fingerprint"):
            repo = repos.setdefault(s["repo_fingerprint"], Repo(s["repo_fingerprint"], s["repo_root"], s.get("repo_id"), []))
            repo.tasks.append(t)
    prepared = Prepared(tasks, list(repos.values()), with_pulls)
    for repo in prepared.repos:
        on_step(f"Reading the history of {repo.name}")
        for t in repo.tasks:
            t.code = gitdata.task_code(repo.root, t.session.get("started_at"), t.session.get("ended_at"), to_head=to_head)
        refs = {t.id: t.code.end for t in repo.tasks if t.code.end}
        if refs:
            on_step(f"Removing secrets from {repo.name}")
            sent = gitdata.write_history(repo.root, refs, folder / "code" / repo.fingerprint / "history.bundle")
            repo.history, repo.removed, repo.secret_paths, repo.left_out = sent.path, sent.removed, sent.paths, sent.left_out
            for t in repo.tasks:
                # The manifest names commits as the bundle holds them, and keeps the checkout's ids beside them.
                base, end = t.code.base, t.code.end
                t.code.base, t.code.end = sent.renamed.get(base, base), sent.renamed.get(end, end)
                if (t.code.base, t.code.end) != (base, end):
                    t.source_base, t.source_end = base, end
        if any(t.code.current for t in repo.tasks):
            path = folder / "code" / repo.fingerprint / "changes.patch"
            repo.changed_files, removed = gitdata.write_changes(repo.root, path)
            repo.changes = path if repo.changed_files else None
            prepared.secrets_removed += removed
        if with_pulls and repo.remote and repo.remote.startswith("github.com/"):
            on_step(f"Reading pull requests in {repo.name}")
            found: dict[str, int] = {}
            for t in repo.tasks:
                t.pulls = pulls.for_commits(repo.remote.split("/", 1)[1], t.code.commits, found) if t.code.commits else []
            prepared.secrets_removed += sum(found.values())
    return prepared


def files(prepared: Prepared, folder: Path) -> dict[str, Path]:
    """Every file to add to the bundle, by its path there. Writes the definitions and pull requests into `folder`."""
    out: dict[str, Path] = {}
    for t in prepared.tasks:
        # A stand-in made from a buyer's request, for a definition no longer saved here, isn't a definition to send.
        if not cards.problems(t.card):
            path = folder / "task-definitions" / f"{t.id}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(t.card, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            out[f"task-definitions/{t.id}.json"] = path
        if t.pulls:
            path = folder / "pulls" / f"{t.id}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(t.pulls, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            out[f"pulls/{t.id}.json"] = path
    for repo in prepared.repos:
        if repo.history:
            out[f"code/{repo.fingerprint}/history.bundle"] = repo.history
        if repo.changes:
            out[f"code/{repo.fingerprint}/changes.patch"] = repo.changes
    return out


def manifest(prepared: Prepared, request: str | None = None) -> dict:
    """What the manifest says about the tasks: ids, commits and counts. No text from sessions or code.

    `request` is the id of the buyer's request the upload is for, when it is for one.
    """
    repo_of = {id(t): r for r in prepared.repos for t in r.tasks}
    rows = []
    for t in prepared.tasks:
        repo, code = repo_of.get(id(t)), t.code
        rows.append(
            {
                "id": t.id,
                "fingerprint": t.card.get("fingerprint"),
                "agent": t.session["agent"],
                "sessionId": str(t.session["session_id"]),
                "sessionMatches": t.matches,
                "subagentSessionCount": t.subagents,
                "repoFingerprint": repo.fingerprint if repo else None,
                "baseCommit": code.base if code else None,
                "endCommit": code.end if code else None,
                **({"sourceBaseCommit": t.source_base, "sourceEndCommit": t.source_end} if t.source_end else {}),
                "commitCount": len(code.commits) if code else 0,
                "uncommittedChanges": bool(repo and repo.changes and code and code.current),
                "pullRequestCount": len(t.pulls) if t.pulls is not None else None,
            }
        )
    return {
        **({"request": request} if request else {}),
        "tasks": rows,
        "code": [
            {
                "repoFingerprint": r.fingerprint,
                "remote": r.remote,
                "history": f"code/{r.fingerprint}/history.bundle" if r.history else None,
                "changes": f"code/{r.fingerprint}/changes.patch" if r.changes else None,
                "changedFiles": r.changed_files,
                "secretsRemovedFromHistory": r.removed,
                "historyLeftOut": r.left_out or None,
            }
            for r in prepared.repos
        ],
        "pullRequestsChecked": prepared.pulls_checked,
        "secretsRemovedFromCode": prepared.secrets_removed,
    }
