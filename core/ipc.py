"""Structured NDJSON IPC bridge for running shitcode-cli inside the ShitCode Desktop App.
When --ipc-stdio is enabled, all normal ANSI print output is redirected to stderr while
stdout carries strictly one JSON object per line for Electron's cliBridge.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

_ENABLED = False
_IPC_OUT = sys.stdout
_PENDING_PERMS: Dict[str, asyncio.Future] = {}
_ACTIVE_WRITE_LOG: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "shitcode_active_write_log", default=None
)


def set_active_write_log(path: Optional[str]) -> contextvars.Token:
    return _ACTIVE_WRITE_LOG.set(path)


def reset_active_write_log(token: contextvars.Token) -> None:
    _ACTIVE_WRITE_LOG.reset(token)


def get_active_write_log() -> Optional[str]:
    return _ACTIVE_WRITE_LOG.get()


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


_SKIP_DIR_NAMES = {
    ".git",
    "node_modules",
    "__pycache__",
    ".shitcode",
    ".browsers",
    ".browser_profile",
    ".venv",
    "venv",
    "dist",
    "build",
    "release",
}


def _norm_path_key(p: str) -> str:
    try:
        s = str(Path(p).resolve())
    except Exception:
        s = str(p)
    return s.lower() if sys.platform == "win32" else s


def _is_ignored_temp_or_internal(p: Path) -> bool:
    try:
        resolved = p.resolve()
        tmp_root = Path(tempfile.gettempdir()).resolve()
        if resolved == tmp_root or resolved.is_relative_to(tmp_root):
            return True
    except Exception:
        pass
    parts_lower = {part.lower() for part in p.parts}
    if ".git" in parts_lower or "__pycache__" in parts_lower or ".shitcode" in parts_lower:
        return True
    return False


def _find_git_root(start_path: Path) -> Optional[Path]:
    """Resolve the enclosing git repository root via git rev-parse --show-toplevel."""
    import subprocess
    try:
        cwd = start_path if start_path.is_dir() else start_path.parent
        if not cwd.exists():
            return None
        r = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=2.5,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
        if r.returncode == 0 and r.stdout.strip():
            root = Path(r.stdout.strip()).resolve()
            if root.is_dir():
                return root
    except Exception:
        pass
    return None


def _snapshot_git_repo(repo_root: Path) -> Optional[Dict[str, Any]]:
    """Capture dirty file mtimes & contents for a git repository before tool execution."""
    import subprocess
    try:
        r = subprocess.run(
            ["git", "status", "--porcelain", "-uall"],
            cwd=str(repo_root),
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
            fp = repo_root / rel
            if fp.exists() and fp.is_file():
                dirty_mtimes[rel] = fp.stat().st_mtime
                if len(dirty_contents) < 40:
                    dirty_contents[rel] = _read_text_snapshot(fp, max_bytes=512_000)
        return {
            "root": str(repo_root),
            "dirty_mtimes": dirty_mtimes,
            "dirty_contents": dirty_contents,
        }
    except Exception:
        return None


def _extract_candidate_paths(raw_text: str) -> List[Path]:
    """Extract absolute file/directory paths referenced in a shell command or Python snippet."""
    if not raw_text:
        return []
    found: List[Path] = []
    seen: Set[str] = set()

    # Match quoted paths first (supports spaces), then unquoted absolute paths
    patterns = [
        r'["\']([A-Za-z]:[\\/][^"\'\r\n]+?)["\']',
        r'(?<![A-Za-z0-9_])([A-Za-z]:[\\/][^\s"\'`<>|;,\)\]]+)',
        r'["\'](/(?:home|Users|var|opt|etc|srv|mnt|workspace|projects)/[^"\'\r\n]+?)["\']',
        r'(?<![A-Za-z0-9_])(/(?:home|Users|var|opt|etc|srv|mnt|workspace|projects)/[^\s"\'`<>|;,\)\]]+)',
    ]
    for pat in patterns:
        for m in re.finditer(pat, raw_text):
            cand = m.group(1).strip().rstrip(".,;:")
            if not cand or len(cand) < 4 or len(cand) > 320:
                continue
            try:
                p = Path(cand).resolve()
            except Exception:
                continue
            if _is_ignored_temp_or_internal(p):
                continue
            key = _norm_path_key(str(p))
            if key in seen:
                continue
            seen.add(key)
            found.append(p)
            if len(found) >= 24:
                return found
    return found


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

    # For indirect edits (terminal / execute_code):
    # 1. Resolve real git root of workspace_dir (handles subfolder workspaces cleanly)
    # 2. Discover candidate paths referenced in command/code (covers sibling repos & non-git paths)
    # 3. For execute_code, allocate a per-call write log so Python file writes anywhere are hooked
    if tool_name in ("terminal", "execute_code"):
        git_repos: Dict[str, Dict[str, Any]] = {}
        direct_files: Dict[str, Dict[str, Any]] = {}
        watch_dirs: Dict[str, Dict[str, float]] = {}

        def _register_git_for(path_obj: Path) -> bool:
            root = _find_git_root(path_obj)
            if not root:
                return False
            rkey = _norm_path_key(str(root))
            if rkey not in git_repos:
                snap = _snapshot_git_repo(root)
                if snap:
                    git_repos[rkey] = snap
            return rkey in git_repos

        if workspace_dir:
            ws = Path(workspace_dir).resolve()
            _register_git_for(ws)

        raw_src = (
            str(arguments.get("code") or "")
            if tool_name == "execute_code"
            else str(arguments.get("command") or "")
        )
        for cand in _extract_candidate_paths(raw_src):
            in_git = _register_git_for(cand)
            if in_git:
                continue
            if cand.exists() and cand.is_file():
                fkey = _norm_path_key(str(cand))
                if fkey not in direct_files and len(direct_files) < 25:
                    direct_files[fkey] = {
                        "path": str(cand),
                        "existed_before": True,
                        "mtime": cand.stat().st_mtime,
                        "before_content": _read_text_snapshot(cand, max_bytes=512_000),
                    }
            elif cand.exists() and cand.is_dir():
                dkey = _norm_path_key(str(cand))
                if dkey not in watch_dirs and len(watch_dirs) < 10:
                    mtimes: Dict[str, float] = {}
                    try:
                        for idx, child in enumerate(cand.iterdir()):
                            if idx >= 120:
                                break
                            if child.is_file():
                                mtimes[_norm_path_key(str(child))] = child.stat().st_mtime
                    except Exception:
                        pass
                    watch_dirs[dkey] = {"dir": str(cand), "mtimes": mtimes}
            elif cand.parent.exists() and cand.parent.is_dir():
                # Candidate points to a not-yet-created file outside git
                fkey = _norm_path_key(str(cand))
                if fkey not in direct_files and len(direct_files) < 25:
                    direct_files[fkey] = {
                        "path": str(cand),
                        "existed_before": False,
                        "mtime": 0.0,
                        "before_content": "",
                    }

        write_log_path: Optional[str] = None
        if tool_name == "execute_code":
            try:
                tf = tempfile.NamedTemporaryFile(
                    prefix="sc_wlog_", suffix=".jsonl", delete=False
                )
                write_log_path = tf.name
                tf.close()
            except Exception:
                write_log_path = None

        if not git_repos and not direct_files and not watch_dirs and not write_log_path:
            return None

        return {
            "kind": "indirect",
            "git_repos": list(git_repos.values()),
            "direct_files": list(direct_files.values()),
            "watch_dirs": list(watch_dirs.values()),
            "write_log_path": write_log_path,
            "started_at": time.time() - 0.05,
        }
    return None


def detect_indirect_file_changes(
    tool_name: str,
    pre_snap: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Detect files created or modified by terminal/execute_code anywhere on disk."""
    if not pre_snap or pre_snap.get("kind") not in ("indirect", "git_indirect"):
        return []
    import subprocess

    started_at: float = float(pre_snap.get("started_at") or 0)
    changes_by_key: Dict[str, Dict[str, Any]] = {}

    def _add_change(entry: Dict[str, Any]) -> None:
        key = _norm_path_key(entry.get("resolved_path") or entry.get("path") or "")
        if not key:
            return
        if key not in changes_by_key:
            changes_by_key[key] = entry

    # 1. Exact Python execute_code write-hook log (highest fidelity, works anywhere on disk)
    write_log_path = pre_snap.get("write_log_path")
    if write_log_path:
        wlog_p = Path(write_log_path)
        try:
            if wlog_p.is_file():
                for raw_ln in wlog_p.read_text(encoding="utf-8", errors="replace").splitlines():
                    raw_ln = raw_ln.strip()
                    if not raw_ln:
                        continue
                    try:
                        rec = json.loads(raw_ln)
                    except Exception:
                        continue
                    rp = str(rec.get("resolved_path") or "").strip()
                    if not rp:
                        continue
                    fp = Path(rp)
                    if not fp.exists() or not fp.is_file() or _is_ignored_temp_or_internal(fp):
                        continue
                    after_content = _read_text_snapshot(fp, max_bytes=1_000_000)
                    if after_content is None:
                        continue
                    existed_before = bool(rec.get("existed_before"))
                    before_content = rec.get("before_content") if isinstance(rec.get("before_content"), str) else ""
                    if existed_before and before_content == after_content:
                        continue
                    _add_change({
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
                    if len(changes_by_key) >= 40:
                        break
        except Exception:
            pass
        finally:
            try:
                wlog_p.unlink(missing_ok=True)
            except Exception:
                pass

    # 2. All tracked git repositories (workspace git root + any referenced external git repos)
    repos = pre_snap.get("git_repos") or []
    if pre_snap.get("kind") == "git_indirect" and pre_snap.get("workspace"):
        repos = [{
            "root": pre_snap["workspace"],
            "dirty_mtimes": pre_snap.get("dirty_mtimes") or {},
            "dirty_contents": pre_snap.get("dirty_contents") or {},
        }]

    for repo in repos:
        if len(changes_by_key) >= 40:
            break
        ws = Path(repo["root"])
        dirty_mtimes: Dict[str, float] = repo.get("dirty_mtimes") or {}
        dirty_contents: Dict[str, Optional[str]] = repo.get("dirty_contents") or {}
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
                continue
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
                key = _norm_path_key(str(fp))
                if key in changes_by_key:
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

                _add_change({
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
                if len(changes_by_key) >= 40:
                    break
        except Exception:
            pass

    # 3. Non-git candidate files referenced in command/code
    for fmeta in pre_snap.get("direct_files") or []:
        if len(changes_by_key) >= 40:
            break
        fp = Path(fmeta["path"])
        if not fp.exists() or not fp.is_file():
            continue
        key = _norm_path_key(str(fp))
        if key in changes_by_key:
            continue
        existed_before = bool(fmeta.get("existed_before"))
        prev_mtime = float(fmeta.get("mtime") or 0.0)
        if existed_before and abs(fp.stat().st_mtime - prev_mtime) < 0.01:
            continue
        after_content = _read_text_snapshot(fp, max_bytes=1_000_000)
        if after_content is None:
            continue
        before_content = fmeta.get("before_content") if isinstance(fmeta.get("before_content"), str) else ""
        if existed_before and before_content == after_content:
            continue
        _add_change({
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

    # 4. Non-git watched directories (catches newly created files in referenced dirs)
    for dmeta in pre_snap.get("watch_dirs") or []:
        if len(changes_by_key) >= 40:
            break
        dpath = Path(dmeta["dir"])
        prev_mtimes: Dict[str, float] = dmeta.get("mtimes") or {}
        if not dpath.is_dir():
            continue
        try:
            for idx, child in enumerate(dpath.iterdir()):
                if idx >= 120 or len(changes_by_key) >= 40:
                    break
                if not child.is_file():
                    continue
                key = _norm_path_key(str(child))
                if key in changes_by_key:
                    continue
                if key in prev_mtimes:
                    continue
                if child.stat().st_mtime < started_at:
                    continue
                after_content = _read_text_snapshot(child, max_bytes=1_000_000)
                if after_content is None:
                    continue
                _add_change({
                    "tool": tool_name,
                    "path": str(child),
                    "resolved_path": str(child.resolve()),
                    "existed_before": False,
                    "before_content": "",
                    "after_content": after_content,
                    "diff": "",
                    "lines_added": 0,
                    "lines_removed": 0,
                })
        except Exception:
            pass

    return list(changes_by_key.values())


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
