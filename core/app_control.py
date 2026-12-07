"""Windows Smart App Control (WinError 4551) detection and user-friendly guidance."""

from __future__ import annotations

import os
from typing import Optional


def is_smart_app_control_error(exc: Optional[BaseException]) -> bool:
    """Return True if an exception was caused by Windows Smart App Control / WDAC (WinError 4551)."""
    if exc is None or os.name != "nt":
        return False
    cur: Optional[BaseException] = exc
    seen = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        winerr = getattr(cur, "winerror", None)
        if winerr == 4551:
            return True
        msg = str(cur).lower()
        if (
            "4551" in msg
            or "application control policy has blocked" in msg
            or "smart app control" in msg
        ):
            return True
        cur = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
    return False


def format_smart_app_control_help(binary_hint: str = "") -> str:
    """Return a concise, actionable message when Windows Smart App Control blocks a binary."""
    target = f" ({binary_hint})" if binary_hint else ""
    return (
        f"Windows Smart App Control blocked an unverified binary{target} [WinError 4551]. "
        "Core ShitCode features remain available, or you can review Windows Security -> "
        "App & browser control -> Smart App Control settings."
    )
