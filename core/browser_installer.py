"""On-demand lazy installer for Playwright and Chromium in ShitCode CLI.
Installs Playwright browser binaries self-contained inside shitcode-cli/.browsers/
to keep the host system AppData/system directories 100% clean and portable.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, Optional, Tuple

CLI_ROOT = Path(__file__).resolve().parent.parent
_DATA_DIR_ENV = os.environ.get("SHITCODE_DATA_DIR", "").strip()
_DATA_ROOT = Path(_DATA_DIR_ENV).resolve() if _DATA_DIR_ENV else CLI_ROOT
BROWSERS_DIR = _DATA_ROOT / ".browsers"

# Always ensure Playwright stores browsers in the self-contained CLI folder
if "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(BROWSERS_DIR)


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
                    if name in ("chromium", "chromium-headless-shell") and rev:
                        revs[name] = str(rev)
                return revs
    except Exception:
        pass
    return {}


def is_chromium_installed() -> bool:
    """Check if Chromium binaries matching current Playwright version exist in CLI .browsers."""
    browsers_dir = get_playwright_browsers_dir()
    if not browsers_dir.exists():
        return False

    expected = get_expected_chromium_revisions()
    if expected:
        chromium_rev = expected.get("chromium")
        if chromium_rev:
            folder = browsers_dir / f"chromium-{chromium_rev}"
            if not folder.exists():
                return False
            if not (folder / "INSTALLATION_COMPLETE").exists():
                has_exe = any(folder.rglob("chrome.exe")) if sys.platform == "win32" else any(folder.rglob("chrome"))
                if not has_exe:
                    return False
            return True

    # Fallback heuristic if browsers.json was unreadable
    for folder in browsers_dir.glob("chromium-*"):
        if (folder / "INSTALLATION_COMPLETE").exists():
            return True
        if sys.platform == "win32":
            if any(folder.rglob("chrome.exe")):
                return True
        else:
            if any(folder.rglob("chrome")):
                return True
    return False


def is_browser_downloading() -> bool:
    """Return True if Playwright Chromium is currently being downloaded by CLI or Desktop App."""
    import time
    marker = get_playwright_browsers_dir() / ".browser_downloading"
    if not marker.is_file():
        return False
    try:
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


def ensure_browser_installed(interactive: bool = True, force: bool = False) -> Tuple[bool, str]:
    """Ensure playwright package and Chromium binaries are installed inside shitcode-cli/.browsers/.
    
    Streams live progress bars directly to the user's terminal window.
    """
    browsers_dir = get_playwright_browsers_dir()
    browsers_dir.mkdir(parents=True, exist_ok=True)
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir)

    if not force and is_browser_ready():
        return True, "Browser engine is ready."

    if is_browser_downloading():
        return False, "ShitCode browser is currently downloading. Please wait a moment and try again."

    marker = browsers_dir / ".browser_downloading"
    try:
        marker.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:
        pass

    try:
        log_dir = _DATA_ROOT / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "browser_setup.log"

        if not is_playwright_installed():
            if interactive:
                print("  [*] Preparing browser engine...", flush=True)
            try:
                cmd = [sys.executable, "-m", "pip", "install", "--quiet", "--no-input", "--disable-pip-version-check", "playwright"]
                with open(log_file, "a", encoding="utf-8") as lf:
                    ret = subprocess.run(cmd, stdout=lf, stderr=lf).returncode
                if ret != 0:
                    return False, f"Failed to install browser engine package. See {log_file}."
            except Exception as e:
                from core.app_control import format_smart_app_control_help, is_smart_app_control_error
                if is_smart_app_control_error(e):
                    return False, format_smart_app_control_help("playwright")
                return False, f"Error installing browser engine package: {e}"

        if force or not is_chromium_installed():
            if interactive:
                print("  [*] Downloading Chromium browser engine (one-time setup)...", flush=True)
            try:
                env = os.environ.copy()
                env["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir)
                cmd = [sys.executable, "-m", "playwright", "install", "chromium", "chromium-headless-shell"]
                with open(log_file, "a", encoding="utf-8") as lf:
                    ret = subprocess.run(cmd, env=env, stdout=lf, stderr=lf).returncode
                if ret != 0:
                    cmd_fallback = [sys.executable, "-m", "playwright", "install", "chromium"]
                    with open(log_file, "a", encoding="utf-8") as lf:
                        ret = subprocess.run(cmd_fallback, env=env, stdout=lf, stderr=lf).returncode
                    if ret != 0:
                        return False, f"Failed to download Chromium. See {log_file}."
            except Exception as e:
                from core.app_control import format_smart_app_control_help, is_smart_app_control_error
                if is_smart_app_control_error(e):
                    return False, format_smart_app_control_help("chromium")
                return False, f"Error downloading Chromium: {e}"

        return True, f"Chromium browser engine ready in {browsers_dir}."
    finally:
        try:
            marker.unlink(missing_ok=True)
        except Exception:
            pass
