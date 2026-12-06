"""Session Context Tool for ShitCode Beta CLI.
Allows any connected AI (desktop or mobile) to read or update the active session's
bounded CONTEXT.md and inspect the auto-maintained HISTORY.md.
"""

from __future__ import annotations

import json
from typing import Optional

from core import ipc as ipc_bridge
from core.reporter import with_error_reporting
from core.session_state import (
    read_session_context,
    replace_session_context,
    update_session_context,
)


@with_error_reporting("session_context")
def session_context(
    action: str = "read",
    goal: Optional[str] = None,
    decisions: Optional[str] = None,
    blockers: Optional[str] = None,
    next_step: Optional[str] = None,
    content: Optional[str] = None,
) -> str:
    """Read or update the active session's CONTEXT.md and HISTORY.md."""
    act = str(action or "read").strip().lower()
    if act == "read":
        data = read_session_context()
        return json.dumps(data, indent=2, ensure_ascii=False)
    if act == "update":
        res = update_session_context(
            goal=goal,
            decisions=decisions,
            blockers=blockers,
            next_step=next_step,
        )
        ipc_bridge.emit(
            "session_context_updated",
            session_id=res.get("session_id"),
            context_md=res.get("context_md", ""),
        )
        return json.dumps(res, indent=2, ensure_ascii=False)
    if act == "replace":
        if content is None:
            return "Error: 'content' is required when action='replace'."
        res = replace_session_context(content)
        ipc_bridge.emit(
            "session_context_updated",
            session_id=res.get("session_id"),
            context_md=res.get("context_md", ""),
        )
        return json.dumps(res, indent=2, ensure_ascii=False)
    return f"Error: Unsupported action '{action}'. Use 'read', 'update', or 'replace'."


__all__ = ["session_context"]
