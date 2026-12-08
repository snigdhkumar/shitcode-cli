"""Native OS Accessibility Engine for ShitCode.
Provides token-efficient UI element discovery (snapshots) and headless element actions.
"""

from typing import Any, Dict, Optional

from core.reporter import with_error_reporting
from tools.desktop.accessibility.dispatch import dispatch_element_action
from tools.desktop.accessibility.ref_map import resolve_ref
from tools.desktop.accessibility.session import run_in_sta
from tools.desktop.accessibility.tree_walker import capture_tree_snapshot


@with_error_reporting("desktop_snapshot")
async def desktop_snapshot(
    app_name: Optional[str] = None,
    window_id: Optional[str | int] = None,
    interactive_only: bool = True,
    max_elements: int = 60,
    query: Optional[str] = None,
) -> Dict[str, Any]:
    """Inspect the native OS accessibility tree of a window.
    Returns compact controls with qualified refs (@snap:e1) for headless interaction.
    """
    return await capture_tree_snapshot(
        app_name=app_name,
        window_id=window_id,
        interactive_only=interactive_only,
        max_elements=max_elements,
        query=query,
    )


def _verify_app_name(entry: Dict[str, Any], app_name: Optional[str]) -> Optional[Dict[str, Any]]:
    if not app_name:
        return None
    hwnd = entry.get("hwnd", 0)
    if not hwnd:
        return None
    try:
        import sys
        if sys.platform == "win32":
            import win32gui
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if title and app_name.strip().lower() not in title.lower():
                return {
                    "ok": False,
                    "success": False,
                    "error_code": "WINDOW_MISMATCH",
                    "error": f"Ref '{entry.get('ref')}' belongs to window '{title}', not '{app_name}'. Re-run desktop_snapshot.",
                }
    except Exception:
        pass
    return None


@with_error_reporting("desktop_interact")
async def desktop_interact(
    ref: str,
    action: str = "click",
    value: str = "",
    text: Optional[str] = None,
    app_name: Optional[str] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    """Execute a semantic or coordinate fallback action on an element by its ref asynchronously."""
    entry, err = resolve_ref(ref)
    if err:
        return err

    mismatch = _verify_app_name(entry, app_name)
    if mismatch:
        return mismatch

    resolved_value = value if value else (text if text is not None else kwargs.get("text", ""))
    return await run_in_sta(
        dispatch_element_action,
        entry=entry,
        action=action,
        value=resolved_value,
    )


__all__ = [
    "desktop_snapshot",
    "desktop_interact",
    "capture_tree_snapshot",
    "dispatch_element_action",
    "resolve_ref",
]

