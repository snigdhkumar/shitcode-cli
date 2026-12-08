"""Automated version detection and GitHub auto-update manager for ShitCode CLI.

Supports both Git-cloned installations (git fetch/pull) and .zip installations
(GitHub main archive overlay), always preserving config.json, skills/, resources/,
.browsers/, .browser_profile/, logs/, screenshots/, and .env.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Optional
import urllib.request
import zipfile

from ui.theme import BOLD, CYAN, DIM, GREEN, RED, RESET, YELLOW

ROOT_DIR = Path(__file__).resolve().parent.parent
GITHUB_REPO_URL = "https://github.com/snigdhkumar/shitcode-cli"
UPDATE_CHECK_URL = "https://raw.githubusercontent.com/snigdhkumar/shitcode-cli/main/version.json"
GITHUB_ZIP_URL = f"{GITHUB_REPO_URL}/archive/refs/heads/main.zip"

# Paths that must NEVER be overwritten or deleted during an update
PROTECTED_TOP_NAMES = {
    ".git",
    ".shitcode",
    "config.json",
    ".env",
    "skills",
    "resources",
    ".browsers",
    ".browser_profile",
    "logs",
    "reports",
    "screenshots",
    "bin",
    ".bin",
    "temp",
    ".temp",
    "__pycache__",
}


def load_client_version(root_dir: Optional[Path] = None) -> str:
    """Load client version from version.json or fallback to 1.8.0."""
    base_dir = root_dir or ROOT_DIR
    try:
        v_file = base_dir / "version.json"
        if v_file.is_file():
            with open(v_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                return str(data.get("version", "1.8.0")).strip()
    except Exception:
        pass
    return "1.8.0"


CLIENT_VERSION = load_client_version()
PRODUCTION_GATEWAY_URL = "wss://api.shitcode.in/ws/client"


def parse_semver(ver_str: str) -> tuple[int, ...]:
    """Parse semver string (ignoring pre-release suffix) into a comparable tuple of integers."""
    core_part = str(ver_str).split("-", 1)[0].split("+", 1)[0]
    nums = re.findall(r"\d+", core_part)
    return tuple(int(n) for n in nums) if nums else (0,)


def is_newer_version(remote_ver: str, current_ver: str) -> bool:
    """Check if the remote version is strictly greater than the current version."""
    try:
        return parse_semver(remote_ver) > parse_semver(current_ver)
    except Exception:
        return False


def get_remote_version_info(current_version: Optional[str] = None) -> dict:
    """Fetch remote version.json from GitHub and compare against local version."""
    cur_ver = current_version or load_client_version()
    try:
        req = urllib.request.Request(
            UPDATE_CHECK_URL,
            headers={"User-Agent": f"ShitCode-CLI/{cur_ver}"}
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                remote_ver = str(data.get("version", "")).strip()
                avail = bool(remote_ver and is_newer_version(remote_ver, cur_ver))
                return {
                    "ok": True,
                    "current": cur_ver,
                    "remote": remote_ver or cur_ver,
                    "update_available": avail,
                    "error": None,
                }
        return {
            "ok": False,
            "current": cur_ver,
            "remote": "",
            "update_available": False,
            "error": "Could not reach GitHub update server.",
        }
    except Exception as exc:
        return {
            "ok": False,
            "current": cur_ver,
            "remote": "",
            "update_available": False,
            "error": str(exc),
        }


def check_for_updates_sync(current_version: Optional[str] = None) -> Optional[str]:
    """Fetch remote version with short timeout. Returns newer version string or None."""
    cur_ver = current_version or load_client_version()
    try:
        req = urllib.request.Request(
            UPDATE_CHECK_URL,
            headers={"User-Agent": f"ShitCode-CLI/{cur_ver}"}
        )
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                remote_ver = str(data.get("version", "")).strip()
                if remote_ver and is_newer_version(remote_ver, cur_ver):
                    return remote_ver
    except Exception:
        pass
    return None


def _render_progress_bar(received: int, total: int, label: str = "Downloading Update") -> None:
    """Render a compact single-line terminal progress bar."""
    bar_width = 24
    if total > 0:
        pct = min(100, int((received / total) * 100))
        filled = int((pct / 100) * bar_width)
        bar = "█" * filled + "░" * (bar_width - filled)
        sys.stdout.write(f"\r[*] {label} [{bar}] {pct:3d}%")
    else:
        kb = received // 1024
        sys.stdout.write(f"\r[*] {label} ({kb} KB)...")
    sys.stdout.flush()


def _update_via_github_zip(base_dir: Path, quiet: bool = False) -> bool:
    """Download latest main branch archive from GitHub and overlay updated source files safely."""
    tmp_root = Path(tempfile.mkdtemp(prefix="shitcode_zip_update_"))
    try:
        zip_path = tmp_root / "main.zip"
        req = urllib.request.Request(
            GITHUB_ZIP_URL,
            headers={"User-Agent": f"ShitCode-CLI/{CLIENT_VERSION}"}
        )
        with urllib.request.urlopen(req, timeout=25) as resp, open(zip_path, "wb") as out_f:
            total = int(resp.headers.get("Content-Length") or 0)
            received = 0
            while True:
                chunk = resp.read(16384)
                if not chunk:
                    break
                out_f.write(chunk)
                received += len(chunk)
                if not quiet:
                    _render_progress_bar(received, total, "Downloading Update")
        if not quiet:
            _render_progress_bar(100, 100, "Downloading Update")
            print("", flush=True)

        if not quiet:
            print(f"[*] Applying update safely (preserving config, skills & runtime)...")
        extract_dir = tmp_root / "extracted"
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)

        top_dirs = [p for p in extract_dir.iterdir() if p.is_dir()]
        if not top_dirs:
            return False
        src_root = top_dirs[0]

        for src_item in src_root.rglob("*"):
            rel = src_item.relative_to(src_root)
            if not rel.parts:
                continue
            top = rel.parts[0]
            if top in PROTECTED_TOP_NAMES:
                continue
            dst_item = base_dir / rel
            if src_item.is_dir():
                dst_item.mkdir(parents=True, exist_ok=True)
            else:
                dst_item.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_item, dst_item)
                if dst_item.suffix == ".sh" and os.name != "nt":
                    try:
                        os.chmod(dst_item, 0o755)
                    except Exception:
                        pass
        return True
    except Exception as e:
        if not quiet:
            print(f"{RED}[!] GitHub archive update failed: {e}{RESET}\n")
        return False
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def _sync_dependencies(base_dir: Path, quiet: bool = False) -> None:
    """Install/update requirements.txt inside the active isolated Python environment."""
    if not quiet:
        print(f"[*] Step 3/3: Verifying and installing required dependencies...")
    try:
        req_file = base_dir / "requirements.txt"
        if req_file.exists():
            env = os.environ.copy()
            env["PYTHONNOUSERSITE"] = "1"
            env.pop("PYTHONPATH", None)
            env.pop("PYTHONHOME", None)
            cmd = [
                sys.executable,
                "-m",
                "pip",
                "install",
                "-q",
                "--no-input",
                "--disable-pip-version-check",
                "--no-warn-script-location",
            ]
            if sys.platform == "win32":
                cmd.append("--no-build-isolation")
            cmd.extend(["-r", str(req_file)])
            res = subprocess.run(
                cmd,
                cwd=str(base_dir),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode == 0:
                try:
                    import hashlib
                    rt_env = os.environ.get("SHITCODE_RUNTIME_DIR", "").strip()
                    rt_dir = Path(rt_env).resolve() if rt_env else (base_dir / "resources")
                    if rt_dir.exists():
                        req_hash = hashlib.sha256(req_file.read_bytes()).hexdigest()
                        (rt_dir / ".deps_hash").write_text(req_hash + "\n", encoding="utf-8")
                except Exception:
                    pass
            elif not quiet:
                print(f"{YELLOW}[!] Notice: Dependency update returned non-zero ({res.stderr.strip()}){RESET}")
    except Exception as e:
        if not quiet:
            print(f"{YELLOW}[!] Notice: Dependency update check skipped ({e}){RESET}")


def execute_update_routine(
    root_dir: Optional[Path] = None,
    skip_prompt: bool = False,
    quiet: bool = False,
) -> bool:
    """Perform Git-based or GitHub-archive update of ShitCode CLI with full user-data safety."""
    base_dir = root_dir or ROOT_DIR
    git_bin = shutil.which("git")
    is_git_dir = (base_dir / ".git").is_dir()

    if not skip_prompt:
        try:
            choice = input(
                f"\n{BOLD}{YELLOW}[?] Are you sure you want to update to the latest CLI version? [y/N]: {RESET}"
            ).strip().lower()
            if choice not in ("y", "yes"):
                print(f"  {DIM}[*] Update cancelled.{RESET}\n")
                return False
        except (KeyboardInterrupt, EOFError):
            print(f"\n  {DIM}[*] Update cancelled.{RESET}\n")
            return False

    if not quiet:
        print(f"\n{BOLD}[*] Starting ShitCode CLI update...{RESET}")

    if not git_bin or not is_git_dir:
        ok = _update_via_github_zip(base_dir, quiet=quiet)
        if not ok:
            return False
        _sync_dependencies(base_dir, quiet=quiet)
        new_ver = load_client_version(base_dir)
        if not quiet:
            print(f"\n{GREEN}[+] ShitCode CLI successfully updated to v{new_ver}!{RESET}")
            print(f"{CYAN}    What's new: https://shitcode.in/changelog/{RESET}")
            print(f"{DIM}    If you face any issues using this update, please visit https://shitcode.in/issues{RESET}")
        return True

    if not quiet:
        print(f"[*] Step 1/3: Fetching latest updates from GitHub...")

    skills_dir = base_dir / "skills"
    skills_backup_root: Optional[Path] = None
    skills_backup_dir: Optional[Path] = None
    if skills_dir.is_dir():
        try:
            skills_backup_root = Path(tempfile.mkdtemp(prefix="shitcode_skills_backup_"))
            skills_backup_dir = skills_backup_root / "skills"
            shutil.copytree(skills_dir, skills_backup_dir)
        except Exception as e:
            if not quiet:
                print(f"{YELLOW}[!] Notice: Could not snapshot skills/ directory ({e}).{RESET}")
            skills_backup_dir = None

    def _restore_user_skills() -> int:
        if not skills_backup_dir or not skills_backup_dir.is_dir():
            return 0
        restored = 0
        skills_dir.mkdir(parents=True, exist_ok=True)
        for src_path in skills_backup_dir.rglob("*"):
            rel = src_path.relative_to(skills_backup_dir)
            if rel.as_posix() == ".gitkeep":
                continue
            dst_path = skills_dir / rel
            try:
                if src_path.is_dir():
                    dst_path.mkdir(parents=True, exist_ok=True)
                else:
                    dst_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_path, dst_path)
                    restored += 1
            except Exception as restore_err:
                if not quiet:
                    print(f"{YELLOW}[!] Notice: Could not restore skills/{rel.as_posix()}: {restore_err}{RESET}")
        return restored

    try:
        try:
            res = subprocess.run(
                [git_bin, "fetch", "origin", "main"],
                cwd=str(base_dir),
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                if not quiet:
                    print(f"{RED}[!] Git fetch failed: {res.stderr.strip()}{RESET}\n")
                return False
        except Exception as e:
            if not quiet:
                print(f"{RED}[!] Git fetch error: {e}{RESET}\n")
            return False

        try:
            status_res = subprocess.run(
                [git_bin, "status", "--porcelain"],
                cwd=str(base_dir),
                capture_output=True,
                text=True,
                check=False,
            )
            if status_res.returncode == 0:
                for line in status_res.stdout.splitlines():
                    if "skills/" in line and not line.startswith("??"):
                        file_part = line[3:].strip().strip('"')
                        if " -> " in file_part:
                            file_part = file_part.split(" -> ", 1)[-1].strip('"')
                        subprocess.run(
                            [git_bin, "checkout", "--", file_part],
                            cwd=str(base_dir),
                            capture_output=True,
                            check=False,
                        )
        except Exception:
            pass

        if not quiet:
            print(f"[*] Step 2/3: Pulling latest changes into local client...")
        try:
            res = subprocess.run(
                [git_bin, "pull", "--ff-only", "origin", "main"],
                cwd=str(base_dir),
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                err_text = res.stderr.strip()
                if not quiet:
                    print(f"  {DIM}[*] Resolving local file synchronization with official release...{RESET}")

                capture_untracked = False
                for line in res.stderr.splitlines():
                    if "untracked working tree files would be overwritten" in line:
                        capture_untracked = True
                        continue
                    if capture_untracked:
                        if "Please move or remove" in line or "Aborting" in line:
                            break
                        file_name = line.strip()
                        if file_name and not file_name.replace("\\", "/").startswith("skills/"):
                            colliding_file = base_dir / file_name
                            if colliding_file.is_file():
                                try:
                                    colliding_file.unlink()
                                except Exception:
                                    pass

                res_heal = subprocess.run(
                    [git_bin, "reset", "--hard", "origin/main"],
                    cwd=str(base_dir),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if res_heal.returncode != 0:
                    _restore_user_skills()
                    if not quiet:
                        print(f"{RED}[!] Git update failed: {res_heal.stderr.strip() or err_text}{RESET}\n")
                    return False

                if not quiet:
                    print(f"  {DIM}[+] Local client synchronized cleanly with origin/main.{RESET}")
        except Exception as e:
            _restore_user_skills()
            if not quiet:
                print(f"{RED}[!] Git pull error: {e}{RESET}\n")
            return False

        restored_count = _restore_user_skills()
        if restored_count > 0 and not quiet:
            print(f"  {DIM}[+] Protected {restored_count} user file(s) in skills/ from overwrite.{RESET}")
    finally:
        if skills_backup_root and skills_backup_root.exists():
            shutil.rmtree(skills_backup_root, ignore_errors=True)

    _sync_dependencies(base_dir, quiet=quiet)
    new_ver = load_client_version(base_dir)
    if not quiet:
        print(f"\n{GREEN}[+] ShitCode CLI successfully updated to v{new_ver}!{RESET}")
        print(f"{CYAN}    What's new: https://shitcode.in/changelog/{RESET}")
        print(f"{DIM}    If you face any issues using this update, please visit https://shitcode.in/issues{RESET}")
    return True


def consume_post_update_notice(root_dir: Optional[Path] = None, silent: bool = False) -> Optional[str]:
    """If the CLI was just updated on the previous launch, show a one-time changelog & issues notice.
    Returns the updated version string if a notice was consumed, else None.
    """
    base_dir = root_dir or ROOT_DIR
    marker = base_dir / ".just_updated"
    if not marker.is_file():
        return None
    ver = load_client_version(base_dir)
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("version"):
            ver = str(data["version"]).strip()
    except Exception:
        pass
    try:
        marker.unlink(missing_ok=True)
    except Exception:
        pass
    if not silent:
        print(f"\n{BOLD}{GREEN}[✓] Update finished! Now running ShitCode CLI v{ver}.{RESET}", flush=True)
        print(f"{CYAN}    Check out what's new: https://shitcode.in/changelog/{RESET}", flush=True)
        print(f"{DIM}    If you face any issues using this update, please visit https://shitcode.in/issues{RESET}\n", flush=True)
    return ver


def _write_post_update_marker(base_dir: Path, version: str) -> None:
    try:
        (base_dir / ".just_updated").write_text(
            json.dumps({"version": version}),
            encoding="utf-8",
        )
    except Exception:
        pass


def auto_update_if_needed(root_dir: Optional[Path] = None) -> bool:
    """Check GitHub for a newer CLI release on startup and auto-update seamlessly.

    Returns True if an update was installed (caller should ask the user to restart).
    Never runs if SHITCODE_NO_AUTO_UPDATE=1 or SHITCODE_ALREADY_AUTO_UPDATED=1.
    """
    if os.environ.get("SHITCODE_NO_AUTO_UPDATE") == "1":
        return False
    if os.environ.get("SHITCODE_ALREADY_AUTO_UPDATED") == "1":
        return False
    try:
        from core.config import get_auto_update
        if not get_auto_update():
            return False
    except Exception:
        pass

    base_dir = root_dir or ROOT_DIR
    cur_ver = load_client_version(base_dir)
    remote_ver = check_for_updates_sync(cur_ver)
    if not remote_ver:
        return False

    print(f"\n{GREEN}[*] Downloading Update (v{cur_ver} -> v{remote_ver})...{RESET}", flush=True)
    ok = execute_update_routine(root_dir=base_dir, skip_prompt=True, quiet=False)
    if ok:
        os.environ["SHITCODE_ALREADY_AUTO_UPDATED"] = "1"
        new_ver = load_client_version(base_dir)
        _write_post_update_marker(base_dir, new_ver)
        print(f"\n{BOLD}{GREEN}[✓] Update ready (v{new_ver})! Please restart ShitCode CLI to apply.{RESET}", flush=True)
        print(f"{CYAN}    Check out the changelog: https://shitcode.in/changelog/{RESET}", flush=True)
        print(f"{DIM}    If you face any issues using this update, please visit https://shitcode.in/issues{RESET}\n", flush=True)
        return True
    print(f"{YELLOW}[!] Auto-update skipped; continuing with v{cur_ver}.{RESET}\n", flush=True)
    return False
