"""Claude Cowork tasks on this computer, and chats exported from ChatGPT and Claude."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from conftest import git
from pittari import adapters, cli, collector, config


def cowork_task(home: Path, task_id: str, title: str, chosen: list[str] | None = None) -> Path:
    """Lay out one local Cowork task the way the Claude app does."""
    task = home / "acct" / "org" / f"local_{task_id}"
    (task / "outputs").mkdir(parents=True)
    (task / "outputs" / "summary.md").write_text("# Summary\n")
    meta = {"title": title, "cwd": str(task / "outputs"), "userSelectedFolders": chosen or [], "createdAt": 1765400000000}
    task.with_name(task.name + ".json").write_text(json.dumps(meta))
    transcript = task / ".claude" / "projects" / "-sessions-outputs" / f"{task_id}-session.jsonl"
    transcript.parent.mkdir(parents=True)
    records = [
        {"type": "user", "uuid": "u1", "sessionId": f"{task_id}-session", "timestamp": "2026-12-01T10:00:00Z",
         "entrypoint": "local-agent", "cwd": str(task / "outputs"), "message": {"role": "user", "content": "Summarize the survey"}},
        {"type": "assistant", "uuid": "a1", "parentUuid": "u1", "sessionId": f"{task_id}-session", "timestamp": "2026-12-01T10:00:05Z",
         "message": {"role": "assistant", "model": "claude-opus-5-5", "content": [{"type": "text", "text": "Done, see summary.md"}]}},
    ]
    transcript.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    return task


def test_cowork_tasks_are_their_own_projects_with_their_outputs(tmp_path: Path):
    home = tmp_path / "cowork"
    cowork_task(home, "aaaa1111", "Survey summary")
    chosen = tmp_path / "work" / "survey"
    (chosen / "raw").mkdir(parents=True)
    (chosen / "raw" / "answers.csv").write_text("q,a\n")
    cowork_task(home, "bbbb2222", "Clean the survey", [str(chosen)])

    res = collector.collect_all(config.load(), ["claude-cowork"])
    assert res.agent_counts == {"claude-cowork": 2}
    by_name = {p["name"]: p for p in res.projects}
    assert set(by_name) == {"Survey summary", "survey"}
    assert {f.name for f in by_name["Survey summary"]["files"]} == {"outputs/summary.md"}
    # A task that worked in a chosen folder belongs to that folder, and its outputs go with it.
    assert {f.name for f in by_name["survey"]["files"]} == {"raw/answers.csv", "cowork/bbbb2222/outputs/summary.md"}


def test_a_cowork_task_in_a_github_repo_joins_that_repo(tmp_path: Path, checkout: Path):
    cowork_task(tmp_path / "cowork", "cccc3333", "Fix the build", [str(checkout)])
    res = collector.collect_all(config.load(), ["claude-cowork"])
    (project,) = res.projects
    assert project["remote"] == "github.com/example-dev/widget" and not project.get("files")


def chatgpt_conv(cid: str) -> dict:
    return {
        "id": cid,
        "title": "Pricing page",
        "current_node": "n3",
        "mapping": {
            "n1": {"parent": None, "message": {"author": {"role": "user"}, "content": {"parts": ["Draft the pricing page"]}}},
            "n2": {"parent": "n1", "message": {"author": {"role": "assistant"}, "recipient": "python", "content": {"content_type": "code", "text": "print(1)"}}},
            "n3": {"parent": "n2", "message": {"author": {"role": "tool", "name": "python"}, "content": {"parts": ["1"]}}},
        },
    }


def test_chat_exports_are_read_from_the_zip_and_found_in_downloads(tmp_path: Path):
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    with zipfile.ZipFile(downloads / "export-2026-12-01.zip", "w") as z:
        z.writestr("conversations-000.json", json.dumps([chatgpt_conv("c1")]))
        z.writestr("conversations-001.json", json.dumps([chatgpt_conv("c2")]))
        z.writestr("user.json", "{}")
    with zipfile.ZipFile(downloads / "data-claude.zip", "w") as z:
        z.writestr("conversations.json", json.dumps([{
            "uuid": "k1",
            "name": "Research",
            "chat_messages": [
                {"sender": "human", "text": "Find sources", "attachments": [{"file_name": "a.txt", "extracted_content": "notes"}]},
                {"sender": "assistant", "content": [
                    {"type": "tool_use", "id": "t1", "name": "web_search", "input": {"query": "x"}},
                    {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "result"}]},
                    {"type": "text", "text": "Here are three."},
                ]},
            ],
        }]))
    with zipfile.ZipFile(downloads / "photos.zip", "w") as z:
        z.writestr("a.jpg", b"x")

    res = collector.collect_all(config.load(), ["chatgpt", "claude-export"])
    assert res.agent_counts == {"chatgpt": 2, "claude-export": 1}
    assert {p["name"] for p in res.projects} == {"ChatGPT chats", "Claude chats"}
    # Chats go only when someone picks them.
    assert not any(p["ticked"] for p in res.projects)

    (claude,) = adapters.get("claude-export").parse(downloads / "data-claude.zip")
    kinds = [s["kind"] for s in claude.steps]
    assert kinds == ["user_message", "tool_call", "tool_result", "assistant_message"]
    assert "notes" in claude.steps[0]["text"]
    (first, _) = adapters.get("chatgpt").parse(downloads / "export-2026-12-01.zip")
    assert [s["kind"] for s in first.steps] == ["user_message", "tool_call", "tool_result"]


def test_exported_chats_go_with_chats_or_when_named(tmp_path: Path, capsys):
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    export = downloads / "conversations.json"
    export.write_text(json.dumps([chatgpt_conv("c1")]))
    assert cli.main(["scan", "--tool", "chatgpt"]) == 0
    out = capsys.readouterr().out
    assert "ChatGPT chats" in out
    assert cli.main(["package", "--tool", "chatgpt"]) == 1  # nothing ticked, so nothing to pack
    assert "--chats" in capsys.readouterr().err
    assert cli.main(["package", "--json", "--tool", "chatgpt", "--chats"]) == 0
    assert json.loads(capsys.readouterr().out)["manifest"]["sessionCount"] == 1
    assert cli.main(["package", "--json", "--tool", "generic", "--import-file", str(export)]) == 0
    assert json.loads(capsys.readouterr().out)["manifest"]["sessionCount"] == 1


def test_an_old_config_gets_the_new_tools(tmp_path: Path):
    old = [a for a in config.DEFAULT_AGENTS if a not in config._NEW_AGENTS]
    cfg = config.load()
    cfg.agents = old
    config.save(cfg)
    assert config.load().agents == config.DEFAULT_AGENTS
    cfg.agents = ["claude-code"]
    config.save(cfg)
    assert config.load().agents == ["claude-code"]  # a real choice is kept
