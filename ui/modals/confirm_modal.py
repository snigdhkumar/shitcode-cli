"""Reusable confirmation modal for destructive actions (reject file, delete skill, etc.)."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static


class ConfirmModal(ModalScreen[bool]):
    """Centered Yes/No confirmation modal."""

    BINDINGS = [
        ("escape", "cancel", "Cancel"),
        ("n", "cancel", "No"),
        ("y", "confirm", "Yes"),
    ]

    def __init__(
        self,
        title: str,
        message: str,
        confirm_label: str = "Confirm",
        cancel_label: str = "Cancel",
        danger: bool = True,
    ) -> None:
        super().__init__()
        self._title = title
        self._message = message
        self._confirm_label = confirm_label
        self._cancel_label = cancel_label
        self._danger = danger

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card"):
            yield Static(self._title, classes="modal-title", markup=False)
            yield Static(self._message, classes="modal-body", markup=False)
            with Horizontal(classes="modal-actions"):
                yield Button(self._cancel_label, id="btn-confirm-cancel", classes="btn-secondary")
                yield Button(
                    self._confirm_label,
                    id="btn-confirm-ok",
                    classes="btn-danger" if self._danger else "btn-primary",
                )

    def action_cancel(self) -> None:
        self.dismiss(False)

    def action_confirm(self) -> None:
        self.dismiss(True)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-confirm-ok":
            self.dismiss(True)
        else:
            self.dismiss(False)
