"""What is in front of the user when they say 「這份」.

「把這份改成正式一點」 typed while a Word document is open used to get 「是哪一份？」.
When a sentence points at something here and now (這份 / 這個 / 這頁 / 它 / 畫面上 /
正在看的…) and names no path, the router adds one line describing the top-most
window that is not 小言 itself: the app, its title, and - for Word, Excel,
PowerPoint and File Explorer - the open file or the selected files.

Privacy: this is read only for such a sentence, never in the background; the
line goes to the model with that turn and nowhere else; windows whose title looks
like passwords or banking are skipped. 「剛剛那個」 points back into the
conversation, not at the screen, and does not trigger it.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys

_POINTS_HERE_RE = re.compile(
    r"這(?:份|個|張|頁|封|篇|段|些|檔|支|邊|裡)|(?<!其)它|"
    r"畫面上|螢幕上|眼前|目前(?:這|開著|的視窗|的檔)|正在(?:看|開|編輯)|開著的")
_HAS_PATH_RE = re.compile(r"[A-Za-z]:\\|https?://|路徑：|（我(?:上傳|圈選)了")
_SENSITIVE_RE = re.compile(r"密碼|password|1password|keepass|bitwarden|lastpass|網路銀行|"
                           r"網銀|銀行|證券|信用卡|otp|驗證碼", re.I)
# 小言's own windows: the orb and panel run in python(w), the web UI is titled 小言.
_OWN_PROCESSES = {"python.exe", "pythonw.exe"}
_OWN_TITLE_RE = re.compile(r"小言|Xiaoyan", re.I)
_OFFICE = {"winword.exe": "Word.Application", "excel.exe": "Excel.Application",
           "powerpnt.exe": "PowerPoint.Application"}
_APP_NAMES = {"winword.exe": "Word", "excel.exe": "Excel", "powerpnt.exe": "PowerPoint",
              "explorer.exe": "檔案總管", "chrome.exe": "Chrome", "msedge.exe": "Edge",
              "firefox.exe": "Firefox", "notepad.exe": "記事本", "acrobat.exe": "Acrobat",
              "acrord32.exe": "Acrobat Reader", "line.exe": "LINE"}


def points_here(message: str) -> bool:
    text = message or ""
    return bool(_POINTS_HERE_RE.search(text)) and not _HAS_PATH_RE.search(text)


def _is_own(w: dict) -> bool:
    return (str(w.get("process_name") or "").lower() in _OWN_PROCESSES
            or bool(_OWN_TITLE_RE.search(str(w.get("title") or ""))))


def front_window(windows: list[dict], foreground: dict | None = None,
                 usable=lambda w: True) -> dict | None:
    """The window the user is looking at, never 小言's own.

    The active window wins when it is not 小言's; otherwise the first usable one in
    z-order (EnumWindows lists top first). `usable` drops windows EnumWindows
    reports as visible that nobody can see: cloaked (another virtual desktop,
    suspended UWP), tool windows and owned pop-ups - a background chat pop-up was
    picked over the app actually in use.
    """
    if foreground and not _is_own(foreground) and usable(foreground) \
            and str(foreground.get("title") or "").strip():
        return foreground
    for w in windows:
        title = str(w.get("title") or "")
        if _is_own(w) or not usable(w):
            continue
        b = w.get("bounds") or {}
        if b.get("left", 0) <= -30000 or (b.get("right", 1) - b.get("left", 0)) < 50:
            continue                                 # minimised or a sliver
        if w.get("class_name") in ("Windows.UI.Core.CoreWindow", "ApplicationFrameWindow") \
                and not title.strip():
            continue
        return w
    return None


# PowerShell asked once, with a timeout: Office's own object model knows the
# open file's full path, and Shell.Application knows an Explorer window's
# folder and selection.
_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$out = @{}
$h = [int64]'__HWND__'
if ('__PROGID__' -ne '') {
  try {
    $app = [Runtime.InteropServices.Marshal]::GetActiveObject('__PROGID__')
    if ('__PROGID__' -eq 'Excel.Application') { $out.file = $app.ActiveWorkbook.FullName }
    elseif ('__PROGID__' -eq 'PowerPoint.Application') { $out.file = $app.ActivePresentation.FullName }
    else { $out.file = $app.ActiveDocument.FullName }
  } catch {}
}
if ('__EXPLORER__' -eq '1') {
  foreach ($w in (New-Object -ComObject Shell.Application).Windows()) {
    if ([int64]$w.HWND -eq $h) {
      $out.folder = $w.Document.Folder.Self.Path
      $out.selected = @($w.Document.SelectedItems() | Select-Object -First 5 | ForEach-Object { $_.Path })
    }
  }
}
$out | ConvertTo-Json -Compress
"""


def _details(window: dict, timeout_s: float = 3.0) -> dict:
    proc = str(window.get("process_name") or "").lower()
    progid = _OFFICE.get(proc, "")
    explorer = proc == "explorer.exe"
    if sys.platform != "win32" or not (progid or explorer):
        return {}
    script = (_PS.replace("__HWND__", str(window.get("window_handle") or 0))
              .replace("__PROGID__", progid).replace("__EXPLORER__", "1" if explorer else "0"))
    try:
        run = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=timeout_s,
                             creationflags=0x08000000, encoding="utf-8", errors="replace")
        data = json.loads(run.stdout.strip() or "{}")
    except (subprocess.SubprocessError, ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


_GW_OWNER = 4
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_DWMWA_CLOAKED = 14


def _usable(w: dict) -> bool:
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = wintypes.HWND(int(w.get("window_handle") or 0))
        u = ctypes.windll.user32
        u.GetWindow.restype = wintypes.HWND
        if u.GetWindow(hwnd, _GW_OWNER):
            return False
        u.GetWindowLongW.restype = ctypes.c_long
        if u.GetWindowLongW(hwnd, _GWL_EXSTYLE) & _WS_EX_TOOLWINDOW:
            return False
        cloaked = wintypes.DWORD(0)
        ctypes.windll.dwmapi.DwmGetWindowAttribute(
            hwnd, _DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        return cloaked.value == 0
    except Exception:  # noqa: BLE001
        return True


def describe(windows: list[dict] | None = None, details=_details, foreground=None,
             usable=_usable) -> str:
    """One line for the model, or "" when there is nothing safe to say."""
    if windows is None:
        try:
            from app.desktop.drivers import windows_uia
            if not windows_uia.available():
                return ""
            windows = windows_uia.list_windows(40)
            foreground = windows_uia.get_foreground()
        except Exception:  # noqa: BLE001
            return ""
    w = front_window(windows or [], foreground, usable)
    if not w:
        return ""
    title = str(w.get("title") or "").strip()
    if _SENSITIVE_RE.search(title):
        return ""
    proc = str(w.get("process_name") or "").lower()
    app = _APP_NAMES.get(proc, proc.removesuffix(".exe") or "某個程式")
    parts = [f"應用程式：{app}", f"視窗標題：{title[:120]}"]
    info = details(w) or {}
    if info.get("file"):
        parts.append(f"開著的檔案：{info['file']}")
    if info.get("folder"):
        parts.append(f"資料夾：{info['folder']}")
    selected = [s for s in (info.get("selected") or []) if s][:5]
    if selected:
        parts.append("選取的項目：" + "、".join(selected))
    return ("使用者眼前的視窗（小言以外最上層的那個）：" + "；".join(parts)
            + "。使用者這句說「這份／這個／它」時，先假設是指這個；"
              "若和這句話明顯對不上，再簡短問一句，不要猜。")


def note_for(message: str) -> str:
    if not points_here(message):
        return ""
    try:
        return describe()
    except Exception:  # noqa: BLE001 - context is a hint, never a reason to fail a turn
        return ""
