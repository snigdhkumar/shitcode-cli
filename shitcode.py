#!/usr/bin/env python3
"""ShitCode Local Client Agent.
Maintains a secure, outbound-only WebSocket reverse tunnel connecting your local computer
to AI assistants (ChatGPT, Claude Desktop, Cursor) via the ShitCode Gateway.
Zero open ports, zero port forwarding, with native Windows (PowerShell) and Linux (Bash) execution.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import sys
from typing import Any, Dict, Optional

# Ensure root directory is on sys.path
ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

# Ensure Playwright browser binaries are stored self-contained in shitcode-cli/.browsers
if "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(ROOT_DIR / ".browsers")

# Core config helpers
from core.config import (
    get_fallback_workspace,
    is_internal_client_path,
    load_config,
    reset_device_token,
    save_config,
    set_ask_permission,
    set_device_token,
    set_workspace_dir,
)

# Theme and ANSI terminal styling
from ui.theme import (
    AMBER,
    BOLD,
    CYAN,
    DIM,
    GRAY,
    GREEN,
    ORANGE,
    RED,
    RESET,
    YELLOW,
    init_terminal,
)

# Initialize ANSI terminal processing
init_terminal()

# Models and tool registry
from core.models import ClientState, MODIFYING_TOOLS, TOOLS_MAP

# Auto-update and version routines
from core.updater import (
    CLIENT_VERSION,
    PRODUCTION_GATEWAY_URL,
    UPDATE_CHECK_URL,
    auto_update_if_needed,
    check_for_updates_sync,
    consume_post_update_notice,
    execute_update_routine,
    is_newer_version,
    load_client_version,
    parse_semver,
)

# Terminal I/O routines
from core.terminal_io import (
    clear_screen,
    get_clipboard_text,
    read_console_line,
)

# UI views, banners, and dialog cards
from ui.views import (
    get_system_badge,
    get_tool_categories as views_get_tool_categories,
    print_banner as views_print_banner,
    print_invalid_token_card,
    print_new_token_configuration_screen,
    print_startup_intro,
    print_token_reset_success_card,
)

# Command handlers
from commands.handlers import (
    handle_interactive_help,
    handle_interactive_status,
    handle_interactive_tools,
    process_command,
)

# Interactive console loop and startup prompts
from core.console import (
    apply_workspace,
    async_prompt_line,
    interactive_console_loop,
    prompt_for_token,
    prompt_for_workspace,
    prompt_startup_token_choice,
)

# Reverse tunnel and tool execution
from core import ipc as ipc_bridge
from core.tunnel import (
    confirm_tool_execution,
    execute_tool,
    run_client_loop,
)


def get_tool_categories(tools_map: Optional[Dict[str, Any]] = None) -> str:
    """Dynamically determine loaded tool module categories."""
    target_map = tools_map if tools_map is not None else TOOLS_MAP
    return views_get_tool_categories(target_map)


def print_banner(state: ClientState, client_version: str = CLIENT_VERSION, tools_map: Optional[Dict[str, Any]] = None):
    """Render status banner with active tools mapping."""
    target_map = tools_map if tools_map is not None else TOOLS_MAP
    views_print_banner(state, client_version=client_version, tools_map=target_map)


def main():
    """Main CLI entrypoint with offline subcommand routing and session launch."""
    # Pre-connection CLI subcommands (run offline without starting a WebSocket tunnel)
    if len(sys.argv) > 1:
        sub = sys.argv[1].lower()
        sub_args = sys.argv[2:]

        if sub in ("help", "-h", "--help"):
            from commands.cli_commands import print_cli_help
            sys.exit(print_cli_help(sub_args[0] if sub_args else None))

        if sub in ("version", "-v", "--version"):
            print(f"ShitCode CLI v{load_client_version()}")
            sys.exit(0)

        if sub in ("update", "upgrade"):
            skip = any(arg.lower() in ("-y", "--yes") for arg in sub_args)
            success = execute_update_routine(skip_prompt=skip)
            sys.exit(0 if success else 1)

        if sub == "browser":
            from commands.handlers import handle_interactive_browser
            handle_interactive_browser(" ".join(sub_args))
            sys.exit(0)

        if sub in ("path", "where", "dir"):
            from commands.cli_commands import handle_path_command
            sys.exit(handle_path_command())

        if sub == "open":
            from commands.cli_commands import handle_open_command
            sys.exit(handle_open_command(sub_args))

        if sub in ("skills", "skill"):
            from commands.cli_commands import handle_skills_command
            sys.exit(handle_skills_command(sub_args))

        if sub == "tools":
            handle_interactive_tools(tools_map=TOOLS_MAP)
            sys.exit(0)

        if sub in ("config", "info"):
            from commands.cli_commands import handle_config_command
            sys.exit(handle_config_command())

        if sub == "token":
            from commands.cli_commands import handle_token_command
            sys.exit(handle_token_command(sub_args))

        if sub == "workspace":
            from commands.cli_commands import handle_workspace_command
            sys.exit(handle_workspace_command(sub_args))

        if sub == "uninstall":
            from commands.cli_commands import handle_uninstall_command
            sys.exit(handle_uninstall_command(sub_args))

        # Support `shitcode .` or `shitcode <existing-folder>` to launch directly in that directory
        if not sub.startswith("-"):
            caller_cwd = os.environ.get("SHITCODE_CALLER_CWD") or os.getcwd()
            raw_dir = sys.argv[1]
            candidate = Path(caller_cwd).resolve() if raw_dir == "." else (
                Path(raw_dir).expanduser().resolve()
                if Path(raw_dir).expanduser().is_absolute()
                else (Path(caller_cwd) / raw_dir).resolve()
            )
            if candidate.is_dir():
                sys.argv = [sys.argv[0], "--workspace", str(candidate)] + sub_args

    parser = argparse.ArgumentParser(
        prog="shitcode",
        add_help=False,
        description=f"{BOLD}{ORANGE}ShitCode Local Client Agent (v{CLIENT_VERSION}){RESET}",
    )
    parser.add_argument("-t", "--token", help="Client Token from dashboard.shitcode.in (sc_client_...)")
    parser.add_argument("-w", "--workspace", help="Base workspace directory for file and terminal operations")
    parser.add_argument("-p", "--ask-permission", action="store_true", help="Prompt for manual confirmation before executing modifying tools")
    parser.add_argument("--policy", choices=["auto", "workspace_only", "ask_everytime", "custom"], help="Set tool permission policy (auto | workspace_only | ask_everytime | custom)")
    parser.add_argument("--dangerously-skip-permissions", action="store_true", help="Alias for --policy auto (auto-approve all tool calls without prompting)")
    parser.add_argument("--reset-token", action="store_true", help="Clear saved client token from config.json and prompt for a new one")
    parser.add_argument("--no-auto-update", action="store_true", help="Skip automatic GitHub update check on startup")
    parser.add_argument("--no-tui", action="store_true", help="Run in classic line-based terminal mode instead of full-screen TUI")
    parser.add_argument("--ipc-stdio", action="store_true", help="Run in structured NDJSON stdio IPC mode for the ShitCode Desktop App")

    args = parser.parse_args()

    if args.ipc_stdio:
        ipc_bridge.enable_ipc_mode()
        try:
            cfg = load_config()
            raw_workspace = args.workspace or cfg.get("workspace_dir") or get_fallback_workspace()
            if is_internal_client_path(raw_workspace):
                raw_workspace = get_fallback_workspace()
            workspace_path = str(Path(raw_workspace).resolve())
            set_workspace_dir(workspace_path)
            apply_workspace(workspace_path)

            token = (
                args.token
                or cfg.get("client_token")
                or cfg.get("device_token")
                or os.getenv("SHITCODE_CLIENT_TOKEN")
                or os.getenv("SHITCODE_DEVICE_TOKEN")
                or ""
            ).strip()
            if not token:
                ipc_bridge.emit("status", state="auth_required", message="Client token is required.")
                sys.exit(2)
            if args.token:
                set_device_token(token)

            ask_permission = bool(args.ask_permission or cfg.get("ask_permission", False))
            tool_policy = str(cfg.get("tool_policy") or ("ask_everytime" if ask_permission else "auto"))
            if args.ask_permission:
                tool_policy = "ask_everytime"
            ask_on_readonly = bool(cfg.get("ask_on_readonly", False))
            default_timeout = int(cfg.get("default_timeout", 120) or 120)
            from core.session_state import configure_session_options
            configure_session_options(
                max_context_chars=cfg.get("max_context_chars", 0),
                auto_bootstrap=cfg.get("auto_bootstrap", True),
            )
            asyncio.run(run_client_loop(
                device_token=token,
                workspace_dir=workspace_path,
                ask_permission=(tool_policy == "ask_everytime"),
                tool_policy=tool_policy,
                ask_on_readonly=ask_on_readonly,
                default_timeout=default_timeout,
                tool_permissions=cfg.get("tool_permissions") if isinstance(cfg.get("tool_permissions"), dict) else {},
            ))
        except KeyboardInterrupt:
            pass
        except Exception as ipc_exc:
            from core.app_control import format_smart_app_control_help, is_smart_app_control_error
            if is_smart_app_control_error(ipc_exc):
                ipc_bridge.emit("status", state="smart_app_control", message=format_smart_app_control_help())
                sys.exit(3)
            raise
        return

    # Launch OpenCode-style full-screen Textual TUI by default on interactive TTYs
    use_tui = (not args.no_tui) and sys.stdin.isatty() and sys.stdout.isatty()
    just_updated_ver = consume_post_update_notice(silent=use_tui)

    cfg = load_config()

    if args.reset_token:
        reset_device_token()
        cfg = load_config()

    ask_permission = bool(args.ask_permission or cfg.get("ask_permission", False))
    tool_policy = str(cfg.get("tool_policy") or ("ask_everytime" if ask_permission else "auto"))
    if args.dangerously_skip_permissions:
        tool_policy = "auto"
    elif args.policy:
        tool_policy = args.policy
    elif args.ask_permission:
        tool_policy = "ask_everytime"

    from core.session_state import configure_session_options
    configure_session_options(
        max_context_chars=cfg.get("max_context_chars", 0),
        auto_bootstrap=cfg.get("auto_bootstrap", True),
    )

    # Verify Textual TUI imports cleanly on interactive TTYs
    if use_tui:
        try:
            from ui.app import ShitCodeTUI
        except Exception:
            use_tui = False
            if just_updated_ver:
                print(f"\n{BOLD}{GREEN}[✓] Update finished! Now running ShitCode CLI v{just_updated_ver}.{RESET}", flush=True)
                print(f"{CYAN}    Check out what's new: https://shitcode.in/changelog/{RESET}", flush=True)
                print(f"{DIM}    If you face any issues using this update, please visit https://shitcode.in/issues{RESET}\n", flush=True)

    if use_tui:
        raw_workspace = args.workspace or cfg.get("workspace_dir") or ""
        if not raw_workspace or is_internal_client_path(raw_workspace):
            raw_workspace = get_fallback_workspace()
        workspace_path = str(Path(raw_workspace).resolve())
        set_workspace_dir(workspace_path)
        apply_workspace(workspace_path)

        token = (
            args.token
            or ("" if args.reset_token else (
                cfg.get("client_token")
                or cfg.get("device_token")
                or os.getenv("SHITCODE_CLIENT_TOKEN")
                or os.getenv("SHITCODE_DEVICE_TOKEN")
                or ""
            ))
        ).strip()
        if args.token:
            set_device_token(token)

        app = ShitCodeTUI(
            token=token,
            workspace_dir=workspace_path,
            tool_policy=tool_policy,
            ask_on_readonly=bool(cfg.get("ask_on_readonly", False)),
            default_timeout=int(cfg.get("default_timeout", 120) or 120),
            tool_permissions=cfg.get("tool_permissions") if isinstance(cfg.get("tool_permissions"), dict) else {},
            just_updated_version=just_updated_ver,
        )
        try:
            app.run()
        except KeyboardInterrupt:
            pass
        if getattr(app, "_restart_requested", False):
            import subprocess
            bat_path = ROOT_DIR / "shitcode.bat"
            if os.name == "nt" and bat_path.is_file():
                relaunch_cmd = ["cmd.exe", "/c", str(bat_path), *sys.argv[1:]]
                sys.exit(subprocess.call(relaunch_cmd))
            relaunch_cmd = [sys.executable, str(ROOT_DIR / "shitcode.py"), *sys.argv[1:]]
            if os.name == "nt":
                sys.exit(subprocess.call(relaunch_cmd))
            else:
                os.execv(sys.executable, relaunch_cmd)
        return

    if not args.no_auto_update:
        if auto_update_if_needed():
            try:
                if sys.stdin.isatty():
                    input(f"{DIM}Press Enter to close and restart ShitCode CLI...{RESET}")
            except (KeyboardInterrupt, EOFError):
                pass
            sys.exit(0)

    print_startup_intro()
    try:
        from core.notices import fetch_active_notice
        _notice = fetch_active_notice("cli", timeout=2.5)
        if _notice:
            _ntitle = _notice.get("title") or "Notice"
            _nmsg = _notice.get("message") or ""
            _nurl = _notice.get("url") or ""
            print(f"{YELLOW}[!] {_ntitle}: {_nmsg}{RESET}")
            if _nurl:
                print(f"{CYAN}    {_nurl}{RESET}\n")
    except Exception:
        pass
    if args.reset_token:
        print(f"\n{GREEN}[+] Stored client token cleared from config.json.{RESET}")

    raw_workspace = args.workspace or cfg.get("workspace_dir") or ""
    if not raw_workspace or is_internal_client_path(raw_workspace):
        print(f"\n{AMBER}╭─ Project Workspace Configuration ──────────────────────────────────────╮{RESET}")
        print(f"{AMBER}│{RESET} Please select the project directory where you want the AI to work.     {AMBER}│{RESET}")
        print(f"{AMBER}│{RESET} {DIM}(To keep internal client files safe, do not select ShitCode/client){RESET}     {AMBER}│{RESET}")
        print(f"{AMBER}╰────────────────────────────────────────────────────────────────────────╯{RESET}")
        chosen_workspace = prompt_for_workspace(raw_workspace)
        set_workspace_dir(chosen_workspace)
        workspace_path = chosen_workspace
    else:
        workspace_path = raw_workspace

    apply_workspace(workspace_path)

    if args.token:
        token = args.token
    elif args.reset_token:
        print_new_token_configuration_screen()
        token = prompt_for_token()
        if not token:
            print(f"\n{RED}[!] Client token is required to connect. Exiting.{RESET}")
            sys.exit(1)
        set_device_token(token)
        print(f"{GREEN}[+] Client token saved to config.json!{RESET}")
    else:
        saved_token = load_config().get("client_token") or load_config().get("device_token") or os.getenv("SHITCODE_CLIENT_TOKEN") or os.getenv("SHITCODE_DEVICE_TOKEN")
        if saved_token:
            token, _ = prompt_startup_token_choice(saved_token)
            if not token:
                print(f"\n{RED}[!] Client token is required to connect. Exiting.{RESET}")
                sys.exit(1)
        else:
            print_new_token_configuration_screen()
            token = prompt_for_token()
            if not token:
                print(f"\n{RED}[!] Client token is required to connect. Exiting.{RESET}")
                sys.exit(1)
            set_device_token(token)
            print(f"{GREEN}[+] Client token saved to config.json!{RESET}")

    try:
        asyncio.run(run_client_loop(
            device_token=token,
            workspace_dir=str(Path(workspace_path).resolve()),
            ask_permission=(tool_policy == "ask_everytime"),
            tool_policy=tool_policy,
            ask_on_readonly=bool(cfg.get("ask_on_readonly", False)),
            default_timeout=int(cfg.get("default_timeout", 120) or 120),
            tool_permissions=cfg.get("tool_permissions") if isinstance(cfg.get("tool_permissions"), dict) else {},
        ))
    except KeyboardInterrupt:
        print(f"\n\n{DIM}[*] ShitCode Client stopped by user.{RESET}")


if __name__ == "__main__":
    main()
