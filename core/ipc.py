"""Structured NDJSON IPC bridge for running shitcode-cli inside the ShitCode Desktop App.
When --ipc-stdio is enabled, all normal ANSI print output is redirected to stderr while
stdout carries strictly one JSON object per line for Electron's cliBridge.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

_ENABLED = False
_IPC_OUT = sys.stdout
_PENDING_PERMS: Dict[str, asyncio.Future] = {}


def is_enabled() -> bool:
    return _ENABLED


def enable_ipc_mode() -> None:
    """Redirect standard print() to stderr and reserve real stdout for NDJSON events."""
    global _ENABLED, _IPC_OUT
    if _ENABLED:
        return
    _IPC_OUT = sys.stdout
    sys.stdout = sys.stderr
    _ENABLED = True


def emit(event_type: str, **payload: Any) -> None:
    """Write a single NDJSON event line to the real stdout handle."""
    if not _ENABLED:
        return
    msg = {"type": event_type, "ts": round(time.time(), 3), **payload}
    try:
        _IPC_OUT.write(json.dumps(msg, ensure_ascii=False, default=str) + "\n")
        _IPC_OUT.flush()
    except Exception:
        pass


def _read_text_snapshot(file_path: Path, max_bytes: int = 1_500_000) -> Optional[str]:
    """Read raw UTF-8 text preserving exact line endings (CRLF/LF) if file is within size cap."""
    try:
        if not file_path.exists() or not file_path.is_file():
            return None
        if file_path.stat().st_size > max_bytes:
            return None
        with open(file_path, "r", encoding="utf-8", errors="replace", newline="") as f:
            return f.read()
    except Exception:
        return None


def capture_pre_edit_snapshot(
    tool_name: str,
    arguments: Dict[str, Any],
    workspace_dir: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Capture pre-edit file baseline right before a file-editing or shell/code tool executes."""
    if tool_name in ("patch_file", "multi_patch_file", "write_file"):
        raw_path = str(arguments.get("path") or "").strip()
        if not raw_path:
            return None
        p = Path(raw_path)
        if not p.is_absolute() and workspace_dir:
            p = Path(workspace_dir) / p
        resolved = p.resolve()
        existed = resolved.exists() and resolved.is_file()
        return {
            "kind": "direct",
            "path": raw_path,
            "resolved_path": str(resolved),
            "existed_before": existed,
            "before_content": _read_text_snapshot(resolved) if existed else "",
        }

    # For indirect edits (terminal / execute_code), capture git porcelain status + dirty file baselines
    if tool_name in ("terminal", "execute_code") and workspace_dir:
        import subprocess
        ws = Path(workspace_dir).resolve()
        if not (ws / ".git").exists():
            return None
        try:
            r = subprocess.run(
                ["git", "status", "--porcelain", "-uall"],
                cwd=str(ws),
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=3,
                creationflags=0x08000000 if sys.platform == "win32" else 0,
            )
            if r.returncode != 0:
                return None
            dirty_mtimes: Dict[str, float] = {}
            dirty_contents: Dict[str, Optional[str]] = {}
            for ln in r.stdout.splitlines():
                if len(ln) < 4:
                    continue
                rel = ln[3:].strip().strip('"')
                if " -> " in rel:
                    rel = rel.split(" -> ", 1)[1].strip().strip('"')
                fp = ws / rel
                if fp.exists() and fp.is_file():
                    dirty_mtimes[rel] = fp.stat().st_mtime
                    if len(dirty_contents) < 25:
                        dirty_contents[rel] = _read_text_snapshot(fp, max_bytes=512_000)
            return {
                "kind": "git_indirect",
                "workspace": str(ws),
                "dirty_mtimes": dirty_mtimes,
                "dirty_contents": dirty_contents,
                "started_at": time.time() - 0.05,
            }
        except Exception:
            return None
    return None


def detect_indirect_file_changes(
    tool_name: str,
    pre_snap: Optional[Dict[str, Any]],
) -> list[Dict[str, Any]]:
    """Detect workspace files created or modified by terminal/execute_code in git repos."""
    if not pre_snap or pre_snap.get("kind") != "git_indirect":
        return []
    import subprocess
    ws = Path(pre_snap["workspace"])
    dirty_mtimes: Dict[str, float] = pre_snap.get("dirty_mtimes") or {}
    dirty_contents: Dict[str, Optional[str]] = pre_snap.get("dirty_contents") or {}
    started_at: float = float(pre_snap.get("started_at") or 0)
    changes: list[Dict[str, Any]] = []
    try:
        r = subprocess.run(
            ["git", "status", "--porcelain", "-uall"],
            cwd=str(ws),
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=3,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
        if r.returncode != 0:
            return []
        for ln in r.stdout.splitlines():
            if len(ln) < 4:
                continue
            code = ln[:2]
            rel = ln[3:].strip().strip('"')
            if " -> " in rel:
                rel = rel.split(" -> ", 1)[1].strip().strip('"')
            fp = ws / rel
            if not fp.exists() or not fp.is_file():
                continue
            mtime = fp.stat().st_mtime
            prev_mtime = dirty_mtimes.get(rel)
            if prev_mtime is not None and abs(mtime - prev_mtime) < 0.01:
                continue
            if prev_mtime is None and mtime < started_at:
                continue
            after_content = _read_text_snapshot(fp, max_bytes=1_000_000)
            if after_content is None:
                continue
            is_untracked = code == "??"
            if rel in dirty_contents and dirty_contents[rel] is not None:
                existed_before = True
                before_content = dirty_contents[rel]
            elif is_untracked:
                existed_before = False
                before_content = ""
            else:
                # Fetch exact HEAD baseline from git
                gh = subprocess.run(
                    ["git", "show", f"HEAD:{rel.replace(os.sep, '/')}"],
                    cwd=str(ws),
                    capture_output=True,
                    text=True,
                    stdin=subprocess.DEVNULL,
                    timeout=3,
                    creationflags=0x08000000 if sys.platform == "win32" else 0,
                )
                existed_before = gh.returncode == 0
                before_content = gh.stdout if gh.returncode == 0 else ""

            if before_content == after_content:
                continue

            changes.append({
                "tool": tool_name,
                "path": str(fp),
                "resolved_path": str(fp.resolve()),
                "existed_before": existed_before,
                "before_content": before_content,
                "after_content": after_content,
                "diff": "",
                "lines_added": 0,
                "lines_removed": 0,
            })
            if len(changes) >= 15:
                break
    except Exception:
        pass
    return changes


def extract_file_change(
    tool_name: str,
    arguments: Dict[str, Any],
    output: Any,
    pre_snap: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Extract structured file diff metadata + pre/post snapshots from filesystem editing tools."""
    if tool_name not in ("patch_file", "multi_patch_file", "write_file"):
        return None
    path = str(arguments.get("path") or "").strip()
    if not path:
        return None

    text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
    if text.startswith("Error"):
        return None

    diff_text = ""
    m = re.search(r"```diff\s*\r?\n(.*?)\r?\n?```", text, re.DOTALL)
    if m:
        diff_text = m.group(1)
    elif tool_name == "write_file":
        content = str(arguments.get("content") or "")
        lines = content.splitlines()
        preview_lines = lines[:200]
        diff_lines = [f"--- /dev/null", f"+++ b/{path}", f"@@ -0,0 +1,{len(lines)} @@"]
        diff_lines.extend(f"+{ln}" for ln in preview_lines)
        if len(lines) > 200:
            diff_lines.append(f"... ({len(lines) - 200} more lines)")
        diff_text = "\n".join(diff_lines)
    elif tool_name == "patch_file":
        old_s = str(arguments.get("old_string") or arguments.get("old_str") or arguments.get("old_text") or "")
        new_s = str(arguments.get("new_string") or arguments.get("new_str") or arguments.get("new_text") or "")
        diff_lines = [f"--- a/{path}", f"+++ b/{path}", "@@ -1 +1 @@"]
        diff_lines.extend(f"-{ln}" for ln in old_s.splitlines())
        diff_lines.extend(f"+{ln}" for ln in new_s.splitlines())
        diff_text = "\n".join(diff_lines)
    elif tool_name == "multi_patch_file":
        chunks = arguments.get("patches") or arguments.get("replacements") or []
        diff_lines = [f"--- a/{path}", f"+++ b/{path}"]
        for idx, ch in enumerate(chunks if isinstance(chunks, list) else [], 1):
            if not isinstance(ch, dict):
                continue
            diff_lines.append(f"@@ patch {idx} @@")
            old_s = str(ch.get("old_string") or ch.get("old_str") or ch.get("old_text") or "")
            new_s = str(ch.get("new_string") or ch.get("new_str") or ch.get("new_text") or "")
            diff_lines.extend(f"-{ln}" for ln in old_s.splitlines())
            diff_lines.extend(f"+{ln}" for ln in new_s.splitlines())
        diff_text = "\n".join(diff_lines)

    added = sum(1 for ln in diff_text.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff_text.splitlines() if ln.startswith("-") and not ln.startswith("---"))

    resolved_str = (
        pre_snap.get("resolved_path")
        if pre_snap and pre_snap.get("kind") == "direct"
        else str(Path(path).resolve())
    )
    after_content = _read_text_snapshot(Path(resolved_str))
    existed_before = (
        bool(pre_snap.get("existed_before"))
        if pre_snap and pre_snap.get("kind") == "direct"
        else (tool_name != "write_file")
    )
    before_content = (
        pre_snap.get("before_content")
        if pre_snap and pre_snap.get("kind") == "direct"
        else None
    )

    return {
        "tool": tool_name,
        "path": path,
        "resolved_path": resolved_str,
        "existed_before": existed_before,
        "before_content": before_content,
        "after_content": after_content,
        "diff": diff_text[:30000],
        "lines_added": added,
        "lines_removed": removed,
    }


def summarize_output(output: Any) -> Dict[str, Any]:
    """Create a compact preview + optional screenshot path for renderer telemetry."""
    if isinstance(output, dict):
        image_path = output.get("path") if isinstance(output.get("path"), str) else None
        if "content" in output and isinstance(output["content"], list):
            texts = [str(b.get("text", "")) for b in output["content"] if isinstance(b, dict) and b.get("type") == "text"]
            preview = "\n".join(t for t in texts if t).strip()
        else:
            preview = json.dumps(output, ensure_ascii=False, default=str)
        return {"preview": preview[:1200], "image_path": image_path}
    text = str(output or "")
    return {"preview": text[:1200], "image_path": None}


async def request_permission(call_id: str, tool_name: str, arguments: Dict[str, Any]) -> str:
    """Emit a permission_request event and wait for Electron to send permission_response."""
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    _PENDING_PERMS[call_id] = fut
    emit("permission_request", call_id=call_id, tool=tool_name, arguments=arguments)
    try:
        decision = await fut
        return str(decision or "deny")
    finally:
        _PENDING_PERMS.pop(call_id, None)


def _resolve_permission(call_id: str, decision: str) -> None:
    fut = _PENDING_PERMS.get(call_id)
    if fut and not fut.done():
        fut.set_result(decision)


async def ipc_stdin_loop(state: Any) -> None:
    """Read newline-delimited JSON control commands from Electron via stdin."""
    from core.config import set_ask_permission, set_workspace_dir

    loop = asyncio.get_running_loop()

    def _read_line() -> str:
        return sys.stdin.readline()

    while getattr(state, "is_running", True):
        try:
            raw = await loop.run_in_executor(None, _read_line)
        except Exception:
            break
        if not raw:
            # Parent Electron process closed stdin -> shut down cleanly
            state.is_running = False
            if getattr(state, "ws", None):
                try:
                    await state.ws.close()
                except Exception:
                    pass
            break

        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue

        cmd = msg.get("cmd")
        if cmd == "permission_response":
            _resolve_permission(str(msg.get("call_id", "")), str(msg.get("decision", "deny")))
        elif cmd == "cancel_tool":
            cid = str(msg.get("call_id") or "").strip()
            if cid:
                _resolve_permission(cid, "cancel")
                tasks_map = getattr(state, "active_tool_tasks", None)
                if isinstance(tasks_map, dict):
                    t = tasks_map.get(cid)
                    if t and not t.done():
                        t.cancel()
        elif cmd == "inject_context_next":
            from core.session_state import arm_context_injection
            armed = arm_context_injection(bool(msg.get("armed", True)))
            emit("context_injection_armed", armed=armed)
        elif cmd == "set_ask_permission":
            enabled = bool(msg.get("enabled", False))
            state.ask_permission = enabled
            state.tool_policy = "ask_everytime" if enabled else "auto"
            set_ask_permission(enabled)
            emit(
                "config_updated",
                ask_permission=enabled,
                tool_policy=state.tool_policy,
                workspace_dir=state.workspace_dir,
            )
        elif cmd == "set_tool_policy":
            from core.config import set_tool_policy
            pol = set_tool_policy(str(msg.get("policy") or "auto"))
            state.tool_policy = pol
            state.ask_permission = (pol == "ask_everytime")
            emit(
                "config_updated",
                ask_permission=state.ask_permission,
                tool_policy=pol,
                workspace_dir=state.workspace_dir,
            )
        elif cmd == "set_runtime_settings":
            from core.config import load_config, save_config, set_tool_policy
            from core.session_state import configure_session_options
            cfg = load_config()
            if "tool_policy" in msg:
                pol = set_tool_policy(str(msg["tool_policy"]))
                state.tool_policy = pol
                state.ask_permission = (pol == "ask_everytime")
                cfg["tool_policy"] = pol
                cfg["ask_permission"] = state.ask_permission
            if "ask_on_readonly" in msg:
                state.ask_on_readonly = bool(msg["ask_on_readonly"])
                cfg["ask_on_readonly"] = state.ask_on_readonly
            if "tool_permissions" in msg and isinstance(msg["tool_permissions"], dict):
                clean_perms: Dict[str, str] = {}
                for k, v in msg["tool_permissions"].items():
                    sv = str(v or "").lower().strip()
                    if isinstance(k, str) and k.strip() and sv in ("allow", "ask", "disallow"):
                        clean_perms[k.strip()] = sv
                state.tool_permissions = clean_perms
                cfg["tool_permissions"] = clean_perms
            if "default_timeout" in msg:
                try:
                    t_val = max(10, min(int(msg["default_timeout"]), 120))
                except (ValueError, TypeError):
                    t_val = 120
                state.default_timeout = t_val
                cfg["default_timeout"] = t_val
            if "auto_bootstrap" in msg or "max_context_chars" in msg:
                opts = configure_session_options(
                    max_context_chars=msg.get("max_context_chars"),
                    auto_bootstrap=msg.get("auto_bootstrap"),
                )
                cfg["max_context_chars"] = opts["max_context_chars"]
                cfg["auto_bootstrap"] = opts["auto_bootstrap"]
            save_config(cfg)
            emit(
                "config_updated",
                ask_permission=state.ask_permission,
                tool_policy=state.tool_policy,
                ask_on_readonly=state.ask_on_readonly,
                default_timeout=state.default_timeout,
                workspace_dir=state.workspace_dir,
            )
        elif cmd == "set_workspace":
            new_path = str(msg.get("path") or "").strip()
            if new_path and Path(new_path).is_dir():
                resolved = str(Path(new_path).resolve())
                os.chdir(resolved)
                try:
                    from tools.terminal.shell import set_workdir
                    set_workdir(resolved)
                except Exception:
                    pass
                state.workspace_dir = resolved
                set_workspace_dir(resolved)
                from core.session_state import get_active_session_info, set_active_session
                cur = get_active_session_info()
                set_active_session(cur["session_id"], cur["session_dir"], resolved)
                emit("config_updated", ask_permission=state.ask_permission, workspace_dir=resolved)
        elif cmd == "set_session":
            from core.session_state import set_active_session
            s_id = msg.get("session_id")
            s_dir = msg.get("session_dir")
            w_dir = str(msg.get("workspace_dir") or "").strip()
            if w_dir and Path(w_dir).is_dir():
                resolved_w = str(Path(w_dir).resolve())
                os.chdir(resolved_w)
                try:
                    from tools.terminal.shell import set_workdir
                    set_workdir(resolved_w)
                except Exception:
                    pass
                state.workspace_dir = resolved_w
                set_workspace_dir(resolved_w)
            else:
                resolved_w = state.workspace_dir
            info = set_active_session(s_id, s_dir, resolved_w)
            emit(
                "session_bound",
                session_id=info["session_id"],
                workspace_dir=info["workspace_dir"],
            )
            emit("config_updated", ask_permission=state.ask_permission, workspace_dir=info["workspace_dir"])
        elif cmd == "stop":
            state.is_running = False
            if getattr(state, "ws", None):
                try:
                    await state.ws.close()
                except Exception:
                    pass
            break
