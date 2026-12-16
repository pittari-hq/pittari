"""Pittari command-line interface."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import urllib.parse
import webbrowser
from pathlib import Path

from rich import box
from rich._spinners import SPINNERS
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
)
from rich.table import Table
from rich.text import Text

from . import __version__, adapters, cardimage, cards, client, collector, config, criteria, gitdata, packager, picker, projects, pulls, review, rubric, taskupload

# The loading dots: three dots run around a braille cell, stretch into the logo's P (⠟), hold there, and run on.
SPINNER = "pittari"
SPINNERS[SPINNER] = {"interval": 80, "frames": ["⠇", "⠏", *["⠟"] * 6, "⠛", "⠙", "⠸", "⠴", "⠦"]}

console = Console()
# Progress and prompts go to stderr so `--json` output on stdout stays clean.
err = Console(stderr=True)


def _load_cfg(args) -> config.Config:
    cfg = config.load()
    if getattr(args, "api_url", None):
        cfg.api_url = args.api_url
    if getattr(args, "web_url", None):
        cfg.web_url = args.web_url
    if getattr(args, "no_files", False):
        cfg.include_files = False
    return cfg


def _interactive() -> bool:
    """True when a person is at the keyboard, so questions can be asked."""
    return sys.stdin.isatty() and err.is_terminal


def _agents(args) -> list[str] | None:
    """Resolve `--agent` values, failing on names we do not know."""
    if not getattr(args, "agent", None):
        return None
    return [adapters.get(a).name for a in args.agent]


def _display(agent: str) -> str:
    """A tool's display name; an imported file may carry a name we have no reader for."""
    try:
        return adapters.get(agent).display_name
    except ValueError:
        return agent


def _project_agents(project: dict) -> str:
    """The agents used in a project, most used first, in names short enough for a table."""
    return ", ".join(_display(a).removeprefix("OpenAI ").removesuffix(" CLI") for a in project["agents_used"])


def _tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.0f}K"
    return str(n)


def _size(n: int) -> str:
    return f"{n / 1_048_576:.1f} MB" if n >= 1_048_576 else f"{max(1, -(-n // 1024))} KB"


class ScanProgress:
    """A progress bar for reading sessions: tool being read, sessions found, time left."""

    def __init__(self) -> None:
        self._progress = Progress(
            SpinnerColumn(SPINNER),
            TextColumn("{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            TextColumn("[dim]{task.fields[sessions]:,} sessions"),
            TimeRemainingColumn(),
            TextColumn("[dim]left"),
            console=err,
            transient=True,
        )
        self._task = None

    def __enter__(self) -> "ScanProgress":
        self._progress.start()
        return self

    def __exit__(self, *exc) -> None:
        self._progress.stop()

    def start(self, total_sources: int, total_bytes: int) -> None:
        self._task = self._progress.add_task("Reading sessions", total=max(total_bytes, 1), sessions=0)

    def advance(self, agent: str, done_bytes: int, sessions: int) -> None:
        if self._task is not None:
            name = _display(agent)
            self._progress.update(self._task, advance=done_bytes, description=f"Reading {name}", sessions=sessions)


def _collect(cfg, args, sink=None) -> collector.CollectionResult:
    """Find and read sessions, with a spinner while finding and a bar while reading."""
    imports = [(args.import_agent, Path(p).expanduser()) for p in (getattr(args, "import_file", None) or [])]
    with err.status("Finding sessions", spinner=SPINNER):
        items = collector.plan(cfg, _agents(args), imports)
    with ScanProgress() as progress:
        res = collector.collect_all(cfg, _agents(args), sink=sink, progress=progress, items=items)
    if getattr(args, "chats", False):
        for p in res.projects:
            p["ticked"] = True
    return res


def _plural(n: int, word: str) -> str:
    return f"{n:,} {word}" if n == 1 else f"{n:,} {word}s"


def _tools_found(res: collector.CollectionResult) -> list[str]:
    """Tool names that have sessions, most sessions first."""
    counts = res.agent_counts
    return [name for name in sorted(counts, key=counts.get, reverse=True) if counts[name]]  # type: ignore[arg-type]


def _files(project: dict) -> str:
    """Where a project's files come from: GitHub, once its repo is connected, or this upload."""
    if project["on_github"]:
        return "On GitHub"
    files = project.get("files") or []
    return f"{len(files):,} ({_size(sum(f.size for f in files))})" if files else "None"


# How a project is shown, in `pittari scan` and in the list to choose from.
PROJECT_COLUMNS = ("Project", "Where", "Agent", "Sessions", "Tokens", "Files")
NUMBER_COLUMNS = 3  # the last ones, right-aligned and never shortened
WHERE_COLUMN = 1  # the first to be shortened
PIPED_WIDTH = 200


def _project_item(p: dict) -> picker.Item:
    """One project as a row under PROJECT_COLUMNS."""
    cells = (
        p["name"],
        projects.where(p),
        _project_agents(p),
        f"{p['session_count']:,}",
        _tokens(p["content_tokens"]),
        _files(p),
    )
    return picker.Item(p["id"], cells, p.get("ticked", True))


def _render_nothing_found() -> None:
    console.print("[yellow]No AI sessions found on this machine.[/yellow]")
    console.print("Run [bold]pittari doctor[/bold] to see which tools were checked.")


def _render_summary(res: collector.CollectionResult, uploading: bool = True) -> None:
    """Print the tools and projects found."""
    if not res.sessions:
        _render_nothing_found()
        return

    tokens_by_agent: dict[str, int] = {}
    for s in res.sessions:
        tokens_by_agent[s["agent"]] = tokens_by_agent.get(s["agent"], 0) + s["content_tokens"]

    tools = Table(title="Tools found", header_style="bold")
    tools.add_column("Tool")
    tools.add_column("Sessions", justify="right")
    tools.add_column("Tokens", justify="right")
    for name in sorted(tokens_by_agent, key=tokens_by_agent.get, reverse=True):  # type: ignore[arg-type]
        tools.add_row(
            _display(name),
            f"{res.agent_counts.get(name, 0):,}",
            _tokens(tokens_by_agent[name]),
        )
    console.print(tools)

    # Every one, because the upload command printed below takes all that aren't left out by name.
    items = [_project_item(p) for p in res.projects]

    # A pipe has no width of its own, so whatever reads one gets every name on one line.
    out = console if console.is_terminal else Console(file=console.file, width=PIPED_WIDTH)
    # Between and around the columns, rich draws a line and a space on each side.
    space = out.width - (3 * len(PROJECT_COLUMNS) + 1)
    widths = picker.column_widths(PROJECT_COLUMNS, items, NUMBER_COLUMNS, WHERE_COLUMN, space)
    table = Table(title="Projects", header_style="bold")
    for i, name in enumerate(PROJECT_COLUMNS):
        right = i >= len(PROJECT_COLUMNS) - NUMBER_COLUMNS
        table.add_column(name, justify="right" if right else "left", overflow="fold", width=widths[i])
    for item in items:
        table.add_row(*[Text(c) for c in item.cells])
    out.print(table)

    if res.secrets_found and uploading:
        console.print(f"\n{_secrets_line(res)}")
    if res.failed_sources:
        console.print(f"[yellow]{len(res.failed_sources)} files could not be read and were skipped.[/yellow]")


def _summary_json(res: collector.CollectionResult) -> dict:
    out = packager.build_manifest(res)
    out["failedSources"] = len(res.failed_sources)
    out["duplicatesSkipped"] = res.duplicates_skipped
    # Different secrets found. `secretsRemoved` counts every place one was replaced.
    out["secretsFound"] = res.secrets_found
    out["tools"] = [
        {
            "name": name,
            "displayName": _display(name),
            "sessionCount": res.agent_counts.get(name, 0),
            "subagentSessionCount": res.subagent_counts.get(name, 0),
        }
        for name in _tools_found(res)
    ]
    # `id` or `name` is what `pittari upload --exclude` takes.
    out["projects"] = [
        {
            "id": p["id"],
            "name": p["name"],
            "path": p["path"],
            "remote": p["remote"],
            "onGitHub": p["on_github"],
            "sessionCount": p["session_count"],
            "subagentSessionCount": p["subagent_session_count"],
            "tokenCount": p["content_tokens"],
            "fileCount": len(p.get("files") or []),
            "fileBytes": sum(f.size for f in p.get("files") or []),
            "tools": p["agents_used"],
            # Exported chats go only with --chats, or when they are named.
            "uploadedByDefault": p.get("ticked", True),
        }
        for p in res.projects
    ]
    return out


def _chosen_projects(res: collector.CollectionResult, args) -> set[str]:
    """The project ids to upload, going by the flags."""
    only, exclude = getattr(args, "only", None), getattr(args, "exclude", None)
    if only and exclude:
        raise ValueError("Use --only or --exclude, not both.")
    if only:
        return projects.resolve(res.projects, only)
    if exclude:
        return projects.ticked(res.projects) - projects.resolve(res.projects, exclude)
    return projects.ticked(res.projects)


def cmd_scan(args) -> int:
    cfg = _load_cfg(args)
    res = _collect(cfg, args)
    if args.json:
        print(json.dumps(_summary_json(res), indent=2))
        return 0
    _render_summary(res, uploading=False)
    if res.sessions:
        console.print("\nNothing left this machine. To get a quote for these sessions:")
        console.print("  [bold cyan]pittari quote[/bold cyan]")
    return 0


def cmd_inspect(args) -> int:
    cfg = _load_cfg(args)
    res = _collect(cfg, args)
    if not res.sessions:
        console.print("[yellow]No sessions found.[/yellow]")
        return 0
    ranked = sorted(res.sessions, key=lambda s: s["content_tokens"], reverse=True)[: args.limit]
    table = Table(title=f"Largest {len(ranked)} sessions", header_style="bold")
    table.add_column("Tool")
    table.add_column("Tokens", justify="right")
    table.add_column("Prompts", justify="right")
    table.add_column("First prompt")
    for s in ranked:
        # Prompts can contain square brackets, which rich would read as markup.
        prompt = escape(s["first_user_prompt"].replace("\n", " ")[:72])
        table.add_row(_display(s["agent"]), _tokens(s["content_tokens"]), str(s["num_turns"]), prompt)
    console.print(table)
    return 0


def _read_sessions(cfg, args) -> tuple[collector.CollectionResult, packager.TraceBundleWriter]:
    """Read every session into a bundle writer. Call `_pack` or `writer.abort` afterwards."""
    writer = packager.TraceBundleWriter()
    try:
        return _collect(cfg, args, sink=writer), writer
    except BaseException:
        writer.abort()
        raise


def _pack(
    res: collector.CollectionResult,
    writer: packager.TraceBundleWriter,
    out: Path,
    chosen: set[str],
    keep: set[tuple[str, str]] | None = None,
    extra: dict[str, Path] | None = None,
    manifest_extra: dict | None = None,
) -> tuple[collector.CollectionResult, packager.BundleArtifact]:
    """Write the bundle, with only the chosen projects when some were left out, or only the sessions in `keep`."""
    if chosen != {p["id"] for p in res.projects}:
        res = collector.select(res, chosen)
        keep = collector.session_keys(res)
    total = sum(f.size for p in res.projects for f in p.get("files") or [])
    if not total:
        with err.status("Packing sessions", spinner=SPINNER):
            return res, writer.finish(res, out, keep, None, extra, manifest_extra)
    with Progress(
        TextColumn("{task.description}"), BarColumn(), TaskProgressColumn(), console=err, transient=True
    ) as progress:
        task = progress.add_task("Removing secrets from files", total=total)
        left = total

        def on_file(size: int) -> None:
            nonlocal left
            left -= size
            progress.update(task, advance=size, description="Packing" if left <= 0 else None)

        art = writer.finish(res, out, keep, on_file, extra, manifest_extra)
    if art.files_left_out:
        err.print(f"Left out {_plural(art.files_left_out, 'file')} we couldn't check for secrets.")
    return res, art


def cmd_package(args) -> int:
    cfg = _load_cfg(args)
    out = Path(args.out).expanduser().resolve() if args.out else (cfg.out / "sessions.pittari.tar.zst")
    res, writer = _read_sessions(cfg, args)
    try:
        chosen = _chosen_projects(res, args)
    except ValueError:
        writer.abort()
        raise
    if not res.sessions or chosen == set():
        writer.abort()
        _render_summary(res)
        if res.sessions:
            err.print("No projects selected. Add --chats to include exported chats.")
        return 1
    res, art = _pack(res, writer, out, chosen)
    if args.json:
        print(json.dumps({"path": str(art.path), "sha256": art.sha256, "sizeBytes": art.size_bytes, "manifest": art.manifest}, indent=2))
    else:
        _render_summary(res)
        console.print(f"\n[green]Bundle written:[/green] {art.path} ({_size(art.size_bytes)})")
    return 0


def _upload_with_progress(cfg, art: packager.BundleArtifact, request_id: str | None = None) -> dict:
    with Progress(
        TextColumn("Uploading"),
        BarColumn(),
        DownloadColumn(),
        TransferSpeedColumn(),
        TimeRemainingColumn(),
        TextColumn("[dim]left"),
        console=err,
        transient=True,
    ) as progress:
        task = progress.add_task("upload", total=art.size_bytes)
        return client.upload_trace_bundle(
            cfg, art, on_progress=lambda done, total: progress.update(task, completed=done, total=total), request_id=request_id
        )


_REMOVED = "We remove {what} on your computer before upload."
WARNING = _REMOVED.format(what="recognized secrets")


def _secrets_line(res: collector.CollectionResult) -> str:
    return f"Secrets found: {res.secrets_found:,}. {_REMOVED.format(what='them')}"


def _upload_notice(host: str) -> str:
    """Said at the point of upload: who can see it, and what the person answers for."""
    return (
        f"Uploads to {host} are private to Pittari. A buyer gets yours only if you accept that buyer's offer and they pay.\n"
        "Git history is sent as it is, so check it for secrets. Only upload work you're authorized to share."
    )


def _discard(art: packager.BundleArtifact, keep: bool) -> None:
    """Don't leave a bundle of private sessions on disk unless the user asked for one."""
    if not keep:
        art.path.unlink(missing_ok=True)


def _confirm(question: str) -> bool:
    try:
        return err.input(f"{question} [bold]\\[y/N][/bold] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        err.print()
        return False


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


# How a task definition is shown in the list to choose from.
TASK_COLUMNS = ("Task definition", "Model", "FrontierScore")


def _pick_tasks(saved: list[dict], host: str) -> set[str] | None:
    """Let the person untick task definitions. Returns the ids to upload, or None if they quit."""
    items = [
        picker.Item(card["id"], (card["task"]["title"], card["agent"]["modelName"], str(card["scores"]["frontierScore"])))
        for card in saved
    ]

    def footer(chosen: set[str]) -> str:
        to = f" to {escape(host)}" if host else ""
        return f"[bold]{_definitions(len(chosen))}[/bold] with their sessions and code{to}"

    return picker.choose(
        err,
        items,
        title="Task definitions to upload",
        columns=TASK_COLUMNS,
        numeric=1,
        squeeze=0,
        footer=footer,
        question=lambda chosen: f"Upload {_definitions(len(chosen))} with their sessions and code?",
        accept="upload",
    )


def _count(n: int | None) -> str:
    return "–" if n is None else f"{n:,}"


def _render_tasks(prepared: taskupload.Prepared, art: packager.BundleArtifact) -> None:
    """One row per task definition: what goes with it."""
    table = Table(box=box.SIMPLE_HEAD, header_style="dim", padding=(0, 1), title_justify="left")
    table.title = Text(f"To upload · {_size(art.size_bytes)}", style="bold")
    table.add_column("Task definition", ratio=1)
    for name in ("Sessions", "Commits", "Pull requests"):
        table.add_column(name, justify="right", no_wrap=True)
    for t in prepared.tasks:
        commits = len(t.code.commits) if t.code else None
        table.add_row(Text(t.card["task"]["title"]), str(1 + t.subagents), _count(commits), _count(None if t.pulls is None else len(t.pulls)))
    console.print()
    console.print(table)
    changed = sum(r.changed_files for r in prepared.repos if r.changes)
    if changed:
        _step(f"Uncommitted changes in {_plural(changed, 'file')}", "secrets removed")
    if not prepared.pulls_checked:
        err.print("[dim]Pull requests are read with the gh command. Install it and run `gh auth login` to include them.[/dim]")


def _included(prepared: taskupload.Prepared) -> str:
    """What goes with the task definitions: `sessions, git history and pull requests`."""
    parts = ["sessions"]
    if any(r.history for r in prepared.repos):
        parts.append("git history")
    if any(r.changes for r in prepared.repos):
        parts.append("uncommitted changes")
    if any(t.pulls for t in prepared.tasks):
        parts.append("pull requests")
    return _and(parts)


def _history_secrets(prepared: taskupload.Prepared) -> int:
    """Say which files in the git history hold a secret. Returns how many secrets there are."""
    total = 0
    for repo in prepared.repos:
        if not repo.scan.secrets:
            continue
        total += repo.scan.secrets
        err.print(f"[yellow]![/yellow] {_plural(repo.scan.secrets, 'secret')} in the git history of [bold]{escape(repo.name)}[/bold]", highlight=False)
        for path in repo.scan.paths[:5]:
            err.print(f"  [dim]{escape(path)}[/dim]", highlight=False)
        if len(repo.scan.paths) > 5:
            err.print(f"  [dim]and {_plural(len(repo.scan.paths) - 5, 'more file')}[/dim]")
    if total:
        err.print("[dim]Remove them from the git history, or leave the task definition out.[/dim]")
    for repo in prepared.repos:
        if not repo.scan.complete:
            err.print(f"[yellow]![/yellow] Git history of [bold]{escape(repo.name)}[/bold] only partly checked for secrets", highlight=False)
    return total


def _read_tasks(
    cfg, args, saved: list[dict], out: Path, request_id: str | None = None
) -> tuple[taskupload.Prepared, packager.BundleArtifact] | None:
    """Find each task's sessions, code and pull requests, and pack them. None when no session was found.

    For a buyer's request, `request_id`, the code runs up to the commit the checkout is on now.
    """
    writer = packager.TraceBundleWriter()
    sink = taskupload.TaskSink(saved, writer, cards.saved_sessions(_tasks_dir(cfg, args)))
    folder = Path(tempfile.mkdtemp(prefix="pittari-tasks-"))
    try:
        res = _collect(cfg, args, sink=sink)
        found = sink.found()
        missing = len(saved) - len(found)
        if missing and not args.json:
            err.print(f"[red]✗[/red] Session not found [dim]· {_definitions(missing)} left out[/dim]", highlight=False)
        if not found:
            return None
        res = collector.select_sessions(res, sink.keys)
        with_pulls = not args.no_pull_requests and pulls.available()
        with err.status("Reading git history", spinner=SPINNER) as status:
            prepared = taskupload.read_code(found, folder, with_pulls, on_step=lambda text: status.update(text), to_head=bool(request_id))
        # A repo's files go in its history, so only projects with no repo send working files.
        roots = {r.root for r in prepared.repos}
        for p in res.projects:
            if p.get("path") in roots:
                p["files"] = []
        extra = taskupload.files(prepared, folder)
        _, art = _pack(res, writer, out, {p["id"] for p in res.projects}, sink.keys, extra, taskupload.manifest(prepared, request_id))
        return prepared, art
    finally:
        writer.abort()
        shutil.rmtree(folder, ignore_errors=True)


def _tasks_dir(cfg, args) -> Path:
    return _cards_dir(cfg, argparse.Namespace(out=args.tasks))


def cmd_upload(args) -> int:
    cfg = _load_cfg(args)
    # A local preview sends nothing, so there is no server to name and no warning to give.
    host = "" if args.local_preview else urllib.parse.urlsplit(cfg.effective_api_url).netloc
    interactive = _interactive() and not args.json
    request_id = getattr(args, "request", None)
    if request_id and args.local_preview:
        raise ValueError("--request can't be used with --local-preview.")
    if request_id and args.task:
        raise ValueError("--request already picks the task. Remove --task.")
    # `pittari check` has already read the request, said who sees the upload, and asked.
    req = getattr(args, "fetched", None)
    if request_id and req is None:
        req = _request(cfg, request_id)
        if req is None:
            return 1

    art: packager.BundleArtifact | None = None
    resumed = False
    if not args.local_preview and not args.fresh:
        state = client.find_resumable(cfg)
        if state:
            with err.status("Checking the unfinished upload", spinner=SPINNER):
                art = client.artifact_for(state)
            if art is None:
                client.clear_state(state)
            elif request_id and art.manifest.get("request") != request_id:
                art = None  # an unfinished upload of something else; it stays where it is
            else:
                resumed = True
                pct = 100 * state.done_bytes // max(state.size_bytes, 1)
                err.print(f"Continuing your unfinished upload ({pct}% already sent). Use --fresh to start over.")

    keep_bundle = bool(args.out) or args.local_preview
    if art is None:
        saved = cards.load_all(_tasks_dir(cfg, args))
        if req:
            # The definition the buyer saw. A later quote may have replaced it here; the request still names it.
            saved = [c for c in saved if c["id"] == req["cardId"] and c.get("fingerprint") == req.get("fingerprint")] or [_stand_in(req)]
        if args.task:
            unknown = set(args.task) - {card["id"] for card in saved}
            if unknown:
                raise ValueError(f"No saved task definition with the id {sorted(unknown)[0]}.")
            saved = [card for card in saved if card["id"] in set(args.task)]
        if not saved:
            err.print("Nothing to upload yet. Run [bold]pittari[/bold] to get a quote first.")
            return 1
        asked = bool(getattr(args, "asked", False))
        if interactive and not (args.yes or args.task or args.local_preview) and len(saved) > 1:
            err.print(_upload_notice(host) + "\n")
            chosen = _pick_tasks(saved, host)
            if not chosen:
                err.print("Nothing was uploaded.")
                return 1
            saved, asked = [card for card in saved if card["id"] in chosen], True

        if args.out:
            out = Path(args.out).expanduser().resolve()
        else:
            # A request's bundle gets its own name, so it never replaces an unfinished upload's.
            out = cfg.out / (f"request-{request_id}.pittari.tar.zst" if request_id else "upload.pittari.tar.zst")
        read = _read_tasks(cfg, args, saved, out, request_id)
        if read is None:
            err.print("Nothing was uploaded.")
            return 1
        prepared, art = read
        if not args.json:
            _render_tasks(prepared, art)
        secrets = _history_secrets(prepared)
        if args.yes and host and not args.json and not asked:
            err.print(_upload_notice(host))
        if not args.local_preview and not args.yes and (secrets or not asked):
            if not interactive:
                _discard(art, keep_bundle)
                again = f"pittari upload --request {request_id} --yes" if request_id else "pittari upload --yes"
                err.print(f"[red]Upload stopped.[/red] Run `{again}` to skip the question.")
                return 1
            if not asked:
                err.print(_upload_notice(host))
            err.print(f"[dim]Includes {_included(prepared)}.[/dim]")
            if not _confirm(f"Upload {_definitions(len(prepared.tasks))} ({_size(art.size_bytes)})?"):
                _discard(art, keep_bundle)
                kept = f" The bundle is at {art.path}" if keep_bundle else ""
                err.print(f"Upload canceled. Nothing was sent.{kept}")
                return 1

    # What the bundle says it is for: an upload that is being continued may be a request's.
    request_id = art.manifest.get("request") or None
    if request_id and req is None:
        req = _request(cfg, request_id)  # for its title and criteria; the upload goes on without them
    again = f"pittari upload --request {request_id}" if request_id else "pittari upload"
    if args.local_preview:
        resp = client.create_local_preview_claim(cfg, art)
    else:
        try:
            resp = _upload_with_progress(cfg, art, request_id)
        except KeyboardInterrupt:
            err.print(f"\nUpload paused. Run [bold]{again}[/bold] again to continue where it stopped.")
            return 130
        except (client.ApiError, client.NetworkError) as e:
            err.print(f"[red]Upload stopped:[/red] {escape(str(e))}")
            err.print(f"Run [bold]{again}[/bold] again to continue where it stopped.")
            return 1
        if not keep_bundle:
            art.path.unlink(missing_ok=True)

    # Reads Pittari's check of this upload. It is never printed or saved.
    token = resp.pop("uploadToken", None)
    count = len(art.manifest.get("tasks") or [])
    if request_id:
        return _finish_request_upload(cfg, args, art, resp, token, req, resumed)

    url = resp["claimUrl"]
    if args.json:
        result = {**resp, "bundleSha256": art.sha256, "taskCount": count, "resumed": resumed, "next": "Open claimUrl in a browser to continue setup."}
        if not args.local_preview:
            result["verification"] = _verification_now(cfg, resp, token)
        print(json.dumps(result, indent=2))
    else:
        _step("Link ready" if args.local_preview else f"Uploaded {_definitions(count)}")
        console.print("\n[bold]Continue setup in your browser[/bold]")
        # On a line of its own and never wrapped, so it can be clicked or copied whole.
        console.print(url, style="underline cyan", soft_wrap=True, highlight=False)

    opened = args.open
    if not opened and interactive:
        try:
            err.input("\n[dim]Press Enter to open it[/dim] ")
            opened = True
        except (EOFError, KeyboardInterrupt):
            err.print()
    if opened:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    if not (args.json or args.local_preview):
        # Pittari checks an upload once it has an owner. Whatever it has found by now is shown; nothing waits for it.
        found = _verification_now(cfg, resp, token)
        if found:
            _render_verification(found, _titles(cfg, args, None), None)
    return 0


# --- a buyer's request ---------------------------------------------------------------

MARKS = {True: "[green]✓[/green]", False: "[red]✗[/red]", None: "[yellow]?[/yellow]"}
# Pittari's check takes minutes and carries on whether or not anyone waits for it.
STILL_VERIFYING = "[yellow]![/yellow] Still verifying [dim]· the result will be with your task definition on pittari.com[/dim]"


def _request(cfg, request_id: str) -> dict | None:
    """The buyer's request, or None after saying why it couldn't be read."""
    try:
        with err.status("Reading the request", spinner=SPINNER):
            return client.get_request(cfg, request_id)
    except (client.ApiError, client.NetworkError) as e:
        err.print(f"[red]✗[/red] {escape(str(e))}", highlight=False)
        return None


def _stand_in(req: dict) -> dict:
    """What a request says about its task definition: enough to find the session it was made from."""
    return {"id": req["cardId"], "fingerprint": req.get("fingerprint"), "task": {"title": str(req.get("title") or req["cardId"])}}


def _titles(cfg, args, req: dict | None) -> dict[str, str]:
    """Task definition titles by id, for naming Pittari's results."""
    titles = {card["id"]: card["task"]["title"] for card in cards.load_all(_tasks_dir(cfg, args))}
    if req:
        titles[req["cardId"]] = str(req.get("title") or req["cardId"])
    return titles


def _render_criteria(title: str | None, texts: list[str], met: list[bool | None], by: str) -> None:
    """One row per criterion: a tick, a cross, or a question mark when the check couldn't tell."""
    table = Table(box=box.SIMPLE_HEAD, header_style="dim", padding=(0, 1), title_justify="left")
    if title:
        table.title = Text(title, style="bold")
    table.add_column("", no_wrap=True)
    table.add_column(f"Criteria · checked by {by}", ratio=1)
    for text, answer in zip(texts, met):
        table.add_row(MARKS[answer], Text(text))
    console.print()
    console.print(table)
    if any(answer is None for answer in met):
        console.print("[yellow]?[/yellow] [dim]unclear[/dim]")


def _verification_now(cfg, resp: dict, token: str | None) -> dict | None:
    """Pittari's check of an upload as it stands, or None. Never waits, and a failure to read it is not an error."""
    if not token or not resp.get("uploadId"):
        return None
    try:
        return client.get_verification(cfg, resp["uploadId"], token, attempts=1)
    except (client.ApiError, client.NetworkError):
        return None


def _render_verification(found: dict, titles: dict[str, str], texts: list[str] | None) -> bool:
    """Pittari's result: verified or not for each task, then each criterion. True when every task was verified."""
    status, tasks = found.get("status"), found.get("tasks")
    tasks = [t for t in tasks if isinstance(t, dict) and isinstance(t.get("id"), str)] if isinstance(tasks, list) else []
    if status not in client.VERIFY_FINISHED:
        err.print(STILL_VERIFYING, highlight=False)
        return False
    if status == "failed" or not tasks:
        problem = found.get("problem")
        why = f" [dim]·[/dim] {escape(problem)}" if isinstance(problem, str) and problem else ""
        console.print(f"[red]✗[/red] Not verified{why}", highlight=False)
        return False
    for t in tasks:
        name = escape(titles.get(t["id"], t["id"]))
        if t.get("verified") is True:
            console.print(f"[green]✓[/green] Verified [dim]·[/dim] {name}", highlight=False)
        else:
            problem = t.get("problem")
            why = f" [dim]· {escape(problem)}[/dim]" if isinstance(problem, str) and problem else ""
            console.print(f"[red]✗[/red] Not verified [dim]·[/dim] {name}{why}", highlight=False)
    verified = all(t.get("verified") is True for t in tasks)
    answers = found.get("criteria")
    if texts and isinstance(answers, list) and len(answers) == len(texts):
        met = [a if isinstance(a, bool) else None for a in answers]
        # A task that wasn't verified had nothing judged: a column of question marks would say no more.
        if verified or any(a is not None for a in met):
            _render_criteria(None, texts, met, "Pittari")
    return verified


def _finish_request_upload(cfg, args, art: packager.BundleArtifact, resp: dict, token: str | None, req: dict | None, resumed: bool) -> int:
    """After a request's upload: wait for Pittari's check and show it. There is no link to open: the upload goes to the task's owner."""
    request_id = art.manifest["request"]
    count = len(art.manifest.get("tasks") or [])
    if not args.json:
        _step("Uploaded sessions and code", "private to Pittari")
    found: dict | None = None
    waited = "done"
    try:
        if token:
            if args.json:
                found = client.wait_for_verification(cfg, resp["uploadId"], token)
            else:
                with err.status("Verifying", spinner=SPINNER):
                    found = client.wait_for_verification(cfg, resp["uploadId"], token)
    except KeyboardInterrupt:
        waited = "stopped"
    except (client.ApiError, client.NetworkError):
        waited = "unread"
    if args.json:
        tasks = (found or {}).get("tasks")
        if found is None:
            then = "Pittari is still verifying. The result will be with the task definition on pittari.com."
        elif isinstance(tasks, list) and tasks and all(isinstance(t, dict) and t.get("verified") is True for t in tasks):
            then = "Accept or decline the offer on pittari.com."
        else:
            then = "Not verified. See `verification` for why."
        result = {
            "uploadId": resp.get("uploadId"),
            "listingId": resp.get("listingId"),
            "request": request_id,
            "bundleSha256": art.sha256,
            "taskCount": count,
            "resumed": resumed,
            "verification": found,
            "next": then,
        }
        print(json.dumps(result, indent=2))
        return 0
    if found is None:
        # Giving up on the wait stops nothing: the check carries on at Pittari.
        if waited == "stopped":
            err.print()
        err.print(STILL_VERIFYING, highlight=False)
        return 0
    verified = _render_verification(found, _titles(cfg, args, req), list(req["criteria"]) if req else None)
    card_id = req["cardId"] if req else next((t.get("id") for t in art.manifest.get("tasks") or []), None)
    page = _card_page(resp.get("claimUrl"), card_id)
    if verified and page:
        console.print("\n[bold]Accept or decline the offer[/bold]")
        console.print(page, style="underline cyan", soft_wrap=True, highlight=False)
        if args.open:
            try:
                webbrowser.open(page)
            except Exception:
                pass
    return 0


def _card_page(claim_url, card_id) -> str | None:
    """The task definition's page on the site the server's links point at, where its owner answers requests."""
    if not isinstance(claim_url, str) or not isinstance(card_id, str) or not cards._ID.match(card_id):
        return None
    parts = urllib.parse.urlsplit(claim_url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}/c/{card_id}"


class _Kept:
    """A sink that keeps the steps of the sessions handed to it: here, one task's."""

    def __init__(self) -> None:
        self.steps: dict[tuple[str, str], list[dict]] = {}

    def write(self, session: dict, turns: list[dict], steps: list[dict], runs: list[dict]) -> None:
        self.steps[(session["agent"], str(session["session_id"]))] = steps


def _code_now(session: dict) -> criteria.Code | None:
    """The code a judge is shown for a session's task: what changed since the session started, up to now."""
    root = session.get("repo_root")
    if not root:
        return None
    code = gitdata.task_code(root, session.get("started_at"), session.get("ended_at"), to_head=True)
    if not code.end:
        return None
    return gitdata.code_view(root, code.base, code.end, gitdata.changes(root)[0])


def _choose_judge(args) -> str | None:
    """Which agent checks the criteria: one the person named or picked. None when there is none, after saying so.

    Built-in rules read an outline's shape, not code, so they can't say whether a criterion is met.
    """
    if args.review != "auto":
        picked = review.pick(args.review)
        if picked == review.RULES:
            raise ValueError("Built-in rules can't check criteria. Name an agent: --review " + next(iter(review.REVIEWERS)))
        return picked
    found = review.available()
    if not found:
        err.print("[red]✗[/red] No coding agent found to check with", highlight=False)
        return None
    if not _interactive() or args.json:
        # Nobody to ask, and an agent is only used when named or picked.
        err.print(f"Name the agent to check with: [bold]--review {found[0]}[/bold]", highlight=False)
        return None
    options = [(_display(name), f"sends an outline and your code changes to {review.PROVIDERS[name]}") for name in found]
    options.append(("Not now", "nothing leaves your computer"))
    title = "Choose an agent to check with"
    notes = ("Nothing goes to Pittari.",)
    err.print()
    picked = picker.pick_one(err, options, title=title, notes=notes, typed=lambda: _type_a_number(options, title, notes))
    if picked is None:
        raise KeyboardInterrupt  # backing out of the list stops the command: no answer is not a yes
    if picked == len(found):
        return None
    _step(f"Selected {options[picked][0]}")
    return found[picked]


def cmd_check(args) -> int:
    cfg = _load_cfg(args)
    cfg.include_files = False  # the session is read here, and the code comes from git
    req = _request(cfg, args.request)
    if req is None:
        return 1
    request_id, texts = req["id"] if isinstance(req.get("id"), str) else args.request, list(req["criteria"])
    upload = f"pittari upload --request {request_id}"
    if req.get("status") == "declined":
        err.print("[red]✗[/red] This request was declined", highlight=False)
        return 1
    judge = _choose_judge(args)
    if judge is None:
        return 1

    definitions = [c for c in cards.load_all(_tasks_dir(cfg, args)) if c["id"] == req["cardId"] and c.get("fingerprint") == req.get("fingerprint")]
    kept = _Kept()
    sink = taskupload.TaskSink(definitions or [_stand_in(req)], kept, cards.saved_sessions(_tasks_dir(cfg, args)))
    _collect(cfg, args, sink=sink)
    task = next(iter(sink.found()), None)
    if task is None:
        err.print("[red]✗[/red] Session not found [dim]· run this on the computer the work was done on[/dim]", highlight=False)
        return 1
    steps = kept.steps[(task.session["agent"], str(task.session["session_id"]))]
    with err.status("Reading the code", spinner=SPINNER):
        text = criteria.prompt(texts, criteria.evidence(review.outline(steps), _code_now(task.session)))
    with err.status("Checking", spinner=SPINNER):
        reply = review.ask(judge, text)
    if not reply:
        err.print(f"[red]✗[/red] No answer from {_display(judge)}", highlight=False)
        err.print(f"[dim]To have Pittari check it:[/dim] [bold]{upload}[/bold]", highlight=False)
        return 1
    met = criteria.parse(reply, len(texts))

    if args.json:
        result = {
            "request": request_id,
            "title": req.get("title"),
            "criteria": [{"text": t, "met": m} for t, m in zip(texts, met)],
            "checkedBy": judge,
            "next": f"Run `{upload}` to have Pittari verify it.",
        }
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    _render_criteria(str(req.get("title") or request_id), texts, met, _display(judge))
    if not all(m is True for m in met):
        # The buyer's criteria are about the work as it is now, so the seller is free to do more of it.
        console.print(f"[dim]You can update your project to meet these, then check again:[/dim] [bold]pittari check {request_id}[/bold]", highlight=False)
    if not _interactive():
        console.print(f"\nTo verify with Pittari: [bold cyan]{upload}[/bold cyan]")
        return 0
    host = urllib.parse.urlsplit(cfg.effective_api_url).netloc
    err.print()
    err.print(_upload_notice(host) + "\n")
    question = "Upload to verify?"
    picked = picker.pick_one(err, [("Upload to verify", ""), ("Not now", "")], title=question, typed=lambda: 0 if _confirm(question) else 1)
    if picked != 0:
        err.print(f"[dim]To verify later:[/dim] [bold]{upload}[/bold]", highlight=False)
        return 0
    going = {"task": None, "yes": False, "fresh": False, "out": None, "local_preview": False, "open": False, "web_url": None}
    return cmd_upload(argparse.Namespace(**{**going, **vars(args), "request": request_id, "fetched": req, "asked": True}))


# --- task definitions ---------------------------------------------------------------

def _cards_dir(cfg, args) -> Path:
    out = getattr(args, "out", None)
    return Path(out).expanduser().resolve() if out else cfg.out.parent / "tasks"


def _step(done: str, detail: str = "") -> None:
    """One finished step, on a line of its own: a tick, what happened, and a quieter detail."""
    err.print(f"[green]✓[/green] {done}" + (f" [dim]· {detail}[/dim]" if detail else ""), highlight=False)


def _definitions(n: int) -> str:
    return _plural(n, "task definition")


def _render_cards(made: list[dict]) -> None:
    """The quote: one row per task definition, highest FrontierScore first, and the total under them."""
    total = {key: sum(card["estimate"][key] for card in made) for key in ("lowUsd", "highUsd")}
    table = Table(box=box.SIMPLE_HEAD, header_style="dim", show_footer=len(made) > 1, footer_style="", padding=(0, 1), title_justify="left")
    table.title = Text("Results", style="bold")
    table.add_column("FrontierScore", justify="right", style="bold cyan", no_wrap=True)
    table.add_column("Task definition", footer=Text("Estimated value", style="dim", justify="right"), ratio=1)
    table.add_column("Estimated value", justify="right", no_wrap=True, footer=Text(cardimage.money(total), style="bold green"))
    for card in made:
        agent, criteria = card["agent"], len(card["task"]["acceptanceCriteria"])
        under = [agent["modelName"], agent["harnessName"]] + ([f"{criteria} acceptance criteria"] if criteria else [])
        # Titles can contain square brackets, which rich would read as markup.
        cell = Text(card["task"]["title"])
        cell.append("\n" + " · ".join(under), style="dim")
        if card.get("bounty"):
            # Why this one is worth more: buyers are looking for this kind of work.
            cell.append("\nBounty · " + card["bounty"]["title"], style="yellow")
        table.add_row(str(card["scores"]["frontierScore"]), cell, Text(cardimage.money(card["estimate"]), style="green"))
    console.print()
    console.print(table)


def _ask_to_send(count: int) -> bool:
    """The one question before anything is sent. Enter on the first row is a yes; backing out is a no.

    The same words whether the task definitions go to pittari.com or to the web app on this computer.
    """
    view = f"View {_plural(count, 'task card')}"
    typed = f"{view} in the pittari web app?"
    err.print()
    return picker.pick_one(err, [(view, ""), ("Not now", "")], title="View full task cards in the pittari web app?", typed=lambda: 0 if _confirm(typed) else 1) == 0


def _send_cards(cfg, made: list[dict], args, ask: bool) -> int:
    """Upload definitions and show the link that adds them to a profile. Asks first unless told not to."""
    send = made[: cards.MAX_UPLOAD]
    local = getattr(args, "local_preview", False)
    if len(made) > len(send) and not args.json:
        err.print(f"Only the top {len(send)} by FrontierScore are uploaded.")
    if ask and not _ask_to_send(len(send)):
        err.print("[dim]Kept on this computer. To add them later:[/dim] [bold]pittari continue[/bold]", highlight=False)
        return 0
    try:
        resp = client.create_local_card_claim(cfg, send) if local else client.upload_cards(cfg, send)
    except (client.ApiError, client.NetworkError) as e:
        err.print(f"[red]✗ Upload stopped[/red] [dim]·[/dim] {escape(str(e))}", highlight=False)
        err.print("[dim]Your task definitions are saved. To try again:[/dim] [bold]pittari continue[/bold]", highlight=False)
        return 1
    url = resp["claimUrl"]
    if args.json:
        print(json.dumps(resp, indent=2))
    else:
        if local:
            _step(f"Opened {_definitions(len(send))} on this computer")
        else:
            _step(f"Uploaded {_definitions(len(send))}")
        console.print("\n[bold]Sign in to add them to your profile[/bold]")
        # On a line of its own and never wrapped, so it can be clicked or copied whole.
        console.print(url, style="underline cyan", soft_wrap=True, highlight=False)
    if getattr(args, "open", False) or (_interactive() and not args.json):
        try:
            webbrowser.open(url)
        except Exception:
            pass
    return 0


def _choose_reviewer(args) -> str:
    """Which agent analyzes the sessions. One is only used when the person named it or picked it."""
    if args.review != "auto":
        return review.pick(args.review)
    found = review.available()
    if not found or not _interactive() or args.json:
        # No agent, or nobody to ask, so nothing leaves this machine.
        return review.RULES
    choices = [*found, review.RULES]
    options = [(_display(name), f"sends an outline to {review.PROVIDERS[name]}") for name in found]
    options.append(("Built-in rules", "nothing leaves your computer"))
    title = "Choose how to analyze your sessions"
    notes = (
        "An outline pairs each message you sent with one line on what the agent did and said next.",
        "Nothing goes to Pittari.",
    )
    err.print()
    picked = picker.pick_one(err, options, title=title, notes=notes, typed=lambda: _type_a_number(options, title, notes))
    if picked is None:
        raise KeyboardInterrupt  # backing out of the list stops the command: no answer is not a yes
    if choices[picked] == review.RULES:
        _step("Selected built-in rules", "analysis stays on this computer")
    else:
        _step(f"Selected {options[picked][0]}")
    return choices[picked]


def _type_a_number(options: list[tuple[str, str]], title: str, notes: tuple[str, ...]) -> int:
    """The same list where single key presses can't be read. Enter is the first row; the last row is built-in rules."""
    width = max(len(name) for name, _ in options)
    err.print(title)
    for number, (name, beside) in enumerate(options, 1):
        err.print(f"  [bold]{number}[/bold]  {name:<{width}}  [dim]{beside}[/dim]", highlight=False)
    for note in notes:
        err.print(f"[dim]{note}[/dim]")
    for _ in range(3):
        try:
            typed = err.input("Pick a number [bold]\\[1][/bold]: ").strip()
        except (EOFError, KeyboardInterrupt):
            err.print()
            break
        if not typed:
            return 0
        if typed.isdigit() and 1 <= int(typed) <= len(options):
            return int(typed) - 1
        err.print(f"Type a number from 1 to {len(options)}.")
    return len(options) - 1  # no answer, or three that aren't a choice, is not a yes


def cmd_cards(args) -> int:
    cfg = _load_cfg(args)
    cfg.include_files = False  # a definition is made from the session alone
    if args.limit < 1:
        raise ValueError("--limit must be at least 1.")
    if getattr(args, "local_preview", False) and not args.json:
        err.print("[black on yellow] LOCAL PREVIEW [/black on yellow] [dim]No upload to pittari.com.[/dim]")
    reviewer = _choose_reviewer(args)
    # A plain GET for the newest questions. Nothing is sent, and the copy in the CLI is the fallback.
    rub = rubric.load(lambda: client.fetch_rubric(cfg))
    if not args.json:
        _step(f"Rubric {rub.version}", "latest from pittari.com" if rub.source == rubric.LATEST else "bundled with this CLI")
    sink = cards.CardSink(limit=args.limit)
    res = _collect(cfg, args, sink=sink)
    chosen = sink.best()
    if not chosen:
        if args.json:
            print("[]")
        elif not res.sessions:
            _render_nothing_found()
        else:
            console.print("[yellow]No sessions with code changes found, so there's nothing to quote.[/yellow]")
        return 1
    if not args.json:
        _step(f"Read {_plural(sink.seen, 'session')}", f"{sink.eligible:,} had code changes")

    # Reviews are saved on this computer, so a later quote only reviews what is new.
    remembered = config.state_dir() / "reviews"
    if getattr(args, "fresh", False):
        review.forget(remembered)
    # How many get reviewed isn't known ahead: reviewing stops once a batch no longer changes what is kept.
    reviewed: list[dict] = []

    def count(card: dict) -> None:
        reviewed.append(card)
        bar.advance(task)

    columns = (SpinnerColumn(SPINNER), TextColumn("Analyzing sessions"), BarColumn(), TextColumn("{task.completed}"))
    with Progress(*columns, console=err, transient=True) as bar:
        task = bar.add_task("cards", total=None)
        made = cards.make(chosen, reviewer, limit=args.limit, on_card=count, rub=rub, remembered=remembered)
    review.forget(remembered, keep=review.REMEMBERED)
    folder = _cards_dir(cfg, args)
    cards.replace_all(made, folder, {c.facts.id: (c.facts.agent, c.facts.session_id) for c in chosen})

    if args.json:
        print(json.dumps(made, indent=2, ensure_ascii=False))
        return 0
    _step(f"Analyzed {_plural(len(reviewed), 'session')}", f"kept the top {len(made)}")
    _render_cards(made)
    console.print(f"Saved {_definitions(len(made))} as JSON in:")
    console.print(str(folder), style="cyan", soft_wrap=True, highlight=False)
    if args.no_upload:
        return 0
    if not (args.yes or _interactive()):
        console.print("\nTo add them to a profile on pittari.com: [bold cyan]pittari continue[/bold cyan]")
        return 0
    return _send_cards(cfg, made, args, ask=not args.yes)


def cmd_continue(args) -> int:
    cfg = _load_cfg(args)
    made = cards.load_all(_cards_dir(cfg, args))
    if not made:
        err.print("Nothing to upload yet. Run [bold]pittari[/bold] to get a quote first.")
        return 1
    ask = not (args.yes or args.local_preview)
    if ask and not (_interactive() and not args.json):
        err.print("[red]Upload stopped.[/red] Run `pittari continue --yes` to skip the question.")
        return 1
    if not args.json:
        _render_cards(made[: cards.MAX_UPLOAD])
    return _send_cards(cfg, made, args, ask=ask)


def cmd_link(args) -> int:
    last = client.load_last_upload()
    if not last:
        console.print("No upload yet. Run [bold]pittari continue[/bold] to add your task definitions to a profile.")
        return 1
    if args.json:
        print(json.dumps(last, indent=2))
    else:
        console.print(last["claimUrl"])
    return 0


def cmd_doctor(args) -> int:
    cfg = _load_cfg(args)
    table = Table(title=f"Pittari {__version__}", header_style="bold")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Details")

    git = shutil.which("git")
    table.add_row("git", "[green]found[/green]" if git else "[yellow]missing[/yellow]", git or "Without git, sessions cannot be linked to repos")
    table.add_row("Upload server", "", cfg.effective_api_url)
    reviewer = review.pick("auto")
    found = f"[green]{_display(reviewer)}[/green]" if reviewer != review.RULES else "[yellow]none found[/yellow]"
    table.add_row("Session reviewer", found, "The agent on your computer that analyzes your sessions")
    pending = client.find_resumable(cfg)
    if pending:
        table.add_row("Unfinished upload", "[yellow]waiting[/yellow]", "Run `pittari upload` to continue it")

    for name in cfg.agents:
        ad = adapters.get(name)
        try:
            cnt = sum(1 for _ in ad.discover())
            status = f"[green]{cnt:,} files[/green]" if cnt else "[dim]none found[/dim]"
        except OSError as e:
            status = f"[red]error: {escape(str(e))}[/red]"
        table.add_row(ad.display_name, status, getattr(ad, "notes", "") or "")
    console.print(table)
    return 0


def cmd_config(args) -> int:
    cfg = config.load()
    changed = False
    if args.api_url:
        cfg.api_url = args.api_url
        changed = True
    if args.web_url:
        cfg.web_url = args.web_url
        changed = True
    if args.out:
        cfg.output_dir = args.out
        changed = True
    if changed:
        p = config.save(cfg)
        console.print(f"[green]Saved config to {p}[/green]")
    else:
        console.print_json(json.dumps(cfg.__dict__, indent=2))
    return 0


def _add_source_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--tool", "--agent", dest="agent", action="append", help="Only read this tool (repeatable), e.g. claude-code, cursor")
    p.add_argument("--import-file", action="append", help="Include a named chat export, ZIP or JSON (repeat for more)")
    p.add_argument("--no-files", action="store_true", help="Skip files from projects with no repo remote")
    p.add_argument(
        "--import-format",
        "--import-agent",
        dest="import_agent",
        default="chatgpt",
        help="Format of --import-file: chatgpt, claude-export or generic (default: chatgpt)",
    )


def _add_project_flags(p: argparse.ArgumentParser) -> None:
    what = "a name, owner/repo, folder or id from `pittari scan`"
    p.add_argument("--exclude", action="append", metavar="PROJECT", help=f"Leave this project out (repeatable): {what}")
    p.add_argument("--only", action="append", metavar="PROJECT", help="Include only this project (repeatable)")
    p.add_argument("--chats", action="store_true", help="Include chats exported from ChatGPT or Claude")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="pittari",
        description="Analyze your past AI coding sessions on your computer and get a quote for what they could be worth as RL tasks.",
        epilog="Run `pittari` to get your quote.",
    )
    ap.add_argument("--version", action="version", version=f"pittari {__version__}")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("quote", help="Get a quote for the RL tasks in your sessions")
    _add_source_flags(p)
    p.add_argument("--limit", type=int, default=5, help="Keep up to this many task definitions (default: 5)")
    p.add_argument("--review", default="auto", help=f"Session reviewer: auto, {', '.join(review.REVIEWERS)}, or none for built-in rules")
    p.add_argument("--fresh", action="store_true", help="Delete saved replies and review every session again")
    p.add_argument("--out", help="Folder to save the JSON in")
    p.add_argument("--yes", "-y", action="store_true", help="Upload the task definitions without asking first")
    p.add_argument("--no-upload", action="store_true", help="Skip the upload without asking")
    p.add_argument("--api-url", help=argparse.SUPPRESS)
    p.add_argument("--web-url", help=argparse.SUPPRESS)
    # For trying the whole flow against a web app on this machine.
    p.add_argument("--local-preview", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--json", action="store_true", help="Print the task definitions as JSON and skip the upload")
    p.set_defaults(fn=cmd_cards)

    p = sub.add_parser("continue", help="Add your task definitions to a profile on pittari.com. Only the JSON is uploaded.")
    p.add_argument("--yes", "-y", action="store_true", help="Upload without asking first")
    p.add_argument("--out", help="Folder the JSON was saved in")
    p.add_argument("--api-url", help="Upload server to use")
    p.add_argument("--web-url", help="Web app URL for --local-preview")
    p.add_argument("--local-preview", action="store_true", help="Upload nothing; make a preview link for your local web app")
    p.add_argument("--open", action="store_true", help="Open the link in your browser")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_continue)

    p = sub.add_parser("scan", help="List the tools and projects found. Uploads nothing.")
    _add_source_flags(p)
    p.add_argument("--json", action="store_true", help="Print the summary as JSON")
    p.set_defaults(fn=cmd_scan)

    p = sub.add_parser("inspect", help="List the largest sessions found. Uploads nothing.")
    _add_source_flags(p)
    p.add_argument("--limit", type=int, default=15)
    p.set_defaults(fn=cmd_inspect)

    p = sub.add_parser("check", help="Check your work against a buyer's request. Nothing goes to Pittari")
    p.add_argument("request", metavar="REQUEST", help="The request's id: rq_…")
    _add_source_flags(p)
    p.add_argument("--review", default="auto", help=f"Agent that checks the criteria: auto, {', '.join(review.REVIEWERS)}")
    p.add_argument("--tasks", metavar="FOLDER", help="Folder the task definitions were saved in")
    p.add_argument("--no-pull-requests", action="store_true", help="Leave out pull requests, if you go on to upload")
    p.add_argument("--api-url", help=argparse.SUPPRESS)
    p.add_argument("--json", action="store_true", help="Print the result as JSON and skip the upload")
    p.set_defaults(fn=cmd_check)

    p = sub.add_parser("upload", help="Upload task definitions with their sessions, git history and pull requests, so Pittari can verify them")
    _add_source_flags(p)
    p.add_argument("--request", metavar="REQUEST", help="Upload the task a buyer asked for and wait for Pittari's result: rq_…")
    p.add_argument("--task", action="append", metavar="ID", help="Upload only this task definition (repeatable)")
    p.add_argument("--tasks", metavar="FOLDER", help="Folder the task definitions were saved in")
    p.add_argument("--no-pull-requests", action="store_true", help="Leave out pull requests")
    p.add_argument("--yes", "-y", action="store_true", help="Upload without asking first")
    p.add_argument("--fresh", action="store_true", help="Ignore an unfinished upload and start over")
    p.add_argument("--out", help="Keep the bundle at this path, even if you cancel")
    p.add_argument("--api-url", help="Upload server to use")
    p.add_argument("--web-url", help="Web app URL for --local-preview")
    p.add_argument("--local-preview", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--open", action="store_true", help="Open the link in your browser")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_upload)

    # Saving a bundle to disk is for looking at what an upload holds. It stays out of sight.
    if os.environ.get("PITTARI_VERIFY") == "1":
        p = sub.add_parser("package", help="Save a bundle of your sessions to disk. Uploads nothing.")
        _add_source_flags(p)
        _add_project_flags(p)
        p.add_argument("--out", help="Where to write the .pittari.tar.zst bundle")
        p.add_argument("--json", action="store_true")
        p.set_defaults(fn=cmd_package)

    p = sub.add_parser("link", help="Show the link from your last upload")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_link)

    p = sub.add_parser("doctor", help="Show which AI tools were found on this machine")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("config", help="Show or change settings")
    p.add_argument("--api-url")
    p.add_argument("--web-url")
    p.add_argument("--out")
    p.set_defaults(fn=cmd_config)
    return ap


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["cards"]:
        argv[0] = "quote"  # the command's earlier name
    args = parser.parse_args(argv)
    if args.cmd is None:
        # No command: a person gets their quote, a script or agent gets the list and what to run next.
        args = parser.parse_args(["quote"] if _interactive() else ["scan"])
    try:
        return args.fn(args)
    except (ValueError, FileNotFoundError) as e:
        # An unknown tool or project name, or a missing --import-file.
        err.print(f"[red]{escape(str(e))}[/red]")
        return 2
    except KeyboardInterrupt:
        err.print("\nStopped.")
        return 130
