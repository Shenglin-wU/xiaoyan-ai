"""Desktop worker — the single serialized execution path for desktop commands.

All desktop actions go through one lock so SendInput / foreground changes never
race. Win32 calls here do not need a dedicated thread (unlike Playwright), but
the single-owner discipline (one worker, one command queue semantics) is kept:
callers submit a command name + payload and get a serializable dict back.

Resolution priority honours 開發指令 §2: native window + keyboard + control
text first; coordinates are never used by the exposed tools.
"""

from __future__ import annotations

import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from app import paths
from app.desktop import installed_apps
from app.desktop import snapshot as snap
from app.desktop import verification
from app.desktop import input_controller, scroll_probe
from app.desktop.drivers import keyboard
from app.desktop.drivers import windows_uia as win
from app.desktop.element_registry import ElementRegistry
from app.logging_setup import get_logger
from app.safety import browser_desktop_guard as browser_guard
from app.system import clipboard

logger = get_logger("app.desktop.worker")

_LOCK = threading.RLock()
_REGISTRY = ElementRegistry()

# Friendly app names (Traditional Chinese + English) → launch spec.
_APP_MAP = {
    "記事本": "notepad.exe", "notepad": "notepad.exe",
    "小畫家": "mspaint.exe", "paint": "mspaint.exe", "mspaint": "mspaint.exe",
    "計算機": "calc.exe", "小算盤": "calc.exe", "calc": "calc.exe", "calculator": "calc.exe",
    "檔案總管": "explorer.exe", "檔案管理": "explorer.exe", "檔案管理員": "explorer.exe",
    "我的電腦": "explorer.exe", "本機": "explorer.exe", "資料夾": "explorer.exe",
    "explorer": "explorer.exe", "file explorer": "explorer.exe",
    "命令提示字元": "cmd.exe", "cmd": "cmd.exe",
    "powershell": "powershell.exe", "終端機": "wt.exe", "terminal": "wt.exe",
    "工作管理員": "taskmgr.exe", "taskmgr": "taskmgr.exe",
    "控制台": "control.exe", "control": "control.exe",
    "寫字板": "write.exe", "wordpad": "write.exe", "write": "write.exe",
    "設定": "ms-settings:", "settings": "ms-settings:",
    "音效設定": "ms-settings:sound", "聲音設定": "ms-settings:sound",
    "麥克風設定": "ms-settings:privacy-microphone",
    "藍牙設定": "ms-settings:bluetooth",
    "網路設定": "ms-settings:network",
    "顯示設定": "ms-settings:display",
    "印表機設定": "ms-settings:printers", "printer settings": "ms-settings:printers",
    "wifi 設定": "ms-settings:network-wifi", "wi-fi 設定": "ms-settings:network-wifi",
    "wifi settings": "ms-settings:network-wifi", "無線網路設定": "ms-settings:network-wifi",
    "音量混合器": "ms-settings:apps-volume", "volume mixer": "ms-settings:apps-volume",
    "電源設定": "ms-settings:powersleep", "power settings": "ms-settings:powersleep",
    "儲存空間設定": "ms-settings:storagesense", "storage settings": "ms-settings:storagesense",
    "開機啟動": "ms-settings:startupapps", "啟動應用程式": "ms-settings:startupapps",
    "startup apps": "ms-settings:startupapps",
    "windows update": "ms-settings:windowsupdate", "更新設定": "ms-settings:windowsupdate",
    "疑難排解": "ms-settings:troubleshoot", "troubleshoot": "ms-settings:troubleshoot",
    "時間設定": "ms-settings:dateandtime", "日期時間設定": "ms-settings:dateandtime",
    "預設應用程式": "ms-settings:defaultapps",
    "sound settings": "ms-settings:sound", "bluetooth settings": "ms-settings:bluetooth",
    "network settings": "ms-settings:network", "display settings": "ms-settings:display",
    "下載資料夾": "shell:Downloads", "downloads": "shell:Downloads",
    "桌面資料夾": "shell:Desktop", "desktop folder": "shell:Desktop",
    "文件資料夾": "shell:Personal", "documents": "shell:Personal",
    "圖片資料夾": "shell:My Pictures", "pictures": "shell:My Pictures",
    # 「報告刪掉了好慌」: it tried to open the Recycle Bin twice, failed, and could only
    # tell the user to go and find it. Opening it is reading, not restoring.
    "資源回收筒": "shell:RecycleBinFolder", "資源回收桶": "shell:RecycleBinFolder",
    "回收筒": "shell:RecycleBinFolder", "回收桶": "shell:RecycleBinFolder",
    "recycle bin": "shell:RecycleBinFolder",
}

_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Windows.UI.Core.CoreWindow"}
# Editors opened to WRITE something get their own window. Reusing the one already
# open typed 「小言操作測試 123」 into the user's own 新文字文件 (6).txt and Ctrl+S
# saved it. Apps without documents (LINE, a browser, Explorer) are still brought
# forward rather than launched twice.
_NEW_WINDOW_APPS = frozenset({"notepad.exe", "mspaint.exe", "write.exe", "wordpad.exe"})


def _focus_until_foreground(handle: str, *, attempts: int = 4, delay: float = 0.18) -> dict:
    """Focus a window and verify it survived transient OS focus stealers."""
    last = {}
    ok = False
    for _ in range(max(1, attempts)):
        ok = bool(win.focus(handle)) or ok
        time.sleep(delay)
        last = win.get_foreground() or {}
        if last.get("window_handle") == handle:
            return {"ok": True, "foreground": last}
        if (last.get("process_name") or "").lower() == "shellexperiencehost.exe" \
                or "通知" in (last.get("title") or ""):
            keyboard.press_key("Escape")
            time.sleep(0.15)
    return {"ok": ok, "foreground": last}


def available() -> bool:
    return win.available() and keyboard.available()


def _resolve_app(app_name: str) -> Optional[str]:
    if not app_name:
        return None
    key = app_name.strip().lower()
    # exact / known mapping first (Chinese names + system apps)
    for k, v in _APP_MAP.items():
        if key == k.lower():
            return v
    # contains match (e.g. "打開記事本" already stripped by caller, but be lenient)
    # Longest name first. 「Sound Settings」 stopped at 「settings」 and opened the
    # Settings home page; 「打開下載資料夾」 stopped at 「資料夾」 and opened Explorer.
    hits = [k for k in _APP_MAP if k.lower() in key]
    if hits:
        return _APP_MAP[max(hits, key=len)]
    # then the machine's actually-installed apps (Start Menu / registry App Paths) — finds
    # LINE / Chrome / 第三方軟體 without a per-app special case, so opening them needs no detour.
    hit = installed_apps.resolve(app_name)
    if hit and hit.get("path"):
        return hit["path"]
    # Raw fallback: ONLY a bare executable name (e.g. notepad.exe). We refuse arbitrary
    # strings / paths / URLs / .lnk here — those would let `_launch` shell-open anything
    # under a low-risk tool. Trusted .lnk/exe paths only ever come from the scan above.
    raw = app_name.strip()
    if re.fullmatch(r"[\w.\- ]+\.exe", raw, re.IGNORECASE):
        return raw
    return None


def _launch(spec: str) -> None:
    if spec.endswith(":") or spec.startswith(("ms-settings:", "shell:")):
        if sys.platform == "win32":
            import os

            os.startfile(spec)  # type: ignore[attr-defined]
        return
    if spec.lower().endswith(".lnk"):  # Start-Menu shortcut → shell-launch it directly
        if sys.platform == "win32":
            import os

            os.startfile(spec)  # type: ignore[attr-defined]
            return
    creation = 0x00000008 if sys.platform == "win32" else 0  # DETACHED_PROCESS
    try:
        subprocess.Popen([spec], creationflags=creation, close_fds=True)
    except FileNotFoundError:
        # Some apps need the shell (e.g. store-app shims). Use start via cmd.
        subprocess.Popen(["cmd", "/c", "start", "", spec], creationflags=creation)


def _find_existing_app_window(app_name: str, spec: str, exe_hint: str) -> dict | None:
    """Return an already-open app window before launching a duplicate process.

    This stays generic: exe name first, then the user-facing app name / shortcut
    stem as a title hint. It avoids a slow relaunch when the user simply says
    "open LINE" or "open Chrome" while that app is already running.
    """
    hints: list[tuple[str, str]] = []
    if exe_hint:
        hints.append(("process_name", exe_hint))
        if exe_hint.endswith(".exe"):
            hints.append(("process_name", exe_hint[:-4]))
    for value in (app_name, Path(spec).stem):
        text = str(value or "").strip()
        if text and text.lower() not in {"shell", "ms-settings"}:
            hints.append(("title", text))
            hints.append(("process_name", text))

    seen: set[tuple[str, str]] = set()
    for kind, value in hints:
        key = (kind, value.lower())
        if key in seen:
            continue
        seen.add(key)
        found = win.find_window(**{kind: value})
        if found and found.get("class_name") not in _SHELL_CLASSES:
            if browser_guard.is_browser_or_unknown(found.get("window_handle")):
                # 「LINE」 found a Chrome window titled 「LINE - Google Chrome」: a browser
                # window is never what another program's name brings forward (P0f F1).
                continue
            return found
    return None


def _open_path(payload: dict) -> dict:
    raw = str(payload.get("path") or "").strip()
    if not raw:
        return {"success": False, "error_type": "missing_path",
                "error_message": "Missing path."}
    try:
        import os

        p = Path(os.path.expandvars(raw)).expanduser().resolve()
    except Exception:  # noqa: BLE001
        return {"success": False, "error_type": "invalid_path",
                "error_message": "這個路徑無法解析。"}
    if not p.exists():
        return {"success": False, "error_type": "path_not_found",
                "error_message": "找不到這個檔案或資料夾。", "path": str(p)}
    before = win.get_foreground() or {}
    # A window that was not there before counts even if Windows keeps it behind the
    # one in front: live, 「打開它的所在資料夾」 opened Downloads in the background and
    # was reported unconfirmed. Handles, not titles, so a Downloads window the user
    # already had open is never taken for the new one.
    before_handles = {w.get("window_handle") for w in (win.list_windows() or [])}
    try:
        import os

        os.startfile(str(p))  # type: ignore[attr-defined]
    except Exception as e:  # noqa: BLE001
        return {"success": False, "error_type": "open_path_failed",
                "error_message": f"{type(e).__name__}: {e}", "path": str(p)}

    name = p.name.lower()
    stem = p.stem.lower()
    verified = False
    fg = before
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        time.sleep(0.2)
        fg = win.get_foreground() or {}
        title = str(fg.get("title") or "").lower()
        proc = str(fg.get("process_name") or "").lower()
        if fg.get("window_handle") and fg.get("window_handle") != before.get("window_handle"):
            if (name and name in title) or (stem and stem in title) or (p.is_dir() and "explorer" in proc):
                verified = True
                break
        if (name and name in title) or (stem and stem in title):
            verified = True
            break
        fresh = next((w for w in (win.list_windows() or [])
                      if w.get("window_handle") not in before_handles
                      and ((name and name in str(w.get("title") or "").lower())
                           or (stem and stem in str(w.get("title") or "").lower()))), None)
        if fresh:
            fg, verified = fresh, True
            break
    return {
        "success": True,
        "verified": verified,
        "path": str(p),
        "is_dir": p.is_dir(),
        "window": fg,
        "verification_evidence": ["matching_window_observed"] if verified else ["startfile_dispatched"],
    }


def _open_app(payload: dict) -> dict:
    app_name = payload.get("app_name", "")
    spec = _resolve_app(app_name)
    if not spec:
        return {"success": False, "error_type": "unknown_app",
                "error_message": f"這台電腦找不到「{app_name}」這個程式。可以用 app_find 查它的正式名稱"
                                 "或是否需要安裝（安裝會先問使用者）。"}
    before = win.get_foreground() or {}
    before_handle = before.get("window_handle")
    exe_hint = Path(spec).name.lower() if not spec.endswith(":") else ""
    existing = (None if exe_hint in _NEW_WINDOW_APPS
                else _find_existing_app_window(app_name, spec, exe_hint))
    if existing:
        _focus_until_foreground(existing.get("window_handle"))
        _ORIGIN["window_handle"] = before_handle
        _ORIGIN["title"] = before.get("title", "")
        fg = win.get_foreground() or existing
        verified = fg.get("window_handle") == existing.get("window_handle")
        return {"success": True,
                "verified": verified,
                "window": fg if verified else existing,
                "app_name": app_name,
                "already_running": True,
                "verification_evidence": ["existing_window_focused"] if verified else ["existing_window_found"]}
    # Which windows existed before, so the one that appears is recognised as NEW. Taking
    # the first window of the program returned the user's own Notepad - its
    # 「確認另存新檔」 box, even - as the window 小言 had just opened.
    before_handles = {w.get("window_handle") for w in win.list_windows()}
    _launch(spec)
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        time.sleep(0.25)
        # prefer a NEW window of the launched program, and never a dialog
        if exe_hint:
            fresh = [w for w in win.list_windows()
                     if (w.get("process_name") or "").lower() == exe_hint
                     and w.get("window_handle") not in before_handles
                     and w.get("class_name") not in _SHELL_CLASSES | {"#32770"}]
            found = fresh[0] if fresh else (
                None if exe_hint in _NEW_WINDOW_APPS else win.find_window(process_name=exe_hint))
            if found and found.get("class_name") not in _SHELL_CLASSES:
                # §7: bring the just-opened app to the front so the user sees it
                # (and it isn't left behind another foreground window).
                _focus_until_foreground(found.get("window_handle"))
                _ORIGIN["window_handle"] = before_handle
                _ORIGIN["title"] = before.get("title", "")
                fg2 = win.get_foreground() or found
                return {"success": True,
                        "window": fg2 if fg2.get("window_handle") == found.get("window_handle") else found,
                        "app_name": app_name}
        fg = win.get_foreground()
        if (fg and fg.get("window_handle") != before_handle
                and fg.get("title") and fg.get("class_name") not in _SHELL_CLASSES):
            return {"success": True, "window": fg, "app_name": app_name}
    fg = win.get_foreground() or {}
    if fg.get("title"):
        return {"success": True, "window": fg, "app_name": app_name,
                "note": "launched_but_focus_uncertain"}
    return {"success": False, "error_type": "app_open_unverified",
            "error_message": "已嘗試啟動程式，但未能確認視窗出現"}


def _list_apps(payload: dict) -> dict:
    """Read-only: the friendly names of apps installed on this machine (so 小言 can answer
    「我有哪些軟體可以開」 and pick the right one). Names only — no paths to the model."""
    try:
        limit = int(payload.get("limit", 250)) if payload else 250
    except (TypeError, ValueError):
        limit = 250
    names = installed_apps.list_names(limit=max(1, min(limit, 500)))
    return {"success": True, "apps": names, "count": len(names)}


def is_xiaoyan_window(window: dict | None) -> bool:
    """A window that belongs to 小言 itself: its program runs from 小言's own folder.

    「我現在最前面的是哪個程式」 is asked in 小言's own chat panel, so the chat panel
    is always the foreground window, and the answer was 「a Python window titled tk」.
    """
    path = str((window or {}).get("process_path") or "").replace("/", "\\").lower()
    if not path:
        return False
    try:
        from app import paths

        root = str(paths.PROJECT_ROOT).replace("/", "\\").lower().rstrip("\\") + "\\"
    except Exception:  # noqa: BLE001
        return False
    return path.startswith(root)


def _get_active_window(_payload: dict) -> dict:
    import datetime

    fg = win.get_foreground()
    if fg and ((fg.get("process_name") or "").lower() == "shellexperiencehost.exe"
               or "通知" in (fg.get("title") or "")):
        keyboard.press_key("Escape")
        time.sleep(0.2)
        fg = win.get_foreground()
    if not fg:
        return {"success": False, "error_type": "no_foreground_window",
                "error_message": "目前沒有前景視窗"}
    fg = dict(fg)
    if is_xiaoyan_window(fg):
        # The owner is talking to 小言, so its panel is in front. What they mean is
        # the window they were using: the next one down in z-order that is not ours.
        for other in win.list_windows(max_windows=40):
            if not is_xiaoyan_window(other):
                fg = dict(other)
                fg["behind_xiaoyan"] = True
                break
    fg["observed_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    return {"success": True, **fg}


def _list_windows(payload: dict) -> dict:
    wins = win.list_windows(max_windows=payload.get("max_windows", 60))
    return {"success": True, "windows": wins, "count": len(wins)}


def _focus_window(payload: dict) -> dict:
    handle = payload.get("window_handle")
    if not handle:
        match = win.find_window(title=payload.get("title"),
                                process_name=payload.get("process_name"))
        if not match:
            return {"success": False, "error_type": "window_not_found",
                    "error_message": "找不到符合的視窗"}
        handle = match["window_handle"]
    foc = _focus_until_foreground(handle)
    fg = foc["foreground"]
    verified = bool(foc["ok"]) and fg.get("window_handle") == handle
    return {"success": bool(foc["ok"]), "verified": verified, "window": fg,
            "verification_evidence": ["foreground_match"] if verified else []}


# Remembers the foreground window present before 小言 brought its target to the
# front, so a task can restore the user's previous window afterwards (§D).
_ORIGIN: dict = {"window_handle": None, "title": ""}


def _resolve_handle(payload: dict):
    handle = payload.get("window_handle")
    if handle:
        return handle, None
    match = win.find_window(title=payload.get("title"),
                            process_name=payload.get("process_name"))
    if not match:
        return None, {"success": False, "error_type": "window_not_found",
                      "error_message": "找不到符合的視窗"}
    return match["window_handle"], None


def _bring_to_front(payload: dict) -> dict:
    """Bring a target window to the foreground so the user can SEE 小言 operate
    (§D). Records the previous foreground window for later restore. Respects an
    already-foreground target (no needless focus-stealing) and verifies
    foreground=true honestly."""
    handle, err = _resolve_handle(payload)
    if err:
        return err
    fg_before = win.get_foreground() or {}
    # Record the user's current window as the origin (unless it IS the target).
    if payload.get("record_origin", True) and fg_before.get("window_handle") != handle:
        _ORIGIN["window_handle"] = fg_before.get("window_handle")
        _ORIGIN["title"] = fg_before.get("title", "")
    # Already in front → success without stealing focus again.
    if fg_before.get("window_handle") == handle:
        return {"success": True, "verified": True, "already_foreground": True,
                "window": fg_before, "origin_window_handle": _ORIGIN["window_handle"],
                "verification_evidence": ["already_foreground"]}
    foc = _focus_until_foreground(handle)
    fg = foc["foreground"]
    verified = bool(foc["ok"]) and fg.get("window_handle") == handle
    return {"success": bool(foc["ok"]), "verified": verified, "already_foreground": False,
            "window": fg, "origin_window_handle": _ORIGIN["window_handle"],
            "verification_evidence": ["foreground_match"] if verified else []}


def _restore_foreground(payload: dict) -> dict:
    """Restore a previously-recorded (or explicitly given) window to the
    foreground after a task (§D — restore_previous_window_after_task)."""
    handle = payload.get("window_handle") or _ORIGIN.get("window_handle")
    if not handle:
        return {"success": False, "error_type": "no_origin_window",
                "error_message": "沒有可還原的先前視窗"}
    foc = _focus_until_foreground(handle)
    fg = foc["foreground"]
    verified = bool(foc["ok"]) and fg.get("window_handle") == handle
    return {"success": bool(foc["ok"]), "verified": verified, "window": fg,
            "verification_evidence": ["foreground_match"] if verified else []}


def _snapshot(payload: dict) -> dict:
    return snap.build_window_snapshot(_REGISTRY, max_controls=payload.get("max_controls", 80))


def _type_text(payload: dict) -> dict:
    text = payload.get("text", "")
    from app.safety import credential_guard

    refused = credential_guard.check(text)          # never a password (credential_guard)
    if refused:
        return refused
    use_clipboard_paste = bool(payload.get("use_clipboard_paste") or payload.get("paste"))
    fg = win.get_foreground()
    if not fg:
        return {"success": False, "error_type": "no_foreground_window",
                "error_message": "沒有可輸入的前景視窗"}
    handle = fg["window_handle"]
    raw_before = win.read_control_text(handle)
    before = raw_before or ""
    window_meta = {"title": fg["title"], "process_name": fg["process_name"]}
    # Without a standard edit control, WM_GETTEXT reads the WINDOW TITLE (Chrome, LINE,
    # Word) or nothing at all - neither ever shows what was typed. In that case there is
    # no read-back, and 「unchanged」 must not be taken to mean 「nothing landed」.
    readback = raw_before is not None and before != "" and before != (fg.get("title") or "")

    # Preferred path: a standard edit control accepts a direct WM_SETTEXT append,
    # which is focus-independent and reliable (no SendInput timing races). We
    # append (before + text) so existing content is preserved.
    if win.has_edit_child(handle):
        target = before + text
        win.set_control_text(handle, target)
        time.sleep(0.05)
        after = win.read_control_text(handle) or ""
        verified = text in after and after == target
        return {"success": True, "chars_sent": len(text), "verified": bool(verified),
                "window": window_meta,
                "verification_evidence": ["control_text_contains"] if verified else []}

    # In a chat app the box is what gets SENT: typing again after a retry appended the
    # message to itself (「這是小言的測試訊息這是小言的測試訊息」, live LINE test 2026-11-09).
    # When the cursor is in a text field of a messenger, what is typed replaces it.
    if text and _messenger_in_front() and _focused_field_in(handle):
        keyboard.press_key("Ctrl+A")
        time.sleep(0.05)

    if use_clipboard_paste and text:
        previous = clipboard.read_text()
        written = clipboard.write_text(text)
        if written.ok:
            time.sleep(0.05)
            pasted = keyboard.press_key("Ctrl+V")
            time.sleep(0.12)
            after = win.read_control_text(handle) or ""
            restored = False
            if previous.ok:
                restored = clipboard.write_text(previous.text).ok
            else:
                restored = clipboard.clear().ok
            ev = ["clipboard_paste_executed"] if pasted else []
            if text in after:
                ev.append("control_text_contains")
            if restored:
                ev.append("clipboard_restored")
            verified = pasted and "control_text_contains" in ev
            return {
                "success": bool(pasted),
                "chars_sent": len(text) if pasted else 0,
                "verified": bool(verified),
                "window": window_meta,
                "input_method": "clipboard_paste",
                "clipboard_restored": restored,
                "verification_evidence": ev,
            }

    # Fallback: no standard edit control — inject keystrokes to the focused
    # control (custom-drawn inputs). Settle + poll + one safe re-send on a miss.
    def _send_and_wait() -> tuple[int, str, list[str]]:
        # Let the focused control settle before injecting keystrokes (the edit
        # control rejects input for a short window after a focus transition).
        time.sleep(0.35)
        n = keyboard.send_text(text)
        # SendInput is asynchronous to the target's message queue; poll until the
        # typed text appears before judging.
        for _ in range(15):
            time.sleep(0.1)
            cur = win.read_control_text(handle)
            if cur is not None and text and text in cur:
                return n, cur, ["control_text_contains"]
        return n, (win.read_control_text(handle) or ""), []

    if not readback:
        # Type ONCE. The old retry fired whenever the read-back was unchanged, which in
        # these apps is always (title in, title out, or "" and ""), so every message was
        # typed twice. WM_GETTEXT cannot see these boxes, but UIA can: the focused field
        # is read back, and only what is seen there is claimed. Unverified typing made the
        # model type a LINE message again by another way - 12 steps for one message
        # (live LINE test, 2026-11-09).
        time.sleep(0.35)
        sent = keyboard.send_text(text)
        seen = _focused_field_holds(handle, text) if sent else False
        return {"success": sent > 0, "chars_sent": sent, "verified": seen,
                "readback": seen, "window": window_meta,
                "verification_evidence": (["keystrokes_sent"] if sent else [])
                + (["focused_field_contains"] if seen else [])}

    sent, after, ev = _send_and_wait()
    # Safe retry: if NOTHING landed (a readable control unchanged), the first burst was
    # lost to a focus transition — re-focus and re-send once. No duplication risk
    # because the control is readable and still empty of our text.
    if not ev and after == before:
        win.focus(handle)
        sent2, after, ev = _send_and_wait()
        sent = max(sent, sent2)

    verified = bool(ev) or (after != before and text and text in after)
    return {"success": sent > 0, "chars_sent": sent, "verified": bool(verified),
            "window": {"title": fg["title"], "process_name": fg["process_name"]},
            "verification_evidence": ev or (["control_text_changed"] if verified else [])}


def _set_text(payload: dict) -> dict:
    text = payload.get("text", "")
    from app.safety import credential_guard

    refused = credential_guard.check(text)          # never a password (credential_guard)
    if refused:
        return refused
    handle = payload.get("window_handle")
    fg = win.get_foreground()
    if not handle:
        if not fg:
            return {"success": False, "error_type": "no_foreground_window",
                    "error_message": "沒有可輸入的前景視窗"}
        handle = fg["window_handle"]
    ok = win.set_control_text(handle, text)
    if not ok:
        # Not a standard edit control (LINE, Chrome-like apps): the field the cursor is in
        # takes the text through UIA's Value pattern - no keyboard, the whole box replaced,
        # read back. LINE's message box accepts it (measured, 2026-11-09).
        put = _set_focused_field(handle, text)
        if put is not None:
            return {"success": put, "verified": put, "input_method": "uia_value",
                    "verification_evidence": ["focused_field_equals"] if put else [],
                    "window": {"title": (fg or {}).get("title")},
                    **({} if put else {"error_type": "value_not_taken",
                                       "error_message": "輸入框沒有接受這段文字。先點輸入框，再用 desktop_type_text 打字。"})}
        return {"success": False, "error_type": "no_standard_text_box",
                "error_message": "這個程式的輸入框不是標準文字框，游標也不在可以輸入的欄位。"
                                 "先點那個輸入框，再用 desktop_set_text（或 desktop_type_text）。"}
    time.sleep(0.05)
    ev = verification.control_text_equals(handle, text)
    return {"success": ok, "verified": bool(ev),
            "verification_evidence": ev,
            "window": {"title": (fg or {}).get("title")}}


def _press_key(payload: dict) -> dict:
    from app.agent import safety

    key = payload.get("key", "")
    combo = keyboard.parse_combo(key)
    if combo is None:
        return {"success": False, "error_type": "unknown_key",
                "error_message": f"不支援的按鍵：{key}"}
    if safety.closes_page(combo):
        return {"success": False, "error_type": "close_page_shortcut_forbidden",
                "error_message": "This key can close a tab or window and is not allowed."}
    from app.safety import credential_guard

    refused = credential_guard.check_key(key)       # never a code digit, a paste or Enter in a code field
    if refused:
        return {**refused, "key": key}
    before = _foreground_marker()
    ok = keyboard.press_key(key)
    if not ok:
        return {"success": False, "key": key, "error_type": "unknown_key",
                "error_message": f"不支援的按鍵：{key}"}
    # A key press is only VERIFIED when something observable changed: the window in
    # front, or its title. Otherwise it ran, and that is all that can be said.
    evidence: list[str] = ["key_sent"]
    after = before
    for _ in range(3):
        time.sleep(0.1)
        after = _foreground_marker()
        if after != before:
            break
    if before and after and after[0] != before[0]:
        evidence.append("foreground_window_changed")
    elif before and after and after[1] != before[1]:
        evidence.append("window_title_changed")
    verified = len(evidence) > 1
    messenger = _messenger_in_front() if safety._sends(combo) else ""
    if messenger:
        # Enter in a chat app sends (safety asked first): the reply may say it was sent.
        evidence.append(f"send_key_in_messenger:{messenger}")
    return {"success": True, "key": key, "verified": verified,
            "verification_evidence": evidence}


def _focused_field_holds(handle: str, text: str) -> bool:
    """The field the cursor is in (this window) now shows the typed text (UIA)."""
    try:
        from app.browser import windows_uia_bridge as uia

        for _ in range(6):
            f = uia.focused_value(handle)
            if f.get("available") and f.get("editable") and text and text in str(f.get("value") or ""):
                return True
            time.sleep(0.1)
    except Exception:  # noqa: BLE001
        return False
    return False


def _set_focused_field(handle: str, text: str):
    """Set the focused editable field of this window through UIA's Value pattern.
    True / False when tried (read back equal or not), None when there is no such field."""
    try:
        from app.browser import windows_uia_bridge as uia

        return uia.set_focused_value(handle, text)
    except Exception:  # noqa: BLE001
        return None


def _focused_field_in(handle: str) -> bool:
    """The keyboard focus is in a text field of this window (UIA); False when unknown."""
    try:
        from app.browser import windows_uia_bridge as uia

        f = uia.focused_value(handle)
    except Exception:  # noqa: BLE001
        return False
    return bool(f.get("available") and f.get("editable"))


def _messenger_in_front() -> str:
    from app.agent import safety

    fg = win.get_foreground() or {}
    return safety._MESSENGERS.get(str(fg.get("process_name") or "").lower(), "")


def _foreground_marker() -> tuple[str, str] | None:
    try:
        fg = win.get_foreground() or {}
    except Exception:  # noqa: BLE001
        return None
    if not fg:
        return None
    return (str(fg.get("window_handle") or ""), str(fg.get("title") or ""))


def _center_of_bounds(bounds: dict | list | tuple | None):
    if isinstance(bounds, dict):
        left = bounds.get("left", bounds.get("x"))
        top = bounds.get("top", bounds.get("y"))
        right = bounds.get("right")
        bottom = bounds.get("bottom")
        width = bounds.get("width")
        height = bounds.get("height")
        if right is None and width is not None and left is not None:
            right = left + width
        if bottom is None and height is not None and top is not None:
            bottom = top + height
    elif isinstance(bounds, (list, tuple)) and len(bounds) == 4:
        left, top, right, bottom = bounds
    else:
        return None
    try:
        left, top, right, bottom = float(left), float(top), float(right), float(bottom)
    except Exception:  # noqa: BLE001
        return None
    if right <= left or bottom <= top:
        return None
    return int((left + right) / 2), int((top + bottom) / 2)


def _looks_like_close_control(rec: dict) -> bool:
    parts = [str(rec.get(k, "") or "") for k in (
        "name", "text", "label", "control_type", "automation_id", "class_name"
    )]
    lowered = [p.strip().lower() for p in parts if p and p.strip()]
    label = " ".join(lowered)
    close_words = ("關閉", "关闭", "close", "closebutton", "close button")
    if any(w in label for w in close_words):
        return True
    # A bare x/× can be a close button, but treating "x" as a substring makes
    # normal controls such as "text", "textbox", or "Excel" impossible to click.
    if any(p in {"x", "×"} for p in lowered):
        return True
    return False


def _control_identity(rec: dict) -> tuple[str, str, str]:
    return (str(rec.get("automation_id") or "").strip().casefold(),
            str(rec.get("class_name") or rec.get("control_type") or "").strip().casefold(),
            str(rec.get("text") or rec.get("name") or rec.get("label") or "").strip().casefold())


def _find_same_control(target: dict, controls: list[dict]) -> dict | None:
    target_id, target_class, target_text = _control_identity(target)
    if target_id:
        hit = next((c for c in controls if _control_identity(c)[0] == target_id), None)
        if hit:
            return hit
    exact = [c for c in controls if _control_identity(c)[1:] == (target_class, target_text)]
    if len(exact) == 1:
        return exact[0]
    return None


_REVALIDATE_MAX_CONTROLS = 400


def _near_points(a, b, slack: int = 8) -> bool:
    pa, pb = _center_of_bounds(a), _center_of_bounds(b)
    return bool(pa and pb and abs(pa[0] - pb[0]) <= slack and abs(pa[1] - pb[1]) <= slack)


def _control_now(rec: dict) -> tuple[dict | None, dict | None]:
    """(the control a snapshot ref meant, as it is NOW; or the refusal).

    The snapshot's window is read again just before the mouse goes down, and the SAME
    control must be found in it: the same AutomationId when it has one, and the same kind
    and text - several of them are told apart by place, and one with neither text nor
    AutomationId is only itself at its own place. Clicked at where it is now. A control that
    is gone, renamed, or not one is refused: a ref is a line in a list read earlier, and a
    click at its old point lands on whatever is there now (UIA identity fix, 2026-11-28)."""
    handle = str(getattr(_REGISTRY, "_window_handle", "") or "")
    if not handle:
        return None, {"success": False, "error_type": "stale_element_ref",
                      "error_message": "Desktop snapshot window is unknown; take a new desktop_snapshot.",
                      "needs_new_snapshot": True}
    try:
        controls, _source = snap.read_operable_controls(handle, max_controls=_REVALIDATE_MAX_CONTROLS)
    except Exception:  # noqa: BLE001 - not read is not 「still there」
        controls = []
    aid, kind, text = _control_identity(rec)
    same = [c for c in controls if _control_identity(c)[1:] == (kind, text)
            and (not aid or _control_identity(c)[0] == aid)]
    several = len(same) > 1
    if not text and not aid:
        same = [c for c in same if _near_points(c.get("bounds"), rec.get("bounds"))]
    elif several:
        same = [c for c in same if _near_points(c.get("bounds"), rec.get("bounds"))] or same
    if len(same) == 1:
        return same[0], None
    if not same:
        return None, {"success": False, "error_type": "stale_element_ref",
                      "error_message": "The control from the snapshot is no longer there as it was; "
                                       "take a new desktop_snapshot before acting.",
                      "needs_new_snapshot": True}
    return None, {"success": False, "error_type": "ambiguous_element",
                  "error_message": "More than one control now matches the snapshot ref; "
                                   "take a new desktop_snapshot and choose again.",
                  "needs_new_snapshot": True}



def _control_state(rec: dict | None) -> tuple:
    if not rec:
        return ()
    return (_control_identity(rec), bool(rec.get("enabled", True)),
            bool(rec.get("visible", True)), bool(rec.get("checked", False)),
            bool(rec.get("focused", False)),
            str(rec.get("value") or ""))


_PRIVATE_USER32 = None


def _private_user32():
    """A user32 handle of our own, with the signatures these calls need.

    Setting argtypes on ctypes.windll.user32 changes that function for the WHOLE
    process: the first version of _window_under did exactly that to WindowFromPoint
    and GetAncestor and never put them back, so any other caller in the process got
    our signature instead of its own. A separate WinDLL instance has separate
    function objects, so what is declared here stays here.
    """
    global _PRIVATE_USER32
    if _PRIVATE_USER32 is None:
        import ctypes

        lib = ctypes.WinDLL("user32")
        lib.WindowFromPoint.restype = ctypes.c_void_p
        lib.WindowFromPoint.argtypes = [ctypes.c_longlong]
        lib.GetAncestor.restype = ctypes.c_void_p
        lib.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        _PRIVATE_USER32 = lib
    return _PRIVATE_USER32


def _point_off_its_window(pt, handle: str) -> dict | None:
    """A control's point that is not on its own program's window.

    LINE lists every chat, also the ones scrolled out of sight, with their real place on the
    screen: 「測試聯絡人」 lay below the window's bottom edge, where the taskbar's search box
    is, and the click opened Windows Search (live LINE test, 2026-11-09). What decides is
    the window under the point: the program's own (its window, a drop-down list or menu
    hanging outside it) is fine; anything else is refused."""
    if not str(handle or "").isdigit():
        return None                      # not a real window handle: nothing to judge by
    x, y = int(pt[0]), int(pt[1])
    under = _window_under(x, y)
    if under == int(handle) or _same_program(under, handle):
        return None
    try:
        box = (win.window_info(int(handle)) or {}).get("bounds") or {}
    except Exception:  # noqa: BLE001 - unknown: keep the old behaviour
        return None
    if box and not (box.get("left", x) <= x < box.get("right", x + 1)
                    and box.get("top", y) <= y < box.get("bottom", y + 1)):
        return {"success": False, "error_type": "element_out_of_view",
                "error_message": "這個項目現在在視窗外面（清單裡被捲到看不到的地方），所以沒有點。"
                                 "先用這個程式的搜尋框找它，或捲動清單、再讀一次畫面。"}
    if under:
        return {"success": False, "error_type": "click_point_covered",
                "error_message": "那個位置被別的視窗蓋住了，所以沒有點。先把要操作的視窗移到最前面再讀一次畫面。"}
    return None


def _same_program(under: int, handle: str) -> bool:
    if not under:
        return False
    try:
        mine = int((win.window_info(int(handle)) or {}).get("process_id") or 0)
        theirs = int((win.window_info(under) or {}).get("process_id") or 0)
    except Exception:  # noqa: BLE001
        return False
    return bool(mine and mine == theirs)


def _window_under(x: int, y: int) -> int:
    """The top-level window at a screen point."""
    try:
        user32 = _private_user32()
        packed = (int(y) << 32) | (int(x) & 0xFFFFFFFF)
        child = user32.WindowFromPoint(packed)
        if not child:
            return 0
        return int(user32.GetAncestor(child, 2) or child)   # GA_ROOT
    except Exception:  # noqa: BLE001
        return 0


def _focus_window_under(x: int, y: int, foreground: dict) -> bool:
    """Bring the window at this point to the front before a double click.

    Windows spends the first click of a double click activating an inactive window,
    so what lands is one click and the gesture quietly does nothing -- the caret
    moves and no word is selected. A single click does not need this: the activation
    click IS the click.

    It waits for the activation to actually take rather than sleeping a fixed amount.
    A fixed 0.12s made this pass and fail on alternate runs, which is worse than not
    doing it: an action that works most of the time reads as an action that works.
    """
    target = _window_under(x, y)
    if not target:
        return False
    try:
        current = int(foreground.get("window_handle") or 0)
    except (TypeError, ValueError):
        current = 0
    if target == current:
        return False
    if not win.focus(str(target)):
        return False
    for _ in range(12):
        time.sleep(0.04)
        now = win.get_foreground() or {}
        try:
            if int(now.get("window_handle") or 0) == target:
                time.sleep(0.05)   # let the activation click be consumed before ours
                return True
        except (TypeError, ValueError):
            continue
    return False


def _menu_window_count() -> int:
    """How many context menus are on screen.

    A right click's whole point is the menu it opens, and a menu changes neither the
    foreground window nor the control it was opened on -- so without counting these,
    a working right click would report verified=False forever. Windows menus are the
    #32768 class; their titles are empty, so they are counted, not listed.
    """
    try:
        import ctypes

        u = ctypes.windll.user32
        found = {"n": 0}
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(hwnd, _lp):
            buf = ctypes.create_unicode_buffer(64)
            u.GetClassNameW(hwnd, buf, 64)
            if buf.value == "#32768" and u.IsWindowVisible(hwnd):
                found["n"] += 1
            return True

        u.EnumWindows(WNDENUMPROC(_cb), None)
        return found["n"]
    except Exception:  # noqa: BLE001 - a failed probe must not fail the click
        return 0


def _click(payload: dict) -> dict:
    """Click a control from the latest desktop_snapshot by ref.

    This intentionally does not accept arbitrary coordinates. The agent must first
    observe the foreground window, get a ref + revision, then click that concrete
    control. Verification is honest: the mouse event was sent and the foreground
    window is still observable; higher-level success must be checked by the next
    task-specific observation.

    ``button`` and ``clicks`` are the rest of the mouse. A right click opens the
    context menu most Windows software is actually driven from; a double click opens
    the thing under the pointer. Both stay ref-based -- refusing raw coordinates is
    what keeps a click aimed at something that was actually observed.
    """
    button = str(payload.get("button") or "left").lower()
    if button not in {"left", "right"}:
        return {"success": False, "error_type": "unknown_button",
                "error_message": "button must be left or right."}
    try:
        clicks = int(payload.get("clicks") or 1)
    except (TypeError, ValueError):
        clicks = 1
    if clicks not in {1, 2}:
        return {"success": False, "error_type": "unsupported_click_count",
                "error_message": "clicks must be 1 or 2."}
    if button == "right" and clicks == 2:
        return {"success": False, "error_type": "unsupported_click_count",
                "error_message": "Windows has no double right click."}
    target_ref = str(payload.get("target_ref") or "")
    revision = payload.get("revision")
    if not target_ref:
        return {"success": False, "error_type": "missing_target_ref",
                "error_message": "Missing desktop target_ref."}
    try:
        revision = int(revision) if revision is not None else None
    except Exception:  # noqa: BLE001
        revision = None
    rec, status = _REGISTRY.resolve(target_ref, revision)
    if status == "stale_revision":
        return {"success": False, "error_type": "stale_element_ref",
                "error_message": "Desktop snapshot is stale; take a new desktop_snapshot before clicking.",
                "needs_new_snapshot": True}
    if not rec:
        return {"success": False, "error_type": "element_not_found",
                "error_message": "Desktop control not found for target_ref.",
                "needs_new_snapshot": True}
    if rec.get("enabled") is False:
        return {"success": False, "error_type": "disabled_element",
                "error_message": "Desktop control is disabled."}
    if _looks_like_close_control(rec):
        return {"success": False, "error_type": "close_control_forbidden",
                "error_message": "Refusing to click a close control. Xiaoyan must not close tabs or windows unless a dedicated confirmed close action exists."}
    live, refused = _control_now(rec)
    if refused:
        return refused
    if live.get("enabled") is False:
        return {"success": False, "error_type": "disabled_element",
                "error_message": "Desktop control is disabled."}
    rec = {**rec, "bounds": live.get("bounds")}          # where it is now
    pt = _center_of_bounds(rec.get("bounds"))
    if not pt:
        return {"success": False, "error_type": "no_click_point",
                "error_message": "Desktop control has no usable click point."}
    off = _point_off_its_window(pt, getattr(_REGISTRY, "_window_handle", ""))
    if off:
        return off
    before = win.get_foreground() or {}
    before_controls, _ = snap.read_operable_controls(before.get("window_handle") or "",
                                                      max_controls=120)
    before_target = _find_same_control(rec, before_controls)
    before_menus = _menu_window_count() if button == "right" else 0
    if clicks == 2:
        _focus_window_under(pt[0], pt[1], before)
    if button == "right":
        r = input_controller.right_click_screen(pt[0], pt[1])
    elif clicks == 2:
        r = input_controller.double_click_screen(pt[0], pt[1])
    else:
        r = input_controller.click_screen(pt[0], pt[1])
    time.sleep(0.18)
    after = win.get_foreground() or {}
    after_controls, _ = snap.read_operable_controls(after.get("window_handle") or "",
                                                     max_controls=120)
    after_target = _find_same_control(rec, after_controls)
    evidence = ["mouse_event_sent"]
    effect_observed = False
    # Only a right click is judged by the menu it opened. Counting menus after a LEFT
    # click made its verification depend on whatever happened to be open on the real
    # desktop at that moment -- a unit test with every other signal mocked started
    # failing in the suite and passing alone. A stray menu is also simply not evidence
    # that a left click did anything.
    if button == "right" and _menu_window_count() > before_menus:
        evidence.append("context_menu_opened")
        effect_observed = True
    elif before.get("window_handle") != after.get("window_handle") and after.get("window_handle"):
        evidence.append("foreground_changed")
        effect_observed = True
    elif before.get("title") != after.get("title") and after.get("title"):
        evidence.append("window_title_changed")
        effect_observed = True
    elif before_target and not after_target:
        evidence.append("target_disappeared")
        effect_observed = True
    elif before_target and after_target and _control_state(before_target) != _control_state(after_target):
        if not before_target.get("focused") and after_target.get("focused"):
            evidence.append("target_received_focus")
        else:
            evidence.append("target_state_changed")
        effect_observed = True
    verified = bool(r.get("success")) and effect_observed
    return {"success": bool(r.get("success")), "verified": verified,
            "target_ref": target_ref, "screen_point": [pt[0], pt[1]],
            "button": button, "clicks": clicks,
            "window": after, "verification_evidence": evidence,
            "needs_new_snapshot": bool(r.get("success") and not verified)}


def _scroll(payload: dict) -> dict:
    """Scroll inside a window, at a control or at the window's middle.

    Reading anything longer than one screen -- a folder of files, a document, a chat
    history -- needs this, and there was no way to do it at all. The wheel goes to
    whatever is under the pointer rather than to the focused window, so the point
    comes from an observed control or the foreground window's own rectangle, never
    from wherever the user happened to leave the mouse.
    """
    direction = str(payload.get("direction") or "down").lower()
    if direction not in {"up", "down"}:
        return {"success": False, "error_type": "unknown_direction",
                "error_message": "direction must be up or down."}
    try:
        amount = int(payload.get("amount") or 3)
    except (TypeError, ValueError):
        amount = 3
    amount = max(1, min(10, amount))

    target_ref = str(payload.get("target_ref") or "")
    point = None
    if target_ref:
        rec, status = _REGISTRY.resolve(target_ref, payload.get("revision"))
        if status == "stale_revision":
            return {"success": False, "error_type": "stale_element_ref",
                    "error_message": "Desktop snapshot is stale; take a new desktop_snapshot first.",
                    "needs_new_snapshot": True}
        if not rec:
            return {"success": False, "error_type": "element_not_found",
                    "error_message": "Desktop control not found for target_ref.",
                    "needs_new_snapshot": True}
        live, refused = _control_now(rec)
        if refused:
            return refused
        point = _center_of_bounds(live.get("bounds"))

    window = win.get_foreground() or {}
    if point is None:
        point = _center_of_bounds(window.get("bounds"))
    if not point:
        return {"success": False, "error_type": "no_scroll_point",
                "error_message": "No window or control to scroll in."}

    handle = window.get("window_handle") or ""
    before_controls, _ = snap.read_operable_controls(handle, max_controls=120)
    before = scroll_probe.position(handle, before_controls)
    r = input_controller.scroll_screen(point[0], point[1],
                                       amount if direction == "up" else -amount)
    time.sleep(0.22)
    after_controls, _ = snap.read_operable_controls(handle, max_controls=120)
    after = scroll_probe.position(handle, after_controls)

    verdict = scroll_probe.compare(before, after)
    moved = verdict.get("moved")
    evidence = ["wheel_event_sent", "position_read_by_" + str(verdict.get("source"))]
    if moved is True:
        evidence.append("view_moved")
    elif moved is False:
        evidence.append("nothing_moved")
    else:
        # Nothing could read this window's scroll position. That is not the same as
        # 「already at the end」, and reporting it as such would be inventing a finding.
        evidence.append("scroll_position_unreadable")
    return {"success": bool(r.get("success")),
            "verified": bool(r.get("success")) and moved is True,
            "direction": direction, "amount": amount,
            "screen_point": [point[0], point[1]], "window": window,
            "verification_evidence": evidence,
            "at_end": moved is False,
            "position_known": moved is not None}


def _drag(payload: dict) -> dict:
    """Press on one observed control, move, release on another.

    Two refs rather than coordinates, for the same reason a click takes a ref: a drag
    aimed at a raw point is aimed at nothing anybody looked at, and a drag is the one
    mouse action that can move a real thing somewhere else. Both ends must have been
    seen in the same snapshot.
    """
    from_ref = str(payload.get("from_ref") or "")
    to_ref = str(payload.get("to_ref") or "")
    if not from_ref or not to_ref:
        return {"success": False, "error_type": "missing_target_ref",
                "error_message": "A drag needs from_ref and to_ref."}
    if from_ref == to_ref:
        return {"success": False, "error_type": "same_target",
                "error_message": "Dragging a control onto itself does nothing."}
    revision = payload.get("revision")
    points = {}
    for label, ref in (("from", from_ref), ("to", to_ref)):
        rec, status = _REGISTRY.resolve(ref, revision)
        if status == "stale_revision":
            return {"success": False, "error_type": "stale_element_ref",
                    "error_message": "Desktop snapshot is stale; take a new desktop_snapshot first.",
                    "needs_new_snapshot": True}
        if not rec:
            return {"success": False, "error_type": "element_not_found",
                    "error_message": f"Desktop control not found for {label}_ref.",
                    "needs_new_snapshot": True}
        if _looks_like_close_control(rec):
            return {"success": False, "error_type": "close_control_forbidden",
                    "error_message": "Refusing to drag onto or from a close control."}
        live, refused = _control_now(rec)
        if refused:
            return refused
        point = _center_of_bounds(live.get("bounds"))
        if not point:
            return {"success": False, "error_type": "no_click_point",
                    "error_message": f"The {label} control has no usable point."}
        points[label] = point

    # Dropped onto whatever window is on top at that point - a browser's page takes a
    # dropped file as an upload. It must be the program the snapshot was taken of (P0f F4).
    own = str(getattr(_REGISTRY, "_window_handle", "") or "")
    under = _window_under(*points["to"])
    if not under or not own or (str(under) != own and not _same_program(under, own)) \
            or browser_guard.is_browser_or_unknown(under):
        return browser_guard.refusal("drop_on_another_window")

    before = win.get_foreground() or {}
    handle = before.get("window_handle") or ""
    before_controls, _ = snap.read_operable_controls(handle, max_controls=120)
    r = input_controller.drag_screen(points["from"][0], points["from"][1],
                                     points["to"][0], points["to"][1])
    time.sleep(0.3)
    after = win.get_foreground() or {}
    after_controls, _ = snap.read_operable_controls(
        after.get("window_handle") or "", max_controls=120)

    def _shape(controls):
        return [(str(c.get("name") or ""), str(c.get("value") or ""))
                for c in (controls or [])]

    evidence = ["drag_performed"]
    changed = _shape(before_controls) != _shape(after_controls)
    if changed:
        evidence.append("window_content_changed")
    elif before.get("title") != after.get("title"):
        evidence.append("window_title_changed")
        changed = True
    else:
        evidence.append("nothing_observably_changed")
    return {"success": bool(r.get("success")),
            "verified": bool(r.get("success")) and changed,
            "from_ref": from_ref, "to_ref": to_ref,
            "from_point": list(points["from"]), "to_point": list(points["to"]),
            "window": after, "verification_evidence": evidence,
            "needs_new_snapshot": bool(r.get("success") and not changed)}


def _wait_for(payload: dict) -> dict:
    """Wait until something appears on the desktop, or say honestly that it did not.

    Software takes time to answer. The browser side has had browser_wait since the
    beginning; the desktop had nothing, so the agent clicked, snapshotted the same
    instant, saw the old screen and concluded the click had failed -- then usually
    clicked again. A save dialog that takes 400ms to appear was, from the outside,
    indistinguishable from a save that never happened.

    Polls rather than sleeping a flat amount: waiting the full timeout when the thing
    arrived in 200ms is its own kind of broken.
    """
    title = str(payload.get("window_title") or "").strip()
    control = str(payload.get("control_text") or "").strip()
    if not title and not control:
        return {"success": False, "error_type": "nothing_to_wait_for",
                "error_message": "Give window_title or control_text to wait for."}
    until_gone = bool(payload.get("gone"))
    try:
        timeout = float(payload.get("timeout_seconds") or 8)
    except (TypeError, ValueError):
        timeout = 8.0
    timeout = max(0.5, min(30.0, timeout))

    def _window_by_title() -> Optional[dict]:
        needle = title.casefold()
        for window in win.list_windows(max_windows=60):
            if needle in str(window.get("title") or "").casefold():
                return window
        return None

    def _present() -> Optional[dict]:
        named_window = _window_by_title() if title else None
        if title and not control:
            return {"kind": "window", "window": named_window} if named_window else None
        if control:
            # Given both, the control is looked for inside THAT window. Searching only
            # the foreground window made this useless for the case it exists for:
            # waiting on an app that is busy doing the thing, and therefore very often
            # not the window in front.
            target = named_window if title else (win.get_foreground() or {})
            if title and not target:
                return None
            controls, _ = snap.read_operable_controls(
                target.get("window_handle") or "", max_controls=120)
            needle = control.casefold()
            for item in controls or []:
                blob = " ".join(str(item.get(k) or "") for k in ("name", "value", "text"))
                if needle in blob.casefold():
                    return {"kind": "control", "control": item, "window": target}
        return None

    def _probe() -> Optional[dict]:
        # Each look is serialised with every other desktop action, but the waiting in
        # between is not. Holding the worker lock for the whole timeout blocked every
        # other desktop command -- including, in the first version of this, the very
        # action the wait was waiting for. A wait that stops the thing it waits for is
        # not a wait, it is a deadlock with a timeout on it.
        with _LOCK:
            return _present()

    deadline = time.time() + timeout
    found = _probe()
    while time.time() < deadline:
        satisfied = (found is None) if until_gone else (found is not None)
        if satisfied:
            break
        time.sleep(0.15)
        found = _probe()

    waited = round(timeout - max(0.0, deadline - time.time()), 2)
    satisfied = (found is None) if until_gone else (found is not None)
    what = f"{title} 裡的「{control}」" if (title and control) else (title or control)
    if not satisfied:
        return {"success": True, "verified": False, "found": not until_gone and False,
                "timed_out": True, "waited_seconds": waited, "looked_for": what,
                "verification_evidence": ["waited_and_it_did_not_" +
                                          ("go_away" if until_gone else "appear")]}
    return {"success": True, "verified": True, "found": True, "timed_out": False,
            "waited_seconds": waited, "looked_for": what,
            "match": found or {},
            "verification_evidence": ["it_" + ("went_away" if until_gone else "appeared")]}


def _screenshot(_payload: dict) -> dict:
    if sys.platform != "win32":
        return {"success": False, "error_type": "screenshot_unsupported",
                "error_message": "此平台不支援截圖"}
    paths.ensure_dirs()
    import datetime

    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out = paths.SCREENSHOTS_PATH / f"desktop_{stamp}.png"
    # Optional region capture: when {region:{left,top,width,height}} is given, capture
    # ONLY that rectangle (e.g. a single browser window) instead of the whole primary
    # screen — so vision's field of view can be scoped to the target window.
    region = (_payload or {}).get("region") or {}
    if region and all(k in region for k in ("left", "top", "width", "height")) \
            and int(region["width"]) > 0 and int(region["height"]) > 0:
        L, T, W, H = (int(region["left"]), int(region["top"]),
                      int(region["width"]), int(region["height"]))
        geom = (f"$o=New-Object System.Drawing.Point({L},{T});"
                f"$sz=New-Object System.Drawing.Size({W},{H});"
                "$bmp=New-Object System.Drawing.Bitmap $sz.Width,$sz.Height;"
                "$g=[System.Drawing.Graphics]::FromImage($bmp);"
                "$g.CopyFromScreen($o,[System.Drawing.Point]::Empty,$sz);")
    else:
        geom = ("$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds;"
                "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
                "$g=[System.Drawing.Graphics]::FromImage($bmp);"
                "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);")
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
        + geom
        + f"$bmp.Save('{out}',[System.Drawing.Imaging.ImageFormat]::Png);"
        "$g.Dispose();$bmp.Dispose()"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       check=True, capture_output=True, timeout=30)
    except Exception as e:  # noqa: BLE001
        return {"success": False, "error_type": "screenshot_failed", "error_message": str(e)}
    if not out.exists():
        return {"success": False, "error_type": "screenshot_failed",
                "error_message": "截圖檔未產生"}
    fg = win.get_foreground() or {}
    # NOT artifact_id: this is a filename, and the artifact store had never
    # seen it. Reporting it as an id made both the loop and the fast route
    # believe registration had happened, so they skipped it and the envelope
    # then dropped an id nothing could resolve — a screenshot the user was
    # told had been taken, with no way to look at it.
    return {"success": True, "filename": out.name, "local_path": str(out),
            "bytes": out.stat().st_size, "mime_type": "image/png",
            "active_window": fg.get("title"),
            "capture_time": datetime.datetime.now(datetime.timezone.utc).isoformat()}


# Windows that are never closed this way: a whole browser window holds the owner's tabs
# (a tab is closed with browser_close_tab), and 小言's own windows are its own.
_BROWSER_PROCESSES = ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "iexplore")


def _close_window(payload: dict) -> dict:
    """Close a program's window the way its own ✕ does (WM_CLOSE): the program may still
    ask about unsaved work, and nothing is forced. Checked by the window being gone.

    「把記事本關掉」 had no tool: the model pressed a closing key, safety refused it, and the
    reply said 「關掉了」 with Notepad still open (Jarvis benchmark, 2026-11-15)."""
    import ctypes
    import re
    import time as _time

    wins = win.list_windows(max_windows=200)
    handle = str(payload.get("window_handle") or "")
    if handle:
        matches = [w for w in wins if str(w["window_handle"]) == handle]
    else:
        title = str(payload.get("title") or "").lower().strip()
        proc = str(payload.get("process_name") or "").lower().strip().removesuffix(".exe")
        matches = [w for w in wins
                   if (title and title in str(w.get("title") or "").lower())
                   or (proc and proc in str(w.get("process_name") or "").lower())]
    if not matches:
        return {"success": False, "error_type": "window_not_found", "error_message": "找不到要關的那個視窗，可能已經關了。"}
    if len(matches) > 1 and not payload.get("all"):
        names = "、".join(f"「{w.get('title')}」" for w in matches[:5])
        return {"success": False, "error_type": "ambiguous_window",
                "error_message": f"有 {len(matches)} 個符合的視窗：{names}。要關哪一個？（或說全部關掉）",
                "windows": [{"window_handle": w["window_handle"], "title": w.get("title")} for w in matches]}
    closed, still, asked = [], [], []
    for w in matches:
        proc = str(w.get("process_name") or "").lower()
        if any(b in proc for b in _BROWSER_PROCESSES):
            return {"success": False, "error_type": "browser_window",
                    "error_message": "這是整個瀏覽器視窗，裡面有你所有的分頁；要關的話請說要關哪個分頁（用 browser_close_tab）。"}
        if proc.startswith("python") or re.search(r"小言", str(w.get("title") or "")):
            return {"success": False, "error_type": "own_window", "error_message": "那是小言自己的視窗，不能這樣關。"}
        if str(w.get("title") or "").strip() in ("", "Program Manager"):
            return {"success": False, "error_type": "not_a_program_window",
                    "error_message": "那是 Windows 桌面本身，不是一個程式視窗。"}
    before_pids = {w["window_handle"]: w.get("process_id") for w in matches}
    from app.runtime import input_gate

    for w in matches:
        input_gate.dispatch("window_close", str(w["window_handle"]),                       # WM_CLOSE
                            lambda w=w: ctypes.windll.user32.PostMessageW(int(str(w["window_handle"]), 0), 0x0010, 0, 0))
    deadline = _time.monotonic() + 3.0
    while _time.monotonic() < deadline:
        _time.sleep(0.25)
        now = {str(x["window_handle"]): x for x in win.list_windows(max_windows=200)}
        if not any(str(w["window_handle"]) in now for w in matches):
            break
    now = {str(x["window_handle"]): x for x in win.list_windows(max_windows=200)}
    for w in matches:
        if str(w["window_handle"]) in now:
            still.append(w.get("title"))
            pid = before_pids.get(w["window_handle"])
            # A new window of the same program (「要儲存變更嗎？」) is the program asking.
            if pid and any(x.get("process_id") == pid and str(x["window_handle"]) not in before_pids
                           for x in now.values()):
                asked.append(w.get("title"))
        else:
            closed.append(w.get("title"))
    return {"success": bool(closed) or bool(asked), "verified": not still, "closed": closed,
            "still_open": still, "asks_to_save": asked,
            "verification_evidence": ["window_gone"] if closed and not still else []}


# ---- looking at a window's own pixels, and clicking what was seen (desktop_look) --------------
# One look = the pixels of ONE window (PrintWindow: the window draws itself into our bitmap, so
# another window lying over it - the owner's - is never in the picture), taken of the window
# 小言 is working in (or one named by handle), never the whole screen. The tool sends the picture
# to the vision model and hands back the targets it named; a visual click is allowed only on a
# target of the LATEST look, on that same window, not moved since, with the point on that window.
# A click uses the look up: the next visual click needs a new look (the screen has changed).
_LOOK: dict = {"revision": 0, "handle": "", "rect": None, "pid": 0, "targets": {}, "at": 0.0,
               "image_size": None}
LOOK_MAX_WIDTH = 1280
LOOK_KEEP_S = 180


def _look_target_handle(payload: dict) -> str:
    handle = str(payload.get("window_handle") or "").strip()
    if handle:
        return handle
    return str((working_window() or {}).get("handle") or "")


def _window_rect(handle: str):
    from app.visual_bench import capture

    return list(capture.window_rect(int(handle)))


def _picture_of(handle: str):
    from app.visual_bench import capture

    capture.make_dpi_aware()
    return capture.grab(int(handle))


def _look_window(payload: dict) -> dict:
    import ctypes
    import io

    handle = _look_target_handle(payload)
    if not handle.isdigit() or not int(handle):
        return {"success": False, "error_type": "no_window_to_look_at",
                "error_message": "沒有正在操作的視窗可以看；先開啟或切換到要看的程式視窗。"}
    info = win.window_info(int(handle)) or {}
    if not info.get("process_id"):
        return {"success": False, "error_type": "window_not_found",
                "error_message": "要看的視窗已經不在了。"}
    if ctypes.windll.user32.IsIconic(int(handle)):
        return {"success": False, "error_type": "window_minimized",
                "error_message": "要看的視窗是縮小的，先把它叫回來再看。"}
    try:
        picture = _picture_of(handle)
        rect = _window_rect(handle)
    except Exception as exc:  # noqa: BLE001 - nothing seen is reported, never guessed
        return {"success": False, "error_type": "window_capture_failed",
                "error_message": f"沒辦法取得這個視窗的畫面：{type(exc).__name__}"}
    if picture.width > LOOK_MAX_WIDTH:
        picture = picture.resize((LOOK_MAX_WIDTH, max(1, round(picture.height * LOOK_MAX_WIDTH / picture.width))))
    buf = io.BytesIO()
    picture.convert("RGB").save(buf, "PNG", optimize=True)
    _LOOK.update(revision=_LOOK["revision"] + 1, handle=handle, rect=rect,
                 pid=int(info.get("process_id") or 0), targets={}, at=time.time(),
                 image_size=[picture.width, picture.height], context="")
    return {"success": True, "verified": True, "window": info, "look_revision": _LOOK["revision"],
            "rect": rect, "image_size": [picture.width, picture.height], "png": buf.getvalue(),
            "picture_dhash": picture_dhash(picture)}


def _remember_look(payload: dict) -> dict:
    """The targets the vision model named on the latest look, as screen points on that window."""
    try:
        revision = int(payload.get("look_revision"))
    except (TypeError, ValueError):
        revision = -1
    if revision != _LOOK["revision"] or not _LOOK["handle"]:
        return {"success": False, "error_type": "stale_look", "error_message": "這次看到的畫面已經不是最新的。"}
    left, top, right, bottom = _LOOK["rect"]
    kept = {}
    for t in payload.get("targets") or []:
        try:
            x, y = int(t["point"][0]), int(t["point"][1])
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if left <= x < right and top <= y < bottom and t.get("id"):
            kept[str(t["id"])] = {"label": str(t.get("label") or "")[:120], "role": str(t.get("role") or ""),
                                  "point": [x, y]}
    _LOOK["targets"] = kept
    # What the screen said (title, lines, dialogs): read by safety before an answer is pressed
    # on it - a 「是」 on 「…已經存在，要取代嗎？」 overwrites a file.
    _LOOK["context"] = str(payload.get("context") or "")[:4000]
    return {"success": True, "verified": True, "kept": len(kept)}


def look_context(*, of_window: str = "") -> str:
    """The words of the latest look, while it is recent - and, with `of_window`, only when that
    look was of that window. "" otherwise."""
    if not _LOOK.get("handle") or time.time() - float(_LOOK.get("at") or 0.0) > LOOK_KEEP_S:
        return ""
    if of_window and str(of_window) != str(_LOOK["handle"]):
        return ""
    return str(_LOOK.get("context") or "")


def look_handle() -> str:
    return str(_LOOK.get("handle") or "")


def picture_dhash(picture) -> str:
    """A coarse fingerprint of a picture (difference hash, 64 bits): two looks whose words read
    the same but whose pictures differ a lot are different screens."""
    small = picture.convert("L").resize((9, 8))
    px = list(small.getdata())
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (1 if px[row * 9 + col] > px[row * 9 + col + 1] else 0)
    return f"{bits:016x}"


def look_target_label(target_id: str) -> str:
    """The label the vision model gave a target of the latest look ("" when unknown)."""
    return str((_LOOK["targets"].get(str(target_id or "")) or {}).get("label") or "")


def _front_is(handle: str) -> bool:
    import ctypes

    u = ctypes.windll.user32
    fg = u.GetForegroundWindow()
    return bool(fg) and int(u.GetAncestor(fg, 2) or fg) == int(handle)


def _click_visual(payload: dict) -> dict:
    import hashlib

    button = str(payload.get("button") or "left").lower()
    try:
        clicks = int(payload.get("clicks") or 1)
    except (TypeError, ValueError):
        clicks = 1
    if button not in {"left", "right"} or clicks not in {1, 2} or (button == "right" and clicks == 2):
        return {"success": False, "error_type": "unsupported_click",
                "error_message": "button 只能是 left 或 right；clicks 只能是 1 或 2（右鍵沒有雙擊）。"}
    try:
        revision = int(payload.get("look_revision"))
    except (TypeError, ValueError):
        revision = -1
    stale = {"success": False, "error_type": "stale_look", "needs_new_look": True,
             "error_message": "畫面已經變了或這次看到的不是最新的；先用 desktop_look 再看一次，再點。"}
    if not _LOOK["handle"] or revision != _LOOK["revision"] or time.time() - _LOOK["at"] > LOOK_KEEP_S:
        return stale
    target = _LOOK["targets"].get(str(payload.get("target_id") or ""))
    if not target:
        return {**stale, "error_type": "visual_target_not_found",
                "error_message": "最新一次看到的畫面裡沒有這個目標；先用 desktop_look 再看一次。"}
    handle = _LOOK["handle"]
    info = win.window_info(int(handle)) or {}
    if int(info.get("process_id") or 0) != _LOOK["pid"]:
        return {**stale, "error_type": "window_changed_since_the_look"}
    try:
        if _window_rect(handle) != _LOOK["rect"]:
            return {**stale, "error_type": "window_moved_since_the_look"}
    except Exception:  # noqa: BLE001
        return {**stale, "error_type": "window_changed_since_the_look"}
    if _looks_like_close_control({"label": target["label"], "control_type": target["role"]}):
        return {"success": False, "error_type": "close_control_forbidden",
                "error_message": "不會點看起來是「關閉」的按鈕。"}
    if not _front_is(handle):
        win.focus(handle)
        time.sleep(0.15)
        if not _front_is(handle):
            return {"success": False, "error_type": "window_not_in_front",
                    "error_message": "沒辦法把要操作的視窗放到最前面，所以沒有點。"}
    x, y = target["point"]
    off = _point_off_its_window((x, y), handle)
    if off:
        return off
    before_front = win.get_foreground() or {}
    try:
        before = hashlib.sha256(_picture_of(handle).tobytes()).hexdigest()
    except Exception:  # noqa: BLE001
        before = ""
    if button == "right":
        r = input_controller.right_click_screen(x, y)
    elif clicks == 2:
        r = input_controller.double_click_screen(x, y)
    else:
        r = input_controller.click_screen(x, y, expect_window=int(handle))
    _LOOK["targets"] = {}                         # the screen changes: look again before the next
    time.sleep(0.3)
    after_front = win.get_foreground() or {}
    evidence = ["mouse_event_sent"] if r.get("success") else []
    if after_front.get("window_handle") and after_front.get("window_handle") != before_front.get("window_handle"):
        evidence.append("foreground_changed")
    try:
        if before and hashlib.sha256(_picture_of(handle).tobytes()).hexdigest() != before:
            evidence.append("window_pixels_changed")
    except Exception:  # noqa: BLE001 - the window may have closed
        pass
    verified = bool(r.get("success")) and len(evidence) > 1
    out = {"success": bool(r.get("success")), "verified": verified, "target_id": payload.get("target_id"),
           "label": target["label"], "screen_point": [x, y], "button": button, "clicks": clicks,
           "window": after_front, "verification_evidence": evidence, "needs_new_look": True}
    if not r.get("success"):
        out.update(error_type=str(r.get("reason") or "click_not_sent"),
                   error_message="點擊沒有送出（那個位置不是這個視窗）。")
    return out


_COMMANDS = {
    "close_window": _close_window,
    "get_active_window": _get_active_window,
    "list_windows": _list_windows,
    "open_app": _open_app,
    "open_path": _open_path,
    "list_apps": _list_apps,
    "focus_window": _focus_window,
    "bring_to_front": _bring_to_front,
    "restore_foreground": _restore_foreground,
    "snapshot": _snapshot,
    "type_text": _type_text,
    "set_text": _set_text,
    "press_key": _press_key,
    "click": _click,
    "scroll": _scroll,
    "wait_for": _wait_for,
    "drag": _drag,
    "screenshot": _screenshot,
    "look_window": _look_window,
    "remember_look": _remember_look,
    "click_visual": _click_visual,
}


# Commands that spend most of their time waiting rather than acting. They take the
# lock for each individual look instead, so a long wait cannot block the rest of the
# desktop -- see _wait_for.
_SELF_LOCKING = {"wait_for"}


# The window 小言 is working in: the program it opened, switched to or read last. Keys
# and typed text go to the window in FRONT, so when the switch to LINE did not take,
# Enter was pressed into whatever else was in front (live LINE test, 2026-11-09). Typing
# and keys now go only to this window (or a dialog of the same program); it is brought
# forward first, and when it cannot be, nothing is sent.
_WORKING: dict = {"handle": "", "process_id": 0, "process_name": "", "title": "", "at": 0.0}
WORKING_KEEP_S = 15 * 60
_SETS_WORKING = {"open_app", "focus_window", "bring_to_front", "snapshot", "look_window"}
_NEEDS_WORKING = {"type_text", "press_key"}


# Our own key or click can bring a new window forward (Win+R's Run box, a Save dialog of
# another program, a folder opened): the work goes on THERE, so the working window follows
# it. A window that came forward without an action of ours (the owner's, a notification)
# is never followed - that is what the rule is for.
_MAY_BRING_A_WINDOW = {"press_key", "click", "open_path", "click_visual"}


def _follow_what_we_opened() -> None:
    """Our key / click changed the window in front (its own evidence says so): one look."""
    try:
        fg = win.get_foreground() or {}
    except Exception:  # noqa: BLE001
        return
    if fg.get("window_handle") and not is_xiaoyan_window(fg)             and str(fg.get("class_name") or "") not in _SHELL_CLASSES:
        _note_working(fg)


def _note_working(window: dict | None) -> None:
    w = window or {}
    handle = str(w.get("window_handle") or "")
    if not handle.isdigit() or is_xiaoyan_window(w):
        return
    info = {}
    try:
        info = win.window_info(int(handle)) or {}
    except Exception:  # noqa: BLE001
        info = {}
    _WORKING.update({"handle": handle, "process_id": int(info.get("process_id") or w.get("process_id") or 0),
                     "process_name": str(info.get("process_name") or w.get("process_name") or ""),
                     "title": str(w.get("title") or info.get("title") or ""), "at": time.monotonic()})


def forget_working_window() -> None:
    _WORKING.update({"handle": "", "process_id": 0, "process_name": "", "title": "", "at": 0.0})


def working_window() -> dict:
    """The window keys and text go to, while it is fresh (empty when none is known)."""
    if not _WORKING["handle"] or time.monotonic() - _WORKING["at"] > WORKING_KEEP_S:
        return {}
    return dict(_WORKING)


def _in_front_of(working: dict, fg: dict) -> bool:
    if str(fg.get("window_handle") or "") == working["handle"]:
        return True
    pid = int(fg.get("process_id") or 0)
    return bool(pid and pid == working.get("process_id"))      # its own dialog


def _working_window_in_front() -> dict | None:
    """None when keys may go; otherwise the refusal that says why nothing was sent."""
    working = working_window()
    if not working:
        return None
    try:
        if not win.exists(working["handle"]):
            forget_working_window()
            return None
    except Exception:  # noqa: BLE001 - unknown: keep the old behaviour
        return None
    fg = win.get_foreground() or {}
    if _in_front_of(working, fg):
        return None
    _focus_until_foreground(working["handle"])
    fg = win.get_foreground() or {}
    if _in_front_of(working, fg):
        return None
    name = working.get("title") or working.get("process_name") or "要操作的視窗"
    return {"success": False, "error_type": "focus_outside_target",
            "error_message": (f"「{name}」沒辦法移到最前面（前面是「{fg.get('title') or '別的視窗'}」），"
                              "這次的文字或按鍵沒有送出，免得打進別的視窗。")}


# Mouse and keyboard commands that land in a window.
_INPUT_INTO_A_WINDOW = frozenset({"type_text", "set_text", "press_key", "click", "drag"})
_BROWSER_PROCESSES = ("chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "vivaldi.exe", "opera.exe")
_DIALOG_CLASS = "#32770"
# Keys the system takes whichever window is in front: they are not input into a page.
_GLOBAL_KEYS = frozenset({"volumemute", "volumedown", "volumeup", "volume_mute", "volume_down", "volume_up",
                          "medianext", "mediaprev", "mediastop", "mediaplaypause", "printscreen"})


# Commands that bring a window forward (P0f F1).
_FRONTING = frozenset({"focus_window", "bring_to_front", "restore_foreground"})
# Commands that only read: the front window is not compared before and after them.
_READS_ONLY = frozenset({"get_active_window", "list_windows", "list_apps", "snapshot", "screenshot", "wait_for",
                         "look_window", "remember_look"})


def _fronting_target(command: str, payload: dict) -> str:
    """The window a fronting command would bring forward, read NOW - as its handler would
    find it, without acting."""
    if command == "restore_foreground":
        return str(payload.get("window_handle") or _ORIGIN.get("window_handle") or "")
    if payload.get("window_handle"):
        return str(payload.get("window_handle"))
    try:
        match = win.find_window(title=payload.get("title"), process_name=payload.get("process_name"))
    except Exception:  # noqa: BLE001
        match = None
    return str((match or {}).get("window_handle") or "")


def _guard_refusal(command: str, payload: dict) -> dict | None:
    """What the desktop tools may not do because it would get around the browser's checks
    (criteria P0f F1-F3). None when the command may go on; it is judged at the moment of
    execution, on the windows as they are then."""
    if command in ("look_window", "click_visual"):
        # A browser's window is looked at and clicked through the browser tools (they check
        # which window, which account and what was agreed); a window whose program cannot be
        # read is neither looked at nor clicked.
        handle = _LOOK["handle"] if command == "click_visual" else _look_target_handle(payload)
        if handle:
            whose = browser_guard.program_of(handle)
            if whose == browser_guard.BROWSER:
                return browser_guard.refusal("browser_through_browser_tools")
            if whose == browser_guard.UNKNOWN:
                return browser_guard.refusal("window_owner_unknown")
        return None
    if command == "press_key":
        combo = keyboard.parse_combo(str(payload.get("key") or ""))
        if browser_guard.switches_or_launches(combo):
            return browser_guard.refusal("switch_or_launch_key")
    if command in _FRONTING:
        if browser_guard.names_a_browser(payload.get("process_name")):
            return browser_guard.refusal("browser_through_browser_tools")
        target = _fronting_target(command, payload)
        if target:
            whose = browser_guard.program_of(target)
            if whose == browser_guard.BROWSER:
                return browser_guard.refusal("browser_through_browser_tools")
            if whose == browser_guard.UNKNOWN:
                return browser_guard.refusal("window_owner_unknown")
        return None
    if command == "open_app":
        name = str(payload.get("app_name") or "")
        if browser_guard.names_a_browser(name, _resolve_app(name) or ""):
            return browser_guard.refusal("browser_through_browser_tools")
        return None
    return _browser_page_refusal(command, payload)


def _browser_page_refusal(command: str, payload: dict) -> dict | None:
    """Desktop mouse and keyboard input is never sent into a browser's window (P0b S1, P0f F2).

    A page is operated through the browser tools, where the window's identity, the account
    on the page and the owner's authorization are checked; the desktop tools knew none of
    that, so a 發佈 pressed by desktop_click - or Enter typed by desktop_press_key - went
    out unchecked. Volume and media keys are not input into a window; a Win combination
    that does not switch windows or open a launcher is not either. A window whose program
    cannot be read gets nothing."""
    if command not in _INPUT_INTO_A_WINDOW:
        return None
    if command == "press_key":
        combo = keyboard.parse_combo(str(payload.get("key") or ""))
        if combo is None or combo.key in _GLOBAL_KEYS or "win" in combo.modifiers or combo.key == "win":
            return None
    targets = []
    if payload.get("window_handle"):
        targets.append(payload.get("window_handle"))
    if command in ("click", "drag"):
        # A click lands on a control of the window the snapshot was taken of.
        targets.append(getattr(_REGISTRY, "_window_handle", ""))
    else:
        # Keys and typed text go to the working window - and to whatever is in front.
        working = working_window()
        if working:
            targets.append(working.get("handle"))
        try:
            targets.append((win.get_foreground() or {}).get("window_handle"))
        except Exception:  # noqa: BLE001
            pass
    whose = [browser_guard.program_of(h) for h in targets if h]
    if browser_guard.BROWSER not in whose:
        if browser_guard.UNKNOWN in whose:
            return browser_guard.refusal("window_owner_unknown")
        return None
    return {"success": False, "executed": False, "verified": False, "error_type": "use_browser_tools",
            "do_not_switch_tools": True,
            "error_message": "瀏覽器視窗裡的操作要用瀏覽器工具（browser_click、browser_type、browser_press_key、"
                             "browser_commit_action），桌面工具不會對瀏覽器的頁面送出點擊或按鍵："
                             "只有那裡會核對是哪個視窗、哪個帳號，以及你同意了什麼。"}


def _front_now() -> dict:
    try:
        return win.get_foreground() or {}
    except Exception:  # noqa: BLE001
        return {}


def execute(command: str, payload: Optional[dict] = None) -> dict:
    handler = _COMMANDS.get(command)
    if handler is None:
        return {"success": False, "error_type": "unknown_command",
                "error_message": f"未知的桌面指令：{command}"}
    refused = _guard_refusal(command, payload or {})
    if refused is not None:
        logger.warning("desktop command %s refused: %s", command, refused.get("error_type"))
        return refused
    if command in _SELF_LOCKING:
        try:
            return handler(payload or {})
        except Exception as exc:  # noqa: BLE001 — the worker must never crash the loop
            return {"success": False, "error_type": "desktop_error",
                    "error_message": f"{type(exc).__name__}: {exc}"}
    with _LOCK:
        try:
            if command in _NEEDS_WORKING:
                refused = _working_window_in_front()
                if refused:
                    return refused
            front_before = None if command in _READS_ONLY else _front_now()
            result = handler(payload or {})
            if command not in _READS_ONLY:
                # Whatever path did it - a taskbar button clicked, a page opened in the
                # default browser - a browser window this command brought forward is not
                # one a new task may take as 「the window in front」 (P0f F5).
                browser_guard.note_brought_forward(front_before, _front_now(), command)
            if command in _SETS_WORKING and result.get("success")                     and (command == "open_app" or result.get("verified", True)):
                _note_working(result.get("window"))
            elif command in _MAY_BRING_A_WINDOW and result.get("success") and (
                    command == "open_path"
                    or {"foreground_window_changed", "foreground_changed"}
                    & set(result.get("verification_evidence") or [])):
                _follow_what_we_opened()
            return result
        except Exception as e:  # noqa: BLE001 — desktop worker must never crash the loop
            logger.error("desktop command %s failed: %s: %s", command, type(e).__name__, e)
            return {"success": False, "error_type": "desktop_error",
                    "error_message": f"{type(e).__name__}: {e}"}
