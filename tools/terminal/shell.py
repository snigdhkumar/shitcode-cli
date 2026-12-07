"""Native shell command execution engine for ShitCode.
Supports Windows (PowerShell/CMD) and Linux (Bash/sh) with directory state memory.
"""

from __future__ import annotations

import logging
import os
import platform
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

from core.reporter import with_error_reporting
from tools.terminal.process import LOGS_DIR, register_background_process

logger = logging.getLogger("mcp_new.terminal.shell")

_IS_WINDOWS = platform.system() == "Windows"
_CURRENT_WORKDIR: str = os.getcwd()
_WORKDIR_LOCK = threading.Lock()
_SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if _IS_WINDOWS else 0


def set_workdir(path_str: str) -> str:
    """Update the terminal module's active working directory thread-safely."""
    global _CURRENT_WORKDIR
    resolved = str(Path(path_str).resolve())
    if os.path.isdir(resolved):
        with _WORKDIR_LOCK:
            _CURRENT_WORKDIR = resolved
    return _CURRENT_WORKDIR


def get_workdir() -> str:
    """Return the terminal module's current working directory."""
    with _WORKDIR_LOCK:
        return _CURRENT_WORKDIR


def _get_default_shell_pref() -> str:
    try:
        from core.config import load_config
        term_cfg = load_config().get("terminal")
        if isinstance(term_cfg, dict):
            val = str(term_cfg.get("default_shell") or "auto").strip().lower()
            if val in ("auto", "powershell", "cmd", "bash", "sh"):
                return val
    except Exception:
        pass
    return "auto"


def _get_shell_cmd(command: str) -> list[str]:
    """Return appropriate shell command list based on the operating system and config default_shell."""
    pref = _get_default_shell_pref()
    if _IS_WINDOWS:
        cmd_lower = command.strip().lower()

        # Explicit CMD execution if command calls cmd or batch directives
        if cmd_lower.startswith(("cmd /c ", "cmd.exe /c ")):
            prefix_len = 7 if cmd_lower.startswith("cmd /c ") else 11
            return ["cmd.exe", "/c", command[prefix_len:].strip()]
        if cmd_lower.startswith(("cmd ", "cmd.exe ", "call ", "echo.", "cls")):
            return ["cmd.exe", "/c", command]

        # Explicit Bash execution only if the caller explicitly requests it
        if cmd_lower.startswith(("bash ", "bash.exe ", "sh ")):
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            if git_bash.exists():
                return [str(git_bash), "-c", command]
            return ["bash", "-c", command]

        # Honor configured default_shell == 'cmd'
        if pref == "cmd":
            return ["cmd.exe", "/c", command]

        # Default shell on Windows is native PowerShell with ExecutionPolicy Bypass
        return [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            command,
        ]
    else:
        if pref == "sh":
            return ["/bin/sh", "-c", command]
        shell = "/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh"
        return [shell, "-c", command]


def _get_clean_env() -> dict:
    """Return environment dictionary with Git Bash path conversion disabled on Windows."""
    env = os.environ.copy()
    if _IS_WINDOWS:
        # Prevent Git Bash from converting flags like /IM or /F into C:/Program Files/Git/... paths
        env["MSYS_NO_PATHCONV"] = "1"
        env["MSYS2_ARG_CONV_EXCL"] = "*"
    return env


@with_error_reporting("terminal")
def terminal(
    command: str,
    background: bool = False,
    timeout: int = 120,
    workdir: Optional[str] = None,
) -> str:
    """Execute shell command on the host environment and return stdout, stderr, and exit code.

    Args:
        command: The shell command line to execute.
        background: Set to True to run long-lived processes in the background.
        timeout: Execution timeout in seconds (default 120).
        workdir: Working directory for this command execution.
    """
    global _CURRENT_WORKDIR

    with _WORKDIR_LOCK:
        effective_workdir = workdir or _CURRENT_WORKDIR
        if not os.path.isdir(effective_workdir):
            effective_workdir = os.getcwd()

    # Track directory changes (cd) explicitly only for standalone cd commands (not chained with &&, ;, |, etc.)
    trimmed = command.strip()
    has_shell_ops = any(op in trimmed for op in ("&&", "||", ";", "|", "\n"))
    if not has_shell_ops and (trimmed.startswith("cd ") or trimmed == "cd"):
        parts = trimmed.split(maxsplit=1)
        if len(parts) == 1 or parts[1].strip() in ("~", ""):
            target_dir = os.path.expanduser("~")
        else:
            target_dir = parts[1].strip().strip("\"'")
            if not os.path.isabs(target_dir):
                target_dir = os.path.normpath(os.path.join(effective_workdir, target_dir))

        if os.path.isdir(target_dir):
            with _WORKDIR_LOCK:
                _CURRENT_WORKDIR = target_dir
            return f"Changed directory to: {_CURRENT_WORKDIR}"
        else:
            return f"Error: Directory not found: {target_dir}"

    shell_cmd = _get_shell_cmd(command)
    clean_env = _get_clean_env()

    # Background execution branch
    if background:
        session_id = f"proc_{int(time.time())}_{uuid.uuid4().hex[:8]}"
        log_file = LOGS_DIR / f"{session_id}.log"
        out_handle = None
        try:
            out_handle = open(log_file, "w", encoding="utf-8")
            proc = subprocess.Popen(
                shell_cmd,
                cwd=effective_workdir,
                stdin=subprocess.DEVNULL,
                stdout=out_handle,
                stderr=subprocess.STDOUT,
                env=clean_env,
                shell=False,
                creationflags=_SUBPROCESS_FLAGS,
            )
            register_background_process(session_id, proc, command, log_file)
            return (
                f"Started background process with ID '{session_id}' (PID {proc.pid}).\n"
                f"Working directory: {effective_workdir}\n"
                f"Log file: {log_file}\n"
                f"Use process_manage(action='poll', session_id='{session_id}') to check status."
            )
        except Exception as e:
            return f"Error starting background process: {e}"
        finally:
            if out_handle is not None:
                try:
                    out_handle.close()
                except Exception:
                    pass

    # Foreground synchronous execution
    try:
        proc = subprocess.run(
            shell_cmd,
            cwd=effective_workdir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=clean_env,
            timeout=timeout,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            creationflags=_SUBPROCESS_FLAGS,
        )

        output = proc.stdout
        if proc.stderr:
            output += ("\n--- STDERR ---\n" if output else "") + proc.stderr

        if proc.returncode != 0:
            output += f"\n[Process exited with return code: {proc.returncode}]"

        final_out = output.strip()
        if not final_out:
            return "(Command completed with no output)"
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
        return f"Error: Command timed out after {timeout} seconds."
    except Exception as e:
        return f"Execution error: {e}"
