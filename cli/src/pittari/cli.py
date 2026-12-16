"""Pittari command-line interface."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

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


class Tips:
    """Short lines shown one at a time under a progress bar while the person waits: each is typed out, stays, then fades."""

    SHOW_S = 5.0
    TYPE_S = 0.6
    FADE = ((0.45, "grey50"), (0.3, "grey35"), (0.15, "grey23"))  # seconds left -> colour

    def __init__(self, lines: list[str], clock: Callable[[], float] = time.monotonic) -> None:
        self.lines = lines
        self._clock = clock
        self._started = clock()

    def __rich__(self) -> Text:
        if not self.lines:
            return Text("")
        at = self._clock() - self._started
        line = self.lines[int(at // self.SHOW_S) % len(self.lines)]
        t = at % self.SHOW_S
        typing = t < self.TYPE_S and (len(self.lines) > 1 or at < self.SHOW_S)
        style = "grey62"
        if len(self.lines) > 1:
            for left, colour in self.FADE:
                if self.SHOW_S - t <= left:
                    style = colour
        shown = line[: max(1, round(len(line) * t / self.TYPE_S))] if typing else line
        return Text("  " + shown + ("▍" if typing else ""), style=style, no_wrap=True, overflow="ellipsis")


class _Progress(Progress):
    """A progress bar with a line of `Tips` under it."""

    def __init__(self, *columns, tips: Tips | None = None, **kwargs) -> None:
        self._tips = tips
        super().__init__(*columns, **kwargs)

    def get_renderables(self):
        yield self.make_tasks_table(self.tasks)
        if self._tips and self._tips.lines:
            yield self._tips


class ScanProgress:
    """A progress bar for reading sessions: tool being read, sessions found, time left."""

    def __init__(self, tips: Tips | None = None) -> None:
        self._progress = _Progress(
            SpinnerColumn(SPINNER),
            TextColumn("{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            TextColumn("[dim]{task.fields[sessions]:,} sessions"),
            TimeRemainingColumn(),
            TextColumn("[dim]left"),
            console=err,
            transient=True,
            tips=tips,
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


def _collect(cfg, args, sink=None, tips: Tips | None = None) -> collector.CollectionResult:
    """Find and read sessions, with a spinner while finding and a bar while reading."""
    imports = [(args.import_agent, Path(p).expanduser()) for p in (getattr(args, "import_file", None) or [])]
    with err.status("Finding sessions", spinner=SPINNER):
        items = collector.plan(cfg, _agents(args), imports)
    with ScanProgress(tips) as progress:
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


def _upload_with_progress(cfg, art: packager.BundleArtifact, name: str = "", request_id: str | None = None, sign_in: str | None = None) -> dict:
    with Progress(
        TextColumn(f"Uploading {escape(name)}" if name else "Uploading"),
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
            cfg,
            art,
            on_progress=lambda done, total: progress.update(task, completed=done, total=total),
            request_id=request_id,
            sign_in=sign_in,
        )


_REMOVED = "We remove {what} on your computer before upload."
WARNING = _REMOVED.format(what="recognized secrets")


def _secrets_line(res: collector.CollectionResult) -> str:
    return f"Secrets found: {res.secrets_found:,}. {_REMOVED.format(what='them')}"


def _upload_notice(host: str) -> str:
    """Said at the point of upload: who can see it, and what the person answers for."""
    return (
        f"Uploads to {host} are private to Pittari. A buyer gets a task's sessions and code only if you accept their offer for that task and they pay.\n"
        "Secrets the CLI recognizes are removed on your computer first. It can miss some. Only upload work you're authorized to share."
    )


def _confirm(question: str) -> bool:
    try:
        return err.input(f"{question} [bold]\\[y/N][/bold] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        err.print()
        return False


def _count(n: int | None) -> str:
    return "–" if n is None else f"{n:,}"


@dataclass
class _Upload:
    """One bundle: a repo's task definitions with their sessions and code, or one task that had no repo."""

    name: str
    art: packager.BundleArtifact
    prepared: taskupload.Prepared | None = None  # None for an upload left unfinished by an earlier run
    resp: dict | None = None  # the server's reply; None when nothing was sent
    resumed: bool = False

    @property
    def task_ids(self) -> list[str]:
        return [t["id"] for t in self.art.manifest.get("tasks") or [] if isinstance(t.get("id"), str)]

    @property
    def secrets(self) -> int:
        """Secrets taken out of everything in the bundle: sessions, files, git history, uncommitted changes and pull requests."""
        m = self.art.manifest
        history = sum(int(c.get("secretsRemovedFromHistory") or 0) for c in m.get("code") or [])
        return int(m.get("secretsRemoved") or 0) + int(m.get("secretsRemovedFromCode") or 0) + history


def _render_tasks(sent: list[_Upload], title: str) -> None:
    """One row per task definition: what went with it."""
    rows = [t for up in sent if up.prepared for t in up.prepared.tasks]
    if not rows:
        return
    table = Table(box=box.SIMPLE_HEAD, header_style="dim", padding=(0, 1), title_justify="left")
    table.title = Text(f"{title} · {_size(sum(up.art.size_bytes for up in sent))}", style="bold")
    table.add_column("Task definition", ratio=1)
    for name in ("Sessions", "Commits", "Pull requests"):
        table.add_column(name, justify="right", no_wrap=True)
    for t in rows:
        commits = len(t.code.commits) if t.code else None
        table.add_row(Text(t.card["task"]["title"]), str(1 + t.subagents), _count(commits), _count(None if t.pulls is None else len(t.pulls)))
    console.print()
    console.print(table)
    if not all(up.prepared.pulls_checked for up in sent if up.prepared):
        err.print("[dim]Pull requests are read with the gh command. Install it and run `gh auth login` to include them.[/dim]")


def _history_left_out(prepared: taskupload.Prepared) -> None:
    """Say which repos go without their git history, and why. A history never goes with a secret still in it."""
    why = {gitdata.HAS_SECRETS: "its secrets couldn't be removed", gitdata.TOO_LARGE: "too large to remove secrets from"}
    for repo in prepared.repos:
        if repo.left_out:
            err.print(f"[yellow]![/yellow] Git history of [bold]{escape(repo.name)}[/bold] left out [dim]· {why[repo.left_out]}[/dim]", highlight=False)


def _pack_part(
    res: collector.CollectionResult,
    writer: packager.TraceBundleWriter,
    out: Path,
    keys: set[tuple[str, str]],
    extra: dict[str, Path],
    manifest_extra: dict,
    name: str,
) -> packager.BundleArtifact:
    """Write one bundle from the sessions already read: those in `keys`, with their code and files."""
    total = sum(f.size for p in res.projects for f in p.get("files") or [])
    if not total:
        with err.status(f"Packing {escape(name)}", spinner=SPINNER):
            return writer.part(res, out, keys, None, extra, manifest_extra)
    with Progress(TextColumn("{task.description}"), BarColumn(), TaskProgressColumn(), console=err, transient=True) as progress:
        task = progress.add_task(f"Removing secrets from {escape(name)}", total=total)
        left = total

        def on_file(size: int) -> None:
            nonlocal left
            left -= size
            progress.update(task, advance=size, description=f"Packing {escape(name)}" if left <= 0 else None)

        art = writer.part(res, out, keys, on_file, extra, manifest_extra)
    if art.files_left_out:
        err.print(f"Left out {_plural(art.files_left_out, 'file')} we couldn't check for secrets.")
    return art


def _bundle_path(cfg, args, request_id: str | None, key: str, n: int) -> Path:
    """Where a bundle is written before it is sent. Each has its own name, so one never replaces another's unfinished upload."""
    if args.out:
        out = Path(args.out).expanduser().resolve()
        return out if n == 0 else out.with_name(f"{n + 1}-{out.name}")
    if request_id:
        return cfg.out / f"request-{request_id}.pittari.tar.zst"
    return cfg.out / f"upload-{key[:16]}.pittari.tar.zst"


def _packed(cfg, args, saved: list[dict], request_id: str | None) -> Iterator[_Upload]:
    """Read the sessions of these task definitions once, then pack each repo's as it is ready.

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
        with_pulls = not args.no_pull_requests and pulls.available()
        for n, tasks in enumerate(taskupload.groups(found)):
            work = folder / str(n)
            with err.status("Reading git history", spinner=SPINNER) as status:
                prepared = taskupload.read_code(tasks, work, with_pulls, on_step=lambda text: status.update(escape(text)), to_head=bool(request_id))
            repo = prepared.repos[0] if prepared.repos else None
            name = repo.name if repo else tasks[0].card["task"]["title"]
            keys = sink.keys_of(tasks)
            part = collector.select_sessions(res, keys)
            # A repo's files go in its history, so only projects with no repo send working files.
            roots = {r.root for r in prepared.repos}
            for p in part.projects:
                if p.get("path") in roots:
                    p["files"] = []
            out = _bundle_path(cfg, args, request_id, repo.fingerprint if repo else tasks[0].id, n)
            art = _pack_part(part, writer, out, keys, taskupload.files(prepared, work), taskupload.manifest(prepared, request_id), name)
            shutil.rmtree(work, ignore_errors=True)
            yield _Upload(name, art, prepared)
    finally:
        writer.abort()
        shutil.rmtree(folder, ignore_errors=True)


def _sign_in(cfg, args) -> dict | None:
    """The account uploads go to: the sign-in kept on this computer, or a new one made on the web.

    Returns `{"token", "name"}`, or None after saying why nobody is signed in.
    """

    def done(held: dict) -> dict:
        if not args.json:
            _step(f"Signed in as {escape(held['name'])}" if held["name"] else "Signed in")
        return held

    try:
        held = client.signed_in_as(cfg)
        if held:
            return done(held)
        started = client.start_sign_in(cfg)
    except (client.ApiError, client.NetworkError) as e:
        err.print(f"[red]✗[/red] {escape(str(e))}", highlight=False)
        return None
    err.print("[bold]Sign in to upload[/bold]")
    # On a line of its own and never wrapped, so it can be clicked or copied whole.
    err.print(started["url"], style="underline cyan", soft_wrap=True, highlight=False)
    err.print(f"[dim]Code[/dim] [bold]{client.short_code(started['code'])}[/bold]", highlight=False)
    if args.open or (_interactive() and not args.json):
        try:
            webbrowser.open(started["url"])
        except Exception:
            pass
    try:
        with err.status("Waiting for approval in your browser", spinner=SPINNER):
            held = client.wait_for_sign_in(cfg, started)
    except client.ApiError:
        held = None  # the link ran out, or was used
    if not held:
        err.print("[red]✗[/red] Sign-in timed out [dim]· run pittari upload again for a new link[/dim]", highlight=False)
        return None
    return done(held)


def _send(cfg, up: _Upload, request_id: str | None, account: dict | None, again: str) -> int:
    """Send one bundle. Returns 0 once it is whole at Pittari; otherwise says what stopped it and how to go on."""
    try:
        up.resp = _upload_with_progress(cfg, up.art, up.name, request_id, account["token"] if account else None)
    except KeyboardInterrupt:
        err.print(f"\nUpload paused. Run [bold]{again}[/bold] again to continue where it stopped.")
        return 130
    except client.ApiError as e:
        if e.status == 401 and account:
            client.forget_sign_in(cfg)
            err.print(f"[red]✗[/red] Signed out [dim]· run {again} again to sign in[/dim]", highlight=False)
            return 1
        err.print(f"[red]Upload stopped:[/red] {escape(str(e))}")
        err.print(f"Run [bold]{again}[/bold] again to continue where it stopped.")
        return 1
    except client.NetworkError as e:
        err.print(f"[red]Upload stopped:[/red] {escape(str(e))}")
        err.print(f"Run [bold]{again}[/bold] again to continue where it stopped.")
        return 1
    return 0


def _tasks_dir(cfg, args) -> Path:
    return _cards_dir(cfg, argparse.Namespace(out=args.tasks))


def cmd_upload(args) -> int:
    cfg = _load_cfg(args)
    # A local preview sends nothing, so there is no server to name and nobody to sign in.
    local = args.local_preview
    host = "" if local else urllib.parse.urlsplit(cfg.effective_api_url).netloc
    request_id = getattr(args, "request", None)
    if request_id and local:
        raise ValueError("--request can't be used with --local-preview.")
    if request_id and args.task:
        raise ValueError("--request already picks the task. Remove --task.")
    # `pittari check` has already read the request and said who sees the upload.
    req = getattr(args, "fetched", None)
    if request_id and req is None:
        req = _request(cfg, request_id)
        if req is None:
            return 1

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

    if host and not args.json and not getattr(args, "asked", False):
        err.print(_upload_notice(host) + "\n")
    # An upload for a buyer's request goes to the task's owner. Any other goes to whoever is signed in.
    account = None
    if not local and not request_id:
        account = _sign_in(cfg, args)
        if account is None:
            return 1

    again = f"pittari upload --request {request_id}" if request_id else "pittari upload"
    keep_bundle = bool(args.out) or local
    sent: list[_Upload] = []

    def went(up: _Upload) -> None:
        if not request_id:
            client.note_uploaded(cfg, up.art.manifest)
        if not keep_bundle:
            up.art.path.unlink(missing_ok=True)
        sent.append(up)
        if not (args.json or request_id):
            detail = [_definitions(len(up.task_ids)), _size(up.art.size_bytes)]
            if up.secrets:
                detail.append(f"{_plural(up.secrets, 'secret')} removed")
            _step(f"Uploaded {escape(up.name)}", " · ".join(detail))

    # What an earlier run left unfinished goes first, from where it stopped.
    if not local and not args.fresh:
        for state in client.unfinished(cfg):
            with err.status("Checking the unfinished upload", spinner=SPINNER):
                art = client.artifact_for(state)
            if art is None:
                client.clear_state(state)
                continue
            up = _Upload("the unfinished upload", art, resumed=True)
            if (art.manifest.get("request") or None) != request_id or not set(up.task_ids) & {c["id"] for c in saved}:
                continue  # an unfinished upload of something else; it stays where it is
            pct = 100 * state.done_bytes // max(state.size_bytes, 1)
            err.print(f"Continuing your unfinished upload ({pct}% already sent). Use --fresh to start over.")
            code = _send(cfg, up, request_id, account, again)
            if code:
                return code
            went(up)
            saved = [c for c in saved if c["id"] not in set(up.task_ids)]

    # What already went isn't sent twice, unless it is asked for by name.
    already: list[dict] = []
    if account and not (args.fresh or args.task):
        gone = client.uploaded(cfg)
        already = [c for c in saved if c.get("fingerprint") and gone.get(c["id"]) == c.get("fingerprint")]
        saved = [c for c in saved if c not in already]
        if already and not args.json:
            _step(f"Already uploaded {_definitions(len(already))}", "pittari upload --fresh sends everything again")

    for up in _packed(cfg, args, saved, request_id) if saved else ():
        if not args.json:
            _history_left_out(up.prepared)
        if local:
            sent.append(up)
            continue
        code = _send(cfg, up, request_id, account, again)
        if code:
            return code
        went(up)

    if not sent:
        if already:
            if args.json:
                print(json.dumps({"uploads": [], "taskCount": 0, "alreadyUploaded": [c["id"] for c in already]}, indent=2))
            return 0
        err.print("Nothing was uploaded.")
        return 1

    if request_id:
        # One task, one bundle: wait for Pittari's check of it.
        [up] = sent[:1]
        token = up.resp.pop("uploadToken", None)
        return _finish_request_upload(cfg, args, up.art, up.resp, token, req, up.resumed)

    count = sum(len(up.task_ids) for up in sent)
    if local:
        if args.json:
            bundles = [{"path": str(up.art.path), "bundleSha256": up.art.sha256, "sizeBytes": up.art.size_bytes, "taskIds": up.task_ids} for up in sent]
            print(json.dumps({"bundles": bundles, "taskCount": count, "next": "Nothing was sent. Run `pittari upload` to upload."}, indent=2))
            return 0
        _render_tasks(sent, "Packed")
        _step(f"Packed {_definitions(count)}", "nothing was sent")
        for up in sent:
            console.print(str(up.art.path), style="cyan", soft_wrap=True, highlight=False)
        return 0

    # Pittari checks an upload once it has an owner. Whatever it has found by now is shown; nothing waits for it.
    checks = [(up, _verification_now(cfg, up.resp, up.resp.pop("uploadToken", None))) for up in sent]
    if args.json:
        uploads = [
            {
                "uploadId": up.resp.get("uploadId"),
                "listingId": up.resp.get("listingId"),
                "bundleSha256": up.art.sha256,
                "sizeBytes": up.art.size_bytes,
                "taskIds": up.task_ids,
                "resumed": up.resumed,
                "verification": found,
            }
            for up, found in checks
        ]
        print(json.dumps({"uploads": uploads, "taskCount": count, "alreadyUploaded": [c["id"] for c in already]}, indent=2))
        return 0
    _render_tasks(sent, "Uploaded")
    titles = _titles(cfg, args, None)
    waiting = False
    for _, found in checks:
        if found and found.get("status") in client.VERIFY_FINISHED:
            _render_verification(found, titles, None)
        elif found:
            waiting = True
    if waiting:
        err.print(STILL_VERIFYING, highlight=False)
    return 0


def cmd_logout(args) -> int:
    cfg = _load_cfg(args)
    if client.sign_out(cfg):
        _step("Signed out")
    else:
        err.print("Not signed in.")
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
    options = [(_display(name), f"uses your {review.PROVIDERS[name]} account's default settings") for name in found]
    options.append(("Built-in rules", "faster, but less accurate"))
    title = "Choose how to analyze your sessions"
    notes = ("Nothing goes to Pittari.",)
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
    # Said while the person waits. Each is only shown when it is true of this quote.
    waiting = ["No data is sent to Pittari."]
    if rub.source == rubric.LATEST:
        waiting.append("Quotes are based on rubrics and bounties fetched from pittari.com.")
    if reviewer != review.RULES:
        waiting.append("Scoring is done by your own coding agent.")
    tips = None if args.json else Tips(waiting)
    sink = cards.CardSink(limit=args.limit)
    res = _collect(cfg, args, sink=sink, tips=tips)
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
    with _Progress(*columns, console=err, transient=True, tips=tips) as bar:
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
    # Uploading no longer asks first. The flag stays so scripts that pass it keep working.
    p.add_argument("--yes", "-y", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--fresh", action="store_true", help="Upload everything again, and don't resume an unfinished upload")
    p.add_argument("--out", help="Keep the bundle at this path")
    p.add_argument("--api-url", help="Upload server to use")
    p.add_argument("--web-url", help=argparse.SUPPRESS)
    # Packs everything and sends nothing, to look at what an upload would hold.
    p.add_argument("--local-preview", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--open", action="store_true", help="Open the link in your browser")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_upload)

    p = sub.add_parser("logout", help="Sign out on this computer")
    p.add_argument("--api-url", help=argparse.SUPPRESS)
    p.set_defaults(fn=cmd_logout)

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
