"""Smart Element Locator and Progressive Matching Heuristics for ShitCode Browser.
Resolves targets via CSS/XPath/role engines, combined ARIA role union, placeholder, label, and text.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict

_INTERACTIVE_ROLES = ("button", "link", "tab", "menuitem", "option", "combobox", "checkbox", "radio")
_CSS_TAG_SELECTOR_RE = re.compile(
    r"^(?:[a-zA-Z][a-zA-Z0-9_-]*(?:\[[^\]]+\]|\.[a-zA-Z_-][a-zA-Z0-9_-]*|#[a-zA-Z_-][a-zA-Z0-9_-]*|:[a-zA-Z-]+(?:\([^)]*\))?)+|[a-zA-Z][a-zA-Z0-9_-]*\s*[>+~]\s*.+)$"
)


def _is_direct_selector(target: str) -> bool:
    if target.startswith(("#", ".", "//", "xpath=", "css=", "[", "text=", "role=", "id=", "data-testid=")):
        return True
    if _CSS_TAG_SELECTOR_RE.match(target):
        return True
    return False


async def smart_locate(page: Any, target: str, wait_mode: bool = False) -> Any:
    """Resolve an element on the page with minimal Playwright round-trips.
    When wait_mode=True (e.g. wait_for / assert_visible), returns a lazy union locator
    without pre-evaluating count() == 0 so async DOM elements are waited on reliably.
    """
    target = target.strip()

    # 0. Handle pseudo-selectors like button:has-text("...") or :text("...") with resilient fallback
    text_match = re.search(r':(?:has-text|text)\((["\']?)(.*?)\1\)', target, re.IGNORECASE)
    if text_match:
        inner_text = text_match.group(2).strip()
        if wait_mode:
            base_loc = page.locator(target).first
            if inner_text:
                return base_loc.or_(page.get_by_text(inner_text, exact=False).first).first
            return base_loc
        try:
            exact_loc = page.locator(target).first
            if await exact_loc.count() > 0:
                return exact_loc
        except Exception:
            pass

        if inner_text:
            combined = (
                page.get_by_role("option", name=inner_text, exact=False)
                .or_(page.get_by_role("button", name=inner_text, exact=False))
                .or_(page.get_by_text(inner_text, exact=False))
                .first
            )
            try:
                if await combined.count() > 0:
                    return combined
            except Exception:
                pass
            return page.locator(f":is(button, div, span, li, a, [role='option'], [role='button']):has-text({json.dumps(inner_text)})").first

    # 1. Direct CSS / XPath / Playwright selector engines (including tag+attr CSS like button[type="submit"])
    if _is_direct_selector(target):
        return page.locator(target).first

    if wait_mode:
        role_union = page.get_by_role(_INTERACTIVE_ROLES[0], name=target, exact=False)
        for role in _INTERACTIVE_ROLES[1:]:
            role_union = role_union.or_(page.get_by_role(role, name=target, exact=False))
        input_union = page.get_by_placeholder(target, exact=False).or_(page.get_by_label(target, exact=False))
        text_union = page.get_by_text(target, exact=False)
        return role_union.or_(input_union).or_(text_union).first

    # 2. Combined ARIA Role union (1 round-trip instead of 8 sequential checks)
    try:
        role_union = page.get_by_role(_INTERACTIVE_ROLES[0], name=target, exact=False)
        for role in _INTERACTIVE_ROLES[1:]:
            role_union = role_union.or_(page.get_by_role(role, name=target, exact=False))
        role_first = role_union.first
        if await role_first.count() > 0:
            return role_first
    except Exception:
        pass

    # 3. Combined Input Placeholder + Form Label union (1 round-trip instead of 2)
    try:
        input_union = page.get_by_placeholder(target, exact=False).or_(page.get_by_label(target, exact=False)).first
        if await input_union.count() > 0:
            return input_union
    except Exception:
        pass

    # 4. Visible Text across any element
    try:
        loc = page.get_by_text(target, exact=False).first
        if await loc.count() > 0:
            return loc
    except Exception:
        pass

    # 5. Fallback: Interactive elements matching text, then raw locator
    try:
        loc = page.locator(f":is(button, div, span, li, a, [role='option'], [role='button']):has-text({json.dumps(target)})").first
        if await loc.count() > 0:
            return loc
    except Exception:
        pass

    return page.locator(target).first


async def get_page_hints(page: Any) -> Dict[str, Any]:
    """Extract available buttons, inputs, and dropdown options on the current page to assist failure diagnosis."""
    if not page:
        return {}
    try:
        hint_script = """
        () => {
            const buttons = Array.from(document.querySelectorAll('button, [role="button"], input[type="submit"], input[type="button"], a.btn, a.button'))
                .map(b => (b.innerText || b.value || b.getAttribute('aria-label') || '').trim())
                .filter(t => t.length > 0 && t.length < 40)
                .slice(0, 10);
            const inputs = Array.from(document.querySelectorAll('input:not([type="hidden"]), textarea, select'))
                .map(i => (i.placeholder || i.name || i.getAttribute('aria-label') || '').trim())
                .filter(t => t.length > 0 && t.length < 40)
                .slice(0, 10);
            const options = Array.from(document.querySelectorAll('[role="option"], [role="menuitem"], .cursor-pointer'))
                .map(o => (o.innerText || '').trim())
                .filter(t => t.length > 0 && t.length < 40 && !buttons.includes(t))
                .slice(0, 10);
            return { buttons, inputs, options };
        }
        """
        return await page.evaluate(hint_script)
    except Exception:
        return {}
