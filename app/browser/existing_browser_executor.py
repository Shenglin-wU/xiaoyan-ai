"""Existing-browser UIA executor (開發指令 §四) — drive the user's ALREADY-OPEN
normal browser (Chrome / Edge / Brave) the way a person would, WITHOUT CDP and
WITHOUT opening Playwright on the user's profile.

Control surface (Win32, visible, user can take over any time):
  - focus + verify foreground=true (process is a normal installed browser)
  - open a URL via the address bar (Ctrl+L → type → Enter)
  - new tab (Ctrl+T)
  - type text, press named keys (Enter / Tab / Escape / PageDown …)
  - scroll, coordinate mouse click (last resort)

CDP is OPTIONAL and only used as auxiliary understanding/verification when the
browser already exposes a debug port — it is never required (§五.C). This module
never reads cookies/passwords, never closes the user's tabs, and never launches
the bundled test Chromium.
"""

from __future__ import annotations

import ctypes
import re
import sys
import time
from typing import Any, Optional

from app.desktop.drivers import keyboard, mouse
from app.desktop.drivers import windows_uia as win

_NORMAL_PROCS = ("chrome.exe", "msedge.exe", "brave.exe", "firefox.exe")
TYPE_INTERVAL_S = 0.012   # fixed seconds per typed key (see type_text)
_TEST_MARKERS = ("chrome for testing", "chrome-for-testing", "playwright", "chromium")


def available() -> bool:
    return sys.platform == "win32" and keyboard.available() and win.available()


def find_normal_browser_window() -> Optional[dict]:
    """The user's normal, already-open browser window (default-preferred), never a
    Chrome-for-Testing / Playwright window."""
    try:
        from app.browser import (browser_session_manager as bsm,
                                  system_browser_discovery as disc)

        d = disc.discover_all()
        running = d.get("running") or []
        if not running:
            return None
        sess = bsm.choose(d)
        if sess.get("mode") != bsm.EXISTING_WINDOW or not sess.get("window_handle"):
            return None
        return {"window_handle": sess["window_handle"], "browser": sess["browser"],
                "window_title": sess.get("window_title", "")}
    except Exception:  # noqa: BLE001
        return None


def _is_test_window(info: dict) -> bool:
    blob = f"{info.get('title', '')} {info.get('process_name', '')}".lower()
    return any(m in blob for m in _TEST_MARKERS)


def verify_foreground(handle: str) -> dict[str, Any]:
    """§七: real foreground verification — {foreground, process, window_title,
    normal_installed_browser}."""
    fg = win.get_foreground() or {}
    try:
        info = win.window_info(int(handle)) if handle else {}
    except Exception:  # noqa: BLE001
        info = {}
    proc = (info.get("process_name") or "").lower()
    is_fg = bool(fg and handle and str(fg.get("window_handle")) == str(handle))
    return {
        "foreground": is_fg,
        "process": proc,
        "window_title": info.get("title", ""),
        "normal_installed_browser": proc in _NORMAL_PROCS and not _is_test_window(info),
    }


def focus(handle: str, *, retries: int = 3) -> dict[str, Any]:
    """Foreground the browser window, retrying once via the UIA focus path (§七).
    Honest: returns foreground=false if it genuinely could not."""
    for attempt in range(retries + 1):
        win.focus(handle)
        time.sleep(0.22)
        v = verify_foreground(handle)
        if v["foreground"]:
            return {"success": True, **v}
        # Something else in front (a notification, a dialog) is never dismissed by a key
        # pressed here (2026-11-30: no unexpected dialog is closed automatically); the
        # browser simply is not in front, and that is said.
    return {"success": False, **verify_foreground(handle)}


def maximize(handle: str) -> dict[str, Any]:
    """Maximize a normal installed browser and verify the OS window state."""
    try:
        return win.maximize(handle)
    except Exception as exc:  # noqa: BLE001 - caller reports cosmetic failure honestly
        return {"success": False, "maximized": False,
                "error": f"maximize_failed:{type(exc).__name__}"}


def _type_in_omnibox(url: str, handle: str | int | None = None) -> bool:
    """Ctrl+L, the address, Enter - into THIS browser window only.

    The keys go to whatever window is in front: if the owner's own chat window took
    the keyboard after the tab was opened, Ctrl+A / the URL / Enter replaced and SENT
    their draft. With a handle, nothing is typed unless the browser is in front, typing
    stops if it loses the front, and Enter is pressed only if it is still there."""
    if handle not in (None, "") and not _browser_still_in_front(str(handle)):
        return False
    keyboard.press_key("Ctrl+L")          # focus omnibox + select existing text
    time.sleep(0.12)
    keyboard.press_key("Ctrl+A")          # ensure replace, not append
    keyboard.send_text(url, window=handle)
    time.sleep(0.05)
    if handle not in (None, "") and not verify_foreground(str(handle)).get("foreground"):
        return False
    keyboard.press_key("Enter")
    time.sleep(0.6)
    return True


def _task_cancelled(task_id: str = "") -> bool:
    try:
        from app.agent import cancellation
        return (cancellation.is_cancelled(task_id) if task_id
                else cancellation.active_cancelled())
    except Exception:  # noqa: BLE001
        return False


def _open_new_tab_verified(handle: str, prev_title: str) -> dict[str, Any]:
    """Ctrl+T then VERIFY a new tab actually opened (§五): the foreground title
    becomes an empty new-tab title (or simply changes). Retries once. Returns
    {ok, new_title}. NEVER navigates if it can't confirm a new tab — that is how
    the control page is protected from being overwritten."""
    from app.browser import tab_policy

    # 「我叫他打開網頁 他一次開兩個分頁?」: a new tab was looked for 0.45 s after
    # Ctrl+T; a Chrome a little slower than that got a SECOND Ctrl+T. Wait for the
    # title for up to NEW_TAB_WAIT_S before pressing again.
    for attempt in range(2):
        keyboard.press_key("Ctrl+T")
        title = _wait_for_title(handle, lambda t: tab_policy.is_new_tab_title(t)
                                or (t and t != prev_title), NEW_TAB_WAIT_S)
        if title is not None:
            return {"ok": True, "new_title": title}
    return {"ok": False, "new_title": verify_foreground(handle).get("window_title", "")}


NEW_TAB_WAIT_S = 2.0
PAGE_START_WAIT_S = 3.0


def _wait_for_title(handle: str, ok, timeout_s: float, poll_s: float = 0.15):
    """The window title once ok(title) holds, polling up to timeout_s; else None."""
    deadline = time.monotonic() + timeout_s
    while True:
        title = verify_foreground(handle).get("window_title", "")
        if ok(title):
            return title
        if time.monotonic() >= deadline:
            return None
        time.sleep(poll_s)


def _browser_still_in_front(handle: str) -> bool:
    """Typing goes to whatever window is in front; bring the browser back if it lost it."""
    if verify_foreground(handle).get("foreground"):
        return True
    return bool(focus(handle).get("foreground"))


def open_url(handle: str, url: str, *, task_id: str = "", same_tab: bool = False,
             reuse_if_title: str = "") -> dict[str, Any]:
    """Open a URL in the user's normal browser WITHOUT overwriting the 小言AI
    control page (開發指令 §一/§二/§四). By default external sites open in a NEW tab;
    the current tab is only navigated when it is this task's own tab, or the user
    explicitly asked for the same tab. Verifies foreground + new-tab creation.
    """
    from app.browser import tab_policy, tab_registry

    f = focus(handle)
    if not f["foreground"]:
        return {"success": False, "error": "could_not_foreground_browser", **f}
    current_title = f.get("window_title", "")
    # 「換一首」: the next song replaces the one playing, when the tab in front is
    # that site. A new tab would leave the old song playing under the new one.
    # Any other page in front keeps the protective default (a new tab).
    if reuse_if_title and reuse_if_title.lower() in current_title.lower():
        same_tab = True

    role = tab_registry.current_role_for_task(task_id, current_title=current_title,
                                              target_url=url) \
        if task_id else tab_policy.classify_title(current_title)
    decision = tab_policy.decide_open_strategy(role, explicit_same_tab=same_tab)

    # §七 reuse SAFETY: even our own task tab must not be overwritten if it is on a
    # sensitive page (payment/login/checkout…) — open a new tab instead.
    if decision["strategy"] == "navigate_current" and role == tab_policy.TASK:
        from app.browser import tab_reuse_policy
        safe = tab_reuse_policy.can_reuse({"role": "task", "title": current_title, "url": ""},
                                          user_requested_new=same_tab is False and False)
        if not safe["reuse"]:
            decision = {"strategy": "new_tab", "reason": f"unsafe_reuse:{safe['reason']}",
                        "protected": True}

    if decision["strategy"] == "navigate_current":
        # Reusing this task's own tab (or an explicit same-tab request) — safe.
        if _task_cancelled(task_id):
            return {"success": False, "error": "task_cancelled",
                    "error_type": "task_cancelled"}
        if not _type_in_omnibox(url, handle):
            return {"success": False, "error": "browser_lost_front",
                    "error_type": "browser_lost_front"}
        if _task_cancelled(task_id):
            return {"success": False, "error": "task_cancelled",
                    "error_type": "task_cancelled"}
        v = verify_foreground(handle)
        # Keep the task tab's domain/title current so the NEXT same-domain
        # navigation (search → filter → watch) reuses this same tab (§一).
        if task_id and role == tab_policy.TASK:
            tab_registry.note_active_navigation(task_id, url=url,
                                                title=v.get("window_title", ""))
        return {"success": bool(v["foreground"]), "navigated_to": url,
                "opened_in": "current_tab",
                "current_tab_role": role, "control_tab_preserved": role != tab_policy.CONTROL,
                "verified_foreground": v["foreground"], **v}

    # new_tab path — protect whatever is in front (control / user / unknown).
    if role == tab_policy.CONTROL:
        tab_registry.register_control_tab(title=current_title, window_handle=str(handle))
    nt = _open_new_tab_verified(handle, current_title)
    if not nt["ok"]:
        # Could NOT confirm a new tab — do NOT type the URL (never overwrite the
        # control page). Honest failure so the agent can report / retry differently.
        return {"success": False, "error": "could_not_open_new_tab",
                "current_tab_role": role, "control_tab_preserved": True,
                "control_tab_title": current_title}
    blank_title = nt["new_title"]
    # Navigate the fresh tab, then VERIFY it actually loaded (title no longer the
    # empty new-tab title). Retry once; if it stays blank, report honestly. Do NOT
    # close the tab with Ctrl+W: if foreground/title tracking is wrong, that can close
    # a real user page. An empty extra tab is safer than closing the wrong page.
    navigated = False
    for attempt in range(2):
        if _task_cancelled(task_id):
            return {"success": False, "error": "task_cancelled",
                    "error_type": "task_cancelled",
                    "current_tab_role": role, "control_tab_preserved": True}
        # The address went nowhere when another window (the chat panel) had taken
        # the keyboard, and a blank tab was left behind.
        if not _type_in_omnibox(url, handle):
            break
        if _task_cancelled(task_id):
            return {"success": False, "error": "task_cancelled",
                    "error_type": "task_cancelled",
                    "current_tab_role": role, "control_tab_preserved": True}
        title = _wait_for_title(
            handle, lambda t: bool(t) and not tab_policy.is_new_tab_title(t) and t != blank_title,
            PAGE_START_WAIT_S)
        if title is not None:
            navigated = True
            break
    if not navigated:
        return {"success": False, "error": "navigation_failed_blank_tab_left_open",
                "current_tab_role": role, "control_tab_preserved": True,
                "navigated_to": url, "blank_title": blank_title}
    v = verify_foreground(handle)
    note_opened(url, v.get("window_title", ""))
    if task_id:
        tab_registry.add_task_tab(task_id, url=url, title=v.get("window_title", ""),
                                  window_handle=str(handle))
    return {"success": True, "navigated_to": url, "opened_in": "new_tab",
            "current_tab_role": role, "control_tab_preserved": True,
            "control_tab_title": current_title if role == tab_policy.CONTROL else "",
            "verified_foreground": v["foreground"], **v}


def _await_title_change(handle: str, before: str, *, timeout_s: float = 8.0,
                        poll_s: float = 0.4) -> dict[str, Any]:
    """Wait, bounded, for the window title to stop being the blank-tab title."""
    import time as _time

    deadline = _time.monotonic() + timeout_s
    view = verify_foreground(handle)
    while _time.monotonic() < deadline:
        if _task_cancelled():
            return view
        title = view.get("window_title", "")
        if title and title != before:
            return view
        _time.sleep(poll_s)
        view = verify_foreground(handle)
    return view


# Sites 小言 itself opened a tab for, and when. 「幫我去FB發文」 opened three Facebook
# tabs in one turn - the pre-open, the model's own new tab, and the profile step's new
# tab (owner's Chrome, 2026-11-05). A tab 小言 opened moments ago for the same site is
# the one to keep using.
_OPENED_BY_US: dict[str, tuple[float, str]] = {}


def _site_of(url: str) -> str:
    # The registrable name: the last two parts made news.ltn.com.tw, 591.com.tw and
    # every gov.tw site one site (「com.tw」), and 小言 navigated the wrong tab (review,
    # 2026-11-07; the same mistake was fixed in web_task_entry on 11-03).
    from app.browser import web_task_entry

    return web_task_entry._registrable((url or "").lower()).removeprefix("m.")


def note_opened(url: str, title: str = "") -> None:
    import time as _time

    site = _site_of(url)
    if site:
        _OPENED_BY_US[site] = (_time.time(), str(title or ""))


def opened_lately(url: str, within_s: float = 900.0) -> bool:
    import time as _time

    site = _site_of(url)
    return bool(site) and _time.time() - _OPENED_BY_US.get(site, (0.0, ""))[0] <= within_s


def ours_in_front(url: str, front_title: str, within_s: float = 900.0) -> bool:
    """The tab in front is the one 小言 opened for this site: same site, lately, and
    still the title 小言 left it on. The owner's own tab of the same site (their
    Messenger beside 小言's Facebook) has its own title and is never taken."""
    if not opened_lately(url, within_s):
        return False
    title = _OPENED_BY_US.get(_site_of(url), (0.0, ""))[1]
    return bool(title) and title == str(front_title or "")


def same_site(a: str, b: str) -> bool:
    return bool(_site_of(a)) and _site_of(a) == _site_of(b)


def new_tab(handle: str, url: str = "") -> dict[str, Any]:
    f = focus(handle)
    if not f["foreground"]:
        return {"success": False, "error": "could_not_foreground_browser", **f}
    nt = _open_new_tab_verified(handle, f.get("window_title", ""))
    if not nt["ok"]:
        return {"success": False, "error": "could_not_open_new_tab"}
    if _task_cancelled():
        return {"success": False, "error": "task_cancelled",
                "error_type": "task_cancelled"}
    if url:
        typed = _type_in_omnibox(url, handle)
        if not typed and focus(handle).get("foreground"):
            # Another window took the front for a moment right after Ctrl+T (seen after
            # tabs were closed from another process): front again, type once more.
            typed = _type_in_omnibox(url, handle)
        if not typed:
            return {"success": False, "error": "browser_lost_front",
                    "error_type": "browser_lost_front"}
        if _task_cancelled():
            return {"success": False, "error": "task_cancelled",
                    "error_type": "task_cancelled"}
        # The title was compared the instant the URL was typed, before the page
        # could load, so an ordinary navigation reported navigation_not_verified.
        # Measured: the tab opened and ChatGPT loaded, and this still returned
        # success=False - after which the agent retried and switched tabs, burning
        # the steps it needed. Loading is asynchronous; give it time to happen
        # before deciding it did not.
        v = _await_title_change(handle, nt["new_title"])
        title = v.get("window_title", "")
        note_opened(url, title)
        if not title or title == nt["new_title"]:
            return {"success": False, "error": "navigation_not_verified", **v}
        return {"success": bool(v.get("foreground")), "navigated_to": url, **v}
    v = verify_foreground(handle)
    return {"success": bool(v.get("foreground")), **v}


# How long a typed value is given to show in the intended field (read only).
READ_BACK_WAIT_S = 1.0
_READ_BACK_GAP_S = 0.08


def _verify_typed(expected: str, window: str | int | None = None, *, runtime_id: str = "",
                  replace: bool = True) -> dict[str, Any]:
    """Read the INTENDED field back - the element typed into, by its RuntimeId, not whatever
    has the focus now (2026-11-30, G5). Without an identity, the focused field. Honest about
    not being able to look. Replacing, the field must hold exactly the text."""
    from app.browser import windows_uia_bridge

    if runtime_id and window is not None:
        # A page that answers each key (re-renders, formats) shows the value a moment later:
        # read again until it reads the text or the wait ends - only reading, nothing is
        # typed again (2026-11-30).
        want = "".join((expected or "").split())
        deadline = time.monotonic() + READ_BACK_WAIT_S
        while True:
            got = windows_uia_bridge.value_of(window, runtime_id)
            value = "".join(str(got.get("value") or "").split()) if got.get("available") else ""
            ok = bool(value) and (value == want if replace else value.endswith(want))
            if ok or time.monotonic() >= deadline:
                break
            time.sleep(_READ_BACK_GAP_S)
        if not got.get("available"):
            return {"verified": False, "reason": got.get("reason", "unreadable")}
        if not value:
            return {"verified": False, "reason": "field_exposes_no_value"}
        return {"verified": ok, "reason": "" if ok else "value_mismatch", "observed_chars": len(value),
                "by": "intended_field"}
    seen = windows_uia_bridge.focused_value(window)
    if not seen.get("available"):
        return {"verified": False, "reason": seen.get("reason", "unreadable")}
    value = str(seen.get("value") or "")
    if not value:
        # A contenteditable box often exposes no Value pattern. Not a failure of the
        # typing - a failure to observe it, and those must not read the same.
        return {"verified": False, "reason": "field_exposes_no_value",
                "role": seen.get("role", "")}
    want = "".join((expected or "").split())
    got = "".join(value.split())
    return {"verified": want in got, "reason": "" if want in got else "value_mismatch",
            "observed_chars": len(got), "role": seen.get("role", "")}


_NOT_A_FIELD = frozenset({"document", "pane", "window", "button", "splitbutton", "link", "checkbox",
                          "radio", "menuitem", "menu", "menubar", "tab", "tabitem", "image",
                          "listitem", "toolbar", "scrollbar", "slider", "titlebar", "statusbar"})


# Full-width punctuation typed key by key is taken by the Chinese IME (新注音): 「？」
# opened a composition, and the Enter meant to send only closed it - the question sat
# in ChatGPT's box unsent (measured 2026-10-18: keydown Process / compositionstart on
# 「？」). Pasting goes around the IME, and a long text lands at once instead of 20-30 s.
_IME_PRONE = re.compile(r"[\u2010-\u2027\u3000-\u303f\uff00-\uffef]")


def _wants_paste(text: str) -> bool:
    # A line break typed as a key would be Enter - and Enter sends a chat message.
    return bool(text) and (len(text) > 60 or "\n" in text or "\t" in text or bool(_IME_PRONE.search(text)))


def _paste(text: str, window) -> int:
    """Put `text` in with Ctrl+V and give the owner's clipboard back exactly (every
    format it held). 0 when it cannot be saved whole - then the text is typed."""
    from app.system import clipboard

    if window is None:
        return 0
    saved = clipboard.snapshot()
    if saved is None:
        return 0
    # Windows text breaks lines with CR LF; a bare LF pasted into Google Docs ran three
    # points together on one line (2026-10-18).
    pasted = text.replace("\r\n", "\n").replace("\n", "\r\n")
    try:
        if not clipboard.write_text(pasted).ok or clipboard.read_text().text != pasted:
            return 0
        if int(ctypes.windll.user32.GetForegroundWindow() or 0) != int(window):
            return 0
        if "\t" in text:
            # A table pasted while a cell is being edited lands in that one cell (the
            # whole sheet went into A1, 2026-10-18); Esc leaves the cell first so the
            # paste spreads over the grid.
            keyboard.press_key("escape")
            time.sleep(0.15)
        keyboard.press_key("ctrl+v")
        time.sleep(0.35)                        # the page takes it before it is put back
    finally:
        clipboard.put_back(saved, what="paste")
    return len(text.replace("\r\n", "\n"))


def _focus_guard(window, runtime_id: str):
    from app.browser import windows_uia_bridge

    return lambda: windows_uia_bridge.focus_is(window, runtime_id)


def _stopped_part_way(n: int, wanted: int, why: str, replace: bool, *, select_all_sent: bool = False,
                      path: str = "keyboard") -> dict[str, Any]:
    return {"success": False, "chars": n, "chars_known": True, "error": "focus_moved_within_page",
            "error_type": "focus_moved_within_page", "path": path, "select_all_sent": bool(select_all_sent),
            "replaced": bool(replace), "partial": n > 0, "uncertain": n > 0, "stopped_because": why,
            "error_message": (f"打到第 {n}/{wanted} 個字時，游標已經不在原本那個欄位（{why}），我立刻停了；"
                              "已打的部分可能不完整，也可能有字進了別的地方。先重新看一次頁面，不要直接重打。"
                              if n else f"游標不在原本那個欄位（{why}），我沒有打字。")}


def type_text(text: str, *, replace: bool = True,
              window: str | int | None = None, expect_runtime_id: str = "") -> dict[str, Any]:
    """Type into the focused field. REPLACES what is there unless append is asked for.

    Typing is cumulative, so it is not safe to repeat: an unverified type that had
    in fact landed, retried, put the question into ChatGPT twice - 「請分析一下2026
    年台灣房市…請分析一下2026年台灣房市…」 in one prompt box. Selecting first makes the
    action idempotent, which is also what a person does when re-entering a value,
    and it clears a stale draft the field was already holding.

    The result reports executed and verified separately: characters sent is not
    evidence they landed, and a field that exposes no readable value is reported
    as unobserved rather than as success.

    Ctrl+A with focus outside an editable field selects the page rather than a
    value, and typing then goes nowhere - the same as before this change.

    With `window`, the field is fixed when typing starts (`expect_runtime_id`, else the field
    that has the focus then) and checked before Ctrl+A, before a paste and before EVERY
    character (2026-11-30, G5): the moment the focus is elsewhere - another field, another
    record, another window - or cannot be known, typing stops. It is never refocused and
    continued. What was typed is reported partial and uncertain, and the result is read from
    that field itself.
    """
    from app.safety import credential_guard

    if window is None:
        refused = credential_guard.check(text)
        if refused:
            return {**refused, "chars": 0}
    if window is not None:
        # Ctrl+A with the cursor outside any field selected the whole Google Form page,
        # and the text went into whatever happened to be focused (2026-10-15). When the
        # focus is KNOWN not to be a field, neither select nor type.
        from app.browser import windows_uia_bridge

        where = windows_uia_bridge.focused_value(window)
        # Never into a password field, never a password the owner gave (credential_guard).
        refused = credential_guard.check(text, field_is_password=bool(where.get("password")),
                                         field_name=str(where.get("name") or ""),
                                         field_role=str(where.get("role") or "edit"))
        if refused:
            return {**refused, "chars": 0, "focused_role": where.get("role", "")}
        # Only what is plainly NOT a field (the page, the window, a button or link -
        # after a Tab the focus sat on the form's 粗體 button and Ctrl+A selected the
        # page again): a rich editor may report a role outside the editable list (a
        # composer can be a group or custom), and must not be refused.
        # Focus known to be in ANOTHER window (the owner clicked into their own chat),
        # or not knowable: typing now would go somewhere 小言 cannot see.
        if not where.get("available") and where.get("reason") in ("focus_outside_target",
                                                                   "focus_window_unknown"):
            return {"success": False, "chars": 0, "error": "focus_not_in_browser",
                    "error_type": "focus_not_in_browser",
                    "error_message": "游標現在不在這個瀏覽器視窗裡（可能你剛點了別的視窗），我沒有打字。",
                    "focused_role": ""}
        if where.get("available") and where.get("role") in _NOT_A_FIELD:
            return {"success": False, "chars": 0, "error": "cursor_not_in_field",
                    "error_type": "cursor_not_in_field",
                    "error_message": "游標不在可以輸入的欄位裡，沒有打字；先點那個欄位再輸入。",
                    "focused_role": where.get("role", "")}
    guard = None
    field_id = ""
    wanted = len((text or "").replace("\r\n", "\n"))   # every character, emoji too
    if window is not None:
        from app.browser import windows_uia_bridge

        field_id = str(expect_runtime_id or "")
        if not field_id:
            ident = windows_uia_bridge.focused_identity(window)
            field_id = str(ident.get("runtime_id") or "") if ident.get("available") else ""
        if not field_id:
            # Which field the text would go into cannot be established: nothing is typed.
            return _stopped_part_way(0, wanted, "focus_not_established", replace)
        guard = _focus_guard(window, field_id)
        why = guard()
        if why:
            return _stopped_part_way(0, wanted, why, replace)
    # Every way out says the same things (2026-11-30, v3 preparation: a window switch mid-way
    # came back as "nothing sent"): the route, whether select-all went out, how many
    # characters were sent, and why it stopped.
    select_all = False
    if replace:
        keyboard.press_key("ctrl+a")
        select_all = True
    n = 0
    path = "keyboard"
    if _wants_paste(text):
        why = guard() if guard is not None else ""
        if why:
            return _stopped_part_way(0, wanted, why, replace, select_all_sent=select_all)
        n = _paste(text, window)
        if n:
            path = "paste"
    stopped = ""
    if not n:
        # A fixed pause per key, so a field that reacts to every key (a type-ahead list)
        # keeps up. Not a 「human」 rhythm: that was removed 2026-11-16.
        n, stopped = keyboard.send_text_guarded(text or "", interval=TYPE_INTERVAL_S, window=window, guard=guard)
        if stopped and stopped != "another_window_in_front":
            return _stopped_part_way(n, wanted, stopped, replace, select_all_sent=select_all)
    if window is not None and 0 < wanted and n < wanted:
        # Another window came to the front mid-way: what was typed stays, the rest
        # does not go anywhere, and it is said - partial and uncertain, like a focus move
        # inside the page.
        return {"success": False, "chars": n, "chars_known": True, "error": "focus_moved_away",
                "error_type": "focus_moved_away", "replaced": bool(replace), "path": path,
                "select_all_sent": select_all, "partial": n > 0, "uncertain": n > 0,
                "stopped_because": stopped or "another_window_in_front",
                "error_message": (f"打到一半（{n}/{wanted} 個字）焦點被移到別的視窗，我已停止輸入；"
                                  "已打的部分可能不完整。先看一次頁面，不要直接重打。" if n else
                                  "焦點被移到別的視窗，我沒有打字。")}
    check = (_verify_typed(text, window, runtime_id=field_id, replace=replace) if n > 0
             else {"verified": False, "reason": "nothing_sent"})
    return {"success": n > 0, "chars": n, "chars_known": True, "replaced": bool(replace), "path": path,
            "select_all_sent": select_all, "verified": bool(check.get("verified")), "verification": check}


def type_into_focused_field(text: str, window, *, interval: float = TYPE_INTERVAL_S) -> tuple[int, str]:
    """Type into the field that has the focus now in `window`, checking before every
    character that the focus is still there (the composer's and the form agents' own typing).
    Returns (chars sent, why it stopped - "" when all of it went)."""
    from app.browser import windows_uia_bridge

    ident = windows_uia_bridge.focused_identity(window)
    rid = str(ident.get("runtime_id") or "") if ident.get("available") else ""
    if not rid:
        return 0, "focus_not_established"
    return keyboard.send_text_guarded(text or "", interval=interval, window=window,
                                      guard=_focus_guard(window, rid))


def press(key: str) -> dict[str, Any]:
    norm = "+".join(part.strip().lower() for part in str(key or "").replace("-", "+").split("+")
                    if part.strip())
    if norm in {"ctrl+w", "control+w", "ctrl+shift+w", "control+shift+w",
                "alt+f4", "cmd+w", "meta+w"}:
        return {"success": False, "error": "close_page_shortcut_forbidden",
                "error_type": "close_page_shortcut_forbidden", "key": key}
    from app.safety import credential_guard

    refused = credential_guard.check_key(key)       # never a code digit, a paste or Enter in a code field
    if refused:
        return {**refused, "key": key}
    return {"success": keyboard.press_key(key), "key": key}


def scroll(direction: str = "down", times: int = 1) -> dict[str, Any]:
    key = "PageDown" if direction == "down" else "PageUp"
    ok = all(keyboard.press_key(key) for _ in range(max(1, times)))
    return {"success": ok, "direction": direction, "times": times}


def click_at(x: int, y: int) -> dict[str, Any]:
    """Coordinate click — last resort when an element can't be reached by keyboard (§五)."""
    return {"success": mouse.click(int(x), int(y)), "x": x, "y": y}
