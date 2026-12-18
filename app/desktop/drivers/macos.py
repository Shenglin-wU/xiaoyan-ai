"""macOS desktop driver via AppleScript (osascript) + screencapture — no third-party dep.

Mirrors the Windows driver's role (window/process/foreground/focus + keyboard) using
macOS built-ins only: System Events AppleScript for windows + keystrokes, `open -a`
for launching apps, `screencapture` for screenshots. Keystroke/window control needs the
app to have **Accessibility / 螢幕錄製** permission on the real Mac; when it's missing
osascript errors and we report it honestly (never a fake success).

The `script_*`/`escape_applescript`/`resolve_app`/`key_script` builders are PURE (no I/O)
so they unit-test on any OS; only `_osa`/`_run` actually shell out (macOS only).
"""

from __future__ import annotations

import subprocess
import sys
from typing import Optional

# Friendly names (中文/English) → macOS application name for `open -a` / `activate`.
APP_MAP = {
    "記事本": "TextEdit", "textedit": "TextEdit", "文字編輯": "TextEdit",
    "計算機": "Calculator", "calculator": "Calculator",
    "瀏覽器": "Safari", "safari": "Safari",
    "chrome": "Google Chrome", "google chrome": "Google Chrome",
    "edge": "Microsoft Edge",
    "終端機": "Terminal", "terminal": "Terminal",
    "訪達": "Finder", "finder": "Finder", "檔案總管": "Finder",
    "行事曆": "Calendar", "calendar": "Calendar",
    "郵件": "Mail", "mail": "Mail",
    "備忘錄": "Notes", "notes": "Notes",
    "地圖": "Maps", "maps": "Maps",
    "照片": "Photos", "photos": "Photos",
    "設定": "System Settings", "系統設定": "System Settings", "system settings": "System Settings",
    "音樂": "Music", "music": "Music",
    "預覽程式": "Preview", "preview": "Preview",
}

# Named key → AppleScript. Single keys use `key code`; shortcuts use `keystroke ... using`.
_KEY_CODES = {
    "enter": 36, "return": 36, "tab": 48, "space": 49, "escape": 53, "esc": 53,
    "delete": 51, "backspace": 51, "forward_delete": 117,
    "up": 126, "down": 125, "left": 123, "right": 124,
    "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
}
# Shortcut name → (letter, [modifiers]) where modifiers are AppleScript 'using' clauses.
_SHORTCUTS = {
    "copy": ("c", ["command down"]), "paste": ("v", ["command down"]),
    "cut": ("x", ["command down"]), "selectall": ("a", ["command down"]),
    "save": ("s", ["command down"]), "undo": ("z", ["command down"]),
    "find": ("f", ["command down"]), "newtab": ("t", ["command down"]),
    "close": ("w", ["command down"]), "quit": ("q", ["command down"]),
}


def available() -> bool:
    return sys.platform == "darwin"


def escape_applescript(s: str) -> str:
    """Escape a Python string for an AppleScript double-quoted literal."""
    return (s or "").replace("\\", "\\\\").replace('"', '\\"')


def resolve_app(name: str) -> str:
    """Friendly name → macOS app name. Unknown names pass through as-is (open -a can
    still match an installed app by its real name)."""
    n = (name or "").strip()
    return APP_MAP.get(n.lower(), APP_MAP.get(n, n))


# ── pure AppleScript builders ────────────────────────────────────────────────
def script_frontmost() -> str:
    return (
        'tell application "System Events"\n'
        '  set frontApp to name of first application process whose frontmost is true\n'
        '  set winName to ""\n'
        '  try\n'
        '    tell process frontApp to set winName to name of front window\n'
        '  end try\n'
        'end tell\n'
        'return frontApp & "\\n" & winName'
    )


def script_list_windows(max_windows: int = 60) -> str:
    n = max(1, min(int(max_windows or 60), 200))
    return (
        'set out to ""\n'
        'set c to 0\n'
        'tell application "System Events"\n'
        '  repeat with p in (application processes whose visible is true)\n'
        '    set pname to name of p\n'
        '    repeat with w in (windows of p)\n'
        f'      if c >= {n} then exit repeat\n'
        '      set out to out & pname & "\\t" & (name of w) & "\\n"\n'
        '      set c to c + 1\n'
        '    end repeat\n'
        f'    if c >= {n} then exit repeat\n'
        '  end repeat\n'
        'end tell\n'
        'return out'
    )


def script_activate(app_name: str) -> str:
    return f'tell application "{escape_applescript(app_name)}" to activate'


def script_frontmost_process(app_name: str) -> str:
    a = escape_applescript(app_name)
    return f'tell application "System Events" to set frontmost of (first process whose name is "{a}") to true'


def script_keystroke(text: str) -> str:
    return f'tell application "System Events" to keystroke "{escape_applescript(text)}"'


_MODS = {
    "cmd": "command down", "command": "command down", "win": "command down", "super": "command down",
    "ctrl": "control down", "control": "control down",
    "opt": "option down", "option": "option down", "alt": "option down",
    "shift": "shift down",
}


def key_script(key: str) -> Optional[str]:
    """Named key / friendly shortcut / modifier-combo (e.g. 'cmd+c', 'ctrl+shift+t',
    'enter', 'copy') → AppleScript, or None if unknown."""
    k2 = (key or "").strip().lower()
    if not k2:
        return None
    # friendly alias (copy/paste/save…)
    if k2 in _SHORTCUTS:
        letter, mods = _SHORTCUTS[k2]
        using = " using {" + ", ".join(mods) + "}" if mods else ""
        return f'tell application "System Events" to keystroke "{letter}"{using}'
    # single named key
    if k2 in _KEY_CODES:
        return f'tell application "System Events" to key code {_KEY_CODES[k2]}'
    # modifier combo: split on + or -, last token is the key
    parts = [p for p in k2.replace("-", "+").split("+") if p]
    if len(parts) >= 2 and all(p in _MODS for p in parts[:-1]):
        mods = [_MODS[p] for p in parts[:-1]]
        using = " using {" + ", ".join(mods) + "}"
        last = parts[-1]
        if last in _KEY_CODES:
            return f'tell application "System Events" to key code {_KEY_CODES[last]}{using}'
        if len(last) == 1:
            return f'tell application "System Events" to keystroke "{escape_applescript(last)}"{using}'
    return None


# ── execution (macOS only) ───────────────────────────────────────────────────
def _osa(script: str, timeout: float = 15.0) -> tuple[bool, str, str]:
    try:
        p = subprocess.run(["osascript", "-e", script], capture_output=True, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        return False, "", f"{type(e).__name__}: {e}"
    return p.returncode == 0, p.stdout.decode("utf-8", "replace").strip(), p.stderr.decode("utf-8", "replace").strip()


def get_frontmost() -> dict:
    ok, out, err = _osa(script_frontmost())
    if not ok:
        return {"ok": False, "error": err}
    app, _, title = out.partition("\n")
    return {"ok": True, "app_name": app.strip(), "title": title.strip()}


def list_windows(max_windows: int = 60) -> dict:
    ok, out, err = _osa(script_list_windows(max_windows))
    if not ok:
        return {"ok": False, "error": err}
    wins = []
    for line in out.splitlines():
        if not line.strip():
            continue
        app, _, title = line.partition("\t")
        wins.append({"app_name": app.strip(), "title": title.strip()})
    return {"ok": True, "windows": wins}


def activate_app(app_name: str) -> dict:
    ok, _out, err = _osa(script_activate(app_name))
    return {"ok": ok, "error": err}


def type_text(text: str) -> dict:
    ok, _out, err = _osa(script_keystroke(text))
    return {"ok": ok, "error": err}


def press_key(key: str) -> dict:
    scr = key_script(key)
    if scr is None:
        return {"ok": False, "error": "unknown_key", "unknown": True}
    ok, _out, err = _osa(scr)
    return {"ok": ok, "error": err}


def screenshot(out_path: str) -> dict:
    try:
        p = subprocess.run(["screencapture", "-x", str(out_path)], capture_output=True, timeout=20)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return {"ok": p.returncode == 0, "error": p.stderr.decode("utf-8", "replace").strip()}


def open_app(app_name: str) -> dict:
    """Launch (or focus) an installed app by name via `open -a`."""
    try:
        p = subprocess.run(["open", "-a", app_name], capture_output=True, timeout=15)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    if p.returncode != 0:
        return {"ok": False, "error": p.stderr.decode("utf-8", "replace").strip() or "open failed"}
    return {"ok": True, "error": ""}


# ── 座標點擊(cliclick — 系統沒有內建的可靠座標點擊;用小工具 `brew install cliclick`) ──
def has_cliclick() -> bool:
    import shutil

    return shutil.which("cliclick") is not None


def _cliclick(spec: str) -> dict:
    if not has_cliclick():
        return {"ok": False, "error": "cliclick_not_installed", "unavailable": True}
    try:
        p = subprocess.run(["cliclick", spec], capture_output=True, timeout=10)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return {"ok": p.returncode == 0, "error": p.stderr.decode("utf-8", "replace").strip()}


def click_at(x: int, y: int) -> dict:
    return _cliclick(f"c:{int(x)},{int(y)}")


def double_click_at(x: int, y: int) -> dict:
    return _cliclick(f"dc:{int(x)},{int(y)}")


def move_to(x: int, y: int) -> dict:
    return _cliclick(f"m:{int(x)},{int(y)}")
