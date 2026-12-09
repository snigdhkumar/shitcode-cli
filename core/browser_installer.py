"""On-demand & background installer for Playwright and Chromium in ShitCode CLI.
Installs Playwright browser binaries self-contained inside shitcode-cli/.browsers/
to keep the host system AppData/system directories 100% clean and portable.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

CLI_ROOT = Path(__file__).resolve().parent.parent
_DATA_DIR_ENV = os.environ.get("SHITCODE_DATA_DIR", "").strip()
_DATA_ROOT = Path(_DATA_DIR_ENV).resolve() if _DATA_DIR_ENV else CLI_ROOT
BROWSERS_DIR = _DATA_ROOT / ".browsers"

# Always ensure Playwright stores browsers in the self-contained CLI folder
if "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(BROWSERS_DIR)

_ACTIVE_PROC_LOCK = threading.Lock()
_ACTIVE_PROC: Optional[subprocess.Popen] = None
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _is_pid_alive(pid: int) -> bool:
    """Return True if process ID is currently alive on Windows or POSIX."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == STILL_ACTIVE
                return False
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def is_playwright_installed() -> bool:
    """Check if playwright Python package is importable."""
    try:
        import playwright
        return True
    except ImportError:
        return False


def get_playwright_browsers_dir() -> Path:
    """Return the self-contained browser directory inside shitcode-cli/.browsers/."""
    custom_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if custom_path:
        return Path(custom_path)
    return BROWSERS_DIR


def get_expected_chromium_revisions() -> Dict[str, str]:
    """Inspect Playwright's internal browsers.json to get exact required revisions."""
    if not is_playwright_installed():
        return {}
    try:
        import playwright
        pkg_dir = Path(playwright.__file__).parent
        for candidate in [
            pkg_dir / "driver" / "package" / "browsers.json",
            pkg_dir / "driver" / "browsers.json",
        ]:
            if candidate.exists():
                data = json.loads(candidate.read_text(encoding="utf-8"))
                revs: Dict[str, str] = {}
                for b in data.get("browsers", []):
                    name = b.get("name")
                    rev = b.get("revision")
                    if name in ("chromium", "chromium-headless-shell", "ffmpeg") and rev:
                        revs[name] = str(rev)
                return revs
    except Exception:
        pass
    return {}


def _has_completed_component(folder: Path, required_exe: Optional[str] = None) -> bool:
    if not folder.is_dir() or not (folder / "INSTALLATION_COMPLETE").is_file():
        return False
    if required_exe:
        return any(folder.rglob(required_exe))
    return True


def is_chromium_installed() -> bool:
    """Check if Chromium + companion binaries matching current Playwright version completed cleanly."""
    browsers_dir = get_playwright_browsers_dir()
    if not browsers_dir.exists():
        return False

    exe_name = "chrome.exe" if sys.platform == "win32" else "chrome"
    expected = get_expected_chromium_revisions()
    if expected:
        chromium_rev = expected.get("chromium")
        if chromium_rev and not _has_completed_component(browsers_dir / f"chromium-{chromium_rev}", exe_name):
            return False
        headless_rev = expected.get("chromium-headless-shell")
        if headless_rev and not _has_completed_component(browsers_dir / f"chromium_headless_shell-{headless_rev}"):
            return False
        ffmpeg_rev = expected.get("ffmpeg")
        if ffmpeg_rev and not _has_completed_component(browsers_dir / f"ffmpeg-{ffmpeg_rev}"):
            return False
        if chromium_rev:
            return True

    # Fallback heuristic if browsers.json was unreadable: require INSTALLATION_COMPLETE + binary
    has_chrome = any(_has_completed_component(f, exe_name) for f in browsers_dir.glob("chromium-*"))
    has_headless = any(_has_completed_component(f) for f in browsers_dir.glob("chromium_headless_shell-*"))
    return has_chrome and has_headless


def is_browser_downloading() -> bool:
    """Return True if Playwright Chromium is actively being downloaded by a live CLI or Desktop process."""
    marker = get_playwright_browsers_dir() / ".browser_downloading"
    if not marker.is_file():
        return False
    try:
        raw = marker.read_text(encoding="utf-8").strip()
        if raw.isdigit() and not _is_pid_alive(int(raw)):
            marker.unlink(missing_ok=True)
            return False
        age = time.time() - marker.stat().st_mtime
        if age > 1800:  # stale lock (>30 min)
            marker.unlink(missing_ok=True)
            return False
        return True
    except Exception:
        return False


def is_browser_ready() -> bool:
    """Return True if both playwright package and exact chromium executables are installed."""
    return is_playwright_installed() and is_chromium_installed()


def stop_active_browser_download() -> None:
    """Terminate any in-flight CLI browser installer subprocess and remove stale lock."""
    with _ACTIVE_PROC_LOCK:
        proc = _ACTIVE_PROC
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    try:
        marker = get_playwright_browsers_dir() / ".browser_downloading"
        if marker.is_file() and marker.read_text(encoding="utf-8").strip() == str(os.getpid()):
            marker.unlink(missing_ok=True)
    except Exception:
        pass


def ensure_browser_installed(
    interactive: bool = True,
    force: bool = False,
    wait_if_downloading: bool = False,
    on_progress: Optional[Callable[[str, int, int, int], None]] = None,
) -> Tuple[bool, str]:
    """Ensure playwright package and Chromium binaries are installed inside shitcode-cli/.browsers/.

    Args:
        interactive: Print terminal progress notices if True.
        force: Reinstall even if ready.
        wait_if_downloading: Wait for an already-active background download to finish instead of failing immediately.
        on_progress: Optional callback `(stage_title, overall_percent, component_idx, total_components)`.
    """
    global _ACTIVE_PROC
    browsers_dir = get_playwright_browsers_dir()
    browsers_dir.mkdir(parents=True, exist_ok=True)
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir)

    if not force and is_browser_ready():
        return True, "Browser engine is ready."

    if is_browser_downloading():
        if wait_if_downloading:
            deadline = time.time() + 300.0
            while time.time() < deadline and is_browser_downloading():
                if is_browser_ready():
                    return True, "Browser engine is ready."
                time.sleep(0.5)
            if is_browser_ready():
                return True, "Browser engine is ready."
        else:
            return False, "ShitCode browser is currently downloading. Please wait a moment and try again."

    marker = browsers_dir / ".browser_downloading"
    try:
        marker.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:
        pass

    def _emit(title: str, pct: int, idx: int, total: int) -> None:
        if on_progress:
            try:
                on_progress(title, pct, idx, total)
            except Exception:
                pass

    try:
        log_dir = _DATA_ROOT / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "browser_setup.log"

        is_win = sys.platform == "win32"
        total_components = 4 if is_win else 3
        stages = {
            "chromium": (1, 2, 58 if is_win else 60, f"Downloading Chromium browser (1/{total_components})"),
            "ffmpeg": (2, 58 if is_win else 60, 62 if is_win else 64, f"Downloading browser media codecs (2/{total_components})"),
            "headless": (3, 62 if is_win else 64, 95 if is_win else 97, f"Downloading Chromium headless shell (3/{total_components})"),
            "winldd": (4, 95, 97, f"Downloading Windows dependencies (4/{total_components})"),
            "extracting": (total_components, 97, 99, "Extracting & verifying browser files..."),
        }
        last_stage_key = "winldd" if is_win else "headless"

        if not is_playwright_installed():
            if interactive:
                print("  [*] Preparing browser engine...", flush=True)
            _emit("Preparing browser engine...", 1, 1, total_components)
            try:
                cmd = [sys.executable, "-m", "pip", "install", "--quiet", "--no-input", "--disable-pip-version-check", "playwright"]
                with open(log_file, "a", encoding="utf-8") as lf:
                    ret = subprocess.run(cmd, stdout=lf, stderr=lf).returncode
                if ret != 0:
                    return False, f"Failed to install browser engine package. See {log_file}."
                import importlib
                importlib.invalidate_caches()
            except Exception as e:
                from core.app_control import format_smart_app_control_help, is_smart_app_control_error
                if is_smart_app_control_error(e):
                    return False, format_smart_app_control_help("playwright")
                return False, f"Error installing browser engine package: {e}"

        if force or not is_chromium_installed():
            if interactive:
                print("  [*] Downloading Chromium browser engine (one-time setup)...", flush=True)
            stage_key = "chromium"
            max_pct = 2
            _emit(stages["chromium"][3], max_pct, 1, total_components)

            try:
                env = os.environ.copy()
                env["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir)
                env["PYTHONUNBUFFERED"] = "1"
                cmd = [sys.executable, "-m", "playwright", "install", "chromium"]

                proc = subprocess.Popen(
                    cmd,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
                with _ACTIVE_PROC_LOCK:
                    _ACTIVE_PROC = proc

                with open(log_file, "a", encoding="utf-8") as lf:
                    buf = ""
                    while True:
                        ch = proc.stdout.read(1) if proc.stdout else ""
                        if not ch and proc.poll() is not None:
                            break
                        if not ch:
                            continue
                        if ch in ("\r", "\n"):
                            line = _ANSI_RE.sub("", buf).strip()
                            buf = ""
                            if not line:
                                continue
                            lf.write(line + "\n")
                            lf.flush()

                            lower = line.lower()
                            if "headless" in lower and ("downloading" in lower or "chrome headless shell" in lower):
                                stage_key = "headless"
                                max_pct = max(max_pct, stages["headless"][1])
                            elif "downloading" in lower and ("chrome for testing" in lower or "chromium" in lower):
                                stage_key = "chromium"
                                max_pct = max(max_pct, stages["chromium"][1])
                            elif "downloading" in lower and "ffmpeg" in lower:
                                stage_key = "ffmpeg"
                                max_pct = max(max_pct, stages["ffmpeg"][1])
                            elif "downloading" in lower and "winldd" in lower:
                                stage_key = "winldd"
                                max_pct = max(max_pct, stages["winldd"][1])
                            elif "downloaded to" in lower:
                                idx, _s, end, _t = stages[stage_key]
                                max_pct = max(max_pct, end)
                                if stage_key == last_stage_key:
                                    stage_key = "extracting"
                            idx, start, end, title = stages[stage_key]
                            m = re.search(r"(\d{1,3})%", line)
                            if m:
                                comp_pct = min(100, max(0, int(m.group(1))))
                                mapped = int(round(start + (comp_pct / 100.0) * (end - start)))
                                max_pct = min(99, max(max_pct, mapped))
                                if comp_pct >= 100 and stage_key == last_stage_key:
                                    stage_key = "extracting"
                                    idx, _s, _e, title = stages["extracting"]
                                    max_pct = max(max_pct, 98)
                            _emit(title, max_pct, idx, total_components)
                        else:
                            buf += ch
                    if buf.strip():
                        rem = _ANSI_RE.sub("", buf).strip()
                        if rem:
                            lf.write(rem + "\n")
                            lf.flush()

                ret = proc.wait()
                with _ACTIVE_PROC_LOCK:
                    _ACTIVE_PROC = None
                if ret != 0 or not is_chromium_installed():
                    return False, f"Failed to download Chromium. See {log_file}."
            except Exception as e:
                with _ACTIVE_PROC_LOCK:
                    _ACTIVE_PROC = None
                from core.app_control import format_smart_app_control_help, is_smart_app_control_error
                if is_smart_app_control_error(e):
                    return False, format_smart_app_control_help("chromium")
                return False, f"Error downloading Chromium: {e}"

        _emit("ShitCode browser ready", 100, total_components, total_components)
        return True, f"Chromium browser engine ready in {browsers_dir}."
    finally:
        with _ACTIVE_PROC_LOCK:
            _ACTIVE_PROC = None
        try:
            marker.unlink(missing_ok=True)
        except Exception:
            pass

