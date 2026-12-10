# Bundle format (schema version 2)

`surrender upload` and `surrender package` write one file: a Zstandard-compressed tar of Parquet tables and a JSON manifest. The file is created with mode `0600` because it holds the text of your sessions.

```text
upload.surrender.tar.zst
├── manifest.json       counts, token total, per-file checksums
├── sessions.parquet    one row per session
├── turns.parquet       one row per prompt and the reply to it
├── steps.parquet       every message, tool call and tool result
├── tool_runs.parquet   test, build, lint and typecheck commands found in tool calls
└── repos.parquet       one row per repo the sessions ran in
```

The column lists are the Arrow schemas in [`cli/src/surrender/schema.py`](../cli/src/surrender/schema.py). That file is the source of truth; this page describes what the tables are for.

## What is in it

- **Session text, with recognised secrets removed.** Prompts, replies, reasoning, tool inputs and tool outputs. Tool outputs often include file contents. The CLI replaces each secret it recognises with `[REDACTED_SECRET]` before a row is written: API keys and tokens in known formats, private key blocks, JSON web tokens, passwords inside URLs, and values given to names like `API_KEY` or `password`. The rules are in [`cli/src/surrender/scrub.py`](../cli/src/surrender/scrub.py). A secret in another format stays in, and names, email addresses and paths are not touched, so treat a bundle as sensitive. Full redaction is done on Surrender AI's servers.
- **Only the projects that were chosen.** A project is the repo a session ran in, or its folder when it ran outside a repo. Sessions from projects left out with the checklist, `--exclude` or `--only` are not in the bundle.
- **Each field is capped** at `max_field_chars` (200,000 by default). Longer values are cut and marked `... [truncated N chars]`.
- **No repo contents and no git history.** For each session the CLI reads two things from the checkout it ran in: the top-level folder and the remote URL (`git rev-parse --show-toplevel`, `git config --get remote.<name>.url`). Credentials in a remote URL are stripped. Code, commit history, pull requests and issues come from GitHub, from the repos the seller selects in the Surrender AI GitHub App.

## Tables

| Table | One row per | Used for |
| :--- | :--- | :--- |
| `sessions` | session | Tool, model, working directory, start and end, counts, `content_tokens`, the repo it ran in (`repo_id`, `repo_fingerprint`), and its project (`project_id`). `parent_session_id` is set on subagent sessions. |
| `turns` | prompt | The prompt, the reply, and `next_user_message`: what the person said next. `is_correction_turn` marks a typed prompt that corrects the previous reply. |
| `steps` | event | The full trajectory in order: `role`, `kind`, `text`, `tool_name`, `tool_input`, `tool_output`, `is_error`, token usage when the tool records it. |
| `tool_runs` | command | Test, build, lint, typecheck and EDA commands. `exit_code` is null when the tool did not report one. `has_result` is false when no result was recorded. |
| `repos` | repo | `normalized_remote` (for example `github.com/owner/name`), `host`, `on_github`, and session and token counts. |

`repo_fingerprint` is the first 16 hex characters of the SHA-256 of the normalized remote, or of `local:<folder>` for a checkout with no remote.

## Tokens

`content_tokens` is an approximation: the characters in a step's `text`, `tool_input` and `tool_output`, divided by 4 and rounded up. It is counted after the per-field cap.

The bundle carries no prices. Surrender AI prices tasks after it builds them.

## Manifest

```json
{
  "format": "surrender-trace-bundle",
  "schemaVersion": 2,
  "cliVersion": "0.1.0",
  "createdAt": "2026-12-09T20:14:03+00:00",
  "sessionCount": 412,
  "subagentSessionCount": 96,
  "turnCount": 5130,
  "stepCount": 88214,
  "toolRunCount": 2204,
  "repoCount": 9,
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
      "tokenCount": 11400000
    },
    {
      "id": "p_b82e6d15",
      "name": "scripts",
      "remote": null,
      "onGitHub": false,
      "sessionCount": 4,
      "tokenCount": 700000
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

`sessionCount` counts every session, including the ones a subagent ran. `subagentSessionCount` is how many of them those are. `secretsRemoved` is the number of places a secret was replaced, so one key pasted five times counts five. The manifest holds counts, and repo and folder names, only. It never holds session text or folder paths. It is sent with the upload request so the claim page can show a summary before the bundle is processed.
