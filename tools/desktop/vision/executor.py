"""Vision & Coordinate Computer Action Executor.
Dispatches Anthropic-compatible coordinate actions and batch commands.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional

from tools.desktop.input import InputController
from tools.desktop.system.clipboard import copy_to_clipboard, read_from_clipboard
from tools.desktop.vision.parser import parse_action_params
from tools.desktop.vision.screen import ScreenManager
from tools.desktop.window.enumeration import find_window_hwnd
from tools.desktop.window.manager import focus_desktop_window, set_desktop_window_state

logger = logging.getLogger("shitcode.tools.desktop.vision.executor")


def _execute_sync_action(act: str, coord: Any, txt: str, kwargs: Dict[str, Any]) -> Any:
    """Run blocking desktop input, clipboard, screenshot, or window calls in a worker thread."""
    screen_mgr, ctrl = ScreenManager.get_instance(), InputController.get_instance()
    if coord:
        coord = screen_mgr.scale_to_screen(coord[0], coord[1])
    if act == "screenshot":
        return screen_mgr.capture_screenshot()
    if act == "mouse_move":
        if not coord:
            return {"success": False, "ok": False, "error": "mouse_move requires 'coordinate' [x, y]."}
        return {"success": True, "ok": True, "position": ctrl.mouse_move(coord[0], coord[1])}
    if act in ("left_click", "right_click", "middle_click"):
        return {"success": True, "ok": True, "position": ctrl.click(coord[0] if coord else None, coord[1] if coord else None, button=act.replace("_click", ""))}
    if act == "double_click":
        return {"success": True, "ok": True, "position": ctrl.double_click(coord[0] if coord else None, coord[1] if coord else None)}
    if act == "triple_click":
        return {"success": True, "ok": True, "position": ctrl.triple_click(coord[0] if coord else None, coord[1] if coord else None)}
    if act in ("mouse_down", "mouse_up"):
        fn = ctrl.mouse_down if act == "mouse_down" else ctrl.mouse_up
        return {"success": True, "ok": True, "position": fn(coord[0] if coord else None, coord[1] if coord else None, button=kwargs.get("button", "left"))}
    if act == "left_click_drag":
        if not coord:
            return {"success": False, "ok": False, "error": "left_click_drag requires 'coordinate' [x, y]."}
        fc = kwargs.get("from_coordinate") or kwargs.get("start_coordinate")
        if fc and len(fc) >= 2:
            fc = screen_mgr.scale_to_screen(fc[0], fc[1])
        return {"success": True, "ok": True, "position": ctrl.drag_to(coord[0], coord[1], from_x=fc[0] if fc else None, from_y=fc[1] if fc else None)}
    if act == "type":
        ctrl.type_text(txt)
        return {"success": True, "ok": True, "typed": txt}
    if act in ("key", "hotkey", "press_hotkey"):
        ctrl.hotkey(*[k.strip() for k in txt.split("+")]) if "+" in txt else ctrl.key_press(txt)
        return {"success": True, "ok": True, "key": txt}
    if act == "press_enter":
        ctrl.key_press("enter")
        return {"success": True, "ok": True}
    if act == "scroll":
        raw_s = kwargs.get("scroll") or kwargs.get("clicks") or kwargs.get("amount") or kwargs.get("delta_y") or kwargs.get("delta")
        s_val = txt if txt else raw_s
        if isinstance(s_val, str) and s_val.strip().lower() in ("up", "down"):
            clicks = 3 if s_val.strip().lower() == "up" else -3
        elif s_val is not None:
            try:
                clicks = int(float(s_val))
            except (ValueError, TypeError):
                clicks = -3
        else:
            clicks = -3
        ctrl.scroll(clicks)
        return {"success": True, "ok": True, "scroll": clicks}
    if act == "cursor_position":
        return {"success": True, "ok": True, "position": ctrl.get_cursor_position()}
    if act == "clipboard_write":
        clip_txt = txt if txt else str(kwargs.get("content") or "")
        return copy_to_clipboard(clip_txt)
    if act == "clipboard_read":
        return read_from_clipboard()
    if act == "clipboard_paste":
        if txt:
            copy_to_clipboard(txt)
            time.sleep(0.04)
        ctrl.hotkey("ctrl", "v")
        return {"success": True, "ok": True, "pasted": txt}
    if act == "window_focus":
        wid = kwargs.get("window_id")
        title_arg = kwargs.get("title") or (None if wid is not None else txt)
        res = focus_desktop_window(title=title_arg, window_id=wid)
        return {
            "success": res.get("ok", False),
            "ok": res.get("ok", False),
            "focused": res.get("title") or title_arg or str(wid or ""),
            **({"window_id": res["window_id"]} if "window_id" in res else {}),
            **({"error": res["error"]} if "error" in res else {}),
        }
    if act == "window_state":
        wid = kwargs.get("window_id")
        res = set_desktop_window_state(action=txt or "restore", title=kwargs.get("title") or None, window_id=wid)
        return {
            "success": res.get("ok", False),
            "ok": res.get("ok", False),
            "window_state": txt,
            **({"error": res["error"]} if "error" in res else {}),
        }
    return {"success": False, "ok": False, "error": f"Unhandled action '{act}'."}


async def execute_atomic_action(
    action: str,
    coordinate: Optional[List[int | float]] = None,
    text: Optional[str] = None,
    **kwargs: Any,
) -> Any:
    """Execute single Anthropic Computer Use action without blocking the event loop."""
    params = parse_action_params(action, coordinate, text, **kwargs)
    act, coord, txt = params["action"], params["coordinate"], params["text"]
    if act == "wait":
        ms = float(txt) if txt else float(kwargs.get("ms") or kwargs.get("duration") or 500.0)
        await asyncio.sleep(ms / 1000.0)
        return {"success": True, "ok": True, "waited_ms": ms}
    if act == "wait_for_window":
        deadline = time.monotonic() + float(kwargs.get("ms") or kwargs.get("timeout") or 5000) / 1000.0
        while time.monotonic() < deadline:
            hwnd = await asyncio.to_thread(find_window_hwnd, app_name=txt)
            if hwnd:
                return {"success": True, "ok": True, "window_id": hwnd, "title": txt}
            await asyncio.sleep(0.15)
        return {"success": False, "ok": False, "error": f"Timed out waiting for window '{txt}'."}
    return await asyncio.to_thread(_execute_sync_action, act, coord, txt, kwargs)


async def execute_batch_actions(actions: List[Dict[str, Any]], take_screenshot: bool = True) -> Dict[str, Any]:
    """Execute compound sequence of atomic computer actions."""
    results = []
    for item in actions:
        res = await execute_atomic_action(
            action=item.get("action", ""),
            coordinate=item.get("coordinate"),
            text=item.get("text"),
            **{k: v for k, v in item.items() if k not in ("action", "coordinate", "text")}
        )
        results.append(res)
        await asyncio.sleep(0.05)

    failed = [
        f"Step {i + 1}: {r.get('error', 'failed')}"
        for i, r in enumerate(results)
        if isinstance(r, dict) and not r.get("success", True)
    ]
    all_ok = len(failed) == 0
    out: Dict[str, Any] = {
        "success": all_ok,
        "ok": all_ok,
        "completed_steps": len(results),
        "actions_executed": len(results),
        "step_reports": results,
    }
    if failed:
        out["errors"] = failed
    if not take_screenshot:
        return out

    shot = await asyncio.to_thread(ScreenManager.get_instance().capture_screenshot)
    if isinstance(shot, dict) and "content" in shot:
        blocks = [dict(b) if isinstance(b, dict) else b for b in shot["content"]]
        summary = f"Executed {len(results)} actions ({len(results) - len(failed)} succeeded, {len(failed)} failed)."
        if failed:
            summary += " Errors: " + "; ".join(failed)
        if blocks and isinstance(blocks[0], dict) and blocks[0].get("type") == "text":
            blocks[0]["text"] = f"{summary} {blocks[0].get('text', '')}".strip()
        else:
            blocks.insert(0, {"type": "text", "text": summary})
        out["content"] = blocks
        if "display" in shot:
            out["display"] = shot["display"]
    return out
