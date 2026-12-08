"""Desktop & OS Computer Automation Tools for ShitCode.
Unified suite providing accessibility, vision, window management, input, and system controls.
Subpackages are imported with independent guards so one missing OS dependency never blocks others.
"""

from __future__ import annotations

import logging

logger = logging.getLogger("shitcode.tools.desktop")

__all__ = []

try:
    from tools.desktop.accessibility import desktop_interact, desktop_snapshot
    __all__.extend(["desktop_snapshot", "desktop_interact"])
except Exception as _e:
    logger.debug(f"desktop.accessibility unavailable: {_e}")

try:
    from tools.desktop.input import InputController, has_gui_display
    __all__.extend(["InputController", "has_gui_display"])
except Exception as _e:
    logger.debug(f"desktop.input unavailable: {_e}")

try:
    from tools.desktop.system.clipboard import (
        clipboard_read,
        clipboard_write,
        copy_to_clipboard,
        read_from_clipboard,
    )
    __all__.extend(["clipboard_read", "clipboard_write", "copy_to_clipboard", "read_from_clipboard"])
except Exception as _e:
    logger.debug(f"desktop.system.clipboard unavailable: {_e}")

try:
    from tools.desktop.system.telemetry import get_system_metrics, system_info
    __all__.extend(["system_info", "get_system_metrics"])
except Exception as _e:
    logger.debug(f"desktop.system.telemetry unavailable: {_e}")

try:
    from tools.desktop.vision import ScreenManager, computer, computer_actions, desktop_inspect
    __all__.extend(["ScreenManager", "computer", "computer_actions", "desktop_inspect"])
except Exception as _e:
    logger.debug(f"desktop.vision unavailable: {_e}")

try:
    from tools.desktop.window import (
        focus_desktop_window,
        list_desktop_windows,
        set_desktop_window_state,
        window_focus,
        window_state,
        windows_list,
    )
    __all__.extend([
        "windows_list",
        "window_focus",
        "window_state",
        "list_desktop_windows",
        "focus_desktop_window",
        "set_desktop_window_state",
    ])
except Exception as _e:
    logger.debug(f"desktop.window unavailable: {_e}")
