"""Sandboxed Python code execution tool for ShitCode.
Runs Python snippets in a sandboxed child process with timeout protection.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

from core.reporter import with_error_reporting

_WRITE_HOOK_WRAPPER = r'''
import builtins, io, json, os, pathlib, runpy, sys, tempfile

_WLOG = os.environ.pop("SHITCODE_WRITE_LOG", "")
_TARGET = sys.argv[1]
sys.argv = [_TARGET]
_SEEN = set()
_ORIG_OPEN = builtins.open
_ORIG_IO_OPEN = io.open
_ORIG_PATH_OPEN = pathlib.Path.open
_TMP_ROOT = pathlib.Path(tempfile.gettempdir()).resolve()

def _record_before_write(file_arg):
    if not _WLOG or not isinstance(file_arg, (str, os.PathLike)):
        return
    try:
        p = pathlib.Path(file_arg).resolve()
        if p == _TMP_ROOT or p.is_relative_to(_TMP_ROOT):
            return
        parts_l = {part.lower() for part in p.parts}
        if ".git" in parts_l or "__pycache__" in parts_l or ".shitcode" in parts_l:
            return
        key = str(p).lower() if os.name == "nt" else str(p)
        if key in _SEEN:
            return
        _SEEN.add(key)
        existed = p.exists() and p.is_file()
        before = ""
        if existed and p.stat().st_size <= 1_000_000:
            with _ORIG_OPEN(p, "r", encoding="utf-8", errors="replace", newline="") as rf:
                before = rf.read()
        with _ORIG_OPEN(_WLOG, "a", encoding="utf-8") as lf:
            lf.write(json.dumps({
                "resolved_path": str(p),
                "existed_before": existed,
                "before_content": before,
            }, ensure_ascii=False) + "\n")
    except Exception:
        pass

def _is_write_mode(mode):
    return isinstance(mode, str) and any(ch in mode for ch in ("w", "a", "x", "+"))

def _hook_open(file, mode="r", *args, **kwargs):
    m = kwargs.get("mode", mode)
    if _is_write_mode(m):
        _record_before_write(file)
    return _ORIG_OPEN(file, mode, *args, **kwargs)

def _hook_io_open(file, mode="r", *args, **kwargs):
    m = kwargs.get("mode", mode)
    if _is_write_mode(m):
        _record_before_write(file)
    return _ORIG_IO_OPEN(file, mode, *args, **kwargs)

def _hook_path_open(self, mode="r", *args, **kwargs):
    m = kwargs.get("mode", mode)
    if _is_write_mode(m):
        _record_before_write(self)
    return _ORIG_PATH_OPEN(self, mode, *args, **kwargs)

if _WLOG:
    builtins.open = _hook_open
    io.open = _hook_io_open
    pathlib.Path.open = _hook_path_open

runpy.run_path(_TARGET, run_name="__main__")
'''


@with_error_reporting("execute_code")
def execute_code(
    code: str,
    timeout: int = 120,
    task_id: Optional[str] = None,
    reset: bool = False,
) -> str:
    """Execute Python code in a sandboxed runtime environment and return output.

    Args:
        code: Python source code string to execute.
        timeout: Execution timeout in seconds (default 120).
        task_id: Optional task/session identifier (SNITRIX compatibility).
        reset: Reset sandbox state (SNITRIX compatibility).
    """
    if not code.strip():
        return "Error: Code string cannot be empty."

    # Write code to temporary script
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
        f.write(code)
        temp_path = f.name

    write_log_path = None
    try:
        from core import ipc as ipc_bridge
        write_log_path = ipc_bridge.get_active_write_log()
    except Exception:
        write_log_path = None

    wrapper_path = None
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        run_env = os.environ.copy()
        if write_log_path:
            with tempfile.NamedTemporaryFile("w", prefix="sc_wrap_", suffix=".py", delete=False, encoding="utf-8") as wf:
                wf.write(_WRITE_HOOK_WRAPPER)
                wrapper_path = wf.name
            run_env["SHITCODE_WRITE_LOG"] = write_log_path
            cmd = [sys.executable, wrapper_path, temp_path]
        else:
            cmd = [sys.executable, temp_path]

        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=run_env,
            creationflags=creationflags,
        )

        output = proc.stdout
        if proc.stderr:
            output += ("\n--- STDERR ---\n" if output else "") + proc.stderr

        if proc.returncode != 0:
            output += f"\n[Process exited with return code: {proc.returncode}]"

        final_out = output.strip()
        if not final_out:
            return "(Code executed successfully with no output)"
        max_chars = 16384
        if len(final_out) > max_chars:
            half = max_chars // 2
            omitted = len(final_out) - max_chars
            return (
                f"{final_out[:half]}\n\n"
                f"... [Output truncated: omitted {omitted} chars (total {len(final_out)} chars)] ...\n\n"
                f"{final_out[-half:]}"
            )
        return final_out
    except subprocess.TimeoutExpired:
        return f"Error: Code execution timed out after {timeout} seconds."
    except Exception as e:
        return f"Code execution error: {e}"
    finally:
        try:
            Path(temp_path).unlink(missing_ok=True)
        except Exception:
            pass
        if wrapper_path:
            try:
                Path(wrapper_path).unlink(missing_ok=True)
            except Exception:
                pass
