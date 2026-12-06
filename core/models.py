"""State models and tool registry definitions for ShitCode CLI."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import socket
import time
from typing import Any, Callable, Dict, Optional

# Tools categorized as modifying the system (requiring confirmation in --ask-permission mode)
MODIFYING_TOOLS = {
    "terminal",
    "execute_code",
    "write_file",
    "patch_file",
    "multi_patch_file",
    "skill_manage",
    "process_manage",
    "browser_open",
    "browser_actions",
    "browser_evaluate",
    "browser_close",
    "desktop_interact",
    "computer",
    "computer_actions",
    "window_focus",
    "window_state",
    "clipboard_write",
}

# Dynamically load registered tools
TOOLS_MAP: Dict[str, Callable[..., Any]] = {}
try:
    from tools import ALL_TOOLS
    for fn in ALL_TOOLS:
        if callable(fn):
            TOOLS_MAP[fn.__name__] = fn
except Exception as _load_err:
    import logging
    logging.getLogger("shitcode.core.models").warning(f"Error loading tools: {_load_err}")


@dataclass
class ClientState:
    device_name: str = field(default_factory=socket.gethostname)
    user_email: str = "user"
    session_id: str = ""
    workspace_dir: str = "."
    ask_permission: bool = False
    tool_policy: str = "auto"  # auto | workspace_only | ask_everytime
    tool_permissions: Dict[str, str] = field(default_factory=dict)
    ask_on_readonly: bool = False
    default_timeout: int = 120
    is_running: bool = True
    ws_connected: bool = False
    ws_status: str = "connecting"  # connecting | connected | disconnected | reconnecting | auth_error | superseded
    ws_disconnect_reason: str = ""
    ws_latency_ms: Optional[int] = None
    active_tool_tasks: Dict[str, asyncio.Task] = field(default_factory=dict)
    start_time: float = field(default_factory=time.time)
    ws: Optional[Any] = None
    is_prompting_permission: bool = False
    pending_perm_future: Optional[asyncio.Future[str]] = None
    pending_line_future: Optional[asyncio.Future[str]] = None
    recently_changed_fields: set[str] = field(default_factory=set)
    active_prompt: Optional[str] = None
    pending_workspace_target: Optional[str] = None
    pending_diff_action: Optional[Dict[str, Any]] = None
    reconnect_with_new_token: Optional[str] = None
    force_reconnect: bool = False
    newer_version_available: Optional[str] = None
    expanded_request_view: bool = False
    last_ai_request: Optional[Dict[str, Any]] = None
    request_history: list[Dict[str, Any]] = field(default_factory=list)
    session_screenshots: list[Dict[str, Any]] = field(default_factory=list)
    tui_mode: bool = False
    pending_perm_info: Optional[Dict[str, Any]] = None
    ui_bus: Optional[Any] = None
    reconnect_event: Optional[asyncio.Event] = None
