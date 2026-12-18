"""Page accessibility service (開發指令 §三/§五).

Normalizes the Companion extension's raw page payload into the agent's element /
group / media shape, so the rest of 小言 treats extension-provided structure the
same way it treats a Playwright snapshot — relevant groups to the model, full
elements kept local. Pure + offline-testable.
"""

from __future__ import annotations

import re
from typing import Any

from app.browser import extension_protocol as proto

_GROUP_ROLES = {
    # Windows UIA calls a text field 「edit」: without it every field the owner's Chrome
    # showed was dropped - a Google Form's 表單標題 / 問題 never reached the model, which
    # typed only where a new question happened to put the cursor (2026-10-15).
    "forms": {"textbox", "edit", "searchbox", "combobox", "checkbox", "radio", "input", "search",
              "spinbutton", "listbox", "slider", "switch"},
    # 「option」: a choice a type-ahead or list box is offering right now.
    "primary_actions": {"button", "menuitem", "option", "tab", "submit"},
    "result_links": {"link", "video", "video_result"},
    "media": {"video", "audio", "player"},
    "dialogs": {"dialog", "alertdialog"},
}
_GROUP_CAP = 20
# A search box suggests too, but nothing has to be chosen there: Enter runs the search.
_SEARCH_BOX_RE = re.compile(r"搜尋|搜索|查詢|search", re.I)


# What the model is shown of a field's value. The page read keeps all of it (up to
# windows_uia_bridge.FIELD_VALUE_MAX, so a long post can be read back whole); every snapshot
# handing a 60,000-character post to the model again would cost far more than it says.
VALUE_SHOWN_MAX = 300


def shown_value(value):
    if not isinstance(value, str) or len(value) <= VALUE_SHOWN_MAX:
        return value
    return value[:VALUE_SHOWN_MAX] + f"…（共 {len(value)} 字）"


def group_elements(elements: list[dict], first: set | None = None) -> tuple[dict, int]:
    """Elements by kind, each kind capped. `first` are (role, name) pairs that just
    appeared - a dialog, a menu, the next step - and go to the front: in page order
    YouTube's upload window came after 20 header buttons and was cut off, so the
    model never saw 「選取檔案」."""
    groups: dict[str, list[dict]] = {k: [] for k in _GROUP_ROLES}
    if first:
        elements = sorted(elements, key=lambda e: ((str(e.get("role") or "").lower(),
                                                    str(e.get("name") or "")) not in first))
    # An open menu's items are what is picked next, and they sit late in page order:
    # Gemini's 「下載歌曲」 menu (影片 / 僅音訊 MP3) came after 20 buttons and was cut off
    # when nothing told the snapshot it had just appeared (2026-10-19).
    # The choices a type-ahead offers after typing are the same: picked next, late in the page.
    elements = sorted(elements, key=lambda e: str(e.get("role") or "").lower() not in ("menuitem", "option"))
    for e in elements:
        role = (e.get("role") or "").lower()
        # A NAMED list is a chooser (a Google Form's 「問題類型」, a list of options to
        # pick): offered with the fields so browser_select_option can be used on it.
        # Unnamed lists are page content (results, menus) and stay out.
        if role == "list" and str(e.get("name") or "").strip():
            item = {"ref": e.get("ref"), "role": role, "name": e.get("name"),
                    "bounds": e.get("bounds"), "choose_with": "browser_select_option"}
            if e.get("value"):
                item["value"] = shown_value(e["value"])          # what it shows now
            groups["forms"].append(item)
            continue
        for g, roles in _GROUP_ROLES.items():
            if role in roles:
                item = {"ref": e.get("ref"), "role": role,
                        "name": e.get("name"), "bounds": e.get("bounds")}
                if e.get("value") not in (None, ""):
                    item["value"] = shown_value(e["value"])          # what the field holds now
                if e.get("suggests") and not _SEARCH_BOX_RE.search(str(e.get("name") or "")):
                    # Type-then-choose (a category, a city): the text is typed AND one of
                    # the choices the page then offers is picked - one call does both.
                    item["choose_with"] = "browser_select_option"
                    item["fill"] = "type_then_choose"
                groups[g].append(item)
    relevant = sum(len(v) for v in groups.values())
    groups = {g: v[:_GROUP_CAP] for g, v in groups.items() if v}
    return groups, relevant


def normalize_snapshot(raw: dict, *, revision: int) -> dict[str, Any]:
    """raw: the extension's tab payload. Returns {url,title,page_type,elements,
    groups,relevant_elements_count,media}."""
    raw = proto.scrub(raw or {})
    elements = [proto.normalize_element(e, revision=revision, index=i)
                for i, e in enumerate(raw.get("visible_elements") or [])]
    groups, relevant = group_elements(elements)
    media = raw.get("media") or {}
    return {
        "url": raw.get("url", ""),
        "title": raw.get("title", ""),
        "page_type": raw.get("page_type", ""),
        "revision": revision,
        "elements": elements,                 # kept local
        "groups": groups,                     # model-facing
        "relevant_elements_count": relevant,
        "media": {
            "playing": bool(media.get("playing", False)),
            "paused": bool(media.get("paused", False)),
            "current_time": float(media.get("current_time", 0) or 0),
            "duration": float(media.get("duration", 0) or 0),
        },
    }
