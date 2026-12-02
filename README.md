# ShitCode CLI

ShitCode Local Client Agent connects your local computer to AI assistants (ChatGPT, Claude, Gemini, Grok, Perplexity, and custom MCP agents) through an outbound-only WebSocket reverse tunnel.

Zero open ports, zero port forwarding, and **zero manual Python installation required**—on first launch, `shitcode.bat` / `shitcode.sh` automatically sets up an isolated runtime right inside the folder.

## Quick Start

### Windows
```cmd
git clone https://github.com/snigdhkumar/shitcode-cli
cd shitcode-cli
shitcode.bat
```

### Linux
```bash
git clone https://github.com/snigdhkumar/shitcode-cli
cd shitcode-cli
chmod +x shitcode.sh
./shitcode.sh
```

Or download the 1-click `.zip` bundle from [https://shitcode.in/downloads/shitcode.zip](https://shitcode.in/downloads/shitcode.zip), extract it, and run `shitcode.bat` (Windows) or `./shitcode.sh` (Linux).

## Setup & Authentication

1. Open your ShitCode Dashboard at [https://dashboard.shitcode.in](https://dashboard.shitcode.in)
2. Go to **Devices** and copy your permanent **Client Token** (`sc_client_...`)
3. On first run, paste your client token when prompted. It is stored locally in `config.json`.
4. Choose your project workspace directory when prompted.

## Interactive Slash Commands

Type `/` inside the live terminal for autocomplete:
- `/diff`: Review pending AI file changes (inspect hunks, accept, or safely revert with 3-way merge protection).
- `/permissions`: Switch tool policy (`auto`, `workspace_only`, `ask_everytime`, `custom`) or configure per-tool rules.
- `/context`: View active workspace `CONTEXT.md` and `HISTORY.md`.
- `/workspace <path>`: Switch project folder live without restarting.
- `/browser <cmd>`: Manage browser automation (`status`, `open [url]`, `close`, `install`, `clean`).
- `/status`: View live connection latency, uptime, policy, pending files, and session ID.
- `/tools`: List all active local MCP tools.
- `/reconnect`: Force reconnect the WebSocket tunnel immediately.
- `/expand` (or `Ctrl+O`): Toggle compact vs. expanded tool output.
- `/update`: Manually trigger an update from GitHub.
- `/token` / `/reset-token`: View or replace your saved Client Token.
- `/clear` / `/help` / `/quit`: Clear banner, show help, or disconnect cleanly.

## Automatic Updates

ShitCode CLI automatically checks GitHub for new releases on launch and updates itself safely (supporting both Git-cloned and `.zip` installs) while preserving your `config.json`, custom `skills/`, isolated `resources/`, and `.browsers/`.

Pass `--no-auto-update` (or set `SHITCODE_NO_AUTO_UPDATE=1`) to skip the startup check, or see what's new at [https://shitcode.in/changelog/](https://shitcode.in/changelog/).

## Architecture & Security

- **Outbound-only connection**: Dials outward to `wss://api.shitcode.in/ws/client`. No listening ports are exposed on your network.
- **Granular Permissions**: Launch with `--policy <auto|workspace_only|ask_everytime|custom>` or `--ask-permission` to approve modifying actions before they run.
- **Config Privacy**: `config.json` is strictly ignored by Git and never uploaded or shared.
