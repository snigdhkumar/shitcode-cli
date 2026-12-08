"""Live Tool Activity Feed widget with incremental DOM updates, Ctrl+O expand, and Stop controls."""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Static


def _compact_args(arguments: Dict[str, Any]) -> str:
    if not arguments:
        return ""
    for key in ("path", "command", "url", "pattern", "query", "action"):
        if key in arguments and arguments[key]:
            val = str(arguments[key]).replace("\r\n", " ").replace("\n", " ").strip()
            if len(val) > 64:
                val = val[:61] + "…"
            return f"{key}={val}"
    if "code" in arguments:
        first = str(arguments["code"]).splitlines()[0] if str(arguments["code"]).splitlines() else "python"
        if len(first) > 64:
            first = first[:61] + "…"
        return f"code={first}"
    try:
        s = json.dumps(arguments, ensure_ascii=False)
        return s[:64] + ("…" if len(s) > 64 else "")
    except Exception:
        return ""


class ActivityFeed(Vertical):
    """Scrollable live stream of AI tool calls and system status logs with incremental updates."""

    def __init__(self, on_stop_tool: Optional[Callable[[str], None]] = None, **kwargs: Any) -> None:
        super().__init__(id="activity-panel", **kwargs)
        self._on_stop_tool = on_stop_tool
        self._items: List[Dict[str, Any]] = []
        self._card_refs: Dict[str, Dict[str, Any]] = {}
        self._empty_widget: Optional[Static] = None
        self._expanded: bool = False

    def compose(self) -> ComposeResult:
        with Horizontal(id="activity-toolbar"):
            yield Static("Activity: 0 calls", id="activity-count")
            yield Button(Text("Expand [^O]"), id="btn-act-expand", classes="header-mini-btn")
            yield Button(Text("Clear"), id="btn-act-clear", classes="header-mini-btn")
        yield VerticalScroll(id="activity-scroll")

    def on_mount(self) -> None:
        self._rebuild_all()

    def _is_near_bottom(self, scroll: VerticalScroll) -> bool:
        try:
            return (scroll.max_scroll_y - scroll.scroll_y) <= 3
        except Exception:
            return True

    def _update_counter(self) -> None:
        if not self.is_mounted:
            return
        tool_cnt = sum(1 for it in self._items if it.get("kind") == "tool")
        running_cnt = sum(1 for it in self._items if it.get("kind") == "tool" and it.get("status") == "running")
        cnt_txt = f"Activity: {tool_cnt} call(s)" + (f" · {running_cnt} running" if running_cnt else "")
        self.query_one("#activity-count", Static).update(cnt_txt)

    def _clear_empty_placeholder(self) -> None:
        if self._empty_widget is not None:
            try:
                self._empty_widget.remove()
            except Exception:
                pass
            self._empty_widget = None

    def _format_tool_head(self, item: Dict[str, Any]) -> tuple[str, str]:
        st = item.get("status", "running")
        if st == "running":
            badge = "[#e3a74f]● RUN[/]"
            cls = "status-running"
        elif st == "completed":
            ms = item.get("elapsed_ms")
            ms_s = f" {ms}ms" if ms is not None else ""
            badge = f"[#4cc38a]✓{ms_s}[/]"
            cls = "status-completed"
        elif st == "cancelled":
            badge = "[#e3a74f]■ STOP[/]"
            cls = "status-error"
        elif st == "declined":
            badge = "[#f17268]✕ DENY[/]"
            cls = "status-declined"
        else:
            badge = f"[#f17268]✕ {escape(str(st).upper())}[/]"
            cls = "status-error"

        tname = escape(str(item.get("tool", "tool")))
        tstr = escape(str(item.get("time", "")))
        summary = escape(_compact_args(item.get("arguments") or {}))
        return f"{badge}  [bold #e7e5e4]{tname}[/]  [dim]{summary}[/]  [dim]{tstr}[/]", cls

    def _format_tool_body(self, item: Dict[str, Any]) -> str:
        body_lines: List[str] = []
        if item.get("error"):
            body_lines.append(f"[#f17268]Error: {escape(str(item['error']))}[/]")
        if item.get("image_path"):
            body_lines.append(f"[#d97757]Screenshot:[/] {escape(str(item['image_path']))} [dim](/screenshots)[/dim]")
        if self._expanded:
            try:
                raw_args = json.dumps(item.get("arguments") or {}, indent=2, ensure_ascii=False)
                if len(raw_args) > 1200:
                    raw_args = raw_args[:1200] + "\n… (truncated)"
                body_lines.append(f"[dim]Args:\n{escape(raw_args)}[/dim]")
            except Exception:
                pass
            prev = str(item.get("output_preview") or "").strip()
            if prev:
                if len(prev) > 800:
                    prev = prev[:800] + "\n… (truncated)"
                body_lines.append(f"[dim]Output:\n{escape(prev)}[/dim]")
        return "\n".join(body_lines)

    def _mount_item(self, scroll: VerticalScroll, item: Dict[str, Any]) -> None:
        self._clear_empty_placeholder()
        if item.get("kind") == "log":
            lvl = item.get("level", "info")
            col = "#e3a74f" if lvl == "warn" else ("#f17268" if lvl == "error" else "#8b8782")
            scroll.mount(
                Static(
                    f"[dim][{escape(item.get('time', ''))}][/dim] [{col}]{escape(str(item.get('message', '')))}[/]",
                    classes="log-line",
                )
            )
            return

        head_txt, st_cls = self._format_tool_head(item)
        body_txt = self._format_tool_body(item)
        card = Vertical(classes=f"tool-card {st_cls}")
        head = Horizontal(classes="tool-card-head")
        title = Static(head_txt, classes="tool-card-title")
        body = Static(body_txt, classes="tool-card-body")
        body.display = bool(body_txt)

        stop_btn: Optional[Button] = None
        if item.get("status") == "running":
            stop_btn = Button(Text("Stop"), classes="tool-stop-btn")
            stop_btn.call_id = item.get("call_id", "")  # type: ignore[attr-defined]

        scroll.mount(card)
        card.mount(head)
        head.mount(title)
        if stop_btn is not None:
            head.mount(stop_btn)
        card.mount(body)

        cid = str(item.get("call_id") or "")
        if cid:
            self._card_refs[cid] = {
                "card": card,
                "title": title,
                "body": body,
                "stop_btn": stop_btn,
            }

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        if not self.is_mounted:
            return
        try:
            btn = self.query_one("#btn-act-expand", Button)
            btn.label = Text("Compact [^O]" if self._expanded else "Expand [^O]")
        except Exception:
            pass
        # Update existing mounted tool cards in-place to avoid sync remove_children/mount DOM races
        for item in self._items:
            if item.get("kind") != "tool":
                continue
            cid = str(item.get("call_id") or "")
            ref = self._card_refs.get(cid)
            if not ref:
                continue
            try:
                body_txt = self._format_tool_body(item)
                ref["body"].update(body_txt)
                ref["body"].display = bool(body_txt)
            except Exception:
                pass

    def toggle_expanded(self) -> bool:
        self.set_expanded(not self._expanded)
        return self._expanded

    def clear_items(self) -> None:
        self._items = [it for it in self._items if it.get("kind") == "tool" and it.get("status") == "running"]
        self._rebuild_all()

    def add_log(self, message: str, level: str = "info") -> None:
        item = {
            "kind": "log",
            "time": time.strftime("%H:%M:%S"),
            "level": level,
            "message": message,
        }
        self._items.append(item)
        if len(self._items) > 120:
            self._items = self._items[-120:]
        if not self.is_mounted:
            return
        scroll = self.query_one("#activity-scroll", VerticalScroll)
        should_scroll = self._is_near_bottom(scroll)
        self._mount_item(scroll, item)
        self._prune_dom(scroll)
        self._update_counter()
        if should_scroll:
            scroll.scroll_end(animate=False)

    def _prune_dom(self, scroll: VerticalScroll) -> None:
        children = list(scroll.children)
        excess = len(children) - 120
        if excess > 0:
            for old_child in children[:excess]:
                cid = getattr(old_child, "call_id", None)
                if cid and cid in self._card_refs:
                    self._card_refs.pop(cid, None)
                old_child.remove()

    def record_tool_start(self, call_id: str, tool: str, arguments: Dict[str, Any], time_str: str) -> None:
        item = {
            "kind": "tool",
            "call_id": str(call_id),
            "tool": tool,
            "arguments": arguments or {},
            "time": time_str or "",
            "status": "running",
            "elapsed_ms": None,
            "output_preview": "",
            "error": None,
            "image_path": None,
        }
        self._items.append(item)
        if len(self._items) > 120:
            self._items = self._items[-120:]
        if not self.is_mounted:
            return
        scroll = self.query_one("#activity-scroll", VerticalScroll)
        should_scroll = self._is_near_bottom(scroll)
        self._mount_item(scroll, item)
        self._prune_dom(scroll)
        self._update_counter()
        if should_scroll:
            scroll.scroll_end(animate=False)

    def record_tool_end(
        self,
        call_id: str,
        status: str = "completed",
        elapsed_ms: Optional[int] = None,
        output_preview: str = "",
        error: Optional[str] = None,
        image_path: Optional[str] = None,
    ) -> None:
        cid = str(call_id)
        matched: Optional[Dict[str, Any]] = None
        for item in reversed(self._items):
            if item.get("kind") == "tool" and item.get("call_id") == cid:
                item["status"] = status
                item["elapsed_ms"] = elapsed_ms
                item["output_preview"] = output_preview or ""
                item["error"] = error
                item["image_path"] = image_path
                matched = item
                break

        if not self.is_mounted:
            return

        ref = self._card_refs.get(cid)
        if matched and ref:
            head_txt, st_cls = self._format_tool_head(matched)
            body_txt = self._format_tool_body(matched)
            card: Vertical = ref["card"]
            card.remove_class("status-running", "status-completed", "status-error", "status-declined")
            card.add_class(st_cls)
            ref["title"].update(head_txt)
            ref["body"].update(body_txt)
            ref["body"].display = bool(body_txt)
            stop_btn = ref.get("stop_btn")
            if stop_btn is not None:
                try:
                    stop_btn.remove()
                except Exception:
                    pass
                ref["stop_btn"] = None
        self._update_counter()

    def _rebuild_all(self) -> None:
        if not self.is_mounted:
            return
        scroll = self.query_one("#activity-scroll", VerticalScroll)
        scroll.remove_children()
        self._card_refs.clear()
        self._empty_widget = None
        self._update_counter()

        if not self._items:
            self._empty_widget = Static(
                "[dim]Waiting for AI tool calls…\n"
                "Type [bold]/[/bold] for commands (PgDn for all) · click any control above to configure.[/dim]",
                classes="activity-empty",
            )
            scroll.mount(self._empty_widget)
            return

        for item in self._items:
            self._mount_item(scroll, item)
        scroll.scroll_end(animate=False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "btn-act-expand":
            self.toggle_expanded()
        elif bid == "btn-act-clear":
            self.clear_items()
        elif event.button.has_class("tool-stop-btn"):
            cid = getattr(event.button, "call_id", "")
            if cid and self._on_stop_tool:
                self._on_stop_tool(cid)
