"""desktop_save_as: save what an app has open to a NEW file, the way a person does.

「打開記事本，輸入…，存到桌面」 took 104 seconds and 17 steps: Ctrl+S, a wait for a
window that was not what it looked for, Ctrl+Shift+S, a snapshot of the dialog,
set_text into the wrong box, a click, an overwrite prompt - and then file_write,
which wrote the file without the app at all. Saving through the app's own Save As
dialog is one step now, using the dialog helper already proven for uploads.

It never overwrites. Ctrl+S on a document that already has a name writes straight
back to that file, so it is used only when the window is an untitled one; Save As
(Ctrl+Shift+S, then F12) is tried first. A path that already exists is refused.
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

from app.desktop import service
from app.desktop.drivers import windows_uia
from app.files import workspace_policy
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_DIALOG_CLASS = "#32770"
_UNTITLED = ("未命名", "無標題", "untitled")


def _available() -> bool:
    return service.capability_ok()


def _window(handle: str) -> dict | None:
    return next((w for w in windows_uia.list_windows() if w.get("window_handle") == str(handle)), None)


def _new_dialog(pid: int | None, before: set[str], wait_s: float) -> dict | None:
    deadline = time.time() + wait_s
    while time.time() < deadline:
        for w in windows_uia.list_windows():
            if (w.get("class_name") == _DIALOG_CLASS and w.get("window_handle") not in before
                    and (pid is None or w.get("process_id") == pid)):
                return w
        time.sleep(0.2)
    return None


# A Save As whose name did not take (visual live test dd9b748b, 2026-12-03): what happened is
# kept for a while, so the same save into the same document is not done again.
_FAILED: dict = {}
FAILED_KEEP_S = 600
_IDYES, _IDNO, _IDCANCEL = 6, 7, 2
_BM_CLICK = 0x00F5
_NO_LABEL = re.compile(r"^\s*&?\s*(?:否|no\b)", re.I)
_CANCEL_LABEL = re.compile(r"^\s*&?\s*(?:取消|cancel\b)", re.I)
_EXISTS_RE = re.compile(r"([^\s「」\"']+\.[0-9A-Za-z]{1,8})\s*(?:已經存在|已存在|already exists)", re.I)
_MAX_FINGERPRINTS = 2000


def _fingerprints(folder: Path) -> dict[str, tuple[int, int]]:
    """Each file in the folder: (size, modified time). The save must change only its own file."""
    out: dict[str, tuple[int, int]] = {}
    try:
        with os.scandir(folder) as it:
            for entry in it:
                if len(out) >= _MAX_FINGERPRINTS:
                    break
                if entry.is_file():
                    st = entry.stat()
                    out[entry.name] = (int(st.st_size), int(st.st_mtime_ns))
    except OSError:
        pass
    return out


def _changed(before: dict, after: dict, *, except_name: str) -> list[str]:
    """Files that were there before and are not the same now (the new file itself aside)."""
    return sorted(n for n, fp in before.items() if n != except_name and after.get(n) != fp)


def _new_dialogs(pid, known: set) -> list[dict]:
    """Dialogs of this program that appeared after the ones known (a question it asks)."""
    return [w for w in windows_uia.list_windows()
            if w.get("class_name") == _DIALOG_CLASS and w.get("window_handle") not in known
            and (pid is None or w.get("process_id") == pid)]


def _user32():
    import ctypes
    from ctypes import wintypes

    u = ctypes.WinDLL("user32")            # private: the shared argtypes stay untouched
    u.GetDlgItem.argtypes = [wintypes.HWND, ctypes.c_int]
    u.GetDlgItem.restype = wintypes.HWND
    u.IsWindow.argtypes = [wintypes.HWND]
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.EnumChildWindows.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.LPARAM]
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    return u


def _text_of(u, hwnd) -> str:
    import ctypes

    buf = ctypes.create_unicode_buffer(512)
    u.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def _texts(handle: str) -> list[str]:
    """The words a dialog shows: its title and its children's texts."""
    import ctypes
    from ctypes import wintypes

    u = _user32()
    out = [_text_of(u, int(handle))]
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _):
        text = _text_of(u, hwnd)
        if text.strip():
            out.append(text.strip())
        return True

    u.EnumChildWindows(int(handle), proc(visit), 0)
    return [t for t in out if t]


def _is_open(handle: str) -> bool:
    u = _user32()
    return bool(u.IsWindow(int(handle)) and u.IsWindowVisible(int(handle)))


def _wait_closed(handle: str, seconds: float = 3.0) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if not _is_open(handle):
            return True
        time.sleep(0.1)
    return not _is_open(handle)


def _labelled_buttons(handle: str, label_re) -> list:
    """The dialog's descendant buttons whose own label matches. A task dialog (Windows' modern
    「確認另存新檔」: DirectUIHWND > CtrlNotifySink > Button) gives every button the id 0 - measured
    by the Save As diagnostic bdc3ee12 - so a button is found by what it says, never by number."""
    import ctypes
    from ctypes import wintypes

    u = _user32()
    found: list = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _):
        buf = ctypes.create_unicode_buffer(32)
        u.GetClassNameW(hwnd, buf, 32)
        if buf.value == "Button" and u.IsWindowVisible(hwnd) and label_re.search(_text_of(u, hwnd) or ""):
            found.append(hwnd)
        return True

    u.EnumChildWindows(int(handle), proc(visit), 0)
    return found


def _press(handle: str, button_id: int, label_re) -> bool:
    """Press a dialog's own button - only when its own label is the one expected (a No is
    never pressed by number alone, and Yes never at all): the button with that id, else the ONE
    visible button among its descendants with that label (several, or none: nothing pressed)."""
    from app.runtime import input_gate

    u = _user32()
    button = u.GetDlgItem(int(handle), button_id)
    if not button or not label_re.search(_text_of(u, button) or ""):
        matches = _labelled_buttons(handle, label_re)
        if len(matches) != 1:
            return False
        button = matches[0]
    input_gate.dispatch("dialog_ok", "BM_CLICK " + str(button_id),
                        lambda: u.PostMessageW(button, _BM_CLICK, 0, 0))
    return True


def _cancel(dialog_handle: str) -> bool:
    """Cancel the Save As dialog (its own Cancel button), and wait until it is gone."""
    return _press(dialog_handle, _IDCANCEL, _CANCEL_LABEL) and _wait_closed(dialog_handle)


def _wrong_target(handle: str, path: Path, target: dict, dialog_handle: str, prompt: dict,
                  folder_before: dict, filled: dict) -> ToolResult:
    words = _texts(str(prompt["window_handle"]))
    said = " ".join(words)[:300]
    existing = (_EXISTS_RE.search(said) or [None, ""])[1]
    declined = _press(str(prompt["window_handle"]), _IDNO, _NO_LABEL) and _wait_closed(str(prompt["window_handle"]))
    cancelled = _cancel(dialog_handle) if declined else False
    changed = _changed(folder_before, _fingerprints(path.parent), except_name=path.name)
    where = f"已經存在的「{existing}」" if existing else "一個已經存在的檔案"
    if declined:
        message = (f"另存新檔視窗實際要存到{where}，不是你要的「{path.name}」（Windows 問：{said}）。"
                   f"我按了「否」，沒有覆蓋" + ("，也取消了另存新檔視窗" if cancelled else "，但另存新檔視窗沒有關掉")
                   + "；新檔沒有存出來。這個工具在這個視窗用這個檔名再存一次，結果會一樣，不要重試同一個做法。")
    else:
        message = (f"另存新檔視窗實際要存到{where}，不是你要的「{path.name}」，Windows 正在問要不要取代它"
                   f"（{said}）。我沒有回答這個問題，也沒有存檔；它還開著，不能按「是」。")
    if changed:
        message += f" 注意：同一個資料夾裡「{'」「'.join(changed)}」在這段時間被改了。"
    data = {"path": str(path), "prompt_text": said, "existing_file": existing, "declined": declined,
            "save_dialog_cancelled": cancelled, "changed_in_folder": changed, "dialog": filled,
            "do_not_retry_same_way": True}
    _FAILED[(str(handle), str(path))] = {"at": time.time(), "title": str(target.get("title") or ""),
                                         "message": message, "data": dict(data)}
    return results.fail("save_target_was_another_file", message, data=data)


def _save_as(payload: dict) -> ToolResult:
    path = Path(str(payload.get("path") or ""))
    if not path.is_absolute() or not path.name:
        return results.fail("path_required", "要存成哪個完整路徑（包含檔名）？")
    if not workspace_policy.can_write(str(path)):
        return results.fail("path_not_in_authorized_workspace",
                            "這個位置不在你授權的工作區內，我不能存到那裡。", data={"path": str(path)})
    if path.exists():
        return results.fail("file_exists", f"「{path.name}」已經存在，我不會覆蓋它；換個檔名再存。",
                            data={"path": str(path)})

    from app.safety import browser_desktop_guard

    handle = str(payload.get("window_handle") or "")
    if not handle:
        handle = str(service.execute("get_active_window").get("window_handle") or "")
    if handle and browser_desktop_guard.is_browser_or_unknown(handle):
        # Its save dialog belongs to a browser: not filled by a desktop tool (P0f F6).
        why = browser_desktop_guard.refusal("browser_through_browser_tools")
        return results.fail(why["error_type"], why["error_message"])
    if payload.get("window_handle"):
        service.execute("focus_window", {"window_handle": handle})
        time.sleep(0.4)
    target = _window(handle) if handle else None
    if target is None:
        return results.fail("window_not_found", "找不到要存檔的視窗。")
    pid = target.get("process_id")
    untitled = any(word in str(target.get("title") or "").lower() for word in _UNTITLED)

    tried = _FAILED.get((str(handle), str(path)))
    if tried and time.time() - tried["at"] < FAILED_KEEP_S and tried["title"] == str(target.get("title") or ""):
        # The same save into the same document went to the original file a moment ago; doing
        # it again would only ask the same question (the live test spent its last six
        # requests on that loop).
        return results.fail("save_target_was_another_file", tried["message"],
                            data={**tried["data"], "repeated": True, "do_not_retry_same_way": True})
    started = time.time()
    before = {w.get("window_handle") for w in windows_uia.list_windows()
              if w.get("class_name") == _DIALOG_CLASS}
    keys = ["ctrl+shift+s", "f12"] + (["ctrl+s"] if untitled else [])
    dialog = None
    for key in keys:
        service.execute("press_key", {"key": key})
        dialog = _new_dialog(pid, before, 3.0)
        if dialog:
            break
    if dialog is None:
        return results.fail("save_dialog_not_found",
                            "這個程式沒有叫出「另存新檔」視窗，我沒有存檔。",
                            data={"tried": keys, "window": target.get("title")})

    dialog_handle = str(dialog["window_handle"])
    # The dialog must be this window's own (owned by it, as the system says) - checked before
    # anything goes into it. A dialog of another window is left exactly as it is.
    readable, owner = windows_uia.window_owner(int(dialog_handle))
    if not readable or str(owner) != str(handle):
        return results.fail("save_dialog_not_of_this_window",
                            "出現的另存新檔視窗不是這個程式視窗自己的，我沒有動它，也沒有存檔。",
                            data={"dialog_owner": owner if readable else "unknown", "window": handle})
    folder_before = _fingerprints(path.parent)
    filled = windows_uia.fill_file_dialog(dialog_handle, str(path), wait_s=5.0)
    deadline = time.time() + 5.0
    prompt = None
    while time.time() < deadline and not path.exists():
        prompt = next(iter(_new_dialogs(pid, before | {dialog_handle})), None)
        if prompt is not None:
            break
        time.sleep(0.2)
    if prompt is not None and not path.exists():
        # The name was not taken: pressing OK made Windows ask about a file that ALREADY
        # exists - the one the document was opened from (visual live test dd9b748b, 2026-12-03:
        # the box showed …\會議紀錄_修改.txt, Windows asked to replace 會議紀錄_原始.txt). The
        # path asked for did not exist, so any such question is about the wrong file: it is
        # answered No, never Yes, and the Save As is cancelled.
        return _wrong_target(handle, path, target, dialog_handle, prompt, folder_before, filled)
    if not path.exists():
        cancelled = _cancel(dialog_handle) if _is_open(dialog_handle) else None
        return results.fail("save_not_confirmed",
                            "另存新檔視窗沒有接受這個路徑，檔案沒有存出來"
                            + ("；我已經取消了另存新檔視窗。" if cancelled else "。"),
                            data={"dialog": filled, "path": str(path), "dialog_cancelled": cancelled})
    changed = _changed(folder_before, _fingerprints(path.parent), except_name=path.name)
    if changed:
        # The new file is there, but another file in that folder changed during the save:
        # said at once, never reported as a clean save.
        return results.fail("another_file_changed",
                            f"新檔存出來了，但同一個資料夾裡「{'」「'.join(changed)}」在存檔時也被改了，請檢查。",
                            data={"path": str(path), "changed": changed})
    if path.stat().st_mtime < started - 2:
        return results.fail("output_not_new", "那個路徑的檔案不是這次存出來的，我不算存檔成功。",
                            data={"path": str(path)})
    # What the file now holds, read back. Without it the model could not tell its
    # typing had landed - type_text reported 「未能完全確認」 - and after a correct save
    # it re-typed, wrote a second copy and asked to delete the first.
    preview = ""
    if path.suffix.lower() in (".txt", ".md", ".csv", ".json", ".html", ".log"):
        try:
            preview = path.read_text(encoding="utf-8", errors="replace")[:120]
        except OSError:
            preview = ""
    summary = f"已用「{target.get('title')}」另存成：{path}"
    if preview:
        summary += f"。檔案內容開頭：「{preview[:60]}」"
    return results.ok(summary,
                      {"local_path": str(path), "size_bytes": path.stat().st_size,
                       "content_preview": preview, "dialog_closed": bool(filled.get("closed")),
                       "other_files_in_folder_unchanged": True},
                      executed=True, verified=True,
                      verification_evidence=["file_exists_after_save", "file_new_since_the_save",
                                             "other_files_in_folder_unchanged"])


def _map(args: dict) -> dict:
    out = {"path": str(args.get("path") or "")}
    if args.get("window_handle"):
        out["window_handle"] = str(args["window_handle"])
    return out


register(ToolSpec(
    name="desktop_save_as", capability_category="desktop",
    description="把目前程式（例如記事本、小畫家）裡的內容，透過程式自己的「另存新檔」視窗存成一個新檔案，"
                "一步完成並確認檔案真的存出來。不會覆蓋既有檔案。在程式裡打完字要存檔時用這個，"
                "不要自己按 Ctrl+S 再一步步操作對話框。",
    parameters_schema={"type": "object", "required": ["path"], "properties": {
        "path": {"type": "string", "description": "要存成的完整路徑，包含檔名，例如 C:\\Users\\example\\Desktop\\筆記.txt"},
        "window_handle": {"type": "string", "description": "要存檔的視窗 handle（來自 desktop_open_app；可省略代表目前前景視窗）"}}},
    handler=_save_as, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="desktop",
))
