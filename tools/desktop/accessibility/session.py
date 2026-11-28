r"""Desktop Session & Thread Attachment.
Connects the worker thread to the interactive desktop session (WinSta0\Default or X11/AT-SPI).
"""

from __future__ import annotations

import asyncio
import ctypes
import functools
import logging
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

logger = logging.getLogger("shitcode.tools.desktop.accessibility.session")
_IS_WIN = sys.platform == "win32"
_IS_LINUX = sys.platform.startswith("linux")

_LOCAL = threading.local()
# Single dedicated STA worker thread so Windows COM UIA pointers stay in the same apartment.
_STA_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="shitcode_uia_sta")


async def run_in_sta(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Execute a synchronous accessibility call on the dedicated STA worker thread."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_STA_EXECUTOR, functools.partial(fn, *args, **kwargs))


def ensure_desktop_session() -> bool:
    """Ensure the calling thread is attached to the interactive user desktop session."""
    if _IS_WIN:
        try:
            # Check if thread is already attached to interactive desktop
            h_current = ctypes.windll.user32.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId())
            if h_current:
                return True
            # Fallback for unattached worker/service threads
            h_desk = ctypes.windll.user32.OpenDesktopW("Default", 0, False, 0x01FF)
            if h_desk:
                ctypes.windll.user32.SetThreadDesktop(h_desk)
                return True
        except Exception as e:
            logger.debug(f"OpenDesktopW notice: {e}")
            return False
    elif _IS_LINUX:
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return True


def get_win_uia() -> Optional[Any]:
    """Lazily initialize Windows CUIAutomation COM client attached to interactive desktop."""
    if not _IS_WIN:
        return None

    client = getattr(_LOCAL, "uia_client", None)
    if client is not None:
        return client

    ensure_desktop_session()
    try:
        import comtypes
        try:
            comtypes.CoInitialize()
        except Exception:
            pass
        import comtypes.client
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen.UIAutomationClient import CUIAutomation, IUIAutomation
        client = comtypes.client.CreateObject(CUIAutomation, interface=IUIAutomation)
        _LOCAL.uia_client = client
        return client
    except Exception as e:
        logger.debug(f"Failed to initialize Windows UIAutomation: {e}")
        return None
