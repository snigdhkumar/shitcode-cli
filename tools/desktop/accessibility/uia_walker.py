"""Windows UIAutomation Tree Walker with CacheRequest Batching & Web Wrapper Pruning."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Set

from tools.desktop.accessibility.models import INTERACTIVE_ROLES, WIN_CONTROL_TYPE_NAMES, format_element_node
from tools.desktop.accessibility.ref_map import register_ref

logger = logging.getLogger("shitcode.tools.desktop.accessibility.uia_walker")

WRAPPER_CONTROL_TYPES: Set[int] = {50026, 50025, 50032}  # Group, Custom, Pane
_CACHE_PROPS = (30001, 30003, 30005, 30010, 30011, 30022, 30045, 30086)
_UIA_VALUE_PROP, _UIA_TOGGLE_PROP = 30045, 30086


def _build_cache_request(uia: Any) -> Optional[Any]:
    if not uia or not hasattr(uia, "CreateCacheRequest"):
        return None
    try:
        req = uia.CreateCacheRequest()
        for pid in _CACHE_PROPS:
            req.AddProperty(pid)
        return req
    except Exception:
        return None


def _prop(elem: Any, cached_attr: str, cur_attr: str, default: Any = None) -> Any:
    for attr in (cached_attr, cur_attr):
        try:
            val = getattr(elem, attr)
            if val is not None:
                return val
        except Exception:
            pass
    return default


def _get_cached_prop(elem: Any, prop_id: int) -> Any:
    for fn_name in ("GetCachedPropertyValue", "GetCurrentPropertyValue"):
        try:
            return getattr(elem, fn_name)(prop_id)
        except Exception:
            pass
    return None


def is_chromium_root(elem: Any) -> bool:
    try:
        return getattr(elem, "CurrentClassName", "") == "Chrome_WidgetWin_1"
    except Exception:
        return False


def is_web_wrapper(elem: Any) -> bool:
    try:
        if _prop(elem, "CachedControlType", "CurrentControlType", 0) not in WRAPPER_CONTROL_TYPES:
            return False
        return not (_prop(elem, "CachedName", "CurrentName", "") or "").strip() and not (_prop(elem, "CachedAutomationId", "CurrentAutomationId", "") or "").strip()
    except Exception:
        return False


def extract_node_facts(
    elem: Any, elem_idx: int, hwnd: int, interactive_only: bool = True, query_lower: str = ""
) -> Optional[Dict[str, Any]]:
    """Read cached element attributes and register into snapshot cache only if accepted."""
    try:
        role = WIN_CONTROL_TYPE_NAMES.get(_prop(elem, "CachedControlType", "CurrentControlType", 0), "custom")
        if (interactive_only and role not in INTERACTIVE_ROLES) or _prop(elem, "CachedIsOffscreen", "CurrentIsOffscreen", False):
            return None
        rect = _prop(elem, "CachedBoundingRectangle", "CurrentBoundingRectangle", None)
        if not rect:
            return None
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if w <= 0 or h <= 0:
            return None

        name = (_prop(elem, "CachedName", "CurrentName", "") or "").strip()
        raw_val = _get_cached_prop(elem, _UIA_VALUE_PROP) if role in ("edit", "combobox", "slider", "spinner") else None
        val_str = str(raw_val).strip() if isinstance(raw_val, str) else ""
        if query_lower and query_lower not in name.lower() and query_lower not in val_str.lower():
            return None

        enabled = bool(_prop(elem, "CachedIsEnabled", "CurrentIsEnabled", True))
        tstate = _get_cached_prop(elem, _UIA_TOGGLE_PROP) if role in ("checkbox", "radiobutton") else None
        checked = bool(tstate) if isinstance(tstate, int) and tstate in (0, 1) else None

        actions = ["focus"]
        if role in INTERACTIVE_ROLES:
            actions.append("click")
        if role in ("edit", "combobox"):
            actions.extend(["type", "clear"])
        if role in ("checkbox", "radiobutton"):
            actions.append("toggle")

        bounds = [rect.left, rect.top, w, h]
        ref = register_ref(elem_idx, elem, hwnd, role, name, bounds, actions)
        return format_element_node(ref, role, name, val_str, bounds, actions, enabled=enabled, checked=checked)
    except Exception:
        return None


def walk_uia_tree(
    walker: Any, root_elem: Any, hwnd: int, interactive_only: bool = True, max_elements: int = 60,
    max_depth: int = 8, max_raw_depth: int = 25, max_nodes_visited: int = 1500,
    uia: Optional[Any] = None, query: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Walk UIA tree using CacheRequest batching with wrapper pruning and hard budgets."""
    elements: List[Dict[str, Any]] = []
    elem_idx, nodes_visited = 1, 0
    query_lower = (query or "").strip().lower()
    cache_req = _build_cache_request(uia)
    is_chrom = is_chromium_root(root_elem)
    if is_chrom:
        time.sleep(0.04)

    def _traverse(node: Any, current_depth: int, raw_depth: int):
        nonlocal elem_idx, nodes_visited
        if len(elements) >= max_elements or current_depth > max_depth or raw_depth > max_raw_depth or nodes_visited >= max_nodes_visited:
            return
        try:
            child = walker.GetFirstChildElementBuildCache(node, cache_req) if cache_req else walker.GetFirstChildElement(node)
        except Exception:
            return
        while child is not None and len(elements) < max_elements and nodes_visited < max_nodes_visited:
            nodes_visited += 1
            next_depth = current_depth if (is_chrom and is_web_wrapper(child)) else current_depth + 1
            facts = extract_node_facts(child, elem_idx, hwnd, interactive_only=interactive_only, query_lower=query_lower)
            if facts:
                elements.append(facts)
                elem_idx += 1
            if next_depth <= max_depth and raw_depth + 1 <= max_raw_depth:
                _traverse(child, next_depth, raw_depth + 1)
            try:
                child = walker.GetNextSiblingElementBuildCache(child, cache_req) if cache_req else walker.GetNextSiblingElement(child)
            except Exception:
                break

    _traverse(root_elem, 0, 0)
    return elements
