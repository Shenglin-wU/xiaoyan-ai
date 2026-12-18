"""The desktop tools may not get around the browser's checks (criteria P0f, 2026-12-02).

The browser tools check which window, which account and what the owner agreed to; the
general desktop tools checked none of that. A browser operation refused for the window
it would land in (P0e: minimised, hidden, unreadable) could be done anyway by switching
tools: desktop_bring_to_front restored the window, desktop_open_app started a browser,
Win+R opened one at an address, typing into a browser's own file dialog handed a file to
a website - and after a desktop tool had brought a browser forward, the browser tools
chose it as 「the window in front」.

So, at the one place every desktop command passes (app/desktop/worker.execute):

  F1  no desktop command brings forward, restores, focuses or starts a browser window;
  F2  no desktop input goes into any window of a browser program, its dialogs included;
  F3  no key that switches windows or opens a launcher is pressed;
  F5  a browser window that came to the front after a desktop command is marked, and a
      new task in this request does not choose it;

and at the one place a path is put into a file dialog (windows_uia.fill_file_dialog):

  F6  a browser's dialog is filled only under a one-call permit from the upload route,
      for that dialog, that path, and the window whose identity is checked again then.

A window whose program cannot be read is treated as a browser's (fail closed). This
module reads windows and keeps a little state; it sends no input and opens nothing.

Whose window is it (after 2026-12-02): a window is a browser's when its own process is a
browser's OR when any window up its owner chain (GW_OWNER) is. A browser's file dialog is
owned by the browser window, but the process that SHOWS it may be another program (Windows'
picker host) or a process the browser started; judged by its own process alone it read as
"another program", so F2 and F6 let a path and keystrokes into it. F1, F2, F5 and F6 all ask
`program_of`, so there is one rule; the upload route chooses its dialog, and F6 checks a fill,
by the same owner reading (`_dialog_owner_root`), never by the process that shows the dialog.
"""

from __future__ import annotations

import contextlib
import contextvars
import re
import threading
import time
from typing import Optional

from app.logging_setup import get_logger

logger = get_logger(__name__)

BROWSER_EXES = frozenset({"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "vivaldi.exe", "opera.exe",
                          "iexplore.exe"})
# A program name that means a browser, as a person or the model would write it.
_BROWSER_NAME_RE = re.compile(r"chrome|msedge|microsoft\s*edge|\bedge\b|firefox|\bbrave\b|\bvivaldi\b|"
                              r"\bopera\b|iexplore|internet\s*explorer|瀏覽器|谷歌|估狗|火狐|邊緣", re.I)

BROWSER, OTHER, UNKNOWN = "browser", "other", "unknown"

# What each refusal says. To the model as much as to the owner: switching tools is not a
# way around a refusal.
WHY = {
    "browser_through_browser_tools": (
        "瀏覽器的視窗只能用瀏覽器工具操作；桌面工具不會把瀏覽器叫出來、帶到前面、啟動或對它輸入，"
        "因為只有瀏覽器工具會核對是哪個視窗、哪個帳號、你同意了什麼。如果瀏覽器工具剛才拒絕了，"
        "請照它說的請使用者處理，不要換工具。"),
    "window_owner_unknown": (
        "讀不到這個視窗屬於哪個程式，可能是瀏覽器，所以沒有對它做任何事。"),
    "switch_or_launch_key": (
        "這個按鍵會切換視窗或打開啟動器（執行、開始、搜尋、工作列），可能因此開啟或叫出瀏覽器，"
        "所以沒有按。要開程式請用 desktop_open_app，要開網頁請用瀏覽器工具。"),
    "drop_on_another_window": (
        "拖曳放開的位置不在同一個程式的視窗上（可能是瀏覽器或別的程式），所以沒有拖。"),
    "browser_dialog_without_permit": (
        "這是瀏覽器的檔案視窗。檔案只會經過瀏覽器的上傳流程放進去（會先確認你同意上傳哪個檔案、"
        "到哪個視窗），桌面工具不會直接填，所以沒有填。"),
}


def refusal(reason: str, **extra) -> dict:
    return {"success": False, "executed": False, "verified": False, "error_type": reason,
            "error_message": WHY.get(reason, WHY["browser_through_browser_tools"]),
            "do_not_switch_tools": True, **extra}


# ---- whose window is it ---------------------------------------------------------------------
def _info(handle) -> dict:
    from app.desktop.drivers import windows_uia as win

    text = str(handle or "").strip()
    if not text.isdigit() or not int(text):
        return {}
    try:
        return dict(win.window_info(int(text)) or {})
    except Exception:  # noqa: BLE001 - not readable is unknown, never 「not a browser」
        return {}


def _own_program(handle) -> str:
    """browser | other | unknown, by the window's OWN process only."""
    name = str(_info(handle).get("process_name") or "").strip().lower()
    if not name:
        return UNKNOWN
    return BROWSER if name in BROWSER_EXES else OTHER


def _owner(handle) -> tuple[bool, str]:
    """(readable, owner handle or "") - the window that owns this one, as the system says."""
    from app.desktop.drivers import windows_uia as win

    text = str(handle or "").strip()
    if not text.isdigit() or not int(text):
        return True, ""
    try:
        readable, owner = win.window_owner(int(text))
    except Exception:  # noqa: BLE001 - not readable is not knowing
        return False, ""
    return bool(readable), (str(int(owner)) if owner else "")


OWNER_STEPS = 8          # owner chains are one or two deep; a longer one is not believed


def program_of(handle) -> str:
    """browser | other | unknown, for a window AND every window that owns it.

    The window and each owner in turn: a browser's anywhere on the way -> browser; a
    process that cannot be read, an owner the system does not name, a loop, or a chain
    longer than OWNER_STEPS -> unknown (treated as a browser's by every caller); only a
    window of another program with no browser-owned window above it -> other. A matching
    title or a program NAME given in a request is never asked here: the process the
    system reports is."""
    current, seen = str(handle or "").strip(), set()
    for _ in range(OWNER_STEPS + 1):
        whose = _own_program(current)
        if whose != OTHER:
            return whose
        readable, owner = _owner(current)
        if not readable:
            return UNKNOWN
        if not owner:
            return OTHER
        if owner in seen or owner == current:
            return UNKNOWN
        seen.add(current)
        current = owner
    return UNKNOWN


def is_browser_or_unknown(handle) -> bool:
    return program_of(handle) != OTHER


def names_a_browser(*texts) -> bool:
    """A program name (as given, or as resolved: a path, a shortcut) that means a browser."""
    for text in texts:
        t = str(text or "").replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
        if t and (t in BROWSER_EXES or _BROWSER_NAME_RE.search(t)):
            return True
    return False


# ---- F3: keys that switch windows or open a launcher -------------------------------------------
_WIN_LAUNCH_KEYS = frozenset({"r", "s", "q", "tab", "t", "b", "x"})
_DIGITS = frozenset("0123456789")


def switches_or_launches(combo) -> bool:
    """A key combo (keyboard.KeyCombo) that brings another window forward or opens a
    launcher from which a browser could be started."""
    if combo is None:
        return False
    key, mods = str(combo.key or "").lower(), {str(m).lower() for m in combo.modifiers}
    if key == "win" and not mods:
        return True                                         # Start
    if "win" in mods and key in _DIGITS:
        return True                                         # a taskbar program, restored or started
    if mods == {"win"} and key in _WIN_LAUNCH_KEYS:
        return True                                         # Run, search, task view, taskbar, tray, menu
    if mods == {"ctrl"} and key == "escape":
        return True                                         # Start
    if "alt" in mods and key in ("tab", "escape") and not (mods - {"alt", "shift"}):
        return True                                         # switch window
    return False


# ---- F5: browser windows a desktop command brought to the front -------------------------------
_LOCK = threading.Lock()
_FRONTED: dict[str, list[tuple[int, object]]] = {}         # task -> [(request number, identity)]
_KEPT = 200


def _task() -> str:
    from app.browser import task_binding

    return task_binding.task_key()


def _request(task: str) -> int:
    from app.browser import task_binding

    return task_binding.request_no(task)


def note_brought_forward(before: Optional[dict], after: Optional[dict], command: str) -> bool:
    """After a desktop command: a browser window is in front that was not before - mark it
    for this request. Returns whether a window was marked."""
    after_h = str((after or {}).get("window_handle") or "")
    before_h = str((before or {}).get("window_handle") or "")
    if not after_h or after_h == before_h or program_of(after_h) == OTHER:
        return False
    from app.browser import window_identity

    identity = window_identity.read(after_h) or window_identity.WindowIdentity(after_h)
    task = _task()
    with _LOCK:
        _FRONTED.setdefault(task, []).append((_request(task), identity))
        while len(_FRONTED) > _KEPT:
            _FRONTED.pop(next(iter(_FRONTED)))
    logger.warning("desktop command %s brought a browser window (or one it cannot read) to the front: %s - "
                   "not chosen by a new task in this request", command, after_h)
    return True


def brought_forward_by_desktop(handle, task: Optional[str] = None) -> bool:
    """Did a desktop command bring this window to the front in this request? Matched by
    the window's identity; a window whose identity cannot be read is matched by handle."""
    from app.browser import window_identity

    task = _task() if task is None else task
    now = _request(task)
    with _LOCK:
        marked = [ident for req, ident in _FRONTED.get(task, []) if req == now]
    if not marked:
        return False
    current = window_identity.read(handle)
    for ident in marked:
        if str(ident.hwnd) != str(handle):
            continue
        if current is None or not current.complete or not ident.complete or current == ident:
            return True
    return False


# ---- F6: a path into a browser's file dialog ------------------------------------------------
_PERMIT: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar("browser_dialog_permit", default=None)
PERMIT_TTL_S = 20.0      # the fill follows the permit at once; an older permit is no permit


def _now() -> float:
    return time.monotonic()


def _dialog_process(dialog_handle) -> Optional[tuple]:
    """(pid, creation time) of the process showing this dialog, or None when not readable."""
    from app.browser import window_identity

    try:
        info = window_identity.SYSTEM.window(str(dialog_handle)) or {}
        pid = int(info.get("process_id") or 0)
        created = float(window_identity.SYSTEM.process_created(pid) or 0) if pid else 0.0
    except Exception:  # noqa: BLE001
        return None
    return (pid, created) if pid and created else None


@contextlib.contextmanager
def dialog_permit(dialog_handle: str, path: str, window) -> object:
    """Held by the browser's upload route around ONE fill of ONE dialog, after it checked
    the owner's authorization for this file and this window. `window` is the
    WindowIdentity of the browser window the dialog belongs to.

    What the dialog was when the permit was given - who owns it, which process shows it - is
    kept with it, and it is good for one fill only, within PERMIT_TTL_S."""
    token = _PERMIT.set({"dialog": str(dialog_handle), "path": str(path), "window": window,
                         "issued": _now(), "used": False,
                         "owner_root": _dialog_owner_root(dialog_handle),
                         "process": _dialog_process(dialog_handle)})
    try:
        yield
    finally:
        _PERMIT.reset(token)


def _permit_names(permit: Optional[dict], dialog_handle, path) -> bool:
    return bool(permit) and permit["dialog"] == str(dialog_handle) and (path is None or permit["path"] == str(path))


def _protected(dialog_handle, permit) -> bool:
    """Is this dialog the guard's concern: a browser's (or not knowable), or the one a
    permit was given for - a dialog that WAS a browser's when the permit was given stays
    under its checks even if it now reads as another program's."""
    return program_of(dialog_handle) != OTHER or _permit_names(permit, dialog_handle, None)


def _still_as_permitted(dialog_handle, permit) -> Optional[dict]:
    """The window, the owner and the dialog are what they were when the permit was given."""
    from app.browser import window_identity

    if _now() - float(permit.get("issued") or 0.0) > PERMIT_TTL_S:
        logger.warning("file dialog %s not filled: its permit is older than %.0f s", dialog_handle, PERMIT_TTL_S)
        return {"filled": False, "closed": False, "reason": "dialog_permit_expired"}
    ok, why = window_identity.verify(permit.get("window"))
    if not ok:
        logger.warning("file dialog %s not filled: its browser window changed since the authorization (%s)",
                       dialog_handle, why)
        return {"filled": False, "closed": False, "reason": "browser_window_changed:" + why}
    root = _dialog_owner_root(dialog_handle)
    if root != str(permit["window"].hwnd) or root != str(permit.get("owner_root") or ""):
        # Every browser window is one process: only the owner the system names tells
        # whose dialog it is, and not knowing is not knowing.
        return {"filled": False, "closed": False, "reason": "dialog_of_another_window"}
    process = _dialog_process(dialog_handle)
    if process is None or process != permit.get("process"):
        logger.warning("file dialog %s not filled: the process showing it is not the one the permit was given for",
                       dialog_handle)
        return {"filled": False, "closed": False, "reason": "dialog_changed_since_the_permit"}
    return None


def dialog_fill_refusal(dialog_handle, path: str, *, consume: bool = False) -> Optional[dict]:
    """None when this dialog may be filled with this path; otherwise why not. A dialog of
    another program - its own process and every window that owns it - is not this
    module's concern.

    `consume=True` is asked right before the path goes in: everything is checked again,
    then the permit is spent - one fill per permit."""
    permit = _PERMIT.get()
    if not _protected(dialog_handle, permit):
        return None
    if not _permit_names(permit, dialog_handle, path):
        logger.warning("file dialog %s of a browser (or of a program that cannot be read) not filled: no permit "
                       "for this dialog and this file", dialog_handle)
        return {"filled": False, "closed": False, "reason": "browser_dialog_without_permit"}
    if permit.get("used"):
        logger.warning("file dialog %s not filled: its permit was already used", dialog_handle)
        return {"filled": False, "closed": False, "reason": "dialog_permit_already_used"}
    refused = _still_as_permitted(dialog_handle, permit)
    if refused is not None:
        return refused
    if consume:
        permit["used"] = True
    return None


def dialog_confirm_refusal(dialog_handle, path: str) -> Optional[dict]:
    """Before the dialog's own OK is pressed, after the path went in: the permit that was
    spent on this fill, and the dialog still what it was. None to go on."""
    permit = _PERMIT.get()
    if not _protected(dialog_handle, permit):
        return None
    if not _permit_names(permit, dialog_handle, path) or not permit.get("used"):
        return {"filled": True, "closed": False, "reason": "browser_dialog_without_permit"}
    refused = _still_as_permitted(dialog_handle, permit)
    return None if refused is None else {**refused, "filled": True}


def _dialog_owner_root(dialog_handle) -> str:
    """The top-level window that owns this dialog ("" when the system does not say). The
    same reading `program_of` walks (windows_uia.window_owner): an owner is always a
    top-level window - Windows gives a child's owning to its top-level parent."""
    readable, owner = _owner(dialog_handle)
    return owner if readable else ""


def reset_for_tests() -> None:
    with _LOCK:
        _FRONTED.clear()
