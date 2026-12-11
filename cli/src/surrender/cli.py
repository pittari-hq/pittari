"""surrender.AI command-line interface."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import urllib.parse
import webbrowser
from pathlib import Path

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

from . import __version__, adapters, client, collector, config, packager, picker, projects

console = Console()
# Progress and prompts go to stderr so `--json` output on stdout stays clean.
err = Console(stderr=True)


def _load_cfg(args) -> config.Config:
    cfg = config.load()
    if getattr(args, "api_url", None):
        cfg.api_url = args.api_url
    if getattr(args, "web_url", None):
        cfg.web_url = args.web_url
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
    """The coding agents used in a project, most used first, in names short enough for a table."""
    return ", ".join(_display(a).removeprefix("OpenAI ").removesuffix(" CLI") for a in project["agents_used"])


def _tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.0f}K"
    return str(n)


def _size(n: int) -> str:
    return f"{n / 1_048_576:.1f} MB" if n >= 1_048_576 else f"{max(n, 1) / 1024:.0f} KB"


class ScanProgress:
    """A progress bar for reading sessions: tool being read, sessions found, time left."""

    def __init__(self) -> None:
        self._progress = Progress(
            SpinnerColumn(),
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
    with err.status("Finding sessions"):
        items = collector.plan(cfg, _agents(args), imports)
    with ScanProgress() as progress:
        return collector.collect_all(cfg, _agents(args), sink=sink, progress=progress, items=items)


def _plural(n: int, word: str) -> str:
    return f"{n:,} {word}" if n == 1 else f"{n:,} {word}s"


def _tools_found(res: collector.CollectionResult) -> list[str]:
    """Tool names that have sessions, most sessions first."""
    counts = res.agent_counts
    return [name for name in sorted(counts, key=counts.get, reverse=True) if counts[name]]  # type: ignore[arg-type]


def _github(project: dict) -> str:
    """surrender.AI reads repos from GitHub only, so only these projects can become tasks."""
    return "Yes" if project["on_github"] else "No"


# How a project is shown, in `surrender scan` and in the list to choose from.
PROJECT_COLUMNS = ("Project", "Where", "Agent", "Sessions", "Tokens", "On GitHub")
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
        _github(p),
    )
    return picker.Item(p["id"], cells)


def _render_nothing_found() -> None:
    console.print("[yellow]No AI coding sessions found on this machine.[/yellow]")
    console.print("Run [bold]surrender doctor[/bold] to see which tools were checked.")
    console.print("To add an exported chat file: [bold]surrender upload --import-file conversations.json[/bold]")


def _render_summary(res: collector.CollectionResult) -> None:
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

    if res.secrets_found:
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
    # `id` or `name` is what `surrender upload --exclude` takes.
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
            "tools": p["agents_used"],
        }
        for p in res.projects
    ]
    return out


def _chosen_projects(res: collector.CollectionResult, args) -> set[str] | None:
    """The project ids named by --only / --exclude, or None when neither was given."""
    only, exclude = getattr(args, "only", None), getattr(args, "exclude", None)
    if only and exclude:
        raise ValueError("Use --only or --exclude, not both.")
    if only:
        return projects.resolve(res.projects, only)
    if exclude:
        return {p["id"] for p in res.projects} - projects.resolve(res.projects, exclude)
    return None


def _pick_projects(res: collector.CollectionResult, host: str) -> set[str] | None:
    """Let the person untick projects. Returns the ids to upload, or None if they quit."""
    by_id = {p["id"]: p for p in res.projects}
    items = [_project_item(p) for p in res.projects]

    def sessions(chosen: set[str]) -> str:
        picked = [by_id[i] for i in chosen]
        return _plural(sum(p["session_count"] for p in picked), "session")

    def footer(chosen: set[str]) -> str:
        to = f" to {escape(host)}" if host else ""
        return f"[bold]{sessions(chosen)}[/bold] from {len(chosen)} of {_plural(len(items), 'project')}{to}"

    def question(chosen: set[str]) -> str:
        return f"Upload {sessions(chosen)} from {_plural(len(chosen), 'project')}?"

    return picker.choose(
        err,
        items,
        title="Projects to upload",
        columns=PROJECT_COLUMNS,
        numeric=NUMBER_COLUMNS,
        squeeze=WHERE_COLUMN,
        footer=footer,
        question=question,
        accept="upload",
    )


def cmd_scan(args) -> int:
    cfg = _load_cfg(args)
    res = _collect(cfg, args)
    if args.json:
        print(json.dumps(_summary_json(res), indent=2))
        return 0
    _render_summary(res)
    if res.sessions:
        console.print("\nNothing was uploaded. To upload:")
        rows = [
            ("surrender upload --yes", "every project above"),
            ("surrender upload --yes --exclude NAME", "all but NAME (repeat --exclude to leave out more)"),
        ]
        # Choosing from a list takes a keyboard, so a script or agent isn't offered it.
        if console.is_terminal:
            rows.insert(0, ("surrender", "choose projects from a list"))
        for command, what in rows:
            console.print(f"  [bold cyan]{command:<37}[/bold cyan][dim]{what}[/dim]", soft_wrap=True)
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
    res: collector.CollectionResult, writer: packager.TraceBundleWriter, out: Path, chosen: set[str] | None
) -> tuple[collector.CollectionResult, packager.BundleArtifact]:
    """Write the bundle, with only the chosen projects when some were left out."""
    keep = None
    if chosen is not None and chosen != {p["id"] for p in res.projects}:
        res = collector.select(res, chosen)
        keep = collector.session_keys(res)
    with err.status("Packing sessions"):
        return res, writer.finish(res, out, keep)


def cmd_package(args) -> int:
    cfg = _load_cfg(args)
    out = Path(args.out).expanduser().resolve() if args.out else (cfg.out / "sessions.surrender.tar.zst")
    res, writer = _read_sessions(cfg, args)
    try:
        chosen = _chosen_projects(res, args)
    except ValueError:
        writer.abort()
        raise
    if not res.sessions or chosen == set():
        writer.abort()
        _render_summary(res)
        return 1
    res, art = _pack(res, writer, out, chosen)
    if args.json:
        print(json.dumps({"path": str(art.path), "sha256": art.sha256, "sizeBytes": art.size_bytes, "manifest": art.manifest}, indent=2))
    else:
        _render_summary(res)
        console.print(f"\n[green]Bundle written:[/green] {art.path} ({_size(art.size_bytes)})")
    return 0


def _upload_with_progress(cfg, art: packager.BundleArtifact) -> dict:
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
        return client.upload_trace_bundle(cfg, art, on_progress=lambda done, total: progress.update(task, completed=done, total=total))


_REMOVED = "We remove {what} on your computer before upload."
WARNING = _REMOVED.format(what="recognized secrets")


def _secrets_line(res: collector.CollectionResult) -> str:
    return f"Secrets found: {res.secrets_found:,}. {_REMOVED.format(what='them')}"


def _upload_notice(host: str, res: collector.CollectionResult) -> str:
    text = f"\nUploads go to {host}.\n{_secrets_line(res) if res.secrets_found else WARNING}"
    text += (
        " Only upload projects you're authorized to share. "
        "Get written permission before uploading employer or client work."
    )
    return text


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


def cmd_upload(args) -> int:
    cfg = _load_cfg(args)
    # A local preview sends nothing, so there is no server to name and no warning to give.
    host = "" if args.local_preview else urllib.parse.urlsplit(cfg.effective_api_url).netloc
    interactive = _interactive() and not args.json

    art: packager.BundleArtifact | None = None
    resumed = False
    if not args.local_preview and not args.fresh:
        state = client.find_resumable(cfg)
        if state:
            with err.status("Checking the unfinished upload"):
                art = client.artifact_for(state)
            if art:
                resumed = True
                pct = 100 * state.done_bytes // max(state.size_bytes, 1)
                err.print(f"Continuing your unfinished upload ({pct}% already sent). Use --fresh to start over.")
            else:
                client.clear_state(state)

    keep_bundle = bool(args.out) or args.local_preview
    if art is None:
        out = Path(args.out).expanduser().resolve() if args.out else (cfg.out / "upload.surrender.tar.zst")
        res, writer = _read_sessions(cfg, args)
        try:
            if not res.sessions and not args.allow_empty:
                if not args.json:
                    _render_nothing_found()
                return 1
            chosen = _chosen_projects(res, args)
            if chosen == set():
                raise ValueError("No projects selected, so nothing was uploaded.")

            # A person at the keyboard who gave no flags picks projects from a list.
            asked = False
            if chosen is None and interactive and not args.yes and res.projects:
                err.print(
                    f"Found [bold]{_plural(len(res.sessions), 'session')}[/bold] "
                    f"from {_and([_display(t) for t in _tools_found(res)])}."
                )
                if host:
                    err.print(_upload_notice(host, res))
                err.print()
                chosen = _pick_projects(res, host)
                if chosen is None:
                    err.print("Nothing was uploaded.")
                    return 1
                asked = True
                left_out = len(res.projects) - len(chosen)
                if left_out:
                    err.print(f"Leaving out {_plural(left_out, 'project')}.")

            res, art = _pack(res, writer, out, chosen)
        finally:
            writer.abort()  # clears the working files; the finished bundle is elsewhere

        if not args.json and not asked:
            _render_summary(res)
        if not args.local_preview and not args.yes and not asked:
            if not interactive:
                _discard(art, keep_bundle)
                err.print("[red]Upload stopped.[/red] Choose projects in a terminal, or run `surrender upload --yes` to skip the prompt.")
                return 1
            err.print(_upload_notice(host, res))
            if not _confirm(f"Upload {_plural(len(res.sessions), 'session')} ({_size(art.size_bytes)})?"):
                _discard(art, keep_bundle)
                kept = f" The bundle is at {art.path}" if keep_bundle else ""
                err.print(f"Upload canceled. Nothing was sent.{kept}")
                return 1
        elif not args.local_preview and not args.json and not asked:
            err.print(_upload_notice(host, res))

    if args.local_preview:
        resp = client.create_local_preview_claim(cfg, art)
    else:
        try:
            resp = _upload_with_progress(cfg, art)
        except KeyboardInterrupt:
            err.print("\nUpload paused. Run [bold]surrender upload[/bold] again to continue where it stopped.")
            return 130
        except (client.ApiError, client.NetworkError) as e:
            err.print(f"[red]Upload stopped:[/red] {escape(str(e))}")
            err.print("Run [bold]surrender upload[/bold] again to continue where it stopped.")
            return 1
        if not keep_bundle:
            art.path.unlink(missing_ok=True)

    url = resp["claimUrl"]
    if args.json:
        result = {**resp, "bundleSha256": art.sha256, "resumed": resumed, "next": "Open claimUrl in a browser to continue setup."}
        print(json.dumps(result, indent=2))
    else:
        done = "Link ready." if args.local_preview else "Upload complete."
        console.print(f"\n[bold green]{done}[/bold green] Continue setup in your browser:")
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
    return 0


def cmd_link(args) -> int:
    last = client.load_last_upload()
    if not last:
        console.print("No upload yet. Run [bold]surrender upload[/bold].")
        return 1
    if args.json:
        print(json.dumps(last, indent=2))
    else:
        console.print(last["claimUrl"])
    return 0


def cmd_doctor(args) -> int:
    cfg = _load_cfg(args)
    table = Table(title=f"surrender.AI {__version__}", header_style="bold")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Details")

    git = shutil.which("git")
    table.add_row("git", "[green]found[/green]" if git else "[yellow]missing[/yellow]", git or "Without git, sessions cannot be linked to repos")
    table.add_row("Upload server", "", cfg.effective_api_url)
    pending = client.find_resumable(cfg)
    if pending:
        table.add_row("Unfinished upload", "[yellow]waiting[/yellow]", "Run `surrender upload` to continue it")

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
    p.add_argument("--import-file", action="append", help="Also read an exported chat file (repeatable)")
    p.add_argument(
        "--import-format",
        "--import-agent",
        dest="import_agent",
        default="chatgpt",
        help="Format of --import-file: chatgpt, claude-export or generic (default: chatgpt)",
    )


def _add_project_flags(p: argparse.ArgumentParser) -> None:
    what = "a name, owner/repo, folder or id from `surrender scan`"
    p.add_argument("--exclude", action="append", metavar="PROJECT", help=f"Leave this project out (repeatable): {what}")
    p.add_argument("--only", action="append", metavar="PROJECT", help="Include only this project (repeatable)")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="surrender",
        description="Find your AI coding sessions and upload them to surrender.AI.",
        epilog="Run `surrender` with no command to choose projects and upload.",
    )
    ap.add_argument("--version", action="version", version=f"surrender {__version__}")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("scan", help="List the tools and projects found. Uploads nothing.")
    _add_source_flags(p)
    p.add_argument("--json", action="store_true", help="Print the summary as JSON")
    p.set_defaults(fn=cmd_scan)

    p = sub.add_parser("inspect", help="List the largest sessions found. Uploads nothing.")
    _add_source_flags(p)
    p.add_argument("--limit", type=int, default=15)
    p.set_defaults(fn=cmd_inspect)

    p = sub.add_parser("package", help="Save a bundle of your sessions to disk. Uploads nothing.")
    _add_source_flags(p)
    _add_project_flags(p)
    p.add_argument("--out", help="Where to write the .surrender.tar.zst bundle")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_package)

    p = sub.add_parser("upload", help="Choose projects, upload their sessions and get a link to continue setup")
    _add_source_flags(p)
    _add_project_flags(p)
    p.add_argument("--yes", "-y", action="store_true", help="Upload without asking first")
    p.add_argument("--fresh", action="store_true", help="Ignore an unfinished upload and start over")
    p.add_argument("--out", help="Keep the bundle at this path, even if you cancel")
    p.add_argument("--api-url", help="Upload server to use")
    p.add_argument("--web-url", help="Web app URL for --local-preview")
    p.add_argument("--local-preview", action="store_true", help="Upload nothing; make a link for a locally running web app")
    p.add_argument("--open", action="store_true", help="Open the link in your browser")
    p.add_argument("--allow-empty", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_upload)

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
    args = parser.parse_args(argv)
    if args.cmd is None:
        # No command: a person gets the guided upload, a script or agent gets the list and what to run next.
        args = parser.parse_args(["upload"] if _interactive() else ["scan"])
    try:
        return args.fn(args)
    except (ValueError, FileNotFoundError) as e:
        # An unknown tool or project name, or a missing --import-file.
        err.print(f"[red]{escape(str(e))}[/red]")
        return 2
    except KeyboardInterrupt:
        err.print("\nStopped.")
        return 130
