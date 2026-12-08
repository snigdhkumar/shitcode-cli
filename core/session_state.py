"""Active Session Context & Caller-Switch Auto-Bootstrap Manager for ShitCode Beta CLI.
Manages bounded CONTEXT.md (AI-owned) and HISTORY.md (App-owned) inside the active
Electron session folder, and detects cross-AI caller_id transitions automatically.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, Optional

MAX_CONTEXT_CHARS = 0
MAX_HISTORY_CHARS = 0
_AUTO_BOOTSTRAP_ENABLED = True
_FORCE_INJECT_NEXT = False

_LOCK = threading.Lock()
_ACTIVE_SESSION_ID: Optional[str] = None
_ACTIVE_SESSION_DIR: Optional[Path] = None
_ACTIVE_WORKSPACE_DIR: Optional[str] = None
_LAST_CALLER_ID: Optional[str] = None


def configure_session_options(
    max_context_chars: Optional[int] = None,
    auto_bootstrap: Optional[bool] = None,
) -> Dict[str, Any]:
    """Update runtime context cap (0 = unlimited) and cross-AI auto-bootstrap flag."""
    global MAX_CONTEXT_CHARS, _AUTO_BOOTSTRAP_ENABLED
    with _LOCK:
        if max_context_chars is not None:
            try:
                val = int(max_context_chars)
                MAX_CONTEXT_CHARS = 0 if val <= 0 else val
            except (ValueError, TypeError):
                pass
        if auto_bootstrap is not None:
            _AUTO_BOOTSTRAP_ENABLED = bool(auto_bootstrap)
        return {
            "max_context_chars": MAX_CONTEXT_CHARS,
            "auto_bootstrap": _AUTO_BOOTSTRAP_ENABLED,
        }


def set_active_session(
    session_id: Optional[str],
    session_dir: Optional[str],
    workspace_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Bind shitcode-cli to the active Electron session folder and workspace live."""
    global _ACTIVE_SESSION_ID, _ACTIVE_SESSION_DIR, _ACTIVE_WORKSPACE_DIR, _LAST_CALLER_ID
    with _LOCK:
        changed = (
            session_id != _ACTIVE_SESSION_ID
            or (Path(session_dir).resolve() if session_dir else None) != _ACTIVE_SESSION_DIR
        )
        _ACTIVE_SESSION_ID = session_id or None
        if session_dir:
            p = Path(session_dir).resolve()
            p.mkdir(parents=True, exist_ok=True)
            _ACTIVE_SESSION_DIR = p
        else:
            _ACTIVE_SESSION_DIR = None

        if workspace_dir:
            wp = Path(workspace_dir).resolve()
            if wp.is_dir():
                _ACTIVE_WORKSPACE_DIR = str(wp)
                try:
                    os.chdir(str(wp))
                except Exception:
                    pass
                try:
                    from tools.terminal.shell import set_workdir
                    set_workdir(str(wp))
                except Exception:
                    pass
        elif not _ACTIVE_WORKSPACE_DIR:
            _ACTIVE_WORKSPACE_DIR = os.getcwd()

        # Reset caller tracking on session switch so next tool call auto-bootstraps
        if changed:
            _LAST_CALLER_ID = None

        return {
            "session_id": _ACTIVE_SESSION_ID,
            "session_dir": str(_ACTIVE_SESSION_DIR) if _ACTIVE_SESSION_DIR else None,
            "workspace_dir": _ACTIVE_WORKSPACE_DIR or os.getcwd(),
        }


def get_active_session_info() -> Dict[str, Any]:
    with _LOCK:
        return {
            "session_id": _ACTIVE_SESSION_ID,
            "session_dir": str(_ACTIVE_SESSION_DIR) if _ACTIVE_SESSION_DIR else None,
            "workspace_dir": _ACTIVE_WORKSPACE_DIR or os.getcwd(),
            "last_caller_id": _LAST_CALLER_ID,
        }


def _resolve_session_dir() -> Path:
    with _LOCK:
        if _ACTIVE_SESSION_DIR is not None:
            _ACTIVE_SESSION_DIR.mkdir(parents=True, exist_ok=True)
            return _ACTIVE_SESSION_DIR
        ws = _ACTIVE_WORKSPACE_DIR or os.getcwd()
    # Standalone CLI fallback: workspace-keyed folder inside the shitcode-cli folder
    # (<shitcode-cli>/.shitcode/workspaces/<hash>/) so git status in the user's project
    # stays 100% clean and all CLI state stays self-contained inside shitcode-cli.
    norm_ws = str(Path(ws).resolve())
    if os.name == "nt":
        norm_ws = norm_ws.lower()
    ws_hash = hashlib.sha1(norm_ws.encode("utf-8")).hexdigest()[:12]
    cli_root = Path(__file__).resolve().parent.parent
    data_root = Path(os.environ.get("SHITCODE_DATA_DIR", str(cli_root))).resolve()
    fallback = data_root / ".shitcode" / "workspaces" / ws_hash
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _read_file_safe(path: Path, cap: int) -> str:
    try:
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            return text[:cap]
    except Exception:
        pass
    return ""


def _parse_sections(md: str) -> Dict[str, str]:
    sections: Dict[str, str] = {}
    current_key: Optional[str] = None
    buf: list[str] = []
    key_map = {
        "goal": "goal",
        "decisions": "decisions",
        "key decisions": "decisions",
        "blockers": "blockers",
        "next step": "next_step",
        "next steps": "next_step",
    }
    for line in md.splitlines():
        m = re.match(r"^##\s+(.+)$", line.strip())
        if m:
            if current_key is not None:
                sections[current_key] = "\n".join(buf).strip()
            heading = m.group(1).strip().lower()
            current_key = key_map.get(heading)
            buf = []
        elif current_key is not None:
            buf.append(line)
    if current_key is not None:
        sections[current_key] = "\n".join(buf).strip()
    return sections


def _render_sections(sections: Dict[str, str]) -> str:
    ordered = [
        ("Goal", sections.get("goal", "")),
        ("Decisions", sections.get("decisions", "")),
        ("Blockers", sections.get("blockers", "")),
        ("Next Step", sections.get("next_step", "")),
    ]
    parts = ["# Session Context"]
    for title, body in ordered:
        if body and body.strip():
            parts.append(f"\n## {title}\n{body.strip()}")
    return "\n".join(parts).strip() + "\n"


def read_session_context() -> Dict[str, Any]:
    sdir = _resolve_session_dir()
    ctx_path = sdir / "CONTEXT.md"
    hist_path = sdir / "HISTORY.md"
    info = get_active_session_info()
    ctx = _read_file_safe(ctx_path, MAX_CONTEXT_CHARS if MAX_CONTEXT_CHARS > 0 else 500000)
    hist = _read_file_safe(hist_path, MAX_HISTORY_CHARS if MAX_HISTORY_CHARS > 0 else 500000)
    return {
        "session_id": info["session_id"] or "default",
        "workspace_dir": info["workspace_dir"],
        "context_md": ctx or "(No CONTEXT.md written yet.)",
        "history_md": hist or "(No HISTORY.md recorded yet.)",
        "context_chars": len(ctx),
        "max_context_chars": MAX_CONTEXT_CHARS,
    }


def update_session_context(
    goal: Optional[str] = None,
    decisions: Optional[str] = None,
    blockers: Optional[str] = None,
    next_step: Optional[str] = None,
) -> Dict[str, Any]:
    sdir = _resolve_session_dir()
    ctx_path = sdir / "CONTEXT.md"
    existing = _read_file_safe(ctx_path, (MAX_CONTEXT_CHARS * 2) if MAX_CONTEXT_CHARS > 0 else 500000)
    sections = _parse_sections(existing) if existing else {}

    updates = {
        "goal": goal,
        "decisions": decisions,
        "blockers": blockers,
        "next_step": next_step,
    }
    for k, v in updates.items():
        if v is not None:
            sections[k] = str(v).strip()

    rendered = _render_sections(sections)
    warning = ""
    if MAX_CONTEXT_CHARS > 0 and len(rendered) > MAX_CONTEXT_CHARS:
        rendered = rendered[:MAX_CONTEXT_CHARS].rstrip() + "\n"
        warning = f"Warning: CONTEXT.md exceeded {MAX_CONTEXT_CHARS} chars and was truncated. Keep entries concise."

    with _LOCK:
        tmp_path = ctx_path.with_name(f".{ctx_path.name}.{os.getpid()}.tmp")
        tmp_path.write_text(rendered, encoding="utf-8")
        os.replace(tmp_path, ctx_path)
    return {
        "ok": True,
        "session_id": get_active_session_info()["session_id"] or "default",
        "context_chars": len(rendered),
        "max_context_chars": MAX_CONTEXT_CHARS,
        "warning": warning or None,
        "context_md": rendered,
    }


def replace_session_context(content: str) -> Dict[str, Any]:
    sdir = _resolve_session_dir()
    ctx_path = sdir / "CONTEXT.md"
    clean = str(content or "").strip() + "\n"
    warning = ""
    if MAX_CONTEXT_CHARS > 0 and len(clean) > MAX_CONTEXT_CHARS:
        clean = clean[:MAX_CONTEXT_CHARS].rstrip() + "\n"
        warning = f"Warning: CONTEXT.md exceeded {MAX_CONTEXT_CHARS} chars and was truncated. Keep entries concise."

    with _LOCK:
        tmp_path = ctx_path.with_name(f".{ctx_path.name}.{os.getpid()}.tmp")
        tmp_path.write_text(clean, encoding="utf-8")
        os.replace(tmp_path, ctx_path)
    return {
        "ok": True,
        "session_id": get_active_session_info()["session_id"] or "default",
        "context_chars": len(clean),
        "max_context_chars": MAX_CONTEXT_CHARS,
        "warning": warning or None,
        "context_md": clean,
    }


def arm_context_injection(armed: bool = True) -> bool:
    """Arm or disarm one-shot context & history injection on the very next tool call."""
    global _FORCE_INJECT_NEXT
    with _LOCK:
        _FORCE_INJECT_NEXT = bool(armed)
        return _FORCE_INJECT_NEXT


def is_context_injection_armed() -> bool:
    with _LOCK:
        return _FORCE_INJECT_NEXT


def maybe_build_bootstrap_context_with_meta(
    caller_id: Optional[str],
    tool_name: str,
) -> tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Detect AI client/provider switches (desktop or mobile) via caller_id, or honor a
    manual one-shot injection request. Returns (bootstrap_text, metadata) when triggered.
    """
    global _LAST_CALLER_ID, _FORCE_INJECT_NEXT
    with _LOCK:
        has_session = _ACTIVE_SESSION_DIR is not None
        forced = _FORCE_INJECT_NEXT
        prev_caller = _LAST_CALLER_ID
        changed = bool(caller_id) and (caller_id != _LAST_CALLER_ID)
        if caller_id and changed:
            _LAST_CALLER_ID = caller_id

        reason: Optional[str] = None
        if forced and tool_name != "session_context":
            _FORCE_INJECT_NEXT = False
            reason = "manual"
        elif (
            has_session
            and _AUTO_BOOTSTRAP_ENABLED
            and changed
            and tool_name != "session_context"
        ):
            reason = "platform_changed"

        if not reason:
            return (None, None)

    snap = read_session_context()
    lines = [
        "\n\n<active_session_context>",
        f"Session ID: {snap['session_id']}",
        f"Active Workspace: {snap['workspace_dir']}",
        "",
        "--- CONTEXT.md ---",
        snap["context_md"],
        "",
        "--- HISTORY.md ---",
        snap["history_md"],
        "",
        "Note: After completing a meaningful milestone or decision, update CONTEXT.md concisely via session_context(action='update', ...).",
        "</active_session_context>",
    ]
    meta: Dict[str, Any] = {
        "reason": reason,
        "caller_id": caller_id or "",
        "previous_caller_id": prev_caller or "",
        "tool": tool_name,
        "session_id": snap["session_id"],
        "context_chars": snap["context_chars"],
        "history_chars": len(snap["history_md"]),
    }
    return ("\n".join(lines), meta)


def maybe_build_bootstrap_context(caller_id: Optional[str], tool_name: str) -> Optional[str]:
    """Backwards-compatible wrapper returning only the <active_session_context> text."""
    text, _meta = maybe_build_bootstrap_context_with_meta(caller_id, tool_name)
    return text
