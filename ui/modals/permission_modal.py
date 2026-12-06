"""Focused Tool Permission Approval Modal (never buried by background logs)."""

from __future__ import annotations

import json
from typing import Any, Dict

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static


class PermissionModal(ModalScreen[str]):
    """Blocks tool execution cleanly until user picks allow / always_tool / always / deny."""

    BINDINGS = [
        ("y", "allow_once", "Allow Once"),
        ("a", "always_tool", "Always Allow Tool"),
        ("n", "deny", "Deny"),
        ("escape", "deny", "Deny"),
        ("ctrl+o", "toggle_expand", "Expand/Collapse Args"),
    ]

    def __init__(self, call_id: str, tool_name: str, arguments: Dict[str, Any]) -> None:
        super().__init__()
        self._call_id = call_id
        self._tool_name = tool_name
        self._arguments = arguments or {}
        self._expanded = False

    def _format_args(self) -> str:
        if not self._arguments:
            return "(no arguments)"
        if not self._expanded:
            lines = []
            for k, v in self._arguments.items():
                s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                s = s.replace("\r\n", "\n").split("\n")[0]
                if len(s) > 84:
                    s = s[:81] + "…"
                lines.append(f"[bold #d97757]{escape(str(k))}[/]: {escape(s)}")
            return "\n".join(lines)
        try:
            pretty = json.dumps(self._arguments, indent=2, ensure_ascii=False)
            if len(pretty) > 4000:
                pretty = pretty[:4000] + "\n… (truncated)"
            return escape(pretty)
        except Exception:
            return escape(str(self._arguments))

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card wide"):
            yield Static(f"Permission Request — {escape(self._tool_name)}", classes="modal-title")
            yield Static(
                "AI wants to run a tool on your PC. Press [bold]^O[/bold] to toggle full arguments.",
                classes="modal-subtitle",
            )
            with VerticalScroll(classes="modal-body-auto"):
                yield Static(self._format_args(), id="perm-args-view")
            with Horizontal(classes="modal-actions"):
                yield Button(Text("Deny [N]"), id="btn-perm-deny", classes="btn-danger")
                yield Button(Text("Always All"), id="btn-perm-always-all", classes="btn-secondary")
                yield Button(Text("Always Tool [A]"), id="btn-perm-always-tool", classes="btn-secondary")
                yield Button(Text("Allow [Y]"), id="btn-perm-allow", classes="btn-primary")

    def action_toggle_expand(self) -> None:
        self._expanded = not self._expanded
        self.query_one("#perm-args-view", Static).update(self._format_args())

    def action_allow_once(self) -> None:
        self.dismiss("allow")

    def action_always_tool(self) -> None:
        self.dismiss("always_tool")

    def action_deny(self) -> None:
        self.dismiss("deny")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid == "btn-perm-allow":
            self.dismiss("allow")
        elif bid == "btn-perm-always-tool":
            self.dismiss("always_tool")
        elif bid == "btn-perm-always-all":
            self.dismiss("always")
        else:
            self.dismiss("deny")
