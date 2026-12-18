"""Locate + enter the CURRENT logged-in user's OWN profile, visually.

Each install is the user's own machine, own browser, already logged into their own
account, so "my profile" is ALWAYS whoever is logged into THIS browser — there is
no URL or account to remember or share. This module never accepts, stores, or
navigates to an externally-given or remembered URL (cross-user safety).

Strategy (bounded, no infinite re-clicking):
  1. Vision locates the "enter my profile" entry on the current screenshot (avatar /
     account menu / 「查看你的個人檔案」), clicks its centre, and VERIFIES the page
     actually became a profile page (only a real change counts).
  2. If the click opened a menu, find the profile item inside and click that.
  3. Try the next candidate entry if one fails.
  4. Fallback: navigate to the platform's session self-alias (e.g. resolves to the
     current login), then verify — never a stored URL, never an account.
  5. If all fail, return ok=False so the caller reports honestly (no fabrication).

Pure orchestration over injected I/O (observe / click_center / navigate_self), so
it is fully unit-testable without a real browser or vision model.
"""

from __future__ import annotations

from typing import Any, Callable, Optional


def _label_of(target: dict) -> str:
    return str(target.get("label") or target.get("name") or "").lower()


def _matches(target: dict, hints) -> bool:
    lbl = _label_of(target)
    return any(h.lower() in lbl for h in hints if h)


def select_entries(targets: list[dict], *, profile_hints, menu_hints,
                   profile_only: bool = False) -> list[dict]:
    """Rank profile-entry candidates: a direct 「view your profile」 link first, then
    the avatar/account menu opener. Pure."""
    direct, menu = [], []
    for t in targets or []:
        if not t.get("bounds") and t.get("clickable_point") is None:
            continue
        if _matches(t, profile_hints):
            direct.append(t)
        elif not profile_only and _matches(t, menu_hints):
            menu.append(t)
    # higher confidence first within each group
    direct.sort(key=lambda t: t.get("confidence", 0), reverse=True)
    menu.sort(key=lambda t: t.get("confidence", 0), reverse=True)
    return direct + ([] if profile_only else menu)


_PROFILE_PAGE_HINTS = ("profile", "個人檔案", "個人頁", "timeline", "個人動態", "my profile")

# page_type markers that already say it's the CURRENT USER's own profile.
_OWN_PAGE_TYPES = ("own_profile", "my_profile", "self_profile", "own profile")
# Affordances that ONLY the logged-in user's OWN profile shows (generic across sites;
# texts, not selectors) — used to tell "my page" apart from someone else's profile.
_OWN_AFFORDANCES = (
    "編輯個人檔案", "編輯大頭貼", "編輯封面", "新增限時動態", "動態管理工具",
    "活動紀錄", "管理貼文", "你的個人檔案",
    "edit profile", "edit cover", "edit profile picture", "add to story",
    "activity log", "manage posts", "view as",
)


def is_profile_page(observe_result: dict) -> bool:
    """A real profile page (verification). Generic: the vision page_type says so."""
    pt = str((observe_result or {}).get("page_type") or "").lower()
    return any(h.lower() in pt for h in _PROFILE_PAGE_HINTS)


def looks_like_own_profile(url: str = "", title: str = "", text: str = "") -> bool:
    """Strict own-profile check for the DOM path.

    A profile-looking URL/title proves only that this is *a* profile. It cannot
    prove ownership: a friend's Facebook URL is also a profile URL. Require an
    affordance that is available only on the logged-in user's own page.
    """
    del url, title
    t = (text or "").lower()
    return any(a.lower() in t for a in _OWN_AFFORDANCES)


def reached_expected_profile(url: str, title: str = "", text: str = "",
                             platform: str = "") -> bool:
    """Honest arrival check for the DOM open-profile path. NEVER true on 'the url merely
    changed': if a platform was requested, the landing host MUST be that platform's
    domain (so 去FB that lands on youtube.com is NOT 'arrived'), AND the page must look
    like the user's own profile. Pure (site_profiles is a pure lookup)."""
    if not url:
        return False
    if platform:
        from app.browser import site_profiles

        hosts = site_profiles.get_profile(platform=platform).url_hosts or ()
        if hosts and not any(h.lower() in url.lower() for h in hosts):
            return False
    return looks_like_own_profile(url, title, text)


def is_own_profile_page(observe_result: dict) -> bool:
    """STRICT: a profile page that is the CURRENT logged-in user's OWN — not just any
    profile (so we never mistake a stranger's profile for 'already arrived' and read
    theirs). A profile page PLUS an own-only signal: an explicit own page_type, an
    `own_profile`/`is_own` flag, an own-only affordance (e.g. 編輯個人檔案 / Edit profile)
    among the visible targets/text, or posts confirmed authored_by_user. Generic — no
    site selector."""
    r = observe_result or {}
    if not is_profile_page(r):
        return False
    pt = str(r.get("page_type") or "").lower()
    if any(m in pt for m in _OWN_PAGE_TYPES):
        return True
    if r.get("own_profile") is True or r.get("is_own") is True:
        return True
    blob = " ".join(str(t.get("label") or t.get("name") or "")
                    for t in (r.get("clickable_targets") or []))
    blob = (blob + " " + str(r.get("text") or "")).lower()
    if any(h.lower() in blob for h in _OWN_AFFORDANCES):
        return True
    posts = r.get("posts") or []
    return bool(posts) and any(p.get("authored_by_user") for p in posts)


def _observe_until_own(observe: Callable[[], dict], *,
                       wait_before_observe: Optional[Callable[[], Any]] = None,
                       is_cancelled: Optional[Callable[[], bool]] = None,
                       attempts: int = 3) -> tuple[bool, dict]:
    """Wait for a heavy SPA to render, then verify the destination.

    A successful click/navigation signal is never treated as arrival. Every retry
    re-observes the real page and still requires an own-profile-only affordance.
    """
    last: dict = {}
    for _ in range(max(1, attempts)):
        if is_cancelled is not None and is_cancelled():
            return False, {"error_type": "cancelled"}
        if wait_before_observe is not None:
            wait_before_observe()
        if is_cancelled is not None and is_cancelled():
            return False, {"error_type": "cancelled"}
        last = observe() or {}
        if is_own_profile_page(last):
            return True, last
    return False, last


def open_my_profile(*, observe: Callable[[], dict], click_center: Callable[[dict], Any],
                    profile_hints, menu_hints,
                    navigate_self: Optional[Callable[[], bool]] = None,
                    prefer_self_navigation: bool = False,
                    is_cancelled: Optional[Callable[[], bool]] = None,
                    wait_before_observe: Optional[Callable[[], Any]] = None,
                    verification_attempts: int = 3,
                    max_attempts: int = 4) -> dict:
    """Enter the current user's own profile. Returns {ok, via, reason, attempts}."""
    attempts = 0
    if is_cancelled is not None and is_cancelled():
        return {"ok": False, "via": "", "reason": "cancelled", "attempts": 0}
    first = observe()
    # Already at the destination: if we're ALREADY on the user's OWN profile, do NOT run
    # the entry flow (no avatar click, no /me navigation) — those extra actions are where
    # it could drift onto someone else's page. Go straight to reading. Strict own-check
    # so a stranger's profile is NOT mistaken for 'arrived'.
    if is_own_profile_page(first):
        return {"ok": True, "via": "already_on_own_profile", "attempts": 0}

    # When the platform provides a session-bound self alias (for example `/me`),
    # use it before visually guessing an avatar/profile entry. A visual candidate
    # can legitimately be a friend, a suggested account, or a recently visited
    # profile. The self alias resolves only from the browser's current login and
    # still must pass the same real own-profile verification below.
    if prefer_self_navigation and navigate_self is not None:
        if is_cancelled is not None and is_cancelled():
            return {"ok": False, "via": "", "reason": "cancelled", "attempts": 0}
        if navigate_self():
            arrived, last = _observe_until_own(
                observe,
                wait_before_observe=wait_before_observe,
                is_cancelled=is_cancelled,
                attempts=verification_attempts,
            )
            if last.get("error_type") == "cancelled":
                return {"ok": False, "via": "", "reason": "cancelled", "attempts": 0}
            if arrived:
                return {"ok": True, "via": "session_self_nav", "attempts": 1}
            return {"ok": False, "via": "", "reason": "profile_nav_unverified",
                    "attempts": 1,
                    "last_error_type": str(last.get("error_type") or "")}

    targets = first.get("clickable_targets") or []
    entries = select_entries(targets, profile_hints=profile_hints, menu_hints=menu_hints)

    for entry in entries:
        if is_cancelled is not None and is_cancelled():
            return {"ok": False, "via": "", "reason": "cancelled", "attempts": attempts}
        if attempts >= max_attempts:
            break
        attempts += 1
        click_center(entry)
        after = observe()
        if is_own_profile_page(after):
            return {"ok": True, "via": "vision_click", "attempts": attempts}
        # The click may have opened the account menu — look for the profile item now.
        menu_targets = after.get("clickable_targets") or []
        menu_entries = select_entries(menu_targets, profile_hints=profile_hints,
                                      menu_hints=menu_hints, profile_only=True)[:2]
        for item in menu_entries:
            if is_cancelled is not None and is_cancelled():
                return {"ok": False, "via": "", "reason": "cancelled", "attempts": attempts}
            if attempts >= max_attempts:
                break
            attempts += 1
            click_center(item)
            arrived, last = _observe_until_own(
                observe,
                wait_before_observe=wait_before_observe,
                is_cancelled=is_cancelled,
                attempts=verification_attempts,
            )
            if last.get("error_type") == "cancelled":
                return {"ok": False, "via": "", "reason": "cancelled", "attempts": attempts}
            if arrived:
                return {"ok": True, "via": "vision_menu_click", "attempts": attempts}
        # A direct profile link can leave a loading/skeleton frame on the first
        # observation. Only retry when no account-menu profile entry was available;
        # otherwise the menu path above already performed bounded verification.
        if not menu_entries:
            arrived, last = _observe_until_own(
                observe,
                wait_before_observe=wait_before_observe,
                is_cancelled=is_cancelled,
                attempts=max(1, verification_attempts - 1),
            )
            if last.get("error_type") == "cancelled":
                return {"ok": False, "via": "", "reason": "cancelled", "attempts": attempts}
            if arrived:
                return {"ok": True, "via": "vision_click", "attempts": attempts}

    # Fallback: session-dynamic self navigation. The self-alias deterministically
    # resolves to whoever is logged into THIS browser. BUT a navigation SIGNAL (e.g.
    # new_tab succeeded) is NOT proof we landed on the profile — it must be verified by
    # actually seeing a profile page, or we'd falsely claim "已到個人頁" (the real bug:
    # the keystrokes went to 小言's own input box, never to a profile). Only an actual
    # is_profile_page observation counts.
    if is_cancelled is not None and is_cancelled():
        return {"ok": False, "via": "", "reason": "cancelled", "attempts": attempts}
    if navigate_self is not None and navigate_self():
        arrived, last = _observe_until_own(
            observe,
            wait_before_observe=wait_before_observe,
            is_cancelled=is_cancelled,
            attempts=verification_attempts,
        )
        if last.get("error_type") == "cancelled":
            return {"ok": False, "via": "", "reason": "cancelled", "attempts": attempts}
        if arrived:
            return {"ok": True, "via": "session_self_nav", "attempts": attempts + 1}
        return {"ok": False, "via": "", "reason": "profile_nav_unverified",
                "attempts": attempts + 1,
                "last_error_type": str(last.get("error_type") or "")}

    return {"ok": False, "via": "", "reason": "profile_entry_not_located",
            "attempts": attempts}
