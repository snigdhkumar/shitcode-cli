"""Interactive Files & Diff Review Panel with per-hunk, per-file, and keyboard navigation."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Static

from core import file_review
from ui.modals.confirm_modal import ConfirmModal


def truncate_name(name: str, max_len: int) -> str:
    if len(name) <= max_len:
        return name
    if max_len <= 4:
        return name[:max_len]
    keep_head = max(2, (max_len - 1) // 2)
    keep_tail = max(2, max_len - 1 - keep_head)
    return f"{name[:keep_head]}…{name[-keep_tail:]}"


def is_outside_workspace(file_path: str, workspace_dir: str) -> bool:
    ws_raw = (workspace_dir or "").strip()
    fp_raw = (file_path or "").strip()
    if not ws_raw or not fp_raw:
        return False
    try:
        ws = Path(ws_raw).resolve()
        fp = Path(fp_raw).resolve()
        return not fp.is_relative_to(ws)
    except Exception:
        return False


def _reveal_in_os(target_path: str) -> None:
    p = Path(target_path)
    try:
        if os.name == "nt":
            if p.is_file():
                subprocess.Popen(["explorer", "/select,", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif p.parent.is_dir():
                os.startfile(str(p.parent))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            folder = p.parent if p.is_file() else p
            subprocess.Popen(["xdg-open", str(folder)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


class DiffPanel(Vertical):
    """Split-pane file review panel: clickable/keyboard pending files + live hunk viewer."""

    def __init__(
        self,
        get_workspace: Callable[[], str],
        on_changes_updated: Optional[Callable[[List[Dict[str, Any]]], None]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(id="diff-panel", **kwargs)
        self._get_workspace = get_workspace
        self._on_changes_updated = on_changes_updated
        self._pending: List[Dict[str, Any]] = []
        self._selected_path: Optional[str] = None
        self._selected_hunk_idx: int = 0
        self._notice_text: str = ""

    def compose(self) -> ComposeResult:
        with Horizontal(id="diff-toolbar"):
            yield Static("Files: 0 pending", id="diff-summary")
            yield Button(Text("Accept All [A]"), id="btn-diff-accept-all", classes="btn-accept")
            yield Button(Text("Reject All [R]"), id="btn-diff-reject-all", classes="btn-reject")
            yield Button(Text("Refresh"), id="btn-diff-refresh", classes="btn-neutral")
        with Horizontal(id="diff-split"):
            yield VerticalScroll(id="diff-file-list")
            with Vertical(id="diff-detail-pane"):
                with Horizontal(id="diff-file-header"):
                    yield Static("Select a file to inspect hunks", id="diff-active-title")
                    yield Button(Text("Reveal [o]"), id="btn-diff-reveal", classes="btn-neutral")
                    yield Button(Text("Accept [a]"), id="btn-diff-accept-file", classes="btn-accept")
                    yield Button(Text("Reject [r]"), id="btn-diff-reject-file", classes="btn-reject")
                yield Static("", id="diff-notice")
                yield VerticalScroll(id="diff-hunks-scroll")

    def on_mount(self) -> None:
        self.refresh_changes()

    def _set_notice(self, msg: str) -> None:
        self._notice_text = msg
        if not self.is_mounted:
            return
        widget = self.query_one("#diff-notice", Static)
        widget.update(msg)
        widget.set_class(bool(msg), "visible")

    def refresh_changes(self, select_path: Optional[str] = None) -> List[Dict[str, Any]]:
        ws = self._get_workspace()
        self._pending = file_review.list_pending_changes(ws)
        if select_path:
            self._selected_path = select_path
            self._selected_hunk_idx = 0
        elif self._selected_path:
            still_present = any(
                c.get("path") == self._selected_path or c.get("resolvedPath") == self._selected_path
                for c in self._pending
            )
            if not still_present:
                self._selected_path = self._pending[0]["path"] if self._pending else None
                self._selected_hunk_idx = 0
        elif self._pending:
            self._selected_path = self._pending[0]["path"]
            self._selected_hunk_idx = 0

        self._render_all()
        if self._on_changes_updated:
            self._on_changes_updated(self._pending)
        return self._pending

    def select_file(self, file_path: str) -> None:
        self._selected_path = file_path
        self._selected_hunk_idx = 0
        self._set_notice("")
        self._render_all()

    def move_file(self, delta: int) -> None:
        if not self._pending:
            return
        cur_idx = 0
        for i, item in enumerate(self._pending):
            if self._selected_path in (item.get("path"), item.get("resolvedPath")):
                cur_idx = i
                break
        nxt_idx = (cur_idx + delta) % len(self._pending)
        self.select_file(self._pending[nxt_idx]["path"])

    def _get_active(self) -> Optional[Dict[str, Any]]:
        if not self._selected_path:
            return None
        for item in self._pending:
            if item.get("path") == self._selected_path or item.get("resolvedPath") == self._selected_path:
                return item
        return None

    def _render_all(self) -> None:
        if not self.is_mounted:
            return
        ws = self._get_workspace()
        total_add = sum(int(c.get("lines_added", 0)) for c in self._pending)
        total_del = sum(int(c.get("lines_removed", 0)) for c in self._pending)
        self.query_one("#diff-summary", Static).update(
            f"Pending: [bold]{len(self._pending)}[/bold]  "
            f"[#4cc38a]+{total_add}[/] [#f17268]-{total_del}[/]  [dim](\\[/] files · j/k hunks)[/dim]"
        )

        # 1. File list (compact 2-line rows with middle-ellipsized names)
        flist = self.query_one("#diff-file-list", VerticalScroll)
        for ch in list(flist.children):
            ch.remove()
        if not self._pending:
            flist.mount(Static("[dim]No pending file changes.[/dim]"))
        else:
            for item in self._pending:
                rp = item.get("resolvedPath") or item.get("path") or ""
                fname = Path(rp).name or rp
                is_new = item.get("existedBefore") is False
                outside = is_outside_workspace(rp, ws)
                op_mark = "+" if is_new else "•"
                out_tag = " [OUT]" if outside else ""
                max_name = 17 if outside else 22
                short_name = truncate_name(fname, max_name)
                tool_s = str(item.get("tool", "edit")).upper()[:10]
                line1 = f"{op_mark} {short_name}{out_tag}"
                line2 = f"  +{item.get('lines_added', 0)} -{item.get('lines_removed', 0)} {tool_s}"
                is_sel = self._selected_path in (item.get("path"), item.get("resolvedPath"))
                btn = Button(
                    Text(f"{line1}\n{line2}"),
                    classes="diff-file-row" + (" is-selected" if is_sel else ""),
                )
                btn.file_path = item.get("path")  # type: ignore[attr-defined]
                flist.mount(btn)

        # 2. Active file detail & hunks
        active = self._get_active()
        hscroll = self.query_one("#diff-hunks-scroll", VerticalScroll)
        for ch in list(hscroll.children):
            ch.remove()
        title_w = self.query_one("#diff-active-title", Static)

        if not active:
            title_w.update("[dim]No pending file selected[/dim]")
            hscroll.mount(
                Static(
                    "[dim]When AI creates or edits files (inside or outside workspace), they appear here.\n"
                    "Select a file (click or [ / ]), then Accept or Reject per-hunk (y/u) or per-file (a/r).[/dim]"
                )
            )
            return

        rp = active.get("resolvedPath") or active.get("path") or ""
        fname = Path(rp).name or rp
        outside = is_outside_workspace(rp, ws)
        op_lbl = "NEW" if active.get("existedBefore") is False else str(active.get("tool", "EDIT")).upper()
        out_badge = " [#e3a74f]\\[OUTSIDE][/]" if outside else ""
        title_w.update(
            f"[bold]{escape(truncate_name(fname, 24))}[/bold] [dim]{escape(op_lbl)}[/dim]{out_badge} "
            f"[#4cc38a]+{active.get('lines_added', 0)}[/] [#f17268]-{active.get('lines_removed', 0)}[/]"
        )

        hunks = active.get("hunks") or []
        if not hunks:
            hscroll.mount(Static(f"[dim]Path: {escape(rp)}\nNo line hunks remaining against baseline.[/dim]"))
            return

        if self._selected_hunk_idx >= len(hunks):
            self._selected_hunk_idx = max(0, len(hunks) - 1)

        hscroll.mount(Static(f"[dim]{escape(rp)}[/dim]\n"))
        for h_i, h in enumerate(hunks):
            card = Vertical(classes="hunk-card" + (" is-selected" if h_i == self._selected_hunk_idx else ""))
            head = Horizontal(classes="hunk-head")
            hlbl = Static(f"Hunk #{h_i + 1}  {escape(str(h.get('header', '')))}", classes="hunk-head-label")
            acc_btn = Button(Text("Accept [y]"), classes="btn-accept hk-acc-btn")
            acc_btn.hunk_idx = h_i  # type: ignore[attr-defined]
            rej_btn = Button(Text("Reject [u]"), classes="btn-reject hk-rej-btn")
            rej_btn.hunk_idx = h_i  # type: ignore[attr-defined]

            lines_out: List[str] = []
            for ln in h.get("lines", []):
                old_n = f"{ln['oldLine']:>4}" if ln.get("oldLine") is not None else "    "
                new_n = f"{ln['newLine']:>4}" if ln.get("newLine") is not None else "    "
                ltype = ln.get("type", "ctx")
                txt = escape(str(ln.get("text", "")))
                if ltype == "add":
                    lines_out.append(f"[dim]{old_n} {new_n}[/dim] [#4cc38a]+ {txt}[/]")
                elif ltype == "del":
                    lines_out.append(f"[dim]{old_n} {new_n}[/dim] [#f17268]- {txt}[/]")
                else:
                    lines_out.append(f"[dim]{old_n} {new_n}   {txt}[/dim]")

            hscroll.mount(card)
            card.mount(head)
            head.mount(hlbl)
            head.mount(acc_btn)
            head.mount(rej_btn)
            card.mount(Static("\n".join(lines_out), classes="hunk-lines"))

    def move_hunk(self, delta: int) -> None:
        active = self._get_active()
        if not active:
            return
        hunks = active.get("hunks") or []
        if not hunks:
            return
        self._selected_hunk_idx = max(0, min(len(hunks) - 1, self._selected_hunk_idx + delta))
        self._render_all()

    def accept_active_file(self) -> None:
        active = self._get_active()
        if not active:
            return
        res = file_review.review_file_change(active["path"], "accept", None, self._get_workspace())
        if res.get("ok"):
            self._set_notice(f"[#4cc38a]Accepted {escape(Path(active['path']).name)}.[/]")
        else:
            self._set_notice(f"[#f17268]{escape(str(res.get('error', 'Accept failed.')))}[/]")
        self.refresh_changes()

    def reject_active_file(self) -> None:
        active = self._get_active()
        if not active:
            return
        fname = Path(active["path"]).name

        def _on_confirm(ok: bool) -> None:
            if not ok:
                return
            res = file_review.review_file_change(active["path"], "reject", None, self._get_workspace())
            if res.get("ok"):
                if res.get("merged_preserved_manual_edits"):
                    self._set_notice(f"[#4cc38a]Reverted AI changes in {escape(fname)} while preserving manual edits.[/]")
                else:
                    self._set_notice(f"[#4cc38a]Reverted {escape(fname)} cleanly.[/]")
            else:
                self._set_notice(f"[#e3a74f]{escape(str(res.get('error', 'Revert failed.')))}[/]")
            self.refresh_changes()

        self.app.push_screen(
            ConfirmModal(
                "Reject & Revert File",
                f"Revert all pending AI changes in '{fname}'?",
                confirm_label="Reject & Revert",
            ),
            _on_confirm,
        )

    def accept_hunk(self, hunk_idx: Optional[int] = None) -> None:
        active = self._get_active()
        if not active:
            return
        hi = self._selected_hunk_idx if hunk_idx is None else hunk_idx
        res = file_review.review_file_change(active["path"], "accept", hi, self._get_workspace())
        if res.get("ok"):
            self._set_notice(f"[#4cc38a]Accepted hunk #{hi + 1} in {escape(Path(active['path']).name)}.[/]")
        else:
            self._set_notice(f"[#f17268]{escape(str(res.get('error', 'Accept hunk failed.')))}[/]")
        self.refresh_changes()

    def reject_hunk(self, hunk_idx: Optional[int] = None) -> None:
        active = self._get_active()
        if not active:
            return
        hi = self._selected_hunk_idx if hunk_idx is None else hunk_idx
        fname = Path(active["path"]).name

        def _on_confirm(ok: bool) -> None:
            if not ok:
                return
            res = file_review.review_file_change(active["path"], "reject", hi, self._get_workspace())
            if res.get("ok"):
                self._set_notice(f"[#4cc38a]Reverted hunk #{hi + 1} in {escape(fname)}.[/]")
            else:
                self._set_notice(f"[#f17268]{escape(str(res.get('error', 'Reject hunk failed.')))}[/]")
            self.refresh_changes()

        self.app.push_screen(
            ConfirmModal(
                "Reject & Revert Hunk",
                f"Revert hunk #{hi + 1} in '{fname}'?",
                confirm_label="Reject Hunk",
            ),
            _on_confirm,
        )

    def accept_all_files(self) -> None:
        if not self._pending:
            return
        res = file_review.review_all_file_changes("accept", self._get_workspace())
        self._set_notice(f"[#4cc38a]Accepted {res.get('processed', 0)} file(s).[/]")
        self.refresh_changes()

    def reject_all_files(self) -> None:
        if not self._pending:
            return
        cnt = len(self._pending)

        def _on_confirm(ok: bool) -> None:
            if not ok:
                return
            res = file_review.review_all_file_changes("reject", self._get_workspace())
            conflicts = res.get("conflicts") or []
            if conflicts:
                self._set_notice(
                    f"[#e3a74f]Reverted {res.get('processed', 0)} file(s); {len(conflicts)} conflict(s) preserved safely.[/]"
                )
            else:
                self._set_notice(f"[#4cc38a]Reverted all {res.get('processed', 0)} file(s) cleanly.[/]")
            self.refresh_changes()

        self.app.push_screen(
            ConfirmModal(
                "Reject & Revert All Files",
                f"Revert all pending AI changes across {cnt} file(s)?",
                confirm_label="Reject All",
            ),
            _on_confirm,
        )

    def reveal_active_file(self) -> None:
        active = self._get_active()
        if not active:
            return
        target = active.get("resolvedPath") or active.get("path") or ""
        if target:
            _reveal_in_os(target)
            self._set_notice(f"[#4cc38a]Revealed {escape(Path(target).name)}.[/]")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "btn-diff-refresh":
            self.refresh_changes()
        elif bid == "btn-diff-accept-all":
            self.accept_all_files()
        elif bid == "btn-diff-reject-all":
            self.reject_all_files()
        elif bid == "btn-diff-accept-file":
            self.accept_active_file()
        elif bid == "btn-diff-reject-file":
            self.reject_active_file()
        elif bid == "btn-diff-reveal":
            self.reveal_active_file()
        elif event.button.has_class("diff-file-row"):
            fp = getattr(event.button, "file_path", None)
            if fp:
                self.select_file(fp)
        elif event.button.has_class("hk-acc-btn"):
            hi = getattr(event.button, "hunk_idx", None)
            if hi is not None:
                self.accept_hunk(hi)
        elif event.button.has_class("hk-rej-btn"):
            hi = getattr(event.button, "hunk_idx", None)
            if hi is not None:
                self.reject_hunk(hi)
