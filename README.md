# Pittari

**Turn your real-world AI coding traces and git history into high-value RL post-training tasks—and keep 80% of every sale.**

Pittari (*Japanese: "exact fit"*) is an open-source CLI and web platform that automatically collects your existing coding-agent traces across installed AI tools, strips secrets and PII client-side, packages trace + git provenance into Apache Parquet and native Git bundles, and lets you monetize them as benchmark-grade reinforcement learning tasks for frontier AI labs.

---

## Supported AI Tools

Pittari automatically discovers and normalizes local session history across:

| Tool | Local Source | Support |
| :--- | :--- | :--- |
| **Claude Code** | `~/.claude/projects/*/*.jsonl` (+ subagents) | Full |
| **OpenAI Codex CLI** | `~/.codex/sessions/**/rollout-*.jsonl` | Full |
| **Cursor** | `Cursor/User/globalStorage/state.vscdb` (`cursorDiskKV`) | Full |
| **Antigravity** | `~/.gemini/antigravity*/conversations/*.db` + JSONL transcripts | Full |
| **Gemini CLI** | `~/.gemini/tmp/*/chats/session-*.json` | Full |
| **OpenCode** | `~/.local/share/opencode/` (SQLite & JSON storage) | Full |
| **Grok CLI** | `~/.grok/` / XDG session logs | Full |
| **Windsurf** | Codeium / Windsurf local cascade history | Full |
| **Aider** | `.aider.chat.history.md` across discovered repos | Full |
| **ChatGPT Export** | `conversations.json` (`pittari import --agent chatgpt`) | Import |
| **Claude Export** | `conversations.json` (`pittari import --agent claude-export`) | Import |
| **Generic JSONL** | Any custom agent (`pittari import --agent generic`) | Import |

---

## Quick Start

### Install the CLI

```bash
# With pipx (recommended)
pipx install ./cli

# Or build from source
git clone https://github.com/your-org/pittari.git
cd pittari
make setup-cli
./cli/.venv/bin/pittari --help
```

### Scan, Inspect & Upload

```bash
# 1. Discover installed AI tools and preview local RL signal & rough valuation
pittari scan

# 2. Inspect redacted sessions and linked git repositories locally before uploading
pittari inspect --limit 10

# 3. Package & upload redacted traces (returns a Claim Link to view your listing)
pittari upload

# 4. Run against local frontend preview (zero backend required!)
pittari upload --local-preview

# 5. After approving specific repos in the web app, push full commit history via git bundle
pittari push-repos --listing <listing-id>
```

### Run the Web Frontend Locally

```bash
cd web
npm install
npm run dev
# Open http://localhost:5173
```

By default, the frontend runs in **Mock / Local Preview Mode** (`VITE_API_MODE=mock`) so you can test the entire flow end-to-end without AWS credentials. Set `VITE_API_MODE=aws` and `VITE_API_BASE_URL=https://api.pittari.dev` to connect to your AWS backend (see [docs/AWS_INTEGRATION.md](docs/AWS_INTEGRATION.md)).

---

## How Pittari Protects Developers

- **Two-phase consent:** Initial CLI uploads send only client-redacted traces and lightweight git metadata—never full source code. You explicitly review and approve individual repositories in the web app (with automatic warnings on likely work/organization repos).
- **Zero unauthorized sharing:** Listings are private by default. Prospective buyers only ever see **partial, heavily anonymized samples** after you explicitly enable sharing.
- **Anonymous brokerage & legal shielding:** Buyers never see your name, email, GitHub handle, or original repo names. Pittari acts as the merchant of record and licensing intermediary.
- **80% to you within 7 days:** When your tasks sell, you receive 80% of sale proceeds within 7 days. Pittari's 20% fee covers task engineering, anonymization, buyer outreach & negotiation, payment processing, and legal/commercial shielding.
- **Delete anytime:** Permanently delete your traces, repo bundles, and tasks at any time with one click.

---

## Documentation

- [Bundle & Data Packaging Specification](docs/BUNDLE_SPEC.md)
- [AWS Backend Integration & API Contract](docs/AWS_INTEGRATION.md)

## License

MIT — see [LICENSE](LICENSE).
