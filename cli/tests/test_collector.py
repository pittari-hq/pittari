from __future__ import annotations

from pathlib import Path

from conftest import basic_steps, git, write_sessions

from surrender import cli, collector, packager, repos
from surrender.config import Config


class ListSink:
    def __init__(self) -> None:
        self.sessions: list[dict] = []
        self.steps: list[dict] = []
        self.runs: list[dict] = []

    def write(self, session, turns, steps, runs) -> None:
        self.sessions.append(session)
        self.steps.extend(steps)
        self.runs.extend(runs)


class RecordingProgress:
    def __init__(self) -> None:
        self.total = 0
        self.done = 0

    def start(self, total_sources: int, total_bytes: int) -> None:
        self.total = total_bytes

    def advance(self, agent: str, done_bytes: int, sessions: int) -> None:
        self.done += done_bytes


def collect(path: Path, **kw):
    return collector.collect_all(Config(), agent_names=[], extra_imports=[("generic", path)], **kw)


def test_counts_tokens_and_never_prices_them(tmp_path: Path, checkout: Path):
    # 20 steps of 200,000 characters: 4M characters, so 1M tokens at 4 characters per token.
    steps = [{"role": "assistant", "kind": "assistant_message", "text": "x" * 200_000} for _ in range(20)]
    path = write_sessions(tmp_path / "s.jsonl", [{"id": "a", "cwd": str(checkout), "steps": steps}])
    res = collect(path)
    assert res.content_tokens == 1_000_000
    # Pricing happens on Surrender AI's side, per task. Nothing here carries a dollar figure.
    assert not hasattr(res, "estimated_value_usd")
    assert all("estimated_value_usd" not in row for row in res.repos + res.projects)


def test_links_sessions_to_a_repo_by_remote_only(tmp_path: Path, checkout: Path):
    sub = checkout / "src"
    sub.mkdir()
    path = write_sessions(
        tmp_path / "s.jsonl",
        [
            {"id": "a", "cwd": str(checkout), "steps": basic_steps()},
            {"id": "b", "cwd": str(sub), "steps": basic_steps()},
            {"id": "c", "cwd": str(tmp_path), "steps": basic_steps()},  # not a checkout
        ],
    )
    sink = ListSink()
    res = collect(path, sink=sink)

    assert len(res.repos) == 1
    repo = res.repos[0]
    assert repo["normalized_remote"] == "github.com/example-dev/widget"
    assert repo["display_name"] == "example-dev/widget"
    assert repo["on_github"] is True
    assert repo["session_count"] == 2
    assert repo["repo_fingerprint"] == repos.fingerprint("github.com/example-dev/widget", str(checkout))
    # The repo rows never exceed the total, so the on-screen table can add up.
    assert repo["content_tokens"] < res.content_tokens

    by_id = {s["session_id"]: s for s in sink.sessions}
    assert by_id["a"]["repo_id"] == "github.com/example-dev/widget"
    assert by_id["c"]["repo_fingerprint"] is None
    # Every session names its project, so one project can be deleted without the others.
    assert by_id["a"]["project_id"] == by_id["b"]["project_id"] != by_id["c"]["project_id"]
    assert {p["id"] for p in res.projects} == {s["project_id"] for s in sink.sessions}


def test_remote_urls_normalise_and_lose_credentials():
    assert repos.normalize_remote("git@github.com:Owner/Repo.git") == "github.com/owner/repo"
    assert repos.normalize_remote("https://user:token@github.com/Owner/Repo") == "github.com/owner/repo"
    assert repos.normalize_remote("ssh://git@gitlab.example.com:2222/team/app.git") == "gitlab.example.com/team/app"
    assert repos.normalize_remote("file:///tmp/x") is None
    assert repos.strip_credentials("https://user:token@github.com/o/r") == "https://github.com/o/r"


def test_skips_a_session_seen_twice(tmp_path: Path):
    one = write_sessions(tmp_path / "one.jsonl", [{"id": "same", "steps": basic_steps()}])
    two = write_sessions(tmp_path / "two.jsonl", [{"id": "same", "steps": basic_steps()}])
    res = collector.collect_all(Config(), agent_names=[], extra_imports=[("generic", one), ("generic", two)])
    assert len(res.sessions) == 1
    assert res.duplicates_skipped == 1


def test_a_test_run_only_passes_when_its_result_was_seen(tmp_path: Path):
    passed = basic_steps()
    no_result = [s for s in basic_steps() if s["kind"] != "tool_result"]
    failed = basic_steps()
    failed[2] = {**failed[2], "tool_output": "1 failed\nexit code: 1"}
    path = write_sessions(
        tmp_path / "s.jsonl",
        [{"id": "passed", "steps": passed}, {"id": "no-result", "steps": no_result}, {"id": "failed", "steps": failed}],
    )
    sink = ListSink()
    collect(path, sink=sink)
    verdict = {s["session_id"]: s["has_passing_test_run"] for s in sink.sessions}
    assert verdict == {"passed": True, "no-result": False, "failed": False}
    exit_codes = {r["session_id"]: r["exit_code"] for r in sink.runs}
    assert exit_codes == {"passed": None, "no-result": None, "failed": 1}


def test_only_typed_prompts_count_as_corrections(tmp_path: Path):
    steps = [
        {"role": "user", "kind": "user_message", "text": "Build the parser", "prompt_source": "human"},
        {"role": "assistant", "kind": "assistant_message", "text": "Built."},
        {"role": "user", "kind": "user_message", "text": "No, don't mock the lexer", "prompt_source": "human"},
        {"role": "assistant", "kind": "assistant_message", "text": "Fixed."},
        {"role": "user", "kind": "user_message", "text": "The build is broken, retry", "prompt_source": "sdk"},
    ]
    sink = ListSink()
    collect(write_sessions(tmp_path / "s.jsonl", [{"id": "a", "steps": steps}]), sink=sink)
    assert sink.sessions[0]["num_correction_turns"] == 1


def test_reports_progress_for_every_source_and_survives_a_bad_file(tmp_path: Path):
    good = write_sessions(tmp_path / "good.jsonl", [{"id": "a", "steps": basic_steps()}])
    bad = tmp_path / "bad.jsonl"
    bad.write_bytes(b"\x00\xff not json at all\n")
    progress = RecordingProgress()
    res = collector.collect_all(
        Config(), agent_names=[], extra_imports=[("generic", bad), ("generic", good)], progress=progress
    )
    assert len(res.sessions) == 1
    assert progress.total > 0 and progress.done == progress.total


def test_long_fields_are_capped(tmp_path: Path):
    cfg = Config(max_field_chars=100)
    path = write_sessions(tmp_path / "s.jsonl", [{"id": "a", "steps": [{"role": "user", "kind": "user_message", "text": "y" * 500}]}])
    sink = ListSink()
    collector.collect_all(cfg, agent_names=[], extra_imports=[("generic", path)], sink=sink)
    assert sink.steps[0]["text"].startswith("y" * 100 + "... [truncated 400 chars]")


def test_history_copied_into_a_forked_session_is_counted_once(tmp_path: Path):
    shared = [{"role": "assistant", "kind": "assistant_message", "text": "x" * 4000, "step_id": f"rec-{i}"} for i in range(5)]
    new = [{"role": "assistant", "kind": "assistant_message", "text": "y" * 4000, "step_id": "rec-new"}]
    path = write_sessions(tmp_path / "s.jsonl", [{"id": "a", "steps": shared}, {"id": "fork", "steps": shared + new}])
    sink = ListSink()
    res = collect(path, sink=sink)
    assert res.content_tokens == 6000  # five shared records and one new one, 1,000 tokens each
    assert {s["session_id"]: s["content_tokens"] for s in sink.sessions} == {"a": 5000, "fork": 1000}
    assert res.step_count == 11  # the fork still carries its full history


def test_subagent_sessions_are_left_out_when_sidechains_are_off(tmp_path: Path):
    path = write_sessions(
        tmp_path / "s.jsonl",
        [{"id": "a", "steps": basic_steps()}, {"id": "a:agent-1", "parent_session_id": "a", "steps": basic_steps()}],
    )
    res = collector.collect_all(Config(include_sidechains=False), agent_names=[], extra_imports=[("generic", path)])
    assert [s["session_id"] for s in res.sessions] == ["a"]


def test_subagent_sessions_count_toward_every_session_total(tmp_path: Path):
    # The claim page shows these numbers, so they have to match what the CLI said it would upload.
    path = write_sessions(
        tmp_path / "s.jsonl",
        [
            {"id": "a", "steps": basic_steps()},
            {"id": "a:agent-1", "parent_session_id": "a", "steps": basic_steps(prompt="Look into the tests")},
            {"id": "b", "steps": basic_steps(prompt="Something else")},
        ],
    )
    res = collect(path)
    manifest = packager.build_manifest(res)
    assert manifest["sessionCount"] == len(res.sessions) == 3
    assert manifest["subagentSessionCount"] == 1
    assert sum(manifest["agentCounts"].values()) == 3
    assert sum(p["sessionCount"] for p in manifest["projects"]) == 3


def test_a_project_lists_its_agents_with_the_most_used_first():
    counts = dict.fromkeys(("turn_rows", "step_rows", "tool_run_rows", "secrets_removed"), 0)
    blank = {"secret_ids": set(), "parent_session_id": None, "repo_fingerprint": None, "started_at": None, **counts}
    res = collector.CollectionResult(
        project_info={"p": {"id": "p", "name": "example-dev/widget"}},
        sessions=[
            {**blank, "agent": agent, "project_id": "p", "content_tokens": tokens}
            for agent, tokens in (("claude-code", 100), ("codex", 60), ("codex", 60))
        ],
    )
    collector.tally(res)
    assert res.projects[0]["agents_used"] == ["codex", "claude-code"]
    assert cli._project_agents(res.projects[0]) == "Codex, Claude Code"
