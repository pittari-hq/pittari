"""Pittari command-line interface."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import webbrowser
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from . import __version__, adapters, client, collector, config, packager

console = Console()


def _load_cfg(args) -> config.Config:
    cfg = config.load()
    if getattr(args, "no_redact", False):
        cfg.redact = False
    if getattr(args, "api_url", None):
        cfg.api_url = args.api_url
    if getattr(args, "web_url", None):
        cfg.web_url = args.web_url
    return cfg


def _render_scan_summary(res: collector.CollectionResult) -> None:
    agent_table = Table(title="Discovered AI Coding Traces", show_header=True, header_style="bold cyan")
    agent_table.add_column("AI Tool")
    agent_table.add_column("Sessions", justify="right")
    agent_table.add_column("Turns", justify="right")
    agent_table.add_column("Corrections", justify="right")
    agent_table.add_column("Tool Calls", justify="right")

    by_agent: dict[str, list[dict]] = {}
    for s in res.sessions:
        by_agent.setdefault(s["agent"], []).append(s)

    for agent_name, count in sorted(res.agent_counts.items()):
        if count == 0:
            continue
        rows = by_agent.get(agent_name, [])
        turns = sum(int(r.get("num_turns") or 0) for r in rows)
        corr = sum(int(r.get("num_correction_turns") or 0) for r in rows)
        calls = sum(int(r.get("num_tool_calls") or 0) for r in rows)
        agent_table.add_row(agent_name, str(count), str(turns), str(corr), str(calls))

    if not res.sessions:
        console.print("[yellow]No local AI coding traces were found across installed tools.[/yellow]")
        console.print("Tip: you can also import exports via `pittari import --agent chatgpt conversations.json`.")
        return

    console.print(agent_table)

    if res.repos:
        repo_table = Table(title="Linked Git Repositories (Metadata Only — Code Not Uploaded Yet)", show_header=True, header_style="bold magenta")
        repo_table.add_column("Repository")
        repo_table.add_column("Language")
        repo_table.add_column("Sessions", justify="right")
        repo_table.add_column("Commits", justify="right")
        repo_table.add_column("Est. Net (80%)", justify="right")
        repo_table.add_column("Safety Check")
        for r in res.repos:
            warn = f"[yellow]⚠ {r['work_repo_reason']}[/yellow]" if r["work_repo_warning"] else "[green]✓ Personal / OK[/green]"
            est = f"${r['estimated_value_min_usd']:,}–${r['estimated_value_max_usd']:,}"
            repo_table.add_row(
                r["display_name"],
                r["primary_language"],
                str(r["session_count"]),
                str(r["total_commits"]),
                est,
                warn,
            )
        console.print(repo_table)

    v = res.valuation
    red = res.redaction
    summary_text = (
        f"[bold]Qualifying RL Sessions:[/bold] {v.qualifying_sessions} of {len(res.sessions)} "
        f"(est. {v.estimated_tasks_min}–{v.estimated_tasks_max} tasks)\n"
        f"[bold]Client-Side Scrubbing:[/bold] {red.secrets_redacted} secrets, "
        f"{red.emails_redacted} emails, {red.paths_scrubbed} local paths redacted\n"
        f"[bold green]Rough Estimated Earnings (Your 80% Cut):[/bold green] "
        f"[bold green]${v.seller_net_min_usd:,} – ${v.seller_net_max_usd:,}[/bold green] "
        f"[dim](Gross ${v.gross_min_usd:,}–${v.gross_max_usd:,}; Pittari takes 20% upon sale, paid within 7 days)[/dim]"
    )
    console.print(Panel(summary_text, title="Pittari Trace Summary", border_style="green"))


def cmd_scan(args) -> int:
    cfg = _load_cfg(args)
    agents_list = [adapters.ALIASES.get(a, a) for a in args.agent] if args.agent else None
    res = collector.collect_all(cfg, agent_names=agents_list)
    if args.json:
        print(
            json.dumps(
                {
                    "sessionCount": len(res.sessions),
                    "turnCount": len(res.turns),
                    "stepCount": len(res.steps),
                    "repoCount": len(res.repos),
                    "agentCounts": res.agent_counts,
                    "redaction": res.redaction.to_dict(),
                    "valuation": res.valuation.to_dict(),
                    "repos": [
                        {k: v for k, v in r.items() if k not in ("earliest_session", "latest_session")}
                        for r in res.repos
                    ],
                },
                indent=2,
            )
        )
        return 0
    _render_scan_summary(res)
    if res.sessions:
        console.print("\nNext step: run [bold cyan]pittari upload[/bold cyan] (or [bold cyan]pittari upload --local-preview[/bold cyan]) to upload redacted traces and view your listing.")
    return 0


def cmd_inspect(args) -> int:
    cfg = _load_cfg(args)
    res = collector.collect_all(cfg)
    if not res.sessions:
        console.print("[yellow]No sessions found.[/yellow]")
        return 0
    table = Table(title=f"Top {min(args.limit, len(res.sessions))} Redacted Sessions (by RL Quality Score)")
    table.add_column("Agent")
    table.add_column("Score", justify="right")
    table.add_column("Turns", justify="right")
    table.add_column("Corr.", justify="right")
    table.add_column("Tests")
    table.add_column("First Prompt (Redacted)")
    ranked = sorted(res.sessions, key=lambda s: s.get("rl_quality_score") or 0, reverse=True)[: args.limit]
    for s in ranked:
        prompt = (s.get("first_user_prompt") or "").replace("\n", " ")[:72]
        table.add_row(
            s["agent"],
            f"{s.get('rl_quality_score', 0):.0f}",
            str(s.get("num_turns", 0)),
            str(s.get("num_correction_turns", 0)),
            "✓" if s.get("has_passing_test_run") else "-",
            prompt,
        )
    console.print(table)
    return 0


def cmd_package(args) -> int:
    cfg = _load_cfg(args)
    agents_list = [adapters.ALIASES.get(a, a) for a in args.agent] if args.agent else None
    res = collector.collect_all(cfg, agent_names=agents_list)
    out = Path(args.out).expanduser().resolve() if args.out else (cfg.out / "traces.pittari.tar.zst")
    art = packager.build_trace_bundle(res, out)
    if args.json:
        print(json.dumps({"path": str(art.path), "sha256": art.sha256, "sizeBytes": art.size_bytes, "manifest": art.manifest}, indent=2))
    else:
        _render_scan_summary(res)
        console.print(f"\n[green]Packaged trace bundle:[/green] {art.path} ({art.size_bytes / 1024:.1f} KB, sha256={art.sha256[:12]}...)")
    return 0


def cmd_upload(args) -> int:
    cfg = _load_cfg(args)
    agents_list = [adapters.ALIASES.get(a, a) for a in args.agent] if args.agent else None
    imports = [(args.import_agent, Path(p).expanduser()) for p in (args.import_file or [])]
    res = collector.collect_all(cfg, agent_names=agents_list, extra_imports=imports)

    if not res.sessions and not args.allow_empty:
        console.print("[yellow]No local traces found to upload. Run `pittari doctor` to check detected tools.[/yellow]")
        return 1

    bundle_path = Path(args.out).expanduser().resolve() if args.out else (cfg.out / "latest.pittari.tar.zst")
    art = packager.build_trace_bundle(res, bundle_path)

    if not args.json:
        _render_scan_summary(res)

    if args.local_preview:
        resp = client.create_local_preview_claim(cfg, art)
    else:
        try:
            resp = client.upload_trace_bundle(cfg, art)
        except (client.ApiError, client.NetworkError) as e:
            console.print(f"[red]Upload failed:[/red] {e}")
            console.print("[dim]Tip: run with `--local-preview` to test the full web onboarding flow locally without an AWS backend.[/dim]")
            return 1

    if args.json:
        print(json.dumps({**resp, "bundlePath": str(art.path), "bundleSha256": art.sha256}, indent=2))
    else:
        console.print(
            Panel(
                f"[bold green]Traces packaged and ready to claim![/bold green]\n\n"
                f"  [bold]View & Claim Your Listing:[/bold]\n"
                f"  [underline cyan]{resp['claimUrl']}[/underline cyan]\n\n"
                f"  [dim]Listing ID: {resp['listingId']}  •  Local copy: {art.path}[/dim]\n"
                f"  [dim]No repository source code has been uploaded yet. You will review & approve repos in your browser.[/dim]",
                title="Next Step: Open Your Listing",
                border_style="cyan",
            )
        )
    if args.open:
        try:
            webbrowser.open(resp["claimUrl"])
        except Exception:
            pass
    return 0


def cmd_push_repos(args) -> int:
    cfg = _load_cfg(args)
    agents_list = [adapters.ALIASES.get(a, a) for a in args.agent] if args.agent else None
    res = collector.collect_all(cfg, agent_names=agents_list)
    approved_fps = set(args.repo) if args.repo else set(res.repo_local_paths.keys())

    matched = [(fp, path) for fp, path in res.repo_local_paths.items() if fp in approved_fps or Path(path).name in approved_fps]
    if not matched:
        if args.json:
            print(json.dumps({"listingId": args.listing, "repos": [], "skipped": []}, indent=2))
        else:
            console.print("[yellow]No matching local git repositories found to bundle.[/yellow]")
        return 1

    out_dir = Path(args.out_dir).expanduser().resolve() if args.out_dir else (cfg.out / "repo-bundles" / args.listing)
    results = []
    skipped = []
    for fp, local_root in matched:
        out_file = out_dir / f"{fp[:12]}.repo.tar.zst"
        art, hygiene = packager.build_repo_bundle(local_root, fp, out_file, max_blob_mb=cfg.max_repo_blob_mb)
        if hygiene.sensitive_files_found and not args.allow_sensitive:
            skipped.append({"repoFingerprint": fp, "displayName": art.manifest["displayName"], "sensitiveFiles": hygiene.sensitive_files_found[:10]})
            if not args.json:
                console.print(
                    f"[yellow]⚠ Skipped {local_root}: detected sensitive tracked files "
                    f"({', '.join(hygiene.sensitive_files_found[:3])}). Pass --allow-sensitive after verifying.[/yellow]"
                )
            continue
        status = "packaged_local"
        if not args.local_preview:
            try:
                client.push_repo_bundle(cfg, args.listing, fp, art, token=args.token)
                status = "uploaded"
            except (client.ApiError, client.NetworkError) as e:
                console.print(f"[red]Failed uploading {local_root}:[/red] {e}")
                return 1
        results.append(
            {
                "repoFingerprint": fp,
                "displayName": art.manifest["displayName"],
                "commits": hygiene.total_commits,
                "bundlePath": str(art.path),
                "sizeBytes": art.size_bytes,
                "status": status,
            }
        )
        if not args.json:
            console.print(
                f"[green]✓[/green] {art.manifest['displayName']} "
                f"({hygiene.total_commits} commits, {art.size_bytes / 1024:.1f} KB, verified git bundle) -> {status}"
            )

    if args.json:
        print(json.dumps({"listingId": args.listing, "repos": results, "skipped": skipped}, indent=2))
    return 0


def cmd_doctor(args) -> int:
    cfg = _load_cfg(args)
    table = Table(title=f"Pittari Doctor (v{__version__})")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Details")

    table.add_row("git", "[green]✓ ok[/green]" if shutil.which("git") else "[red]✗ missing[/red]", shutil.which("git") or "Install git for repo provenance & bundles")
    table.add_row("API endpoint", "[cyan]configured[/cyan]", cfg.effective_api_url)
    table.add_row("Web URL", "[cyan]configured[/cyan]", cfg.effective_web_url)
    table.add_row("Client redaction", "[green]✓ on[/green]" if cfg.redact else "[yellow]! off[/yellow]", "Secrets, emails & home paths scrubbed locally")

    for name in cfg.agents:
        ad = adapters.get(name)
        try:
            cnt = sum(1 for _ in ad.discover())
        except OSError:
            cnt = 0
        st = f"[green]✓ {cnt} source(s)[/green]" if cnt else "[dim]- none detected[/dim]"
        table.add_row(f"Adapter: {ad.display_name}", st, ad.name)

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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="pittari",
        description="Collect AI coding traces & git history, scrub secrets locally, and package RL post-training datasets.",
    )
    ap.add_argument("--version", action="version", version=f"pittari {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("scan", help="Discover traces across installed AI tools and preview rough earnings")
    p.add_argument("--agent", action="append", help="Limit to specific AI tool(s)")
    p.add_argument("--no-redact", action="store_true", help="Disable client-side redaction (not recommended)")
    p.add_argument("--json", action="store_true", help="Emit JSON summary")
    p.set_defaults(fn=cmd_scan)

    p = sub.add_parser("inspect", help="Inspect top redacted sessions locally before uploading")
    p.add_argument("--limit", type=int, default=15)
    p.set_defaults(fn=cmd_inspect)

    p = sub.add_parser("package", help="Build a local .pittari.tar.zst trace bundle without uploading")
    p.add_argument("--out", help="Destination path for .pittari.tar.zst")
    p.add_argument("--agent", action="append")
    p.add_argument("--no-redact", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_package)

    p = sub.add_parser("upload", help="Package and upload redacted traces to get your listing claim link")
    p.add_argument("--agent", action="append", help="Limit to specific AI tool(s)")
    p.add_argument("--import-agent", default="chatgpt", help="Adapter for --import-file (chatgpt | claude-export | generic)")
    p.add_argument("--import-file", action="append", help="Include exported chat file(s)")
    p.add_argument("--out", help="Path to keep local copy of .pittari.tar.zst")
    p.add_argument("--api-url", help="Override Pittari API base URL")
    p.add_argument("--web-url", help="Override Pittari Web base URL (for --local-preview)")
    p.add_argument("--local-preview", action="store_true", help="Generate a local preview claim link without calling AWS")
    p.add_argument("--open", action="store_true", help="Open the claim link in your default browser")
    p.add_argument("--allow-empty", action="store_true")
    p.add_argument("--no-redact", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_upload)

    p = sub.add_parser("push-repos", help="Package and push verified git bundles for approved repositories")
    p.add_argument("--listing", required=True, help="Listing ID from Pittari")
    p.add_argument("--agent", action="append", help="Limit trace lookup to specific AI tool(s)")
    p.add_argument("--repo", action="append", help="Specific repo fingerprint or folder name (repeatable)")
    p.add_argument("--token", help="Bearer auth token for AWS API")
    p.add_argument("--api-url", help="Override Pittari API base URL")
    p.add_argument("--out-dir", help="Local folder to write repo bundles")
    p.add_argument("--local-preview", action="store_true", help="Package & verify git bundles locally without calling AWS")
    p.add_argument("--allow-sensitive", action="store_true", help="Proceed even if sensitive tracked filenames were flagged")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_push_repos)

    p = sub.add_parser("doctor", help="Check installed AI tools, git, and Pittari configuration")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("config", help="View or update Pittari CLI settings")
    p.add_argument("--api-url")
    p.add_argument("--web-url")
    p.add_argument("--out")
    p.set_defaults(fn=cmd_config)

    args = ap.parse_args(argv)
    return args.fn(args)
