# Pittari Bundle & Data Packaging Specification (v1)

Pittari uses a **two-phase packaging architecture** designed to maximize RL post-training quality for frontier AI labs while protecting developer privacy and minimizing upload size.

---

## Phase 1: Trace & Provenance Bundle (`.pittari.tar.zst`)

Created by `pittari upload` (or `pittari package`). Contains Zstd-compressed Apache Parquet tables plus a checksummed JSON manifest. **No full repository source code is included in Phase 1.**

```text
<bundle_id>.pittari.tar.zst
├── manifest.json         # Schema version, SHA-256 checksums, redaction stats, RL summary
├── sessions.parquet      # One row per coding session + git provenance + RL quality signals
├── turns.parquet         # One row per user prompt + next_user_message feedback signal
├── steps.parquet         # Full event trajectory (prompts, reasoning, tool calls, tool results)
├── tool_runs.parquet     # Extracted test/build/lint/EDA commands + exit codes + versions
└── repos.parquet         # Deduplicated codebases referenced by sessions + safety warnings
```

### Key RL Signal Fields

| Table | High-Signal Columns | Why Frontier Labs Need It |
| :--- | :--- | :--- |
| `sessions` | `repo_fingerprint` (root commit SHA), `vcs_revision_start`, `vcs_revision_end`, `session_commits`, `num_correction_turns`, `num_interruptions`, `num_error_recoveries`, `has_passing_test_run`, `rl_quality_score` | Identifies complex, non-trivial sessions where human steering solved real engineering blockers. |
| `turns` | `user_prompt`, `assistant_response`, `next_user_message`, `interrupted`, `commits`, `is_correction_turn` | `next_user_message` captures natural-language human critique—the core ingredient for rubrics and preference pairs. |
| `steps` | `role`, `kind`, `text`, `tool_name`, `tool_input`, `tool_output`, `is_error`, `model`, token counts | Full tool-use trajectory for SFT rewriting, process reward modeling, and multi-turn evals. |
| `tool_runs` | `category` (`test`/`build`/`lint`/`eda`), `tools`, `command`, `exit_code`, `duration_s` | Enables automated synthesis of runnable RL verifiers. |
| `repos` | `repo_fingerprint`, `display_name`, `normalized_remote`, `primary_language`, `languages_json`, `total_commits`, `session_count`, `work_repo_warning`, `work_repo_reason` | Drives the per-repo access selector and protects users from accidentally sharing employer-owned repos. |

### Client-Side Redaction (Applied Before Writing Parquet)

Every text field (`text`, `tool_input`, `tool_output`, `user_prompt`, `assistant_response`, commit subjects, diffs) is scrubbed locally using `pittari.redact`:
- API keys & tokens (Anthropic, OpenAI, GitHub, GitLab, AWS, Slack, Google, Hugging Face, Stripe, xAI/Grok, generic `api_key`/`secret`/`password` assignments)
- Private keys (`-----BEGIN ... PRIVATE KEY-----`) and JWTs
- Credentials embedded in URLs (`https://user:pass@host`)
- Email addresses (`[REDACTED_EMAIL]`) and local home paths (`/Users/<name>/...` → `/workspace/...`)

---

## Phase 2: Repository & Commit Bundle (Per Approved Repo)

Created only for repositories explicitly approved by the developer in the web UI, either via **GitHub OAuth read-only clone** or locally via `pittari push-repos --listing <id>`.

```text
<repo_fingerprint>.repo.tar.zst
├── repo_manifest.json    # Repo fingerprint, verified HEADs, hygiene report, excluded paths
├── repo.bundle           # Native `git bundle create --all` packfile (delta-compressed full commit graph)
├── env_manifest.json     # Detected runtimes, lockfiles (package.json, pyproject.toml, Cargo.toml, Dockerfile)
└── patches/
    └── <session_id>_<start|end>.patch  # Redacted uncommitted working-tree diffs
```

### Why `git bundle` Instead of Zipping?
1. **10x smaller:** Uses git's native delta-compressed packfile format.
2. **Complete commit replayability:** Preserves every commit SHA, tree, parent relationship, branch, and tag—so an RL harness can check out exact `vcs_revision_start`, apply `start.patch`, run a candidate model, and score against `vcs_revision_end` + tests.
3. **Verifiable integrity:** Every bundle is verified with `git bundle verify` before upload.
4. **Hygiene guardrails:** Pre-bundle scanning detects and reports `.env*`, `*.pem`, `*.key`, credentials files, and large blobs (>10 MB) before anything leaves the developer's machine.
