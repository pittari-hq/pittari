# Pittari

**[pittari.com](https://pittari.com)**

Pittari analyzes the work you've done with AI coding agents and gives you a quote for what it could be worth as RL tasks. For each task, the quote holds a task scorecard: what you asked for, which agent and model tried it, how hard it was for the model, and an estimated value range.

The CLI runs on your computer and saves the result as JSON. You can add your task scorecards to a profile on pittari.com, where buyers can request them. Your code and your sessions stay on your computer unless you run `pittari upload`.

This repo holds the open-source CLI, the server that stores the task scorecards you choose to upload, and the web app that shows your profile.

## Example task scorecards

Made-up tasks, same layout as your downloads from pittari.com.

<img src="docs/images/scorecards/pittari-prove-a-rate-limiter-stays-fair-under-clock-skew.png" alt="Task scorecard: Prove a rate limiter stays fair under clock skew" width="820">

<p>
<img src="docs/images/scorecards/pittari-add-offline-sync-to-a-mobile-notes-app.png" alt="Task scorecard: Add offline sync to a mobile notes app" width="400">
<img src="docs/images/scorecards/pittari-fix-duplicate-charges-when-a-payment-webhook-is-retried.png" alt="Task scorecard: Fix duplicate charges when a payment webhook is retried" width="400">
<img src="docs/images/scorecards/pittari-move-a-job-queue-from-polling-to-push-delivery.png" alt="Task scorecard: Move a job queue from polling to push delivery" width="400">
<img src="docs/images/scorecards/pittari-cut-cold-start-time-of-an-image-resizing-service.png" alt="Task scorecard: Cut cold-start time of an image-resizing service" width="400">
</p>

## Use it

```bash
npm install -g pittari
```

```bash
pittari
```

`pittari` finds the coding agents on your computer, reads their sessions and looks for large tasks and work the newest models struggled with. It shows an estimated value range for each and saves the result as JSON. Then it asks whether to add the tasks to a profile on pittari.com. If you say yes, it uploads the JSON and opens a link to sign in or create an account.

The CLI lists the coding agents you have installed, then built-in rules, in this order: Claude Code, Codex, Cursor CLI, Gemini CLI, then GitHub Copilot CLI. Move with the arrow keys and press Enter. The first one is selected to start. The agent you pick uses your account to send its provider an outline of each session. With built-in rules, nothing leaves your computer. To skip the question and use built-in rules, run:

```bash
pittari quote --review none --no-upload
```

| Command | What it does |
| :--- | :--- |
| `pittari` | Get your quote, then ask whether to add the task scorecards to your profile |
| `pittari quote` | The same. `--limit 10` keeps up to 10 task scorecards. `--no-upload` skips the upload question. `--json` prints the quote as JSON |
| `pittari continue` | Add your saved task scorecards to a profile on pittari.com |
| `pittari check rq_…` | Check your work against a buyer's request, on your computer. Nothing goes to Pittari |
| `pittari upload` | Sign in, then send each task's sessions and code so Pittari can verify it. `--request rq_…` sends only the task a buyer asked for |
| `pittari logout` | Sign out on this computer |
| `pittari scan` | List the tools and projects found. Uploads nothing |
| `pittari inspect` | List the largest sessions found |
| `pittari link` | Show the link from your last upload |
| `pittari doctor` | Show which AI tools were found, and which agent would analyze your sessions |
| `pittari config` | Show or change settings |

Useful flags: `--tool cursor` reads one tool only. `--review none` uses built-in rules and no agent. `--review claude-code`, `codex`, `cursor-cli`, `gemini-cli` or `copilot-cli` uses that agent without asking. `--out DIR` saves the JSON somewhere else. `upload --local-preview` uploads nothing and makes a preview link for your local web app.

Without a terminal, `pittari` runs `scan` and saves nothing. A script or an agent can run `pittari quote --json`, which uses built-in rules unless you name a reviewer. `pittari continue --yes` then uploads the saved task scorecards without asking.

## What's in a task scorecard

- **The task.** A title and a sentence about what you wanted built or fixed.
- **Acceptance criteria.** A coding agent lists up to 12 things the finished work had to do. If you use built-in rules alone, the list is empty.
- **Agent and model.** The coding agent that tried the task and the model it used, such as Claude Code with Opus 5.5.
- **FrontierScore.** 0 to 100. Higher means the task looks harder for the newest models.
- **Difficulty, Spec clarity and Expert time.** How hard the task was for the model, how clearly you described the finished work, and how long a skilled engineer new to the codebase would need to do it without AI.
- **Verifiability and Completeness (0 to 100 each).** Verifiability measures how well a program could check the result. Completeness measures how much of the requested work was finished.
- **The work.** Lines added and removed, files touched and commits.
- **Estimated value.** A range for what the task might sell for. It's an estimate, never an offer. If the task matches a bounty, the bounty's name appears with the task.

The full JSON format is in [docs/TASK_SCORECARD.md](docs/TASK_SCORECARD.md).

## How a session is analyzed

1. The CLI counts the facts from the session: lines, files, commits, your messages and the steps that failed.
2. If you pick one, a coding agent you already have installed reads an outline of the session and answers the yes/no questions in the scoring rubric. It writes the title, the summary and the acceptance criteria, and labels each message you sent after the first as a bug report, a correction, a new request or something else. The outline shows your messages and how long you spent steering the agent. For each turn, it includes a one-line summary of what the agent did and the first 400 characters of its last reply. The agent sends it to its provider on your account: Anthropic for Claude Code, OpenAI for Codex, Cursor for Cursor CLI, Google for Gemini CLI, GitHub for Copilot CLI. Agents other than Claude Code run in their read-only mode. Pittari gets nothing from this step. Without an agent, built-in word-matching rules answer instead.
3. The CLI calculates the scores from the answers. Built-in rules answer any question the agent leaves out.
4. A bounty is a kind of work buyers are looking for right now, with a price range. The reviewing agent answers one question per bounty about the session. If a task matches, its estimated value range is at least as high as the bounty's range. Built-in rules can't tell what kind of work a session is, so they never match a bounty.

The CLI reviews three sessions for each one it keeps. It counts a session once even if you resumed or forked it. It keeps the best tasks, with a limit of two per project while other projects have eligible tasks.

## What goes to pittari.com

The CLI uploads your task scorecards to pittari.com only if you say yes. The upload includes only the fields in [the JSON format](docs/TASK_SCORECARD.md). Before you upload, check each task scorecard for private details, including the title, summary and acceptance criteria.

Each time it runs, the CLI asks pittari.com for the latest scoring rubric and the open bounties. The request includes no session data. If the request fails or the CLI can't read the reply, it uses its bundled rubric and no bounties.

A task scorecard from the CLI is marked "Self-reported". Each one includes a fingerprint of its session, which can't be turned back into the session. To get the "Verified" mark, run `pittari upload`. It shows a link to sign in, then sends each task's sessions and code, so Pittari can score them itself. Before the upload, the CLI removes the secrets it recognizes from the sessions and the code, including the git history, on your computer. It can miss some. Each upload is private to Pittari. A buyer gets a task's sessions and code only if you accept their offer for that task and they pay.

## Supported tools

| Tool | Where it reads | Status |
| :--- | :--- | :--- |
| Claude Code | `~/.claude/projects` | Tested on real sessions |
| Claude Cowork | Tasks that ran on this computer, in the Claude app's `local-agent-mode-sessions` folder (or `CLAUDE_COWORK_DIR`) | Tested on real tasks |
| OpenAI Codex CLI | `~/.codex/sessions` | Tested on real sessions |
| Cursor | Cursor's `state.vscdb` | Tested on real sessions |
| Antigravity | `~/.gemini/antigravity*` | Tested on real sessions |
| Gemini CLI | `~/.gemini/tmp` (or `GEMINI_CLI_HOME`) | Written from the tool's source. Not yet run on real sessions. |
| OpenCode | `~/.local/share/opencode` (or `OPENCODE_DB`) | Written from the tool's source. Not yet run on real sessions. |
| Grok (Grok Build and grok-cli) | `~/.grok` (or `GROK_HOME`) | Written from the tools' source. Not yet run on real sessions. |
| Aider | `.aider.chat.history.md` at the top of repos under your home folder | Written from the tool's source. Not yet run on real sessions. |
| Cursor CLI | `~/.cursor/chats/*/*/store.db` | Written from public descriptions (closed source). Not yet run on real sessions. |
| GitHub Copilot in VS Code | `workspaceStorage/*/chatSessions/` in VS Code, Cursor, Windsurf and other VS Code-based editors | Written from the tool's source. Not yet run on real sessions. |
| GitHub Copilot CLI | `~/.copilot/session-state/` (or `COPILOT_HOME`) | Written from the tool's published code (v1.0.63). Not yet run on real sessions. |
| Cline | `~/.cline/data/`, and `globalStorage/saoudrizwan.claude-dev/tasks/` in any VS Code-based editor | Written from the tool's source. Not yet run on real sessions. |
| Roo Code | `globalStorage/rooveterinaryinc.roo-cline/tasks/` in any VS Code-based editor | Written from the tool's source. Not yet run on real sessions. |
| Kilo Code | `globalStorage/kilocode.kilo-code/tasks/` in any VS Code-based editor, `~/.kilocode/cli/` (Kilo Code 5 and earlier) | Written from the tool's source. Not yet run on real sessions. |
| Continue | `~/.continue/sessions/` (or `CONTINUE_GLOBAL_DIR`) | Written from the tool's source. Not yet run on real sessions. |
| Qwen Code | `~/.qwen/projects/*/chats/` (or `QWEN_HOME`) | Written from the tool's source. Not yet run on real sessions. |
| Crush | `.crush/crush.db` in each project Crush lists in `~/.local/share/crush/projects.json` | Written from the tool's source. Not yet run on real sessions. |
| Zed | `threads/threads.db` in Zed's data folder | Written from the tool's source. Not yet run on real sessions. |
| Warp | `warp.sqlite` in Warp's data folder | Written from the tool's source. Not yet run on real sessions. |
| Goose | `~/.local/share/goose/sessions/` (or `GOOSE_PATH_ROOT`) | Written from the tool's source. Not yet run on real sessions. |
| Amp | `~/.local/share/amp/threads/` (threads Amp keeps only on its servers aren't on disk) | Written from public descriptions (closed source). Not yet run on real sessions. |
| Factory Droid | `~/.factory/sessions/` | Written from public descriptions (closed source). Not yet run on real sessions. |
| Pi | `~/.pi/agent/sessions/` (or `PI_CODING_AGENT_DIR`) | Written from the tool's source. Not yet run on real sessions. |
| Kimi CLI | `~/.kimi/sessions/` (or `KIMI_SHARE_DIR`) | Written from the tool's source. Not yet run on real sessions. |
| Amazon Q Developer CLI | `amazon-q/data.sqlite3` in the app data folder | Written from the tool's source. Not yet run on real sessions. |
| Kiro CLI | `kiro-cli/data.sqlite3` in the app data folder | Written from public descriptions (closed source). Not yet run on real sessions. |
| OpenHands | `~/.openhands/conversations/` | Written from the tool's source. Not yet run on real sessions. |
| Windsurf | `~/.windsurf/transcripts` | Only conversations saved by a transcript hook. See below. |
| ChatGPT export | The export ZIP in `~/Downloads`, or `--import-file` | Tested on made-up exports only |
| Claude.ai export | The export ZIP in `~/Downloads`, or `--import-file` | Tested on made-up exports only |
| Generic JSONL | `--import-file sessions.jsonl --import-format generic` | Import |

**Kiro.** Kiro CLI is supported. The Kiro editor isn't yet.

**Claude Cowork.** Only tasks that ran on this computer are found. Tasks that ran in the cloud aren't on disk.

**Exported chats.** ChatGPT and Claude keep chats on their servers. Request an export (ChatGPT: Settings, Data controls, Export data. Claude: Settings, Privacy, Export data) and leave the ZIP in Downloads. Chats are left unticked, and go only when you tick them, add `--chats`, or name the export with `--import-file`.

**Aider.** The search stops 6 folders deep and after 8 seconds. Set `AIDER_SEARCH_DIRS` to the folders that hold your repos if some are missed.

**Windsurf.** Cascade's own history is not a readable format. Windsurf writes a readable transcript only when a `post_cascade_response_with_transcript` hook is set in `~/.codeium/windsurf/hooks.json`, and only for conversations after that. This example has not been tested on a real install:

```json
{ "hooks": { "post_cascade_response_with_transcript": [{ "command": "true" }] } }
```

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

The web app opens at http://localhost:5173 on the mock backend. To see your own task scorecards in it with no server, run `pittari continue --local-preview` and open the link it prints. While the web app is running, the CLI hands it the tasks and the link is short. Otherwise the link carries the tasks itself.

Production builds use `VITE_API_MODE=aws` and `VITE_API_BASE_URL`, and never fall back to the mock. The server in [`server/`](server) needs Node 22.18 or later.

## License

MIT. See [LICENSE](LICENSE). The fonts in `cli/src/pittari/fonts` are under the SIL Open Font License.
