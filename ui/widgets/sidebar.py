"""OpenCode-style Borderless Right Session Sidebar widget."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll
from textual.widgets import Button, Static

from tools.skills.catalog import skills_list
from ui.widgets.diff_panel import is_outside_workspace, truncate_name


class SessionSidebar(VerticalScroll):
    """Compact borderless right-hand summary sidebar with clickable shortcuts."""

    def __init__(
        self,
        on_action: Callable[[str, Any], None],
        **kwargs: Any,
    ) -> None:
        super().__init__(id="right-sidebar", **kwargs)
        self._on_action = on_action

    def compose(self) -> ComposeResult:
        with Vertical(classes="sb-section"):
            yield Static("SESSION", classes="sb-title")
            yield Button(Text("Sessions…"), id="sb-btn-sessions", classes="sb-link-btn")
            yield Button(Text("Settings…"), id="sb-btn-settings", classes="sb-link-btn")

        with Vertical(classes="sb-section"):
            yield Static("MODIFIED FILES", classes="sb-title")
            yield Vertical(id="sb-files-container")

        with Vertical(classes="sb-section"):
            yield Static("TOOLS & MEDIA", classes="sb-title")
            yield Button(Text("Skills: 0"), id="sb-btn-skills", classes="sb-link-btn")
            yield Button(Text("Browser: Checking…"), id="sb-btn-browser", classes="sb-link-btn")
            yield Button(Text("Screenshots: 0"), id="sb-btn-shots", classes="sb-link-btn")
            yield Button(Text("Tool Rules…"), id="sb-btn-perms", classes="sb-link-btn")

        with Vertical(classes="sb-section"):
            yield Static("CONNECTION", classes="sb-title")
            yield Static("", id="sb-account-val", classes="sb-muted")
            yield Static("", id="sb-session-val", classes="sb-muted")
            yield Button(Text("Client Token…"), id="sb-btn-token", classes="sb-link-btn")
            yield Button(Text("Reconnect"), id="sb-btn-reconnect", classes="sb-link-btn")
            yield Button(Text("Updates…"), id="sb-btn-updates", classes="sb-link-btn")
            yield Button(Text("App Info"), id="sb-btn-about", classes="sb-link-btn")

    def refresh_summary(
        self,
        state: Any,
        pending_files: List[Dict[str, Any]],
    ) -> None:
        if not self.is_mounted:
            return

        # 0. Active local session title
        try:
            from core.cli_sessions import get_active_session, list_sessions
            active_s = get_active_session()
            _, all_s = list_sessions()
            if active_s:
                s_title = truncate_name(str(active_s.get("title") or "Session"), 16)
                self.query_one("#sb-btn-sessions", Button).label = Text(f"Session: {s_title} ({len(all_s)})")
        except Exception:
            pass

        # 1. Modified files (cap to 4 inline)
        ws = getattr(state, "workspace_dir", "") or ""
        fbox = self.query_one("#sb-files-container", Vertical)
        for ch in list(fbox.children):
            ch.remove()
        if not pending_files:
            fbox.mount(Static("[dim]No pending edits[/dim]", classes="sb-muted"))
        else:
            for item in pending_files[:4]:
                rp = item.get("resolvedPath") or item.get("path") or ""
                fname = Path(rp).name or rp
                outside = is_outside_workspace(rp, ws)
                stats = f"+{item.get('lines_added', 0)}/-{item.get('lines_removed', 0)}"
                suffix = f" [OUT] {stats}" if outside else f" {stats}"
                max_n = max(6, 25 - len(suffix) - 2)
                short_name = truncate_name(fname, max_n)
                btn = Button(Text(f"• {short_name}{suffix}"), classes="sb-file-item")
                btn.file_path = item.get("path")  # type: ignore[attr-defined]
                fbox.mount(btn)
            if len(pending_files) > 4:
                more_btn = Button(Text(f"View all {len(pending_files)} files…"), classes="sb-link-btn sb-all-files-btn")
                fbox.mount(more_btn)

        # 2. Skills count
        try:
            sk_cnt = int(json.loads(skills_list()).get("total_available", 0))
        except Exception:
            sk_cnt = 0
        self.query_one("#sb-btn-skills", Button).label = Text(f"Skills: {sk_cnt} installed")

        # 3. Browser status
        try:
            from core.browser_installer import is_browser_ready
            from tools.browser.manager import BrowserManager
            ready = is_browser_ready()
            active = BrowserManager.get_instance().is_active()
            if active:
                br_lbl = "Browser: Active"
            elif ready:
                br_lbl = "Browser: Ready"
            else:
                br_lbl = "Browser: Not installed"
        except Exception:
            br_lbl = "Browser: Manage"
        self.query_one("#sb-btn-browser", Button).label = Text(br_lbl)

        # 4. Screenshots count
        shots_cnt = len(getattr(state, "session_screenshots", None) or [])
        self.query_one("#sb-btn-shots", Button).label = Text(f"Screenshots: {shots_cnt}")

        # 5. Tool rules count
        overrides_cnt = len(getattr(state, "tool_permissions", None) or {})
        self.query_one("#sb-btn-perms", Button).label = Text(
            f"Tool Rules ({overrides_cnt} custom)" if overrides_cnt else "Tool Rules…"
        )

        # 6. Account email & Session ID (only display once connected)
        email = str(getattr(state, "user_email", "") or "").strip()
        sid = str(getattr(state, "session_id", "") or "").strip()
        is_conn = bool(getattr(state, "ws_connected", False))

        acc_w = self.query_one("#sb-account-val", Static)
        if is_conn and email and email != "user":
            acc_w.update(escape(truncate_name(email, 26)))
            acc_w.display = True
        else:
            acc_w.update("")
            acc_w.display = False

        sid_w = self.query_one("#sb-session-val", Static)
        if is_conn and sid and sid.lower() != "initializing":
            sid_w.update(f"ID: {escape(sid[:18])}")
            sid_w.display = True
        else:
            sid_w.update("")
            sid_w.display = False

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if event.button.has_class("sb-file-item"):
            fp = getattr(event.button, "file_path", None)
            if fp:
                self._on_action("open_file", fp)
        elif event.button.has_class("sb-all-files-btn"):
            self._on_action("open_files_tab", None)
        elif bid == "sb-btn-sessions":
            self._on_action("open_sessions", None)
        elif bid == "sb-btn-settings":
            self._on_action("open_settings", None)
        elif bid == "sb-btn-perms":
            self._on_action("open_permissions", None)
        elif bid == "sb-btn-skills":
            self._on_action("open_skills", None)
        elif bid == "sb-btn-browser":
            self._on_action("open_browser", None)
        elif bid == "sb-btn-shots":
            self._on_action("open_screenshots", None)
        elif bid == "sb-btn-token":
            self._on_action("open_token", None)
        elif bid == "sb-btn-reconnect":
            self._on_action("reconnect", None)
        elif bid == "sb-btn-updates":
            self._on_action("open_updates", None)
        elif bid == "sb-btn-about":
            self._on_action("open_about", None)
