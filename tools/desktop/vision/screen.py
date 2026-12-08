"""High-Speed Screen Capture and Geometry Engine.
Uses mss for sub-10ms framebuffer capture with PIL downsampling and base64 export.
"""

from __future__ import annotations

import base64
import io
import logging
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.app_control import format_smart_app_control_help, is_smart_app_control_error
from tools.desktop.accessibility.session import ensure_desktop_session

logger = logging.getLogger("shitcode.tools.desktop.vision.screen")

_ROOT_DIR = Path(__file__).resolve().parent.parent.parent.parent
_DATA_DIR_ENV = os.environ.get("SHITCODE_DATA_DIR", "").strip()
_DATA_ROOT = Path(_DATA_DIR_ENV).resolve() if _DATA_DIR_ENV else _ROOT_DIR
SCREENSHOTS_DIR = Path(os.environ.get("SHITCODE_SCREENSHOTS_DIR", "").strip() or (_DATA_ROOT / "screenshots"))


class ScreenManager:
    """Manages high-speed display capture and multi-monitor bounds."""

    _instance: Optional[ScreenManager] = None

    def __init__(self):
        self._last_display: Optional[Dict[str, int]] = None

    def scale_to_screen(self, x: int | float, y: int | float) -> Tuple[int, int]:
        """Map coordinates from the last downsampled screenshot space back to native screen pixels."""
        d = self._last_display
        if not d or d["scaled_w"] <= 0 or d["scaled_h"] <= 0:
            return int(x), int(y)
        if d["orig_w"] == d["scaled_w"] and d["orig_h"] == d["scaled_h"]:
            return int(x) + d["left"], int(y) + d["top"]
        if 0 <= x <= d["scaled_w"] and 0 <= y <= d["scaled_h"]:
            sx = int(round(x * (d["orig_w"] / d["scaled_w"]))) + d["left"]
            sy = int(round(y * (d["orig_h"] / d["scaled_h"]))) + d["top"]
            return sx, sy
        return int(x), int(y)

    @classmethod
    def get_instance(cls) -> ScreenManager:
        if cls._instance is None:
            cls._instance = ScreenManager()
        return cls._instance

    def _check_display(self) -> None:
        if sys.platform != "win32" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            raise RuntimeError("Screen capture requires an active graphical display (DISPLAY is not set).")

    def get_monitors(self) -> List[Dict[str, Any]]:
        try:
            self._check_display()
            with mss.mss() as sct:
                return list(sct.monitors)
        except Exception:
            return [{"left": 0, "top": 0, "width": 1920, "height": 1080}]

    def get_primary_monitor(self) -> Dict[str, int]:
        monitors = self.get_monitors()
        return monitors[1] if len(monitors) > 1 else monitors[0]

    def capture_screenshot(
        self,
        monitor_idx: Optional[int] = None,
        max_dimension: int = 1280,
        quality: int = 75,
    ) -> Dict[str, Any]:
        """Capture screen frame, downsample for AI vision context, and return standard MCP blocks."""
        ensure_desktop_session()
        monitors = self.get_monitors()
        target_mon = monitors[monitor_idx] if (monitor_idx is not None and monitor_idx < len(monitors)) else self.get_primary_monitor()

        pil_img = None
        try:
            self._check_display()
            import mss
            from PIL import Image
            with mss.mss() as sct:
                sct_img = sct.grab(target_mon)
                pil_img = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")
        except Exception as e:
            if is_smart_app_control_error(e):
                return {"success": False, "ok": False, "error": format_smart_app_control_help("mss / Pillow")}
            logger.debug(f"mss grab fallback: {e}")
            try:
                from PIL import ImageGrab
                bbox = (target_mon["left"], target_mon["top"], target_mon["left"] + target_mon["width"], target_mon["top"] + target_mon["height"])
                with ImageGrab.grab(bbox=bbox, all_screens=True) as raw_grab:
                    pil_img = raw_grab.convert("RGB")
            except Exception as grab_err:
                if is_smart_app_control_error(grab_err):
                    return {"success": False, "ok": False, "error": format_smart_app_control_help("Pillow")}
                logger.debug(f"PIL ImageGrab error: {grab_err}")
                return {"success": False, "ok": False, "error": f"Screen grab failed: {e}; fallback: {grab_err}"}

        if pil_img is None:
            return {"success": False, "ok": False, "error": "Screen grab produced no image."}

        try:
            from PIL import Image
            orig_w, orig_h = pil_img.size
            scale = min(1.0, max_dimension / max(orig_w, orig_h))
            if scale < 1.0:
                resized = pil_img.resize((int(orig_w * scale), int(orig_h * scale)), Image.Resampling.LANCZOS)
                pil_img.close()
                pil_img = resized

            out_buf = io.BytesIO()
            pil_img.save(out_buf, format="JPEG", quality=quality, optimize=True)
            jpeg_bytes = out_buf.getvalue()

            filename = f"desktop_{int(time.time())}_{uuid.uuid4().hex[:8]}.jpg"
            filepath = SCREENSHOTS_DIR / filename
            try:
                SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
                filepath.write_bytes(jpeg_bytes)
            except Exception as save_err:
                logger.debug(f"Screenshot disk save notice: {save_err}")

            b64_data = base64.b64encode(jpeg_bytes).decode("utf-8")
            self._last_display = {
                "left": int(target_mon.get("left", 0)),
                "top": int(target_mon.get("top", 0)),
                "orig_w": orig_w,
                "orig_h": orig_h,
                "scaled_w": pil_img.size[0],
                "scaled_h": pil_img.size[1],
            }

            return {
                "success": True,
                "ok": True,
                "filename": filename,
                "path": str(filepath),
                "content": [
                    {"type": "text", "text": f"Screenshot taken: {orig_w}x{orig_h} (scaled to {pil_img.size[0]}x{pil_img.size[1]}, saved to {filename})."},
                    {"type": "image", "data": b64_data, "mimeType": "image/jpeg", "mime_type": "image/jpeg"},
                ],
                "display": {
                    "width": orig_w,
                    "height": orig_h,
                    "scaled_width": pil_img.size[0],
                    "scaled_height": pil_img.size[1],
                },
            }
        except Exception as proc_err:
            return {"success": False, "ok": False, "error": f"Image processing failed: {proc_err}"}
