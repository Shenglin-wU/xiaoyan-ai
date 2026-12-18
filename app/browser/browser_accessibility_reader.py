"""Browser accessibility reader (開發指令 §二) — UIA-first page understanding for a
normal browser, with an honest signal to fall through to Vision when the page
content isn't exposed to UIA. No extension, no CDP.
"""

from __future__ import annotations

import contextlib
import contextvars

import re
from typing import Any

from app.browser import page_accessibility_service as pas
from app.browser import windows_uia_bridge as uia

_rev = {"n": 0}
# What the page showed at the last read, per window: what is new since then is what
# the last action opened.
_LAST_SEEN: dict[str, set] = {}
# A name with something to read in it; 「》。」 and a lone space are not worth naming.
_WORDS_RE = re.compile(r"[A-Za-z0-9一-鿿]{2,}")


# While the looks after ONE action are taken: {window: what the page showed before it}.
# The page is read until two reads agree, and each read compared itself with the read
# just before - so by the last look nothing 「had appeared」, and the dialog a click
# opened was neither named nor put first under the cap (review before 0.1.93).
_SINCE: contextvars.ContextVar = contextvars.ContextVar("xiaoyan_page_since_the_action", default=None)


@contextlib.contextmanager
def since_before_the_action():
    """Every read inside is compared with the page as it was before the first of them."""
    token = _SINCE.set({})
    try:
        yield
    finally:
        _SINCE.reset(token)


def read_page(handle: str) -> dict[str, Any]:
    """Return {available, source, groups, elements, ...} from UIA. available=False
    means the page content wasn't exposed (caller should use Vision) — never a stop."""
    res = uia.page_elements_for_window(handle)
    if not res.get("available") or not res.get("elements"):
        return {"available": False, "reason": res.get("reason", "no_uia_elements"),
                "full_tree": res.get("full_tree", False)}
    _rev["n"] += 1
    # Every ref names the read it belongs to (page:0:70#12). A ref is a position in ONE read;
    # without its read, an old ref sent with no revision was taken for the newest read and
    # pressed whatever now sat at that position (UIA identity fix, 2026-11-28). Now an old
    # ref is either proven to be the same control (runtime_router._carry_ref_forward) or
    # refused - never quietly another one.
    for e in res["elements"]:
        if e.get("ref") and "#" not in str(e["ref"]):
            e["ref"] = f'{e["ref"]}#{_rev["n"]}'
    seen ={(str(e.get("role") or "").lower(), str(e.get("name") or "")) for e in res["elements"]}
    before = _LAST_SEEN.get(str(handle))
    held = _SINCE.get()
    if held is not None:
        if str(handle) not in held:
            held[str(handle)] = before
        before = held[str(handle)]
    _LAST_SEEN[str(handle)] = seen
    appeared = (seen - before) if before is not None else set()
    # A whole new page is not 「something appeared」; only a part of it changing is.
    if before is not None and len(appeared) > 0.6 * max(len(seen), 1):
        appeared = set()
    groups, relevant = pas.group_elements(res["elements"], first=appeared)
    return {"available": True, "source": "uia", "full_tree": res.get("full_tree", False),
            # Whether this read is ALL of what is on screen (windows_uia_bridge): a read that
            # stopped at its cap never proves a control unique (UIA identity fix, 2026-11-28).
            "complete": bool(res.get("complete")),
            "read_info": {k: res.get(k) for k in (
                "stopped_at_cap", "on_screen_only", "documents_total", "documents_read",
                "documents_inside_another", "documents_unreadable", "elements_vanished")},
            "revision": _rev["n"], "elements": res["elements"], "groups": groups,
            "relevant_elements_count": relevant,
            "just_appeared": sorted(name.strip() for role, name in appeared
                                    if _WORDS_RE.search(name or "")
                                    and role in ("button", "link", "menuitem", "edit",
                                                 "combobox", "checkbox", "radio",
                                                 "tabitem", "text"))[:20]}
