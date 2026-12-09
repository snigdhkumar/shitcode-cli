"""Browser Automation Manager powered by Playwright with Persistent User Profile & High-Performance Batch Execution.
Dedicated to clean, high-speed automated web tasks, scraping, QA testing, and form filling.
For automating the user's personal everyday browser (Chrome/Edge/Brave with live logins), use Desktop Computer Control.
"""

from __future__ import annotations

import asyncio
import base64
import json
import http.client
import logging
import os
import re
import socket
import sys
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.browser_installer import ensure_browser_installed, is_browser_ready
from tools.browser.locators import get_page_hints, smart_locate

logger = logging.getLogger("shitcode.tools.browser.manager")

# Workspace root & browser data directories (respect SHITCODE_DATA_DIR in packaged Electron mode)
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
_DATA_DIR_ENV = os.environ.get("SHITCODE_DATA_DIR", "").strip()
DATA_ROOT = Path(_DATA_DIR_ENV).resolve() if _DATA_DIR_ENV else ROOT_DIR
PROFILE_DIR = Path(os.environ.get("SHITCODE_BROWSER_PROFILE_DIR", "").strip() or (DATA_ROOT / ".browser_profile"))
SCREENSHOTS_DIR = Path(os.environ.get("SHITCODE_SCREENSHOTS_DIR", "").strip() or (DATA_ROOT / "screenshots"))


def has_gui_display() -> bool:
    """Detect if the current environment has a physical/desktop display available."""
    if sys.platform == "win32":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def safe_print(text: str = ""):
    """Print text safely handling Windows non-UTF8 charmap encodings and suppressing raw stdout in TUI/IPC modes."""
    try:
        from core import ipc as _ipc
        if _ipc.is_enabled():
            return
    except Exception:
        pass
    if os.environ.get("SHITCODE_TUI_ACTIVE") == "1":
        return
    try:
        print(text)
    except UnicodeEncodeError:
        try:
            safe_text = (
                text.replace("╭", "+")
                .replace("╮", "+")
                .replace("╰", "+")
                .replace("╯", "+")
                .replace("─", "-")
                .replace("│", "|")
                .replace("✓", "[v]")
                .replace("✗", "[x]")
            )
            print(safe_text)
        except Exception:
            pass


class BrowserManager:
    """Singleton controller managing the active Playwright browser session with persistent profile."""

    _instance: Optional[BrowserManager] = None

    TRACKER_PATTERNS = (
        "google-analytics.com",
        "googletagmanager.com",
        "doubleclick.net",
        "connect.facebook.net",
        "facebook.com/tr",
        "hotjar.com",
        "segment.io",
        "adroll.com",
        "clarity.ms",
        "mixpanel.com",
        "criteo.net",
        "scorecardresearch.com",
        "taboola.com",
        "outbrain.com",
    )

    def __init__(self):
        self._playwright: Optional[Any] = None
        self._context: Optional[Any] = None
        self._page: Optional[Any] = None
        self._cdp_browser: Optional[Any] = None
        self._attached_cdp: bool = False
        self._is_headless: bool = False
        self._was_installed_on_demand: bool = False
        self._console_logs: deque = deque(maxlen=200)
        self._network_requests: deque = deque(maxlen=200)
        self._dialogs: deque = deque(maxlen=20)
        self._next_dialog_action: Dict[str, Any] = {"accept": True, "prompt_text": None}
        self._bg_tasks: set[asyncio.Task] = set()
        self._lock: Optional[asyncio.Lock] = None
        self._lock_loop: Optional[asyncio.AbstractEventLoop] = None

    @property
    def _async_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    @classmethod
    def get_instance(cls) -> BrowserManager:
        if cls._instance is None:
            cls._instance = BrowserManager()
        return cls._instance

    def is_active(self) -> bool:
        return self._page is not None and not self._page.is_closed()

    def _attach_page_listeners(self, page: Any):
        """Attach console and network telemetry listeners to capture DevTools logs and HTTP requests."""
        if getattr(page, "_shitcode_listeners_attached", False):
            return
        page._shitcode_listeners_attached = True

        def on_console(msg: Any):
            try:
                loc = {}
                if hasattr(msg, "location") and isinstance(msg.location, dict):
                    loc = {
                        "url": msg.location.get("url") or "",
                        "line": msg.location.get("lineNumber") or 0,
                        "column": msg.location.get("columnNumber") or 0,
                    }
                entry = {
                    "timestamp": round(time.time(), 3),
                    "type": msg.type,
                    "text": msg.text,
                    "location": loc,
                }
                self._console_logs.append(entry)
            except Exception:
                pass

        def on_page_error(exc: Any):
            try:
                entry = {
                    "timestamp": round(time.time(), 3),
                    "type": "error",
                    "text": str(exc),
                    "location": {"unhandled_exception": True},
                }
                self._console_logs.append(entry)
            except Exception:
                pass

        def on_request(req: Any):
            try:
                hdrs = dict(req.headers) if hasattr(req, "headers") else {}
                req_data = {
                    "id": str(id(req)),
                    "timestamp": round(time.time(), 3),
                    "url": req.url,
                    "method": req.method,
                    "resource_type": req.resource_type,
                    "headers": hdrs,
                    "post_data": req.post_data if hasattr(req, "post_data") else None,
                    "status": None,
                    "status_text": None,
                    "response_headers": None,
                    "failed": False,
                    "failure": None,
                    "duration_ms": None,
                    "_start_time": time.time(),
                }
                self._network_requests.append(req_data)
            except Exception:
                pass

        async def on_response(resp: Any):
            try:
                req = resp.request
                req_id = str(id(req))
                for r in reversed(self._network_requests):
                    if r.get("id") == req_id:
                        r["status"] = resp.status
                        r["status_text"] = resp.status_text
                        r["response_headers"] = dict(resp.headers) if hasattr(resp, "headers") else {}
                        start = r.get("_start_time")
                        if start:
                            r["duration_ms"] = int((time.time() - start) * 1000)
                        rtype = r.get("resource_type") or ""
                        if rtype in ("xhr", "fetch"):
                            try:
                                body_text = await resp.text()
                                if len(body_text) > 8192:
                                    r["body_preview"] = body_text[:8192] + "... [truncated]"
                                else:
                                    r["body"] = body_text
                            except Exception:
                                pass
                        break
            except Exception:
                pass

        def on_request_failed(req: Any):
            try:
                req_id = str(id(req))
                for r in reversed(self._network_requests):
                    if r.get("id") == req_id:
                        r["failed"] = True
                        r["failure"] = req.failure if hasattr(req, "failure") else "Failed"
                        start = r.get("_start_time")
                        if start:
                            r["duration_ms"] = int((time.time() - start) * 1000)
                        break
            except Exception:
                pass

        async def on_dialog(dialog: Any):
            try:
                cfg = self._next_dialog_action
                accept = bool(cfg.get("accept", True))
                prompt_text = cfg.get("prompt_text")
                self._dialogs.append({
                    "timestamp": round(time.time(), 3),
                    "type": getattr(dialog, "type", "alert"),
                    "message": getattr(dialog, "message", ""),
                    "handled": "accept" if accept else "dismiss",
                })
                if accept:
                    if prompt_text is not None:
                        await dialog.accept(str(prompt_text))
                    else:
                        await dialog.accept()
                else:
                    await dialog.dismiss()
            except Exception:
                try:
                    await dialog.dismiss()
                except Exception:
                    pass

        def _schedule_dialog(dialog: Any):
            task = asyncio.create_task(on_dialog(dialog))
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)

        def _schedule_response(resp: Any):
            task = asyncio.create_task(on_response(resp))
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)

        try:
            page.on("console", on_console)
            page.on("pageerror", on_page_error)
            page.on("request", on_request)
            page.on("response", _schedule_response)
            page.on("requestfailed", on_request_failed)
            page.on("dialog", _schedule_dialog)
        except Exception as attach_err:
            logger.debug(f"Telemetry listener attach notice: {attach_err}")

    async def _ensure_ready(self) -> Tuple[bool, str]:
        """Ensure Playwright package and browser binaries are ready (waiting if background install is running)."""
        if not is_browser_ready():
            success, msg = await asyncio.to_thread(ensure_browser_installed, False, False, True)
            if not success:
                return False, msg
            self._was_installed_on_demand = True
        return True, "Ready"

    async def _setup_route_interception(self, context: Any, fast_mode: bool = True):
        """Intercept network routes to drop heavy tracker beacons, analytics, and video ads."""
        if not fast_mode:
            return

        async def _route_handler(route: Any, request: Any):
            try:
                url_lower = request.url.lower()
                # 1. Abort known tracking & telemetry domains
                if any(p in url_lower for p in self.TRACKER_PATTERNS):
                    await route.abort()
                    return

                # 2. Abort video streaming bloat inside automated pages
                if request.resource_type in ("media",):
                    await route.abort()
                    return

                await route.continue_()
            except Exception:
                try:
                    await route.continue_()
                except Exception:
                    pass

        try:
            await context.route("**/*", _route_handler)
        except Exception as e:
            logger.debug(f"Route interception attach notice: {e}")

    @staticmethod
    def _pick_free_cdp_port(preferred: int = 19222) -> int:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", preferred))
                return preferred
        except OSError:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                return int(s.getsockname()[1])

    @staticmethod
    def _get_live_cdp_ws_url() -> Optional[str]:
        state_path = PROFILE_DIR / "shitcode-cdp.json"
        port: Optional[int] = None
        try:
            if state_path.exists():
                meta = json.loads(state_path.read_text(encoding="utf-8"))
                if isinstance(meta.get("port"), int):
                    port = meta["port"]
        except Exception:
            port = None

        if not port:
            try:
                active_port_file = PROFILE_DIR / "DevToolsActivePort"
                if active_port_file.exists():
                    first_line = active_port_file.read_text(encoding="utf-8").splitlines()[0].strip()
                    if first_line.isdigit():
                        port = int(first_line)
            except Exception:
                port = None

        if not port:
            return None

        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=0.6)
            conn.request("GET", "/json/version")
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="ignore")
            status = resp.status
            conn.close()
            if status == 200:
                info = json.loads(raw)
                ws_url = info.get("webSocketDebuggerUrl")
                if isinstance(ws_url, str) and ws_url.startswith("ws://"):
                    return ws_url
                return f"http://127.0.0.1:{port}"
        except Exception:
            pass

        try:
            if state_path.exists():
                state_path.unlink()
        except Exception:
            pass
        return None

    @staticmethod
    def _write_cdp_state(port: int, headless: bool) -> None:
        try:
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            state_path = PROFILE_DIR / "shitcode-cdp.json"
            state_path.write_text(
                json.dumps(
                    {
                        "port": port,
                        "pid": os.getpid(),
                        "headless": bool(headless),
                        "owner": "cli",
                        "startedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    @staticmethod
    def _clear_cdp_state_if_cli() -> None:
        try:
            state_path = PROFILE_DIR / "shitcode-cdp.json"
            if state_path.exists():
                meta = json.loads(state_path.read_text(encoding="utf-8"))
                if meta.get("owner") == "cli" and meta.get("pid") == os.getpid():
                    state_path.unlink()
        except Exception:
            pass

    @staticmethod
    def _normalize_profile_window_placement(profile_dir: Path) -> None:
        """Repair stale narrow/unmaximized window_placement in Default/Preferences from prior runs."""
        try:
            pref_path = profile_dir / "Default" / "Preferences"
            if not pref_path.is_file():
                return
            prefs = json.loads(pref_path.read_text(encoding="utf-8"))
            wp = prefs.get("browser", {}).get("window_placement")
            if isinstance(wp, dict):
                work_w = int(wp.get("work_area_right") or 0) - int(wp.get("work_area_left") or 0)
                win_w = int(wp.get("right") or 0) - int(wp.get("left") or 0)
                if not wp.get("maximized") or (work_w > 0 and win_w > 0 and win_w < work_w * 0.9):
                    wp["maximized"] = True
                    if work_w > 0:
                        wp["left"] = int(wp.get("work_area_left") or 0)
                        wp["top"] = int(wp.get("work_area_top") or 0)
                        wp["right"] = int(wp.get("work_area_right") or 1920)
                        wp["bottom"] = int(wp.get("work_area_bottom") or 1080)
                    pref_path.write_text(json.dumps(prefs), encoding="utf-8")
        except Exception:
            pass

    async def _launch_browser(self, headless_preference: Optional[bool] = None) -> Tuple[Any, bool]:
        """Launch Chromium browser context: reuse an already-open CDP Chromium session first,
        otherwise try headed (bundled Chromium -> system Chrome/Edge), falling back to headless only if needed.
        """
        gui_available = has_gui_display()
        prefer_headed = gui_available and (headless_preference is not True)
        last_error: Optional[Exception] = None

        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(self._normalize_profile_window_placement, PROFILE_DIR)

        # Reuse already-opened Chromium (launched by user from Desktop or by another session) via CDP
        if headless_preference is not True:
            cdp_endpoint = await asyncio.to_thread(self._get_live_cdp_ws_url)
            if cdp_endpoint:
                try:
                    browser = await self._playwright.chromium.connect_over_cdp(
                        cdp_endpoint,
                        timeout=5000,
                    )
                    self._cdp_browser = browser
                    self._attached_cdp = True
                    ctx = browser.contexts[0] if browser.contexts else await browser.new_context()
                    logger.info(f"Attached to already-open Chromium session via CDP ({cdp_endpoint}).")
                    return ctx, False
                except Exception as cdp_err:
                    logger.warning(f"Failed to attach to existing Chromium CDP ({cdp_endpoint}): {cdp_err}")
                    self._cdp_browser = None
                    self._attached_cdp = False

        async def _try_launch_driver(headless: bool, channel: Optional[str] = None) -> Any:
            cdp_port = self._pick_free_cdp_port(19222)
            common_args = [
                "--no-sandbox",
                "--disable-dev-shm-usage",
                f"--remote-debugging-port={cdp_port}",
                "--disable-extensions",
                "--disable-background-networking",
                "--disable-sync",
                "--disable-default-apps",
                "--mute-audio",
                "--disable-features=Translate,BackForwardCache,MediaRouter",
                "--disable-client-side-phishing-detection",
                "--metrics-recording-only",
                "--no-first-run",
            ]
            if not headless:
                common_args.extend([
                    "--start-maximized",
                    "--disable-blink-features=AutomationControlled",
                ])
                kwargs: Dict[str, Any] = {
                    "user_data_dir": str(PROFILE_DIR),
                    "headless": False,
                    "no_viewport": True,
                    "ignore_default_args": ["--enable-automation"],
                    "args": common_args,
                    "timeout": 30000,
                }
            else:
                kwargs: Dict[str, Any] = {
                    "user_data_dir": str(PROFILE_DIR),
                    "headless": True,
                    "viewport": {"width": 1280, "height": 800},
                    "args": common_args,
                    "timeout": 30000,
                }

            if channel:
                kwargs["channel"] = channel
            else:
                # If Playwright's exact revision isn't present in .browsers/, reuse any existing installed Chromium binary
                try:
                    browsers_dir = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or (ROOT_DIR / ".browsers"))
                    if browsers_dir.exists():
                        exe_name = "chrome.exe" if sys.platform == "win32" else "chrome"
                        found_bins = sorted(browsers_dir.glob(f"chromium-*/**/{exe_name}"), reverse=True)
                        if found_bins and not headless:
                            kwargs["executable_path"] = str(found_bins[0])
                except Exception:
                    pass

            ctx = await self._playwright.chromium.launch_persistent_context(**kwargs)
            self._write_cdp_state(cdp_port, headless=headless)
            if not headless:
                try:
                    pages = ctx.pages
                    if pages:
                        await pages[0].bring_to_front()
                except Exception:
                    pass
            return ctx

        def is_missing_binary_err(err: Exception) -> bool:
            msg = str(err).lower()
            return "executable doesn't exist" in msg or "playwright install" in msg or "run 'playwright" in msg

        # Tier 1: Headed launch (Bundled Chromium first, then System Chrome / Edge)
        if prefer_headed:
            for attempt in range(2):
                try:
                    ctx = await _try_launch_driver(headless=False)
                    return ctx, False
                except Exception as e:
                    last_error = e
                    logger.warning(f"Headed bundled Chromium launch failed (attempt {attempt + 1}): {e}")
                    if is_missing_binary_err(e) and attempt == 0:
                        logger.warning("Chromium executable missing. Auto-installing into .browsers/...")
                        ok, _msg = await asyncio.to_thread(ensure_browser_installed)
                        if ok:
                            continue
                    break

            for channel in ("chrome", "msedge"):
                try:
                    ctx = await _try_launch_driver(headless=False, channel=channel)
                    return ctx, False
                except Exception as ch_err:
                    last_error = ch_err
                    logger.warning(f"Headed system '{channel}' fallback failed: {ch_err}")

            logger.warning("All headed browser attempts failed; falling back to headless mode.")

        # Tier 2: Headless fallback (Bundled Chromium first, then System Chrome / Edge)
        for attempt in range(2):
            try:
                ctx = await _try_launch_driver(headless=True)
                return ctx, True
            except Exception as e:
                last_error = e
                if is_missing_binary_err(e) and attempt == 0:
                    logger.warning("Chromium executable missing in headless attempt. Auto-installing...")
                    ok, _msg = await asyncio.to_thread(ensure_browser_installed)
                    if ok:
                        continue
                break

        for channel in ("chrome", "msedge"):
            try:
                ctx = await _try_launch_driver(headless=True, channel=channel)
                return ctx, True
            except Exception as ch_err:
                last_error = ch_err
                logger.debug(f"Headless channel {channel} launch fallback notice: {ch_err}")

        raise RuntimeError(f"Could not launch browser: {last_error}")

    async def _open_internal(
        self,
        url: str,
        headless: Optional[bool] = None,
        fast_mode: bool = True,
    ) -> Dict[str, Any]:
        """Internal routine to navigate/open browser without acquiring self._lock (caller must manage lock)."""
        if not url.startswith(("http://", "https://", "about:", "file://")):
            url = "https://" + url

        # Check if already active
        if self.is_active():
            if has_gui_display() and self._is_headless and headless is False:
                logger.info("Upgrading background headless session to visible desktop window...")
                await self._cleanup()
            else:
                self._attach_page_listeners(self._page)
                try:
                    await self._page.goto(url, wait_until="domcontentloaded", timeout=15000)
                    title = await self._page.title()
                    mode_desc = "headless" if self._is_headless else "headed (Visible Desktop Window)"
                    return {
                        "success": True,
                        "url": self._page.url,
                        "title": title,
                        "mode": mode_desc,
                        "profile": "persistent (.browser_profile)",
                        "message": f"Navigated existing tab to {self._page.url} ('{title}')",
                    }
                except Exception as e:
                    cur = self._page.url
                    if cur and cur != "about:blank":
                        title = await self._page.title()
                        mode_desc = "headless" if self._is_headless else "headed (Visible Desktop Window)"
                        return {
                            "success": True,
                            "url": cur,
                            "title": title,
                            "mode": mode_desc,
                            "profile": "persistent (.browser_profile)",
                            "message": f"Navigated existing tab to {cur} ('{title}') with notice: {e}",
                        }
                    logger.warning(f"Failed to navigate existing page, restarting browser session: {e}")
                    await self._cleanup()

        ready, msg = await self._ensure_ready()
        if not ready:
            return {"success": False, "error": f"Failed to initialize browser engine: {msg}"}

        try:
            from playwright.async_api import async_playwright
        except Exception as imp_err:
            from core.app_control import format_smart_app_control_help, is_smart_app_control_error
            if is_smart_app_control_error(imp_err):
                return {"success": False, "error": format_smart_app_control_help("Playwright/_greenlet.pyd")}
            return {"success": False, "error": f"Playwright module unavailable: {imp_err}"}

        if self._playwright is None:
            try:
                self._playwright = await async_playwright().start()
            except Exception as start_err:
                from core.app_control import format_smart_app_control_help, is_smart_app_control_error
                if is_smart_app_control_error(start_err):
                    return {"success": False, "error": format_smart_app_control_help("Playwright/_greenlet.pyd")}
                return {"success": False, "error": f"Failed to start Playwright engine: {start_err}"}

        try:
            self._context, self._is_headless = await self._launch_browser(headless_preference=headless)
            if not self._attached_cdp:
                await self._setup_route_interception(self._context, fast_mode=fast_mode)
        except Exception as launch_err:
            await self._cleanup()
            return {"success": False, "error": f"Failed to launch browser: {launch_err}"}

        try:
            if self._attached_cdp:
                blank_page = next(
                    (
                        p
                        for p in self._context.pages
                        if not p.is_closed()
                        and (p.url in ("about:blank", "") or p.url.startswith("chrome://newtab"))
                    ),
                    None,
                )
                self._page = blank_page if blank_page is not None else await self._context.new_page()
                await self._setup_route_interception(self._page, fast_mode=fast_mode)
            elif self._context.pages:
                self._page = self._context.pages[0]
            else:
                self._page = await self._context.new_page()

            self._attach_page_listeners(self._page)
            try:
                self._context.on("page", lambda p: self._attach_page_listeners(p))
            except Exception:
                pass

            try:
                await self._page.goto(url, wait_until="domcontentloaded", timeout=15000)
            except Exception as goto_err:
                cur = self._page.url
                if not (cur and cur != "about:blank"):
                    raise goto_err

            title = await self._page.title()
            mode_str = "headless (VPS/Background)" if self._is_headless else "headed (Visible Desktop Window)"
            res: Dict[str, Any] = {
                "success": True,
                "url": self._page.url,
                "title": title,
                "mode": mode_str,
                "profile": "persistent (.browser_profile)",
                "message": f"Browser launched in {mode_str} with persistent profile and opened {self._page.url} ('{title}')",
            }
            if self._was_installed_on_demand:
                res["installed_on_demand"] = True
                res["install_notice"] = "Chromium browser engine was downloaded into shitcode-cli/.browsers/ on demand."
                res["message"] = f"[Notice: Chromium browser was downloaded on demand for first-time use] {res['message']}"
                self._was_installed_on_demand = False
            return res
        except Exception as nav_err:
            mode_str = "headless (VPS/Background)" if self._is_headless else "headed (Visible Desktop Window)"
            res = {
                "success": False,
                "url": url,
                "mode": mode_str,
                "profile": "persistent (.browser_profile)",
                "error": f"Failed to navigate to '{url}': {nav_err}",
            }
            if self._was_installed_on_demand:
                res["installed_on_demand"] = True
                self._was_installed_on_demand = False
            return res

    async def open(
        self,
        url: str,
        headless: Optional[bool] = None,
        fast_mode: bool = True,
    ) -> Dict[str, Any]:
        """Launch or navigate built-in browser session and navigate to target URL."""
        async with self._async_lock:
            return await self._open_internal(
                url=url,
                headless=headless,
                fast_mode=fast_mode,
            )

    async def click(self, selector: str, text: Optional[str] = None) -> Dict[str, Any]:
        """Click an interactive element on the page."""
        async with self._async_lock:
            if not self.is_active():
                return {"success": False, "error": "No active browser session. Call browser_open first."}

            try:
                target = selector
                if text and ":has-text" not in selector:
                    target = f"{selector}:has-text('{text}')"

                loc = await smart_locate(self._page, target)
                await loc.click(timeout=5000)
                await asyncio.sleep(0.3)

                return {
                    "success": True,
                    "url": self._page.url,
                    "title": await self._page.title(),
                    "message": f"Successfully clicked element '{target}'. Current URL: {self._page.url}",
                }
            except Exception as e:
                hints = await get_page_hints(self._page)
                hint_msg = f" Available buttons: {hints.get('buttons')}" if hints.get("buttons") else ""
                return {"success": False, "error": f"Failed to click '{selector}': {e}.{hint_msg}", "hints": hints}

    async def type_text(self, selector: str, text: str, press_enter: bool = False) -> Dict[str, Any]:
        """Type text into form fields or editable areas."""
        async with self._async_lock:
            if not self.is_active():
                return {"success": False, "error": "No active browser session. Call browser_open first."}

            try:
                loc = await smart_locate(self._page, selector)
                await loc.fill(text, timeout=5000)
                if press_enter:
                    await loc.press("Enter")
                    await asyncio.sleep(0.3)

                return {
                    "success": True,
                    "url": self._page.url,
                    "message": f"Typed text into '{selector}'" + (" and pressed Enter." if press_enter else "."),
                }
            except Exception as e:
                hints = await get_page_hints(self._page)
                hint_msg = f" Available inputs: {hints.get('inputs')}" if hints.get("inputs") else ""
                return {"success": False, "error": f"Failed to type into '{selector}': {e}.{hint_msg}", "hints": hints}

    async def extract(self, format: str = "markdown", selector: Optional[str] = None) -> Dict[str, Any]:
        """Extract clean readable text, interactive element catalog, or structure from the page."""
        async with self._async_lock:
            if not self.is_active():
                return {"success": False, "error": "No active browser session. Call browser_open first."}

            try:
                title = await self._page.title()
                current_url = self._page.url

                if format == "aria":
                    loc = (await smart_locate(self._page, selector)) if selector else self._page.locator("body")
                    aria_yaml = await loc.aria_snapshot()
                    header = f"# {title}\n**URL:** {current_url}\n**Format:** aria_snapshot\n\n---\n\n"
                    return {
                        "success": True,
                        "url": current_url,
                        "title": title,
                        "format": "aria",
                        "content": header + (aria_yaml or "(empty accessibility tree)")[:15000],
                    }

                if format == "interactive":
                    interactive_script = """
                    () => {
                        const items = [];
                        const nodes = document.querySelectorAll('button, a[href], input, textarea, select, [role="button"], [role="link"]');
                        for (const el of nodes) {
                            if (el.offsetParent === null && el.offsetWidth === 0 && el.offsetHeight === 0) continue;
                            const tag = el.tagName.toLowerCase();
                            let name = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.name || el.value || '').trim();
                            name = name.replace(/\\s+/g, ' ').substring(0, 50);
                            if (!name && tag === 'a') continue;

                            let sel = '';
                            if (el.id) sel = '#' + el.id;
                            else if (el.name) sel = `${tag}[name="${el.name}"]`;
                            else if (el.placeholder) sel = `${tag}[placeholder="${el.placeholder}"]`;
                            else if (name) sel = `${tag}:has-text("${name.substring(0, 25)}")`;
                            else sel = tag;

                            items.push({
                                tag: tag,
                                type: el.type || undefined,
                                name: name,
                                selector: sel
                            });
                            if (items.length >= 60) break;
                        }
                        return items;
                    }
                    """
                    elements = await self._page.evaluate(interactive_script)
                    return {
                        "success": True,
                        "url": current_url,
                        "title": title,
                        "format": "interactive",
                        "total_elements": len(elements),
                        "interactive_elements": elements,
                    }

                if format == "html":
                    if selector:
                        el = await self._page.query_selector(selector)
                        content = await el.inner_html() if el else "Element not found"
                    else:
                        content = await self._page.content()
                    return {"success": True, "url": current_url, "title": title, "content": content[:20000]}

                if selector:
                    try:
                        loc = await smart_locate(self._page, selector)
                        await loc.wait_for(state="attached", timeout=3000)
                        text = await loc.inner_text()
                        return {
                            "success": True,
                            "url": current_url,
                            "title": title,
                            "scoped_selector": selector,
                            "content": text.strip()[:10000],
                        }
                    except Exception:
                        pass

                extract_script = """
                (sel) => {
                    const root = sel ? document.querySelector(sel) : document.body;
                    if (!root) return 'Selected element not found';

                    const clone = root.cloneNode(true);
                    const removeSelectors = ['script', 'style', 'svg', 'noscript', 'iframe'];
                    removeSelectors.forEach(s => clone.querySelectorAll(s).forEach(el => el.remove()));

                    let text = clone.innerText || clone.textContent || '';
                    return text.replace(/\\n{3,}/g, '\\n\\n').trim();
                }
                """
                raw_text = await self._page.evaluate(extract_script, selector)
                clean_text = raw_text.strip() if raw_text else "(Page has no readable text)"

                header = f"# {title}\n**URL:** {current_url}\n\n---\n\n"
                return {
                    "success": True,
                    "url": current_url,
                    "title": title,
                    "content": header + clean_text[:15000],
                }
            except Exception as e:
                return {"success": False, "error": f"Failed to extract content: {e}"}

    async def _screenshot_internal(self, full_page: bool = False, selector: Optional[str] = None, format: str = "png") -> Dict[str, Any]:
        """Internal screenshot routine without acquiring self._lock (caller must manage lock)."""
        if not self.is_active():
            return {"success": False, "error": "No active browser session. Call browser_open first."}

        try:
            screenshots_dir = SCREENSHOTS_DIR
            screenshots_dir.mkdir(parents=True, exist_ok=True)
            ext = "jpg" if format.lower() in ("jpeg", "jpg") else "png"
            filename = f"screenshot_{int(time.time())}_{uuid.uuid4().hex[:8]}.{ext}"
            filepath = screenshots_dir / filename

            shot_opts: Dict[str, Any] = {"full_page": full_page}
            if ext == "jpg":
                shot_opts["type"] = "jpeg"
                shot_opts["quality"] = 80

            if selector:
                loc = await smart_locate(self._page, selector)
                img_bytes = await loc.screenshot(**shot_opts)
            else:
                img_bytes = await self._page.screenshot(**shot_opts)

            with open(filepath, "wb") as f:
                f.write(img_bytes)

            try:
                from tools.media import optimize_image_for_vision
                opt_bytes, opt_mime, opt_note = optimize_image_for_vision(img_bytes, max_dimension=1280, quality=75)
            except Exception:
                opt_bytes, opt_mime, opt_note = img_bytes, ("image/jpeg" if ext == "jpg" else "image/png"), f"{len(img_bytes) // 1024} KB"

            b64_data = base64.b64encode(opt_bytes).decode("ascii")
            page_url = self._page.url if self._page else ""

            return {
                "success": True,
                "filename": filename,
                "path": str(filepath),
                "size_bytes": len(img_bytes),
                "url": page_url,
                "mime_type": opt_mime,
                "message": f"Screenshot saved to {filepath.name} ({len(img_bytes) // 1024} KB raw, vision payload: {opt_note})",
                "content": [
                    {
                        "type": "text",
                        "text": f"Screenshot captured from {page_url or 'active page'} (saved locally to {filepath.name}, vision payload: {opt_note})."
                    },
                    {
                        "type": "image",
                        "data": b64_data,
                        "mimeType": opt_mime
                    }
                ]
            }
        except Exception as e:
            return {"success": False, "error": f"Failed to take screenshot: {e}"}

    async def screenshot(self, full_page: bool = False, selector: Optional[str] = None, format: str = "png") -> Dict[str, Any]:
        """Capture screenshot and save to workspace screenshots directory."""
        async with self._async_lock:
            return await self._screenshot_internal(full_page=full_page, selector=selector, format=format)

    async def actions(self, actions_list: list) -> Dict[str, Any]:
        """Execute a batch of sequential browser actions with live CLI reporting and failure diagnostics."""
        async with self._async_lock:
            ready, msg = await self._ensure_ready()
            if not ready:
                return {"success": False, "error": f"Failed to initialize browser engine: {msg}"}

            if not actions_list or not isinstance(actions_list, list):
                return {"success": False, "error": "Parameter 'actions' must be a non-empty list of action objects."}

            pre_navigated_step0 = False
            if not self.is_active():
                first_url = None
                if isinstance(actions_list[0], dict) and actions_list[0].get("action", "").lower().strip() == "goto":
                    first_url = actions_list[0].get("url") or actions_list[0].get("target")
                    pre_navigated_step0 = bool(first_url)
                if not first_url:
                    for a in actions_list:
                        if isinstance(a, dict) and a.get("action") == "goto" and a.get("url"):
                            first_url = a.get("url")
                            break
                init_res = await self._open_internal(first_url or "about:blank")
                if not init_res.get("success"):
                    return {"success": False, "error": f"Failed to start browser for batch actions: {init_res.get('error')}"}

            total = len(actions_list)
            step_reports: List[Dict[str, Any]] = []
            extracted_data: Dict[str, Any] = {}
            start_total = time.time()

            from ui.theme import BOLD, CYAN, DIM, GREEN, RED, RESET, YELLOW
            safe_print(f"\n{CYAN}╭─ Browser Actions ({total} steps) ──────────────────────────────╮{RESET}")

            failed_step_idx = None
            failure_info = None
            last_screenshot: Optional[Dict[str, Any]] = None

            for idx, item in enumerate(actions_list):
                if not isinstance(item, dict):
                    err_msg = f"Step {idx+1} is not a valid action dictionary: {item}"
                    safe_print(f"{CYAN}│{RESET} {RED}[✗] {idx+1}. Invalid action format{RESET}")
                    failed_step_idx = idx + 1
                    failure_info = {"error": err_msg, "step": idx + 1, "action": "invalid", "target": "format"}
                    break

                action_type = item.get("action", "").lower().strip()
                timeout = item.get("timeout", 3000)
                t0 = time.time()

                try:
                    if action_type == "goto":
                        url = item.get("url") or item.get("target") or "https://google.com"
                        if not url.startswith(("http://", "https://", "about:", "file://")):
                            url = "https://" + url
                        if not (idx == 0 and pre_navigated_step0):
                            await self._page.goto(url, wait_until="domcontentloaded", timeout=timeout if timeout > 5000 else 15000)
                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"goto {url}"
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "goto", "status": "ok", "url": url, "elapsed_ms": dur_ms})

                    elif action_type in ("fill", "type"):
                        target = item.get("target") or item.get("selector") or ""
                        value = item.get("value") or item.get("text") or ""
                        loc = await smart_locate(self._page, target)
                        await loc.fill(value, timeout=timeout)
                        if item.get("press_enter"):
                            await loc.press("Enter")
                        dur_ms = int((time.time() - t0) * 1000)
                        val_preview = value if len(value) <= 15 else value[:12] + "..."
                        desc = f"fill \"{target}\" -> \"{val_preview}\""
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "fill", "status": "ok", "target": target, "elapsed_ms": dur_ms})

                    elif action_type == "fill_form":
                        fields = item.get("fields") or {}
                        filled_count = 0
                        for f_target, f_val in fields.items():
                            loc = await smart_locate(self._page, f_target)
                            await loc.fill(str(f_val), timeout=timeout)
                            filled_count += 1
                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"fill_form ({filled_count} fields)"
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "fill_form", "status": "ok", "count": filled_count, "elapsed_ms": dur_ms})

                    elif action_type == "click":
                        target = item.get("target") or item.get("selector") or ""
                        loc = await smart_locate(self._page, target)
                        await loc.click(timeout=timeout)
                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"click \"{target}\""
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "click", "status": "ok", "target": target, "elapsed_ms": dur_ms})

                    elif action_type == "select":
                        target = item.get("target") or item.get("selector") or ""
                        val = item.get("value") or item.get("text") or ""
                        loc = await smart_locate(self._page, target)
                        try:
                            await loc.select_option(value=val, timeout=timeout)
                        except Exception:
                            try:
                                await loc.select_option(label=val, timeout=timeout)
                            except Exception:
                                await loc.click(timeout=timeout)
                                opt_loc = await smart_locate(self._page, val)
                                await opt_loc.click(timeout=timeout)

                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"select \"{target}\" -> \"{val}\""
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "select", "status": "ok", "target": target, "value": val, "elapsed_ms": dur_ms})

                    elif action_type in ("wait_for", "assert_visible"):
                        target = item.get("target") or item.get("selector") or ""
                        loc = await smart_locate(self._page, target, wait_mode=True)
                        await loc.wait_for(state="visible", timeout=timeout if timeout > 3000 else 5000)
                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"{action_type} \"{target}\""
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": action_type, "status": "ok", "target": target, "elapsed_ms": dur_ms})

                    elif action_type == "extract_scoped":
                        target = item.get("target") or item.get("selector") or ""
                        loc = await smart_locate(self._page, target)
                        text = await loc.inner_text(timeout=timeout)
                        dur_ms = int((time.time() - t0) * 1000)
                        clean_text = text.strip()[:20] + "..." if len(text.strip()) > 20 else text.strip()
                        desc = f"extract_scoped \"{target}\" -> \"{clean_text}\""
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        extracted_data[target] = text.strip()
                        step_reports.append({"step": idx + 1, "action": "extract_scoped", "status": "ok", "target": target, "text": text.strip()[:1000], "elapsed_ms": dur_ms})

                    elif action_type in ("evaluate", "eval"):
                        script = item.get("script") or item.get("expression") or item.get("code") or item.get("target") or ""
                        arg = item.get("arg") or item.get("value")
                        if arg is not None:
                            eval_res = await self._page.evaluate(script, arg)
                        else:
                            eval_res = await self._page.evaluate(script)
                        dur_ms = int((time.time() - t0) * 1000)
                        desc_snip = script.replace("\n", " ")[:25]
                        desc = f"eval \"{desc_snip}...\""
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        save_as = item.get("save_as") or item.get("name")
                        if save_as:
                            extracted_data[save_as] = eval_res
                        step_reports.append({"step": idx + 1, "action": action_type, "status": "ok", "result": eval_res, "elapsed_ms": dur_ms})

                    elif action_type in ("wait", "sleep"):
                        ms = item.get("ms", 500)
                        await asyncio.sleep(ms / 1000.0)
                        desc = f"wait {ms}ms"
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "wait", "status": "ok", "ms": ms})

                    elif action_type == "screenshot":
                        res = await self._screenshot_internal()
                        if res.get("success"):
                            last_screenshot = res
                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"screenshot ({res.get('filename')})"
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "screenshot", "status": "ok", "path": res.get("path"), "elapsed_ms": dur_ms})

                    elif action_type == "scroll":
                        target = item.get("target") or item.get("selector")
                        direction = str(item.get("direction") or "").lower().strip()
                        delta_y = item.get("delta_y")
                        if delta_y is None:
                            delta_y = item.get("scroll")
                        if target:
                            loc = await smart_locate(self._page, target)
                            await loc.scroll_into_view_if_needed(timeout=timeout)
                            scroll_desc = f"scroll into view \"{target}\""
                        elif direction == "top":
                            await self._page.evaluate("window.scrollTo(0, 0)")
                            scroll_desc = "scroll top"
                        elif direction == "bottom":
                            await self._page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                            scroll_desc = "scroll bottom"
                        else:
                            dy = int(delta_y) if delta_y is not None else (-600 if direction == "up" else 600)
                            await self._page.evaluate("(dy) => window.scrollBy(0, dy)", dy)
                            scroll_desc = f"scroll dy={dy}"
                        dur_ms = int((time.time() - t0) * 1000)
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {scroll_desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "scroll", "status": "ok", "elapsed_ms": dur_ms})

                    elif action_type == "press_key":
                        key = str(item.get("key") or item.get("value") or item.get("text") or "Enter")
                        target = item.get("target") or item.get("selector")
                        if target:
                            loc = await smart_locate(self._page, target)
                            await loc.press(key, timeout=timeout)
                        else:
                            await self._page.keyboard.press(key)
                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"press_key \"{key}\""
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "press_key", "status": "ok", "key": key, "elapsed_ms": dur_ms})

                    elif action_type == "hover":
                        target = item.get("target") or item.get("selector") or ""
                        loc = await smart_locate(self._page, target)
                        await loc.hover(timeout=timeout)
                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"hover \"{target}\""
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "hover", "status": "ok", "target": target, "elapsed_ms": dur_ms})

                    elif action_type == "upload_file":
                        target = item.get("target") or item.get("selector") or "input[type='file']"
                        file_path = item.get("path") or item.get("files") or item.get("value")
                        if not file_path:
                            raise ValueError("upload_file requires 'path' (file path or list of paths).")
                        loc = await smart_locate(self._page, target)
                        await loc.set_input_files(file_path, timeout=timeout)
                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"upload_file \"{target}\""
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "upload_file", "status": "ok", "target": target, "elapsed_ms": dur_ms})

                    elif action_type == "list_tabs":
                        pages = [p for p in self._context.pages if not p.is_closed()] if self._context else []
                        tabs = []
                        for i_p, p in enumerate(pages):
                            try:
                                p_title = await p.title()
                            except Exception:
                                p_title = ""
                            tabs.append({"index": i_p, "url": p.url, "title": p_title, "active": p == self._page})
                        extracted_data["tabs"] = tabs
                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"list_tabs ({len(tabs)} open)"
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "list_tabs", "status": "ok", "tabs": tabs, "elapsed_ms": dur_ms})

                    elif action_type == "switch_tab":
                        pages = [p for p in self._context.pages if not p.is_closed()] if self._context else []
                        chosen = None
                        if item.get("index") is not None:
                            tab_idx = int(item["index"])
                            if 0 <= tab_idx < len(pages):
                                chosen = pages[tab_idx]
                        elif item.get("target") or item.get("url"):
                            q = str(item.get("target") or item.get("url")).lower()
                            for p in pages:
                                p_title = (await p.title()).lower() if not p.is_closed() else ""
                                if q in p.url.lower() or q in p_title:
                                    chosen = p
                                    break
                        if not chosen:
                            raise ValueError(f"No matching tab found ({len(pages)} tab(s) open).")
                        self._page = chosen
                        self._attach_page_listeners(self._page)
                        await self._page.bring_to_front()
                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"switch_tab -> {self._page.url[:35]}"
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "switch_tab", "status": "ok", "url": self._page.url, "elapsed_ms": dur_ms})

                    elif action_type == "new_tab":
                        new_page = await self._context.new_page()
                        self._attach_page_listeners(new_page)
                        self._page = new_page
                        new_url = item.get("url") or item.get("target")
                        if new_url:
                            if not new_url.startswith(("http://", "https://", "about:", "file://")):
                                new_url = "https://" + new_url
                            await self._page.goto(new_url, wait_until="domcontentloaded", timeout=timeout if timeout > 5000 else 15000)
                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"new_tab {self._page.url[:38]}"
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "new_tab", "status": "ok", "url": self._page.url, "elapsed_ms": dur_ms})

                    elif action_type == "close_tab":
                        pages = [p for p in self._context.pages if not p.is_closed()] if self._context else []
                        target_p = self._page
                        if item.get("index") is not None:
                            tab_idx = int(item["index"])
                            if 0 <= tab_idx < len(pages):
                                target_p = pages[tab_idx]
                        if target_p and not target_p.is_closed():
                            await target_p.close()
                        rem = [p for p in self._context.pages if not p.is_closed()] if self._context else []
                        self._page = rem[-1] if rem else None
                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"close_tab ({len(rem)} remaining)"
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "close_tab", "status": "ok", "remaining_tabs": len(rem), "elapsed_ms": dur_ms})

                    elif action_type == "handle_dialog":
                        val = str(item.get("value") or "accept").lower().strip()
                        self._next_dialog_action = {
                            "accept": val != "dismiss",
                            "prompt_text": item.get("text"),
                        }
                        recent = list(self._dialogs)
                        extracted_data["dialogs"] = recent
                        dur_ms = int((time.time() - t0) * 1000)
                        desc = f"handle_dialog ({'accept' if self._next_dialog_action['accept'] else 'dismiss'})"
                        safe_print(f"{CYAN}│{RESET} {GREEN}[✓]{RESET} {idx+1}. {desc:<50} {DIM}({dur_ms}ms){RESET}")
                        step_reports.append({"step": idx + 1, "action": "handle_dialog", "status": "ok", "recent_dialogs": recent, "elapsed_ms": dur_ms})

                    else:
                        raise ValueError(f"Unknown browser action: '{action_type}'")

                except Exception as step_err:
                    dur_ms = int((time.time() - t0) * 1000)
                    target_repr = item.get("target") or item.get("selector") or item.get("url") or ""
                    desc = f"{action_type} \"{target_repr}\" -> FAILED"
                    safe_print(f"{CYAN}│{RESET} {RED}[✗]{RESET} {idx+1}. {desc:<50} {RED}({dur_ms}ms){RESET}")

                    for skip_idx in range(idx + 1, total):
                        skip_item = actions_list[skip_idx]
                        skip_act = skip_item.get("action", "step") if isinstance(skip_item, dict) else "step"
                        safe_print(f"{CYAN}│{RESET} {DIM}[-] {skip_idx+1}. {skip_act} (Skipped){RESET}")

                    failed_step_idx = idx + 1
                    hints = await get_page_hints(self._page)
                    failure_info = {
                        "error": str(step_err),
                        "step": idx + 1,
                        "action": action_type,
                        "target": target_repr,
                        "elapsed_ms": dur_ms,
                        "page_hints": hints,
                    }
                    break

            safe_print(f"{CYAN}╰──────────────────────────────────────────────────────────╯{RESET}")
            total_elapsed_ms = int((time.time() - start_total) * 1000)

            if failure_info:
                safe_print(f"{RED}[!] Batch execution failed at Step {failed_step_idx} ('{failure_info['action']}'):{RESET}")
                safe_print(f"    Target:  \"{failure_info['target']}\"")
                safe_print(f"    Reason:  {failure_info['error']}")
                safe_print(f"    URL:     {self._page.url if self._page else 'unknown'}")
                if failure_info.get("page_hints", {}).get("buttons"):
                    safe_print(f"    Available buttons: {failure_info['page_hints']['buttons']}")
                if failure_info.get("page_hints", {}).get("options"):
                    safe_print(f"    Available options: {failure_info['page_hints']['options']}")
                safe_print()

                hint_str = ""
                if failure_info.get("page_hints", {}).get("buttons"):
                    hint_str = f" Available buttons on page: {failure_info['page_hints']['buttons']}."
                if failure_info.get("page_hints", {}).get("options"):
                    hint_str += f" Available options on page: {failure_info['page_hints']['options']}."
                if failure_info.get("page_hints", {}).get("inputs"):
                    hint_str += f" Available inputs on page: {failure_info['page_hints']['inputs']}."

                return {
                    "success": False,
                    "failed_step": failed_step_idx,
                    "failed_action": failure_info["action"],
                    "target": failure_info["target"],
                    "error": f"Step {failed_step_idx} ('{failure_info['action']}') failed: {failure_info['error']}.{hint_str}",
                    "current_url": self._page.url if self._page else "",
                    "completed_steps": len(step_reports),
                    "total_steps": total,
                    "page_hints": failure_info.get("page_hints", {}),
                    "step_reports": step_reports,
                    "elapsed_ms": total_elapsed_ms,
                }

            safe_print(f"{GREEN}[+] Completed in {total_elapsed_ms}ms (All {total} steps succeeded){RESET}\n")
            title = await self._page.title() if self._page else ""
            res_dict: Dict[str, Any] = {
                "success": True,
                "message": f"All {total} browser actions executed successfully in {total_elapsed_ms}ms.",
                "total_steps": total,
                "completed_steps": total,
                "current_url": self._page.url if self._page else "",
                "title": title,
                "elapsed_ms": total_elapsed_ms,
                "step_reports": step_reports,
            }
            if extracted_data:
                res_dict["extracted"] = extracted_data
            if last_screenshot and "content" in last_screenshot:
                res_dict["content"] = last_screenshot["content"]
            return res_dict

    async def evaluate(self, expression: str, arg: Optional[Any] = None) -> Dict[str, Any]:
        """Execute arbitrary JavaScript expression in the active page context."""
        async with self._async_lock:
            if not self.is_active():
                return {"success": False, "error": "No active browser session. Call browser_open first."}
            try:
                if arg is not None:
                    result = await self._page.evaluate(expression, arg)
                else:
                    result = await self._page.evaluate(expression)

                title = await self._page.title()
                return {
                    "success": True,
                    "url": self._page.url,
                    "title": title,
                    "result": result,
                    "message": "JavaScript expression evaluated successfully.",
                }
            except Exception as e:
                return {"success": False, "error": f"JavaScript evaluation error: {e}"}

    async def get_console_logs(
        self,
        level: Optional[str] = None,
        limit: int = 50,
        clear: bool = False,
    ) -> Dict[str, Any]:
        """Retrieve captured browser console messages and uncaught runtime errors."""
        async with self._async_lock:
            logs_list = list(self._console_logs)
            if clear:
                self._console_logs.clear()

            # Filter by level if specified
            if level and level.lower() not in ("all", "*"):
                lvl = level.lower().strip()
                if lvl in ("warn", "warning"):
                    logs_list = [l for l in logs_list if l.get("type") in ("warn", "warning")]
                elif lvl in ("err", "error"):
                    logs_list = [l for l in logs_list if l.get("type") == "error"]
                elif lvl in ("info",):
                    logs_list = [l for l in logs_list if l.get("type") == "info"]
                elif lvl in ("log",):
                    logs_list = [l for l in logs_list if l.get("type") == "log"]
                else:
                    logs_list = [l for l in logs_list if l.get("type") == lvl]

            error_count = sum(1 for l in logs_list if l.get("type") == "error")
            warn_count = sum(1 for l in logs_list if l.get("type") in ("warn", "warning"))

            sliced_logs = logs_list[-max(1, min(limit, 200)):]

            return {
                "success": True,
                "url": self._page.url if self.is_active() else "",
                "total_captured": len(logs_list),
                "returned_count": len(sliced_logs),
                "error_count": error_count,
                "warning_count": warn_count,
                "logs": sliced_logs,
                "message": f"Retrieved {len(sliced_logs)} console log entries ({error_count} errors, {warn_count} warnings).",
            }

    async def get_network_traffic(
        self,
        filter_type: Optional[str] = None,
        failed_only: bool = False,
        include_headers: bool = False,
        include_body: bool = False,
        limit: int = 50,
        clear: bool = False,
    ) -> Dict[str, Any]:
        """Retrieve captured HTTP network requests and responses (XHR/Fetch, status codes, timing, headers, payloads)."""
        async with self._async_lock:
            reqs = list(self._network_requests)
            if clear:
                self._network_requests.clear()

            filtered: List[Dict[str, Any]] = []
            filter_norm = (filter_type or "all").lower().strip()

            for r in reqs:
                status = r.get("status")
                is_failed = r.get("failed") or (status is not None and status >= 400)
                if failed_only and not is_failed:
                    continue

                rtype = (r.get("resource_type") or "").lower()
                if filter_norm not in ("all", "*"):
                    if filter_norm in ("api", "ajax"):
                        if rtype not in ("xhr", "fetch"):
                            continue
                    elif filter_norm != rtype:
                        continue

                entry: Dict[str, Any] = {
                    "url": r.get("url"),
                    "method": r.get("method"),
                    "resource_type": r.get("resource_type"),
                    "status": r.get("status"),
                    "status_text": r.get("status_text"),
                    "duration_ms": r.get("duration_ms"),
                    "failed": r.get("failed"),
                    "failure": r.get("failure"),
                    "timestamp": r.get("timestamp"),
                }

                if r.get("post_data"):
                    entry["post_data"] = r.get("post_data")

                if include_headers:
                    if r.get("headers"):
                        entry["request_headers"] = r.get("headers")
                    if r.get("response_headers"):
                        entry["response_headers"] = r.get("response_headers")

                if include_body:
                    if "body" in r:
                        entry["response_body"] = r.get("body")
                    elif "body_preview" in r:
                        entry["response_body_preview"] = r.get("body_preview")

                filtered.append(entry)

            sliced = filtered[-max(1, min(limit, 200)):]
            failed_count = sum(1 for r in filtered if r.get("failed") or (r.get("status") and r.get("status") >= 400))

            return {
                "success": True,
                "url": self._page.url if self.is_active() else "",
                "total_captured": len(reqs),
                "matched_count": len(filtered),
                "returned_count": len(sliced),
                "failed_count": failed_count,
                "requests": sliced,
                "message": f"Retrieved {len(sliced)} network requests ({failed_count} failed).",
            }

    async def close(self) -> Dict[str, Any]:
        """Close the active built-in browser session and save profile."""
        async with self._async_lock:
            return await self._cleanup()

    async def _cleanup(self) -> Dict[str, Any]:
        """Internal cleanup closing pages, context, and Playwright driver (without killing user-opened CDP browser)."""
        if self._attached_cdp:
            try:
                if self._cdp_browser:
                    await self._cdp_browser.close()
            except Exception as e:
                logger.debug(f"CDP browser disconnect notice: {e}")
        else:
            try:
                if self._page and not self._page.is_closed():
                    await self._page.close()
            except Exception as e:
                logger.debug(f"Page close notice: {e}")

            try:
                if self._context:
                    await self._context.close()
            except Exception as e:
                logger.debug(f"Context close error: {e}")
            self._clear_cdp_state_if_cli()

        try:
            if self._playwright:
                await self._playwright.stop()
        except Exception as e:
            logger.debug(f"Playwright stop error: {e}")

        for t in list(self._bg_tasks):
            if not t.done():
                t.cancel()
        self._bg_tasks.clear()
        self._page = None
        self._context = None
        self._cdp_browser = None
        self._attached_cdp = False
        self._playwright = None
        self._console_logs.clear()
        self._network_requests.clear()
        self._dialogs.clear()
        return {"success": True, "message": "Browser session closed successfully (persistent profile saved)."}
