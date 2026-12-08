"""Outbound WebSocket reverse tunnel and remote tool execution manager."""

from __future__ import annotations

import asyncio
from datetime import datetime
import inspect
import json
import os
from pathlib import Path
import random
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
    set_tool_policy,
)
from core.console import async_prompt_line, interactive_console_loop
from core import file_review
from core import ipc as ipc_bridge


def _is_ws_open(ws: Any) -> bool:
    """Safely check whether a websockets client connection is open across websockets 12-17+."""
    if ws is None:
        return False
    state = getattr(ws, "state", None)
    if state is not None:
        return getattr(state, "name", str(state)).upper() == "OPEN"
    closed = getattr(ws, "closed", None)
    if closed is not None:
        return not bool(closed)
    return True
from core.models import ClientState, MODIFYING_TOOLS, TOOLS_MAP
from core.session_state import maybe_build_bootstrap_context_with_meta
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


_WORKSPACE_EDIT_TOOLS = {"write_file", "patch_file", "multi_patch_file"}


def _is_path_inside_workspace(raw_path: str, workspace_dir: str) -> bool:
    """Resolve symlinks & '..' segments and verify target path is strictly inside workspace_dir."""
    try:
        ws_root = Path(workspace_dir or os.getcwd()).resolve()
        p = Path(raw_path)
        if not p.is_absolute():
            p = ws_root / p
        resolved = p.resolve()
        return resolved == ws_root or resolved.is_relative_to(ws_root)
    except Exception:
        return False


def _requires_approval(tool_name: str, arguments: Dict[str, Any], state: ClientState) -> bool:
    """Evaluate 4-tier tool_policy ('auto' | 'workspace_only' | 'ask_everytime' | 'custom')
    and enforce state.ask_on_readonly for read-only tools.
    """
    policy = (getattr(state, "tool_policy", "") or ("ask_everytime" if state.ask_permission else "auto")).lower()
    ask_readonly = bool(getattr(state, "ask_on_readonly", False))
    if policy == "auto":
        return False
    if policy == "ask_everytime":
        if tool_name not in MODIFYING_TOOLS:
            return ask_readonly
        return True
    if policy == "custom":
        # Unset tools in custom mode default to allow so ONLY user-selected 'ask' tools prompt
        return False
    if policy == "workspace_only":
        if tool_name not in MODIFYING_TOOLS:
            return ask_readonly
        if tool_name in _WORKSPACE_EDIT_TOOLS:
            target = str(arguments.get("path") or "").strip()
            if target and _is_path_inside_workspace(target, state.workspace_dir):
                return False
            return True
        # Shell execution, code execution, browser/desktop/skill mutations always require approval
        return True
    return False


def _resolve_tool_permission(tool_name: str, arguments: Dict[str, Any], state: ClientState) -> str:
    """Resolve effective permission ('allow' | 'ask' | 'disallow').
    - Explicit per-tool rules in state.tool_permissions ('allow' | 'ask' | 'disallow') ALWAYS take precedence.
    - When a tool has no explicit override (Default):
      - 'auto': always allow
      - 'workspace_only': allow read-only & in-workspace file edits, ask for outside edits & shell/desktop/browser mutations
      - 'ask_everytime': ask for all tools (including read-only tools)
      - 'custom': unset tools default to allow so only explicitly configured tools ask or are blocked
    """
    overrides = getattr(state, "tool_permissions", None) or {}
    override = str(overrides.get(tool_name, "")).lower().strip()
    if override in ("allow", "ask", "disallow"):
        return override
    return "ask" if _requires_approval(tool_name, arguments, state) else "allow"


async def _wait_or_reconnect(state: ClientState, seconds: float) -> None:
    """Sleep up to `seconds`, waking immediately if state.reconnect_event is triggered."""
    ev = getattr(state, "reconnect_event", None)
    if ev is None:
        await asyncio.sleep(seconds)
        return
    try:
        await asyncio.wait_for(ev.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass
    finally:
        ev.clear()


def _ui_emit(_client_state: Any, _event_type: str, /, **payload: Any) -> None:
    bus = getattr(_client_state, "ui_bus", None)
    if bus is not None:
        try:
            bus.emit(_event_type, **payload)
        except Exception:
            pass


def _cprint(state: Any, *args: Any, **kwargs: Any) -> None:
    if not getattr(state, "tui_mode", False):
        print(*args, **kwargs)


async def handle_tool_call_worker(
    call_id: str,
    tool_name: str,
    arguments: Dict[str, Any],
    req_entry: Dict[str, Any],
    state: ClientState,
    ws: websockets.WebSocketClientProtocol,
    ws_send_lock: asyncio.Lock,
    permission_lock: asyncio.Lock,
    caller_id: Optional[str] = None,
):
    """Execute a tool call in an independent non-blocking task with safety timeout and concurrency support."""
    # Guard 1: Runtime dependencies downloading lock
    rt_dir = os.environ.get("SHITCODE_RUNTIME_DIR", "").strip()
    if rt_dir:
        rt_lock = Path(rt_dir) / ".bootstrap.lock"
        if rt_lock.is_file():
            busy_msg = "ShitCode desktop runtime is currently downloading. Please wait a moment and try again."
            req_entry["status"] = "error"
            req_entry["error"] = busy_msg
            ipc_bridge.emit("tool_end", call_id=call_id, tool=tool_name, status="error", elapsed_ms=0, is_visual=False, error=busy_msg)
            async with ws_send_lock:
                await ws.send(json.dumps({"type": "tool_result", "call_id": call_id, "success": False, "error": busy_msg}))
            return

    # Guard 2: Browser downloading lock (applies to both Desktop App and Standalone CLI)
    if tool_name.startswith("browser_"):
        try:
            from core.browser_installer import is_browser_downloading
            if is_browser_downloading():
                busy_msg = "ShitCode browser is currently downloading. Please wait a moment and try again."
                req_entry["status"] = "error"
                req_entry["error"] = busy_msg
                ipc_bridge.emit("tool_end", call_id=call_id, tool=tool_name, status="error", elapsed_ms=0, is_visual=False, error=busy_msg)
                _ui_emit(state, "tool_end", call_id=call_id, tool=tool_name, status="error", elapsed_ms=0, is_visual=False, error=busy_msg)
                _cprint(state, f"         {YELLOW}[!] {busy_msg}{RESET}")
                async with ws_send_lock:
                    await ws.send(json.dumps({"type": "tool_result", "call_id": call_id, "success": False, "error": busy_msg}))
                return
        except Exception:
            pass

    ipc_bridge.emit(
        "tool_start",
        call_id=call_id,
        tool=tool_name,
        arguments=arguments,
        time=req_entry.get("time"),
    )
    _ui_emit(
        state,
        "tool_start",
        call_id=call_id,
        tool=tool_name,
        arguments=arguments,
        time=req_entry.get("time"),
    )

    effective_perm = _resolve_tool_permission(tool_name, arguments, state)
    if effective_perm == "disallow":
        req_entry["status"] = "declined"
        block_msg = f"Tool '{tool_name}' is disallowed by user permission settings."
        ipc_bridge.emit(
            "tool_end",
            call_id=call_id,
            tool=tool_name,
            status="declined",
            elapsed_ms=0,
            is_visual=False,
            error=block_msg,
        )
        _ui_emit(
            state,
            "tool_end",
            call_id=call_id,
            tool=tool_name,
            status="declined",
            elapsed_ms=0,
            is_visual=False,
            error=block_msg,
        )
        _cprint(state, f"         {RED}[-] {block_msg}{RESET}")
        async with ws_send_lock:
            await ws.send(json.dumps({
                "type": "tool_result",
                "call_id": call_id,
                "success": False,
                "error": block_msg,
            }))
        return

    if effective_perm == "ask":
        async with permission_lock:
            if _resolve_tool_permission(tool_name, arguments, state) == "ask":
                if ipc_bridge.is_enabled():
                    perm_result = await ipc_bridge.request_permission(call_id, tool_name, arguments)
                elif getattr(state, "tui_mode", False) and getattr(state, "ui_bus", None) is not None:
                    perm_result = await state.ui_bus.request_permission(str(call_id), tool_name, arguments)
                else:
                    perm_result = await confirm_tool_execution(tool_name, arguments, state)
                if perm_result == "always_tool":
                    cfg = load_config()
                    perms = dict(cfg.get("tool_permissions") or {})
                    perms[tool_name] = "allow"
                    cfg["tool_permissions"] = perms
                    save_config(cfg)
                    state.tool_permissions = perms
                    _ui_emit(state, "config_updated", tool_policy=state.tool_policy, tool_permissions=perms)
                elif perm_result == "always":
                    state.ask_permission = False
                    state.tool_policy = "auto"
                    set_tool_policy("auto")
                    state.recently_changed_fields.add("security")
                    ipc_bridge.emit(
                        "config_updated",
                        ask_permission=False,
                        tool_policy="auto",
                        workspace_dir=state.workspace_dir,
                    )
                    _ui_emit(
                        state,
                        "config_updated",
                        ask_permission=False,
                        tool_policy="auto",
                        workspace_dir=state.workspace_dir,
                    )
                    _cprint(state, f"         {YELLOW}● Switched to Auto-Approve for the remainder of this session.{RESET}")
                elif perm_result == "quit":
                    _cprint(state, f"         {RED}● Session stopped by user.{RESET}")
                    state.is_running = False
                    await ws.close()
                    return
                elif perm_result == "deny":
                    req_entry["status"] = "declined"
                    ipc_bridge.emit(
                        "tool_end",
                        call_id=call_id,
                        tool=tool_name,
                        status="declined",
                        elapsed_ms=0,
                        is_visual=False,
                        error="Action declined by user on local machine.",
                    )
                    _ui_emit(
                        state,
                        "tool_end",
                        call_id=call_id,
                        tool=tool_name,
                        status="declined",
                        elapsed_ms=0,
                        is_visual=False,
                        error="Action declined by user on local machine.",
                    )
                    _cprint(state, f"         {RED}[-] Action declined by user.{RESET}")
                    async with ws_send_lock:
                        await ws.send(json.dumps({
                            "type": "tool_result",
                            "call_id": call_id,
                            "success": False,
                            "error": "Action declined by user on local machine.",
                        }))
                    return
                elif perm_result == "cancel":
                    raise asyncio.CancelledError()

    t_start = time.perf_counter()
    default_to = float(max(10, min(getattr(state, "default_timeout", 120), 120)))
    raw_timeout = arguments.get("timeout")
    if raw_timeout is not None:
        try:
            tool_timeout = max(1.0, min(float(raw_timeout), 120.0))
        except (ValueError, TypeError):
            tool_timeout = default_to
    else:
        tool_timeout = default_to

    pre_edit_snap = None
    try:
        pre_edit_snap = await asyncio.to_thread(
            ipc_bridge.capture_pre_edit_snapshot,
            tool_name,
            arguments,
            state.workspace_dir,
        )
    except Exception:
        pre_edit_snap = None

    wlog_token = None
    if pre_edit_snap and pre_edit_snap.get("write_log_path"):
        wlog_token = ipc_bridge.set_active_write_log(pre_edit_snap["write_log_path"])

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

        # Capture direct or indirect file changes for BOTH Electron IPC and standalone CLI /diff
        detected_fcs = []
        fc = ipc_bridge.extract_file_change(tool_name, arguments, output, pre_snap=pre_edit_snap)
        if fc:
            detected_fcs.append(fc)
        elif pre_edit_snap and pre_edit_snap.get("kind") in ("indirect", "git_indirect"):
            try:
                detected_fcs.extend(
                    await asyncio.to_thread(
                        ipc_bridge.detect_indirect_file_changes,
                        tool_name,
                        pre_edit_snap,
                    )
                )
            except Exception:
                pass

        summ = ipc_bridge.summarize_output(output)
        shot_path = summ.get("image_path")
        if not shot_path and is_visual:
            import re as _re
            m_shot = _re.search(r"\b((?:screenshot|desktop)_[a-zA-Z0-9_]+\.(?:png|jpg|jpeg|webp))\b", summ.get("preview") or "", _re.IGNORECASE)
            if m_shot:
                from tools.browser.manager import SCREENSHOTS_DIR
                cand = SCREENSHOTS_DIR / m_shot.group(1)
                shot_path = str(cand) if cand.is_file() else m_shot.group(1)
        if not shot_path and tool_name in ("image_inspect", "video_inspect"):
            arg_p = str((arguments or {}).get("path") or "").strip()
            if arg_p:
                shot_path = str(Path(arg_p).resolve()) if Path(arg_p).exists() else arg_p
        if shot_path:
            req_entry["image_path"] = shot_path
            shot_rec = {
                "path": shot_path,
                "tool": tool_name,
                "time": time.strftime("%H:%M:%S"),
            }
            if hasattr(state, "session_screenshots"):
                state.session_screenshots.append(shot_rec)
                if len(state.session_screenshots) > 100:
                    state.session_screenshots = state.session_screenshots[-100:]
            _ui_emit(state, "screenshot", **shot_rec)

        if ipc_bridge.is_enabled():
            for dfc in detected_fcs:
                ipc_bridge.emit("file_change", call_id=call_id, **dfc)
            ipc_bridge.emit(
                "tool_end",
                call_id=call_id,
                tool=tool_name,
                status="completed",
                elapsed_ms=elapsed_ms,
                is_visual=is_visual,
                output_preview=summ["preview"],
                image_path=shot_path,
            )
        else:
            for dfc in detected_fcs:
                try:
                    recorded = await asyncio.to_thread(file_review.record_file_change, dfc, state.workspace_dir)
                    _ui_emit(state, "file_change", call_id=call_id, entry=recorded)
                except Exception:
                    pass
            _ui_emit(
                state,
                "tool_end",
                call_id=call_id,
                tool=tool_name,
                status="completed",
                elapsed_ms=elapsed_ms,
                is_visual=is_visual,
                output_preview=summ["preview"],
                image_path=shot_path,
            )
        if is_visual:
            if shot_path:
                shot_name = Path(shot_path).name
                _cprint(state, f"         {GREEN}[+] Completed in {elapsed_ms}ms{RESET} {CYAN}(Screenshot: {shot_name} — type /screenshots to view){RESET}")
            else:
                _cprint(state, f"         {GREEN}[+] Completed in {elapsed_ms}ms{RESET} {CYAN}(Returned visual image payload to AI){RESET}")
        else:
            _cprint(state, f"         {GREEN}[+] Completed in {elapsed_ms}ms{RESET} {DIM}(Returned result to AI){RESET}")

        response_output = output
        bootstrap, bootstrap_meta = maybe_build_bootstrap_context_with_meta(caller_id, tool_name)
        if bootstrap:
            if isinstance(output, dict) and isinstance(output.get("content"), list):
                blocks = list(output["content"])
                blocks.append({"type": "text", "text": bootstrap})
                response_output = {**output, "content": blocks}
            elif isinstance(output, str):
                response_output = output + bootstrap
            elif isinstance(output, (dict, list)):
                response_output = {
                    "content": [
                        {"type": "text", "text": json.dumps(output, indent=2, ensure_ascii=False)},
                        {"type": "text", "text": bootstrap},
                    ]
                }
            if bootstrap_meta:
                ipc_bridge.emit("context_injected", **bootstrap_meta)
                _ui_emit(state, "context_injected", **bootstrap_meta)
                reason_lbl = "manual inject" if bootstrap_meta.get("reason") == "manual" else "chatbot switched"
                _cprint(state, f"         {CYAN}[+] Session context & history injected into {tool_name} ({reason_lbl}){RESET}")

        response = {
            "type": "tool_result",
            "call_id": call_id,
            "success": True,
            "result": response_output,
        }
    except asyncio.CancelledError:
        elapsed_ms = int((time.perf_counter() - t_start) * 1000)
        cancel_msg = f"Tool '{tool_name}' was stopped by the user on the local machine."
        req_entry["status"] = "cancelled"
        req_entry["elapsed_ms"] = elapsed_ms
        req_entry["error"] = cancel_msg
        ipc_bridge.emit(
            "tool_end",
            call_id=call_id,
            tool=tool_name,
            status="cancelled",
            elapsed_ms=elapsed_ms,
            is_visual=False,
            error=cancel_msg,
        )
        _ui_emit(
            state,
            "tool_end",
            call_id=call_id,
            tool=tool_name,
            status="cancelled",
            elapsed_ms=elapsed_ms,
            is_visual=False,
            error=cancel_msg,
        )
        _cprint(state, f"         {YELLOW}[!] Stopped by user ({elapsed_ms}ms): {tool_name}{RESET}")
        response = {
            "type": "tool_result",
            "call_id": call_id,
            "success": False,
            "error": cancel_msg,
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
        ipc_bridge.emit(
            "tool_end",
            call_id=call_id,
            tool=tool_name,
            status="timeout",
            elapsed_ms=elapsed_ms,
            is_visual=False,
            error=timeout_msg,
        )
        _ui_emit(
            state,
            "tool_end",
            call_id=call_id,
            tool=tool_name,
            status="timeout",
            elapsed_ms=elapsed_ms,
            is_visual=False,
            error=timeout_msg,
        )
        _cprint(state, f"         {YELLOW}[!] Execution deadline ({elapsed_ms}ms): {timeout_msg}{RESET}")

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
        ipc_bridge.emit(
            "tool_end",
            call_id=call_id,
            tool=tool_name,
            status="error",
            elapsed_ms=elapsed_ms,
            is_visual=False,
            error=str(e),
        )
        _ui_emit(
            state,
            "tool_end",
            call_id=call_id,
            tool=tool_name,
            status="error",
            elapsed_ms=elapsed_ms,
            is_visual=False,
            error=str(e),
        )
        _cprint(state, f"         {RED}[!] Execution error ({elapsed_ms}ms): {e}{RESET}")

        response = {
            "type": "tool_result",
            "call_id": call_id,
            "success": False,
            "error": str(e),
        }
    finally:
        if wlog_token is not None:
            try:
                ipc_bridge.reset_active_write_log(wlog_token)
            except Exception:
                pass
        if pre_edit_snap and pre_edit_snap.get("write_log_path"):
            try:
                Path(pre_edit_snap["write_log_path"]).unlink(missing_ok=True)
            except Exception:
                pass

    async with ws_send_lock:
        try:
            await ws.send(json.dumps(response))
        except Exception:
            pass


async def run_client_loop(
    device_token: str,
    workspace_dir: str,
    ask_permission: bool = False,
    tool_policy: Optional[str] = None,
    ask_on_readonly: bool = False,
    default_timeout: int = 120,
    tool_permissions: Optional[Dict[str, str]] = None,
    existing_state: Optional[ClientState] = None,
):
    """Maintain outbound WebSocket connection with smart token recovery and interactive lifecycle."""
    current_token = device_token
    server_ws_url = os.getenv("SHITCODE_BACKEND_URL") or PRODUCTION_GATEWAY_URL
    resolved_policy = (tool_policy or ("ask_everytime" if ask_permission else "auto")).lower()
    if resolved_policy not in ("auto", "workspace_only", "ask_everytime", "custom"):
        resolved_policy = "auto"

    clean_perms: Dict[str, str] = {}
    if isinstance(tool_permissions, dict):
        for k, v in tool_permissions.items():
            sv = str(v or "").lower().strip()
            if isinstance(k, str) and k.strip() and sv in ("allow", "ask", "disallow"):
                clean_perms[k.strip()] = sv

    if existing_state is not None:
        state = existing_state
        state.workspace_dir = workspace_dir
        state.ask_permission = (resolved_policy == "ask_everytime")
        state.tool_policy = resolved_policy
        state.tool_permissions = clean_perms
        state.ask_on_readonly = bool(ask_on_readonly)
        state.default_timeout = max(10, min(int(default_timeout or 120), 120))
    else:
        state = ClientState(
            workspace_dir=workspace_dir,
            ask_permission=(resolved_policy == "ask_everytime"),
            tool_policy=resolved_policy,
            tool_permissions=clean_perms,
            ask_on_readonly=bool(ask_on_readonly),
            default_timeout=max(10, min(int(default_timeout or 120), 120)),
        )

    if getattr(state, "reconnect_event", None) is None:
        state.reconnect_event = asyncio.Event()
    else:
        state.reconnect_event.clear()

    console_task: Optional[asyncio.Task] = None
    if ipc_bridge.is_enabled():
        console_task = asyncio.create_task(ipc_bridge.ipc_stdin_loop(state))
    elif not getattr(state, "tui_mode", False):
        console_task = asyncio.create_task(interactive_console_loop(state))

    async def check_updates_bg():
        try:
            ver = await asyncio.to_thread(check_for_updates_sync)
            if ver:
                state.newer_version_available = ver
                _ui_emit(state, "update_available", version=ver, current=CLIENT_VERSION)
                _cprint(state, f"\n{GREEN}[!] New version available: v{ver} (Current: v{CLIENT_VERSION}){RESET}")
                _cprint(state, f"{GREEN}    Note: Run 'update' or 'shitcode update' to upgrade.{RESET}\n")
        except Exception:
            pass

    update_task = asyncio.create_task(check_updates_bg())
    backoff = 2
    had_connection_once = False

    try:
      while state.is_running:
        hostname = socket.gethostname()
        os_name = "windows" if sys.platform == "win32" else "linux"
        from core.telemetry import append_ws_telemetry_params
        base_url = f"{server_ws_url}?token={urllib.parse.quote(current_token)}&name={urllib.parse.quote(hostname)}&os={os_name}"
        url = append_ws_telemetry_params(base_url, tui_mode=bool(getattr(state, "tui_mode", False)))
        t_now = datetime.now().strftime("%H:%M:%S")
        state.ws_status = "reconnecting" if had_connection_once else "connecting"
        _cprint(state, f"\n{DIM}[{t_now}] [*] Connecting to ShitCode Cloud Gateway ({hostname} - {os_name})...{RESET}", flush=True)
        ipc_bridge.emit(
            "status",
            state="connecting",
            reconnecting=had_connection_once,
            hostname=hostname,
            os=os_name,
            workspace_dir=state.workspace_dir,
            ask_permission=state.ask_permission,
        )
        _ui_emit(
            state,
            "status",
            state=state.ws_status,
            reconnecting=had_connection_once,
            hostname=hostname,
            os=os_name,
            workspace_dir=state.workspace_dir,
        )

        session_established = False
        handled_4009 = False
        ping_task: Optional[asyncio.Task] = None
        active_tool_tasks: set[asyncio.Task] = set()
        state.active_tool_tasks = {}

        try:
            async with websockets.connect(
                url,
                ping_interval=15,
                ping_timeout=20,
                open_timeout=15,
                close_timeout=5,
                max_size=32 * 1024 * 1024,
            ) as ws:
                state.ws = ws
                backoff = 1
                ws_send_lock = asyncio.Lock()
                permission_lock = asyncio.Lock()
                last_pong_ts = time.monotonic()
                last_ping_sent_ts = 0.0

                async def keepalive_ping():
                    nonlocal last_ping_sent_ts
                    while state.is_running and _is_ws_open(ws):
                        try:
                            await asyncio.sleep(15)
                            if not state.is_running or not _is_ws_open(ws):
                                break
                            # Watchdog: if no pong/traffic received for 40s, force close to recover half-open links
                            if (time.monotonic() - last_pong_ts) > 40.0:
                                try:
                                    await ws.close(code=1011, reason="Keepalive watchdog timeout")
                                except Exception:
                                    pass
                                break
                            async with ws_send_lock:
                                if _is_ws_open(ws):
                                    last_ping_sent_ts = time.monotonic()
                                    await ws.send(json.dumps({"type": "ping"}))
                        except asyncio.CancelledError:
                            break
                        except Exception:
                            break

                try:
                    welcome_raw = await asyncio.wait_for(ws.recv(), timeout=15.0)
                    last_pong_ts = time.monotonic()
                    try:
                        welcome = json.loads(welcome_raw)
                    except Exception:
                        welcome = {}

                    if welcome.get("type") == "error":
                        err_code = welcome.get("code")
                        err_msg = welcome.get("error", "Authentication error")

                        if err_code in (4003, 4008):
                            reset_device_token()
                            if ipc_bridge.is_enabled():
                                ipc_bridge.emit("status", state="auth_error", code=err_code, message=err_msg)
                                state.is_running = False
                                return
                            reason = "Client token was rotated or revoked." if err_code == 4008 else err_msg
                            if getattr(state, "tui_mode", False) and getattr(state, "ui_bus", None) is not None:
                                _ui_emit(state, "status", state="auth_error", code=err_code, message=reason)
                                new_token = await state.ui_bus.request_token(reason)
                            else:
                                print_invalid_token_card(reason=reason)
                                new_token = await async_prompt_line(
                                    state,
                                    f"\n{BOLD}{ORANGE}[?] Enter your Client Token (sc_client_...):{RESET} "
                                )
                            if not new_token:
                                _cprint(state, f"{DIM}[*] Exiting.{RESET}")
                                state.is_running = False
                                return
                            current_token = new_token
                            set_device_token(new_token)
                            backoff = 0
                            continue
                        elif err_code == 4429:
                            _ui_emit(state, "log", level="warn", message=f"Rate limit: {err_msg}. Cooling down 30s...")
                            _cprint(state, f"\n{YELLOW}[!] Rate limit: {err_msg}. Cooling down for 30s...{RESET}")
                            await asyncio.sleep(30)
                            continue

                    state.device_name = welcome.get("device_name") or hostname
                    state.user_email = welcome.get("user_email") or "user"
                    state.session_id = welcome.get("session_id", "active")
                    state.ws_connected = True
                    state.ws_status = "connected"
                    state.ws_disconnect_reason = ""
                    if state.user_email and state.user_email != "user":
                        try:
                            _cfg = load_config()
                            if _cfg.get("user_email") != state.user_email:
                                _cfg["user_email"] = state.user_email
                                save_config(_cfg)
                        except Exception:
                            pass
                    had_connection_once = True
                    session_established = True
                    ping_task = asyncio.create_task(keepalive_ping())

                    ipc_bridge.emit(
                        "status",
                        state="connected",
                        device_name=state.device_name,
                        user_email=state.user_email,
                        session_id=state.session_id,
                        workspace_dir=state.workspace_dir,
                        ask_permission=state.ask_permission,
                        tool_policy=state.tool_policy,
                        ask_on_readonly=state.ask_on_readonly,
                        default_timeout=state.default_timeout,
                        tools_count=len(TOOLS_MAP),
                        version=CLIENT_VERSION,
                    )
                    _ui_emit(
                        state,
                        "status",
                        state="connected",
                        device_name=state.device_name,
                        user_email=state.user_email,
                        session_id=state.session_id,
                        workspace_dir=state.workspace_dir,
                        tool_policy=state.tool_policy,
                        tools_count=len(TOOLS_MAP),
                        version=CLIENT_VERSION,
                    )
                    if not ipc_bridge.is_enabled() and not getattr(state, "tui_mode", False):
                        print_banner(state)

                    async for message in ws:
                        if not state.is_running:
                            break
                        last_pong_ts = time.monotonic()

                        try:
                            data = json.loads(message)
                        except Exception:
                            continue

                        msg_type = data.get("type")

                        if msg_type == "call_tool":
                            call_id = data.get("call_id")
                            tool_name = data.get("tool")
                            arguments = data.get("arguments", {})
                            caller_id = data.get("caller_id")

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
                            _cprint(state, format_ai_request(tool_name, arguments, t_stamp, expanded=getattr(state, "expanded_request_view", False)))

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
                                    caller_id,
                                )
                            )
                            active_tool_tasks.add(task)
                            if call_id:
                                state.active_tool_tasks[str(call_id)] = task

                            def _cleanup_task(done_t: asyncio.Task, _cid: str = str(call_id or "")) -> None:
                                active_tool_tasks.discard(done_t)
                                if _cid and state.active_tool_tasks.get(_cid) is done_t:
                                    state.active_tool_tasks.pop(_cid, None)

                            task.add_done_callback(_cleanup_task)

                        elif msg_type == "ping":
                            async with ws_send_lock:
                                if _is_ws_open(ws):
                                    await ws.send(json.dumps({"type": "pong"}))

                        elif msg_type == "pong":
                            if last_ping_sent_ts > 0:
                                state.ws_latency_ms = max(1, int((last_pong_ts - last_ping_sent_ts) * 1000))
                                _ui_emit(state, "latency", latency_ms=state.ws_latency_ms)

                        elif msg_type == "error":
                            err_code = data.get("code")
                            err_msg = data.get("error", "Server notification")
                            if err_code == 4009:
                                handled_4009 = True
                                if ipc_bridge.is_enabled():
                                    ipc_bridge.emit("status", state="superseded", code=4009, message="Another client instance connected with this token.")
                                    state.is_running = False
                                    return
                                print(f"\n{YELLOW}╭────────────────────────────────────────────────────────────────────────╮{RESET}")
                                print(f"{YELLOW}│{RESET} {BOLD}{YELLOW}Session Superseded (Code 4009){RESET}                                      {YELLOW}│{RESET}")
                                print(f"{YELLOW}│{RESET} Another client instance just connected with this Client Token.          {YELLOW}│{RESET}")
                                print(f"{YELLOW}╰────────────────────────────────────────────────────────────────────────╯{RESET}")
                                ans = await async_prompt_line(state, f"{BOLD}[?] Reconnect and take over active session? [Y/n]: {RESET}")
                                if ans.lower() not in ("y", "yes", ""):
                                    print(f"{DIM}[*] Disconnected cleanly.{RESET}")
                                    state.is_running = False
                                    return
                                backoff = 0
                                break
                            elif err_code in (4003, 4008):
                                reset_device_token()
                                reason = "Client token was rotated or revoked." if err_code == 4008 else err_msg
                                if ipc_bridge.is_enabled():
                                    ipc_bridge.emit("status", state="auth_error", code=err_code, message=reason)
                                    state.is_running = False
                                    return
                                if getattr(state, "tui_mode", False) and getattr(state, "ui_bus", None) is not None:
                                    _ui_emit(state, "status", state="auth_error", code=err_code, message=reason)
                                    new_token = await state.ui_bus.request_token(reason)
                                else:
                                    print_invalid_token_card(reason=reason)
                                    new_token = await async_prompt_line(
                                        state,
                                        f"\n{BOLD}{ORANGE}[?] Enter your Client Token (sc_client_...):{RESET} "
                                    )
                                if not new_token:
                                    _cprint(state, f"{DIM}[*] Exiting.{RESET}")
                                    state.is_running = False
                                    return
                                current_token = new_token
                                set_device_token(new_token)
                                backoff = 0
                                break
                            elif err_code == 4429:
                                _ui_emit(state, "log", level="warn", message=f"Connection rate limit reached ({err_msg}). Cooling down 30s...")
                                _cprint(state, f"\n{YELLOW}[!] Connection rate limit reached ({err_msg}). Cooling down for 30s...{RESET}")
                                await _wait_or_reconnect(state, 30)
                                backoff = 0
                                break
                finally:
                    state.ws_connected = False
                    if state.is_running and state.ws_status == "connected":
                        state.ws_status = "disconnected"
                    if ping_task is not None and not ping_task.done():
                        ping_task.cancel()

        except websockets.exceptions.ConnectionClosed as cc:
            state.ws_connected = False
            state.ws_status = "disconnected"
            state.ws_disconnect_reason = cc.reason or f"Code {cc.code}"
            if ping_task is not None and not ping_task.done():
                ping_task.cancel()
            for t in list(active_tool_tasks):
                if not t.done():
                    t.cancel()
            active_tool_tasks.clear()
            state.active_tool_tasks.clear()

            if not state.is_running:
                break

            if state.reconnect_with_new_token:
                current_token = state.reconnect_with_new_token
                state.reconnect_with_new_token = None
                backoff = 0
                continue

            if getattr(state, "force_reconnect", False):
                state.force_reconnect = False
                backoff = 0
                continue

            if cc.code in (4003, 4008) or (not session_established and cc.code == 4001):
                reset_device_token()
                reason_str = "This client token was revoked or refreshed from the ShitCode dashboard." if cc.code == 4008 else "The token was rejected by the ShitCode gateway."
                if ipc_bridge.is_enabled():
                    ipc_bridge.emit("status", state="auth_error", code=cc.code, message=reason_str)
                    state.is_running = False
                    return
                if getattr(state, "tui_mode", False) and getattr(state, "ui_bus", None) is not None:
                    _ui_emit(state, "status", state="auth_error", code=cc.code, message=reason_str)
                    new_token = await state.ui_bus.request_token(reason_str)
                else:
                    print_invalid_token_card(reason=reason_str)
                    new_token = await async_prompt_line(
                        state,
                        f"\n{BOLD}{ORANGE}[?] Enter your Client Token (sc_client_...):{RESET} "
                    )
                if not new_token:
                    _cprint(state, f"{DIM}[*] Exiting.{RESET}")
                    state.is_running = False
                    return
                current_token = new_token
                set_device_token(new_token)
                backoff = 0
                continue

            elif cc.code == 4009:
                if handled_4009:
                    backoff = 0
                    continue
                if ipc_bridge.is_enabled() or getattr(state, "tui_mode", False):
                    ipc_bridge.emit("status", state="superseded", code=4009, message="Another client instance connected with this token.")
                    _ui_emit(state, "status", state="superseded", code=4009, message="Another client instance connected with this token. Use /reconnect to take over.")
                    await _wait_or_reconnect(state, 5)
                    if state.reconnect_with_new_token:
                        current_token = state.reconnect_with_new_token
                        state.reconnect_with_new_token = None
                    if getattr(state, "force_reconnect", False):
                        state.force_reconnect = False
                    backoff = 0
                    continue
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
                    backoff = 0
                    continue
                else:
                    print(f"{DIM}[*] Disconnected cleanly.{RESET}")
                    state.is_running = False
                    return

            elif cc.code == 4429:
                print(f"\n{YELLOW}[!] Connection rate limit reached ({cc.reason}). Cooling down for 30s...{RESET}")
                await _wait_or_reconnect(state, 30)
                if state.reconnect_with_new_token:
                    current_token = state.reconnect_with_new_token
                    state.reconnect_with_new_token = None
                if getattr(state, "force_reconnect", False):
                    state.force_reconnect = False
                backoff = 0
                continue

            else:
                ipc_bridge.emit("status", state="disconnected", code=cc.code, message=cc.reason or "Connection closed")
                _ui_emit(state, "status", state="disconnected", code=cc.code, message=cc.reason or "Connection closed")
                _cprint(state, f"\n{RED}[!] Disconnected from server (Code {cc.code}: {cc.reason or 'Connection closed'}).{RESET}")

        except Exception as e:
            state.ws_connected = False
            state.ws_status = "disconnected"
            state.ws_disconnect_reason = str(e)
            if ping_task is not None and not ping_task.done():
                ping_task.cancel()
            for t in list(active_tool_tasks):
                if not t.done():
                    t.cancel()
            active_tool_tasks.clear()
            state.active_tool_tasks.clear()
            if not state.is_running:
                break
            ipc_bridge.emit("status", state="disconnected", message=str(e))
            _ui_emit(state, "status", state="disconnected", message=str(e))
            _cprint(state, f"\n{RED}[!] Connection failed: {e}{RESET}")

        if state.reconnect_with_new_token:
            current_token = state.reconnect_with_new_token
            state.reconnect_with_new_token = None
            backoff = 0
            continue

        if getattr(state, "force_reconnect", False):
            state.force_reconnect = False
            backoff = 0
            continue

        if state.is_running:
            if backoff > 0:
                jitter = random.uniform(0.0, 0.75)
                delay = round(backoff + jitter, 1)
                _ui_emit(state, "log", level="info", message=f"Reconnecting in {delay}s...")
                _cprint(state, f"{DIM}[*] Reconnecting in {delay}s... (Press Ctrl+C to cancel){RESET}")
                await _wait_or_reconnect(state, delay)
                if state.reconnect_with_new_token:
                    current_token = state.reconnect_with_new_token
                    state.reconnect_with_new_token = None
                    backoff = 0
                elif getattr(state, "force_reconnect", False):
                    state.force_reconnect = False
                    backoff = 0
                else:
                    backoff = min(backoff * 2, 20)
            else:
                backoff = 1

    finally:
        if console_task is not None:
            console_task.cancel()
        update_task.cancel()
