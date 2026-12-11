# \o/ surrender.AI

surrender.AI turns your AI coding sessions and the GitHub repos you choose into redacted tasks that AI labs license to train and test their models.

You get a $5 advance for each task, plus 80% of what buyers ultimately pay. I keep 20% to cover the cost of turning sessions and code into tasks, negotiating with buyers, and processing payouts.

This repo holds the open-source CLI that finds and uploads your sessions, the server that receives them, and the web app where you choose repos and see your listing.

## Status

The CLI, the web app, the GitHub App client and the server for accounts and uploads are here. [server/README.md](server/README.md) shows what happens to an upload and who can read it. The hosted service isn't live yet. Connecting repos to an account, tasks and deletion exist only as a contract in [docs/AWS_INTEGRATION.md](docs/AWS_INTEGRATION.md). Redaction and task building aren't part of this repo. In development the web app runs on a mock that keeps demo data in your browser.

## Use it

From the repo root:

```bash
pipx install ./cli
```

```bash
surrender
```

`surrender` finds the AI coding tools on this machine and lists the projects their sessions ran in. Every project starts ticked. Untick any you want to leave out, then press Enter to upload the rest and again to confirm. Your sessions stay on your machine until you do. After the upload it prints a link to continue setup in your browser.

Until the hosted service is live, run `surrender upload --local-preview` instead: it uploads nothing and opens the listing in the web app on your machine (see Develop).

| Command | What it does |
| :--- | :--- |
| `surrender` | Choose projects, upload their sessions and get a link to continue in your browser |
| `surrender scan` | List the tools and projects found and count the secrets. Uploads nothing |
| `surrender upload` | The same as `surrender` in a terminal. With `--yes`, uploads from a script or agent |
| `surrender inspect` | List the largest sessions found |
| `surrender link` | Show the link from your last upload |
| `surrender package` | Save the bundle to disk instead of uploading it |
| `surrender doctor` | Show which AI tools were found |
| `surrender config` | Show or change settings |

The CLI groups sessions by repo, or by folder for sessions outside a repo. Each group is a **project**. Choosing one includes all its sessions.

Useful flags: `--tool cursor` reads one tool only. `--import-file conversations.json` adds a ChatGPT export (`--import-format claude-export` or `generic` for other files). `--local-preview` uploads nothing and makes a link for a web app running on your machine.

Run `surrender upload` again to resume a failed or interrupted upload. `surrender upload --fresh` starts over.

### From a script or an AI agent

Without a terminal, `surrender` runs `scan` and uploads nothing.

```bash
surrender scan
```

```bash
surrender upload --yes --exclude NAME
```

Add `--json` to either for output a script can read. `scan --json` lists each project with its `id`, `name`, folder and repo. `--exclude` leaves a project out and `--only` keeps just the ones you name; repeat either flag. Both take a project's name, its repo (`owner/name`), its folder or its id. An upload without a terminal needs `--yes`. After an upload, `--json` prints the link to open next in `claimUrl`.

## What gets uploaded

- **Session text.** Prompts, replies, the commands the AI ran and their output, including any file contents in them. The CLI removes the secrets it recognises first.
- **Where each session ran.** The session's folder path and the repo's remote URL. The CLI does not read repo files or git history.

Before a session goes into the bundle, the CLI replaces these with `[REDACTED_SECRET]`:

- API keys and tokens in known formats: OpenAI, Anthropic, GitHub, GitLab, AWS, Google, Slack, Stripe, Hugging Face, npm, PyPI, SendGrid and others
- Private key blocks and JSON web tokens
- Passwords inside URLs, such as `postgres://user:password@host`
- Passwords, and generated values given to names like `API_KEY` or `access_token`, in env files, config, code and command flags

Secrets the CLI misses stay in the upload, and so do names, email addresses and file paths. surrender.AI redacts again on its servers before a buyer sees anything.

Uploaded sessions can contain code. After uploading, install the read-only surrender.AI GitHub App and choose "Only select repositories" on GitHub. For repos you pick, surrender.AI copies code and full commit history across all branches, tags and pull requests, including code later deleted and commit authors' names and emails. It reads pull requests, reviews, issues and comments on lines, in conversations and on commits, along with their authors' GitHub usernames. It skips GitHub Discussions and wikis. You can change your picks or remove the app on GitHub at any time. Projects without a GitHub repo share only their sessions.

The bundle format is in [docs/BUNDLE_SPEC.md](docs/BUNDLE_SPEC.md).

## Supported tools

| Tool | Where it reads | Status |
| :--- | :--- | :--- |
| Claude Code | `~/.claude/projects` | Tested on real sessions |
| OpenAI Codex CLI | `~/.codex/sessions` | Tested on real sessions |
| Cursor | Cursor's `state.vscdb` | Tested on real sessions |
| Antigravity | `~/.gemini/antigravity*` | Tested on real sessions |
| Gemini CLI | `~/.gemini/tmp` (or `GEMINI_CLI_HOME`) | Written from the tool's source. Not yet run on real sessions. |
| OpenCode | `~/.local/share/opencode` (or `OPENCODE_DB`) | Written from the tool's source. Not yet run on real sessions. |
| Grok (Grok Build and grok-cli) | `~/.grok` (or `GROK_HOME`) | Written from the tools' source. Not yet run on real sessions. |
| Aider | `.aider.chat.history.md` at the top of repos under your home folder | Written from the tool's source. Not yet run on real sessions. |
| Windsurf | `~/.windsurf/transcripts` | Only conversations saved by a transcript hook. See below. |
| ChatGPT export | `--import-file conversations.json` | Import |
| Claude.ai export | `--import-file conversations.json --import-format claude-export` | Import |
| Generic JSONL | `--import-file sessions.jsonl --import-format generic` | Import |

**Aider.** The search stops 6 folders deep and after 8 seconds. Set `AIDER_SEARCH_DIRS` to the folders that hold your repos if some are missed.

**Windsurf.** Cascade's own history is not a readable format. Windsurf writes a readable transcript only when a `post_cascade_response_with_transcript` hook is set in `~/.codeium/windsurf/hooks.json`, and only for conversations after that. This example has not been tested on a real install:

```json
{ "hooks": { "post_cascade_response_with_transcript": [{ "command": "true" }] } }
```

## How selling works

- Your 80% is paid within 7 days of the sale.
- Every task starts unlisted. Turn on its "Listed" switch to let surrender.AI show buyers a redacted sample and license the redacted task. Turn it off to stop new previews and licenses.
- Buyers sign with surrender.AI. surrender.AI never puts you in contact with buyers or gives them your name, email or GitHub username.
- You can delete any project and its tasks, or your whole account, at any time. Buyers keep licenses they already hold.

## Develop

```bash
make setup
```

```bash
make test
```

```bash
make dev-web
```

The web app opens at http://localhost:5173 on the mock backend. To walk the whole flow with your own sessions and no server, run `surrender upload --local-preview` and open the link it prints. While the web app is running, the CLI hands it the upload's summary (counts and repo names, no session text) and the link is short. Otherwise the link carries the summary itself.

Production builds use `VITE_API_MODE=aws` and `VITE_API_BASE_URL`, and never fall back to the mock.

### Choose repos on GitHub

By default a demo page stands in for GitHub. To use github.com, register a GitHub App once. The command opens GitHub with the settings filled in, and you click **Create GitHub App**:

```bash
make github-app
```

The GitHub App requests read-only access to contents (which includes commit history), issues, pull requests and metadata, for only the repos you pick. Setup saves its keys in `server/.env`, which Git ignores. Then:

```bash
make dev-github
```

"Choose repos on GitHub" now opens github.com. The default listing shows demo data, so to see your own repos open the link from `surrender upload --local-preview`. A listed repo connects when its Git remote points to a repo you pick on GitHub. The server in [`server/`](server) needs Node 22.18 or later.

## License

MIT. See [LICENSE](LICENSE).
