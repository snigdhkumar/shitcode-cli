"""Workspace Switcher Modal (/workspace)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from rich.markup import escape
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from core.config import is_internal_client_path


class WorkspaceModal(ModalScreen[Optional[str]]):
    """Prompt user to switch active project workspace live."""

    BINDINGS = [
        ("escape", "cancel", "Cancel"),
    ]

    def __init__(self, current_workspace: str) -> None:
        super().__init__()
        self._current = current_workspace

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card"):
            yield Static("Switch Active Workspace", classes="modal-title")
            yield Static(f"Current: [dim]{escape(str(self._current))}[/dim]", classes="modal-subtitle")
            yield Input(value=self._current, placeholder="Enter project folder path...", id="ws-input", classes="modal-input")
            yield Static("", id="ws-error", classes="modal-subtitle")
            with Horizontal(classes="modal-actions"):
                yield Button("Cancel", id="btn-ws-cancel", classes="btn-secondary")
                yield Button("Switch Workspace", id="btn-ws-save", classes="btn-primary")

    def on_mount(self) -> None:
        self.query_one("#ws-input", Input).focus()

    def _submit(self) -> None:
        raw = self.query_one("#ws-input", Input).value.strip().strip("\"' ")
        if not raw:
            self.query_one("#ws-error", Static).update("[#f17268]Workspace path cannot be empty.[/]")
            return
        target = Path(raw).expanduser().resolve()
        if is_internal_client_path(target):
            self.query_one("#ws-error", Static).update("[#f17268]Cannot use internal shitcode-cli directory.[/]")
            return
        if not target.exists():
            try:
                target.mkdir(parents=True, exist_ok=True)
            except Exception as e:
                self.query_one("#ws-error", Static).update(f"[#f17268]Could not create folder: {escape(str(e))}[/]")
                return
        if not target.is_dir():
            self.query_one("#ws-error", Static).update("[#f17268]Path is not a directory.[/]")
            return
        self.dismiss(str(target))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "ws-input":
            self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-ws-save":
            self._submit()
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)
