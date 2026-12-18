"""What a read-only look keeps besides the recognition itself (2026-12-09, before the first
look at a Page a test account manages).

The first observations (M9-C, 11-17/18) kept what was recognised - platform, identity
matched or not, the names of entries with the account masked, dialog sizes. To tie a Page
to its address later, and to know where its composer really is on a given screen, four more
things are needed, and they are gathered here:

  * `page_ref`   - which page this was: the KIND of its address and, for a test account's
                   destination only, the address itself without query or fragment (a Page's
                   id or user name is what a binding step will be checked against). For the
                   owner's own personal account only the kind is kept, never the address.
  * `identity`   - what the screen offered as evidence of who acts (kinds of signs, how
                   strong), and when it could not be told, WHY, in words the owner can read.
  * `controls`   - where the composer entry, its box, the media entry and the publish button
                   are: role, masked label, the box on screen and inside the window, whether
                   they lie inside a dialog. Identified only - nothing here presses anything.
  * `geometry`   - the window, its monitor and the DPI of each, so a position read on one
                   screen can be understood on another.

Added the same day, for a Page a person account manages (none of it seen on a real Page yet):

  * `who_acts`   - whether the screen names the PAGE or the PERSON account as who acts, per
                   use (post / comment / acting / current), and whether a switch is offered.
  * `management` - what on the screen only a manager of the Page would be shown, and what
                   only a visitor would. Candidate signs from the public interface: visible
                   evidence, never proof of who manages the Page.
  * `levels`     - for each part of the composer, the UI Automation kinds from the control
                   upwards (kinds and sizes only) and whether anything lies on top of it.
                   Asked by a hit test at the control's own middle: reading, nothing moves.

Never kept: page text, what a field holds, passwords, verification codes, other people's
names, pictures. Everything is pure except `geometry` and `hierarchy`, which only ASK
Windows / UI Automation."""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

# Path words that are the platform's own sections, not an account's user name.
_NOT_A_USER_NAME = frozenset({
    "home", "home.php", "watch", "marketplace", "groups", "pages", "gaming", "events", "friends", "bookmarks",
    "notifications", "messages", "settings", "login", "login.php", "checkpoint", "recover", "help", "me",
    "profile.php", "people", "stories", "reel", "reels", "search", "hashtag", "photo", "photos", "videos",
    "latest", "business", "ads", "saved", "memories", "explore", "direct", "accounts", "p", "tv"})

# Kinds of address that name ONE page of the platform.
ONE_PAGE = ("numeric_id", "username", "asset_id", "group_id", "group_name")

_WHY = {
    "identity_unknown": "畫面上沒有任何地方寫明現在是用誰的身分（沒有「以○○的身分」或寫著名字的發文入口，別人的大頭貼不算）。",
    "wrong_account": "畫面明確寫出的身分是另一個帳號，不是這次要核對的帳號。",
    "identity_conflict": "畫面上同時明確寫出兩個不同的身分，分不出現在會用哪一個。",
    "identity_not_confirmed": "頁面沒有明確寫出這個帳號，只憑其他線索不足以確認。",
    "acting_as_person": "畫面是用個人身分看這個粉專的樣子（有「切換」或追蹤／發訊息按鈕，沒有發文入口），不是粉專身分。",
    "sign_in_wall": "頁面要求登入，看不到帳號。",
    "security_check": "頁面要求帳號安全驗證，沒有往下看。",
    "interface_unrecognized": "這個畫面的結構認不出來（不是動態、個人檔案或發文框）。",
    "group_not_member": "這個帳號不是社團成員，看不到發文入口。",
    "unexpected_dialog": "畫面上有一個不認得的視窗擋著。",
}
_IDENTITY_REASONS = ("identity_unknown", "wrong_account", "identity_conflict", "identity_not_confirmed",
                     "acting_as_person")


def page_ref(url: str, *, keep_address: bool) -> dict[str, Any]:
    """Pure. What the address says about WHICH page this is."""
    try:
        u = urlparse(str(url or ""))
    except ValueError:
        return {"kind": "unreadable", "identifies_one_page": False}
    host = (u.hostname or "").lower()
    path = re.sub(r"/+", "/", u.path or "/").rstrip("/") or "/"
    query = parse_qs(u.query or "")
    first = path.strip("/").split("/")[0].lower() if path != "/" else ""
    kind, keep_query = "other", ""
    if path.endswith("/profile.php") and (query.get("id") or [""])[0].isdigit():
        kind, keep_query = "numeric_id", "?id=" + query["id"][0]
    elif (query.get("asset_id") or [""])[0].isdigit():
        kind, keep_query = "asset_id", "?asset_id=" + query["asset_id"][0]
    elif (m := re.fullmatch(r"/groups/([^/]+)", path)):
        kind = "group_id" if m.group(1).isdigit() else "group_name"
    elif re.fullmatch(r"/people/[^/]+/\d+", path) or re.fullmatch(r"/\d{5,}", path):
        kind = "numeric_id"
    elif path == "/":
        kind = "home"
    elif re.fullmatch(r"/@?[A-Za-z0-9._\-]{2,}", path) and first.lstrip("@") not in _NOT_A_USER_NAME:
        kind = "username"
    elif first in _NOT_A_USER_NAME:
        kind = "platform_section"
    one = kind in ONE_PAGE
    out: dict[str, Any] = {"host": host, "kind": kind, "identifies_one_page": one,
                           "local_test_page": host in ("127.0.0.1", "localhost") or host.endswith(".localhost")}
    if keep_address and one and u.scheme in ("http", "https"):
        port = f":{u.port}" if u.port else ""
        out["address"] = f"{u.scheme}://{host}{port}{path}{keep_query}"
    out["address_kept"] = "address" in out
    return out


def identity_evidence(rec: dict) -> dict[str, Any]:
    """Pure. What the screen offered about who acts, and - when it was not enough - why."""
    ident = rec.get("identity") or {}
    reasons = [r for r in rec.get("hold_reasons") or [] if r in _WHY]
    strength = ("strong" if ident.get("enough_for_unattended_post") else
                "page_structure" if ident.get("by_structure") else
                "avatar_only" if ident.get("weak") else
                "carried_from_an_earlier_look" if ident.get("carried_from_look_before_click") else "none")
    recognised = bool(ident.get("matches_expected"))
    return {"recognised": recognised, "strength": strength,
            "kinds_of_signs_seen": sorted(str(s) for s in ident.get("sources") or []),
            "names_seen": len(ident.get("seen") or []),
            "enough_for_an_unattended_post": bool(ident.get("enough_for_unattended_post")),
            "structure": ident.get("structure"),
            "why_not": [] if recognised and strength == "strong" else
                       [r for r in reasons if r in _IDENTITY_REASONS] or
                       (["avatar_only"] if strength == "avatar_only" else
                        ["structure_only"] if strength == "page_structure" else reasons),
            "explained": [_WHY[r] for r in reasons] +
                         (["只看到這個帳號的大頭貼，畫面沒有明確寫出發文身分；可以繼續看，但不足以在沒人看著時發文。"]
                          if strength == "avatar_only" else []) +
                         (["畫面沒有寫出發文身分，但結構像是粉專身分（有發文入口，沒有「切換」或追蹤／發訊息按鈕）。"
                           "這是從一個真實粉專歸納的候選判斷：可以繼續看，不足以發文、綁定或解除暫停。"]
                          if strength == "page_structure" else [])}


def _box(bounds: Any) -> Optional[list[int]]:
    if isinstance(bounds, dict):
        bounds = [bounds.get(k) for k in ("left", "top", "right", "bottom")]
    try:
        left, top, right, bottom = (int(round(float(v))) for v in bounds)
    except (TypeError, ValueError):
        return None
    return [left, top, right, bottom] if right > left and bottom > top else None


def _within(box: list[int], outer: Optional[list[int]]) -> bool:
    return bool(outer) and box[0] >= outer[0] - 2 and box[1] >= outer[1] - 2 \
        and box[2] <= outer[2] + 2 and box[3] <= outer[3] + 2


_PARTS = (("composer_entry", "composer_entries"), ("composer_box", "composer_box"),
          ("media_entry", "media_entries"), ("publish_control", "publish_controls"))
_DIALOG_ROLES = ("dialog", "window")


def controls(obs: dict, rec: dict, masked: dict, window_rect: Optional[list[int]] = None) -> list[dict[str, Any]]:
    """Pure. Where the parts of the composer are. `rec`: the recognition with its real names
    (used only to find the elements); `masked`: the same recognition as it is stored
    (`recognize.redacted`) - the labels kept are the masked ones, position for position."""
    elements = [e for e in obs.get("elements") or [] if isinstance(e, dict)]
    dialogs = [b for b in (_box(e.get("bounds")) for e in elements
                           if str(e.get("role") or "").lower() in _DIALOG_ROLES) if b]
    out: list[dict[str, Any]] = []
    for part, key in _PARTS:
        labels = list(masked.get(key) or [])
        for i, name in enumerate(rec.get(key) or []):
            same = [e for e in elements if str(e.get("name") or "") == str(name)]
            row: dict[str, Any] = {"part": part, "label": labels[i] if i < len(labels) else "（未保留）",
                                   "controls_with_this_name": len(same)}
            if not same:
                row["position"] = "not_found_among_the_controls_read"      # e.g. a box named by its window
                out.append(row)
                continue
            el = same[0]
            row["role"] = str(el.get("role") or "")
            box = _box(el.get("bounds"))
            if box is None:
                row["position"] = "no_box_reported"
            else:
                row["on_screen"] = box
                row["size"] = [box[2] - box[0], box[3] - box[1]]
                row["inside_a_dialog"] = any(_within(box, d) and d != box for d in dialogs)
                if window_rect:
                    row["in_window"] = [box[0] - window_rect[0], box[1] - window_rect[1]]
                    row["inside_the_window"] = _within(box, window_rect)
            out.append(row)
    return out


def geometry(handle: Any) -> dict[str, Any]:
    """The window, its monitor and the DPI of each. Only ASKS Windows (no window is moved,
    fronted or sized); anything that cannot be read is said, never guessed."""
    out: dict[str, Any] = {"readable": False}
    try:
        import ctypes
        from ctypes import wintypes

        from app.desktop import dpi_scaling

        hwnd = int(str(handle))
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.IsWindow.argtypes, u.IsWindow.restype = [wintypes.HWND], wintypes.BOOL
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        u.IsZoomed.argtypes, u.IsZoomed.restype = [wintypes.HWND], wintypes.BOOL
        u.MonitorFromWindow.argtypes, u.MonitorFromWindow.restype = [wintypes.HWND, wintypes.DWORD], wintypes.HMONITOR
        out["process_dpi_awareness"] = dpi_scaling.awareness()
        try:
            out["system_dpi"] = int(u.GetDpiForSystem())
        except Exception:  # noqa: BLE001 - an older Windows
            out["system_dpi"] = None
        if not u.IsWindow(hwnd):
            out["why"] = "not_a_window"
            return out
        rect, client, origin = wintypes.RECT(), wintypes.RECT(), wintypes.POINT(0, 0)
        if not u.GetWindowRect(hwnd, ctypes.byref(rect)):
            out["why"] = "window_rect_unreadable"
            return out
        out["window"] = [rect.left, rect.top, rect.right, rect.bottom]
        if u.GetClientRect(hwnd, ctypes.byref(client)) and u.ClientToScreen(hwnd, ctypes.byref(origin)):
            out["client_area"] = [origin.x, origin.y, origin.x + client.right, origin.y + client.bottom]
        out["maximized"] = bool(u.IsZoomed(hwnd))
        try:
            u.GetDpiForWindow.argtypes, u.GetDpiForWindow.restype = [wintypes.HWND], wintypes.UINT
            out["window_dpi"] = int(u.GetDpiForWindow(hwnd)) or None
        except Exception:  # noqa: BLE001
            out["window_dpi"] = None
        mon = u.MonitorFromWindow(hwnd, 2)                      # MONITOR_DEFAULTTONEAREST

        class _Info(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        info = _Info()
        info.cbSize = ctypes.sizeof(_Info)
        u.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_Info)]
        if mon and u.GetMonitorInfoW(mon, ctypes.byref(info)):
            m = info.rcMonitor
            out["monitor"] = [m.left, m.top, m.right, m.bottom]
            out["monitor_is_primary"] = bool(info.dwFlags & 1)
            try:
                x, y = wintypes.UINT(0), wintypes.UINT(0)
                shcore = ctypes.WinDLL("shcore")
                shcore.GetDpiForMonitor.argtypes = [wintypes.HMONITOR, ctypes.c_int, ctypes.POINTER(wintypes.UINT),
                                                    ctypes.POINTER(wintypes.UINT)]
                if shcore.GetDpiForMonitor(mon, 0, ctypes.byref(x), ctypes.byref(y)) == 0:
                    out["monitor_dpi"] = int(x.value)
            except Exception:  # noqa: BLE001
                pass
        dpi = out.get("window_dpi") or out.get("monitor_dpi")
        out["scale"] = round(dpi / 96.0, 3) if dpi else None
        out["readable"] = True
    except Exception as exc:  # noqa: BLE001 - not known is said
        out["why"] = type(exc).__name__
    return out


def units(geom: dict) -> str:
    """Pure. In what units the boxes of this look are: UI Automation answers in physical
    screen pixels only to a process that told Windows it is DPI aware."""
    aware = geom.get("process_dpi_awareness")
    if aware == 2:
        return "physical_screen_pixels"
    if aware in (0, 1):
        return "scaled_by_windows_off_96_dpi" if (geom.get("scale") or 1.0) != 1.0 else "physical_screen_pixels_at_96_dpi"
    return "unknown"


# ── who acts: the person account, or the Page it manages ───────────────────────────────────
_ACTS_WHY = {
    "the_page": "畫面明確寫出發文身分是這個粉專。",
    "the_person_account": "畫面明確寫出的身分是管理它的個人帳號，不是粉專本身；用這個身分發文會以個人名義出現。",
    "both_named": "畫面上粉專和個人帳號兩個身分都出現了（常見的是發文用粉專、留言用個人帳號），要看每一種用途各自寫的是誰。",
    "another_name": "畫面明確寫出的身分既不是這個粉專，也不是你說的管理帳號。",
    "not_said": "畫面上沒有任何控制項寫明現在用誰的身分。",
}


def who_acts(obs: dict, consent: dict) -> dict[str, Any]:
    """Pure. Whether the screen names the Page or the person account as who acts - kinds and
    counts only, never a name. `consent`: destination kind, the destination's own name and
    identity, and (optional) `manager_account`, the person account that manages it; without
    that, a name that is not the destination's cannot be told from a stranger's."""
    from app.social import recognize

    els = [e for e in obs.get("elements") or [] if isinstance(e, dict)]
    kind = str(consent.get("kind") or "")
    own = [str(n) for n in [consent.get("identity"), *(consent.get("identity_aliases") or [])] if n]
    manager = str(consent.get("manager_account") or "").strip()
    # A profile is posted to as the person; anything else (a Page, a group) has a name of its own.
    dest_names = ([str(consent.get("destination_name") or ""), *own] if kind != "profile" else [])
    person_names = ([manager] if manager else []) + (own if kind == "profile" else [])
    dest_names = [n for n in dest_names if n and not (manager and recognize._same_person(n, [manager]))]

    def whose(name: str) -> str:
        if dest_names and recognize._same_person(name, dest_names):
            return "the_page"
        if person_names and recognize._same_person(name, person_names):
            return "the_person_account"
        return "another_name"

    signs: list[dict[str, Any]] = []
    for c in recognize.posting_identity_controls(els):
        signs.append({"sign": "identity_phrase", "use": c["use"], "role": c["role"], "whole_name": bool(c["whole"]),
                      "offers_switch": bool(c["switch"]), "names": whose(c["name"])})
    for name in recognize.composer_entry_names(els):
        signs.append({"sign": "composer_entry", "use": "post", "role": "pressable", "whole_name": True,
                      "offers_switch": False, "names": whose(name)})
    plain = [{"role": str(e.get("role") or "").lower(), "name": str(e.get("name") or "")} for e in els]
    avatars: dict[str, int] = {}
    for found in recognize._identities(plain, ""):
        if found["source"] == "avatar":
            k = whose(found["name"])
            avatars[k] = avatars.get(k, 0) + 1
    by_use: dict[str, list[str]] = {}
    for sg in signs:
        if not sg["offers_switch"]:
            by_use.setdefault(sg["use"], [])
            if sg["names"] not in by_use[sg["use"]]:
                by_use[sg["use"]].append(sg["names"])
    said = {w for names in by_use.values() for w in names}
    if {"the_page", "the_person_account"} <= said:
        acting = "both_named"
    elif "the_page" in said:
        acting = "the_page"
    elif "the_person_account" in said:
        acting = "the_person_account"
    elif said:
        acting = "another_name"
    else:
        acting = "not_said"
    explained = [_ACTS_WHY[acting]]
    if not manager and kind != "profile":
        explained.append("這次同意沒有寫管理這個粉專的個人帳號名稱，所以畫面上不是粉專的名字，分不出是管理帳號還是別人。")
    if acting == "not_said" and avatars:
        explained.append("只看到大頭貼；大頭貼只能佐證，不能當作發文身分的依據。")
    return {"destination_kind": kind, "acting_as": acting, "by_use": {u: sorted(v) for u, v in sorted(by_use.items())},
            "signs": signs, "avatars": avatars, "switch_controls": recognize.switch_controls(els),
            "composer_entries_naming_nobody": recognize.bare_composer_entries(els),
            "person_account_given": bool(manager), "explained": explained,
            "read_from": "control names only (page text is not read for this)"}


# ── where else the screen carries the destination's own name ───────────────────────────────
# The first real Page (2026-12-09) had a composer entry that names nobody. What else on the
# screen says whose page this is - the window's title, the page's headings, a control whose
# whole name is the name - is kept as yes / no and counts, so two looks can be compared.
def window_title(handle: Any) -> Optional[str]:
    """The window's own title (the selected tab's page title in a browser). Only ASKS Windows;
    None when it cannot be read. Compared in memory, never stored."""
    try:
        import ctypes
        from ctypes import wintypes

        u = ctypes.WinDLL("user32", use_last_error=True)
        u.GetWindowTextLengthW.argtypes, u.GetWindowTextLengthW.restype = [wintypes.HWND], ctypes.c_int
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        hwnd = int(str(handle))
        n = int(u.GetWindowTextLengthW(hwnd))
        if n <= 0:
            return None
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        return str(buf.value)
    except Exception:  # noqa: BLE001 - not known is said
        return None


def _where_named(name: str, obs: dict, title: Optional[str]) -> dict[str, Any]:
    from app.social import recognize

    want = recognize._norm(name)
    if not want:
        return {"given": False}
    t = recognize._norm(title or "")
    in_title = ("unknown" if title is None else "starts_with" if t.startswith(want) else
                "contains" if want in t else "no")
    headings: list[dict[str, Any]] = []
    whole: dict[str, int] = {}
    part: dict[str, int] = {}
    for e in obs.get("elements") or []:
        if not isinstance(e, dict):
            continue
        role = str(e.get("role") or "").lower() or "unknown"
        n = recognize._norm(str(e.get("name") or ""))
        if not n or want not in n:
            continue
        if role == "heading":
            headings.append({"level": e.get("heading_level"), "whole_name": n == want})
        elif n == want:
            whole[role] = whole.get(role, 0) + 1
        else:
            part[role] = part.get(role, 0) + 1
    return {"given": True, "window_title": in_title, "headings": headings,
            "controls_named_exactly": dict(sorted(whole.items())),
            "controls_naming_it_among_other_words": dict(sorted(part.items())),
            "in_page_text": want in recognize._norm(str(obs.get("text") or ""))}


def named_on_screen(obs: dict, consent: dict, title: Optional[str] = None) -> dict[str, Any]:
    """Pure. Where the screen carries the destination's name and the managing person's name:
    yes / no and counts by kind of control - never the names, never the text."""
    kind = str(consent.get("kind") or "")
    dest = str(consent.get("destination_name") or "") if kind != "profile" else ""
    return {"destination": _where_named(dest or (str(consent.get("identity") or "") if kind != "profile" else ""),
                                        obs, title),
            "manager_account": _where_named(str(consent.get("manager_account") or ""), obs, title),
            "title_read": title is not None}


# ── what a window inside the page holds (an opened composer) ───────────────────────────────
def windows_on_the_page(obs: dict, consent: dict) -> list[dict[str, Any]]:
    """Pure. For each dialog / window among the controls read: its size, how many controls of
    each kind lie inside it, and how many of them carry the destination's name or the
    managing person's name (as their whole name, or among other words). An opened composer
    that says who posts shows here - as counts, never as names."""
    from app.social import page_composer, recognize

    elements = [e for e in obs.get("elements") or [] if isinstance(e, dict)]
    kind = str(consent.get("kind") or "")
    dest = recognize._norm(str(consent.get("destination_name") or consent.get("identity") or "")) if kind != "profile" else ""
    manager = recognize._norm(str(consent.get("manager_account") or ""))
    by_tree = str(obs.get("containment") or "") == "ancestry"
    out: list[dict[str, Any]] = []
    rids: list[str] = []
    for el in elements:
        if str(el.get("role") or "").lower() not in ("dialog", "alertdialog", "window"):
            continue
        box = _box(el.get("bounds"))
        if box is None:
            continue
        rid = str(el.get("runtime_id") or "")
        rids.append(rid)
        # By the accessibility tree when the read has it; by position otherwise - and position
        # also counts what lies BEHIND the window (said in `counted_by`).
        inside = ([o for o in elements if o is not el and rid and rid in (o.get("dialogs") or [])] if by_tree
                  else recognize._inside(el, elements))
        roles: dict[str, int] = {}
        names = {"destination_whole": 0, "destination_among_words": 0, "manager_whole": 0, "manager_among_words": 0}
        phrases = 0
        for o in inside:
            role = str(o.get("role") or "").lower() or "unknown"
            roles[role] = roles.get(role, 0) + 1
            n = recognize._norm(str(o.get("name") or ""))
            for key, want in (("destination", dest), ("manager", manager)):
                if want and n == want:
                    names[f"{key}_whole"] += 1
                elif want and want in n:
                    names[f"{key}_among_words"] += 1
        phrases = len(recognize.posting_identity_controls(inside)) + len(recognize.composer_entry_names(inside))
        out.append({"index": len(out), "role": str(el.get("role") or "").lower(),
                    "has_a_name": bool(str(el.get("name") or "").strip()),
                    "title_kind": page_composer.title_kind(str(el.get("name") or "")),
                    "inside": [str(d) for d in (el.get("dialogs") or [])] if by_tree else None,
                    "size": [box[2] - box[0], box[3] - box[1]], "controls_inside": dict(sorted(roles.items())),
                    "names_inside": names, "identity_phrases_inside": phrases,
                    "manager_account_given": bool(manager),
                    "counted_by": "ancestry" if by_tree else "position_also_counts_what_lies_behind"})
    # Which of these windows each one is inside, by row number (the tree's own ids are not kept).
    for row in out:
        held = row.pop("inside")
        row["inside_windows"] = (sorted(rids.index(d) for d in held if d in rids) if held is not None else None)
    return out


FIELD_CHECK: dict = {"fn": None}      # tests replace the question to UI Automation; None is the real one


def field_check(handle: Any, obs: dict) -> dict[str, Any]:
    """For the opened composer's ONE field: could it be acted on right now, and if not, why -
    the same check a fill is held to, asked WITHOUT filling (reading only). Kinds and sizes:
    {asked, box, ok, reason, on_top_state, dialogs_open, dialogs: [{size, contains_it,
    inside_one_that_contains_it}]}."""
    from app.social import page_composer

    target = page_composer.box(obs.get("elements") or [], str(obs.get("containment") or ""))
    if target.get("status") != "found":
        return {"asked": False, "box": str(target.get("status") or "")}
    fn = FIELD_CHECK["fn"]
    if fn is None:
        from app.browser import windows_uia_bridge

        fn = windows_uia_bridge.why_not_actable
    try:
        got = fn(handle, target["element"]) or {}
    except Exception as exc:  # noqa: BLE001 - not known is said
        return {"asked": True, "box": "found", "found": False, "error": f"error:{type(exc).__name__}"}
    keep = ("found", "error", "ok", "reason", "on_top_state", "on_top_reason", "dialogs_open", "ancestors")
    out = {"asked": True, "box": "found", **{k: got[k] for k in keep if k in got}}
    if isinstance(got.get("dialogs"), list):
        # A dialog's title is kept only as what KIND of title it is.
        out["dialogs"] = [{**{k: v for k, v in d.items() if k != "name"},
                           "title_kind": page_composer.title_kind(str(d.get("name") or ""))}
                          for d in got["dialogs"] if isinstance(d, dict)]
    el = target.get("element") or {}
    out["field_inside_windows"] = len(el.get("dialogs") or []) if str(obs.get("containment") or "") == "ancestry" else None
    return out


# ── what a manager of the Page is shown, and what a visitor is ─────────────────────────────
# Candidate signs written from the public interface. Which of them a managed Page really
# shows is what the first real look is for: until then they are evidence to read, not a rule.
_PRESSABLE = ("button", "menuitem", "link", "tab")
_MANAGER_SIGNS = (
    ("manage_page", re.compile(r"管理粉絲專頁|管理專頁|^管理$|\bmanage page\b|^manage$", re.I)),
    ("professional_dashboard", re.compile(r"專業主控板|professional dashboard", re.I)),
    ("insights", re.compile(r"洞察報告|^洞察$|\binsights\b", re.I)),
    ("business_suite", re.compile(r"meta business suite|商務套件", re.I)),
    ("edit_page", re.compile(r"編輯粉絲專頁|編輯專頁|編輯封面|\bedit page\b|\bedit cover\b", re.I)),
    ("promote", re.compile(r"^推廣|刊登廣告|加強推廣|\bpromote\b|\badvertise\b|\bboost\b", re.I)),
    ("switch_identity", re.compile(r"切換|改用|\bswitch\b", re.I)),
)
_VISITOR_SIGNS = (
    ("follow", re.compile(r"^(?:追蹤|追蹤中|已追蹤|follow|following)$", re.I)),
    ("like_the_page", re.compile(r"^(?:讚|說讚|已說讚|like|liked)$", re.I)),
    ("message_the_page", re.compile(r"^(?:發送訊息|發訊息|傳送訊息|message)$", re.I)),
)
_SIGN_NAME_MAX = 20                 # a longer name is a post or a sentence, not a control of the Page
_A_SENTENCE_RE = re.compile(r"[，。！？!?,；;]")


def management(obs: dict, rec: dict, acts: Optional[dict] = None) -> dict[str, Any]:
    """Pure. What the screen shows that only a manager of the destination would see, and what
    only a visitor would - counts per kind of sign, no names. Never proof: who manages a Page
    is decided by the platform, and a look only sees what it draws."""
    counts: dict[str, int] = {}
    visitor: dict[str, int] = {}
    for e in obs.get("elements") or []:
        if not isinstance(e, dict) or str(e.get("role") or "").lower() not in _PRESSABLE:
            continue
        name = " ".join(str(e.get("name") or "").split())
        if not name or len(name) > _SIGN_NAME_MAX or _A_SENTENCE_RE.search(name):
            continue
        for key, rx in _MANAGER_SIGNS:
            if rx.search(name):
                counts[key] = counts.get(key, 0) + 1
                break
        for key, rx in _VISITOR_SIGNS:
            if rx.search(name):
                visitor[key] = visitor.get(key, 0) + 1
                break
    entry = bool(rec.get("composer_entries"))
    as_page = bool(acts) and "the_page" in ((acts or {}).get("by_use") or {}).get("post", [])
    view = ("manager_signs_only" if (counts or entry) and not visitor else
            "visitor_signs_only" if visitor and not (counts or entry) else
            "both_kinds_of_signs" if visitor else "no_signs")
    strongest = ("composer_names_the_page" if as_page else
                 "composer_entry_present" if entry else
                 "manager_controls_present" if counts else "none")
    explained = {
        "composer_names_the_page": "發文入口明確寫出粉專的名字：這是畫面上最強的管理證據。",
        "composer_entry_present": "頁面上有發文入口，但沒有寫明用誰的身分。",
        "manager_controls_present": "看到只有管理者會有的控制項，但沒有看到發文入口。",
        "none": "畫面上沒有看到任何管理者才有的東西。",
    }[strongest]
    if view in ("visitor_signs_only", "both_kinds_of_signs"):
        explained += "畫面上有訪客才會看到的按鈕（追蹤、讚、發訊息）。"
    return {"view": view, "strongest": strongest, "manager_signs": dict(sorted(counts.items())),
            "visitor_signs": dict(sorted(visitor.items())), "composer_entry_on_the_page": entry,
            "composer_names_the_page": as_page, "explained": explained,
            "is_proof_of_management": False,
            "basis": "candidate signs from the public interface; not yet seen on a real managed Page"}


# ── where a control sits in the page, and whether it can be reached ─────────────────────────
HIERARCHY: dict = {"fn": None}      # tests replace the hit test; None is the real one
_CONTAINER_DIALOGS = ("dialog", "alertdialog", "window")


def _levels(top: dict, box: list[int]) -> dict[str, Any]:
    """Pure. One control's answer from the hit test, as it is kept: kinds and sizes upwards."""
    path = [n for n in top.get("path") or [] if isinstance(n, dict)]
    rows: list[dict[str, Any]] = []
    at = None
    for i, node in enumerate(path):
        b = _box(node.get("bounds"))
        own = bool(node.get("is_target")) if "is_target" in node else (b == box)
        if own and at is None:
            at = i
        rows.append({"level": i, "role": str(node.get("role") or ""),
                     "size": [b[2] - b[0], b[3] - b[1]] if b else None, "is_the_control": own})
    above = rows[at + 1:] if at is not None else rows
    # Only what lies INSIDE the page counts as a dialog: above the page's document come the
    # browser's own panes and its window (the first real look, 2026-12-09, had 「window」 there).
    doc = next((i for i, r in enumerate(above) if r["role"] == "document"), None)
    in_page = above[:doc] if doc is not None else above
    out: dict[str, Any] = {"state": str(top.get("state") or "unknown"), "levels": rows, "levels_read": len(rows),
                           "control_at_level": at,
                           "reaches_the_page_document": any(r["role"] == "document" for r in rows),
                           "levels_inside_the_page": len(in_page) if doc is not None else None,
                           "inside_a_dialog": doc is not None and any(r["role"] in _CONTAINER_DIALOGS for r in in_page),
                           "identified_by": str(top.get("identity") or "")}
    if top.get("reason"):
        out["reason"] = str(top["reason"])
    if out["state"] == "covered":
        by = top.get("by") or {}
        cover = _box(by.get("bounds"))
        out["covered_by"] = {"role": str(by.get("role") or ""), "has_a_name": bool(str(by.get("name") or "").strip()),
                             "size": [cover[2] - cover[0], cover[3] - cover[1]] if cover else None}
    return out


def hierarchy(handle: Any, obs: dict, rec: dict) -> dict[str, Any]:
    """For the first control of each part of the composer: the UI Automation kinds from it
    upwards, and whether it is what lies on top at its own middle. Only ASKS (a hit test:
    nothing is moved, pressed, focused or scrolled); what cannot be asked is said."""
    fn = HIERARCHY["fn"]
    if fn is None:
        from app.browser import windows_uia_bridge

        fn = windows_uia_bridge.what_is_on_top
    elements = [e for e in obs.get("elements") or [] if isinstance(e, dict)]
    out: dict[str, Any] = {}
    for part, key in _PARTS:
        names = list(rec.get(key) or [])
        if not names:
            continue
        el = next((e for e in elements if str(e.get("name") or "") == str(names[0])), None)
        box = _box(el.get("bounds")) if el else None
        if not el or box is None:
            continue
        try:
            top = fn(handle, box, str(el.get("name") or ""), runtime_id=str(el.get("runtime_id") or "")) or {}
        except Exception as exc:  # noqa: BLE001 - not known is said
            out[part] = {"state": "unknown", "reason": f"error:{type(exc).__name__}", "levels": [], "levels_read": 0}
            continue
        out[part] = _levels(top, box)
    return out


def evidence(obs: dict, rec: dict, masked: dict, consent: dict, geom: Optional[dict] = None,
             levels: Optional[dict] = None, title: Optional[str] = None) -> dict[str, Any]:
    """Pure (given `geom` and `levels`). What one look keeps besides its recognition."""
    geom = dict(geom or {"readable": False, "why": "not_asked"})
    personal = str(consent.get("account_kind") or "") == "owner_personal"
    window = geom.get("window") if geom.get("readable") else None
    found = controls(obs, rec, masked, window)
    for part, _ in _PARTS:                                  # the first control of each part was asked
        row = next((c for c in found if c["part"] == part), None)
        if row is not None and isinstance(levels, dict) and part in levels:
            row["levels"] = levels[part]
    acts = who_acts(obs, consent)
    return {
        "page_ref": {**page_ref(str(obs.get("url") or ""), keep_address=not personal),
                     "address_asked_for_kind": page_ref(str(consent.get("url") or ""), keep_address=False)["kind"]},
        "identity": identity_evidence(rec),
        "who_acts": acts,
        "named_on_screen": named_on_screen(obs, consent, title),
        "windows_on_the_page": windows_on_the_page(obs, consent),
        "management": management(obs, rec, acts),
        "controls": found,
        "controls_found": {part: sum(1 for c in found if c["part"] == part and "on_screen" in c) for part, _ in _PARTS},
        "levels_asked": isinstance(levels, dict),
        "geometry": {**geom, "boxes_are_in": units(geom)},
        "kept": "kinds, counts, masked labels, sizes and positions only - no page text, field contents, "
                "passwords, codes, pictures or names",
    }
