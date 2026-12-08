"""Interactive Session Manager Modal (/sessions) for ShitCode CLI.

Allows resuming, switching, creating, renaming, and deleting sessions just like ShitCode Desktop.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from core.cli_sessions import (
    create_session,
    delete_session,
    list_sessions,
    rename_session,
    switch_session,
)
from ui.modals.confirm_modal import ConfirmModal


class SessionsModal(ModalScreen[Optional[Dict[str, Any]]]):
    """Manage, switch, create, rename, and delete persistent CLI sessions."""

    BINDINGS = [
        ("escape", "close_modal", "Close"),
    ]

    def __init__(
        self,
        current_workspace: str = "",
        on_session_changed: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        super().__init__()
        self._current_workspace = current_workspace
        self._on_session_changed = on_session_changed
        self._active_id: str = ""
        self._selected_id: str = ""
        self._sessions: List[Dict[str, Any]] = []

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card wide"):
            yield Static("Sessions Manager", classes="modal-title")
            yield Static(
                "ShitCode automatically resumes your last opened session on restart. "
                "Select a session below to switch, rename, or delete.",
                classes="modal-subtitle",
            )
            with VerticalScroll(id="sessions-list-scroll"):
                yield Vertical(id="sessions-list-box")

            yield Static("", id="sessions-status-line", classes="modal-subtitle")

            with Horizontal(classes="modal-actions-left"):
                yield Input(placeholder="Session name (for New or Rename)", id="inp-session-title")
                yield Input(
                    value=self._current_workspace,
                    placeholder="Workspace folder (for New Session)",
                    id="inp-session-ws",
                )

            with Horizontal(classes="modal-actions"):
                yield Button(Text("Switch"), id="btn-sess-switch", classes="btn-accept")
                yield Button(Text("New Session"), id="btn-sess-new", classes="btn-primary")
                yield Button(Text("Rename"), id="btn-sess-rename", classes="btn-secondary")
                yield Button(Text("Delete"), id="btn-sess-delete", classes="btn-danger")
                yield Button(Text("Done"), id="btn-sess-done", classes="btn-secondary")

    def on_mount(self) -> None:
        self._refresh_list()

    def _set_status(self, msg: str) -> None:
        if self.is_mounted:
            self.query_one("#sessions-status-line", Static).update(msg)

    def _refresh_list(self) -> None:
        self._active_id, self._sessions = list_sessions()
        if not self._selected_id or not any(s["id"] == self._selected_id for s in self._sessions):
            self._selected_id = self._active_id or (self._sessions[0]["id"] if self._sessions else "")

        box = self.query_one("#sessions-list-box", Vertical)
        box.remove_children()

        if not self._sessions:
            box.mount(Static("[dim]No saved sessions yet.[/dim]"))
            return

        for s in self._sessions:
            sid = str(s["id"])
            title = str(s.get("title") or sid)
            ws = str(s.get("workspace_dir") or "")
            short_ws = ws if len(ws) <= 44 else f"…{ws[-42:]}"
            is_active = sid == self._active_id
            is_sel = sid == self._selected_id
            prefix = "● " if is_active else ("▸ " if is_sel else "  ")
            tag = " [ACTIVE]" if is_active else ""
            btn = Button(
                Text(f"{prefix}{title}{tag}  —  {short_ws}"),
                classes="sb-link-btn" + (" btn-accept" if is_sel else ""),
            )
            btn.session_id = sid  # type: ignore[attr-defined]
            box.mount(btn)

    def _get_selected_session(self) -> Optional[Dict[str, Any]]:
        for s in self._sessions:
            if s["id"] == self._selected_id:
                return s
        return None

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        row_sid = getattr(event.button, "session_id", None)
        if row_sid:
            self._selected_id = str(row_sid)
            sel = self._get_selected_session()
            if sel:
                self.query_one("#inp-session-title", Input).value = str(sel.get("title") or "")
                self.query_one("#inp-session-ws", Input).value = str(sel.get("workspace_dir") or "")
            self._refresh_list()
            return

        if bid == "btn-sess-done":
            self.dismiss(None)
            return

        if bid == "btn-sess-switch":
            if not self._selected_id:
                self._set_status("[#f17268]Select a session first.[/]")
                return
            switched = switch_session(self._selected_id)
            if switched:
                if self._on_session_changed:
                    self._on_session_changed(switched)
                self._set_status(f"[#4cc38a]Switched to '{escape(switched['title'])}'.[/]")
                self.dismiss(switched)
            else:
                self._set_status("[#f17268]Could not switch to selected session.[/]")
            return

        if bid == "btn-sess-new":
            title = self.query_one("#inp-session-title", Input).value.strip()
            ws_raw = self.query_one("#inp-session-ws", Input).value.strip() or self._current_workspace
            ws_path = Path(ws_raw).expanduser().resolve() if ws_raw else Path.home()
            if not ws_path.is_dir():
                self._set_status(f"[#f17268]Folder not found: {escape(str(ws_path))}[/]")
                return
            created = create_session(title=title or ws_path.name, workspace_dir=str(ws_path), activate=True)
            self._selected_id = created["id"]
            if self._on_session_changed:
                self._on_session_changed(created)
            self._refresh_list()
            self._set_status(f"[#4cc38a]Created & switched to '{escape(created['title'])}'.[/]")
            return

        if bid == "btn-sess-rename":
            if not self._selected_id:
                self._set_status("[#f17268]Select a session first.[/]")
                return
            new_title = self.query_one("#inp-session-title", Input).value.strip()
            if not new_title:
                self._set_status("[#e3a74f]Enter a new name in the Session name field first.[/]")
                return
            updated = rename_session(self._selected_id, new_title)
            if updated:
                if updated["id"] == self._active_id and self._on_session_changed:
                    self._on_session_changed(updated)
                self._refresh_list()
                self._set_status(f"[#4cc38a]Renamed session to '{escape(new_title)}'.[/]")
            return

        if bid == "btn-sess-delete":
            sel = self._get_selected_session()
            if not sel:
                self._set_status("[#f17268]Select a session first.[/]")
                return

            def _on_confirm(ok: bool) -> None:
                if not ok:
                    return
                deleted, next_active = delete_session(sel["id"])
                if deleted:
                    self._selected_id = next_active["id"] if next_active else ""
                    if next_active and self._on_session_changed:
                        self._on_session_changed(next_active)
                    self._refresh_list()
                    self._set_status(f"[#4cc38a]Deleted session '{escape(sel.get('title') or sel['id'])}'.[/]")

            self.app.push_screen(
                ConfirmModal(
                    "Delete Session",
                    f"Delete session '{sel.get('title') or sel['id']}' and its CONTEXT.md / HISTORY.md?",
                    confirm_label="Delete",
                    danger=True,
                ),
                _on_confirm,
            )

    def action_close_modal(self) -> None:
        self.dismiss(None)
