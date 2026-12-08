"""Persistent Multi-Session Store for ShitCode Standalone CLI.

Mirrors ShitCode Desktop's session model:
- Stores index in <DATA_DIR>/.shitcode/sessions/sessions.json
- Each session has its own folder (<DATA_DIR>/.shitcode/sessions/<id>/) for CONTEXT.md & HISTORY.md
- Automatically resumes the last active session on restart
- Supports create, switch, rename, and delete cleanly
"""

from __future__ import annotations

import json
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import (
    DATA_DIR,
    get_fallback_workspace,
    is_internal_client_path,
    load_config,
    set_workspace_dir,
)
from core.session_state import set_active_session


def _sessions_root() -> Path:
    root = DATA_DIR / ".shitcode" / "sessions"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _index_path() -> Path:
    return _sessions_root() / "sessions.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _norm_ws(ws: Optional[str]) -> str:
    raw = str(ws or "").strip()
    if not raw or is_internal_client_path(raw):
        raw = get_fallback_workspace()
    try:
        p = Path(raw).expanduser().resolve()
        if p.is_dir():
            return str(p)
    except Exception:
        pass
    return str(Path(get_fallback_workspace()).resolve())


def _same_path(a: str, b: str) -> bool:
    try:
        pa = str(Path(a).resolve())
        pb = str(Path(b).resolve())
        if os.name == "nt":
            return pa.lower() == pb.lower()
        return pa == pb
    except Exception:
        return a == b


def _load_index() -> Dict[str, Any]:
    idx_file = _index_path()
    if idx_file.is_file():
        for attempt in range(3):
            try:
                data = json.loads(idx_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("sessions"), list):
                    return data
                break
            except Exception:
                if attempt < 2:
                    time.sleep(0.05)
                else:
                    try:
                        bak = idx_file.with_suffix(".json.corrupt.bak")
                        shutil.copy2(idx_file, bak)
                    except Exception:
                        pass
    return {"active_session_id": "", "sessions": []}


def _save_index(data: Dict[str, Any]) -> None:
    idx_file = _index_path()
    idx_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = idx_file.with_name(f".{idx_file.name}.{os.getpid()}.tmp")
    tmp_file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_file, idx_file)


def _safe_session_dir(session_id: str) -> Path:
    root = _sessions_root().resolve()
    clean_id = str(session_id or "").strip()
    if not clean_id or clean_id in (".", ".."):
        raise ValueError(f"Invalid session_id: {session_id!r}")
    candidate = (root / clean_id).resolve()
    if candidate == root or not candidate.is_relative_to(root):
        raise ValueError(f"Path traversal in session_id: {session_id!r}")
    return candidate


def get_session_dir(session_id: str) -> Path:
    d = _safe_session_dir(session_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_sessions() -> Tuple[str, List[Dict[str, Any]]]:
    """Return (active_session_id, sessions_sorted_desc)."""
    data = _load_index()
    sessions = [s for s in data.get("sessions", []) if isinstance(s, dict) and s.get("id")]
    sessions.sort(key=lambda s: str(s.get("updated_at") or s.get("created_at") or ""), reverse=True)
    active_id = str(data.get("active_session_id") or "")
    if active_id and not any(s["id"] == active_id for s in sessions):
        active_id = sessions[0]["id"] if sessions else ""
    return active_id, sessions


def get_active_session() -> Optional[Dict[str, Any]]:
    active_id, sessions = list_sessions()
    for s in sessions:
        if s["id"] == active_id:
            return s
    return sessions[0] if sessions else None


def _bind_session(sess: Dict[str, Any]) -> Dict[str, Any]:
    sid = str(sess["id"])
    ws = _norm_ws(sess.get("workspace_dir"))
    sess["workspace_dir"] = ws
    sdir = get_session_dir(sid)
    set_active_session(session_id=sid, session_dir=str(sdir), workspace_dir=ws)
    set_workspace_dir(ws)
    return {**sess, "session_dir": str(sdir)}


def create_session(title: str = "", workspace_dir: Optional[str] = None, activate: bool = True) -> Dict[str, Any]:
    """Create a new CLI session with its own isolated CONTEXT.md & HISTORY.md directory."""
    ws = _norm_ws(workspace_dir)
    clean_title = str(title or "").strip() or (Path(ws).name or "Workspace Session")
    sid = f"sess_{uuid.uuid4().hex[:10]}"
    now = _now_iso()
    entry: Dict[str, Any] = {
        "id": sid,
        "title": clean_title,
        "workspace_dir": ws,
        "created_at": now,
        "updated_at": now,
    }
    data = _load_index()
    sessions = [s for s in data.get("sessions", []) if isinstance(s, dict) and s.get("id")]
    sessions.insert(0, entry)
    data["sessions"] = sessions
    if activate or not data.get("active_session_id"):
        data["active_session_id"] = sid
    _save_index(data)
    get_session_dir(sid)
    if activate:
        return _bind_session(entry)
    return {**entry, "session_dir": str(get_session_dir(sid))}


def switch_session(session_id: str) -> Optional[Dict[str, Any]]:
    """Switch active session by id, persist as last opened, and bind live workspace + context."""
    data = _load_index()
    target: Optional[Dict[str, Any]] = None
    for s in data.get("sessions", []):
        if isinstance(s, dict) and s.get("id") == session_id:
            s["updated_at"] = _now_iso()
            target = s
            break
    if not target:
        return None
    data["active_session_id"] = session_id
    _save_index(data)
    return _bind_session(target)


def update_active_session_workspace(workspace_dir: str) -> Optional[Dict[str, Any]]:
    """Keep the active session's workspace_dir synchronized when user switches workspace."""
    ws = _norm_ws(workspace_dir)
    data = _load_index()
    active_id = str(data.get("active_session_id") or "")
    target: Optional[Dict[str, Any]] = None
    for s in data.get("sessions", []):
        if isinstance(s, dict) and s.get("id") == active_id:
            s["workspace_dir"] = ws
            s["updated_at"] = _now_iso()
            target = s
            break
    if not target:
        return create_session(title=Path(ws).name or "Workspace Session", workspace_dir=ws, activate=True)
    _save_index(data)
    return _bind_session(target)


def rename_session(session_id: str, new_title: str) -> Optional[Dict[str, Any]]:
    clean = str(new_title or "").strip()
    if not clean:
        return None
    data = _load_index()
    target: Optional[Dict[str, Any]] = None
    for s in data.get("sessions", []):
        if isinstance(s, dict) and s.get("id") == session_id:
            s["title"] = clean
            s["updated_at"] = _now_iso()
            target = s
            break
    if not target:
        return None
    _save_index(data)
    return {**target, "session_dir": str(get_session_dir(session_id))}


def delete_session(session_id: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Delete a session and its folder. If it was active, switches to the next session (or creates a default)."""
    data = _load_index()
    sessions = [s for s in data.get("sessions", []) if isinstance(s, dict) and s.get("id")]
    remaining = [s for s in sessions if s["id"] != session_id]
    if len(remaining) == len(sessions):
        return False, get_active_session()

    # Remove session directory on disk
    try:
        sdir = _safe_session_dir(session_id)
        if sdir.exists():
            shutil.rmtree(sdir, ignore_errors=True)
    except ValueError:
        pass

    was_active = str(data.get("active_session_id") or "") == session_id
    data["sessions"] = remaining
    if not remaining:
        data["active_session_id"] = ""
        _save_index(data)
        fallback = create_session(title="Default Session", workspace_dir=load_config().get("workspace_dir"), activate=True)
        return True, fallback

    if was_active:
        remaining.sort(key=lambda s: str(s.get("updated_at") or s.get("created_at") or ""), reverse=True)
        next_sess = remaining[0]
        data["active_session_id"] = next_sess["id"]
        _save_index(data)
        return True, _bind_session(next_sess)

    _save_index(data)
    active = get_active_session()
    return True, active


def ensure_active_session(explicit_workspace: Optional[str] = None) -> Dict[str, Any]:
    """Resume the last opened session on startup, or switch/create for an explicit --workspace arg."""
    active_id, sessions = list_sessions()

    if explicit_workspace:
        ws = _norm_ws(explicit_workspace)
        for s in sessions:
            if _same_path(str(s.get("workspace_dir") or ""), ws):
                switched = switch_session(s["id"])
                if switched:
                    return switched
        return create_session(title=Path(ws).name or "Workspace Session", workspace_dir=ws, activate=True)

    # Normal launch / restart: resume the last active session automatically
    if active_id:
        for s in sessions:
            if s["id"] == active_id:
                return _bind_session(s)

    if sessions:
        switched = switch_session(sessions[0]["id"])
        if switched:
            return switched

    cfg_ws = load_config().get("workspace_dir") or ""
    ws = _norm_ws(cfg_ws)
    return create_session(title=Path(ws).name or "Default Session", workspace_dir=ws, activate=True)
