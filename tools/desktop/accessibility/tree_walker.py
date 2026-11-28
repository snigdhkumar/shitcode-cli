"""Cross-Platform Accessibility Tree Walker Coordinator.
Dispatches to Windows UIA or Linux AT-SPI with session guarantees.
"""

from __future__ import annotations

import logging
import sys
from typing import Any, Dict, List, Optional

from tools.desktop.accessibility.atspi_walker import find_atspi_target, walk_atspi_tree
from tools.desktop.accessibility.ref_map import allocate_snapshot_id
from tools.desktop.accessibility.session import ensure_desktop_session, get_win_uia, run_in_sta
from tools.desktop.accessibility.uia_walker import walk_uia_tree
from tools.desktop.window.enumeration import find_window_hwnd

logger = logging.getLogger("shitcode.tools.desktop.accessibility.tree_walker")
_IS_WIN = sys.platform == "win32"
_IS_LINUX = sys.platform.startswith("linux")


def _capture_tree_snapshot_sync(
    app_name: Optional[str] = None,
    window_id: Optional[str | int] = None,
    interactive_only: bool = True,
    max_elements: int = 60,
    query: Optional[str] = None,
) -> Dict[str, Any]:
    """Synchronous core for capturing accessibility tree snapshot."""
    ensure_desktop_session()
    snap_id = allocate_snapshot_id()

    if _IS_WIN:
        try:
            import win32gui
            uia = get_win_uia()
            if not uia:
                return {"ok": False, "success": False, "error": "Windows UIAutomationCore interface is unavailable."}

            hwnd = find_window_hwnd(app_name=app_name, window_id=window_id)
            if not hwnd:
                return {
                    "ok": False,
                    "success": False,
                    "error": f"No active window found matching app_name='{app_name or ''}' or window_id='{window_id or ''}'."
                }

            window_title = win32gui.GetWindowText(hwnd).strip() or "Active Window"
            root_elem = uia.ElementFromHandle(hwnd)
            if not root_elem:
                return {"ok": False, "success": False, "error": f"Unable to attach UIAutomation to window '{window_title}' (HWND: {hwnd})."}

            walker = uia.ControlViewWalker
            elements = walk_uia_tree(
                walker=walker,
                root_elem=root_elem,
                hwnd=hwnd,
                interactive_only=interactive_only,
                max_elements=max_elements,
                uia=uia,
                query=query,
            )

            return {
                "ok": True,
                "success": True,
                "snapshot_id": snap_id,
                "window": window_title,
                "window_id": hwnd,
                "elements_count": len(elements),
                "elements": elements,
            }
        except Exception as e:
            return {"ok": False, "success": False, "error": f"Windows accessibility snapshot error: {e}"}

    elif _IS_LINUX:
        try:
            import pyatspi
            reg = pyatspi.Registry
            desktop = reg.getDesktop(0)
            target_root, target_title = find_atspi_target(desktop, app_name=app_name)
            elements = walk_atspi_tree(
                root_accessible=target_root,
                interactive_only=interactive_only,
                max_elements=max_elements,
                query=query,
            )
            return {
                "ok": True,
                "success": True,
                "snapshot_id": snap_id,
                "window": target_title,
                "elements_count": len(elements),
                "elements": elements,
            }
        except Exception as e:
            return {"ok": False, "success": False, "error": f"Linux AT-SPI error: {e}"}

    return {"ok": False, "success": False, "error": f"Accessibility engine not supported on {sys.platform}."}


async def capture_tree_snapshot(
    app_name: Optional[str] = None,
    window_id: Optional[str | int] = None,
    interactive_only: bool = True,
    max_elements: int = 60,
    query: Optional[str] = None,
) -> Dict[str, Any]:
    """Capture accessibility snapshot on the dedicated STA thread to preserve COM apartment affinity."""
    return await run_in_sta(
        _capture_tree_snapshot_sync,
        app_name=app_name,
        window_id=window_id,
        interactive_only=interactive_only,
        max_elements=max_elements,
        query=query,
    )

