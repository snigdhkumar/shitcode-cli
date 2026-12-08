"""Offline / pre-connection CLI subcommands for ShitCode CLI.

Runs cleanly before starting any WebSocket tunnel so users can:
- View dedicated CLI help & topic guides (`shitcode help [topic]`)
- Inspect or open the `shitcode-cli` install folder (`shitcode path`, `shitcode open [skills]`)
- Manage custom skills (`shitcode skills list|add|import|view|remove|open`)
- Inspect config, token, workspace, and available MCP tools offline
- Uninstall cleanly (`shitcode uninstall [-y] [--keep-data]`)
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from core.config import (
    CONFIG_FILE,
    DATA_DIR,
    ROOT_DIR,
    is_internal_client_path,
    load_config,
    reset_device_token,
    set_device_token,
    set_workspace_dir,
)
from core.updater import CLIENT_VERSION, load_client_version
from tools.skills.catalog import SKILLS_DIR, parse_frontmatter, skill_view, skills_list
from tools.skills.manager import skill_manage
from ui.theme import AMBER, BOLD, CYAN, DIM, GREEN, ORANGE, RED, RESET, YELLOW


def _open_in_file_manager(target: Path) -> bool:
    """Open a folder or file in the OS file manager / default editor."""
    target.mkdir(parents=True, exist_ok=True) if target.suffix == "" else None
    try:
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
            return True
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        subprocess.Popen(["xdg-open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception as e:
        print(f"{RED}[!] Could not open {target}: {e}{RESET}")
        return False


def _open_in_editor(target: Path) -> None:
    """Open a skill markdown file in the user's preferred editor."""
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    try:
        if editor:
            subprocess.run(shlex.split(editor, posix=(os.name != "nt")) + [str(target)])
        elif os.name == "nt":
            subprocess.Popen(["notepad.exe", str(target)])
        else:
            _open_in_file_manager(target)
    except Exception:
        pass


def print_cli_help(topic: Optional[str] = None) -> int:
    """Render a clean, dedicated CLI manual (or topic-specific guide)."""
    ver = load_client_version()
    t = (topic or "").strip().lower()

    if t == "skills":
        print(f"""
{ORANGE}╭─ ShitCode CLI — Custom Skills Guide ───────────────────────────────────╮{RESET}
{ORANGE}│{RESET}  Teach your AI reusable workflows stored in {CYAN}shitcode-cli/skills/{RESET}        {ORANGE}│{RESET}
{ORANGE}╰────────────────────────────────────────────────────────────────────────╯{RESET}

{BOLD}Commands (work before or during a session):{RESET}
  {GREEN}shitcode skills{RESET}                               List installed custom skills
  {GREEN}shitcode skills add <name>{RESET}                    Create a new skill template
  {GREEN}shitcode skills add <name> --file guide.md{RESET}    Create from an existing Markdown file
  {GREEN}shitcode skills add <name> --category dev{RESET}     Place under a custom category
  {GREEN}shitcode skills import <file-or-folder>{RESET}       Import a SKILL.md or skill folder
  {GREEN}shitcode skills view <name>{RESET}                   Print a skill's instructions
  {GREEN}shitcode skills remove <name>{RESET}                 Delete a custom skill
  {GREEN}shitcode skills open{RESET}                          Open the skills folder in File Explorer

{BOLD}Skills Directory:{RESET}
  {CYAN}{SKILLS_DIR}{RESET}
""")
        return 0

    if t == "setup":
        print(f"""
{ORANGE}╭─ ShitCode CLI — Quick Setup Guide ─────────────────────────────────────╮{RESET}
{ORANGE}│{RESET}  Connect ChatGPT, Claude, Gemini, or Grok to your PC in 3 steps        {ORANGE}│{RESET}
{ORANGE}╰────────────────────────────────────────────────────────────────────────╯{RESET}

  {BOLD}1. Get your Client Token:{RESET}
     Sign in at {CYAN}https://dashboard.shitcode.in{RESET} -> Devices -> Copy permanent Client Token.

  {BOLD}2. Save token & start from any project folder:{RESET}
     {GREEN}shitcode token set sc_client_...{RESET}
     {GREEN}cd your-project && shitcode .{RESET}

  {BOLD}3. Connect your AI chatbot:{RESET}
     Add {CYAN}https://api.shitcode.in/mcp{RESET} as a custom MCP connector and approve sign-in.

  {DIM}Full walkthrough & video: https://shitcode.in/tutorial/{RESET}
""")
        return 0

    if t == "permissions":
        print(f"""
{ORANGE}╭─ ShitCode CLI — Permission Policies ───────────────────────────────────╮{RESET}
{ORANGE}│{RESET}  Control what your AI assistant can run automatically                  {ORANGE}│{RESET}
{ORANGE}╰────────────────────────────────────────────────────────────────────────╯{RESET}

  {BOLD}--policy auto{RESET}            Auto-approve all tool calls (default)
  {BOLD}--policy workspace_only{RESET}  Allow workspace file edits; prompt for shell/outside actions
  {BOLD}--policy ask_everytime{RESET}   Ask before every modifying command (alias: -p / --ask-permission)
  {BOLD}--policy custom{RESET}          Use per-tool allow / ask / disallow rules

  {DIM}While connected, type {BOLD}/permissions{RESET}{DIM} anytime to switch policies live.{RESET}
""")
        return 0

    if t == "browser":
        print(f"""
{ORANGE}╭─ ShitCode CLI — Browser Engine Commands ───────────────────────────────╮{RESET}
{ORANGE}╰────────────────────────────────────────────────────────────────────────╯{RESET}

  {GREEN}shitcode browser status{RESET}    Show Playwright Chromium installation & profile size
  {GREEN}shitcode browser install{RESET}   Download/repair the isolated Chromium browser
  {GREEN}shitcode browser open{RESET}      Launch the ShitCode browser window manually
  {GREEN}shitcode browser close{RESET}     Close the active automation browser session
  {GREEN}shitcode browser clean{RESET}     Clear saved browser profile/cookies
""")
        return 0

    if t == "uninstall":
        print(f"""
{ORANGE}╭─ ShitCode CLI — Uninstalling ──────────────────────────────────────────╮{RESET}
{ORANGE}╰────────────────────────────────────────────────────────────────────────╯{RESET}

  {GREEN}shitcode uninstall{RESET}              Prompt and remove shitcode-cli + PATH entry
  {GREEN}shitcode uninstall -y{RESET}           Uninstall without confirmation prompt
  {GREEN}shitcode uninstall --keep-data{RESET}  Remove CLI files but keep config.json, skills/, .shitcode/

  {DIM}On Windows, you can also uninstall via Settings -> Apps -> Installed apps -> ShitCode CLI.{RESET}
""")
        return 0

    print(f"""
{ORANGE}╭────────────────────────────────────────────────────────────────────────╮{RESET}
{ORANGE}│{RESET}  {BOLD}{ORANGE}ShitCode CLI{RESET} {DIM}v{ver}{RESET}  —  {BOLD}Connect your AI assistant to your computer{RESET}      {ORANGE}│{RESET}
{ORANGE}╰────────────────────────────────────────────────────────────────────────╯{RESET}

{BOLD}USAGE{RESET}
  {GREEN}shitcode{RESET}                          Start and connect using your saved workspace
  {GREEN}shitcode .{RESET}                        Start scoped to the current directory
  {GREEN}shitcode <folder>{RESET}                 Start scoped to a specific project folder
  {GREEN}shitcode <command> [args]{RESET}         Run an offline CLI command (no connection started)

{BOLD}COMMANDS (WORK BEFORE CONNECTING){RESET}
  {CYAN}help [topic]{RESET}       Show this guide (topics: skills, setup, permissions, browser, uninstall)
  {CYAN}path{RESET}               Show where shitcode-cli, skills/, and config.json are installed
  {CYAN}open [skills]{RESET}      Open the shitcode-cli folder (or skills/) in File Explorer
  {CYAN}skills ...{RESET}         Manage custom AI skills (list, add, import, view, remove, open)
  {CYAN}config{RESET}             Show version, install path, workspace, token status, and policy
  {CYAN}token [cmd]{RESET}        Manage Client Token (show | set <token> | reset)
  {CYAN}workspace [path]{RESET}   View or set the default project workspace directory
  {CYAN}tools{RESET}              List all available MCP tools by category
  {CYAN}browser <cmd>{RESET}      Manage browser engine (status | install | open | close | clean)
  {CYAN}update [-y]{RESET}        Update shitcode-cli to the latest GitHub release
  {CYAN}uninstall [-y]{RESET}     Uninstall shitcode-cli cleanly (supports --keep-data)
  {CYAN}version{RESET}            Print installed ShitCode CLI version

{BOLD}FLAGS{RESET}
  {DIM}-t, --token <tok>{RESET}        Use a specific Client Token
  {DIM}-w, --workspace <dir>{RESET}    Start in a specific workspace directory
  {DIM}-p, --ask-permission{RESET}     Ask confirmation before modifying commands
  {DIM}--policy <mode>{RESET}          auto | workspace_only | ask_everytime | custom
  {DIM}--no-auto-update{RESET}         Skip startup GitHub update check

{BOLD}WHILE CONNECTED (INTERACTIVE SLASH COMMANDS){RESET}
  {DIM}/diff  /permissions  /skills  /context  /workspace  /path  /status  /tools  /help  /quit{RESET}

{BOLD}INSTALL FOLDER{RESET}
  {DIM}{ROOT_DIR}{RESET}

{BOLD}LINKS{RESET}
  Dashboard: {CYAN}https://dashboard.shitcode.in{RESET}  ·  Guide: {CYAN}https://shitcode.in/tutorial/{RESET}
""")
    return 0


def handle_path_command() -> int:
    """Print exact locations of shitcode-cli, skills/, config.json, and context storage."""
    context_root = DATA_DIR / ".shitcode" / "workspaces"
    print(f"\n{ORANGE}╭─ ShitCode CLI Locations ───────────────────────────────────────────────╮{RESET}")
    print(f"  {BOLD}Install Folder:{RESET}  {CYAN}{ROOT_DIR}{RESET}")
    print(f"  {BOLD}Skills Folder:{RESET}   {CYAN}{SKILLS_DIR}{RESET}")
    print(f"  {BOLD}Config File:{RESET}     {CYAN}{CONFIG_FILE}{RESET}")
    print(f"  {BOLD}Context Store:{RESET}   {CYAN}{context_root}{RESET}")
    print(f"{ORANGE}╰────────────────────────────────────────────────────────────────────────╯{RESET}")
    print(f"  {DIM}Tip: Run {BOLD}shitcode open{RESET}{DIM} or {BOLD}shitcode open skills{RESET}{DIM} to open directly in your file manager.{RESET}\n")
    return 0


def handle_open_command(args: List[str]) -> int:
    """Open the shitcode-cli install folder or skills/ folder in File Explorer / file manager."""
    sub = args[0].lower() if args else ""
    if sub in ("skills", "skill"):
        SKILLS_DIR.mkdir(parents=True, exist_ok=True)
        print(f"{GREEN}[+] Opening skills folder:{RESET} {SKILLS_DIR}")
        return 0 if _open_in_file_manager(SKILLS_DIR) else 1
    if sub in ("config", "settings"):
        print(f"{GREEN}[+] Opening config file:{RESET} {CONFIG_FILE}")
        return 0 if _open_in_file_manager(CONFIG_FILE.parent) else 1
    print(f"{GREEN}[+] Opening shitcode-cli folder:{RESET} {ROOT_DIR}")
    return 0 if _open_in_file_manager(ROOT_DIR) else 1


def handle_config_command() -> int:
    """Print current CLI configuration summary offline."""
    cfg = load_config()
    ver = load_client_version()
    tok = (cfg.get("client_token") or cfg.get("device_token") or "").strip()
    masked = f"{tok[:10]}...{tok[-6:]}" if len(tok) > 16 else ("(set)" if tok else "(not configured)")
    ws = cfg.get("workspace_dir") or "(not set)"
    policy = cfg.get("tool_policy") or ("ask_everytime" if cfg.get("ask_permission") else "auto")

    print(f"\n{CYAN}╭─ ShitCode CLI Configuration ───────────────────────────────────────────╮{RESET}")
    print(f"  {BOLD}Version:{RESET}         v{ver}")
    print(f"  {BOLD}Install Folder:{RESET}  {ROOT_DIR}")
    print(f"  {BOLD}Config File:{RESET}     {CONFIG_FILE}")
    print(f"  {BOLD}Client Token:{RESET}    {masked}")
    print(f"  {BOLD}Workspace:{RESET}       {ws}")
    print(f"  {BOLD}Tool Policy:{RESET}     {policy}")
    print(f"{CYAN}╰────────────────────────────────────────────────────────────────────────╯{RESET}\n")
    return 0


def handle_token_command(args: List[str]) -> int:
    """Offline token management: show | set <token> | reset."""
    sub = args[0].lower() if args else "show"
    if sub in ("show", "status", "view"):
        cfg = load_config()
        tok = (cfg.get("client_token") or cfg.get("device_token") or "").strip()
        masked = f"{tok[:10]}...{tok[-6:]}" if len(tok) > 16 else "(not configured)"
        print(f"\n{CYAN}● Client Token:{RESET} {masked}")
        print(f"  {DIM}Config: {CONFIG_FILE}{RESET}")
        print(f"  {DIM}Set a token: {BOLD}shitcode token set sc_client_...{RESET}{DIM}  |  Reset: {BOLD}shitcode token reset{RESET}\n")
        return 0
    if sub == "set":
        if len(args) < 2 or not args[1].strip():
            print(f"{YELLOW}Usage: shitcode token set <sc_client_...>{RESET}")
            return 1
        set_device_token(args[1].strip())
        print(f"{GREEN}[+] Client Token saved to {CONFIG_FILE}.{RESET}")
        return 0
    if sub in ("reset", "clear", "remove"):
        reset_device_token()
        print(f"{GREEN}[+] Stored Client Token cleared from {CONFIG_FILE}.{RESET}")
        return 0
    print(f"{YELLOW}Usage: shitcode token [show | set <token> | reset]{RESET}")
    return 1


def handle_workspace_command(args: List[str]) -> int:
    """Offline workspace viewer/setter."""
    if not args:
        cfg = load_config()
        ws = cfg.get("workspace_dir") or "(not set)"
        print(f"\n{AMBER}● Default Workspace:{RESET} {ws}")
        print(f"  {DIM}Change it with: {BOLD}shitcode workspace <path>{RESET}{DIM} (or run {BOLD}shitcode .{RESET}{DIM} in any folder){RESET}\n")
        return 0
    raw = " ".join(args).strip("\"' ")
    if raw == ".":
        caller_cwd = os.environ.get("SHITCODE_CALLER_CWD") or os.getcwd()
        target = Path(caller_cwd).resolve()
    else:
        target = Path(raw).expanduser().resolve()
    if is_internal_client_path(target):
        print(f"{RED}[!] Cannot set workspace to the internal shitcode-cli directory.{RESET}")
        return 1
    if not target.is_dir():
        print(f"{RED}[!] Directory does not exist: {target}{RESET}")
        return 1
    set_workspace_dir(str(target))
    print(f"{GREEN}[+] Default workspace set to:{RESET} {target}")
    return 0


def _import_skill_from_path(src_str: str, category: str = "custom", name_override: Optional[str] = None) -> int:
    """Import an existing SKILL.md file or skill folder into shitcode-cli/skills/."""
    clean_src = src_str.strip().strip("\"'")
    caller_cwd = os.environ.get("SHITCODE_CALLER_CWD") or os.getcwd()
    raw_path = Path(clean_src).expanduser()
    if raw_path.is_absolute():
        src = raw_path.resolve()
    else:
        cand_cwd = (Path(os.getcwd()) / raw_path).resolve()
        cand_caller = (Path(caller_cwd) / raw_path).resolve()
        src = cand_cwd if cand_cwd.exists() else cand_caller

    if not src.exists():
        print(f"{RED}[!] Path not found: {src}{RESET}")
        return 1

    if src.is_file():
        content = src.read_text(encoding="utf-8", errors="replace")
        meta = parse_frontmatter(content)
        skill_name = (name_override or meta.get("name") or (src.parent.name if src.name.upper() == "SKILL.MD" else src.stem)).strip()
        skill_cat = (meta.get("category") or category or "custom").strip()
        res = skill_manage("create", name=skill_name, content=content, category=skill_cat)
        if res.startswith("Error:"):
            print(f"{RED}[!] {res}{RESET}")
            return 1
        info = json.loads(res)
        print(f"{GREEN}[+] Imported skill '{skill_name}' -> {DATA_DIR / info['path']}{RESET}")
        return 0

    if src.is_dir():
        skill_md = src / "SKILL.md"
        if not skill_md.is_file():
            # Look for any single .md file inside
            md_files = list(src.glob("*.md"))
            if len(md_files) == 1:
                skill_md = md_files[0]
            else:
                print(f"{RED}[!] Folder does not contain SKILL.md: {src}{RESET}")
                return 1
        content = skill_md.read_text(encoding="utf-8", errors="replace")
        meta = parse_frontmatter(content)
        skill_name = (name_override or meta.get("name") or src.name).strip()
        skill_cat = (meta.get("category") or category or "custom").strip()
        if any(seg in ("", ".", "..") or "/" in seg or "\\" in seg for seg in (skill_cat, skill_name)):
            print(f"{RED}[!] Invalid skill name or category.{RESET}")
            return 1
        dst_dir = (SKILLS_DIR / skill_cat / skill_name).resolve()
        if dst_dir.exists():
            shutil.rmtree(dst_dir)
        shutil.copytree(src, dst_dir)
        if not (dst_dir / "SKILL.md").is_file() and skill_md.name != "SKILL.md":
            shutil.copy2(skill_md, dst_dir / "SKILL.md")
        print(f"{GREEN}[+] Imported skill folder '{skill_name}' -> {dst_dir}{RESET}")
        return 0

    return 1


def handle_skills_command(args: List[str], in_session: bool = False) -> int:
    """Manage custom skills inside shitcode-cli/skills/."""
    prefix = "/skills" if in_session else "shitcode skills"
    sub = args[0].lower() if args else "list"
    rest = args[1:] if len(args) > 1 else []

    if sub in ("help", "-h", "--help"):
        print(f"""
{ORANGE}╭─ ShitCode Custom Skills ───────────────────────────────────────────────╮{RESET}
  {GREEN}{prefix}{RESET}                               List installed skills
  {GREEN}{prefix} add <name> [--edit]{RESET}           Create a new skill
  {GREEN}{prefix} import <file-or-folder>{RESET}       Import a SKILL.md or skill folder
  {GREEN}{prefix} view <name>{RESET}                    Print a skill's instructions
  {GREEN}{prefix} edit <name>{RESET}                    Open a skill in your editor
  {GREEN}{prefix} remove <name>{RESET}                  Delete a skill
  {GREEN}{prefix} open{RESET}                           Open the skills folder
{ORANGE}╰────────────────────────────────────────────────────────────────────────╯{RESET}
  {DIM}Skills folder: {SKILLS_DIR}{RESET}
""")
        return 0

    if sub in ("list", "ls"):
        cat = rest[0] if rest else None
        raw = skills_list(category=cat)
        data = json.loads(raw)
        items = data.get("skills", [])
        print(f"\n{ORANGE}╭─ ShitCode Custom Skills ({len(items)}) ─────────────────────────────────────────╮{RESET}")
        if not items:
            print(f"  {DIM}No custom skills installed yet.{RESET}")
            print(f"  {DIM}Create one: {BOLD}{prefix} add my-workflow{RESET}")
            print(f"  {DIM}Import one: {BOLD}{prefix} import path/to/SKILL.md{RESET}")
        else:
            for item in items:
                print(f"  {GREEN}•{RESET} {BOLD}{item['name']}{RESET} {DIM}[{item['category']}]{RESET} — {item['description']}")
                print(f"    {DIM}{DATA_DIR / item['path']}{RESET}")
            print(f"\n  {DIM}Manage: {BOLD}{prefix} view <name>{RESET}{DIM} · {BOLD}{prefix} edit <name>{RESET}{DIM} · {BOLD}{prefix} remove <name>{RESET}{DIM} · {BOLD}{prefix} import <path>{RESET}")
        print(f"{ORANGE}╰────────────────────────────────────────────────────────────────────────╯{RESET}")
        print(f"  {DIM}Skills folder: {SKILLS_DIR}{RESET}\n")
        return 0

    if sub == "open":
        SKILLS_DIR.mkdir(parents=True, exist_ok=True)
        print(f"{GREEN}[+] Opening skills folder:{RESET} {SKILLS_DIR}")
        return 0 if _open_in_file_manager(SKILLS_DIR) else 1

    if sub in ("add", "create", "new"):
        if not rest:
            print(f"{YELLOW}Usage: {prefix} add <name> [--category <cat>] [--file <path.md>] [--edit]{RESET}")
            return 1
        name = rest[0].strip()
        category = "custom"
        file_src: Optional[str] = None
        open_edit = False
        i = 1
        while i < len(rest):
            tok = rest[i]
            if tok in ("--category", "-c") and i + 1 < len(rest):
                category = rest[i + 1].strip()
                i += 2
            elif tok in ("--file", "-f") and i + 1 < len(rest):
                file_src = rest[i + 1].strip()
                i += 2
            elif tok in ("--edit", "-e"):
                open_edit = True
                i += 1
            else:
                i += 1

        content: Optional[str] = None
        if file_src:
            clean_src = file_src.strip().strip("\"'")
            caller_cwd = os.environ.get("SHITCODE_CALLER_CWD") or os.getcwd()
            fp_raw = Path(clean_src).expanduser()
            if fp_raw.is_absolute():
                fp = fp_raw.resolve()
            else:
                cand_cwd = (Path(os.getcwd()) / fp_raw).resolve()
                cand_caller = (Path(caller_cwd) / fp_raw).resolve()
                fp = cand_cwd if cand_cwd.exists() else cand_caller
            if not fp.is_file():
                print(f"{RED}[!] Source file not found: {fp}{RESET}")
                return 1
            content = fp.read_text(encoding="utf-8", errors="replace")

        res = skill_manage("create", name=name, content=content, category=category)
        if res.startswith("Error:"):
            print(f"{RED}[!] {res}{RESET}")
            return 1
        info = json.loads(res)
        full_path = DATA_DIR / info["path"]
        print(f"{GREEN}[+] Created skill '{name}' at:{RESET} {full_path}")
        if open_edit:
            _open_in_editor(full_path)
        else:
            print(f"  {DIM}Edit with {BOLD}{prefix} edit {name}{RESET}{DIM} or open folder via {BOLD}{prefix} open{RESET}{DIM}.{RESET}")
        return 0

    if sub == "import":
        if not rest:
            print(f"{YELLOW}Usage: {prefix} import <file-or-folder> [--category <cat>] [--name <name>]{RESET}")
            return 1
        category = "custom"
        name_override: Optional[str] = None
        path_parts: List[str] = []
        i = 0
        while i < len(rest):
            if rest[i] in ("--category", "-c") and i + 1 < len(rest):
                category = rest[i + 1].strip()
                i += 2
            elif rest[i] in ("--name", "-n") and i + 1 < len(rest):
                name_override = rest[i + 1].strip()
                i += 2
            else:
                path_parts.append(rest[i])
                i += 1
        src_path = " ".join(path_parts).strip()
        return _import_skill_from_path(src_path, category=category, name_override=name_override)

    if sub in ("view", "show", "cat"):
        if not rest:
            print(f"{YELLOW}Usage: {prefix} view <name>{RESET}")
            return 1
        out = skill_view(rest[0].strip())
        if out.startswith("Error:"):
            print(f"{RED}[!] {out}{RESET}")
            return 1
        print(f"\n{out}\n")
        return 0

    if sub == "edit":
        if not rest:
            print(f"{YELLOW}Usage: {prefix} edit <name>{RESET}")
            return 1
        name = rest[0].strip()
        target_file: Optional[Path] = None
        for sk in SKILLS_DIR.glob("**/SKILL.md"):
            if sk.parent.name == name:
                target_file = sk
                break
            try:
                meta = parse_frontmatter(sk.read_text(encoding="utf-8", errors="replace"))
                if meta.get("name") == name:
                    target_file = sk
                    break
            except Exception:
                pass
        if not target_file or not target_file.is_file():
            print(f"{RED}[!] Skill '{name}' not found in {SKILLS_DIR}.{RESET}")
            return 1
        print(f"{GREEN}[+] Opening '{name}' in editor:{RESET} {target_file}")
        _open_in_editor(target_file)
        return 0

    if sub in ("remove", "delete", "rm"):
        if not rest:
            print(f"{YELLOW}Usage: {prefix} remove <name> [--category <cat>]{RESET}")
            return 1
        name = rest[0].strip()
        category = "custom"
        if len(rest) >= 3 and rest[1] in ("--category", "-c"):
            category = rest[2].strip()
        res = skill_manage("delete", name=name, category=category)
        info = json.loads(res) if res.startswith("{") else {}
        if info.get("status") == "deleted":
            print(f"{GREEN}[+] Removed skill '{name}'.{RESET}")
            return 0
        print(f"{YELLOW}[!] Skill '{name}' not found in {SKILLS_DIR}.{RESET}")
        return 1

    print(f"{YELLOW}Unknown skills command '{sub}'. Try: {prefix} list | add | import | view | edit | remove | open{RESET}")
    return 1


def handle_uninstall_command(args: List[str]) -> int:
    """Invoke the platform-native ShitCode CLI uninstaller cleanly."""
    yes = any(a.lower() in ("-y", "--yes") for a in args)
    keep_data = any(a.lower() == "--keep-data" for a in args)

    if os.name == "nt":
        script = ROOT_DIR / "uninstall.ps1"
        if not script.is_file():
            print(f"{RED}[!] Uninstaller script not found at {script}.{RESET}")
            return 1
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
        if yes:
            cmd.append("-Yes")
        if keep_data:
            cmd.append("-KeepData")
        res = subprocess.run(cmd)
        return res.returncode

    script = ROOT_DIR / "uninstall.sh"
    if not script.is_file():
        print(f"{RED}[!] Uninstaller script not found at {script}.{RESET}")
        return 1
    cmd = ["bash", str(script)]
    if yes:
        cmd.append("-y")
    if keep_data:
        cmd.append("--keep-data")
    res = subprocess.run(cmd)
    return res.returncode
