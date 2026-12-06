"""OpenCode-style searchable Command Palette modal (Ctrl+P) with OptionList arrow navigation."""

from __future__ import annotations

from typing import List, Optional, Tuple

from textual import events
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option


class CommandPaletteModal(ModalScreen[Optional[str]]):
    """Fuzzy-filterable command palette with Up/Down arrow navigation from the search input."""

    BINDINGS = [
        ("escape", "cancel", "Close"),
    ]

    def __init__(self, commands: List[Tuple[str, str, str]]) -> None:
        """commands: list of (action_id, label, shortcut_or_desc)."""
        super().__init__()
        self._all_commands = commands
        self._filtered: List[Tuple[str, str, str]] = list(commands)

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card tall"):
            yield Static("Command Palette", classes="modal-title")
            yield Input(placeholder="Type to filter commands…", id="palette-search", classes="modal-input")
            yield OptionList(id="palette-options")
            yield Static("[dim]↑/↓ navigate · Enter run · Esc close[/dim]", classes="modal-subtitle")

    def on_mount(self) -> None:
        self._render_options()
        self.query_one("#palette-search", Input).focus()

    def _render_options(self) -> None:
        ol = self.query_one("#palette-options", OptionList)
        ol.clear_options()
        if not self._filtered:
            ol.add_option(Option("No matching commands", id="__none__", disabled=True))
            return
        for act_id, label, meta in self._filtered:
            text = f"{label:<36}  {meta}" if meta else label
            ol.add_option(Option(text, id=act_id))
        ol.highlighted = 0

    def on_key(self, event: events.Key) -> None:
        ol = self.query_one("#palette-options", OptionList)
        if not self._filtered:
            return
        if event.key == "down":
            cur = ol.highlighted if ol.highlighted is not None else -1
            ol.highlighted = (cur + 1) % len(self._filtered)
            event.prevent_default()
            event.stop()
        elif event.key == "up":
            cur = ol.highlighted if ol.highlighted is not None else 0
            ol.highlighted = (cur - 1) % len(self._filtered)
            event.prevent_default()
            event.stop()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "palette-search":
            return
        q = event.value.strip().lower()
        if not q:
            self._filtered = list(self._all_commands)
        else:
            self._filtered = [
                item for item in self._all_commands
                if q in item[1].lower() or q in item[2].lower() or q in item[0].lower()
            ]
        self._render_options()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "palette-search" and self._filtered:
            ol = self.query_one("#palette-options", OptionList)
            idx = ol.highlighted if (ol.highlighted is not None and 0 <= ol.highlighted < len(self._filtered)) else 0
            self.dismiss(self._filtered[idx][0])

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_id and event.option_id != "__none__":
            self.dismiss(str(event.option_id))

    def action_cancel(self) -> None:
        self.dismiss(None)
