"""Interactive CLI Update & Auto-Update Settings Modal (/update)."""

from __future__ import annotations

import asyncio
from typing import Callable, Optional

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from core.config import get_auto_update, set_auto_update
from core.updater import (
    CLIENT_VERSION,
    execute_update_routine,
    get_remote_version_info,
    load_client_version,
)
from ui.modals.confirm_modal import ConfirmModal


class UpdateModal(ModalScreen[Optional[str]]):
    """Manage GitHub CLI updates, Auto-Update ON/OFF toggle, and one-click CLI restart."""

    BINDINGS = [
        ("escape", "close_modal", "Close"),
    ]

    def __init__(
        self,
        already_updated_version: Optional[str] = None,
        on_update_installed: Optional[Callable[[str], None]] = None,
        on_restart: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__()
        self._busy = False
        self._auto_update = get_auto_update()
        self._remote_version: str = ""
        self._update_available: bool = False
        self._installed_version: Optional[str] = already_updated_version
        self._on_update_installed = on_update_installed
        self._on_restart = on_restart

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card wide"):
            yield Static("ShitCode CLI Updates", classes="modal-title")
            yield Static("Checking GitHub for the latest release…", id="upd-status-body", classes="modal-body-auto")
            yield Static("", id="upd-log-line", classes="modal-subtitle")
            with Horizontal(classes="modal-actions-left"):
                yield Button(
                    Text(f"Auto-Update: {'ON' if self._auto_update else 'OFF'}"),
                    id="btn-upd-auto",
                    classes="btn-accept" if self._auto_update else "btn-neutral",
                )
            with Horizontal(classes="modal-actions"):
                yield Button(Text("Check Now"), id="btn-upd-check", classes="btn-secondary")
                yield Button(Text("Install Update"), id="btn-upd-install", classes="btn-primary")
                yield Button(Text("Restart CLI"), id="btn-upd-restart", classes="btn-accept")
                yield Button(Text("Done"), id="btn-upd-done", classes="btn-secondary")

    def on_mount(self) -> None:
        self._sync_buttons()
        if self._installed_version:
            self._render_summary(
                f"Current Version:  [bold]v{escape(CLIENT_VERSION)}[/bold]\n"
                f"Installed Ready:  [#4cc38a]v{escape(self._installed_version)}[/]\n"
                f"Auto-Update:      {'[#4cc38a]ON[/]' if self._auto_update else '[dim]OFF[/dim]'}\n"
                f"Status:           [#4cc38a]Update installed — click Restart CLI to apply.[/]\n"
                f"Changelog:        [cyan]https://shitcode.in/changelog/[/cyan]\n"
                f"Issues / Fixes:   [dim]If you face any issues using this update, visit https://shitcode.in/issues[/dim]"
            )
        else:
            self.run_worker(self._check_updates(auto_install_if_enabled=False), exclusive=True)

    def _set_log(self, msg: str) -> None:
        if not self.is_mounted:
            return
        try:
            self.query_one("#upd-log-line", Static).update(msg)
        except Exception:
            pass

    def _render_summary(self, markup: str) -> None:
        if not self.is_mounted:
            return
        try:
            self.query_one("#upd-status-body", Static).update(markup)
        except Exception:
            pass

    def _sync_buttons(self) -> None:
        if not self.is_mounted:
            return
        try:
            auto_btn = self.query_one("#btn-upd-auto", Button)
            auto_btn.label = Text(f"Auto-Update: {'ON' if self._auto_update else 'OFF'}")
            auto_btn.set_class(self._auto_update, "btn-accept")
            auto_btn.set_class(not self._auto_update, "btn-neutral")

            inst_btn = self.query_one("#btn-upd-install", Button)
            rest_btn = self.query_one("#btn-upd-restart", Button)
            rest_btn.display = bool(self._installed_version)
            inst_btn.display = (not self._installed_version) and self._update_available
        except Exception:
            pass

    async def _check_updates(self, auto_install_if_enabled: bool = False) -> None:
        self._busy = True
        self._set_log("[#e3a74f]Checking snigdhkumar/shitcode-cli on GitHub…[/]")
        try:
            info = await asyncio.to_thread(get_remote_version_info, CLIENT_VERSION)
            if not info.get("ok"):
                err = info.get("error") or "Network error"
                self._update_available = False
                self._render_summary(
                    f"Current Version:  [bold]v{escape(CLIENT_VERSION)}[/bold]\n"
                    f"Latest on GitHub: [dim]Unavailable[/dim]\n"
                    f"Auto-Update:      {'[#4cc38a]ON[/]' if self._auto_update else '[dim]OFF[/dim]'}\n"
                    f"Status:           [#f17268]Check failed: {escape(err)}[/]"
                )
                self._set_log("")
                return

            remote = str(info.get("remote") or CLIENT_VERSION)
            avail = bool(info.get("update_available"))
            self._remote_version = remote
            self._update_available = avail

            if avail:
                self._render_summary(
                    f"Current Version:  [bold]v{escape(CLIENT_VERSION)}[/bold]\n"
                    f"Latest on GitHub: [#4cc38a]v{escape(remote)}[/]\n"
                    f"Auto-Update:      {'[#4cc38a]ON[/]' if self._auto_update else '[dim]OFF[/dim]'}\n"
                    f"Status:           [#4cc38a]Update available! (v{escape(CLIENT_VERSION)} → v{escape(remote)})[/]"
                )
                self._set_log("")
                if auto_install_if_enabled and self._auto_update:
                    self._busy = False
                    self._sync_buttons()
                    await self._perform_install()
                    return
            else:
                self._render_summary(
                    f"Current Version:  [bold]v{escape(CLIENT_VERSION)}[/bold]\n"
                    f"Latest on GitHub: [bold]v{escape(remote)}[/bold]\n"
                    f"Auto-Update:      {'[#4cc38a]ON[/]' if self._auto_update else '[dim]OFF[/dim]'}\n"
                    f"Status:           [#4cc38a]You are up to date.[/]"
                )
                self._set_log("")
        finally:
            self._busy = False
            self._sync_buttons()

    async def _perform_install(self) -> None:
        self._busy = True
        self._set_log("[#e3a74f]Downloading and installing update from GitHub…[/]")
        try:
            ok = await asyncio.to_thread(
                lambda: execute_update_routine(root_dir=None, skip_prompt=True, quiet=True)
            )
            if ok:
                new_ver = load_client_version()
                self._installed_version = new_ver
                self._update_available = False
                self._render_summary(
                    f"Current Version:  [bold]v{escape(CLIENT_VERSION)}[/bold]\n"
                    f"Installed Ready:  [#4cc38a]v{escape(new_ver)}[/]\n"
                    f"Auto-Update:      {'[#4cc38a]ON[/]' if self._auto_update else '[dim]OFF[/dim]'}\n"
                    f"Status:           [#4cc38a]Update finished! Click Restart CLI to apply v{escape(new_ver)}.[/]\n"
                    f"Changelog:        [cyan]https://shitcode.in/changelog/[/cyan]\n"
                    f"Issues / Fixes:   [dim]If you face any issues using this update, visit https://shitcode.in/issues[/dim]"
                )
                self._set_log("[#4cc38a]Update installed cleanly.[/]")
                if self._on_update_installed:
                    self._on_update_installed(new_ver)
            else:
                self._set_log("[#f17268]Update installation failed. Check your connection and try again.[/]")
        except Exception as exc:
            self._set_log(f"[#f17268]Update error: {escape(str(exc))}[/]")
        finally:
            self._busy = False
            self._sync_buttons()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "btn-upd-done":
            self.dismiss(None)
            return

        if bid == "btn-upd-auto":
            self._auto_update = set_auto_update(not self._auto_update)
            self._sync_buttons()
            self._set_log(
                f"[#4cc38a]Auto-Update turned {'ON' if self._auto_update else 'OFF'} in config.json.[/]"
            )
            return

        if bid == "btn-upd-restart":
            self.dismiss("restart")
            if self._on_restart:
                self._on_restart()
            return

        if self._busy:
            self._set_log("[#e3a74f]An update task is already running…[/]")
            return

        if bid == "btn-upd-check":
            self.run_worker(self._check_updates(auto_install_if_enabled=False), exclusive=True)
        elif bid == "btn-upd-install":
            target_ver = self._remote_version or "latest"

            def _on_confirm(ok: bool) -> None:
                if ok:
                    self.run_worker(self._perform_install(), exclusive=True)

            self.app.push_screen(
                ConfirmModal(
                    "Install CLI Update",
                    f"Download and install ShitCode CLI v{target_ver}? Your config, skills, and browser data are preserved.",
                    confirm_label="Install Now",
                    danger=False,
                ),
                _on_confirm,
            )

    def action_close_modal(self) -> None:
        self.dismiss(None)
