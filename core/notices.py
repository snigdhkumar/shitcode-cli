"""Remote broadcast notice fetcher for ShitCode CLI.

Fetches notice.json from shitcode.in (hosted in ShitCode Landing/public/notice.json).
When enabled=true and target matches 'all' or 'cli', surfaces the notice until dismissed by id.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Dict, Optional

from core.config import load_config, save_config

_SC_HOST = "shitcode." + "in"
_RAW_GH_HOST = "raw.githubusercontent." + "com"
NOTICE_URL = f"https://{_RAW_GH_HOST}/snigdhkumar/shitcode-cli/main/notice.json"
ISSUES_URL = f"https://{_SC_HOST}/issues"
CHANGELOG_URL = f"https://{_SC_HOST}/changelog/"


def get_dismissed_notice_ids() -> list[str]:
    cfg = load_config()
    raw = cfg.get("dismissed_notice_ids")
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    return []


def dismiss_notice_id(notice_id: str) -> None:
    clean = str(notice_id or "").strip()
    if not clean:
        return
    cfg = load_config()
    ids = get_dismissed_notice_ids()
    if clean not in ids:
        ids.append(clean)
        cfg["dismissed_notice_ids"] = ids[-50:]
        save_config(cfg)


def fetch_active_notice(app_target: str = "cli", timeout: float = 3.0) -> Optional[Dict[str, Any]]:
    """Fetch remote notice.json and return normalized notice dict if active and not dismissed."""
    try:
        from core.config import CLIENT_VERSION
        req = urllib.request.Request(
            NOTICE_URL,
            headers={"User-Agent": f"ShitCode-CLI/{CLIENT_VERSION}", "Cache-Control": "no-cache"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None

    if not isinstance(data, dict) or not data.get("enabled"):
        return None

    target = str(data.get("target") or "all").strip().lower()
    if target not in ("all", app_target.lower()):
        return None

    notice_id = str(data.get("id") or "").strip()
    message = str(data.get("message") or "").strip()
    title = str(data.get("title") or "").strip()
    if not message and not title:
        return None

    if notice_id and notice_id in get_dismissed_notice_ids():
        return None

    level = str(data.get("level") or "info").strip().lower()
    if level not in ("info", "warning", "error"):
        level = "info"

    return {
        "id": notice_id or "default",
        "level": level,
        "target": target,
        "title": title,
        "message": message,
        "url": str(data.get("url") or "").strip(),
        "url_label": str(data.get("url_label") or "Learn more").strip(),
    }
