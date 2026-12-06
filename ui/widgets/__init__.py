"""Modular widgets for the ShitCode OpenCode-style Textual TUI."""

from ui.widgets.activity_feed import ActivityFeed
from ui.widgets.diff_panel import DiffPanel
from ui.widgets.sidebar import SessionSidebar
from ui.widgets.context_panel import ContextPanel
from ui.widgets.command_bar import CommandBar

__all__ = [
    "ActivityFeed",
    "DiffPanel",
    "SessionSidebar",
    "ContextPanel",
    "CommandBar",
]
