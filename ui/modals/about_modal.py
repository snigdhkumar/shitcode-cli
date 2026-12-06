"""App Info / About Modal (/about) matching ShitCode Desktop's App Info section."""

from __future__ import annotations

import platform
import webbrowser
from typing import Callable, Optional

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from core.updater import CLIENT_VERSION
from ui.views import get_system_badge

ABOUT_LINKS = [
    ("Website", "Visit shitcode.in for downloads, guides, and documentation.", "https://shitcode.in"),
    ("Changelog", "See what is new and improved in each release.", "https://shitcode.in/changelog/"),
    ("Privacy Policy", "How ShitCode handles your account and local data.", "https://shitcode.in/privacy/"),
    ("Terms of Service", "Usage terms and conditions for ShitCode.", "https://shitcode.in/terms/"),
    ("Cookie Policy", "Details on essential cookies used by ShitCode services.", "https://shitcode.in/cookies/"),
    ("Contact & Support", "Reach us at contact@shitcode.in for help or feedback.", "mailto:contact@shitcode.in"),
]


class AboutModal(ModalScreen[Optional[str]]):
    """App Info modal displaying version, publisher, runtime details, updates, and legal links."""

    BINDINGS = [
        ("escape", "close_modal", "Close"),
    ]

    def __init__(self, on_open_updates: Optional[Callable[[], None]] = None) -> None:
        super().__init__()
        self._on_open_updates = on_open_updates

    def compose(self) -> ComposeResult:
        sys_badge = get_system_badge()
        py_ver = platform.python_version()
        with Vertical(classes="modal-card wide tall"):
            yield Static("App Info", classes="modal-title")
            yield Static(
                f"[bold #e7e5e4]ShitCode CLI[/] · Version [bold]{escape(CLIENT_VERSION)}[/bold] · ShitCode MCP\n"
                f"[dim]{escape(sys_badge)} · Isolated Python {escape(py_ver)}[/dim]",
                classes="modal-subtitle",
            )
            yield Static("", id="about-status", classes="modal-subtitle")
            with VerticalScroll(classes="modal-body"):
                with Horizontal(classes="modal-list-row"):
                    yield Static(
                        "[bold]Updates[/bold]\n[dim]Check for updates or configure Auto-Update.[/dim]",
                        classes="modal-list-copy",
                    )
                    yield Button(Text("Check Updates"), id="btn-about-updates", classes="btn-neutral")
                for title, desc, url in ABOUT_LINKS:
                    with Horizontal(classes="modal-list-row"):
                        yield Static(
                            f"[bold]{escape(title)}[/bold]\n[dim]{escape(desc)}[/dim]",
                            classes="modal-list-copy",
                        )
                        btn = Button(Text("Open"), classes="btn-neutral about-link-btn")
                        btn.link_url = url  # type: ignore[attr-defined]
                        btn.link_title = title  # type: ignore[attr-defined]
                        yield btn
            with Horizontal(classes="modal-actions"):
                yield Button(Text("Done"), id="btn-about-done", classes="btn-primary")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "btn-about-done":
            self.dismiss(None)
        elif bid == "btn-about-updates":
            self.dismiss("open_updates")
            if self._on_open_updates:
                self._on_open_updates()
        elif event.button.has_class("about-link-btn"):
            url = getattr(event.button, "link_url", "")
            title = getattr(event.button, "link_title", "Link")
            if url:
                try:
                    webbrowser.open(url)
                    self.query_one("#about-status", Static).update(f"[#4cc38a]Opened {escape(title)} ({escape(url)}).[/]")
                except Exception as exc:
                    self.query_one("#about-status", Static).update(f"[#f17268]Could not open link: {escape(str(exc))}[/]")

    def action_close_modal(self) -> None:
        self.dismiss(None)
