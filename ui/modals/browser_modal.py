"""Browser Automation Engine Control Modal (/browser)."""

from __future__ import annotations

import asyncio
import shutil

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from ui.modals.confirm_modal import ConfirmModal


class BrowserModal(ModalScreen[bool]):
    """Interactive manager for Playwright Chromium status, launch, dynamic install/uninstall, and data clearing."""

    BINDINGS = [
        ("escape", "close_modal", "Close"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._busy = False
        self._is_installed = False

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card wide"):
            yield Static("ShitCode Browser Engine", classes="modal-title")
            yield Static("Loading status…", id="br-status-body", classes="modal-body-auto")
            yield Static("", id="br-log-line", classes="modal-subtitle")
            yield Input(placeholder="https://google.com", value="https://google.com", id="br-url-input", classes="modal-input")
            with Horizontal(classes="modal-actions"):
                yield Button(Text("Open"), id="btn-br-open", classes="btn-primary")
                yield Button(Text("Install"), id="btn-br-toggle-install", classes="btn-secondary")
                yield Button(Text("Clear Data"), id="btn-br-clear-data", classes="btn-danger")
                yield Button(Text("Done"), id="btn-br-done", classes="btn-secondary")

    def on_mount(self) -> None:
        self._refresh_status()

    def _set_log(self, msg: str) -> None:
        if not self.is_mounted:
            return
        try:
            self.query_one("#br-log-line", Static).update(msg)
        except Exception:
            pass

    def _refresh_status(self) -> None:
        if not self.is_mounted:
            return
        try:
            from core.browser_installer import (
                get_playwright_browsers_dir,
                is_browser_downloading,
                is_browser_ready,
                is_chromium_installed,
                is_playwright_installed,
            )
            from tools.browser.manager import BrowserManager, PROFILE_DIR

            mgr = BrowserManager.get_instance()
            ready = is_browser_ready()
            downloading = is_browser_downloading()
            pw_ok = is_playwright_installed()
            cr_ok = is_chromium_installed()
            self._is_installed = bool(cr_ok)
            active = mgr.is_active()
            browsers_dir = get_playwright_browsers_dir()
            has_profile = PROFILE_DIR.exists() and any(PROFILE_DIR.iterdir()) if PROFILE_DIR.exists() else False

            if ready:
                engine_txt = "[#4cc38a]Installed & Ready[/]"
            elif downloading:
                engine_txt = "[#6ab0f3]Downloading in background...[/]"
            else:
                engine_txt = "[#e3a74f]Not Installed[/]"
            pw_txt = "[#4cc38a]OK[/]" if pw_ok else "[#f17268]Missing[/]"
            cr_txt = "[#4cc38a]OK[/]" if cr_ok else "[#f17268]Missing[/]"
            active_txt = f"[#4cc38a]Active ({escape(str(mgr._page.url))})[/]" if (active and mgr._page) else "[dim]Inactive[/dim]"
            prof_txt = "[#4cc38a]Saved logins/cookies[/]" if has_profile else "[dim]Fresh profile[/dim]"

            summary = (
                f"Engine:    {engine_txt}\n"
                f"Playwright:{pw_txt}   Chromium: {cr_txt}\n"
                f"Session:   {active_txt}\n"
                f"Profile:   {prof_txt} ({escape(PROFILE_DIR.name)})\n"
                f"Location:  [dim]{escape(str(browsers_dir))}[/dim]"
            )
        except Exception as e:
            self._is_installed = False
            summary = f"[#f17268]Browser module error: {escape(str(e))}[/]"

        try:
            self.query_one("#br-status-body", Static).update(summary)
            toggle_btn = self.query_one("#btn-br-toggle-install", Button)
            if self._is_installed:
                toggle_btn.label = Text("Uninstall")
                toggle_btn.set_class(True, "btn-danger")
                toggle_btn.set_class(False, "btn-secondary")
            else:
                toggle_btn.label = Text("Install")
                toggle_btn.set_class(False, "btn-danger")
                toggle_btn.set_class(True, "btn-secondary")
        except Exception:
            pass

    async def _run_open(self, url: str) -> None:
        self._busy = True
        self._set_log(f"[#e3a74f]Opening {escape(url)}…[/]")
        try:
            from tools.browser.manager import BrowserManager
            mgr = BrowserManager.get_instance()
            res = await mgr.open(url)
            if res.get("success"):
                self._set_log(f"[#4cc38a]{escape(str(res.get('message') or 'Browser opened.'))}[/]")
            else:
                self._set_log(f"[#f17268]{escape(str(res.get('error') or 'Failed to open browser.'))}[/]")
        except Exception as e:
            self._set_log(f"[#f17268]Failed: {escape(str(e))}[/]")
        finally:
            self._busy = False
            self._refresh_status()

    async def _run_install(self) -> None:
        self._busy = True
        self._set_log("[#e3a74f]Installing Chromium browser engine (non-blocking)…[/]")
        try:
            from core.browser_installer import ensure_browser_installed
            ok, msg = await asyncio.to_thread(ensure_browser_installed, False)
            if ok:
                self._set_log(f"[#4cc38a]{escape(str(msg))}[/]")
            else:
                self._set_log(f"[#f17268]{escape(str(msg))}[/]")
        except Exception as e:
            self._set_log(f"[#f17268]Install failed: {escape(str(e))}[/]")
        finally:
            self._busy = False
            self._refresh_status()

    async def _run_uninstall(self) -> None:
        self._busy = True
        self._set_log("[#e3a74f]Uninstalling Chromium browser binaries…[/]")
        try:
            from core.browser_installer import get_playwright_browsers_dir
            from tools.browser.manager import BrowserManager

            mgr = BrowserManager.get_instance()
            if mgr.is_active():
                await mgr.close()

            bdir = get_playwright_browsers_dir()
            removed = 0
            import asyncio
            if bdir.exists():
                for child in list(bdir.iterdir()):
                    if child.name.startswith("chromium") or child.name.startswith("ffmpeg"):
                        if child.is_dir():
                            await asyncio.to_thread(shutil.rmtree, child, True)
                        else:
                            await asyncio.to_thread(child.unlink, True)
                        removed += 1
            if removed > 0:
                self._set_log("[#4cc38a]Chromium browser uninstalled cleanly.[/]")
            else:
                self._set_log("[dim]Browser binaries were already removed.[/dim]")
        except Exception as e:
            self._set_log(f"[#f17268]Uninstall error: {escape(str(e))}[/]")
        finally:
            self._busy = False
            self._refresh_status()

    async def _run_clear_data(self) -> None:
        self._busy = True
        try:
            from tools.browser.manager import BrowserManager, PROFILE_DIR
            mgr = BrowserManager.get_instance()
            if mgr.is_active():
                await mgr.close()
            import asyncio
            if PROFILE_DIR.exists():
                await asyncio.to_thread(shutil.rmtree, PROFILE_DIR, True)
                self._set_log(f"[#4cc38a]Browser data cleared ({escape(PROFILE_DIR.name)}).[/]")
            else:
                self._set_log("[dim]Browser data is already empty.[/dim]")
        except Exception as e:
            self._set_log(f"[#f17268]Clear data error: {escape(str(e))}[/]")
        finally:
            self._busy = False
            self._refresh_status()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "btn-br-done":
            self.dismiss(True)
            return
        if self._busy:
            self._set_log("[#e3a74f]An operation is already running…[/]")
            return
        if bid == "btn-br-open":
            url = self.query_one("#br-url-input", Input).value.strip() or "https://google.com"
            self.run_worker(self._run_open(url), exclusive=True)
        elif bid == "btn-br-toggle-install":
            if self._is_installed:
                def _on_uninstall_confirm(ok: bool) -> None:
                    if ok:
                        self.run_worker(self._run_uninstall(), exclusive=True)

                self.app.push_screen(
                    ConfirmModal(
                        "Uninstall Browser",
                        "Remove the downloaded Chromium browser engine from your PC? You can reinstall it anytime.",
                        confirm_label="Uninstall",
                    ),
                    _on_uninstall_confirm,
                )
            else:
                self.run_worker(self._run_install(), exclusive=True)
        elif bid == "btn-br-clear-data":
            def _on_clear_confirm(ok: bool) -> None:
                if ok:
                    self.run_worker(self._run_clear_data(), exclusive=True)

            self.app.push_screen(
                ConfirmModal(
                    "Clear Browser Data",
                    "Delete all saved browser cookies, logins, and profile data?",
                    confirm_label="Clear Data",
                ),
                _on_clear_confirm,
            )

    def action_close_modal(self) -> None:
        self.dismiss(True)
