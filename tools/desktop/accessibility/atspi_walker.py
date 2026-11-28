"""Linux AT-SPI2 D-Bus Tree Walker.
Walks accessible desktop hierarchy via pyatspi with app scoping, state extraction, and budgets.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from tools.desktop.accessibility.models import (
    INTERACTIVE_ROLES,
    LINUX_ROLE_NAMES,
    format_element_node,
)
from tools.desktop.accessibility.ref_map import register_ref

logger = logging.getLogger("shitcode.tools.desktop.accessibility.atspi_walker")


def find_atspi_target(desktop: Any, app_name: Optional[str] = None) -> tuple[Any, str]:
    """Locate a matching application or active window under the Linux AT-SPI desktop root."""
    if not app_name:
        return desktop, "Linux Desktop"
    q = app_name.strip().lower()
    try:
        for i in range(desktop.childCount):
            app = desktop.getChildAtIndex(i)
            if not app:
                continue
            aname = (app.name or "").strip()
            if q in aname.lower():
                return app, aname
            for j in range(getattr(app, "childCount", 0)):
                win = app.getChildAtIndex(j)
                wname = (getattr(win, "name", "") or "").strip()
                if win and q in wname.lower():
                    return win, wname
    except Exception:
        pass
    return desktop, "Linux Desktop"


def _read_atspi_value(child: Any, role: str) -> str:
    if role not in ("edit", "combobox", "slider", "spinner"):
        return ""
    try:
        txt = child.queryText()
        if txt and txt.characterCount > 0:
            return txt.getText(0, min(txt.characterCount, 120)).strip()
    except Exception:
        pass
    return ""


def walk_atspi_tree(
    root_accessible: Any,
    interactive_only: bool = True,
    max_elements: int = 60,
    max_depth: int = 8,
    max_nodes_visited: int = 1500,
    query: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Recursively walk AT-SPI accessibility tree on Linux with hard budgets and state flags."""
    elements: List[Dict[str, Any]] = []
    elem_idx, nodes_visited = 1, 0
    query_lower = (query or "").strip().lower()

    def _traverse(node: Any, depth: int):
        nonlocal elem_idx, nodes_visited
        if len(elements) >= max_elements or depth > max_depth or nodes_visited >= max_nodes_visited:
            return
        try:
            child_count = node.childCount
        except Exception:
            return

        for i in range(child_count):
            if len(elements) >= max_elements or nodes_visited >= max_nodes_visited:
                break
            try:
                child = node.getChildAtIndex(i)
                if not child:
                    continue
                nodes_visited += 1

                role_raw = child.getRoleName()
                role = LINUX_ROLE_NAMES.get(role_raw, role_raw.lower())
                name = (child.name or "").strip()
                is_interactive = role in INTERACTIVE_ROLES

                if not interactive_only or is_interactive:
                    val_str = _read_atspi_value(child, role)
                    if not query_lower or query_lower in name.lower() or query_lower in val_str.lower():
                        bounds = [0, 0, 0, 0]
                        try:
                            bbox = child.queryComponent().getExtents(0)
                            bounds = [bbox.x, bbox.y, bbox.width, bbox.height]
                        except Exception:
                            pass

                        enabled, checked = True, None
                        try:
                            st = child.getState()
                            states = {str(s).lower() for s in st.getStates()}
                            if "sensitive" not in states and "enabled" not in states and states:
                                enabled = False
                            if role in ("checkbox", "radiobutton"):
                                checked = "checked" in states
                        except Exception:
                            pass

                        actions = ["focus"]
                        if is_interactive:
                            actions.append("click")
                        if role in ("edit", "combobox"):
                            actions.extend(["type", "clear"])
                        if role in ("checkbox", "radiobutton"):
                            actions.append("toggle")

                        ref = register_ref(elem_idx, child, 0, role, name, bounds, actions)
                        elements.append(format_element_node(ref, role, name, val_str, bounds, actions, enabled=enabled, checked=checked))
                        elem_idx += 1

                _traverse(child, depth + 1)
            except Exception:
                continue

    _traverse(root_accessible, 0)
    return elements
