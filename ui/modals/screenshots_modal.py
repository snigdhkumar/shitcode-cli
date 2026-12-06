"""Session Screenshots Viewer Modal (/screenshots)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from tools.browser.manager import SCREENSHOTS_DIR
from ui.modals.confirm_modal import ConfirmModal


def _open_target(target: Path) -> None:
    try:
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["xdg-open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


class ScreenshotsModal(ModalScreen[bool]):
    """Displays all screenshots captured during the active CLI session."""

    BINDINGS = [
        ("escape", "close_modal", "Close"),
        ("f", "open_folder", "Open Folder"),
        ("c", "clear_list", "Clear List"),
    ]

    def __init__(self, state: Any) -> None:
        super().__init__()
        self._state = state

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card wide tall"):
            yield Static("Session Screenshots", classes="modal-title")
            yield Static(f"Folder: {escape(str(SCREENSHOTS_DIR))}", classes="modal-subtitle")
            yield Static("", id="shots-status", classes="modal-subtitle")
            yield VerticalScroll(id="shots-list", classes="modal-body")
            with Horizontal(classes="modal-actions"):
                yield Button(Text("Folder [F]"), id="btn-shots-folder", classes="btn-secondary")
                yield Button(Text("Clear [C]"), id="btn-shots-clear", classes="btn-secondary")
                yield Button(Text("Delete Files"), id="btn-shots-delete-files", classes="btn-danger")
                yield Button(Text("Close"), id="btn-shots-close", classes="btn-primary")

    def on_mount(self) -> None:
        self._render_list()

    def _render_list(self) -> None:
        box = self.query_one("#shots-list", VerticalScroll)
        box.remove_children()
        shots = list(getattr(self._state, "session_screenshots", None) or [])
        if not shots:
            box.mount(
                Static(
                    "[dim]No screenshots captured in this session yet.\n"
                    "When AI captures a desktop or browser screenshot, it appears here automatically.[/dim]"
                )
            )
            return
        for idx, item in enumerate(shots):
            fp = str(item.get("path") or "")
            p = Path(fp) if fp else None
            fname = p.name if p else "screenshot"
            exists = bool(p and p.is_file())
            mark = "" if exists else " [#f17268](missing)[/]"
            row = Horizontal(classes="modal-list-row")
            copy = Static(
                f"[bold]{idx + 1}. {escape(fname)}[/bold]{mark} [dim]\\[{escape(str(item.get('tool', 'shot')))} · {escape(str(item.get('time', '')))}][/dim]",
                classes="modal-list-copy",
            )
            open_btn = Button(Text("Open"), classes="btn-neutral shot-open-btn")
            open_btn.shot_path = fp  # type: ignore[attr-defined]
            box.mount(row)
            row.mount(copy)
            row.mount(open_btn)

    def action_open_folder(self) -> None:
        SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        _open_target(SCREENSHOTS_DIR)
        self.query_one("#shots-status", Static).update(f"[#4cc38a]Opened {escape(str(SCREENSHOTS_DIR))}[/]")

    def action_clear_list(self) -> None:
        self._state.session_screenshots = []
        self.query_one("#shots-status", Static).update("[#4cc38a]Cleared session screenshot list.[/]")
        self._render_list()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "btn-shots-close":
            self.dismiss(True)
        elif bid == "btn-shots-folder":
            self.action_open_folder()
        elif bid == "btn-shots-clear":
            self.action_clear_list()
        elif bid == "btn-shots-delete-files":
            shots = list(getattr(self._state, "session_screenshots", None) or [])
            if not shots:
                self.query_one("#shots-status", Static).update("[dim]No session screenshots to delete.[/dim]")
                return

            def _on_del_confirm(ok: bool) -> None:
                if not ok:
                    return
                removed = 0
                for item in shots:
                    p = Path(str(item.get("path") or ""))
                    if p.is_file():
                        try:
                            p.unlink()
                            removed += 1
                        except Exception:
                            pass
                self._state.session_screenshots = []
                self.query_one("#shots-status", Static).update(
                    f"[#4cc38a]Deleted {removed} screenshot file(s) from disk.[/]"
                )
                self._render_list()

            self.app.push_screen(
                ConfirmModal(
                    "Delete Screenshot Files",
                    f"Permanently delete {len(shots)} screenshot file(s) from disk?",
                    confirm_label="Delete Files",
                ),
                _on_del_confirm,
            )
        elif event.button.has_class("shot-open-btn"):
            fp = getattr(event.button, "shot_path", "")
            p = Path(fp)
            if p.is_file():
                _open_target(p)
                self.query_one("#shots-status", Static).update(f"[#4cc38a]Opened {escape(p.name)}[/]")
            else:
                self.query_one("#shots-status", Static).update(f"[#f17268]File not found: {escape(fp)}[/]")

    def action_close_modal(self) -> None:
        self.dismiss(True)
