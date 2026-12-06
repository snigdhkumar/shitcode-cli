"""Antigravity-style Safe File Review, Snapshot, Hunk Diff & 3-Way Reverse Merge Engine
for Standalone ShitCode CLI.

Mirrors electron/fileReviewEngine.cjs so terminal CLI users get the exact same safety guarantees:
- First-touch baseline snapshots stored in ~/.shitcode/workspaces/<hash>/snapshots/
- Exact EOL (\r\n vs \n) preservation and atomic temp-file + replace writes
- Line-level unified diff hunks with per-hunk Accept / Reject
- Per-file Reject with 3-way reverse merge when the user manually edited the file after AI
  (stripping only AI changes while preserving manual edits, and flagging conflicts instead of clobbering)
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_LOCK = threading.Lock()


def _sha256(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _path_hash(resolved_path: str) -> str:
    norm = resolved_path.lower() if os.name == "nt" else resolved_path
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def is_outside_workspace(file_path: str, workspace_dir: Optional[str]) -> bool:
    """Return True if file_path resolves outside workspace_dir."""
    if not file_path or not workspace_dir:
        return False
    try:
        fp = Path(file_path).resolve()
        ws = Path(workspace_dir).resolve()
        return not (fp == ws or fp.is_relative_to(ws))
    except Exception:
        ws_s = str(workspace_dir).rstrip("/\\").replace("\\", "/")
        fp_s = str(file_path).replace("\\", "/")
        if os.name == "nt":
            ws_s, fp_s = ws_s.lower(), fp_s.lower()
        return fp_s != ws_s and not fp_s.startswith(ws_s + "/")


def _detect_eol(text: str) -> str:
    if not text:
        return "\r\n" if os.name == "nt" else "\n"
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    return "\r\n" if crlf > lf else "\n"


def _split_lines(text: str) -> List[str]:
    if not text:
        return []
    norm = text.replace("\r\n", "\n")
    lines = norm.split("\n")
    if norm.endswith("\n"):
        lines.pop()
    return lines


def _join_lines(lines: List[str], eol: str, trailing_nl: bool = True) -> str:
    if not lines:
        return ""
    return eol.join(lines) + (eol if trailing_nl else "")


def atomic_write_file(file_path: Path, content: str) -> None:
    """Atomically write UTF-8 text preserving exact line endings."""
    file_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = file_path.parent / f".{file_path.name}.sc-tmp-{os.getpid()}-{secrets.token_hex(4)}"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(content)
    try:
        os.replace(tmp, file_path)
    except Exception:
        with open(file_path, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


def _read_raw_text(file_path: Path, max_bytes: int = 2_000_000) -> Optional[str]:
    try:
        if not file_path.is_file() or file_path.stat().st_size > max_bytes:
            return None
        with open(file_path, "r", encoding="utf-8", errors="replace", newline="") as f:
            return f.read()
    except Exception:
        return None


def _diff_ops(old_lines: List[str], new_lines: List[str]) -> List[Dict[str, Any]]:
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    ops: List[Dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                ops.append({
                    "type": "ctx",
                    "oldLine": i1 + offset + 1,
                    "newLine": j1 + offset + 1,
                    "text": old_lines[i1 + offset],
                })
        elif tag in ("delete", "replace"):
            for idx in range(i1, i2):
                ops.append({"type": "del", "oldLine": idx + 1, "newLine": None, "text": old_lines[idx]})
            if tag == "replace":
                for jdx in range(j1, j2):
                    ops.append({"type": "add", "oldLine": None, "newLine": jdx + 1, "text": new_lines[jdx]})
        elif tag == "insert":
            for jdx in range(j1, j2):
                ops.append({"type": "add", "oldLine": None, "newLine": jdx + 1, "text": new_lines[jdx]})
    return ops


def build_hunks(
    old_lines: List[str],
    new_lines: List[str],
    display_path: str,
    context_lines: int = 3,
) -> Dict[str, Any]:
    ops = _diff_ops(old_lines, new_lines)
    changed_indices: List[int] = []
    lines_added = 0
    lines_removed = 0
    for idx, op in enumerate(ops):
        if op["type"] == "add":
            lines_added += 1
            changed_indices.append(idx)
        elif op["type"] == "del":
            lines_removed += 1
            changed_indices.append(idx)

    if not changed_indices:
        return {"hunks": [], "diff": "", "lines_added": 0, "lines_removed": 0}

    ranges: List[List[int]] = []
    for idx in changed_indices:
        start = max(0, idx - context_lines)
        end = min(len(ops) - 1, idx + context_lines)
        if not ranges or start > ranges[-1][1] + 1:
            ranges.append([start, end])
        else:
            ranges[-1][1] = max(ranges[-1][1], end)

    hunks: List[Dict[str, Any]] = []
    diff_lines = [f"--- a/{display_path}", f"+++ b/{display_path}"]

    for h_idx, (start, end) in enumerate(ranges):
        sl = ops[start : end + 1]
        old_start: Optional[int] = None
        new_start: Optional[int] = None
        old_count = 0
        new_count = 0
        for op in sl:
            if op["type"] == "ctx":
                if old_start is None:
                    old_start = op["oldLine"]
                if new_start is None:
                    new_start = op["newLine"]
                old_count += 1
                new_count += 1
            elif op["type"] == "del":
                if old_start is None:
                    old_start = op["oldLine"]
                old_count += 1
            elif op["type"] == "add":
                if new_start is None:
                    new_start = op["newLine"]
                new_count += 1

        if old_start is None:
            prev_old = 0
            for k in range(start - 1, -1, -1):
                if ops[k]["oldLine"] is not None:
                    prev_old = ops[k]["oldLine"]
                    break
            old_start = prev_old
        if new_start is None:
            prev_new = 0
            for k in range(start - 1, -1, -1):
                if ops[k]["newLine"] is not None:
                    prev_new = ops[k]["newLine"]
                    break
            new_start = prev_new

        header = f"@@ -{old_start},{old_count} +{new_start},{new_count} @@"
        diff_lines.append(header)
        for op in sl:
            prefix = "+" if op["type"] == "add" else ("-" if op["type"] == "del" else " ")
            diff_lines.append(prefix + op["text"])

        hunks.append({
            "index": h_idx,
            "header": header,
            "oldStart": old_start,
            "oldCount": old_count,
            "newStart": new_start,
            "newCount": new_count,
            "lines": sl,
        })

    return {
        "hunks": hunks,
        "diff": "\n".join(diff_lines)[:45000],
        "lines_added": lines_added,
        "lines_removed": lines_removed,
    }


def three_way_merge(
    base_lines: List[str],
    ours_lines: List[str],
    theirs_lines: List[str],
) -> Dict[str, Any]:
    """3-way line merge: base=ai_content, ours=current_disk, theirs=baseline_content."""
    def extract_edits(from_lines: List[str], to_lines: List[str]) -> List[Dict[str, Any]]:
        matcher = difflib.SequenceMatcher(None, from_lines, to_lines, autojunk=False)
        edits = []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                continue
            edits.append({"start": i1, "end": i2, "inserted": to_lines[j1:j2]})
        return edits

    ours_edits = extract_edits(base_lines, ours_lines)
    theirs_edits = extract_edits(base_lines, theirs_lines)

    conflict_lines: List[int] = []
    for oe in ours_edits:
        for te in theirs_edits:
            overlaps = (
                (oe["start"] < te["end"] and te["start"] < oe["end"])
                or (oe["start"] == oe["end"] and te["start"] == te["end"] and oe["start"] == te["start"])
                or (oe["start"] == oe["end"] and te["start"] < oe["start"] < te["end"])
                or (te["start"] == te["end"] and oe["start"] < te["start"] < oe["end"])
            )
            if overlaps:
                same = (
                    oe["start"] == te["start"]
                    and oe["end"] == te["end"]
                    and oe["inserted"] == te["inserted"]
                )
                if not same:
                    conflict_lines.append(min(oe["start"], te["start"]) + 1)

    if conflict_lines:
        return {"ok": False, "conflict": True, "conflict_lines": conflict_lines}

    combined = sorted(ours_edits + theirs_edits, key=lambda e: e["start"])
    merged: List[str] = []
    cursor = 0
    for ed in combined:
        if ed["start"] < cursor:
            continue
        merged.extend(base_lines[cursor : ed["start"]])
        merged.extend(ed["inserted"])
        cursor = ed["end"]
    merged.extend(base_lines[cursor:])
    return {"ok": True, "conflict": False, "lines": merged}


def _get_store_paths(workspace_dir: Optional[str] = None) -> Tuple[Path, Path]:
    from core.session_state import _resolve_session_dir
    sdir = _resolve_session_dir()
    snaps = sdir / "snapshots"
    snaps.mkdir(parents=True, exist_ok=True)
    index_file = sdir / "pending_changes.json"
    return snaps, index_file


def _load_index(index_file: Path) -> List[Dict[str, Any]]:
    try:
        if index_file.is_file():
            data = json.loads(index_file.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return []


def _save_index(index_file: Path, entries: List[Dict[str, Any]]) -> None:
    try:
        index_file.parent.mkdir(parents=True, exist_ok=True)
        index_file.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _snap_path(snaps_dir: Path, resolved_path: str) -> Path:
    return snaps_dir / f"{_path_hash(resolved_path)}.json"


def _load_snap(snaps_dir: Path, resolved_path: str) -> Optional[Dict[str, Any]]:
    sp = _snap_path(snaps_dir, resolved_path)
    try:
        if sp.is_file():
            return json.loads(sp.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


def _save_snap(snaps_dir: Path, resolved_path: str, snap: Dict[str, Any]) -> None:
    snaps_dir.mkdir(parents=True, exist_ok=True)
    _snap_path(snaps_dir, resolved_path).write_text(json.dumps(snap), encoding="utf-8")


def _remove_snap(snaps_dir: Path, resolved_path: str) -> None:
    try:
        _snap_path(snaps_dir, resolved_path).unlink(missing_ok=True)
    except Exception:
        pass


def record_file_change(fc: Dict[str, Any], workspace_dir: Optional[str] = None) -> Dict[str, Any]:
    """Record a file change in standalone CLI mode, preserving the first-touch baseline snapshot."""
    with _LOCK:
        snaps_dir, index_file = _get_store_paths(workspace_dir)
        entries = _load_index(index_file)

        resolved_path = str(Path(fc.get("resolved_path") or fc.get("path") or "").resolve())
        display_path = str(fc.get("path") or resolved_path)
        norm_key = resolved_path.lower() if os.name == "nt" else resolved_path

        existing_idx = -1
        for i, e in enumerate(entries):
            ek = str(e.get("resolvedPath") or e.get("path") or "")
            if (ek.lower() if os.name == "nt" else ek) == norm_key:
                existing_idx = i
                break

        existing = entries[existing_idx] if existing_idx >= 0 else None
        is_pending = existing is not None and existing.get("reviewStatus", "pending") == "pending"
        snap = _load_snap(snaps_dir, resolved_path) if is_pending else None

        after_content = fc.get("after_content")
        if not isinstance(after_content, str):
            after_content = _read_raw_text(Path(resolved_path))

        existed_before = (
            bool(snap["existedBefore"])
            if snap is not None
            else bool(fc.get("existed_before", fc.get("tool") != "write_file"))
        )

        if snap is None:
            before_content = fc.get("before_content") if isinstance(fc.get("before_content"), str) else ""
            if (not existed_before) or isinstance(fc.get("before_content"), str):
                snap = {
                    "resolvedPath": resolved_path,
                    "displayPath": display_path,
                    "existedBefore": existed_before,
                    "baselineContent": before_content,
                    "baselineHash": _sha256(before_content),
                    "baselineTrailingNl": before_content.endswith("\n"),
                    "aiContent": after_content or "",
                    "aiHash": _sha256(after_content or ""),
                    "eol": _detect_eol(before_content if existed_before else (after_content or "")),
                }
                _save_snap(snaps_dir, resolved_path, snap)
        elif after_content is not None:
            snap["aiContent"] = after_content
            snap["aiHash"] = _sha256(after_content)
            _save_snap(snaps_dir, resolved_path, snap)

        computed = (
            build_hunks(_split_lines(snap["baselineContent"]), _split_lines(after_content or ""), display_path)
            if snap is not None and after_content is not None
            else {"hunks": [], "diff": fc.get("diff", ""), "lines_added": fc.get("lines_added", 0), "lines_removed": fc.get("lines_removed", 0)}
        )

        entry = {
            "path": display_path,
            "resolvedPath": resolved_path,
            "tool": fc.get("tool", "edit"),
            "existedBefore": existed_before,
            "reviewStatus": "pending",
            "hasSnapshot": snap is not None,
            "lines_added": computed["lines_added"],
            "lines_removed": computed["lines_removed"],
            "updatedAt": datetime.now(timezone.utc).isoformat(),
        }
        if existing_idx >= 0:
            entries[existing_idx] = entry
        else:
            entries.insert(0, entry)
        _save_index(index_file, entries[:80])
        return {**entry, "hunks": computed["hunks"], "diff": computed["diff"]}


def list_pending_changes(workspace_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return all currently pending file changes with fresh live hunks computed from disk."""
    with _LOCK:
        snaps_dir, index_file = _get_store_paths(workspace_dir)
        entries = _load_index(index_file)
        pending: List[Dict[str, Any]] = []
        for entry in entries:
            if entry.get("reviewStatus", "pending") != "pending":
                continue
            resolved_path = entry.get("resolvedPath") or str(Path(entry["path"]).resolve())
            snap = _load_snap(snaps_dir, resolved_path)
            if not snap:
                pending.append({**entry, "hasSnapshot": False, "hunks": [], "diff": ""})
                continue
            current = _read_raw_text(Path(resolved_path)) or ""
            computed = build_hunks(_split_lines(snap["baselineContent"]), _split_lines(current), entry["path"])
            pending.append({
                **entry,
                "resolvedPath": resolved_path,
                "existedBefore": bool(snap.get("existedBefore", True)),
                "hasSnapshot": True,
                "lines_added": computed["lines_added"],
                "lines_removed": computed["lines_removed"],
                "hunks": computed["hunks"],
                "diff": computed["diff"],
            })
        return pending


def review_file_change(
    file_path: str,
    action: str,
    hunk_index: Optional[int] = None,
    workspace_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Accept or Reject a single hunk or entire pending file safely."""
    with _LOCK:
        snaps_dir, index_file = _get_store_paths(workspace_dir)
        entries = _load_index(index_file)
        norm_target = file_path.lower() if os.name == "nt" else file_path
        idx = -1
        for i, e in enumerate(entries):
            a = str(e.get("path") or "")
            b = str(e.get("resolvedPath") or "")
            if (a.lower() if os.name == "nt" else a) == norm_target or (b.lower() if os.name == "nt" else b) == norm_target:
                idx = i
                break
        if idx < 0:
            return {"ok": False, "error": "File change not found."}

        entry = entries[idx]
        resolved_path = entry.get("resolvedPath") or str(Path(entry["path"]).resolve())
        p = Path(resolved_path)
        snap = _load_snap(snaps_dir, resolved_path)

        if action == "accept" and hunk_index is None:
            _remove_snap(snaps_dir, resolved_path)
            entries[idx]["reviewStatus"] = "accepted"
            _save_index(index_file, entries)
            return {"ok": True, "status": "accepted"}

        if snap is None:
            return {"ok": False, "error": "No pre-edit baseline snapshot available for this file."}

        current_content = _read_raw_text(p) or ""
        current_lines = _split_lines(current_content)
        base_lines = _split_lines(snap["baselineContent"])

        # Per-hunk accept or reject
        if hunk_index is not None and hunk_index >= 0:
            computed = build_hunks(base_lines, current_lines, entry["path"])
            hunks = computed["hunks"]
            if hunk_index >= len(hunks):
                return {"ok": False, "error": f"Hunk #{hunk_index + 1} is no longer present."}
            hunk = hunks[hunk_index]

            if action == "accept":
                replacement = [ln["text"] for ln in hunk["lines"] if ln["type"] != "del"]
                start_i = hunk["oldStart"] if hunk["oldCount"] == 0 else hunk["oldStart"] - 1
                next_base = base_lines[:start_i] + replacement + base_lines[start_i + hunk["oldCount"] :]
                next_base_text = _join_lines(next_base, snap["eol"], snap.get("baselineTrailingNl", True) or current_content.endswith("\n"))
                snap["baselineContent"] = next_base_text
                snap["baselineHash"] = _sha256(next_base_text)
                snap["existedBefore"] = True
                rem = build_hunks(next_base, current_lines, entry["path"])
                if not rem["hunks"]:
                    _remove_snap(snaps_dir, resolved_path)
                    entries[idx]["reviewStatus"] = "accepted"
                    _save_index(index_file, entries)
                    return {"ok": True, "status": "accepted"}
                _save_snap(snaps_dir, resolved_path, snap)
                entries[idx]["lines_added"] = rem["lines_added"]
                entries[idx]["lines_removed"] = rem["lines_removed"]
                _save_index(index_file, entries)
                return {"ok": True, "status": "pending", "remaining_hunks": len(rem["hunks"])}

            if action == "reject":
                orig_slice = [ln["text"] for ln in hunk["lines"] if ln["type"] != "add"]
                start_i = hunk["newStart"] if hunk["newCount"] == 0 else hunk["newStart"] - 1
                next_cur = current_lines[:start_i] + orig_slice + current_lines[start_i + hunk["newCount"] :]
                trailing = current_content.endswith("\n") if current_content else snap.get("baselineTrailingNl", True)
                next_text = _join_lines(next_cur, snap["eol"], trailing)
                rem = build_hunks(base_lines, next_cur, entry["path"])
                if not rem["hunks"] and not snap.get("existedBefore", True):
                    p.unlink(missing_ok=True)
                    _remove_snap(snaps_dir, resolved_path)
                    entries[idx]["reviewStatus"] = "rejected"
                    _save_index(index_file, entries)
                    return {"ok": True, "status": "rejected"}
                atomic_write_file(p, next_text)
                snap["aiContent"] = next_text
                snap["aiHash"] = _sha256(next_text)
                if not rem["hunks"]:
                    _remove_snap(snaps_dir, resolved_path)
                    entries[idx]["reviewStatus"] = "rejected"
                    _save_index(index_file, entries)
                    return {"ok": True, "status": "rejected"}
                _save_snap(snaps_dir, resolved_path, snap)
                entries[idx]["lines_added"] = rem["lines_added"]
                entries[idx]["lines_removed"] = rem["lines_removed"]
                _save_index(index_file, entries)
                return {"ok": True, "status": "pending", "remaining_hunks": len(rem["hunks"])}

        # Full-file reject with 3-way reverse merge safety guard
        if action == "reject":
            if _sha256(current_content) == snap["aiHash"]:
                if not snap.get("existedBefore", True):
                    p.unlink(missing_ok=True)
                else:
                    atomic_write_file(p, snap["baselineContent"])
                _remove_snap(snaps_dir, resolved_path)
                entries[idx]["reviewStatus"] = "rejected"
                _save_index(index_file, entries)
                return {"ok": True, "status": "rejected"}

            merge = three_way_merge(_split_lines(snap["aiContent"]), current_lines, base_lines)
            if not merge["ok"]:
                return {
                    "ok": False,
                    "conflict": True,
                    "error": f"Manual edits conflict with AI changes near line {merge['conflict_lines'][0]}. Reject individual hunks or resolve manually.",
                }
            merged_text = _join_lines(merge["lines"], snap["eol"], current_content.endswith("\n") or snap.get("baselineTrailingNl", True))
            if not snap.get("existedBefore", True) and merged_text.strip() == "":
                p.unlink(missing_ok=True)
            else:
                atomic_write_file(p, merged_text)
            _remove_snap(snaps_dir, resolved_path)
            entries[idx]["reviewStatus"] = "rejected"
            _save_index(index_file, entries)
            return {"ok": True, "status": "rejected", "merged_preserved_manual_edits": True}

        return {"ok": False, "error": f"Unknown action: {action}"}


def review_all_file_changes(action: str, workspace_dir: Optional[str] = None) -> Dict[str, Any]:
    pending = list_pending_changes(workspace_dir)
    conflicts: List[Dict[str, str]] = []
    processed = 0
    for item in pending:
        res = review_file_change(item["path"], action, None, workspace_dir)
        if res.get("ok"):
            processed += 1
        else:
            conflicts.append({"path": item["path"], "error": res.get("error", "Failed")})
    return {"ok": len(conflicts) == 0, "processed": processed, "conflicts": conflicts}
