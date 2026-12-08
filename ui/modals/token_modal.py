"""Client Token Configuration & Recovery Modal (/token)."""

from __future__ import annotations

from typing import Optional

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static


class TokenModal(ModalScreen[Optional[str]]):
    """Modal for entering or updating a ShitCode Client Token (sc_client_...)."""

    BINDINGS = [
        ("escape", "cancel", "Cancel"),
    ]

    def __init__(self, current_masked: str = "", reason: str = "", required: bool = False) -> None:
        super().__init__()
        self._current_masked = current_masked
        self._reason = reason
        self._required = required

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card"):
            yield Static("Client Token Configuration", classes="modal-title")
            if self._reason:
                yield Static(f"[#e3a74f]{escape(str(self._reason))}[/]", classes="modal-subtitle")
            elif self._current_masked:
                yield Static(f"Current token: [bold]{escape(str(self._current_masked))}[/bold]", classes="modal-subtitle")
            yield Static(
                "Get your Client Token at [bold]https://dashboard.shitcode.in[/bold] → Devices → Copy Token.",
                classes="modal-subtitle",
            )
            yield Input(placeholder="sc_client_...", password=True, id="tok-input", classes="modal-input")
            yield Static("", id="tok-error", classes="modal-subtitle")
            with Horizontal(classes="modal-actions"):
                if not self._required:
                    yield Button("Cancel", id="btn-tok-cancel", classes="btn-secondary")
                else:
                    yield Button("Quit", id="btn-tok-cancel", classes="btn-danger")
                yield Button("Save & Connect", id="btn-tok-save", classes="btn-primary")

    def on_mount(self) -> None:
        self.query_one("#tok-input", Input).focus()

    def _submit(self) -> None:
        tok = self.query_one("#tok-input", Input).value.strip()
        if not tok:
            self.query_one("#tok-error", Static).update("[#f17268]Please enter a valid Client Token.[/]")
            return
        self.dismiss(tok)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "tok-input":
            self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-tok-save":
            self._submit()
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)
