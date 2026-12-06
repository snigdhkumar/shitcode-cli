"""Context & History Panel (CONTEXT.md inline editor + HISTORY.md viewer + Send Next toggle)."""

from __future__ import annotations

from typing import Any

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Static, TextArea

from core.session_state import (
    arm_context_injection,
    is_context_injection_armed,
    read_session_context,
    replace_session_context,
)


class ContextPanel(Vertical):
    """Live editor for workspace CONTEXT.md and viewer for rolling HISTORY.md."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(id="context-panel", **kwargs)
        self._inject_armed = False

    def compose(self) -> ComposeResult:
        with Horizontal(id="context-toolbar"):
            yield Static("CONTEXT.md (0 chars)", id="context-meta")
            yield Button(Text("Send Next: OFF"), id="btn-ctx-inject", classes="btn-neutral")
            yield Button(Text("Save"), id="btn-ctx-save", classes="btn-accept")
            yield Button(Text("Refresh"), id="btn-ctx-refresh", classes="btn-neutral")
        with Horizontal(id="context-split"):
            with Vertical(id="context-editor-col"):
                yield Static("[bold]CONTEXT.md[/bold] [dim](Shared AI memory)[/dim]")
                yield TextArea("", id="context-textarea")
            with Vertical(id="history-view-col"):
                yield Static("[bold]HISTORY.md[/bold] [dim](Recent files & tool runs)[/dim]")
                with VerticalScroll(id="history-scroll"):
                    yield Static("(Empty)", id="history-content")

    def on_mount(self) -> None:
        self.refresh_context()

    def refresh_context(self) -> None:
        if not self.is_mounted:
            return
        data = read_session_context()
        raw_ctx = data.get("context_md", "")
        ctx_chars = int(data.get("context_chars", 0) or 0)
        editable_ctx = "" if ctx_chars == 0 else raw_ctx
        hist_md = data.get("history_md", "") or "(No history yet)"
        ws = data.get("workspace_dir", ".")
        self.query_one("#context-meta", Static).update(
            f"CONTEXT.md ({ctx_chars} chars) · [dim]{escape(str(ws))}[/dim]"
        )
        self.query_one("#context-textarea", TextArea).text = editable_ctx
        self.query_one("#history-content", Static).update(escape(hist_md))

        self._inject_armed = is_context_injection_armed()
        btn = self.query_one("#btn-ctx-inject", Button)
        btn.label = Text(f"Send Next: {'ON' if self._inject_armed else 'OFF'}")
        btn.set_class(self._inject_armed, "btn-accept")
        btn.set_class(not self._inject_armed, "btn-neutral")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "btn-ctx-refresh":
            self.refresh_context()
        elif bid == "btn-ctx-save":
            txt = self.query_one("#context-textarea", TextArea).text
            replace_session_context(txt)
            self.refresh_context()
            self.query_one("#context-meta", Static).update(
                f"[#4cc38a]Saved CONTEXT.md ({len(txt.strip())} chars).[/]"
            )
        elif bid == "btn-ctx-inject":
            self._inject_armed = arm_context_injection(not is_context_injection_armed())
            btn = self.query_one("#btn-ctx-inject", Button)
            btn.label = Text(f"Send Next: {'ON' if self._inject_armed else 'OFF'}")
            btn.set_class(self._inject_armed, "btn-accept")
            btn.set_class(not self._inject_armed, "btn-neutral")
