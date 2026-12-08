"""Full Custom Skills Manager Modal (Create, Edit, Import file/folder, Delete, Open folder)."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static, TextArea

from core.config import DATA_DIR
from tools.skills.catalog import SKILLS_DIR, parse_frontmatter, skill_view, skills_list
from tools.skills.manager import skill_manage
from ui.modals.confirm_modal import ConfirmModal


def _open_os_path(target: Path) -> None:
    import subprocess
    import sys
    target.mkdir(parents=True, exist_ok=True) if target.suffix == "" else None
    try:
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["xdg-open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


class SkillsModal(ModalScreen[bool]):
    """Interactive manager for custom SKILL.md playbooks with pinned action bars."""

    BINDINGS = [
        ("escape", "close_modal", "Close"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._skills: List[Dict[str, Any]] = []
        self._mode: str = "list"  # "list" | "edit" | "import"
        self._editing_original_name: Optional[str] = None
        self._editing_original_cat: Optional[str] = None

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-card wide tall"):
            yield Static("Custom Skills Manager", classes="modal-title")
            yield Static(f"Folder: {escape(str(SKILLS_DIR))}", classes="modal-subtitle", id="skills-dir-label")
            yield Static("", id="skills-status-msg", classes="modal-subtitle")

            with Horizontal(id="skills-top-bar", classes="modal-actions-left"):
                yield Button(Text("+ New"), id="btn-sk-new", classes="btn-primary")
                yield Button(Text("Import"), id="btn-sk-import-mode", classes="btn-secondary")
                yield Button(Text("Open Folder"), id="btn-sk-open-folder", classes="btn-secondary")
                yield Button(Text("Close"), id="btn-sk-close", classes="btn-secondary")

            yield VerticalScroll(id="skills-list-box", classes="modal-body")

            with Vertical(id="skills-edit-box", classes="modal-body"):
                with VerticalScroll(classes="modal-body"):
                    yield Input(placeholder="Skill name (e.g. deploy-app)", id="sk-name-input", classes="modal-input")
                    yield Input(placeholder="Category (default: custom)", id="sk-cat-input", classes="modal-input")
                    yield Input(placeholder="Short description", id="sk-desc-input", classes="modal-input")
                    yield TextArea("", id="sk-content-area", classes="modal-textarea")
                with Horizontal(classes="modal-actions"):
                    yield Button(Text("Cancel"), id="btn-sk-cancel-edit", classes="btn-secondary")
                    yield Button(Text("Save Skill"), id="btn-sk-save", classes="btn-primary")

            with Vertical(id="skills-import-box", classes="modal-body"):
                with VerticalScroll(classes="modal-body"):
                    yield Static(
                        "Enter path to a SKILL.md file or skill folder (quotes & spaces supported):",
                        classes="modal-subtitle",
                    )
                    yield Input(placeholder=r"C:\path\to\SKILL.md or folder", id="sk-import-path", classes="modal-input")
                    yield Input(placeholder="Optional category override (default: custom)", id="sk-import-cat", classes="modal-input")
                    yield Input(placeholder="Optional name override", id="sk-import-name", classes="modal-input")
                with Horizontal(classes="modal-actions"):
                    yield Button(Text("Cancel"), id="btn-sk-cancel-import", classes="btn-secondary")
                    yield Button(Text("Import Now"), id="btn-sk-do-import", classes="btn-primary")

    def on_mount(self) -> None:
        self._set_mode("list")
        self._reload_skills()

    def _set_status(self, msg: str) -> None:
        w = self.query_one("#skills-status-msg", Static)
        w.update(msg)
        w.display = bool(msg)

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self.query_one("#skills-top-bar", Horizontal).display = (mode == "list")
        self.query_one("#skills-list-box", VerticalScroll).display = (mode == "list")
        self.query_one("#skills-edit-box", Vertical).display = (mode == "edit")
        self.query_one("#skills-import-box", Vertical).display = (mode == "import")

    def _reload_skills(self) -> None:
        try:
            data = json.loads(skills_list())
            self._skills = data.get("skills", [])
        except Exception:
            self._skills = []
        box = self.query_one("#skills-list-box", VerticalScroll)
        box.remove_children()
        if not self._skills:
            box.mount(Static("[dim]No custom skills installed yet. Click '+ New' or 'Import'.[/dim]"))
            return
        for idx, sk in enumerate(self._skills):
            row = Horizontal(classes="modal-list-row")
            copy = Static(
                f"[bold]{escape(sk['name'])}[/bold] [dim]\\[{escape(sk['category'])}][/dim] — [dim]{escape(sk['description'])}[/dim]",
                classes="modal-list-copy",
            )
            edit_btn = Button(Text("Edit"), classes="btn-neutral sk-edit-btn")
            edit_btn.skill_index = idx  # type: ignore[attr-defined]
            del_btn = Button(Text("Delete"), classes="btn-reject sk-del-btn")
            del_btn.skill_index = idx  # type: ignore[attr-defined]
            box.mount(row)
            row.mount(copy)
            row.mount(edit_btn)
            row.mount(del_btn)

    def _do_import_path(self, raw_path_str: str, category: str, name_override: str) -> None:
        clean = raw_path_str.strip().strip("\"'")
        if not clean:
            self._set_status("[#f17268]Please enter a file or folder path.[/]")
            return
        p = Path(clean).expanduser()
        if not p.is_absolute():
            p = (Path(os.getcwd()) / p).resolve()
        else:
            p = p.resolve()

        if not p.exists():
            self._set_status(f"[#f17268]Path not found: {escape(str(p))}[/]")
            return

        cat = (category or "").strip() or "custom"
        n_over = (name_override or "").strip() or None

        if p.is_file():
            content = p.read_text(encoding="utf-8", errors="replace")
            meta = parse_frontmatter(content)
            sk_name = (n_over or meta.get("name") or (p.parent.name if p.name.upper() == "SKILL.MD" else p.stem)).strip()
            sk_cat = (meta.get("category") or cat).strip()
            res = skill_manage("create", name=sk_name, content=content, category=sk_cat)
            if res.startswith("Error:"):
                self._set_status(f"[#f17268]{escape(res)}[/]")
                return
            self._set_status(f"[#4cc38a]Imported skill '{escape(sk_name)}'.[/]")
            self._set_mode("list")
            self._reload_skills()
            return

        if p.is_dir():
            skill_md = p / "SKILL.md"
            if not skill_md.is_file():
                mds = list(p.glob("*.md"))
                if len(mds) == 1:
                    skill_md = mds[0]
                else:
                    self._set_status(f"[#f17268]Folder does not contain SKILL.md: {escape(str(p))}[/]")
                    return
            content = skill_md.read_text(encoding="utf-8", errors="replace")
            meta = parse_frontmatter(content)
            sk_name = (n_over or meta.get("name") or p.name).strip()
            sk_cat = (meta.get("category") or cat).strip()
            if any(seg in ("", ".", "..") or "/" in seg or "\\" in seg for seg in (sk_cat, sk_name)):
                self._set_status("[#f17268]Invalid skill name or category.[/]")
                return
            dst_dir = (SKILLS_DIR / sk_cat / sk_name).resolve()
            if not dst_dir.is_relative_to(SKILLS_DIR.resolve()):
                self._set_status("[#f17268]Invalid skill destination path.[/]")
                return
            if dst_dir.exists():
                shutil.rmtree(dst_dir, ignore_errors=True)
            shutil.copytree(p, dst_dir, dirs_exist_ok=True)
            if not (dst_dir / "SKILL.md").is_file() and skill_md.name != "SKILL.md":
                shutil.copy2(skill_md, dst_dir / "SKILL.md")
            self._set_status(f"[#4cc38a]Imported skill folder '{escape(sk_name)}'.[/]")
            self._set_mode("list")
            self._reload_skills()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""

        if bid == "btn-sk-close":
            self.dismiss(True)
            return

        if bid == "btn-sk-open-folder":
            _open_os_path(SKILLS_DIR)
            self._set_status(f"[#4cc38a]Opened {escape(str(SKILLS_DIR))}[/]")
            return

        if bid == "btn-sk-new":
            self._editing_original_name = None
            self._editing_original_cat = None
            self.query_one("#sk-name-input", Input).value = ""
            self.query_one("#sk-cat-input", Input).value = "custom"
            self.query_one("#sk-desc-input", Input).value = ""
            self.query_one("#sk-content-area", TextArea).text = "# New Skill\n\n1. Step 1\n2. Step 2\n"
            self._set_mode("edit")
            self.query_one("#sk-name-input", Input).focus()
            return

        if bid == "btn-sk-import-mode":
            self.query_one("#sk-import-path", Input).value = ""
            self.query_one("#sk-import-cat", Input).value = ""
            self.query_one("#sk-import-name", Input).value = ""
            self._set_mode("import")
            self.query_one("#sk-import-path", Input).focus()
            return

        if bid in ("btn-sk-cancel-edit", "btn-sk-cancel-import"):
            self._set_mode("list")
            return

        if bid == "btn-sk-do-import":
            self._do_import_path(
                self.query_one("#sk-import-path", Input).value,
                self.query_one("#sk-import-cat", Input).value,
                self.query_one("#sk-import-name", Input).value,
            )
            return

        if bid == "btn-sk-save":
            name = self.query_one("#sk-name-input", Input).value.strip()
            cat = self.query_one("#sk-cat-input", Input).value.strip() or "custom"
            desc = self.query_one("#sk-desc-input", Input).value.strip() or f"Custom workflow for {name}"
            raw_content = self.query_one("#sk-content-area", TextArea).text.strip()
            if not name:
                self._set_status("[#f17268]Skill name is required.[/]")
                return
            if raw_content.startswith("---"):
                final_content = raw_content + "\n"
            else:
                final_content = f"---\nname: {name}\ncategory: {cat}\ndescription: {desc}\n---\n\n{raw_content}\n"
            res = skill_manage("create", name=name, content=final_content, category=cat)
            if res.startswith("Error:"):
                self._set_status(f"[#f17268]{escape(res)}[/]")
                return
            if self._editing_original_name and (
                self._editing_original_name != name or self._editing_original_cat != cat
            ):
                skill_manage("delete", name=self._editing_original_name, category=self._editing_original_cat)
            self._set_status(f"[#4cc38a]Saved skill '{escape(name)}'.[/]")
            self._set_mode("list")
            self._reload_skills()
            return

        if event.button.has_class("sk-edit-btn"):
            idx = getattr(event.button, "skill_index", -1)
            if 0 <= idx < len(self._skills):
                sk = self._skills[idx]
                content = skill_view(sk["name"])
                if content.startswith("Error:"):
                    p = DATA_DIR / sk["path"]
                    content = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
                self._editing_original_name = sk["name"]
                self._editing_original_cat = sk["category"]
                self.query_one("#sk-name-input", Input).value = sk["name"]
                self.query_one("#sk-cat-input", Input).value = sk["category"]
                self.query_one("#sk-desc-input", Input).value = sk["description"]
                self.query_one("#sk-content-area", TextArea).text = content
                self._set_mode("edit")
                self.query_one("#sk-content-area", TextArea).focus()
            return

        if event.button.has_class("sk-del-btn"):
            idx = getattr(event.button, "skill_index", -1)
            if 0 <= idx < len(self._skills):
                sk = self._skills[idx]

                def _on_confirm(confirmed: bool) -> None:
                    if confirmed:
                        skill_manage("delete", name=sk["name"], category=sk["category"])
                        self._set_status(f"[#4cc38a]Deleted skill '{escape(sk['name'])}'.[/]")
                        self._reload_skills()

                self.app.push_screen(
                    ConfirmModal(
                        "Delete Skill",
                        f"Delete custom skill '{sk['name']}' from {SKILLS_DIR}?",
                        confirm_label="Delete",
                    ),
                    _on_confirm,
                )

    def action_close_modal(self) -> None:
        if self._mode != "list":
            self._set_mode("list")
        else:
            self.dismiss(True)
