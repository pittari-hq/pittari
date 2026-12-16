"""Group sessions into projects, so a person can leave whole projects out of an upload.

A project is the repo a session ran in. A session that ran outside any repo belongs
to its folder. Work that never had a folder, such as exported chats, says which project it is in.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

NO_FOLDER = "No folder"


def _id(key: str) -> str:
    return "p_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]


def of_session(cwd: str | None, ident: dict | None, given: dict | None = None) -> dict:
    """The project a session belongs to. `ident` is what `repos.identify` returned for `cwd`.

    `given` describes the project of a session that has no folder of its own. `label` says where it
    is from, and `ticked` is false for a project that goes only when someone picks it.
    """
    if ident:
        return {
            "id": _id("repo:" + ident["repo_fingerprint"]),
            "name": ident["display_name"],
            "path": ident["repo_root"],
            "remote": ident["repo_id"],
            "on_github": bool(ident["on_github"]),
        }
    if cwd:
        folder = cwd.rstrip("/\\") or cwd
        return {
            "id": _id("dir:" + folder),
            "name": os.path.basename(folder) or folder,
            "path": folder,
            "remote": None,
            "on_github": False,
        }
    if given:
        return {
            "id": _id(given["key"]),
            "name": given["name"],
            "path": None,
            "remote": None,
            "on_github": False,
            "label": given.get("label"),
            "ticked": given.get("ticked", True),
        }
    return {"id": _id("none"), "name": NO_FOLDER, "path": None, "remote": None, "on_github": False}


def short_path(path: str | None) -> str:
    """A path with the home folder written as `~`."""
    if not path:
        return ""
    home = os.path.expanduser("~")
    if home and home != "~" and (path == home or path.startswith(home + os.sep)):
        return "~" + path[len(home) :]
    return path


def where(project: dict) -> str:
    """One line saying where a project lives: its remote if it has one, else its folder or the app it is from."""
    return project["remote"] or short_path(project["path"]) or project.get("label") or ""


def ticked(projects: list[dict]) -> set[str]:
    """The projects that go unless someone says otherwise."""
    return {p["id"] for p in projects if p.get("ticked", True)}


def _keys(project: dict) -> set[str]:
    keys = {project["id"], project["name"].lower()}
    if project["remote"]:
        keys.add(project["remote"])
        keys.add(project["remote"].split("/", 1)[1])
    if project["path"]:
        keys.add(project["path"])
        keys.add(short_path(project["path"]))
    return keys


def resolve(projects: list[dict], names: list[str]) -> set[str]:
    """Turn what a person typed (a name, `owner/repo`, a folder or an id) into project ids.

    Raises ValueError for a name that matches nothing, or more than one project.
    """
    ids: set[str] = set()
    for raw in names:
        name = raw.strip()
        wanted = {name, name.lower(), name.rstrip("/")}
        if name.startswith(("~", ".", "/")):
            wanted.add(str(Path(name).expanduser().resolve()))
        for prefix in ("https://", "http://"):
            if name.lower().startswith(prefix):
                wanted.add(name[len(prefix) :].lower().removesuffix(".git").rstrip("/"))
        matches = [p for p in projects if _keys(p) & wanted]
        if not matches:
            raise ValueError(f"No project named '{raw}'. Run `pittari scan` to list project names.")
        if len(matches) > 1:
            choices = ", ".join(f"{p['id']} ({where(p)})" for p in matches)
            raise ValueError(f"'{raw}' matches {len(matches)} projects. Use an id instead: {choices}")
        ids.add(matches[0]["id"])
    return ids
