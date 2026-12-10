# Surrender AI CLI

Finds the AI coding sessions on your computer (Claude Code, Codex, Cursor, Antigravity, Gemini CLI, OpenCode, Grok, Aider, Windsurf and chat exports) and uploads them to Surrender AI.

```bash
pipx install .
```

```bash
surrender
```

It lists the projects your sessions ran in, lets you untick any, and uploads the rest when you press Enter and confirm. Secrets in known formats are removed first. `surrender scan` shows the same list and uploads nothing.

See the root [README](../README.md) for what is uploaded, the flags for scripts and agents, and which tools are supported.
