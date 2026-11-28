"""Native Accessibility Pattern Implementations.
Invokes Windows UIAutomation COM patterns and Linux AT-SPI2 semantic interfaces.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("shitcode.tools.desktop.accessibility.actions")

UIA_INVOKE_PATTERN_ID = 10000
UIA_VALUE_PATTERN_ID = 10002
UIA_EXPAND_COLLAPSE_PATTERN_ID = 10005
UIA_SELECTION_ITEM_PATTERN_ID = 10010
UIA_TOGGLE_PATTERN_ID = 10015


def _atspi_do_action(elem: Any) -> bool:
    if not hasattr(elem, "queryAction"):
        return False
    try:
        act = elem.queryAction()
        if act and getattr(act, "nActions", 0) > 0:
            return bool(act.doAction(0))
    except Exception as e:
        logger.debug(f"AT-SPI doAction failed: {e}")
    return False


def perform_invoke(elem: Any) -> bool:
    """Trigger InvokePattern (Windows) or AT-SPI Action (Linux) on element."""
    if _atspi_do_action(elem):
        return True
    try:
        pat = elem.GetCurrentPattern(UIA_INVOKE_PATTERN_ID)
        if pat:
            import comtypes.gen.UIAutomationClient as uia_client
            pat.QueryInterface(uia_client.IUIAutomationInvokePattern).Invoke()
            return True
    except Exception as e:
        logger.debug(f"InvokePattern failed: {e}")
    return False


def perform_value(elem: Any, value: str) -> bool:
    """Set text value via ValuePattern (Windows) or EditableText (Linux)."""
    if hasattr(elem, "queryEditableText"):
        try:
            et = elem.queryEditableText()
            if et:
                et.setTextContents(value)
                return True
        except Exception as e:
            logger.debug(f"AT-SPI setTextContents failed: {e}")
    try:
        pat = elem.GetCurrentPattern(UIA_VALUE_PATTERN_ID)
        if pat:
            import comtypes.gen.UIAutomationClient as uia_client
            pat.QueryInterface(uia_client.IUIAutomationValuePattern).SetValue(value)
            return True
    except Exception as e:
        logger.debug(f"ValuePattern failed: {e}")
    return False


def perform_toggle(elem: Any) -> bool:
    """Toggle element state via TogglePattern (Windows) or AT-SPI Action (Linux)."""
    if _atspi_do_action(elem):
        return True
    try:
        pat = elem.GetCurrentPattern(UIA_TOGGLE_PATTERN_ID)
        if pat:
            import comtypes.gen.UIAutomationClient as uia_client
            pat.QueryInterface(uia_client.IUIAutomationTogglePattern).Toggle()
            return True
    except Exception as e:
        logger.debug(f"TogglePattern failed: {e}")
    return False


def perform_select(elem: Any) -> bool:
    """Select element via SelectionItemPattern (Windows) or AT-SPI Action (Linux)."""
    if _atspi_do_action(elem):
        return True
    try:
        pat = elem.GetCurrentPattern(UIA_SELECTION_ITEM_PATTERN_ID)
        if pat:
            import comtypes.gen.UIAutomationClient as uia_client
            pat.QueryInterface(uia_client.IUIAutomationSelectionItemPattern).Select()
            return True
    except Exception as e:
        logger.debug(f"SelectionItemPattern failed: {e}")
    return False


def perform_expand(elem: Any) -> bool:
    """Expand combobox, menu, or tree node via ExpandCollapsePattern (Windows) or AT-SPI."""
    if _atspi_do_action(elem):
        return True
    try:
        pat = elem.GetCurrentPattern(UIA_EXPAND_COLLAPSE_PATTERN_ID)
        if pat:
            import comtypes.gen.UIAutomationClient as uia_client
            pat.QueryInterface(uia_client.IUIAutomationExpandCollapsePattern).Expand()
            return True
    except Exception as e:
        logger.debug(f"ExpandCollapsePattern failed: {e}")
    return False


def perform_focus(elem: Any) -> bool:
    """Set keyboard focus to element (Windows UIA or Linux AT-SPI Component)."""
    if hasattr(elem, "queryComponent"):
        try:
            comp = elem.queryComponent()
            if comp:
                return bool(comp.grabFocus())
        except Exception as e:
            logger.debug(f"AT-SPI grabFocus failed: {e}")
    try:
        elem.SetFocus()
        return True
    except Exception as e:
        logger.debug(f"SetFocus failed: {e}")
    return False
