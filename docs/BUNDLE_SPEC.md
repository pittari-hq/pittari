# Bundle format (schema version 4)

`pittari upload` sends one file per upload: a Zstandard-compressed tar holding the chosen task definitions, the sessions they came from, each task's code and its pull requests. `pittari package` writes the same session tables for whole projects, with no task parts. The file is created with mode `0600` because it holds the text of your sessions and your code.

```text
upload.pittari.tar.zst
├── manifest.json                         counts, task commits, per-file checksums
├── sessions.parquet                      one row per session
├── turns.parquet                         one row per prompt and the reply to it
├── steps.parquet                         every message, tool call and tool result
├── tool_runs.parquet                     test, build, lint and typecheck commands found in tool calls
├── repos.parquet                         one row per repo the sessions ran in
├── files.parquet                         one row per working file below
├── files/<project id>/                   the working files of projects with no repo, secrets removed
├── task-definitions/<task id>.json       each task definition, as saved
├── code/<repo fingerprint>/history.bundle   git history up to each task's last commit
├── code/<repo fingerprint>/changes.patch    uncommitted changes, secrets removed
└── pulls/<task id>.json                  pull requests that hold the task's commits
```

The column lists are the Arrow schemas in [`cli/src/pittari/schema.py`](../cli/src/pittari/schema.py). That file is the source of truth; this page describes what the tables are for.

## What is in it

- **Only the chosen task definitions' sessions.** Each task definition names one session. That session goes, with the subagent sessions it started. Others stay on the computer. A task definition whose session can't be found anymore is left out.
- **Session text, with recognised secrets removed.** Prompts, replies, reasoning, tool inputs and tool outputs. Tool outputs often include file contents. The CLI replaces each secret it recognizes with `[REDACTED_SECRET]` before a row is written: API keys and tokens in known formats, private key blocks, JSON web tokens, passwords inside URLs, and values given to names like `API_KEY` or `password`. The rules are in [`cli/src/pittari/scrub.py`](../cli/src/pittari/scrub.py). A secret in another format stays in, and names, email addresses and paths are not touched, so treat a bundle as sensitive. Full redaction is done on Pittari's servers.
- **Each field is capped** at `max_field_chars` (200,000 by default). Longer values are cut and marked `... [truncated N chars]`.
- **The task's code.** See [Each task's code](#each-tasks-code).
- **Working files, for projects with no repo.** A task that ran outside a git checkout has no history to send, so the CLI sends files from its folder instead. It chooses them by name, type and size. Files named in the project's sessions come first, then the newest files, up to 2,000 files and 200 MB per project and 20 MB per file. Any file type can be included unless it's on the skip list. The CLI skips images (including SVG), audio, video, fonts, archives, installers, programs and compiled code. It skips binary data such as databases, Parquet files, model weights and binary assets for 3D work and games. It also skips key and certificate files, lock files, logs, temporary files and generated files such as source maps and minified files. The CLI skips hidden folders and hidden files other than env files such as `.env` and `.env.local`. It also skips installed packages, build output, nested checkouts, other projects' folders, links, files stored only in iCloud, and files named like password lists, recovery codes or seed phrases. From the home folder, Desktop, Documents, Downloads, or a folder with two or more repos or projects directly inside, it takes only files named in the project's sessions. A Cowork task adds its `outputs` and `uploads` folders. If the CLI reads a file of an unfamiliar type and finds it isn't text, it quietly skips the file. Each text file is read once and goes through the same secret check as sessions. Word, Excel, PowerPoint and PDF files are sent as they are, without this check.

## Which session goes

Each quote replaces the task definitions saved before it. Next to them, `sessions.json` names the session each one was made from, and stays on the computer. The upload sends that session, even when a resumed or forked copy with the same id is also on the computer.

## Each task's code

For a session that ran in a git checkout, [`cli/src/pittari/gitdata.py`](../cli/src/pittari/gitdata.py) reads:

- **Where the task started and ended.** `baseCommit` is the commit the checkout was on when the session started, and `endCommit` the one it was on 10 minutes after its last message. Both come from git's reflog, which keeps where `HEAD` pointed and when: by default for 90 days, or 30 for commits no branch holds anymore. Older sessions use the newest commit on the current branch made by then. The task's commits are `baseCommit..endCommit`, up to 500.
- **The history.** `history.bundle` is a [git bundle](https://git-scm.com/docs/git-bundle) holding every commit reachable from each task's `endCommit`, with the ref `refs/tasks/<task id>` pointing at it. Branches merged into that history come with it; other branches and later commits stay out. `git clone history.bundle` checks out the first task's `endCommit`, and `git fetch history.bundle 'refs/tasks/*:refs/tasks/*'` gets the rest. The bundle is made in a throwaway repo that borrows the checkout's objects, so the person's own repo is never changed.
- **Uncommitted changes.** When the checkout is still on the task's `endCommit`, `changes.patch` holds `git diff HEAD` and the files git doesn't track or ignore, as one patch, with secrets removed. Binary files and files over 1 MB show only that they changed. When the checkout has moved on, uncommitted changes can't be told apart from later work, so they stay out.
- **Secrets in the history.** The CLI takes them out before the history is packed. It copies the history into a throwaway repo and, on the way, reads every version of every text file up to 1 MB and every commit message with the same rules as sessions, replacing each secret with `[REDACTED_SECRET]`. Binary files and larger files go through as they are. A commit that held a secret, and every commit after it, has a different id in the bundle than in the person's repo: `baseCommit` and `endCommit` are the ids in the bundle, and `sourceBaseCommit` and `sourceEndCommit` are the same two commits as the person's repo and GitHub name them, present only when they differ. Pull requests name commits as GitHub has them. `secretsRemovedFromHistory` counts what was replaced. A history with nothing to remove is sent with its ids unchanged. If the copy can't be made and the history holds a secret, or it has more than 1 GB of text to read, the history stays behind: `history` is null and `historyLeftOut` says why (`secrets` or `large`). The person's own repo is never changed.

**One upload per repo.** `pittari upload` sends each repo's task definitions as a bundle of their own, with that repo's history once, as soon as it is packed. A task with no repo goes alone. The files are named `upload-<repo fingerprint or task id>.pittari.tar.zst`.

**For a buyer's request.** `pittari upload --request rq_…` sends one task, the one the buyer asked for, and its code as it is now: `endCommit` is the commit the checkout is on, so work done after the session to meet the buyer's criteria is included, and uncommitted changes go in `changes.patch`. The manifest's `request` holds the request's id, and the file is named `request-<id>.pittari.tar.zst`.

**Pull requests.** For a repo on GitHub, [`cli/src/pittari/pulls.py`](../cli/src/pittari/pulls.py) asks GitHub which pull requests hold the task's 30 newest commits, using the `gh` command and the person's own sign-in. For each of them, up to 20, `pulls/<task id>.json` holds the title, description, state, branches, commits, comments, reviews and inline review comments with their file, line and diff hunk, and authors' GitHub usernames. Secrets are removed from the text. Nothing goes through Pittari to get them. Without `gh`, signed out of it, or with `--no-pull-requests`, `pullRequestCount` is null.

## Tables

| Table | One row per | Used for |
| :--- | :--- | :--- |
| `sessions` | session | Tool, model, working directory, start and end, counts, `content_tokens`, the repo it ran in (`repo_id`, `repo_fingerprint`), and its project (`project_id`). `parent_session_id` is set on subagent sessions. |
| `turns` | prompt | The prompt, the reply, and `next_user_message`: what the person said next. `is_correction_turn` marks a typed prompt that corrects the previous reply. |
| `steps` | event | The full trajectory in order: `role`, `kind`, `text`, `tool_name`, `tool_input`, `tool_output`, `is_error`, token usage when the tool records it. |
| `tool_runs` | command | Test, build, lint, typecheck and EDA commands. `exit_code` is null when the tool did not report one. `has_result` is false when no result was recorded. |
| `repos` | repo | `normalized_remote` (for example `github.com/owner/name`), `host`, `on_github`, and session and token counts. |
| `files` | working file | `project_id`, `path` under `files/<project_id>/`, `sha256` and `size_bytes` of the file as sent, `modified_at`, `used_in_session` (a session named it), and `secrets_removed`. |

`repo_fingerprint` is the first 16 hex characters of the SHA-256 of the normalized remote, or of `local:<folder>` for a checkout with no remote.

## Tokens

`content_tokens` is an approximation: the characters in a step's `text`, `tool_input` and `tool_output`, divided by 4 and rounded up. It is counted after the per-field cap.

The bundle carries no prices. Pittari prices tasks after it builds them.

## Manifest

On top of the counts below, an upload's manifest lists its tasks and their code:

```json
{
  "tasks": [
    {
      "id": "tc_4f1a9c0e2b7d83a5c6e1f092",
      "fingerprint": "9b2e…",
      "agent": "claude-code",
      "sessionId": "1d6c…",
      "sessionMatches": true,
      "subagentSessionCount": 2,
      "repoFingerprint": "a91f40c7e8d21b93",
      "baseCommit": "3e1c…",
      "endCommit": "b07a…",
      "commitCount": 4,
      "uncommittedChanges": false,
      "pullRequestCount": 1
    }
  ],
  "code": [
    {
      "repoFingerprint": "a91f40c7e8d21b93",
      "remote": "github.com/owner/name",
      "history": "code/a91f40c7e8d21b93/history.bundle",
      "changes": null,
      "changedFiles": 0,
      "secretsRemovedFromHistory": 0,
      "historyLeftOut": null
    }
  ],
  "pullRequestsChecked": true,
  "secretsRemovedFromCode": 0
}
```

`sessionMatches` is false when the session changed after the task definition was made, for example because it was resumed. Pittari verifies a task only when it is true. `files` in the manifest also lists the task parts, with their SHA-256 and size.

```json
{
  "format": "pittari-trace-bundle",
  "schemaVersion": 4,
  "cliVersion": "0.1.0",
  "createdAt": "2026-12-09T20:14:03+00:00",
  "sessionCount": 412,
  "subagentSessionCount": 96,
  "turnCount": 5130,
  "stepCount": 88214,
  "toolRunCount": 2204,
  "repoCount": 9,
  "fileCount": 144,
  "fileBytes": 1620000,
  "secretsRemoved": 37,
  "tokenCount": 34900000,
  "agents": ["claude-code", "codex"],
  "agentCounts": { "claude-code": 380, "codex": 32 },
  "projectCount": 11,
  "projects": [
    {
      "id": "p_3f9a1c70",
      "name": "owner/name",
      "remote": "github.com/owner/name",
      "onGitHub": true,
      "sessionCount": 104,
      "tokenCount": 11400000,
      "fileCount": 0,
      "fileBytes": 0
    },
    {
      "id": "p_b82e6d15",
      "name": "scripts",
      "remote": null,
      "onGitHub": false,
      "sessionCount": 4,
      "tokenCount": 700000,
      "fileCount": 144,
      "fileBytes": 1620000
    }
  ],
  "repos": [
    {
      "repoFingerprint": "a91f40c7e8d21b93",
      "displayName": "owner/name",
      "normalizedRemote": "github.com/owner/name",
      "host": "github.com",
      "onGitHub": true,
      "sessionCount": 120,
      "turnCount": 1460,
      "correctionTurnCount": 210,
      "agentsUsed": ["claude-code"],
      "tokenCount": 11400000
    }
  ],
  "files": {
    "steps.parquet": { "sha256": "…", "sizeBytes": 20481122, "rows": 88214 }
  }
}
```

Every session belongs to exactly one project: the repo it ran in, or its folder when it ran outside a repo. `remote` is null when no repo is attached. A project's `id` is the same in every upload from the same machine, and matches `project_id` in the `sessions` table.

`sessionCount` counts every session, including the ones a subagent ran. `subagentSessionCount` is how many of them those are. `secretsRemoved` is the number of places a secret was replaced, in sessions and files, so one key pasted five times counts five. `fileCount` and `fileBytes` count the working files sent. The manifest holds counts, and repo, folder and Cowork task names, only. It never holds session text or folder paths. It is sent with the upload request so the claim page can show a summary before the bundle is processed.
