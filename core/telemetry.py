"""Privacy-preserving client telemetry helper for ShitCode CLI and ShitCode Desktop.
Collects only non-PII platform/app metadata (app_type, version, os_release, arch, install_method)
and respects telemetry_enabled opt-out. Never sends workspace paths, files, commands, or secrets.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import socket
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

from core.config import ROOT_DIR, load_config


def _get_client_version() -> str:
    try:
        vfile = ROOT_DIR / "version.json"
        if vfile.is_file():
            return str(json.loads(vfile.read_text(encoding="utf-8")).get("version") or "1.8.2")
    except Exception:
        pass
    return "1.8.3"


def is_telemetry_enabled() -> bool:
    env_flag = os.environ.get("SHITCODE_TELEMETRY_ENABLED", "").strip()
    if env_flag == "0":
        return False
    if env_flag == "1":
        return True
    try:
        cfg = load_config()
        return cfg.get("telemetry_enabled", True) is not False
    except Exception:
        return True


def _detect_app_type(tui_mode: bool = False) -> str:
    env_app = os.environ.get("SHITCODE_APP_TYPE", "").strip().lower()
    if env_app in ("desktop", "cli_tui", "cli_classic"):
        return env_app
    if "--ipc-stdio" in sys.argv:
        return "desktop"
    return "cli_tui"


def _detect_install_method() -> str:
    env_inst = os.environ.get("SHITCODE_INSTALL_METHOD", "").strip().lower()
    if env_inst:
        return env_inst[:32]
    if sys.platform == "win32":
        if (ROOT_DIR / "bin" / "shitcode.cmd").is_file():
            return "cli_ps1"
        return "manual"
    local_bin = Path.home() / ".local" / "bin" / "shitcode"
    if local_bin.is_symlink() or local_bin.is_file():
        return "cli_sh"
    return "manual"


def _detect_os_release() -> str:
    if sys.platform == "win32":
        try:
            ver = sys.getwindowsversion()
            if ver.major == 10 and ver.build >= 22000:
                return "Windows 11"
            return f"Windows {ver.major}"
        except Exception:
            return f"Windows {platform.release()}"
    try:
        os_rel = Path("/etc/os-release")
        if os_rel.is_file():
            for line in os_rel.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("PRETTY_NAME="):
                    return line.split("=", 1)[1].strip().strip('"')[:64]
    except Exception:
        pass
    return f"Linux {platform.release()}"[:64]


def _detect_arch() -> str:
    m = (platform.machine() or "").lower()
    if m in ("amd64", "x86_64", "x64"):
        return "x64"
    if m in ("arm64", "aarch64"):
        return "arm64"
    return m[:32] or "unknown"


def _device_fingerprint() -> str:
    raw = f"{socket.gethostname()}|{sys.platform}|{_detect_arch()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def build_client_profile(tui_mode: bool = False) -> Dict[str, str]:
    app_type = _detect_app_type(tui_mode=tui_mode)
    version = (os.environ.get("SHITCODE_APP_VERSION") or "").strip() or _get_client_version()
    os_type = "windows" if sys.platform == "win32" else "linux"
    if not is_telemetry_enabled():
        return {
            "telemetry": "0",
            "app_type": app_type,
            "os_type": os_type,
        }
    return {
        "telemetry": "1",
        "app_type": app_type,
        "version": version[:32],
        "os_type": os_type,
        "os_release": _detect_os_release()[:64],
        "arch": _detect_arch()[:32],
        "install_method": _detect_install_method()[:32],
        "fp": _device_fingerprint(),
    }


def append_ws_telemetry_params(base_ws_url: str, tui_mode: bool = False) -> str:
    prof = build_client_profile(tui_mode=tui_mode)
    if prof.get("telemetry") == "0":
        return f"{base_ws_url}&telemetry=0"
    parts = [
        f"app_type={urllib.parse.quote(prof['app_type'])}",
        f"version={urllib.parse.quote(prof['version'])}",
        f"os_release={urllib.parse.quote(prof['os_release'])}",
        f"arch={urllib.parse.quote(prof['arch'])}",
        f"install_method={urllib.parse.quote(prof['install_method'])}",
        f"fp={urllib.parse.quote(prof['fp'])}",
        "telemetry=1",
    ]
    return f"{base_ws_url}&" + "&".join(parts)


def emit_lifecycle_telemetry(
    event_type: str,
    tui_mode: bool = False,
    error_code: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    token: Optional[str] = None,
) -> None:
    """Fire-and-forget append-only telemetry POST to /api/telemetry (non-blocking, best-effort)."""
    if not is_telemetry_enabled():
        return
    try:
        prof = build_client_profile(tui_mode=tui_mode)
        ws_url = os.environ.get("SHITCODE_BACKEND_URL") or "wss://api.shitcode.in/ws/client"
        http_base = ws_url.replace("wss://", "https://").replace("ws://", "http://").split("/ws/", 1)[0].rstrip("/")
        payload: Dict[str, Any] = {
            "event_type": event_type,
            "app_type": prof["app_type"],
            "os_type": prof["os_type"],
            "client_version": prof.get("version"),
            "os_release": prof.get("os_release"),
            "arch": prof.get("arch"),
            "install_method": prof.get("install_method"),
            "device_fingerprint": prof.get("fp"),
        }
        if error_code:
            payload["error_code"] = str(error_code)[:32]
        if metadata:
            payload["metadata"] = metadata

        headers = {"Content-Type": "application/json", "User-Agent": f"ShitCode-CLI/{_get_client_version()}"}
        if token and token.startswith("sc_client_"):
            headers["Authorization"] = f"Bearer {token}"

        req = urllib.request.Request(
            f"{http_base}/api/telemetry",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        urllib.request.urlopen(req, timeout=2.5)
    except Exception:
        pass
