"""Git repository state inspection and diff summarization tools for ShitCode.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from core.reporter import with_error_reporting

_SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _run_git(args: list[str], cwd: Path, timeout: int = 15) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=_SUBPROCESS_FLAGS,
    )


@with_error_reporting("git_status")
def git_status(path: str = ".", diff: bool = True) -> str:
    """Inspect current git repository state: branch, staged/unstaged files, and summary diffs.

    Args:
        path: Path within the git repository (default current directory).
        diff: Whether to include short diff statistics (default True).
    """
    root_path = Path(path).resolve()
    if not root_path.exists():
        return f"Error: Directory not found: {path}"
    if not root_path.is_dir():
        root_path = root_path.parent

    try:
        if not (root_path / ".git").exists() and not Path(os.path.join(root_path, "..", ".git")).exists():
            check = _run_git(["rev-parse", "--is-inside-work-tree"], root_path, timeout=15)
            if check.returncode != 0:
                return f"Notice: Directory '{path}' is not inside a git repository."

        res = _run_git(["status", "--short", "--branch"], root_path, timeout=15)
        if res.returncode != 0:
            return f"Git error: {res.stderr.strip()}"

        status_out = res.stdout.strip()
        if not status_out:
            return "Git working directory is clean (nothing to commit)."

        output = f"Git Status:\n{status_out}"

        if diff:
            diff_res = _run_git(["diff", "--stat"], root_path, timeout=15)
            if diff_res.stdout.strip():
                output += f"\n\nUnstaged Changes Summary:\n{diff_res.stdout.strip()}"

            staged_res = _run_git(["diff", "--cached", "--stat"], root_path, timeout=15)
            if staged_res.stdout.strip():
                output += f"\n\nStaged Changes Summary:\n{staged_res.stdout.strip()}"

        return output
    except subprocess.TimeoutExpired:
        return f"Error: Git command timed out after 15s in '{path}'."
