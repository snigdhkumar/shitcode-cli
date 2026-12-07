# ShitCode CLI (`v1.8.2`)

Connect ChatGPT, Gemini, Claude, or Grok to your Windows or Linux computer via the Model Context Protocol (MCP).

---

## Install

### Windows (PowerShell)
```powershell
irm https://shitcode.in/cli.ps1 | iex
```

**Prefer one folder instead of installing on Windows?**  
Download the [ZIP from GitHub](https://github.com/snigdhkumar/shitcode-cli/archive/refs/heads/main.zip), unzip it anywhere, and double-click **`shitcode.bat`**. Everything stays inside that single folder without adding anything to your PC.

### Linux (Terminal)
```bash
curl -fsSL https://shitcode.in/cli.sh | bash
```

---

## Quick Start

1. Sign in at [dashboard.shitcode.in](https://dashboard.shitcode.in) and copy your **Client Token** (`sc_client_...`).
2. Run `shitcode` from any project folder and paste your token when prompted.
3. Add **`https://api.shitcode.in/mcp`** as a custom MCP server in your AI chatbot (with **OAuth**) and approve the 1-click sign-in popup.

---

## Commands & In-Session Controls

```bash
shitcode              # Start interactive terminal UI (auto-resumes last session)
shitcode .            # Start in the current folder
shitcode help         # Show all CLI commands
shitcode update       # Update to the latest release
shitcode skills       # Manage custom skills
shitcode uninstall    # Completely uninstall CLI and remove local data
```

**In-Session Slash Commands:**
- `/sessions` — Switch, create, rename, or delete persistent sessions (auto-resumes last opened session on restart)
- `/settings` — Configure context method, context size cap, execution timeout, default shell, web scrape limit, security policy, and auto-update
- `/diff`, `/files`, `/activity`, `/context` — Review file edits, live tool logs, and `CONTEXT.md` / `HISTORY.md`
- `/permissions`, `/skills`, `/browser`, `/screenshots`, `/workspace`, `/token`, `/update`, `/about`

---

## Links

- **Website:** [https://shitcode.in](https://shitcode.in)
- **Downloads:** [https://shitcode.in/download/](https://shitcode.in/download/)
- **Setup Guide:** [https://shitcode.in/tutorial/](https://shitcode.in/tutorial/)
- **Issues & Fixes:** [https://shitcode.in/issues](https://shitcode.in/issues)
- **Changelog:** [https://shitcode.in/changelog/](https://shitcode.in/changelog/)
- **Dashboard:** [https://dashboard.shitcode.in](https://dashboard.shitcode.in)