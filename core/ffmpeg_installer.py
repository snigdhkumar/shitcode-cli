"""On-demand lazy installer for FFmpeg in ShitCode CLI.
Ensures a static universal FFmpeg binary is available on Windows and Linux
without requiring manual user installation or external package managers.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple

CLI_ROOT = Path(__file__).resolve().parent.parent
_DATA_DIR_ENV = os.environ.get("SHITCODE_DATA_DIR", "").strip()
DATA_DIR = Path(_DATA_DIR_ENV).resolve() if _DATA_DIR_ENV else CLI_ROOT
BIN_DIR = DATA_DIR / ".bin"
FFMPEG_DIR = BIN_DIR / "ffmpeg"


def get_existing_ffmpeg_path() -> Optional[str]:
    """Check if FFmpeg executable exists on system PATH, Playwright .browsers, local CLI bin, or imageio-ffmpeg."""
    # 1. System PATH
    sys_path = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
    if sys_path:
        return sys_path

    # 2. Local self-contained CLI bin directory
    bin_exe = FFMPEG_DIR / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    if bin_exe.is_file() and os.access(str(bin_exe), os.X_OK):
        return str(bin_exe)

    # 3. Playwright's bundled static FFmpeg inside .browsers/ffmpeg-*/ (zero extra download!)
    try:
        from core.browser_installer import get_playwright_browsers_dir
        bdir = get_playwright_browsers_dir()
        if bdir.exists():
            patterns = ("ffmpeg-*/ffmpeg-win64.exe", "ffmpeg-*/**/ffmpeg*.exe") if sys.platform == "win32" else ("ffmpeg-*/ffmpeg-linux*", "ffmpeg-*/**/ffmpeg")
            for pat in patterns:
                for cand in sorted(bdir.glob(pat), reverse=True):
                    if cand.is_file() and os.access(str(cand), os.X_OK):
                        return str(cand)
    except Exception:
        pass

    # 4. imageio-ffmpeg Python wheel package (if already installed)
    try:
        import imageio_ffmpeg
        pkg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        if pkg_exe and Path(pkg_exe).is_file():
            return str(pkg_exe)
    except Exception:
        pass

    return None


def is_ffmpeg_ready() -> bool:
    """Return True if a working FFmpeg binary is found."""
    exe = get_existing_ffmpeg_path()
    if not exe:
        return False
    try:
        proc = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=5)
        return proc.returncode == 0
    except Exception:
        return False


def ensure_ffmpeg_installed() -> Tuple[bool, str, bool]:
    """Ensure FFmpeg is installed and runnable on the local machine.
    
    Returns:
        (success: bool, path_or_error: str, was_freshly_installed: bool)
    """
    existing = get_existing_ffmpeg_path()
    if existing:
        try:
            proc = subprocess.run([existing, "-version"], capture_output=True, text=True, timeout=5)
            if proc.returncode == 0:
                return True, existing, False
        except Exception as run_err:
            from core.app_control import format_smart_app_control_help, is_smart_app_control_error
            if is_smart_app_control_error(run_err):
                return False, format_smart_app_control_help("ffmpeg.exe"), False
            return False, f"FFmpeg binary could not run ({existing}): {run_err}", False

    print(f"\n{'='*64}", flush=True)
    print("  [*] ShitCode Video Engine: Initializing Universal FFmpeg Setup", flush=True)
    print("  [*] Downloading on-demand static FFmpeg binaries (Windows/Linux)...", flush=True)
    print(f"{'='*64}\n", flush=True)

    # 1. Install imageio-ffmpeg package (contains precompiled static binaries for all OS)
    print("  -> Provisioning universal static FFmpeg binary...", flush=True)
    try:
        cmd = [sys.executable, "-m", "pip", "install", "-q", "imageio-ffmpeg"]
        proc = subprocess.Popen(cmd)
        ret = proc.wait()
        if ret == 0:
            import imageio_ffmpeg
            exe = imageio_ffmpeg.get_ffmpeg_exe()
            if exe and Path(exe).is_file():
                try:
                    test_proc = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=5)
                    if test_proc.returncode != 0:
                        pass
                except Exception as run_err:
                    from core.app_control import format_smart_app_control_help, is_smart_app_control_error
                    if is_smart_app_control_error(run_err):
                        return False, format_smart_app_control_help("ffmpeg.exe"), False
                # Make a convenient link/copy in shitcode-cli/.bin/ffmpeg/
                try:
                    FFMPEG_DIR.mkdir(parents=True, exist_ok=True)
                    dest = FFMPEG_DIR / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
                    if not dest.exists():
                        shutil.copy2(exe, dest)
                        if sys.platform != "win32":
                            dest.chmod(0o755)
                        exe = str(dest)
                except Exception:
                    pass

                print(f"[OK] FFmpeg video engine ready: {exe}\n", flush=True)
                return True, exe, True
    except Exception as e:
        print(f"  [!] Pip installation notice: {e}", flush=True)

    # Re-check if it became available
    re_check = get_existing_ffmpeg_path()
    if re_check:
        print(f"[OK] FFmpeg video engine ready: {re_check}\n", flush=True)
        return True, re_check, True

    return False, "Failed to provision FFmpeg binary automatically. Please install FFmpeg on your system PATH.", False
