"""Which of the owner's browser windows a NEW task works in (criteria P0d W2, W4; P0e).

The runtime kept one 「window in use」 for the whole program and a new task took it while it
was still open - whichever task had left it there. The P0c held-out evaluation showed where
that leads (K25): the owner looks at one window, the question and the press are about another
with the same title.

Here a task that has no window yet gets one from what is on the screen NOW:

  - the only browser window open;
  - of several, the one in front;
  - of several, when 小言's own window is in front (the owner turned to it to say this),
    the browser window nearest the front;
  - otherwise none: the caller says so and the owner brings the window they mean forward.

Only a window that is ON THE DESKTOP can be chosen (P0e). The first reading of a real desktop
(2026-12-01) found three of eight Chrome windows minimised, all of them candidates, and two
of them above visible windows in the order - so 「the one nearest the front」 could be a window
the owner cannot see. A minimised window, or one reliably not on the desktop, is set aside
wherever it stands in the order. A window whose state or identity cannot be read is not
chosen either, and it stops the search: it may be the very one the owner is looking at.

Never a window because another task used it, never 「the first one that matches」, never a
window because its title, address or account looks like another's, and never the one window
left over when the others were set aside. This module decides and reads the window list; it
binds nothing, opens nothing, restores nothing and sends no input.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Callable, Optional

AMBIGUOUS = "browser_window_ambiguous"
NOT_ON_DESKTOP = "browser_window_not_on_desktop"
UNVERIFIABLE = "browser_window_unverifiable"
# Why a new task got no window although browser windows are open.
NO_CHOICE = (AMBIGUOUS, NOT_ON_DESKTOP, UNVERIFIABLE)

# Where a browser window is, read when a choice is made.
ON_DESKTOP = "on_desktop"     # there, a browser's, visible, not minimised, not hidden by the system, with a size
MINIMIZED = "minimized"
HIDDEN = "hidden"             # reliably not on this desktop: invisible, cloaked (another virtual desktop), no size
UNKNOWN = "unknown"           # some of that could not be read, or the window's identity is not complete
_SET_ASIDE = (MINIMIZED, HIDDEN, UNKNOWN)


def _real_windows() -> list[dict]:
    """The owner's open browser windows (main windows of a normal browser), front first:
    the system lists top-level windows from the top of the pile down."""
    from app.browser import system_browser_discovery as disc
    from app.desktop.drivers import windows_uia as win_driver

    procs = {str(spec.get("process") or "").lower() for spec in disc._BROWSERS.values()}  # noqa: SLF001
    out = []
    for w in win_driver.list_windows(max_windows=160):
        proc = str(w.get("process_name") or "").lower()
        if proc in procs and not disc._is_test_window(w):  # noqa: SLF001
            out.append({"window_handle": str(w.get("window_handle") or ""), "browser": proc.replace(".exe", ""),
                        "window_title": str(w.get("title") or "")})
    return out


def _real_foreground() -> Optional[dict]:
    from app.desktop.drivers import windows_uia as win_driver

    return win_driver.get_foreground()


def _real_is_own(window: Optional[dict]) -> bool:
    from app.desktop import worker

    return worker.is_xiaoyan_window(window)


def _real_presence(window: Optional[dict]) -> str:
    """Where this browser window is NOW. What is certain is said first - a window known to be
    minimised is minimised whatever else could not be read; anything short of every answer
    is UNKNOWN, never 「on the desktop」."""
    from app.browser import window_identity
    from app.desktop.drivers import windows_uia as win_driver

    handle = str((window or {}).get("window_handle") or "")
    if not handle:
        return UNKNOWN
    state = win_driver.desktop_presence(handle) or {}
    # Each answer is yes, no, or not read. Whatever the reader hands back, a yes is a yes:
    # a 1 for 「minimised」 is not 「not known」 and certainly not 「on the desktop」.
    visible, minimized, cloaked = (None if state.get(k) is None else bool(state.get(k))
                                   for k in ("visible", "minimized", "cloaked"))
    if minimized:
        return MINIMIZED
    if visible is False or cloaked:
        return HIDDEN
    if not state.get("exists") or not (visible is True and minimized is False and cloaked is False):
        return UNKNOWN
    bounds = state.get("bounds")
    if not isinstance(bounds, dict) or "width" not in bounds or "height" not in bounds:
        return UNKNOWN
    if int(bounds["width"]) <= 0 or int(bounds["height"]) <= 0:
        return HIDDEN
    identity = window_identity.read(handle)
    if identity is None or not identity.complete or not identity.is_browser:
        return UNKNOWN
    return ON_DESKTOP


# What the screen holds, read through here so tests stand in for it.
SYSTEM = SimpleNamespace(windows=_real_windows, foreground=_real_foreground, is_own=_real_is_own)
# Where each of those windows is (P0e), read through here: a stand-in for `SYSTEM` describes
# which windows there are, this one whether the owner can see them.
PRESENCE = SimpleNamespace(read=_real_presence)


def _presence(window: dict) -> str:
    try:
        found = PRESENCE.read(window)
    except Exception:  # noqa: BLE001 - not readable is not known, and not known is not chosen
        return UNKNOWN
    return found if found in (ON_DESKTOP, MINIMIZED, HIDDEN) else UNKNOWN


def presence_of(handle) -> str:
    """Where the window with this handle is now (on_desktop / minimized / hidden / unknown)."""
    return _presence({"window_handle": str(handle or "")}) if handle else UNKNOWN


def _placed(windows: Optional[list[dict]]) -> list[tuple[dict, str]]:
    """(window, where it is) for each of these windows, in their order. The windows are the
    caller's own objects, untouched. A listed window with no handle is there and cannot be
    told apart: it counts, as one that cannot be read."""
    return [(w, _presence(w) if w.get("window_handle") else UNKNOWN) for w in (windows or []) if w]


def _listed() -> Optional[list[dict]]:
    """The open browser windows, front first; None when they could not be listed - which
    is not the same as none being open."""
    try:
        return list(SYSTEM.windows() or [])
    except Exception:  # noqa: BLE001 - not knowing is said as not knowing, never as 「none open」
        return None


def browser_windows() -> list[dict]:
    """Every open browser window, front first; [] when they cannot be listed. Not all of
    them can be chosen - see `candidates` and `survey`."""
    return [w for w, _where in _placed(_listed()) if w.get("window_handle")]


def candidates() -> list[dict]:
    """The browser windows a task may be given: those on the desktop, front first."""
    return [w for w, where in _placed(_listed()) if where == ON_DESKTOP]


def survey(windows: Optional[list[dict]] = None) -> list[dict]:
    """[{"window_handle", "presence"}] of every open browser window, front first - what a
    choice made now would be made from."""
    placed = _placed(_listed() if windows is None else windows)
    return [{"window_handle": str(w.get("window_handle") or ""), "presence": where} for w, where in placed]


def _foreground() -> Optional[dict]:
    try:
        return SYSTEM.foreground()
    except Exception:  # noqa: BLE001
        return None


def _own(window: Optional[dict]) -> bool:
    try:
        return bool(window) and bool(SYSTEM.is_own(window))
    except Exception:  # noqa: BLE001 - not known to be 小言's: it is not
        return False


def _front_of(placed: list[tuple[dict, str]]) -> tuple[str, bool]:
    """(the handle of the window the owner has in front - "" when that cannot be told,
    whether it could not be told because a window in the way could not be read)."""
    usable = [str(w.get("window_handle")) for w, where in placed if where == ON_DESKTOP]
    front = _foreground()
    fg = str((front or {}).get("window_handle") or "")
    if fg and fg in usable:
        return fg, False
    if front and _own(front):
        for w, where in placed:               # from the front down
            if where == ON_DESKTOP:
                return str(w["window_handle"]), False
            if where == UNKNOWN:
                return "", True               # it may be the one the owner sees: nothing behind it is taken
    return "", False


def in_front(windows: Optional[list[dict]] = None) -> str:
    """Of the browser windows, the handle of the one the owner has in front - "" when that
    cannot be told: the foreground window when it is one of them and on the desktop; the
    one on the desktop nearest the front when 小言's own window is in front. A minimised or
    hidden window is passed over; one that cannot be read ends the search."""
    return _front_of(_placed(_listed() if windows is None else windows))[0]


def decide(windows: Optional[list[dict]] = None) -> dict:
    """{"window": the chosen window | None, "how": only | foreground | behind_own | none |
    ambiguous | not_on_desktop | unverifiable, "count": how many browser windows are open,
    "on_desktop": how many of them could be chosen, "set_aside": {minimized, hidden, unknown}}.
    "unlisted" is one more answer: the windows could not be listed at all, so whether a
    browser is open is not known (count 0) - never read as 「none open」.
    Nothing here remembers an earlier choice."""
    listed = _listed() if windows is None else windows
    placed = _placed(listed)
    usable = [w for w, where in placed if where == ON_DESKTOP]
    seen = {"count": len(placed), "on_desktop": len(usable),
            "set_aside": {kind: sum(1 for _w, where in placed if where == kind) for kind in _SET_ASIDE}}
    if listed is None:
        return {"window": None, "how": "unlisted", **seen}
    if not placed:
        return {"window": None, "how": "none", **seen}
    if not usable:
        # Browser windows are open and none can be used: nothing is chosen, restored or opened.
        return {"window": None, "how": "unverifiable" if seen["set_aside"][UNKNOWN] else "not_on_desktop", **seen}
    if len(placed) == 1:
        return {"window": usable[0], "how": "only", **seen}
    # Several browser windows. One left over after the others were set aside is NOT 「the only
    # one」: the owner may mean a window they put away, and that is theirs to bring forward.
    handle, unreadable = _front_of(placed)
    if not handle:
        return {"window": None, "how": "unverifiable" if unreadable else "ambiguous", **seen}
    chosen = next(w for w in usable if str(w.get("window_handle")) == handle)
    how = "foreground" if str((_foreground() or {}).get("window_handle") or "") == handle else "behind_own"
    return {"window": chosen, "how": how, **seen}


def choose(windows: Optional[list[dict]] = None) -> dict:
    """{"window", "how", "count"} of `decide` - the choice without what was set aside."""
    made = decide(windows)
    return {"window": made["window"], "how": made["how"], "count": made["count"]}


def reason_for(how: str) -> str:
    """The refusal reason of a choice that chose nothing with browser windows open."""
    return {"not_on_desktop": NOT_ON_DESKTOP, "unverifiable": UNVERIFIABLE,
            "unlisted": UNVERIFIABLE}.get(how, AMBIGUOUS)


def _aside_words(set_aside: Optional[dict]) -> str:
    aside = set_aside or {}
    parts = []
    if aside.get(MINIMIZED):
        parts.append(f"{aside[MINIMIZED]} 個縮小在工作列")
    if aside.get(HIDDEN):
        parts.append(f"{aside[HIDDEN]} 個不在目前的桌面上")
    if aside.get(UNKNOWN):
        parts.append(f"{aside[UNKNOWN]} 個讀不到狀態")
    return "、".join(parts)


def ambiguous_message(count: int, set_aside: Optional[dict] = None) -> str:
    aside = _aside_words(set_aside)
    return (f"現在有 {count} 個瀏覽器視窗開著{f'（其中 {aside}）' if aside else ''}，"
            "我分不出你要用哪一個，所以沒有選、也沒有動任何一個。"
            "請把要用的那個瀏覽器視窗點到最前面，再跟我說一次。")


def no_choice_message(pick: dict) -> str:
    """Why nothing was chosen, in the owner's words (`pick` is what `choose` returned)."""
    count, aside = int(pick.get("count") or 0), pick.get("set_aside") or {}
    how = str(pick.get("how") or "")
    if how == "unlisted":
        return ("我現在讀不到這台電腦開著哪些視窗，所以不知道瀏覽器有沒有開著。"
                "我沒有選任何視窗，也沒有另外開一個瀏覽器；請稍後再說一次。")
    if how == "not_on_desktop":
        which = "它" if count == 1 else "它們"
        return (f"瀏覽器視窗有 {count} 個，但都不在畫面上（{_aside_words(aside)}）。"
                f"我沒有自己把{which}叫出來，也沒有另外開一個瀏覽器。"
                "請把要用的那個瀏覽器視窗打開到最前面，再跟我說一次。")
    if how == "unverifiable":
        return (f"現在有 {count} 個瀏覽器視窗（{_aside_words(aside)}），我確認不了哪一個是你眼前的那個，"
                "所以沒有選、也沒有動任何一個，也沒有另外開一個瀏覽器。"
                "請把要用的那個瀏覽器視窗點到最前面，再跟我說一次。")
    return ambiguous_message(count, aside)


def same_title_others(handle: str, windows: Optional[list[dict]] = None) -> int:
    """How many OTHER open browser windows carry exactly the title of this one: a question
    that names the window by its title could not tell them apart (W4.2). Minimised and hidden
    ones count too - the owner sees their titles on the taskbar. A title proves nothing about
    which window it is - this only counts what the owner could not tell."""
    windows = browser_windows() if windows is None else windows
    mine = next((w for w in windows if str(w.get("window_handle")) == str(handle)), None)
    title = " ".join(str((mine or {}).get("window_title") or "").split())
    if mine is None or not title:
        return 0
    return sum(1 for w in windows if str(w.get("window_handle")) != str(handle)
               and " ".join(str(w.get("window_title") or "").split()) == title)


def _on_top_as_the_owner_sees_it(handle: str, windows: list[dict]) -> bool:
    """「The one on top」 said of a window whose title others share: it is on the desktop AND
    it is the foreground window, or - behind 小言's own window - the FIRST browser window of
    all in the order. With a same-title window put away above it, nothing is said to be on
    top: this question is never asked where the P0d rule did not ask it (P0e E7, E9)."""
    placed = _placed(windows)
    if not any(str(w.get("window_handle")) == handle and where == ON_DESKTOP for w, where in placed):
        return False
    front = _foreground()
    if str((front or {}).get("window_handle") or "") == handle:
        return True
    return bool(front) and _own(front) and str(placed[0][0].get("window_handle")) == handle


def title_problem(handle: str, *, attended: bool, read: Callable[[], list[dict]] = browser_windows) -> Optional[dict]:
    """Before a question about an outward action in this window: None when its title is its
    own; {"note": words for the question} when other windows share the title and this one is
    the one in front; {"refuse": words} when the owner could not tell which one is meant, or
    nobody is there to tell."""
    windows = read()
    others = same_title_others(handle, windows)
    if not others:
        return None
    if not attended:
        return {"refuse": f"另外有 {others} 個標題一模一樣的瀏覽器視窗開著，排程執行時沒有人能確認是哪一個，"
                          "所以沒有送出。"}
    if _on_top_as_the_owner_sees_it(str(handle), windows):
        return {"note": f"；另外有 {others} 個標題相同的視窗，我說的是目前在最上面的這一個"}
    return {"refuse": f"另外有 {others} 個標題一模一樣的瀏覽器視窗開著，而我在用的那一個現在不在最前面，"
                      "問了你也分不出是哪一個，所以沒有問、也沒有按。"
                      "請把要用的那個視窗點到最前面，再跟我說一次。"}
