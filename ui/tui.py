"""Antigravity-style Interactive Terminal UI (TUI) helpers for ShitCode CLI.

Provides:
- Slash-command autocomplete (/diff, /permissions, /context, /workspace, /browser, /status, /reconnect, etc.)
- Persistent bottom status bar (connection + latency, workspace leaf, active policy, pending files, context size)
- Rich diff rendering & graceful fallback when prompt_toolkit/rich are not yet installed.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ui.theme import AMBER, BOLD, CYAN, DIM, GREEN, ORANGE, RED, RESET, YELLOW

SLASH_COMMANDS: List[Tuple[str, str]] = [
    ("/diff", "Review pending AI file changes (accept/reject per-hunk, per-file, or all)"),
    ("/permissions", "Switch tool policy (auto | workspace_only | ask_everytime | custom) or per-tool rules"),
    ("/context", "View active workspace CONTEXT.md and HISTORY.md"),
    ("/workspace", "Switch active project workspace directory live"),
    ("/skills", "Manage custom skills (list | add | import | view | edit | remove | open)"),
    ("/screenshots", "List or open screenshots captured by AI in this session"),
    ("/path", "Show shitcode-cli install folder, skills/, and config.json paths"),
    ("/browser", "Manage ShitCode Playwright browser (status | open | close | install | clean)"),
    ("/status", "View connection status, latency, uptime, session ID & active policy"),
    ("/tools", "List all active local MCP tools"),
    ("/reconnect", "Force reconnect WebSocket tunnel immediately"),
    ("/expand", "Toggle compact vs. expanded tool call output (Ctrl+O)"),
    ("/token", "View masked Client Token (or /reset-token to change)"),
    ("/update", "Update ShitCode CLI to the latest version"),
    ("/clear", "Clear terminal and re-render status banner"),
    ("/help", "Show all available slash commands"),
    ("/quit", "Disconnect cleanly and exit ShitCode CLI"),
]


def format_policy_label(policy: str) -> str:
    p = (policy or "auto").lower()
    if p == "auto":
        return "Auto"
    if p == "workspace_only":
        return "Workspace"
    if p == "ask_everytime":
        return "Ask"
    if p == "custom":
        return "Custom"
    return p.title()


def render_diff_file_list(pending: List[Dict[str, Any]]) -> None:
    """Render an Antigravity-style list of pending changed files."""
    if not pending:
        print(f"\n  {DIM}No pending file changes in this workspace.{RESET}\n")
        return

    print(f"\n{ORANGE}╭─ Pending File Changes ({len(pending)}) ──────────────────────────────────────────────╮{RESET}")
    for idx, item in enumerate(pending, 1):
        is_new = item.get("existedBefore") is False
        badge = f"{GREEN}[+]{RESET}" if is_new else f"{AMBER}[•]{RESET}"
        add_s = f"{GREEN}+{item.get('lines_added', 0)}{RESET}"
        del_s = f"{RED}-{item.get('lines_removed', 0)}{RESET}"
        fname = Path(item["path"]).name
        tool_tag = str(item.get("tool", "edit")).upper()
        print(f"  {BOLD}{idx:>2}.{RESET} {badge} {add_s} {del_s}  {BOLD}{fname}{RESET} {DIM}({tool_tag}) {item['path']}{RESET}")
    print(f"{ORANGE}╰────────────────────────────────────────────────────────────────────────╯{RESET}")
    print(f"  {DIM}Commands: {BOLD}/diff <n>{RESET}{DIM} inspect · {BOLD}/diff accept <n|all>{RESET}{DIM} · {BOLD}/diff reject <n|all>{RESET}{DIM} · {BOLD}/diff accept <n> <hunk>{RESET}{DIM} · {BOLD}/diff reject <n> <hunk>{RESET}\n")


def render_file_hunks(item: Dict[str, Any], file_idx: int) -> None:
    """Render syntax-colored line-numbered hunks for a pending file."""
    fname = Path(item["path"]).name
    hunks = item.get("hunks") or []
    print(f"\n{CYAN}━━ [{file_idx}] {BOLD}{fname}{RESET} {DIM}({item['path']}){RESET} {GREEN}+{item.get('lines_added', 0)}{RESET} {RED}-{item.get('lines_removed', 0)}{RESET} {CYAN}━━{RESET}")
    if not hunks:
        print(f"  {DIM}(No pending line differences against pre-edit baseline.){RESET}\n")
        return

    for h in hunks:
        h_num = h["index"] + 1
        print(f"\n  {CYAN}{h['header']}{RESET}   {DIM}[Hunk #{h_num}: /diff accept {file_idx} {h_num} | /diff reject {file_idx} {h_num}]{RESET}")
        for ln in h.get("lines", []):
            old_n = f"{ln['oldLine']:>4}" if ln.get("oldLine") is not None else "    "
            new_n = f"{ln['newLine']:>4}" if ln.get("newLine") is not None else "    "
            ltype = ln.get("type", "ctx")
            text = ln.get("text", "")
            if ltype == "add":
                print(f"  {DIM}{old_n} {new_n}{RESET} {GREEN}+ {text}{RESET}")
            elif ltype == "del":
                print(f"  {DIM}{old_n} {new_n}{RESET} {RED}- {text}{RESET}")
            else:
                print(f"  {DIM}{old_n} {new_n}   {text}{RESET}")
    print()


def build_bottom_toolbar_tokens(state: Any) -> List[Tuple[str, str]]:
    """Build prompt_toolkit formatted tokens for the persistent Antigravity-style status bar."""
    connected = bool(getattr(state, "ws_connected", False))
    ws_status = str(getattr(state, "ws_status", "connected" if connected else "connecting") or "").lower()
    lat = getattr(state, "ws_latency_ms", None)
    if connected or ws_status == "connected":
        status_txt = f" ● ONLINE ({lat}ms) " if lat else " ● ONLINE "
        status_style = "class:tb.ok"
    elif ws_status in ("disconnected", "auth_error", "superseded"):
        status_txt = " ✕ DISCONNECTED "
        status_style = "class:tb.err"
    elif ws_status == "reconnecting":
        status_txt = " ↻ RECONNECTING "
        status_style = "class:tb.warn"
    else:
        status_txt = " ○ CONNECTING "
        status_style = "class:tb.warn"

    ws_dir = getattr(state, "workspace_dir", ".") or "."
    ws_leaf = Path(ws_dir).name or ws_dir
    pol = format_policy_label(getattr(state, "tool_policy", "auto"))

    pending_cnt = 0
    try:
        from core.file_review import list_pending_changes
        pending_cnt = len(list_pending_changes(ws_dir))
    except Exception:
        pending_cnt = 0

    ctx_chars = 0
    try:
        from core.session_state import _resolve_session_dir
        ctx_p = _resolve_session_dir() / "CONTEXT.md"
        if ctx_p.is_file():
            ctx_chars = ctx_p.stat().st_size
    except Exception:
        ctx_chars = 0

    tokens: List[Tuple[str, str]] = [
        (status_style, status_txt),
        ("class:tb.sep", " │ "),
        ("class:tb.item", f"Folder: {ws_leaf}"),
        ("class:tb.sep", " │ "),
        ("class:tb.item", f"Policy: {pol}"),
        ("class:tb.sep", " │ "),
        ("class:tb.accent" if pending_cnt > 0 else "class:tb.item", f"Files: {pending_cnt} pending"),
        ("class:tb.sep", " │ "),
        ("class:tb.dim", f"Ctx: {ctx_chars}B  |  Type / for commands · Ctrl+O expand"),
    ]
    return tokens


def create_prompt_session(state: Any) -> Optional[Any]:
    """Create a prompt_toolkit PromptSession with slash-command autocomplete and bottom toolbar.
    Returns None if prompt_toolkit is unavailable or stdout/stdin is not a real TTY.
    """
    import sys
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return None
    try:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.completion import Completer, Completion
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.styles import Style
    except Exception:
        return None

    class SlashCompleter(Completer):
        def get_completions(self, document, complete_event):
            if getattr(state, "active_prompt", None):
                return
            text = document.text_before_cursor.lstrip()
            if not text.startswith("/"):
                return
            for cmd, desc in SLASH_COMMANDS:
                if cmd.startswith(text.lower()):
                    yield Completion(cmd, start_position=-len(text), display_meta=desc)

    kb = KeyBindings()

    @kb.add("c-o")
    def _on_ctrl_o(event):
        event.app.exit(result="__CTRL_O__")

    @kb.add("escape")
    def _on_escape(event):
        if event.current_buffer.text:
            event.current_buffer.reset()
        else:
            event.app.exit(result="__ESCAPE__")

    style = Style.from_dict({
        "prompt": "#d97757 bold",
        "bottom-toolbar": "bg:#181715 #a8a29e",
        "tb.ok": "bg:#181715 #4cc38a bold",
        "tb.warn": "bg:#181715 #e3a74f bold",
        "tb.err": "bg:#181715 #f17268 bold",
        "tb.sep": "bg:#181715 #44403c",
        "tb.item": "bg:#181715 #e7e5e4",
        "tb.accent": "bg:#181715 #d97757 bold",
        "tb.dim": "bg:#181715 #78716c",
        "completion-menu.completion": "bg:#1b1917 #e7e5e4",
        "completion-menu.completion.current": "bg:#d97757 #ffffff bold",
        "completion-menu.meta.completion": "bg:#1b1917 #a8a29e",
        "completion-menu.meta.completion.current": "bg:#c25934 #ffffff",
    })

    return PromptSession(
        completer=SlashCompleter(),
        complete_while_typing=True,
        key_bindings=kb,
        bottom_toolbar=lambda: build_bottom_toolbar_tokens(state),
        style=style,
    )
