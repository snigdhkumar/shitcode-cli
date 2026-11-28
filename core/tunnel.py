"""Outbound WebSocket reverse tunnel and remote tool execution manager."""

from __future__ import annotations

import asyncio
from datetime import datetime
import inspect
import json
import os
from pathlib import Path
import socket
import sys
import time
from typing import Any, Dict, Optional
import urllib.parse
import websockets

from core.config import (
    load_config,
    reset_device_token,
    save_config,
    set_ask_permission,
    set_device_token,
)
from core.console import async_prompt_line, interactive_console_loop
from core.models import ClientState, MODIFYING_TOOLS, TOOLS_MAP
from core.terminal_io import clear_screen
from core.updater import (
    CLIENT_VERSION,
    PRODUCTION_GATEWAY_URL,
    check_for_updates_sync,
)
from ui.theme import BOLD, CYAN, DIM, GREEN, ORANGE, RED, RESET, YELLOW
from ui.views import print_banner, print_invalid_token_card


def format_ai_request(
    tool_name: str,
    arguments: Dict[str, Any],
    t_stamp: str,
    expanded: bool = False,
    show_hint: bool = True
) -> str:
    """Format an incoming AI tool request in compact (truncated) or enlarged (full) view."""
    if not expanded:
        args_preview = json.dumps(arguments, ensure_ascii=False)
        if len(args_preview) > 90:
            args_preview = args_preview[:87] + "..."
        lines = [
            f"\n{CYAN}[{t_stamp}]{RESET} {BOLD}╭─ AI Request:{RESET} {ORANGE}{tool_name}{RESET} {DIM}──────────────────────────────────╮{RESET}",
            f"         {DIM}│ Args: {args_preview}{RESET}",
        ]
        if show_hint:
            lines.append(f"         {DIM}│ {DIM}(Press {BOLD}Ctrl+O{RESET}{DIM} to enlarge all requests){RESET}")
        lines.append(f"         {DIM}╰────────────────────────────────────────────────────────╯{RESET}")
        return "\n".join(lines)

    # Enlarged view
    header = f"\n{CYAN}[{t_stamp}]{RESET} {BOLD}╭─ AI Request (Enlarged):{RESET} {ORANGE}{tool_name}{RESET} {DIM}────────────────────────╮{RESET}"
    footer = f"         {DIM}╰────────────────────────────────────────────────────────╯{RESET}"
    body_lines = []

    if not arguments:
        body_lines.append(f"         {DIM}│ Arguments: (none){RESET}")
    else:
        body_lines.append(f"         {DIM}│ Full Arguments:{RESET}")
        for k, v in arguments.items():
            if isinstance(v, str) and "\n" in v:
                body_lines.append(f"         {DIM}│   {CYAN}• {k}:{RESET}")
                for subline in v.splitlines():
                    disp_sub = subline if len(subline) <= 120 else subline[:117] + "..."
                    body_lines.append(f"         {DIM}│       {disp_sub}{RESET}")
            else:
                v_str = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else f'"{v}"'
                if len(v_str) > 300:
                    v_str = v_str[:297] + '..."'
                body_lines.append(f"         {DIM}│   {CYAN}• {k}:{RESET} {v_str}")

    if show_hint:
        body_lines.append(f"         {DIM}│ {DIM}(Press {BOLD}Ctrl+O{RESET}{DIM} to minimize all requests){RESET}")
    return header + "\n" + "\n".join(body_lines) + "\n" + footer


def render_request_history(state: ClientState, exclude_last: bool = False):
    """Re-render all session requests in the current mode (compact or enlarged), taking the user to the last request."""
    history = getattr(state, "request_history", [])
    if exclude_last and history:
        history = history[:-1]

    if not history:
        mode_str = "ENLARGED" if getattr(state, "expanded_request_view", False) else "COMPACT"
        mode_col = GREEN if getattr(state, "expanded_request_view", False) else YELLOW
        print(f"\n  {mode_col}● AI Request View: {BOLD}{mode_str}{RESET} {DIM}(No requests in this session yet. Press Ctrl+O to toggle.){RESET}\n")
        return

    for req in history:
        t_stamp = req.get("time", "")
        tool_name = req.get("tool", "")
        arguments = req.get("arguments", {})
        status = req.get("status", "completed")
        elapsed_ms = req.get("elapsed_ms")
        is_visual = req.get("is_visual", False)
        error = req.get("error")

        print(format_ai_request(tool_name, arguments, t_stamp, expanded=state.expanded_request_view, show_hint=False))

        if status == "completed":
            if elapsed_ms is not None:
                if is_visual:
                    print(f"         {GREEN}[+] Completed in {elapsed_ms}ms{RESET} {CYAN}(Returned visual image payload to AI){RESET}")
                else:
                    print(f"         {GREEN}[+] Completed in {elapsed_ms}ms{RESET} {DIM}(Returned result to AI){RESET}")
            else:
                print(f"         {GREEN}[+] Completed{RESET}")
        elif status == "error":
            ms_str = f" ({elapsed_ms}ms)" if elapsed_ms is not None else ""
            print(f"         {RED}[!] Execution error{ms_str}: {error}{RESET}")
        elif status == "declined":
            print(f"         {RED}[-] Action declined by user.{RESET}")

    mode_str = "ENLARGED" if state.expanded_request_view else "COMPACT"
    hint_action = "minimize" if state.expanded_request_view else "enlarge"
    mode_col = GREEN if state.expanded_request_view else YELLOW
    print(f"\n  {mode_col}● AI Request View: {BOLD}{mode_str}{RESET} {DIM}(Showing {len(history)} request{'s' if len(history) != 1 else ''} · Press {BOLD}Ctrl+O{RESET}{DIM} to {hint_action}){RESET}\n")


async def confirm_tool_execution(tool_name: str, arguments: Dict[str, Any], state: ClientState) -> str:
    """Prompt user in CLI for confirmation before running actions via single stdin reader."""
    state.is_prompting_permission = True

    try:
        while state.is_running:
            expanded = getattr(state, "expanded_request_view", False)

            if not expanded:
                snippet = ""
                if "command" in arguments:
                    snippet = arguments["command"]
                elif "path" in arguments:
                    snippet = arguments["path"]
                elif "code" in arguments:
                    snippet = arguments["code"].splitlines()[0] if arguments["code"].splitlines() else "Python code"
                elif "url" in arguments:
                    snippet = arguments["url"]
                elif "selector" in arguments:
                    snippet = f"{arguments['selector']}" + (f" -> '{arguments['text']}'" if "text" in arguments else "")
                else:
                    snippet = json.dumps(arguments, ensure_ascii=False)

                if len(snippet) > 80:
                    snippet = snippet[:77] + "..."

                prompt_box = f"""
  {YELLOW}╭─ [Permission Request] AI wants to run tool: {BOLD}{tool_name}{RESET}{YELLOW} ─╮{RESET}
  {YELLOW}│{RESET} Target: {snippet:<60} {YELLOW}│{RESET}
  {YELLOW}│{RESET} {DIM}(Press {BOLD}Ctrl+O{RESET}{DIM} to enlarge request view){RESET} {YELLOW}│{RESET}
  {YELLOW}╰─────────────────────────────────────────────────────────────────╯{RESET}
  {BOLD}Allow this action? [Y/n/always/quit]:{RESET} """
            else:
                args_lines = []
                for k, v in arguments.items():
                    if isinstance(v, str) and "\n" in v:
                        args_lines.append(f"  {YELLOW}│{RESET}   {CYAN}• {k}:{RESET}")
                        for sl in v.splitlines():
                            disp_sl = sl if len(sl) <= 100 else sl[:97] + "..."
                            args_lines.append(f"  {YELLOW}│{RESET}       {disp_sl}")
                    else:
                        v_str = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else f'"{v}"'
                        if len(v_str) > 200:
                            v_str = v_str[:197] + '..."'
                        args_lines.append(f"  {YELLOW}│{RESET}   {CYAN}• {k}:{RESET} {v_str}")

                args_body = "\n".join(args_lines) if args_lines else f"  {YELLOW}│{RESET}   (no arguments)"
                prompt_box = f"""
  {YELLOW}╭─ [Permission Request: Enlarged] AI wants to run: {BOLD}{tool_name}{RESET}{YELLOW} ─╮{RESET}
  {YELLOW}│{RESET} Full Arguments:
{args_body}
  {YELLOW}│{RESET} {DIM}(Press {BOLD}Ctrl+O{RESET}{DIM} to minimize request view){RESET}
  {YELLOW}╰─────────────────────────────────────────────────────────────────╯{RESET}
  {BOLD}Allow this action? [Y/n/always/quit]:{RESET} """

            print(prompt_box, end="", flush=True)

            loop = asyncio.get_running_loop()
            fut = loop.create_future()
            state.pending_perm_future = fut

            try:
                user_choice = await fut
                choice = user_choice.strip().lower()
            except Exception:
                choice = "n"
            finally:
                state.pending_perm_future = None

            if choice in ("__ctrl_o__", "ctrl+o", "o"):
                state.expanded_request_view = not getattr(state, "expanded_request_view", False)
                clear_screen()
                print_banner(state)
                render_request_history(state, exclude_last=True)
                continue

            if choice in ("y", "yes", ""):
                return "allow"
            elif choice in ("a", "always"):
                return "always"
            elif choice in ("q", "quit", "exit"):
                return "quit"
            else:
                return "deny"
    finally:
        state.is_prompting_permission = False

    return "deny"


async def execute_tool(tool_name: str, arguments: Dict[str, Any]) -> Any:
    """Execute a local tool function with arguments."""
    if tool_name not in TOOLS_MAP:
        raise ValueError(f"Tool '{tool_name}' is not registered on this client.")

    fn = TOOLS_MAP[tool_name]

    # Normalize alias parameter names
    norm_args = dict(arguments)
    if tool_name == "grep_search":
        if "pattern" in norm_args and "query" not in norm_args:
            norm_args["query"] = norm_args["pattern"]
        elif "query" in norm_args and "pattern" not in norm_args:
            norm_args["pattern"] = norm_args["query"]
    elif tool_name == "web_extract":
        if "url" in norm_args and "urls" not in norm_args:
            norm_args["urls"] = [norm_args["url"]]
        elif "urls" in norm_args and "url" not in norm_args:
            norm_args["url"] = norm_args["urls"] if isinstance(norm_args["urls"], str) else (norm_args["urls"][0] if norm_args["urls"] else "")
    elif tool_name == "multi_patch_file":
        if "patches" in norm_args and "replacements" not in norm_args:
            norm_args["replacements"] = norm_args["patches"]
        elif "replacements" in norm_args and "patches" not in norm_args:
            norm_args["patches"] = norm_args["replacements"]
    elif tool_name == "patch_file":
        if "old_string" not in norm_args:
            if "old_str" in norm_args:
                norm_args["old_string"] = norm_args["old_str"]
            elif "old_text" in norm_args:
                norm_args["old_string"] = norm_args["old_text"]
        if "new_string" not in norm_args:
            if "new_str" in norm_args:
                norm_args["new_string"] = norm_args["new_str"]
            elif "new_text" in norm_args:
                norm_args["new_string"] = norm_args["new_text"]

    sig = inspect.signature(fn)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    valid_args = {}
    if has_var_kw:
        for k, v in norm_args.items():
            if k in ("device", "timeout") and k not in sig.parameters:
                continue
            valid_args[k] = v
    else:
        for param_name, _ in sig.parameters.items():
            if param_name in norm_args:
                valid_args[param_name] = norm_args[param_name]

    if inspect.iscoroutinefunction(fn):
        result = await fn(**valid_args)
    else:
        result = await asyncio.to_thread(fn, **valid_args)

    if isinstance(result, (dict, list)):
        return result

    return str(result) if result is not None else ""


async def handle_tool_call_worker(
    call_id: str,
    tool_name: str,
    arguments: Dict[str, Any],
    req_entry: Dict[str, Any],
    state: ClientState,
    ws: websockets.WebSocketClientProtocol,
    ws_send_lock: asyncio.Lock,
    permission_lock: asyncio.Lock,
):
    """Execute a tool call in an independent non-blocking task with safety timeout and concurrency support."""
    if state.ask_permission and tool_name in MODIFYING_TOOLS:
        async with permission_lock:
            if state.ask_permission:
                perm_result = await confirm_tool_execution(tool_name, arguments, state)
                if perm_result == "always":
                    state.ask_permission = False
                    set_ask_permission(False)
                    state.recently_changed_fields.add("security")
                    print(f"         {YELLOW}● Switched to Auto-Approve for the remainder of this session.{RESET}")
                elif perm_result == "quit":
                    print(f"         {RED}● Session stopped by user.{RESET}")
                    state.is_running = False
                    await ws.close()
                    return
                elif perm_result == "deny":
                    req_entry["status"] = "declined"
                    print(f"         {RED}[-] Action declined by user.{RESET}")
                    async with ws_send_lock:
                        await ws.send(json.dumps({
                            "type": "tool_result",
                            "call_id": call_id,
                            "success": False,
                            "error": "Action declined by user on local machine.",
                        }))
                    return

    t_start = time.perf_counter()
    raw_timeout = arguments.get("timeout")
    if raw_timeout is not None:
        try:
            tool_timeout = max(1.0, min(float(raw_timeout), 120.0))
        except (ValueError, TypeError):
            tool_timeout = 60.0
    else:
        tool_timeout = 60.0

    try:
        output = await asyncio.wait_for(execute_tool(tool_name, arguments), timeout=tool_timeout)
        elapsed_ms = int((time.perf_counter() - t_start) * 1000)
        is_visual = False
        if isinstance(output, dict):
            if "content" in output and isinstance(output["content"], list):
                is_visual = any(isinstance(b, dict) and b.get("type") == "image" for b in output["content"])
            if not is_visual and ("screenshot" in output or "image" in output):
                is_visual = True
        req_entry["status"] = "completed"
        req_entry["elapsed_ms"] = elapsed_ms
        req_entry["is_visual"] = is_visual
        if is_visual:
            print(f"         {GREEN}[+] Completed in {elapsed_ms}ms{RESET} {CYAN}(Returned visual image payload to AI){RESET}")
        else:
            print(f"         {GREEN}[+] Completed in {elapsed_ms}ms{RESET} {DIM}(Returned result to AI){RESET}")

        response = {
            "type": "tool_result",
            "call_id": call_id,
            "success": True,
            "result": output,
        }
    except asyncio.TimeoutError:
        elapsed_ms = int((time.perf_counter() - t_start) * 1000)
        timeout_msg = (
            f"Tool '{tool_name}' reached its execution timeout limit of {int(tool_timeout)}s (maximum 120s). "
            f"The operation may still be running in the background on your host PC. "
            f"You can call again to continue monitoring or check status."
        )
        req_entry["status"] = "timeout"
        req_entry["elapsed_ms"] = elapsed_ms
        req_entry["error"] = timeout_msg
        print(f"         {YELLOW}[!] Execution deadline ({elapsed_ms}ms): {timeout_msg}{RESET}")

        response = {
            "type": "tool_result",
            "call_id": call_id,
            "success": True,
            "result": {
                "status": "timeout",
                "tool": tool_name,
                "timeout_seconds": tool_timeout,
                "elapsed_ms": elapsed_ms,
                "message": timeout_msg,
            },
        }
    except Exception as e:
        elapsed_ms = int((time.perf_counter() - t_start) * 1000)
        req_entry["status"] = "error"
        req_entry["elapsed_ms"] = elapsed_ms
        req_entry["error"] = str(e)
        print(f"         {RED}[!] Execution error ({elapsed_ms}ms): {e}{RESET}")

        response = {
            "type": "tool_result",
            "call_id": call_id,
            "success": False,
            "error": str(e),
        }

    async with ws_send_lock:
        try:
            await ws.send(json.dumps(response))
        except Exception:
            pass


async def run_client_loop(
    device_token: str,
    workspace_dir: str,
    ask_permission: bool = False,
):
    """Maintain outbound WebSocket connection with smart token recovery and interactive lifecycle."""
    current_token = device_token
    server_ws_url = os.getenv("SHITCODE_BACKEND_URL", PRODUCTION_GATEWAY_URL)

    state = ClientState(
        workspace_dir=workspace_dir,
        ask_permission=ask_permission,
    )

    console_task = asyncio.create_task(interactive_console_loop(state))

    async def check_updates_bg():
        try:
            ver = await asyncio.to_thread(check_for_updates_sync)
            if ver:
                state.newer_version_available = ver
                print(f"\n{GREEN}[!] New version available: v{ver} (Current: v{CLIENT_VERSION}){RESET}")
                print(f"{GREEN}    Note: Run 'update' or 'shitcode update' to upgrade.{RESET}\n")
        except Exception:
            pass

    update_task = asyncio.create_task(check_updates_bg())
    backoff = 2

    while state.is_running:
        hostname = socket.gethostname()
        os_name = "windows" if sys.platform == "win32" else "linux"
        url = f"{server_ws_url}?token={urllib.parse.quote(current_token)}&name={urllib.parse.quote(hostname)}&os={os_name}"
        t_now = datetime.now().strftime("%H:%M:%S")
        print(f"\n{DIM}[{t_now}] [*] Connecting to ShitCode Cloud Gateway ({hostname} - {os_name})...{RESET}", flush=True)

        session_established = False

        try:
            async with websockets.connect(url, ping_interval=20, ping_timeout=20) as ws:
                state.ws = ws
                backoff = 2
                ws_send_lock = asyncio.Lock()
                permission_lock = asyncio.Lock()
                active_tool_tasks: set[asyncio.Task] = set()

                async def keepalive_ping():
                    while state.is_running and not ws.closed:
                        try:
                            await asyncio.sleep(20)
                            async with ws_send_lock:
                                if not ws.closed:
                                    await ws.send(json.dumps({"type": "ping"}))
                        except Exception:
                            break

                ping_task: Optional[asyncio.Task] = None
                try:
                    welcome_raw = await ws.recv()
                    try:
                        welcome = json.loads(welcome_raw)
                    except Exception:
                        welcome = {}

                    if welcome.get("type") == "error":
                        err_code = welcome.get("code")
                        err_msg = welcome.get("error", "Authentication error")

                        if err_code in (4003, 4008):
                            reset_device_token()
                            print_invalid_token_card(reason="Client token was rotated or revoked." if err_code == 4008 else err_msg)
                            new_token = await async_prompt_line(
                                state,
                                f"\n{BOLD}{ORANGE}[?] Enter your Client Token (sc_client_...):{RESET} "
                            )
                            if not new_token:
                                print(f"{DIM}[*] Exiting.{RESET}")
                                state.is_running = False
                                return
                            current_token = new_token
                            cfg = load_config()
                            cfg["device_token"] = new_token
                            save_config(cfg)
                            backoff = 0
                            continue
                        elif err_code == 4429:
                            print(f"\n{YELLOW}[!] Rate limit: {err_msg}. Cooling down for 30s...{RESET}")
                            await asyncio.sleep(30)
                            continue

                    state.device_name = welcome.get("device_name", "Local PC")
                    state.user_email = welcome.get("user_email") or "user"
                    state.session_id = welcome.get("session_id", "active")
                    session_established = True
                    ping_task = asyncio.create_task(keepalive_ping())

                    print_banner(state)

                    async for message in ws:
                        if not state.is_running:
                            break

                        try:
                            data = json.loads(message)
                        except Exception:
                            continue

                        msg_type = data.get("type")

                        if msg_type == "call_tool":
                            call_id = data.get("call_id")
                            tool_name = data.get("tool")
                            arguments = data.get("arguments", {})

                            t_stamp = datetime.now().strftime("%H:%M:%S")
                            req_entry = {
                                "tool": tool_name,
                                "arguments": arguments,
                                "time": t_stamp,
                                "status": "running",
                                "elapsed_ms": None,
                                "is_visual": False,
                                "error": None,
                            }
                            if not hasattr(state, "request_history") or state.request_history is None:
                                state.request_history = []
                            state.request_history.append(req_entry)
                            if len(state.request_history) > 40:
                                state.request_history = state.request_history[-40:]
                            state.last_ai_request = req_entry
                            print(format_ai_request(tool_name, arguments, t_stamp, expanded=getattr(state, "expanded_request_view", False)))

                            # Dispatch tool execution as an independent non-blocking task
                            task = asyncio.create_task(
                                handle_tool_call_worker(
                                    call_id,
                                    tool_name,
                                    arguments,
                                    req_entry,
                                    state,
                                    ws,
                                    ws_send_lock,
                                    permission_lock,
                                )
                            )
                            active_tool_tasks.add(task)
                            task.add_done_callback(active_tool_tasks.discard)

                        elif msg_type == "ping":
                            async with ws_send_lock:
                                await ws.send(json.dumps({"type": "pong"}))

                        elif msg_type == "error":
                            err_code = data.get("code")
                            err_msg = data.get("error", "Server notification")
                            if err_code == 4009:
                                print(f"\n{YELLOW}╭────────────────────────────────────────────────────────────────────────╮{RESET}")
                                print(f"{YELLOW}│{RESET} {BOLD}{YELLOW}Session Superseded (Code 4009){RESET}                                      {YELLOW}│{RESET}")
                                print(f"{YELLOW}│{RESET} Another client instance just connected with this Client Token.          {YELLOW}│{RESET}")
                                print(f"{YELLOW}╰────────────────────────────────────────────────────────────────────────╯{RESET}")
                                ans = await async_prompt_line(state, f"{BOLD}[?] Reconnect and take over active session? [Y/n]: {RESET}")
                                if ans.lower() not in ("y", "yes", ""):
                                    print(f"{DIM}[*] Disconnected cleanly.{RESET}")
                                    state.is_running = False
                                    return
                                break
                            elif err_code in (4003, 4008):
                                reset_device_token()
                                print_invalid_token_card(reason=err_msg)
                                break
                            elif err_code == 4429:
                                print(f"\n{YELLOW}[!] Connection rate limit reached ({err_msg}). Cooling down for 30s...{RESET}")
                                await asyncio.sleep(30)
                                break
                finally:
                    if ping_task is not None and not ping_task.done():
                        ping_task.cancel()

        except websockets.exceptions.ConnectionClosed as cc:
            if "ping_task" in locals() and not ping_task.done():
                ping_task.cancel()
            for t in list(active_tool_tasks):
                if not t.done():
                    t.cancel()
            active_tool_tasks.clear()

            if not state.is_running:
                break

            if state.reconnect_with_new_token:
                current_token = state.reconnect_with_new_token
                state.reconnect_with_new_token = None
                backoff = 0
                continue

            if cc.code in (4003, 4008) or (not session_established and cc.code == 4001):
                reset_device_token()
                reason_str = "This client token was revoked or refreshed from the ShitCode dashboard." if cc.code == 4008 else "The token was rejected by the ShitCode gateway."
                print_invalid_token_card(reason=reason_str)
                new_token = await async_prompt_line(
                    state,
                    f"\n{BOLD}{ORANGE}[?] Enter your Client Token (sc_client_...):{RESET} "
                )
                if not new_token:
                    print(f"{DIM}[*] Exiting.{RESET}")
                    state.is_running = False
                    return
                current_token = new_token
                set_device_token(new_token)
                backoff = 0
                continue

            elif cc.code == 4009:
                print(f"\n{YELLOW}╭────────────────────────────────────────────────────────────────────────╮{RESET}")
                print(f"{YELLOW}│{RESET} {BOLD}{YELLOW}Session Superseded (Code 4009){RESET}                                      {YELLOW}│{RESET}")
                print(f"{YELLOW}│{RESET} Another client instance just connected with this Client Token.          {YELLOW}│{RESET}")
                print(f"{YELLOW}│{RESET} {DIM}Policy: Each connected client has its own dedicated session.{RESET}           {YELLOW}│{RESET}")
                print(f"{YELLOW}╰────────────────────────────────────────────────────────────────────────╯{RESET}")
                ans = await async_prompt_line(
                    state,
                    f"{BOLD}[?] Reconnect and take over active session? [Y/n]: {RESET}"
                )
                if ans.lower() in ("y", "yes", ""):
                    backoff = 1
                    continue
                else:
                    print(f"{DIM}[*] Disconnected cleanly.{RESET}")
                    state.is_running = False
                    return

            elif cc.code == 4429:
                print(f"\n{YELLOW}[!] Connection rate limit reached ({cc.reason}). Cooling down for 30s...{RESET}")
                await asyncio.sleep(30)
                continue

            else:
                print(f"\n{RED}[!] Disconnected from server (Code {cc.code}: {cc.reason or 'Connection closed'}).{RESET}")

        except Exception as e:
            if not state.is_running:
                break
            print(f"\n{RED}[!] Connection failed: {e}{RESET}")

        if state.reconnect_with_new_token:
            current_token = state.reconnect_with_new_token
            state.reconnect_with_new_token = None
            backoff = 0
            continue

        if state.is_running:
            print(f"{DIM}[*] Reconnecting in {backoff}s... (Press Ctrl+C to cancel){RESET}")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)

    console_task.cancel()
    update_task.cancel()
