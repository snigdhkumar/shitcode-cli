"""Main OpenCode-inspired Textual TUI Application for ShitCode CLI."""

from __future__ import annotations

import asyncio
import socket
from pathlib import Path
from typing import Any, Dict, List, Optional

from rich.markup import escape
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, ContentSwitcher, Input, Static, TextArea

from core.config import (
    get_auto_update,
    load_config,
    reset_device_token,
    set_device_token,
    set_tool_policy,
    set_workspace_dir,
)
from core.console import apply_workspace
from core.events import UIEventBus
from core.models import ClientState, TOOLS_MAP
from core.tunnel import run_client_loop
from core.updater import CLIENT_VERSION, execute_update_routine, load_client_version
from ui.modals import (
    AboutModal,
    BrowserModal,
    CommandPaletteModal,
    ConfirmModal,
    PermissionModal,
    PermissionsModal,
    ScreenshotsModal,
    SessionsModal,
    SettingsModal,
    SkillsModal,
    TokenModal,
    UpdateModal,
    WorkspaceModal,
)
from ui.tui import format_policy_label
from ui.widgets import (
    ActivityFeed,
    CommandBar,
    ContextPanel,
    DiffPanel,
    SessionSidebar,
)
from ui.widgets.diff_panel import truncate_name

POLICY_ORDER = ["auto", "workspace_only", "ask_everytime", "custom"]


class ShitCodeTUI(App[None]):
    """Full-screen OpenCode-style TUI for ShitCode CLI."""

    CSS_PATH = "styles.tcss"
    TITLE = "ShitCode CLI"
    ENABLE_COMMAND_PALETTE = False

    BINDINGS = [
        Binding("ctrl+p", "open_palette", "Palette", priority=True),
        ("ctrl+f", "show_files", "Files"),
        ("ctrl+k", "open_skills", "Skills"),
        ("ctrl+b", "toggle_sidebar", "Sidebar"),
        ("ctrl+o", "toggle_expand", "Expand"),
        ("ctrl+x", "stop_latest_tool", "Stop Tool"),
        Binding("tab", "cycle_policy", "Cycle Policy", priority=True),
        ("a", "diff_accept_file", "Accept File"),
        ("r", "diff_reject_file", "Reject File"),
        ("A", "diff_accept_all", "Accept All"),
        ("R", "diff_reject_all", "Reject All"),
        ("y", "diff_accept_hunk", "Accept Hunk"),
        ("u", "diff_reject_hunk", "Reject Hunk"),
        ("j", "diff_next_hunk", "Next Hunk"),
        ("k", "diff_prev_hunk", "Prev Hunk"),
        ("]", "diff_next_file", "Next File"),
        ("[", "diff_prev_file", "Prev File"),
        ("o", "diff_reveal_file", "Reveal File"),
        ("ctrl+q", "quit_app", "Quit"),
    ]

    def __init__(
        self,
        token: str,
        workspace_dir: str,
        tool_policy: str = "auto",
        ask_on_readonly: bool = False,
        default_timeout: int = 120,
        tool_permissions: Optional[Dict[str, str]] = None,
        connect_tunnel: bool = True,
        just_updated_version: Optional[str] = None,
    ) -> None:
        super().__init__()
        self._token = (token or "").strip()
        self._connect_tunnel = connect_tunnel
        self._just_updated_version = just_updated_version
        self._active_notice: Optional[Dict[str, Any]] = None
        self._ui_bus = UIEventBus()
        self._unsub_bus = None
        self._tunnel_task: Optional[asyncio.Task] = None
        self._active_tab: str = "activity"
        self._sidebar_visible: bool = True
        self._sidebar_user_override: Optional[bool] = None
        self._update_ready_version: Optional[str] = None
        self._auto_updating: bool = False
        self._restart_requested: bool = False
        self._browser_dl_running: bool = False
        self._browser_dl_error: Optional[str] = None

        self.state = ClientState(
            workspace_dir=str(Path(workspace_dir).resolve()),
            ask_permission=(tool_policy == "ask_everytime"),
            tool_policy=tool_policy,
            tool_permissions=dict(tool_permissions or {}),
            ask_on_readonly=bool(ask_on_readonly),
            default_timeout=int(default_timeout or 120),
            tui_mode=True,
            ui_bus=self._ui_bus,
        )

    def compose(self) -> ComposeResult:
        with Horizontal(id="top-header"):
            yield Static(f"SHITCODE v{CLIENT_VERSION}", id="header-brand")
            yield Button(Text("○ CONNECTING"), id="header-status", classes="hdr-btn status-connecting")
            yield Static(socket.gethostname(), id="header-identity")
            yield Static("", id="header-spacer")
            yield Button(Text("Workspace"), id="btn-hdr-workspace", classes="hdr-btn")
            yield Button(Text("Policy: Auto"), id="btn-hdr-policy", classes="hdr-btn")

        yield Button(Text(""), id="update-banner")
        yield Button(Text(""), id="notice-banner")
        yield Button(Text(""), id="browser-dl-banner")

        with Horizontal(id="body-split"):
            with Vertical(id="main-pane"):
                with Horizontal(id="view-tabs"):
                    yield Button(Text("Activity"), id="tab-activity", classes="view-tab-btn is-active")
                    yield Button(Text("Files (0)"), id="tab-files", classes="view-tab-btn")
                    yield Button(Text("Context"), id="tab-context", classes="view-tab-btn")
                    yield Static("", id="tab-actions-spacer")
                    yield Button(Text("Commands"), id="btn-hdr-palette", classes="header-mini-btn")
                    yield Button(Text("Sidebar"), id="btn-hdr-sidebar", classes="header-mini-btn")

                with ContentSwitcher(initial="activity-panel", id="view-switcher"):
                    yield ActivityFeed(on_stop_tool=self._stop_tool_by_id)
                    yield DiffPanel(
                        get_workspace=lambda: self.state.workspace_dir,
                        on_changes_updated=self._on_pending_files_updated,
                    )
                    yield ContextPanel()

            yield SessionSidebar(on_action=self._handle_sidebar_action)

        yield CommandBar(on_command=self._handle_slash_command)

    def on_mount(self) -> None:
        import os
        os.environ["SHITCODE_TUI_ACTIVE"] = "1"
        self._unsub_bus = self._ui_bus.subscribe(self._on_bus_event)
        self._apply_responsive_layout(self.size.width)
        self._refresh_header()
        pending = self.query_one(DiffPanel).refresh_changes()
        self.query_one(SessionSidebar).refresh_summary(self.state, pending)

        if self._just_updated_version:
            feed = self.query_one(ActivityFeed)
            feed.add_log(
                f"Update finished! Now running ShitCode CLI v{self._just_updated_version}. "
                "Changelog: https://shitcode.in/changelog/ — If you face any issues using this update, please visit https://shitcode.in/issues",
                level="info",
            )

        self.run_worker(self._load_remote_notice(), exclusive=False)
        self.run_worker(self._ensure_browser_background(), exclusive=False)

        if not self._token:
            self.state.ws_status = "auth_error"
            self._refresh_header()
            self.call_after_refresh(
                self._prompt_token_modal,
                "Authentication required. Enter your Client Token to connect.",
                True,
                False,
                self._connect_tunnel,
            )
        elif self._connect_tunnel:
            self._start_tunnel()
        else:
            self.state.ws_status = "offline"
            self._refresh_header()

    def _apply_responsive_layout(self, width: int) -> None:
        if not self.is_mounted:
            return
        self.query_one(CommandBar).update_footer_width(width)
        if self._sidebar_user_override is None:
            should_show = width >= 100
            self._sidebar_visible = should_show
            self.query_one(SessionSidebar).set_class(not should_show, "hidden")
        self._refresh_header()

    def on_resize(self, event: events.Resize) -> None:
        self._apply_responsive_layout(event.size.width)

    def on_unmount(self) -> None:
        self.state.is_running = False
        self._ui_bus.cancel_all_pending()
        try:
            from core.browser_installer import stop_active_browser_download
            stop_active_browser_download()
        except Exception:
            pass
        if self.state.ws:
            try:
                asyncio.create_task(self.state.ws.close())
            except Exception:
                pass
        if self._unsub_bus:
            self._unsub_bus()
            self._unsub_bus = None
        if self._tunnel_task and not self._tunnel_task.done():
            self._tunnel_task.cancel()

    def _is_typing_in_input(self) -> bool:
        focused = self.focused
        return isinstance(focused, (Input, TextArea))

    def _start_tunnel(self) -> None:
        if self._tunnel_task and not self._tunnel_task.done():
            return
        self._tunnel_task = asyncio.create_task(
            run_client_loop(
                device_token=self._token,
                workspace_dir=self.state.workspace_dir,
                ask_permission=(self.state.tool_policy == "ask_everytime"),
                tool_policy=self.state.tool_policy,
                ask_on_readonly=self.state.ask_on_readonly,
                default_timeout=self.state.default_timeout,
                tool_permissions=self.state.tool_permissions,
                existing_state=self.state,
            )
        )

        def _on_tunnel_done(task: asyncio.Task) -> None:
            if task.cancelled():
                return
            exc = task.exception()
            if exc is not None and self.is_mounted:
                self.state.ws_connected = False
                self.state.ws_status = "disconnected"
                self._refresh_header()
                self.query_one(ActivityFeed).add_log(f"Connection error: {exc}", level="error")

        self._tunnel_task.add_done_callback(_on_tunnel_done)

    def _refresh_header(self) -> None:
        if not self.is_mounted:
            return
        w = self.size.width or 100
        st = (self.state.ws_status or "connecting").lower()
        lat = self.state.ws_latency_ms
        st_widget = self.query_one("#header-status", Button)
        st_widget.remove_class("status-online", "status-connecting", "status-offline")

        if self.state.ws_connected or st == "connected":
            st_lbl = f"● ONLINE {lat}ms" if (lat and w >= 100) else "● ONLINE"
            st_widget.label = Text(st_lbl)
            st_widget.add_class("status-online")
        elif st in ("connecting", "reconnecting"):
            st_lbl = "○ CONNECTING" if st == "connecting" else "○ RETRYING"
            st_widget.label = Text(st_lbl)
            st_widget.add_class("status-connecting")
        elif st == "auth_error" or not self._token:
            st_widget.label = Text("✕ SIGN IN")
            st_widget.add_class("status-offline")
        else:
            st_widget.label = Text("✕ OFFLINE")
            st_widget.add_class("status-offline")

        # Show real computer name + live authenticated email
        comp_name = (self.state.device_name or "").strip()
        if not comp_name or comp_name.lower() == "local pc":
            comp_name = socket.gethostname()
        ident_w = self.query_one("#header-identity", Static)
        has_email = bool(self.state.user_email and self.state.user_email != "user")
        if w >= 112 and has_email:
            ident_w.update(escape(f"{comp_name} ({truncate_name(self.state.user_email, 24)})"))
            ident_w.display = True
        elif w >= 96 and has_email:
            ident_w.update(escape(f"{truncate_name(comp_name, 10)} ({truncate_name(self.state.user_email, 18)})"))
            ident_w.display = True
        elif w >= 84:
            ident_w.update(escape(truncate_name(comp_name, 16)))
            ident_w.display = True
        else:
            ident_w.update(escape(truncate_name(comp_name, 10)))
            ident_w.display = True

        # Clickable Workspace button at top
        ws_leaf = Path(self.state.workspace_dir).name or self.state.workspace_dir
        ws_btn = self.query_one("#btn-hdr-workspace", Button)
        if w >= 100:
            ws_btn.label = Text(f"Workspace: {truncate_name(ws_leaf, 16)}")
        else:
            ws_btn.label = Text(f"Dir: {truncate_name(ws_leaf, 10)}")

        # Clickable Tools Policy button at top
        pol_lbl = format_policy_label(self.state.tool_policy)
        pol_btn = self.query_one("#btn-hdr-policy", Button)
        if w >= 100:
            pol_btn.label = Text(f"Policy: {pol_lbl}")
        else:
            pol_btn.label = Text(pol_lbl)

    def _on_pending_files_updated(self, pending: List[Dict[str, Any]]) -> None:
        if not self.is_mounted:
            return
        self.query_one("#tab-files", Button).label = Text(f"Files ({len(pending)})")
        self.query_one(SessionSidebar).refresh_summary(self.state, pending)

    def _switch_tab(self, tab: str) -> None:
        self._active_tab = tab
        switcher = self.query_one("#view-switcher", ContentSwitcher)
        mapping = {
            "activity": "activity-panel",
            "files": "diff-panel",
            "context": "context-panel",
        }
        switcher.current = mapping.get(tab, "activity-panel")
        for key in ("activity", "files", "context"):
            btn = self.query_one(f"#tab-{key}", Button)
            btn.set_class(key == tab, "is-active")
        if tab == "files":
            self.query_one(DiffPanel).refresh_changes()
        elif tab == "context":
            self.query_one(ContextPanel).refresh_context()

    def _stop_tool_by_id(self, call_id: str) -> None:
        task = self.state.active_tool_tasks.get(str(call_id))
        if task and not task.done():
            task.cancel()
            self.query_one(ActivityFeed).add_log(f"Stopping tool call {call_id}...", level="warn")

    def _on_bus_event(self, ev: Dict[str, Any]) -> None:
        if not self.is_mounted:
            return
        etype = ev.get("type", "")
        feed = self.query_one(ActivityFeed)

        if etype == "status":
            if ev.get("user_email"):
                self.state.user_email = str(ev["user_email"])
            if ev.get("device_name"):
                self.state.device_name = str(ev["device_name"])
            if ev.get("session_id"):
                self.state.session_id = str(ev["session_id"])
            self._refresh_header()
            msg = ev.get("message")
            st = ev.get("state")
            if st == "connected":
                feed.add_log(f"Connected as {self.state.user_email} ({self.state.device_name})", level="info")
            elif msg:
                feed.add_log(f"Connection [{st}]: {msg}", level="warn" if st != "auth_error" else "error")
            pending = self.query_one(DiffPanel).refresh_changes()
            self.query_one(SessionSidebar).refresh_summary(self.state, pending)

        elif etype == "latency":
            self._refresh_header()

        elif etype == "tool_start":
            feed.record_tool_start(
                call_id=str(ev.get("call_id", "")),
                tool=str(ev.get("tool", "tool")),
                arguments=ev.get("arguments") or {},
                time_str=str(ev.get("time", "")),
            )

        elif etype == "tool_end":
            feed.record_tool_end(
                call_id=str(ev.get("call_id", "")),
                status=str(ev.get("status", "completed")),
                elapsed_ms=ev.get("elapsed_ms"),
                output_preview=str(ev.get("output_preview") or ""),
                error=ev.get("error"),
                image_path=ev.get("image_path"),
            )

        elif etype == "file_change":
            pending = self.query_one(DiffPanel).refresh_changes()
            self.query_one(SessionSidebar).refresh_summary(self.state, pending)

        elif etype == "screenshot":
            pending = self.query_one(DiffPanel).refresh_changes()
            self.query_one(SessionSidebar).refresh_summary(self.state, pending)

        elif etype == "context_injected":
            reason = ev.get("reason", "auto")
            feed.add_log(f"Session CONTEXT.md & HISTORY.md injected ({reason}).", level="info")

        elif etype == "config_updated":
            self._refresh_header()
            pending = self.query_one(DiffPanel).refresh_changes()
            self.query_one(SessionSidebar).refresh_summary(self.state, pending)

        elif etype == "update_available":
            ver = str(ev.get("version") or "").strip()
            banner = self.query_one("#update-banner", Button)
            if get_auto_update() and not self._auto_updating and not self._update_ready_version:
                self._auto_updating = True
                banner.label = Text(f"Downloading ShitCode CLI v{ver} automatically…")
                banner.add_class("visible")
                feed.add_log(f"New version v{ver} found. Auto-Update is ON — installing in background…", level="info")

                async def _auto_upd_worker() -> None:
                    try:
                        ok = await asyncio.to_thread(
                            lambda: execute_update_routine(root_dir=None, skip_prompt=True, quiet=True)
                        )
                        if ok:
                            new_ver = load_client_version() or ver
                            self._mark_update_ready(new_ver)
                        else:
                            banner.label = Text(f"Update v{ver} available — Click to open /update")
                            feed.add_log(f"Auto-update to v{ver} could not finish. Open /update to retry.", level="warn")
                    except Exception as exc:
                        banner.label = Text(f"Update v{ver} available — Click to open /update")
                        feed.add_log(f"Auto-update error: {exc}", level="error")
                    finally:
                        self._auto_updating = False

                self.run_worker(_auto_upd_worker(), exclusive=False)
            elif not self._update_ready_version:
                banner.label = Text(f"Update available: v{ver} (current v{CLIENT_VERSION}) — Click to open /update")
                banner.add_class("visible")
                feed.add_log(f"Update available: v{ver}. Open /update to install.", level="info")

        elif etype == "log":
            feed.add_log(str(ev.get("message", "")), level=str(ev.get("level", "info")))

        elif etype == "permission_request":
            cid = str(ev.get("call_id", ""))
            tool_name = str(ev.get("tool", "tool"))
            args = ev.get("arguments") or {}

            def _on_perm_decision(decision: str) -> None:
                self._ui_bus.resolve_permission(cid, decision or "deny")

            self.push_screen(PermissionModal(cid, tool_name, args), _on_perm_decision)

        elif etype == "token_required":
            reason = str(ev.get("reason", "Client token is invalid or revoked."))
            self._prompt_token_modal(reason=reason, required=True, resolve_bus=True)

    def _prompt_token_modal(
        self,
        reason: str = "",
        required: bool = False,
        resolve_bus: bool = False,
        start_tunnel_after: bool = False,
    ) -> None:
        masked = f"{self._token[:10]}...{self._token[-6:]}" if len(self._token) > 16 else ""

        def _on_token(new_tok: Optional[str]) -> None:
            if resolve_bus:
                if new_tok:
                    self._token = new_tok
                    set_device_token(new_tok)
                    self.state.user_email = "user"
                    self.state.session_id = ""
                    self.state.ws_connected = False
                    self.state.ws_status = "connecting"
                    self._refresh_header()
                self._ui_bus.resolve_token(new_tok)
                return
            if not new_tok:
                if required:
                    self.exit()
                return
            set_device_token(new_tok)
            self.query_one(ActivityFeed).add_log("Client Token updated in config.json. Reconnecting…", level="info")
            self._reconnect_now(new_token=new_tok)

        self.push_screen(TokenModal(current_masked=masked, reason=reason, required=required), _on_token)

    # ---------------- Keybind Actions ----------------

    def action_open_palette(self) -> None:
        commands = [
            ("tab:activity", "View: Tool Activity Feed", "Activity"),
            ("tab:files", "View: Files & Diffs Review", "Ctrl+F"),
            ("tab:context", "View: Context & History", "CONTEXT.md"),
            ("diff:accept_all", "Files: Accept All Pending Changes", "A"),
            ("diff:reject_all", "Files: Reject All Pending Changes", "R"),
            ("policy:cycle", "Security: Switch Tool Policy", "Tab"),
            ("modal:sessions", "Session: Manage, Switch & Delete Sessions", "/sessions"),
            ("modal:settings", "Settings: Context Method, Timeout & Safety", "/settings"),
            ("modal:permissions", "Security: Change Tool Permissions", "/permissions"),
            ("modal:skills", "Skills: Manage Custom Skills", "Ctrl+K"),
            ("modal:screenshots", "Media: Session Screenshots", "/screenshots"),
            ("modal:browser", "Browser: Playwright Engine Manager", "/browser"),
            ("modal:workspace", "Session: Switch Workspace Folder", "/workspace"),
            ("modal:token", "Auth: Update Client Token", "/token"),
            ("action:reconnect", "Connection: Force Reconnect", "/reconnect"),
            ("action:toggle_sidebar", "Layout: Toggle Right Sidebar", "Ctrl+B"),
            ("action:toggle_expand", "Activity: Toggle Expanded View", "Ctrl+O"),
            ("modal:updates", "CLI: Updates & Auto-Update Settings", "/update"),
            ("modal:about", "CLI: App Info & Links", "/about"),
            ("action:quit", "Exit ShitCode CLI", "Ctrl+Q"),
        ]

        def _on_pick(act: Optional[str]) -> None:
            if not act:
                return
            if act == "tab:activity":
                self._switch_tab("activity")
            elif act == "tab:files":
                self._switch_tab("files")
            elif act == "tab:context":
                self._switch_tab("context")
            elif act == "diff:accept_all":
                self._switch_tab("files")
                self.query_one(DiffPanel).accept_all_files()
            elif act == "diff:reject_all":
                self._switch_tab("files")
                self.query_one(DiffPanel).reject_all_files()
            elif act == "policy:cycle":
                self._cycle_policy_now()
            elif act == "modal:sessions":
                self._open_sessions_modal()
            elif act == "modal:settings":
                self._open_settings_modal()
            elif act == "modal:permissions":
                self._open_permissions_modal()
            elif act == "modal:skills":
                self.action_open_skills()
            elif act == "modal:screenshots":
                self._open_screenshots_modal()
            elif act == "modal:browser":
                self._open_browser_modal()
            elif act == "modal:workspace":
                self._open_workspace_modal()
            elif act == "modal:token":
                self._prompt_token_modal()
            elif act == "action:reconnect":
                self._force_reconnect()
            elif act == "action:toggle_sidebar":
                self.action_toggle_sidebar()
            elif act == "action:toggle_expand":
                self.action_toggle_expand()
            elif act == "modal:updates":
                self._open_update_modal()
            elif act == "modal:about":
                self._open_about_modal()
            elif act == "action:quit":
                self.action_quit_app()

        self.push_screen(CommandPaletteModal(commands), _on_pick)

    def action_show_files(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        self._switch_tab("files")

    def action_open_skills(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        def _after(_ok: bool) -> None:
            pending = self.query_one(DiffPanel).refresh_changes()
            self.query_one(SessionSidebar).refresh_summary(self.state, pending)

        self.push_screen(SkillsModal(), _after)

    def action_toggle_sidebar(self) -> None:
        if isinstance(self.screen, ModalScreen) or not self.is_mounted:
            return
        try:
            self._sidebar_visible = not self._sidebar_visible
            self._sidebar_user_override = self._sidebar_visible
            sb = self.query_one(SessionSidebar)
            sb.set_class(not self._sidebar_visible, "hidden")
        except Exception:
            pass

    def action_toggle_expand(self) -> None:
        if isinstance(self.screen, ModalScreen) or not self.is_mounted:
            return
        try:
            expanded = self.query_one(ActivityFeed).toggle_expanded()
            self.state.expanded_request_view = expanded
        except Exception:
            pass

    def action_stop_latest_tool(self) -> None:
        if not self.state.active_tool_tasks:
            return
        last_cid = list(self.state.active_tool_tasks.keys())[-1]
        self._stop_tool_by_id(last_cid)

    def _cycle_policy_now(self) -> None:
        cur = (self.state.tool_policy or "auto").lower()
        idx = POLICY_ORDER.index(cur) if cur in POLICY_ORDER else 0
        nxt = POLICY_ORDER[(idx + 1) % len(POLICY_ORDER)]
        clean = set_tool_policy(nxt)
        self.state.tool_policy = clean
        self.state.ask_permission = (clean == "ask_everytime")
        self._refresh_header()
        self.query_one(ActivityFeed).add_log(f"Security policy switched to '{clean}'.", level="info")
        pending = self.query_one(DiffPanel).refresh_changes()
        self.query_one(SessionSidebar).refresh_summary(self.state, pending)

    def action_cycle_policy(self) -> None:
        if isinstance(self.screen, ModalScreen):
            self.screen.focus_next()
            return
        try:
            cbar = self.query_one(CommandBar)
            if cbar.has_active_suggestions():
                cbar.complete_selected_suggestion()
                return
        except Exception:
            pass
        if self._is_typing_in_input():
            self.screen.focus_next()
            return
        self._cycle_policy_now()

    def _can_diff_shortcut(self) -> bool:
        return (not isinstance(self.screen, ModalScreen)) and (not self._is_typing_in_input()) and self._active_tab == "files"

    def action_diff_accept_file(self) -> None:
        if not self._can_diff_shortcut():
            return
        self.query_one(DiffPanel).accept_active_file()

    def action_diff_reject_file(self) -> None:
        if not self._can_diff_shortcut():
            return
        self.query_one(DiffPanel).reject_active_file()

    def action_diff_accept_all(self) -> None:
        if not self._can_diff_shortcut():
            return
        self.query_one(DiffPanel).accept_all_files()

    def action_diff_reject_all(self) -> None:
        if not self._can_diff_shortcut():
            return
        self.query_one(DiffPanel).reject_all_files()

    def action_diff_accept_hunk(self) -> None:
        if not self._can_diff_shortcut():
            return
        self.query_one(DiffPanel).accept_hunk()

    def action_diff_reject_hunk(self) -> None:
        if not self._can_diff_shortcut():
            return
        self.query_one(DiffPanel).reject_hunk()

    def action_diff_next_hunk(self) -> None:
        if not self._can_diff_shortcut():
            return
        self.query_one(DiffPanel).move_hunk(1)

    def action_diff_prev_hunk(self) -> None:
        if not self._can_diff_shortcut():
            return
        self.query_one(DiffPanel).move_hunk(-1)

    def action_diff_next_file(self) -> None:
        if not self._can_diff_shortcut():
            return
        self.query_one(DiffPanel).move_file(1)

    def action_diff_prev_file(self) -> None:
        if not self._can_diff_shortcut():
            return
        self.query_one(DiffPanel).move_file(-1)

    def action_diff_reveal_file(self) -> None:
        if not self._can_diff_shortcut():
            return
        self.query_one(DiffPanel).reveal_active_file()

    def action_quit_app(self) -> None:
        self.state.is_running = False
        if self.state.ws:
            try:
                asyncio.create_task(self.state.ws.close())
            except Exception:
                pass
        self.exit()

    # ---------------- Modal & Action Helpers ----------------

    def _open_permissions_modal(self) -> None:
        def _after(_ok: bool) -> None:
            self._refresh_header()
            pending = self.query_one(DiffPanel).refresh_changes()
            self.query_one(SessionSidebar).refresh_summary(self.state, pending)

        self.push_screen(PermissionsModal(self.state), _after)

    def _open_screenshots_modal(self) -> None:
        def _after(_ok: bool) -> None:
            pending = self.query_one(DiffPanel).refresh_changes()
            self.query_one(SessionSidebar).refresh_summary(self.state, pending)

        self.push_screen(ScreenshotsModal(self.state), _after)

    def _open_browser_modal(self) -> None:
        def _after(_ok: bool) -> None:
            pending = self.query_one(DiffPanel).refresh_changes()
            self.query_one(SessionSidebar).refresh_summary(self.state, pending)

        self.push_screen(BrowserModal(), _after)

    def _open_workspace_modal(self) -> None:
        def _on_ws(new_ws: Optional[str]) -> None:
            if not new_ws:
                return
            apply_workspace(new_ws)
            self.state.workspace_dir = new_ws
            set_workspace_dir(new_ws)
            self._refresh_header()
            pending = self.query_one(DiffPanel).refresh_changes()
            self.query_one(ContextPanel).refresh_context()
            self.query_one(SessionSidebar).refresh_summary(self.state, pending)
            self.query_one(ActivityFeed).add_log(f"Workspace switched live to: {new_ws}", level="info")

        self.push_screen(WorkspaceModal(self.state.workspace_dir), _on_ws)

    def _reconnect_now(self, new_token: Optional[str] = None) -> None:
        if new_token is not None:
            self._token = new_token.strip()
            self.state.reconnect_with_new_token = self._token
            self.state.user_email = "user"
            self.state.session_id = ""
        if not self._token:
            self._prompt_token_modal(reason="Enter your Client Token to connect.")
            return
        self.state.is_running = True
        self.state.force_reconnect = True
        self.state.ws_connected = False
        self.state.ws_status = "connecting"
        self._refresh_header()
        pending = self.query_one(DiffPanel).refresh_changes()
        self.query_one(SessionSidebar).refresh_summary(self.state, pending)

        if self._tunnel_task is None or self._tunnel_task.done():
            if self._connect_tunnel:
                self._start_tunnel()
            return

        if getattr(self.state, "reconnect_event", None) is not None:
            self.state.reconnect_event.set()
        if self.state.ws:
            try:
                asyncio.create_task(self.state.ws.close())
            except Exception:
                pass

    def _force_reconnect(self) -> None:
        self.query_one(ActivityFeed).add_log("Reconnecting to ShitCode Cloud Gateway…", level="info")
        self._reconnect_now()

    def _mark_update_ready(self, new_version: str) -> None:
        self._update_ready_version = new_version
        if not self.is_mounted:
            return
        banner = self.query_one("#update-banner", Button)
        banner.label = Text(f"Update v{new_version} installed — Click here to Restart CLI")
        banner.add_class("visible")
        self.query_one(ActivityFeed).add_log(
            f"Update v{new_version} installed cleanly! Click the top banner or open /update to Restart CLI. "
            "Changelog: https://shitcode.in/changelog/ | Issues & fixes: https://shitcode.in/issues",
            level="info",
        )

    async def _load_remote_notice(self) -> None:
        try:
            from core.notices import fetch_active_notice
            notice = await asyncio.to_thread(fetch_active_notice, "cli", 3.0)
        except Exception:
            notice = None
        if not notice or not self.is_mounted:
            return
        self._active_notice = notice
        title = notice.get("title") or ""
        msg = notice.get("message") or ""
        url = notice.get("url") or ""
        level = notice.get("level") or "info"
        summary = f"{title}: {msg}" if (title and msg) else (title or msg)
        suffix = f" ({url} — click to open/dismiss)" if url else " (click to dismiss)"
        banner = self.query_one("#notice-banner", Button)
        banner.remove_class("level-info", "level-warning", "level-error")
        banner.add_class(f"level-{level}", "visible")
        banner.label = Text(f"Notice: {summary}{suffix}")
        log_lvl = "error" if level == "error" else ("warn" if level == "warning" else "info")
        self.query_one(ActivityFeed).add_log(
            f"[Notice] {summary}" + (f" — {url}" if url else ""),
            level=log_lvl,
        )

    def _update_browser_banner(self, text: str, status_cls: Optional[str] = None, visible: bool = True) -> None:
        if not self.is_mounted:
            return
        try:
            banner = self.query_one("#browser-dl-banner", Button)
            banner.remove_class("is-ready", "is-error")
            if status_cls:
                banner.add_class(status_cls)
            banner.label = Text(text)
            if visible:
                banner.add_class("visible")
            else:
                banner.remove_class("visible")
        except Exception:
            pass

    async def _ensure_browser_background(self) -> None:
        try:
            from core.browser_installer import ensure_browser_installed, is_browser_ready
        except Exception:
            return

        if await asyncio.to_thread(is_browser_ready):
            return
        if self._browser_dl_running or not self.is_mounted:
            return

        self._browser_dl_running = True
        self._browser_dl_error = None
        self._update_browser_banner(
            "[*] ShitCode Browser: Downloading Chromium browser in background · 1% (click for details)"
        )
        try:
            self.query_one(ActivityFeed).add_log(
                "ShitCode Browser is downloading in the background — you can use the CLI normally.",
                level="info",
            )
        except Exception:
            pass

        last_state = {"text": ""}

        def _on_progress(stage_title: str, pct: int, _idx: int, _total: int) -> None:
            if not self.is_mounted:
                return
            msg = f"[*] ShitCode Browser: {stage_title} · {pct}% (click for details)"
            if msg == last_state["text"]:
                return
            last_state["text"] = msg
            try:
                self.call_from_thread(self._update_browser_banner, msg, None, True)
            except Exception:
                pass

        try:
            ok, res_msg = await asyncio.to_thread(
                ensure_browser_installed,
                False,
                False,
                True,
                _on_progress,
            )
        except Exception as exc:
            ok, res_msg = False, str(exc)
        finally:
            self._browser_dl_running = False

        if not self.is_mounted:
            return

        if ok:
            self._browser_dl_error = None
            self._update_browser_banner(
                "[✓] ShitCode Browser ready! (100%)",
                status_cls="is-ready",
                visible=True,
            )
            try:
                self.query_one(ActivityFeed).add_log(
                    "Background setup complete: ShitCode Browser is ready.",
                    level="info",
                )
            except Exception:
                pass
            await asyncio.sleep(3.5)
            if self.is_mounted and not self._browser_dl_running:
                self._update_browser_banner("", visible=False)
        else:
            self._browser_dl_error = res_msg
            self._update_browser_banner(
                "[!] ShitCode Browser download interrupted — click here to view or retry",
                status_cls="is-error",
                visible=True,
            )

    def _restart_cli(self) -> None:
        self._restart_requested = True
        self.state.is_running = False
        if self.state.ws:
            try:
                asyncio.create_task(self.state.ws.close())
            except Exception:
                pass
        self.exit()

    def _open_sessions_modal(self) -> None:
        def _on_changed(sess: Dict[str, Any]) -> None:
            ws = str(sess.get("workspace_dir") or self.state.workspace_dir)
            if ws and Path(ws).is_dir():
                apply_workspace(ws)
                self.state.workspace_dir = ws
            self._refresh_header()
            self.query_one(ContextPanel).refresh_context()
            pending = self.query_one(DiffPanel).refresh_changes()
            self.query_one(SessionSidebar).refresh_summary(self.state, pending)
            self.query_one(ActivityFeed).add_log(
                f"Active session: {sess.get('title') or sess.get('id')} ({ws})",
                level="info",
            )

        self.push_screen(
            SessionsModal(
                current_workspace=self.state.workspace_dir,
                on_session_changed=_on_changed,
            )
        )

    def _open_settings_modal(self) -> None:
        def _on_changed(snap: Dict[str, Any]) -> None:
            self.state.tool_policy = str(snap.get("tool_policy") or self.state.tool_policy)
            self.state.ask_permission = self.state.tool_policy == "ask_everytime"
            self.state.ask_on_readonly = bool(snap.get("ask_on_readonly", self.state.ask_on_readonly))
            self.state.default_timeout = int(snap.get("default_timeout", self.state.default_timeout) or 120)
            self._refresh_header()
            self.query_one(ContextPanel).refresh_context()
            pending = self.query_one(DiffPanel).refresh_changes()
            self.query_one(SessionSidebar).refresh_summary(self.state, pending)

        self.push_screen(
            SettingsModal(
                on_settings_changed=_on_changed,
                on_open_permissions=self._open_permissions_modal,
                on_open_sessions=self._open_sessions_modal,
            )
        )

    def _open_update_modal(self) -> None:
        self.push_screen(
            UpdateModal(
                already_updated_version=self._update_ready_version,
                on_update_installed=self._mark_update_ready,
                on_restart=self._restart_cli,
            )
        )

    def _open_about_modal(self) -> None:
        self.push_screen(AboutModal(on_open_updates=self._open_update_modal))

    def _handle_sidebar_action(self, action: str, payload: Any) -> None:
        if action == "open_file" and payload:
            self._switch_tab("files")
            self.query_one(DiffPanel).select_file(str(payload))
        elif action == "open_files_tab":
            self._switch_tab("files")
        elif action == "open_sessions":
            self._open_sessions_modal()
        elif action == "open_settings":
            self._open_settings_modal()
        elif action == "open_permissions":
            self._open_permissions_modal()
        elif action == "open_skills":
            self.action_open_skills()
        elif action == "open_browser":
            self._open_browser_modal()
        elif action == "open_screenshots":
            self._open_screenshots_modal()
        elif action == "open_workspace":
            self._open_workspace_modal()
        elif action == "open_token":
            self._prompt_token_modal()
        elif action == "reconnect":
            self._force_reconnect()
        elif action == "open_updates":
            self._open_update_modal()
        elif action == "open_about":
            self._open_about_modal()

    def _handle_slash_command(self, raw: str) -> None:
        parts = raw.strip().split(maxsplit=1)
        cmd = parts[0].lower().lstrip("/")
        arg = parts[1].strip() if len(parts) > 1 else ""
        feed = self.query_one(ActivityFeed)

        if cmd in ("sessions", "session"):
            self._open_sessions_modal()
        elif cmd in ("settings", "setting", "config"):
            self._open_settings_modal()
        elif cmd in ("diff", "files"):
            self._switch_tab("files")
            if arg.lower() == "accept all":
                self.query_one(DiffPanel).accept_all_files()
            elif arg.lower() == "reject all":
                self.query_one(DiffPanel).reject_all_files()
        elif cmd in ("activity", "home"):
            self._switch_tab("activity")
        elif cmd == "context":
            self._switch_tab("context")
        elif cmd in ("skills", "skill"):
            self.action_open_skills()
        elif cmd in ("screenshots", "screenshot", "media"):
            self._open_screenshots_modal()
        elif cmd == "browser":
            self._open_browser_modal()
        elif cmd in ("permissions", "policy", "perm"):
            if arg.lower() in POLICY_ORDER:
                clean = set_tool_policy(arg.lower())
                self.state.tool_policy = clean
                self.state.ask_permission = (clean == "ask_everytime")
                self._refresh_header()
                feed.add_log(f"Security policy set to '{clean}'.", level="info")
                pending = self.query_one(DiffPanel).refresh_changes()
                self.query_one(SessionSidebar).refresh_summary(self.state, pending)
            else:
                self._open_permissions_modal()
        elif cmd in ("workspace", "cd"):
            if arg:
                target = Path(arg.strip("\"' ")).expanduser().resolve()
                if target.is_dir():
                    apply_workspace(str(target))
                    self.state.workspace_dir = str(target)
                    set_workspace_dir(str(target))
                    try:
                        from core.cli_sessions import update_active_session_workspace
                        update_active_session_workspace(str(target))
                    except Exception:
                        pass
                    self._refresh_header()
                    self.query_one(ContextPanel).refresh_context()
                    pending = self.query_one(DiffPanel).refresh_changes()
                    self.query_one(SessionSidebar).refresh_summary(self.state, pending)
                    feed.add_log(f"Workspace switched to: {target}", level="info")
                else:
                    feed.add_log(f"Directory not found: {target}", level="error")
            else:
                self._open_workspace_modal()
        elif cmd == "token":
            self._prompt_token_modal()
        elif cmd == "reset-token":
            def _on_reset_tok_confirm(ok: bool) -> None:
                if not ok:
                    return
                reset_device_token()
                self._token = ""
                self.state.ws_status = "auth_error"
                self._refresh_header()
                self._prompt_token_modal(reason="Stored Client Token cleared. Enter a new token to reconnect.", required=True)

            self.push_screen(
                ConfirmModal(
                    "Reset Client Token",
                    "Clear your saved Client Token from config.json and disconnect this session?",
                    confirm_label="Reset Token",
                ),
                _on_reset_tok_confirm,
            )
        elif cmd == "reconnect":
            self._force_reconnect()
        elif cmd == "status":
            lat = f"{self.state.ws_latency_ms}ms" if self.state.ws_latency_ms else "n/a"
            feed.add_log(
                f"Status={self.state.ws_status} | Latency={lat} | Policy={self.state.tool_policy} | "
                f"Workspace={self.state.workspace_dir} | Tools={len(TOOLS_MAP)}",
                level="info",
            )
        elif cmd == "tools":
            feed.add_log(f"Active tools ({len(TOOLS_MAP)}): {', '.join(sorted(TOOLS_MAP.keys()))}", level="info")
        elif cmd == "update":
            self._open_update_modal()
        elif cmd in ("about", "info"):
            self._open_about_modal()
        elif cmd in ("clear", "cls"):
            feed.clear_items()
        elif cmd in ("help", "?"):
            self.action_open_palette()
        elif cmd in ("quit", "exit", "q"):
            self.action_quit_app()
        else:
            feed.add_log(f"Unknown command '/{cmd}'. Press Ctrl+P for Command Palette.", level="warn")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "tab-activity":
            self._switch_tab("activity")
        elif bid == "tab-files":
            self._switch_tab("files")
        elif bid == "tab-context":
            self._switch_tab("context")
        elif bid == "btn-hdr-palette":
            self.action_open_palette()
        elif bid == "btn-hdr-sidebar":
            self.action_toggle_sidebar()
        elif bid == "btn-hdr-workspace":
            self._open_workspace_modal()
        elif bid == "btn-hdr-policy":
            self._open_permissions_modal()
        elif bid == "header-status":
            if not self._token or self.state.ws_status == "auth_error":
                self._prompt_token_modal(reason="Enter your Client Token to connect.")
            else:
                self._force_reconnect()
        elif bid == "update-banner":
            if self._update_ready_version:
                self._restart_cli()
            else:
                self._open_update_modal()
        elif bid == "notice-banner":
            notice = self._active_notice
            if notice:
                url = str(notice.get("url") or "").strip()
                if url:
                    try:
                        import webbrowser
                        webbrowser.open(url)
                    except Exception:
                        pass
                try:
                    from core.notices import dismiss_notice_id
                    dismiss_notice_id(str(notice.get("id") or ""))
                except Exception:
                    pass
                self._active_notice = None
            banner = self.query_one("#notice-banner", Button)
            banner.remove_class("visible")
        elif bid == "browser-dl-banner":
            if self._browser_dl_error and not self._browser_dl_running:
                self._update_browser_banner("", visible=False)
                self.run_worker(self._ensure_browser_background(), exclusive=False)
            else:
                self._open_browser_modal()
