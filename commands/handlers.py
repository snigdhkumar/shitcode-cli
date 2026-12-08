"""Interactive console command dispatching and handler routines."""

from __future__ import annotations

import asyncio
import inspect
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from core.config import is_internal_client_path, load_config, save_config, set_tool_policy
from core import file_review
from core.session_state import read_session_context
from core.terminal_io import clear_screen
from core.updater import execute_update_routine
from ui.theme import AMBER, BOLD, CYAN, DIM, GREEN, ORANGE, RED, RESET, YELLOW
from ui.tui import SLASH_COMMANDS, format_policy_label, render_diff_file_list, render_file_hunks
from ui.views import print_banner


def _get_tools_map(tools_map: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Retrieve active tools mapping or dynamically fetch from shitcode module."""
    if tools_map is not None:
        return tools_map
    for mod_name in ("shitcode", "shitcode_client"):
        try:
            mod = sys.modules.get(mod_name) or __import__(mod_name)
            mapping = getattr(mod, "TOOLS_MAP", None)
            if mapping is not None:
                return mapping
        except Exception:
            pass
    try:
        from core.models import TOOLS_MAP
        return TOOLS_MAP
    except Exception:
        return {}


def _run_update_routine(skip_prompt: bool = True) -> bool:
    """Execute update routine honoring mock patches on shitcode."""
    for mod_name in ("shitcode", "shitcode_client"):
        try:
            mod = sys.modules.get(mod_name) or __import__(mod_name)
            fn = getattr(mod, "execute_update_routine", None)
            if fn is not None:
                return fn(skip_prompt=skip_prompt)
        except Exception:
            pass
    return execute_update_routine(skip_prompt=skip_prompt)


def handle_interactive_help():
    """Print available Antigravity-style slash commands."""
    print(f"\n{ORANGE}╭─ ShitCode CLI Slash Commands ──────────────────────────────────────────╮{RESET}")
    for cmd, desc in SLASH_COMMANDS:
        print(f"{ORANGE}│{RESET}  {BOLD}{cmd:<14}{RESET} {DIM}{desc[:54]:<54}{RESET} {ORANGE}│{RESET}")
    print(f"{ORANGE}╰────────────────────────────────────────────────────────────────────────╯{RESET}")
    print(f"  {DIM}Type {BOLD}/{RESET}{DIM} for live autocomplete · {BOLD}Ctrl+O{RESET}{DIM} expand output · {BOLD}ESC{RESET}{DIM} restore banner.{RESET}\n")


def handle_interactive_status(state: Any, tools_map: Optional[Dict[str, Any]] = None):
    """Display connection status, latency, uptime, policy, pending files & session info."""
    active_tools = _get_tools_map(tools_map)
    uptime_sec = int(time.time() - getattr(state, "start_time", time.time()))
    mins, secs = divmod(uptime_sec, 60)
    hrs, mins = divmod(mins, 60)
    uptime_str = f"{hrs}h {mins}m {secs}s" if hrs else f"{mins}m {secs}s"
    auth_email = getattr(state, "user_email", "user") or "user"
    device_name = getattr(state, "device_name", "Local PC")
    session_id = getattr(state, "session_id", "unknown")
    workspace_dir = getattr(state, "workspace_dir", ".")
    policy_str = format_policy_label(getattr(state, "tool_policy", "auto"))
    lat = getattr(state, "ws_latency_ms", None)
    lat_str = f"{lat}ms" if lat is not None else "measuring..."
    pending_cnt = len(file_review.list_pending_changes(workspace_dir))
    req_view = "Enlarged (Ctrl+O)" if getattr(state, "expanded_request_view", False) else "Compact (Ctrl+O)"

    is_conn = bool(getattr(state, "ws_connected", False))
    ws_st = str(getattr(state, "ws_status", "connected" if is_conn else "disconnected") or "").lower()
    if is_conn or ws_st == "connected":
        status_badge = f"{GREEN}ONLINE{RESET}"
    elif ws_st == "reconnecting":
        status_badge = f"{YELLOW}RECONNECTING{RESET}"
    elif ws_st == "connecting":
        status_badge = f"{YELLOW}CONNECTING{RESET}"
    else:
        status_badge = f"{RED}DISCONNECTED{RESET}"

    print(f"""
{CYAN}╭─ Client Status ────────────────────────────────────────────────────────╮{RESET}
{CYAN}│{RESET}  ● Status:      {status_badge} {DIM}(Authenticated as "{auth_email}" '{device_name}'){RESET}
{CYAN}│{RESET}  Latency:       {lat_str:<54}{CYAN}│{RESET}
{CYAN}│{RESET}  Session ID:    {session_id:<54}{CYAN}│{RESET}
{CYAN}│{RESET}  Workspace:     {workspace_dir:<54}{CYAN}│{RESET}
{CYAN}│{RESET}  Tool Policy:   {policy_str:<54}{CYAN}│{RESET}
{CYAN}│{RESET}  Pending Files: {str(pending_cnt) + ' file(s) (/diff to review)':<54}{CYAN}│{RESET}
{CYAN}│{RESET}  Request View:  {req_view:<54}{CYAN}│{RESET}
{CYAN}│{RESET}  Uptime:        {uptime_str:<54}{CYAN}│{RESET}
{CYAN}│{RESET}  Active Tools:  {len(active_tools):<54}{CYAN}│{RESET}
{CYAN}╰────────────────────────────────────────────────────────────────────────╯{RESET}
  {DIM}Type {BOLD}/diff{RESET}{DIM}, {BOLD}/permissions{RESET}{DIM}, {BOLD}/context{RESET}{DIM}, or press ESC to restore banner.{RESET}
""")


def handle_interactive_diff(arg: str, state: Any):
    """Handle /diff subcommands: list, inspect <n>, accept <n|all> [hunk], reject <n|all> [hunk]."""
    ws_dir = getattr(state, "workspace_dir", ".")
    pending = file_review.list_pending_changes(ws_dir)
    tokens = arg.strip().split()

    if not tokens:
        render_diff_file_list(pending)
        return

    sub = tokens[0].lower()
    if sub.isdigit():
        idx = int(sub)
        if idx < 1 or idx > len(pending):
            print(f"\n  {RED}[!] Invalid file number '{idx}'. Run /diff to see pending files.{RESET}\n")
            return
        render_file_hunks(pending[idx - 1], idx)
        return

    if sub in ("accept", "a"):
        if len(tokens) < 2:
            print(f"\n  {YELLOW}Usage: /diff accept <file_num|all> [hunk_num]{RESET}\n")
            return
        target = tokens[1].lower()
        if target == "all":
            res = file_review.review_all_file_changes("accept", ws_dir)
            print(f"\n  {GREEN}[+] Accepted {res.get('processed', 0)} pending file change(s).{RESET}\n")
            return
        if not target.isdigit():
            print(f"\n  {RED}[!] Specify a file number or 'all'.{RESET}\n")
            return
        idx = int(target)
        if idx < 1 or idx > len(pending):
            print(f"\n  {RED}[!] Invalid file number '{idx}'.{RESET}\n")
            return
        hunk_idx = (int(tokens[2]) - 1) if (len(tokens) >= 3 and tokens[2].isdigit()) else None
        res = file_review.review_file_change(pending[idx - 1]["path"], "accept", hunk_idx, ws_dir)
        if res.get("ok"):
            lbl = f"hunk #{hunk_idx + 1} in {Path(pending[idx - 1]['path']).name}" if hunk_idx is not None else Path(pending[idx - 1]["path"]).name
            print(f"\n  {GREEN}[+] Accepted {lbl}.{RESET}\n")
        else:
            print(f"\n  {RED}[!] {res.get('error', 'Failed to accept.')}{RESET}\n")
        return

    if sub in ("reject", "r"):
        if len(tokens) < 2:
            print(f"\n  {YELLOW}Usage: /diff reject <file_num|all> [hunk_num]{RESET}\n")
            return
        target = tokens[1].lower()
        if target == "all":
            if not pending:
                print(f"\n  {DIM}No pending file changes to reject.{RESET}\n")
                return
            state.pending_diff_action = {"kind": "all", "count": len(pending)}
            state.active_prompt = "confirm_diff_reject"
            print(f"\n{BOLD}{RED}[?] Confirm rejecting and reverting ALL {len(pending)} pending file(s)? [y/N]: {RESET}", end="", flush=True)
            return
        if not target.isdigit():
            print(f"\n  {RED}[!] Specify a file number or 'all'.{RESET}\n")
            return
        idx = int(target)
        if idx < 1 or idx > len(pending):
            print(f"\n  {RED}[!] Invalid file number '{idx}'.{RESET}\n")
            return
        hunk_idx = (int(tokens[2]) - 1) if (len(tokens) >= 3 and tokens[2].isdigit()) else None
        fname = Path(pending[idx - 1]["path"]).name
        state.pending_diff_action = {
            "kind": "hunk" if hunk_idx is not None else "file",
            "file_path": pending[idx - 1]["path"],
            "file_name": fname,
            "hunk_index": hunk_idx,
        }
        state.active_prompt = "confirm_diff_reject"
        desc = f"hunk #{hunk_idx + 1} in '{fname}'" if hunk_idx is not None else f"all AI changes in '{fname}'"
        print(f"\n{BOLD}{RED}[?] Confirm rejecting & reverting {desc}? [y/N]: {RESET}", end="", flush=True)
        return

    print(f"\n  {YELLOW}Usage: /diff | /diff <n> | /diff accept <n|all> [hunk] | /diff reject <n|all> [hunk]{RESET}\n")


def handle_interactive_permissions(arg: str, state: Any):
    """Handle /permissions [auto|workspace_only|ask_everytime|custom] or /permissions <tool> <allow|ask|disallow|reset>."""
    tokens = arg.strip().split()
    if not tokens:
        pol = getattr(state, "tool_policy", "auto")
        overrides = getattr(state, "tool_permissions", None) or {}
        print(f"\n{ORANGE}╭─ Tool Permissions ─────────────────────────────────────────────────────╮{RESET}")
        print(f"  Active Policy: {BOLD}{format_policy_label(pol)}{RESET} {DIM}({pol}){RESET}")
        if overrides:
            print(f"  Custom Overrides ({len(overrides)}):")
            for k, v in sorted(overrides.items()):
                col = GREEN if v == "allow" else (RED if v == "disallow" else YELLOW)
                print(f"    - {CYAN}{k:<20}{RESET} -> {col}{v}{RESET}")
        else:
            print(f"  {DIM}No per-tool overrides configured.{RESET}")
        print(f"{ORANGE}╰────────────────────────────────────────────────────────────────────────╯{RESET}")
        print(f"  {DIM}Switch policy: {BOLD}/permissions auto | workspace_only | ask_everytime | custom{RESET}")
        print(f"  {DIM}Per-tool rule: {BOLD}/permissions <tool_name> <allow|ask|disallow|reset>{RESET}\n")
        return

    first = tokens[0].lower()
    if first in ("auto", "workspace_only", "ask_everytime", "custom") and len(tokens) == 1:
        clean = set_tool_policy(first)
        state.tool_policy = clean
        state.ask_permission = (clean == "ask_everytime")
        state.recently_changed_fields.add("security")
        print(f"\n  {GREEN}[+] Tool Policy updated to: {format_policy_label(clean)} ({clean}){RESET}\n")
        return

    if len(tokens) >= 2:
        tool_name = tokens[0].strip()
        decision = tokens[1].strip().lower()
        if decision not in ("allow", "ask", "disallow", "reset"):
            print(f"\n  {RED}[!] Invalid decision '{decision}'. Use: allow | ask | disallow | reset{RESET}\n")
            return
        cfg = load_config()
        perms = dict(cfg.get("tool_permissions") or {})
        if decision == "reset":
            perms.pop(tool_name, None)
        else:
            perms[tool_name] = decision
        cfg["tool_permissions"] = perms
        save_config(cfg)
        state.tool_permissions = perms
        print(f"\n  {GREEN}[+] Tool '{tool_name}' rule set to '{decision}'.{RESET}\n")
        return

    print(f"\n  {YELLOW}Usage: /permissions [auto|workspace_only|ask_everytime|custom] or /permissions <tool> <allow|ask|disallow|reset>{RESET}\n")


def handle_interactive_context():
    """Display active workspace CONTEXT.md and HISTORY.md."""
    data = read_session_context()
    print(f"\n{CYAN}╭─ Active Workspace Context ({data.get('workspace_dir', '.')}) ───────────────────────╮{RESET}")
    print(f"{BOLD}CONTEXT.md ({data.get('context_chars', 0)} chars):{RESET}")
    print(data.get("context_md", "(Empty)"))
    print(f"{DIM}──────────────────────────────────────────────────────────────────────────{RESET}")
    print(f"{BOLD}HISTORY.md:{RESET}")
    print(data.get("history_md", "(Empty)"))
    print()


def handle_interactive_tools(tools_map: Optional[Dict[str, Any]] = None):
    """Dynamically display all registered tools."""
    active_tools = _get_tools_map(tools_map)
    print(f"\n{BOLD}{ORANGE}● Active Coding Agent Tools ({len(active_tools)} registered):{RESET}")
    for name, fn in sorted(active_tools.items()):
        doc = inspect.getdoc(fn) or "No description"
        first_line = doc.splitlines()[0]
        mod = getattr(fn, "__module__", "tool").split(".")[-1]
        print(f"  {CYAN}{name:<18}{RESET} {DIM}[{mod}]{RESET} {first_line[:65]}")
    print(f"  {DIM}Type any command, or press ESC (or 'clear') to return to banner.{RESET}\n")


_BG_TASKS: set[asyncio.Task] = set()


def _track_bg_task(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    return task


def _get_running_loop_safe() -> Optional[asyncio.AbstractEventLoop]:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def handle_interactive_screenshots(arg: str, state: Any):
    """Handle /screenshots [list | <n> | open [n] | folder | clear [--files]]."""
    from commands.cli_commands import _open_in_file_manager
    from tools.browser.manager import SCREENSHOTS_DIR

    tokens = arg.strip().split()
    sub = tokens[0].lower() if tokens else "list"
    shots = list(getattr(state, "session_screenshots", None) or [])

    if sub in ("folder", "dir"):
        SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        print(f"\n  {GREEN}[+] Opening screenshots folder:{RESET} {SCREENSHOTS_DIR}\n")
        _open_in_file_manager(SCREENSHOTS_DIR)
        return

    if sub == "clear":
        delete_files = any(t.lower() in ("--files", "--disk", "all") for t in tokens[1:])
        if delete_files:
            removed = 0
            for item in shots:
                p = Path(str(item.get("path") or ""))
                if p.is_file():
                    try:
                        p.unlink()
                        removed += 1
                    except Exception:
                        pass
            state.session_screenshots = []
            print(f"\n  {GREEN}[+] Cleared session screenshots and deleted {removed} file(s).{RESET}\n")
        else:
            state.session_screenshots = []
            print(f"\n  {GREEN}[+] Cleared session screenshots list.{RESET} {DIM}(Files kept in {SCREENSHOTS_DIR}){RESET}\n")
        return

    if sub.isdigit() or (sub == "open" and len(tokens) >= 2 and tokens[1].isdigit()):
        idx = int(sub) if sub.isdigit() else int(tokens[1])
        if idx < 1 or idx > len(shots):
            print(f"\n  {RED}[!] Invalid screenshot number '{idx}'. Run /screenshots to see captured items.{RESET}\n")
            return
        target = Path(str(shots[idx - 1].get("path") or ""))
        if not target.is_file():
            print(f"\n  {RED}[!] Screenshot file no longer exists on disk: {target}{RESET}\n")
            return
        print(f"\n  {GREEN}[+] Opening screenshot #{idx}:{RESET} {target}\n")
        _open_in_file_manager(target)
        return

    if sub == "open":
        SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        print(f"\n  {GREEN}[+] Opening screenshots folder:{RESET} {SCREENSHOTS_DIR}\n")
        _open_in_file_manager(SCREENSHOTS_DIR)
        return

    # Default: list session screenshots
    print(f"\n{ORANGE}╭─ Session Screenshots ({len(shots)}) ─────────────────────────────────────────────╮{RESET}")
    if not shots:
        print(f"  {DIM}No screenshots captured in this session yet.{RESET}")
        print(f"  {DIM}When AI captures a desktop or browser screenshot, it will appear here.{RESET}")
    else:
        for i, item in enumerate(shots, 1):
            t_s = item.get("time", "")
            tool_s = item.get("tool", "screenshot")
            fp = str(item.get("path") or "")
            fname = Path(fp).name if fp else "screenshot"
            exists_mark = "" if (fp and Path(fp).is_file()) else f" {RED}(missing){RESET}"
            print(f"  {BOLD}{i:>2}.{RESET} {CYAN}{fname}{RESET}{exists_mark} {DIM}[{tool_s} · {t_s}]{RESET}")
            print(f"      {DIM}{fp}{RESET}")
    print(f"{ORANGE}╰────────────────────────────────────────────────────────────────────────╯{RESET}")
    print(f"  {DIM}Commands: {BOLD}/screenshots <n>{RESET}{DIM} open image · {BOLD}/screenshots folder{RESET}{DIM} · {BOLD}/screenshots clear{RESET}\n")


def handle_interactive_browser(arg: str, in_session: bool = False):
    """Handle interactive browser commands (open, close, status, install, clean)."""
    prefix = "/browser" if in_session else "shitcode browser"
    subparts = arg.strip().split(maxsplit=1)
    subcmd = subparts[0].lower() if subparts else "status"
    subarg = subparts[1].strip() if len(subparts) > 1 else ""

    try:
        from core.browser_installer import (
            ensure_browser_installed,
            get_playwright_browsers_dir,
            is_browser_ready,
            is_chromium_installed,
            is_playwright_installed,
        )
        from tools.browser.manager import BrowserManager, PROFILE_DIR
    except ImportError as e:
        print(f"\n{RED}[!] Browser module error: {e}{RESET}\n")
        return

    mgr = BrowserManager.get_instance()
    running_loop = _get_running_loop_safe()

    if subcmd in ("status", "info"):
        ready = is_browser_ready()
        pw_ok = is_playwright_installed()
        cr_ok = is_chromium_installed()
        active = mgr.is_active()
        browsers_dir = get_playwright_browsers_dir()
        profile_exists = PROFILE_DIR.exists() and any(PROFILE_DIR.iterdir()) if PROFILE_DIR.exists() else False

        ready_str = f"{GREEN}Installed & Ready{RESET}" if ready else f"{YELLOW}Not Installed (Run '{prefix} install'){RESET}"
        active_str = f"{GREEN}Active Tab ({mgr._page.url}){RESET}" if (active and mgr._page) else f"{DIM}Inactive{RESET}"
        mode_str = f"{CYAN}Headless (VPS/Background){RESET}" if mgr._is_headless else f"{CYAN}Headed (Visible Window){RESET}"
        profile_str = f"{GREEN}Saved logins/cookies present{RESET}" if profile_exists else f"{DIM}Fresh profile{RESET}"

        pw_str = f"{GREEN}[✓]{RESET} playwright" if pw_ok else f"{RED}[x]{RESET} playwright {RED}(missing){RESET}"
        cr_str = f"{GREEN}[✓]{RESET} self-contained binary" if cr_ok else f"{RED}[x]{RESET} chromium {RED}(missing){RESET}"

        print(f"\n{BOLD}ShitCode Browser Automation Status:{RESET}")
        print(f"  * Engine:     {ready_str}")
        print(f"  * Package:    {pw_str}")
        print(f"  * Chromium:   {cr_str}")
        print(f"  * Location:   {browsers_dir}")
        print(f"  * Profile:    {profile_str} ({PROFILE_DIR.name})")
        print(f"  * Session:    {active_str} {DIM}({mode_str}){RESET}\n")

    elif subcmd in ("clean", "reset-profile", "clear-profile"):
        import shutil
        if mgr.is_active():
            print(f"\n{YELLOW}[*] Closing active browser before cleaning...{RESET}")
            try:
                if running_loop:
                    async def _close_and_clean():
                        await mgr.close()
                        if PROFILE_DIR.exists():
                            shutil.rmtree(PROFILE_DIR, ignore_errors=True)
                        print(f"\n{GREEN}[✓] Browser user profile wiped clean ({PROFILE_DIR.name}). Cookies and logins reset.{RESET}\n")
                    _track_bg_task(_close_and_clean())
                    return
                else:
                    asyncio.run(mgr.close())
            except Exception:
                pass
        if PROFILE_DIR.exists():
            shutil.rmtree(PROFILE_DIR, ignore_errors=True)
            print(f"\n{GREEN}[✓] Browser user profile wiped clean ({PROFILE_DIR.name}). Cookies and logins reset.{RESET}\n")
        else:
            print(f"\n{DIM}[i] Profile directory already clean.{RESET}\n")

    elif subcmd in ("install", "setup", "download"):
        print(f"\n{BOLD}{CYAN}[*] Checking browser dependencies...{RESET}")
        if running_loop:
            async def _do_install():
                success, msg = await asyncio.to_thread(ensure_browser_installed, True)
                if success:
                    print(f"{GREEN}[✓] Browser engine is ready! Run '{prefix} open <url>' or let AI control it.{RESET}\n")
                else:
                    print(f"{RED}[!] Browser installation error: {msg}{RESET}\n")
            _track_bg_task(_do_install())
        else:
            success, msg = ensure_browser_installed(interactive=True)
            if success:
                print(f"{GREEN}[✓] Browser engine is ready! Run '{prefix} open <url>' or let AI control it.{RESET}\n")
            else:
                print(f"{RED}[!] Browser installation error: {msg}{RESET}\n")

    elif subcmd in ("open", "launch", "goto"):
        url = subarg or "https://google.com"
        print(f"\n{CYAN}[*] Launching browser to '{url}'...{RESET}")
        try:
            if running_loop:
                async def _do_open():
                    res = await mgr.open(url)
                    if res.get("success"):
                        msg = res.get("message") or res.get("warning") or f"Browser opened to {url}"
                        print(f"{GREEN}[✓] {msg}{RESET}\n")
                    else:
                        print(f"{RED}[!] {res.get('error')}{RESET}\n")
                _track_bg_task(_do_open())
            else:
                res = asyncio.run(mgr.open(url))
                if res.get("success"):
                    msg = res.get("message") or res.get("warning") or f"Browser opened to {url}"
                    print(f"{GREEN}[✓] {msg}{RESET}\n")
                else:
                    print(f"{RED}[!] {res.get('error')}{RESET}\n")
        except Exception as e:
            print(f"{RED}[!] Failed to open browser: {e}{RESET}\n")

    elif subcmd in ("close", "exit", "stop"):
        if not mgr.is_active():
            print(f"\n{DIM}[i] No active browser session to close.{RESET}\n")
            return
        print(f"\n{CYAN}[*] Closing browser session...{RESET}")
        try:
            if running_loop:
                async def _do_close():
                    res = await mgr.close()
                    print(f"{GREEN}[✓] {res.get('message', 'Closed.')}{RESET}\n")
                _track_bg_task(_do_close())
            else:
                res = asyncio.run(mgr.close())
                print(f"{GREEN}[✓] {res.get('message', 'Closed.')}{RESET}\n")
        except Exception as e:
            print(f"{RED}[!] Error closing browser: {e}{RESET}\n")

    else:
        print(f"""
{BOLD}Usage: {prefix} <command>{RESET}
  {prefix} open [url]   Launch browser window and open URL
  {prefix} close        Close active browser session
  {prefix} status       Check if Playwright & Chromium are installed
  {prefix} install      Download & install automated Chromium browser
  {prefix} clean        Reset browser cookies and saved logins
""")


def process_command(cmd_raw: str, state: Any, tools_map: Optional[Dict[str, Any]] = None):
    """Execute an interactive CLI command (synchronous & non-blocking)."""
    if not cmd_raw:
        return

    parts = cmd_raw.split(maxsplit=1)
    action = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if action in ("help", "?", "/help"):
        handle_interactive_help()

    elif action in ("update", "/update", "upgrade"):
        skip_confirm = "-y" in arg.lower() or "--yes" in arg.lower()
        if skip_confirm:
            _run_update_routine(skip_prompt=True)
        else:
            state.active_prompt = "confirm_update"
            print(f"\n{BOLD}{YELLOW}[?] Are you sure you want to update to the latest CLI version? [y/N]: {RESET}", end="", flush=True)

    elif action in ("browser", "/browser"):
        handle_interactive_browser(arg, in_session=True)

    elif action in ("screenshots", "/screenshots", "screenshot", "/screenshot", "media", "/media"):
        handle_interactive_screenshots(arg, state)

    elif action in ("status", "/status"):
        handle_interactive_status(state, tools_map=tools_map)

    elif action in ("tools", "/tools"):
        handle_interactive_tools(tools_map=tools_map)

    elif action in ("expand", "/expand", "verbose", "view", "toggle", "ctrl+o"):
        state.expanded_request_view = not getattr(state, "expanded_request_view", False)
        clear_screen()
        print_banner(state, tools_map=tools_map)
        from core.tunnel import render_request_history
        render_request_history(state)

    elif action in ("clear", "cls", "/clear", "esc", "escape"):
        if action in ("clear", "cls", "/clear"):
            state.request_history = []
            state.last_ai_request = None
        clear_screen()
        print_banner(state, tools_map=tools_map)

    elif action in ("diff", "/diff", "files", "/files"):
        handle_interactive_diff(arg, state)

    elif action in ("permissions", "/permissions", "policy", "/policy"):
        handle_interactive_permissions(arg, state)

    elif action in ("context", "/context"):
        handle_interactive_context()

    elif action in ("skills", "/skills", "skill", "/skill"):
        import os
        import shlex
        from commands.cli_commands import handle_skills_command
        try:
            sk_args = [tok.strip("\"'") for tok in shlex.split(arg, posix=(os.name != "nt"))] if arg else []
        except ValueError:
            sk_args = [tok.strip("\"'") for tok in arg.split()]
        handle_skills_command(sk_args, in_session=True)

    elif action in ("path", "/path", "where", "/where"):
        from commands.cli_commands import handle_path_command
        handle_path_command()

    elif action in ("reconnect", "/reconnect"):
        print(f"\n  {CYAN}[*] Reconnecting to ShitCode Cloud Gateway...{RESET}\n")
        state.force_reconnect = True
        ws = getattr(state, "ws", None)
        if ws:
            asyncio.create_task(ws.close())

    elif action in ("perm", "permission", "/perm"):
        new_perm = not getattr(state, "ask_permission", False)
        new_mode_str = "Interactive Approval (Ask)" if new_perm else "Auto-Approve"
        state.active_prompt = "confirm_perm"
        print(f"\n{BOLD}{YELLOW}[?] Confirm changing Security Mode to '{new_mode_str}'? [Y/n]{RESET}", flush=True)

    elif action in ("workspace", "cd", "/workspace"):
        target_path_str = arg.strip("\"' ")
        if not target_path_str:
            state.active_prompt = "input_workspace"
            current_ws = getattr(state, "workspace_dir", ".")
            print(f"\n{AMBER}● Current Workspace:{RESET} {current_ws}\n"
                  f"{BOLD}{ORANGE}[?] Enter new project workspace directory (or press ESC to cancel):{RESET}", flush=True)
            return

        new_path = Path(target_path_str).expanduser().resolve()
        if is_internal_client_path(new_path):
            print(f"\n{RED}[!] Warning:{RESET} Cannot set workspace to internal ShitCode client directory.\n")
            return

        state.pending_workspace_target = str(new_path)
        state.active_prompt = "confirm_workspace"
        print(f"\n{BOLD}{YELLOW}[?] Confirm switching workspace to '{new_path}'? [Y/n]{RESET}", flush=True)

    elif action in ("token", "/token") and arg.lower() not in ("reset", "clear"):
        cfg = load_config()
        tok = cfg.get("client_token") or cfg.get("device_token") or ""
        masked = f"{tok[:10]}...{tok[-6:]}" if len(tok) > 16 else "(no token)"
        print(f"\n{CYAN}● Stored Client Token:{RESET} {masked}")
        print(f"  {DIM}Tip: You can edit 'config.json' directly or run 'reset token' to configure a new one.{RESET}\n")

    elif action in ("reset", "/reset", "reset-token", "/reset-token") or (action in ("token", "/token") and arg.lower() in ("reset", "clear")):
        state.active_prompt = "confirm_reset_token"
        print(f"\n{BOLD}{YELLOW}[?] Are you sure you want to reset your saved device token? This will disconnect the active session. [y/N]{RESET}", flush=True)

    elif action in ("quit", "exit", "/quit", "/exit", "q"):
        print(f"\n{DIM}[*] Disconnecting client...{RESET}")
        state.is_running = False
        ws = getattr(state, "ws", None)
        if ws:
            asyncio.create_task(ws.close())

    else:
        print(f"{DIM}[?] Unknown command '{action}'. Type 'help' for available commands.{RESET}")
