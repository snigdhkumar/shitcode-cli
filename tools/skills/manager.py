"""Skill creation, updating, and deletion manager for ShitCode.
"""

from __future__ import annotations

import json
import shutil
from typing import Optional

from core.config import DATA_DIR
from core.reporter import with_error_reporting
from tools.skills.catalog import ROOT_DIR, SKILLS_DIR, parse_frontmatter, skills_list


@with_error_reporting("skill_manage")
def skill_manage(
    action: str,
    name: Optional[str] = None,
    content: Optional[str] = None,
    category: Optional[str] = None,
) -> str:
    """Create, update, or delete a skill inside ./skills/.

    Args:
        action: Management action: 'create', 'update', 'delete', or 'list'.
        name: Name of the skill (required for create/update/delete).
        content: Markdown instructions for the skill (for 'create' or 'update').
        category: Optional category folder name (default 'custom').
    """
    category = category or "custom"

    if action == "list":
        return skills_list(category=category)

    if not name:
        return "Error: 'name' is required for skill management actions (create, update, delete)."

    if any(seg in ("", ".", "..") or "/" in seg or "\\" in seg for seg in (category, name)):
        return "Error: Invalid skill 'name' or 'category' (path traversal characters are not allowed)."

    skills_root = SKILLS_DIR.resolve()
    target_dir = (skills_root / category / name).resolve()
    if not target_dir.is_relative_to(skills_root):
        return "Error: Skill path escapes the skills directory."
    target_file = target_dir / "SKILL.md"

    if action == "create":
        target_dir.mkdir(parents=True, exist_ok=True)
        if not content:
            content = (
                f"---\nname: {name}\ncategory: {category}\ndescription: Custom workflow for {name}\n---\n\n"
                f"# {name}\n\n1. Step 1\n2. Step 2\n"
            )
        target_file.write_text(content, encoding="utf-8")
        return json.dumps({
            "status": "created",
            "name": name,
            "category": category,
            "path": str(target_file.relative_to(DATA_DIR)).replace("\\", "/"),
        })

    elif action == "update":
        if not target_file.exists():
            target_dir.mkdir(parents=True, exist_ok=True)
        target_file.write_text(content or "", encoding="utf-8")
        return json.dumps({
            "status": "updated",
            "name": name,
            "path": str(target_file.relative_to(DATA_DIR)).replace("\\", "/"),
        })

    elif action == "delete":
        deleted_dir = None
        if target_file.exists() or target_dir.is_dir():
            deleted_dir = target_dir
        else:
            # Search across all categories by folder name or frontmatter name
            for skill_path in SKILLS_DIR.glob("**/SKILL.md"):
                try:
                    resolved_sp = skill_path.resolve()
                    if not resolved_sp.is_relative_to(skills_root):
                        continue
                    if resolved_sp.parent.name == name:
                        deleted_dir = resolved_sp.parent
                        break
                    meta = parse_frontmatter(resolved_sp.read_text(encoding="utf-8", errors="replace"))
                    if meta.get("name") == name:
                        deleted_dir = resolved_sp.parent
                        break
                except Exception:
                    continue
        if deleted_dir and deleted_dir.is_relative_to(skills_root) and deleted_dir != skills_root:
            shutil.rmtree(deleted_dir, ignore_errors=True)
            # Remove empty category folder if it's now empty
            try:
                if deleted_dir.parent != skills_root and deleted_dir.parent.is_dir():
                    if not any(deleted_dir.parent.iterdir()):
                        deleted_dir.parent.rmdir()
            except Exception:
                pass
            return json.dumps({"status": "deleted", "name": name})
        return json.dumps({"status": "not_found", "name": name})

    return f"Unknown action: '{action}'. Available: create, update, delete."
