"""Bottom Slash-Command Bar with clickable suggestions, Tab autocomplete, Up/Down & PageUp/PageDown."""

from __future__ import annotations

from typing import Any, Callable, List, Tuple

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Input, Static

TUI_SLASH_COMMANDS: List[Tuple[str, str]] = [
    ("/sessions", "Manage, switch, create, rename & delete sessions"),
    ("/settings", "Context method, execution timeout, shell & safety settings"),
    ("/diff", "Review pending file changes"),
    ("/files", "Open Files & Diffs panel"),
    ("/activity", "Switch to live Activity feed"),
    ("/context", "View & edit CONTEXT.md and HISTORY.md"),
    ("/skills", "Manage custom skills"),
    ("/screenshots", "View session screenshots"),
    ("/browser", "Manage automated Chromium browser"),
    ("/permissions", "Change tool permissions & policy"),
    ("/workspace", "Switch active workspace folder"),
    ("/token", "Update Client Token"),
    ("/reconnect", "Reconnect to ShitCode Gateway"),
    ("/status", "Show connection status & latency"),
    ("/tools", "List all active MCP tools"),
    ("/update", "Check updates & Auto-Update settings"),
    ("/about", "View App Info, version & legal links"),
    ("/clear", "Clear Activity feed"),
    ("/quit", "Disconnect and exit"),
]

PAGE_SIZE = 6

FOOTER_WIDE = (
    "[bold]Tab[/] policy · [bold]^P[/] commands · [bold]^F[/] files · "
    "[bold]^K[/] skills · [bold]^B[/] sidebar · [bold]^O[/] expand · [bold]^Q[/] quit"
)
FOOTER_NARROW = (
    "[bold]Tab[/] policy · [bold]^P[/] cmds · [bold]^F[/] files · "
    "[bold]^K[/] skills · [bold]^B[/] bar · [bold]^Q[/] quit"
)


class CommandBar(Vertical):
    """Bottom slash-command input with clickable scrollable suggestions and responsive footer."""

    def __init__(self, on_command: Callable[[str], None], **kwargs: Any) -> None:
        super().__init__(id="command-bar-wrap", **kwargs)
        self._on_command = on_command
        self._matches: List[Tuple[str, str]] = []
        self._selected_idx: int = 0
        self._window_start: int = 0

    def compose(self) -> ComposeResult:
        yield Vertical(id="command-suggestions")
        with Horizontal(id="command-input-row"):
            yield Static("❯", id="command-prompt-label")
            yield Input(
                placeholder="Type / for commands (PgDn for all) or press Ctrl+P",
                id="command-input",
            )
        yield Static(FOOTER_WIDE, id="keybind-footer")

    def update_footer_width(self, width: int) -> None:
        if not self.is_mounted:
            return
        self.query_one("#keybind-footer", Static).update(FOOTER_WIDE if width >= 92 else FOOTER_NARROW)

    def focus_input(self) -> None:
        self.query_one("#command-input", Input).focus()

    def has_active_suggestions(self) -> bool:
        return bool(self._matches) and self.query_one("#command-input", Input).has_focus

    def complete_selected_suggestion(self) -> bool:
        if not self._matches:
            return False
        inp = self.query_one("#command-input", Input)
        cmd = self._matches[self._selected_idx % len(self._matches)][0]
        inp.value = cmd
        inp.cursor_position = len(cmd)
        self._hide_suggestions()
        return True

    def _hide_suggestions(self) -> None:
        self._matches = []
        self._selected_idx = 0
        self._window_start = 0
        sug = self.query_one("#command-suggestions", Vertical)
        for ch in list(sug.children):
            ch.remove()
        sug.remove_class("visible")

    def _sync_window(self) -> None:
        total = len(self._matches)
        if total <= PAGE_SIZE:
            self._window_start = 0
            return
        if self._selected_idx < self._window_start:
            self._window_start = self._selected_idx
        elif self._selected_idx >= self._window_start + PAGE_SIZE:
            self._window_start = self._selected_idx - PAGE_SIZE + 1
        max_start = max(0, total - PAGE_SIZE)
        self._window_start = max(0, min(self._window_start, max_start))

    def _render_suggestions(self) -> None:
        sug = self.query_one("#command-suggestions", Vertical)
        for ch in list(sug.children):
            ch.remove()
        total = len(self._matches)
        if total == 0:
            sug.mount(Static("[dim]No matching commands.[/dim]", classes="cmd-sug-pager"))
            sug.add_class("visible")
            return
        self._sync_window()
        end = min(total, self._window_start + PAGE_SIZE)
        for idx in range(self._window_start, end):
            c, d = self._matches[idx]
            btn = Button(
                Text(f"{c:<14} {d}"),
                classes="cmd-sug-btn" + (" is-selected" if idx == self._selected_idx else ""),
            )
            btn.can_focus = False
            btn.cmd_value = c  # type: ignore[attr-defined]
            sug.mount(btn)
        if total > PAGE_SIZE:
            sug.mount(
                Static(
                    f" {self._window_start + 1}–{end} of {total} · ↑/↓ move · PgUp/PgDn page · Click or Enter to run",
                    classes="cmd-sug-pager",
                )
            )
        sug.add_class("visible")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.has_class("cmd-sug-btn"):
            cmd = getattr(event.button, "cmd_value", None)
            if cmd:
                inp = self.query_one("#command-input", Input)
                inp.value = ""
                self._hide_suggestions()
                self._on_command(str(cmd))

    def on_key(self, event: events.Key) -> None:
        inp = self.query_one("#command-input", Input)
        if not inp.has_focus or not self._matches:
            return
        total = len(self._matches)
        if event.key == "tab":
            self.complete_selected_suggestion()
            event.prevent_default()
            event.stop()
        elif event.key == "down":
            self._selected_idx = (self._selected_idx + 1) % total
            self._render_suggestions()
            event.prevent_default()
            event.stop()
        elif event.key == "up":
            self._selected_idx = (self._selected_idx - 1) % total
            self._render_suggestions()
            event.prevent_default()
            event.stop()
        elif event.key == "pagedown":
            if self._selected_idx >= total - 1:
                self._selected_idx = 0
                self._window_start = 0
            else:
                self._selected_idx = min(total - 1, self._selected_idx + PAGE_SIZE)
                self._window_start = min(max(0, total - PAGE_SIZE), self._window_start + PAGE_SIZE)
            self._render_suggestions()
            event.prevent_default()
            event.stop()
        elif event.key == "pageup":
            if self._selected_idx <= 0:
                self._selected_idx = total - 1
                self._window_start = max(0, total - PAGE_SIZE)
            else:
                self._selected_idx = max(0, self._selected_idx - PAGE_SIZE)
                self._window_start = max(0, self._window_start - PAGE_SIZE)
            self._render_suggestions()
            event.prevent_default()
            event.stop()
        elif event.key == "escape":
            self._hide_suggestions()
            event.prevent_default()
            event.stop()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "command-input":
            return
        val = event.value.strip().lower()
        if not val.startswith("/") or " " in val:
            self._hide_suggestions()
            return
        self._matches = [(c, d) for c, d in TUI_SLASH_COMMANDS if c.startswith(val) or val[1:] in c]
        self._selected_idx = 0
        self._window_start = 0
        self._render_suggestions()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "command-input":
            return
        cmd = event.value.strip()
        if cmd.startswith("/") and " " not in cmd and self._matches:
            exact = [c for c, _ in self._matches if c == cmd.lower()]
            if not exact:
                cmd = self._matches[self._selected_idx % len(self._matches)][0]
        event.input.value = ""
        self._hide_suggestions()
        if cmd:
            self._on_command(cmd)
