"""Interactive CLI Settings Modal (/settings) with full ShitCode Desktop runtime parity.

Manages:
- Context Method (Auto-Inject on AI switch ON/OFF) & Context Size Cap (Unlimited / 2k / 3.5k / 6k / 10k)
- Send Context on Next Tool Call toggle
- Execution Timeout (30s / 60s / 120s) & Default Shell
- Tool Security Policy & Ask on Read-Only Tools
- Auto-Update & Web Scraping Character Limit
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, Optional

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from core.config import load_config, save_config, set_auto_update, set_tool_policy
from core.session_state import (
    arm_context_injection,
    configure_session_options,
    is_context_injection_armed,
)

TIMEOUT_OPTIONS = [30, 60, 120]
CONTEXT_CAP_OPTIONS = [0, 2000, 3500, 6000, 10000]
POLICY_OPTIONS = ["auto", "workspace_only", "ask_everytime", "custom"]
SCRAPE_LIMIT_OPTIONS = [25000, 50000, 100000]
SHELL_OPTIONS = ["auto", "powershell", "cmd"] if os.name == "nt" else ["auto", "bash", "sh"]


class SettingsModal(ModalScreen[Optional[Dict[str, Any]]]):
    """Configure all runtime, context, execution time, and safety settings live."""

    BINDINGS = [
        ("escape", "close_modal", "Close"),
    ]

    def __init__(
        self,
        on_settings_changed: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_open_permissions: Optional[Callable[[], None]] = None,
        on_open_sessions: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__()
        self._on_settings_changed = on_settings_changed
        self._on_open_permissions = on_open_permissions
        self._on_open_sessions = on_open_sessions
        cfg = load_config()
        self._tool_policy: str = str(cfg.get("tool_policy") or "auto").lower()
        if self._tool_policy not in POLICY_OPTIONS:
            self._tool_policy = "auto"
        self._ask_on_readonly: bool = bool(cfg.get("ask_on_readonly", False))
        self._default_timeout: int = int(cfg.get("default_timeout", 120) or 120)
        if self._default_timeout not in TIMEOUT_OPTIONS:
            self._default_timeout = 120
        self._auto_bootstrap: bool = bool(cfg.get("auto_bootstrap", True))
        self._max_context_chars: int = int(cfg.get("max_context_chars", 0) or 0)
        self._auto_update: bool = bool(cfg.get("auto_update", True))
        self._telemetry_enabled: bool = cfg.get("telemetry_enabled", True) is not False
        term_cfg = cfg.get("terminal") if isinstance(cfg.get("terminal"), dict) else {}
        self._default_shell: str = str(term_cfg.get("default_shell") or "auto").lower()
        if self._default_shell not in SHELL_OPTIONS:
            self._default_shell = "auto"
        scrape_cfg = cfg.get("scraping") if isinstance(cfg.get("scraping"), dict) else {}
        self._scrape_limit: int = int(scrape_cfg.get("char_limit", 50000) or 50000)
        self._inject_next: bool = is_context_injection_armed()

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card wide"):
            yield Static("ShitCode CLI Settings", classes="modal-title")
            yield Static(
                "Changes are saved immediately to config.json and applied live.",
                classes="modal-subtitle",
            )
            with VerticalScroll(id="settings-scroll"):
                yield Static("[bold]CONTEXT & MEMORY[/bold]", classes="sb-title")
                yield Button(Text(""), id="btn-set-bootstrap", classes="sb-link-btn")
                yield Button(Text(""), id="btn-set-ctxcap", classes="sb-link-btn")
                yield Button(Text(""), id="btn-set-inject", classes="sb-link-btn")

                yield Static("[bold]EXECUTION & TERMINAL[/bold]", classes="sb-title")
                yield Button(Text(""), id="btn-set-timeout", classes="sb-link-btn")
                yield Button(Text(""), id="btn-set-shell", classes="sb-link-btn")
                yield Button(Text(""), id="btn-set-scrape", classes="sb-link-btn")

                yield Static("[bold]SAFETY & UPDATES[/bold]", classes="sb-title")
                yield Button(Text(""), id="btn-set-policy", classes="sb-link-btn")
                yield Button(Text(""), id="btn-set-readonly", classes="sb-link-btn")
                yield Button(Text(""), id="btn-set-autoupdate", classes="sb-link-btn")
                yield Button(Text(""), id="btn-set-telemetry", classes="sb-link-btn")

            yield Static("", id="settings-status-line", classes="modal-subtitle")

            with Horizontal(classes="modal-actions"):
                yield Button(Text("Sessions…"), id="btn-set-sessions", classes="btn-secondary")
                yield Button(Text("Tool Rules…"), id="btn-set-rules", classes="btn-secondary")
                yield Button(Text("Done"), id="btn-set-done", classes="btn-primary")

    def on_mount(self) -> None:
        self._refresh_labels()

    def _refresh_labels(self) -> None:
        if not self.is_mounted:
            return
        ctx_method = "Auto-Inject on AI Switch (ON)" if self._auto_bootstrap else "Manual Only (OFF)"
        ctx_cap = "Unlimited" if self._max_context_chars <= 0 else f"{self._max_context_chars:,} chars"
        self.query_one("#btn-set-bootstrap", Button).label = Text(f"Context Method:  {ctx_method}")
        self.query_one("#btn-set-ctxcap", Button).label = Text(f"Context Size Cap:  {ctx_cap}")
        self.query_one("#btn-set-inject", Button).label = Text(
            f"Send Context on Next Tool Call:  {'ARMED (ON)' if self._inject_next else 'OFF'}"
        )
        self.query_one("#btn-set-timeout", Button).label = Text(
            f"Execution Timeout:  {self._default_timeout}s"
        )
        self.query_one("#btn-set-shell", Button).label = Text(
            f"Default Shell:  {self._default_shell}"
        )
        self.query_one("#btn-set-scrape", Button).label = Text(
            f"Web Scrape Limit:  {self._scrape_limit:,} chars"
        )
        self.query_one("#btn-set-policy", Button).label = Text(
            f"Security Policy:  {self._tool_policy}"
        )
        self.query_one("#btn-set-readonly", Button).label = Text(
            f"Ask on Read-Only Tools:  {'ON' if self._ask_on_readonly else 'OFF'}"
        )
        self.query_one("#btn-set-autoupdate", Button).label = Text(
            f"Auto-Update on Launch:  {'ON' if self._auto_update else 'OFF'}"
        )
        self.query_one("#btn-set-telemetry", Button).label = Text(
            f"Anonymous Usage & Crash Telemetry:  {'ON' if self._telemetry_enabled else 'OFF'}"
        )

    def _persist_and_notify(self, status_msg: str) -> None:
        cfg = load_config()
        cfg["tool_policy"] = self._tool_policy
        cfg["ask_permission"] = self._tool_policy == "ask_everytime"
        cfg["ask_on_readonly"] = self._ask_on_readonly
        cfg["default_timeout"] = self._default_timeout
        cfg["auto_bootstrap"] = self._auto_bootstrap
        cfg["max_context_chars"] = self._max_context_chars
        cfg["auto_update"] = self._auto_update
        cfg["telemetry_enabled"] = self._telemetry_enabled
        term = cfg.get("terminal") if isinstance(cfg.get("terminal"), dict) else {}
        term["timeout"] = self._default_timeout
        term["default_shell"] = self._default_shell
        cfg["terminal"] = term
        scrape = cfg.get("scraping") if isinstance(cfg.get("scraping"), dict) else {}
        scrape["char_limit"] = self._scrape_limit
        cfg["scraping"] = scrape
        save_config(cfg)

        configure_session_options(
            max_context_chars=self._max_context_chars,
            auto_bootstrap=self._auto_bootstrap,
        )

        snapshot = {
            "tool_policy": self._tool_policy,
            "ask_on_readonly": self._ask_on_readonly,
            "default_timeout": self._default_timeout,
            "auto_bootstrap": self._auto_bootstrap,
            "max_context_chars": self._max_context_chars,
            "auto_update": self._auto_update,
            "default_shell": self._default_shell,
            "scrape_limit": self._scrape_limit,
            "inject_next": self._inject_next,
        }
        if self._on_settings_changed:
            self._on_settings_changed(snapshot)
        self._refresh_labels()
        self.query_one("#settings-status-line", Static).update(f"[#4cc38a]{escape(str(status_msg))}[/]")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "btn-set-done":
            self.dismiss(None)
            return
        if bid == "btn-set-sessions":
            self.dismiss(None)
            if self._on_open_sessions:
                self._on_open_sessions()
            return
        if bid == "btn-set-rules":
            self.dismiss(None)
            if self._on_open_permissions:
                self._on_open_permissions()
            return

        if bid == "btn-set-bootstrap":
            self._auto_bootstrap = not self._auto_bootstrap
            self._persist_and_notify(
                f"Context method set to {'Auto-Inject' if self._auto_bootstrap else 'Manual Only'}."
            )
        elif bid == "btn-set-ctxcap":
            idx = CONTEXT_CAP_OPTIONS.index(self._max_context_chars) if self._max_context_chars in CONTEXT_CAP_OPTIONS else 0
            self._max_context_chars = CONTEXT_CAP_OPTIONS[(idx + 1) % len(CONTEXT_CAP_OPTIONS)]
            lbl = "Unlimited" if self._max_context_chars == 0 else f"{self._max_context_chars:,} chars"
            self._persist_and_notify(f"Context cap set to {lbl}.")
        elif bid == "btn-set-inject":
            self._inject_next = arm_context_injection(not self._inject_next)
            self._persist_and_notify(
                f"Send Context on Next Tool Call {'ARMED' if self._inject_next else 'cleared'}."
            )
        elif bid == "btn-set-timeout":
            idx = TIMEOUT_OPTIONS.index(self._default_timeout) if self._default_timeout in TIMEOUT_OPTIONS else 2
            self._default_timeout = TIMEOUT_OPTIONS[(idx + 1) % len(TIMEOUT_OPTIONS)]
            self._persist_and_notify(f"Default execution timeout set to {self._default_timeout}s.")
        elif bid == "btn-set-shell":
            idx = SHELL_OPTIONS.index(self._default_shell) if self._default_shell in SHELL_OPTIONS else 0
            self._default_shell = SHELL_OPTIONS[(idx + 1) % len(SHELL_OPTIONS)]
            self._persist_and_notify(f"Default shell set to '{self._default_shell}'.")
        elif bid == "btn-set-scrape":
            idx = SCRAPE_LIMIT_OPTIONS.index(self._scrape_limit) if self._scrape_limit in SCRAPE_LIMIT_OPTIONS else 1
            self._scrape_limit = SCRAPE_LIMIT_OPTIONS[(idx + 1) % len(SCRAPE_LIMIT_OPTIONS)]
            self._persist_and_notify(f"Web scrape limit set to {self._scrape_limit:,} chars.")
        elif bid == "btn-set-policy":
            idx = POLICY_OPTIONS.index(self._tool_policy) if self._tool_policy in POLICY_OPTIONS else 0
            self._tool_policy = set_tool_policy(POLICY_OPTIONS[(idx + 1) % len(POLICY_OPTIONS)])
            self._persist_and_notify(f"Security policy switched to '{self._tool_policy}'.")
        elif bid == "btn-set-readonly":
            self._ask_on_readonly = not self._ask_on_readonly
            self._persist_and_notify(
                f"Ask on Read-Only Tools turned {'ON' if self._ask_on_readonly else 'OFF'}."
            )
        elif bid == "btn-set-autoupdate":
            self._auto_update = set_auto_update(not self._auto_update)
            self._persist_and_notify(
                f"Auto-Update turned {'ON' if self._auto_update else 'OFF'}."
            )
        elif bid == "btn-set-telemetry":
            self._telemetry_enabled = not self._telemetry_enabled
            self._persist_and_notify(
                f"Anonymous usage & crash telemetry turned {'ON' if self._telemetry_enabled else 'OFF'}."
            )

    def action_close_modal(self) -> None:
        self.dismiss(None)
