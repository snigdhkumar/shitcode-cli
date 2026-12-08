"""Tool Permissions & Policy Selector Modal (/permissions)."""

from __future__ import annotations

from typing import Any, Dict

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from core.config import load_config, save_config, set_tool_policy
from core.models import TOOLS_MAP
from ui.modals.confirm_modal import ConfirmModal

POLICIES = [
    ("auto", "Auto"),
    ("workspace_only", "Workspace"),
    ("ask_everytime", "Ask First"),
    ("custom", "Custom"),
]

RULE_CYCLE = ["default", "allow", "ask", "disallow"]
RULE_LABELS = {
    "default": "Default",
    "allow": "Allow",
    "ask": "Ask",
    "disallow": "Blocked",
}


class PermissionsModal(ModalScreen[bool]):
    """Interactive policy selector and per-tool Allow/Ask/Blocked settings."""

    BINDINGS = [
        ("escape", "close_modal", "Close"),
    ]

    def __init__(self, state: Any) -> None:
        super().__init__()
        self._state = state

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card wide tall"):
            yield Static("Tool Permissions & Policy", classes="modal-title")
            yield Static(
                "Pick a policy or click Change on any tool (Default → Allow → Ask → Blocked).",
                classes="modal-subtitle",
            )
            with Horizontal(id="perm-policy-row", classes="modal-actions-left"):
                for pol_key, pol_label in POLICIES:
                    yield Button(Text(pol_label), id=f"pol-{pol_key}", classes="btn-secondary")
            yield Static("", id="perm-matrix-status", classes="modal-subtitle")
            yield VerticalScroll(id="perm-tool-list", classes="modal-body")
            with Horizontal(classes="modal-actions"):
                yield Button(Text("Reset All"), id="btn-perm-reset-all", classes="btn-secondary")
                yield Button(Text("Done"), id="btn-perm-done", classes="btn-primary")

    def on_mount(self) -> None:
        self._refresh_ui()

    def _refresh_ui(self) -> None:
        active_pol = getattr(self._state, "tool_policy", "auto")
        for pol_key, _ in POLICIES:
            btn = self.query_one(f"#pol-{pol_key}", Button)
            btn.set_class(pol_key == active_pol, "btn-primary")
            btn.set_class(pol_key != active_pol, "btn-secondary")

        overrides: Dict[str, str] = dict(getattr(self._state, "tool_permissions", None) or {})
        box = self.query_one("#perm-tool-list", VerticalScroll)
        box.remove_children()
        for tool_name in sorted(TOOLS_MAP.keys()):
            rule = overrides.get(tool_name, "default")
            if rule == "allow":
                badge = "[#4cc38a]ALLOW[/]"
            elif rule == "ask":
                badge = "[#e3a74f]ASK[/]"
            elif rule == "disallow":
                badge = "[#f17268]BLOCKED[/]"
            else:
                badge = "[dim]DEFAULT[/dim]"
            row = Horizontal(classes="modal-list-row")
            copy = Static(f"[bold]{tool_name:<22}[/bold]  {badge}", classes="modal-list-copy")
            btn = Button(Text("Change"), classes="btn-neutral tool-rule-btn")
            btn.tool_name = tool_name  # type: ignore[attr-defined]
            box.mount(row)
            row.mount(copy)
            row.mount(btn)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "btn-perm-done":
            self.dismiss(True)
            return

        if bid.startswith("pol-"):
            pol = bid[4:]
            clean = set_tool_policy(pol)
            self._state.tool_policy = clean
            self._state.ask_permission = (clean == "ask_everytime")
            lbl = dict(POLICIES).get(clean, clean)
            self.query_one("#perm-matrix-status", Static).update(f"[#4cc38a]Policy changed to {escape(str(lbl))}.[/]")
            self._refresh_ui()
            return

        if bid == "btn-perm-reset-all":
            def _on_reset_confirm(ok: bool) -> None:
                if not ok:
                    return
                cfg = load_config()
                cfg["tool_permissions"] = {}
                save_config(cfg)
                self._state.tool_permissions = {}
                self.query_one("#perm-matrix-status", Static).update("[#4cc38a]All custom tool rules reset to Default.[/]")
                self._refresh_ui()

            self.app.push_screen(
                ConfirmModal(
                    "Reset Tool Rules",
                    "Reset all custom per-tool permission rules back to Default?",
                    confirm_label="Reset All",
                ),
                _on_reset_confirm,
            )
            return

        if event.button.has_class("tool-rule-btn"):
            tname = getattr(event.button, "tool_name", None)
            if not tname:
                return
            cfg = load_config()
            perms = dict(cfg.get("tool_permissions") or {})
            cur = perms.get(tname, "default")
            idx = RULE_CYCLE.index(cur) if cur in RULE_CYCLE else -1
            nxt = RULE_CYCLE[(idx + 1) % len(RULE_CYCLE)]
            if nxt == "default":
                perms.pop(tname, None)
            else:
                perms[tname] = nxt
            cfg["tool_permissions"] = perms
            save_config(cfg)
            self._state.tool_permissions = perms
            self.query_one("#perm-matrix-status", Static).update(
                f"[#4cc38a]'{escape(str(tname))}' changed to {escape(str(RULE_LABELS.get(nxt, nxt)))}.[/]"
            )
            self._refresh_ui()

    def action_close_modal(self) -> None:
        self.dismiss(True)
