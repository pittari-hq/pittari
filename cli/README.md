# Pittari CLI

Analyzes the work you've done with AI coding agents and gives you a quote for what it could be worth as RL tasks. It runs on your computer. Your code and your sessions are never sent to Pittari.

```bash
pipx install pittari
```

```bash
pittari
```

It reads your sessions, picks the tasks that were hardest for the newest models, gives each one an estimated value range and saves a task definition for each as JSON. Then it asks whether to add them to a profile on pittari.com, where buyers can request them.

The CLI lists the coding agents you have installed, then built-in rules, in this order: Claude Code, Codex, Cursor CLI, Gemini CLI, then GitHub Copilot CLI. Move with the arrow keys and press Enter. The first one is selected to start. The agent you pick uses your account to send its provider an outline of each session, pairing each message you sent with one line on what it did and said next. With built-in rules, nothing leaves your computer. To skip the question and use built-in rules, run:

```bash
pittari quote --review none --no-upload
```

Supported tools: Claude Code, Claude Cowork, Codex, Cursor, GitHub Copilot, Cline, Roo Code, Kilo Code, Continue, Gemini CLI, Qwen Code, Antigravity, OpenCode, Crush, Zed, Warp, Goose, Amp, Factory Droid, Pi, Kimi CLI, Amazon Q Developer CLI, Kiro CLI, OpenHands, Grok, Aider and Windsurf.
