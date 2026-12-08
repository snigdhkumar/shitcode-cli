"""Configuration management for ShitCode CLI"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

_CONFIG_LOCK = threading.RLock()

logger = logging.getLogger("shitcode.config")

ROOT_DIR = Path(__file__).resolve().parent.parent
_DATA_DIR_ENV = os.environ.get("SHITCODE_DATA_DIR", "").strip()
DATA_DIR = Path(_DATA_DIR_ENV).resolve() if _DATA_DIR_ENV else ROOT_DIR
_CONFIG_PATH_ENV = os.environ.get("SHITCODE_CONFIG_PATH", "").strip()
CONFIG_FILE = Path(_CONFIG_PATH_ENV).resolve() if _CONFIG_PATH_ENV else (DATA_DIR / "config.json")


def get_fallback_workspace() -> str:
    """Return a clean user workspace path outside of the client source directory."""
    projects_dir = Path.home() / "Projects"
    if projects_dir.exists():
        return str(projects_dir)
    return str(Path.home())


DEFAULT_CONFIG: Dict[str, Any] = {
    "client_token": "",
    "device_token": "",
    "workspace_dir": "",
    "ask_permission": False,
    "tool_policy": "auto",  # auto | workspace_only | ask_everytime
    "tool_permissions": {},  # { tool_name: "allow" | "ask" | "disallow" }
    "ask_on_readonly": False,
    "default_timeout": 120,
    "auto_bootstrap": True,
    "auto_update": True,
    "telemetry_enabled": True,
    "max_context_chars": 0,
    "terminal": {
        "timeout": 120,
        "default_shell": "auto",  # auto, powershell, cmd, bash
    },
    "scraping": {
        "char_limit": 50000,
    },
}


def is_internal_client_path(path: str | Path) -> bool:
    """Check if a given path is the ShitCode client source folder itself."""
    try:
        resolved = Path(path).resolve()
        client_root = ROOT_DIR.resolve()
        # Direct match or subfolder of client
        if resolved == client_root or client_root in resolved.parents:
            return True
        # Check for signature files of client directory
        if (resolved / "shitcode_client.py").exists() and (resolved / "tools").is_dir():
            return True
    except Exception:
        pass
    return False


def load_config() -> Dict[str, Any]:
    """Load configuration from config.json, falling back to defaults."""
    with _CONFIG_LOCK:
        if not CONFIG_FILE.exists():
            fresh = copy.deepcopy(DEFAULT_CONFIG)
            save_config(fresh)
            return fresh
        last_err: Optional[Exception] = None
        for attempt in range(3):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                merged = copy.deepcopy(DEFAULT_CONFIG)
                if isinstance(data, dict):
                    merged.update(data)
                c_tok = merged.get("client_token") or merged.get("device_token") or ""
                merged["client_token"] = c_tok
                merged["device_token"] = c_tok
                return merged
            except FileNotFoundError:
                fresh = copy.deepcopy(DEFAULT_CONFIG)
                save_config(fresh)
                return fresh
            except Exception as e:
                last_err = e
                if attempt < 2:
                    time.sleep(0.05)
        logger.warning(f"Failed to read {CONFIG_FILE}: {last_err}, using in-memory defaults without overwriting.")
        return copy.deepcopy(DEFAULT_CONFIG)


def save_config(cfg: Dict[str, Any]) -> None:
    """Atomically save configuration dictionary to config.json."""
    with _CONFIG_LOCK:
        try:
            CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp_file = CONFIG_FILE.with_name(f".{CONFIG_FILE.name}.{os.getpid()}.tmp")
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
                f.write("\n")
            os.replace(tmp_file, CONFIG_FILE)
        except Exception as e:
            logger.error(f"Failed to save {CONFIG_FILE}: {e}")


def reset_device_token() -> None:
    """Clear saved client token from config.json."""
    cfg = load_config()
    cfg["client_token"] = ""
    cfg["device_token"] = ""
    save_config(cfg)


reset_client_token = reset_device_token


def set_device_token(new_token: str) -> None:
    """Persist client token into config.json."""
    cfg = load_config()
    tok_clean = str(new_token).strip()
    cfg["client_token"] = tok_clean
    cfg["device_token"] = tok_clean
    save_config(cfg)


set_client_token = set_device_token


def set_workspace_dir(new_path: str) -> None:
    """Persist new workspace directory into config.json."""
    cfg = load_config()
    cfg["workspace_dir"] = str(Path(new_path).resolve())
    save_config(cfg)


def set_ask_permission(enabled: bool) -> None:
    """Persist ask_permission setting into config.json."""
    cfg = load_config()
    cfg["ask_permission"] = bool(enabled)
    cfg["tool_policy"] = "ask_everytime" if enabled else "auto"
    save_config(cfg)


def set_tool_policy(policy: str) -> str:
    """Persist 4-tier tool_policy ('auto' | 'workspace_only' | 'ask_everytime' | 'custom')."""
    clean = str(policy or "auto").strip().lower()
    if clean not in ("auto", "workspace_only", "ask_everytime", "custom"):
        clean = "auto"
    cfg = load_config()
    cfg["tool_policy"] = clean
    cfg["ask_permission"] = (clean == "ask_everytime")
    save_config(cfg)
    return clean


def get_auto_update() -> bool:
    """Return whether automatic CLI updates are enabled in config.json (default True)."""
    cfg = load_config()
    val = cfg.get("auto_update", True)
    return True if val is None else bool(val)


def set_auto_update(enabled: bool) -> bool:
    """Persist auto_update preference in config.json."""
    cfg = load_config()
    cfg["auto_update"] = bool(enabled)
    save_config(cfg)
    return bool(enabled)
