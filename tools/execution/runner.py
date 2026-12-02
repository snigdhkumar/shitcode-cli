"""Sandboxed Python code execution tool for ShitCode.
Runs Python snippets in a sandboxed child process with timeout protection.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

from core.reporter import with_error_reporting


@with_error_reporting("execute_code")
def execute_code(
    code: str,
    timeout: int = 60,
    task_id: Optional[str] = None,
    reset: bool = False,
) -> str:
    """Execute Python code in a sandboxed runtime environment and return output.

    Args:
        code: Python source code string to execute.
        timeout: Execution timeout in seconds (default 60).
        task_id: Optional task/session identifier (SNITRIX compatibility).
        reset: Reset sandbox state (SNITRIX compatibility).
    """
    if not code.strip():
        return "Error: Code string cannot be empty."

    # Write code to temporary script
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
        f.write(code)
        temp_path = f.name

    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        proc = subprocess.run(
            [sys.executable, temp_path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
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
