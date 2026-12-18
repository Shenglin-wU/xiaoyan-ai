"""System browser discovery (開發指令 §二).

Finds the user's NORMAL, installed, already-logged-in browser (Chrome / Edge /
Brave / Firefox) so 小言 operates the real browser the user actually uses — never
the Playwright bundled Chromium ("Chrome for Testing", the unfamiliar test-profile
window with the coloured icon, which is exactly what we must stop launching by
default).

Read-only and safe: it reads the default-browser association + install paths from
the registry and probes for the profile directory's EXISTENCE only. It never reads
passwords, cookies, or any login secret (§二.8).
"""

from __future__ import annotations

import re

import os
import sys
from pathlib import Path
from typing import Any, Optional

# ProgId (from the https UserChoice association) -> our browser key.
_PROGID_BROWSER = {
    "ChromeHTML": "chrome", "MSEdgeHTML": "edge", "MSEdgeMHT": "edge",
    "BraveHTML": "brave", "FirefoxURL": "firefox", "FirefoxHTML": "firefox",
}

# Per-browser: App Paths exe name, standard exe locations, profile dir (relative to
# LOCALAPPDATA / APPDATA), and the process name of a running window.
_BROWSERS: dict[str, dict[str, Any]] = {
    "chrome": {
        "exe": "chrome.exe",
        "paths": [r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
                  r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
                  r"%LocalAppData%\Google\Chrome\Application\chrome.exe"],
        "profile": r"%LocalAppData%\Google\Chrome\User Data",
        "process": "chrome.exe", "channel": "chrome",
    },
    "edge": {
        "exe": "msedge.exe",
        "paths": [r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
                  r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"],
        "profile": r"%LocalAppData%\Microsoft\Edge\User Data",
        "process": "msedge.exe", "channel": "msedge",
    },
    "brave": {
        "exe": "brave.exe",
        "paths": [r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
                  r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
                  r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe"],
        "profile": r"%LocalAppData%\BraveSoftware\Brave-Browser\User Data",
        "process": "brave.exe", "channel": "chrome",
    },
    "firefox": {
        "exe": "firefox.exe",
        "paths": [r"%ProgramFiles%\Mozilla Firefox\firefox.exe",
                  r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe"],
        "profile": r"%AppData%\Mozilla\Firefox\Profiles",
        "process": "firefox.exe", "channel": "firefox",
    },
}

# The bundled-test browser we must EXCLUDE from "normal browser" detection.
_TEST_MARKERS = ("chrome for testing", "chrome-for-testing", "ms-playwright",
                 "playwright", "chromium")


def _expand(p: str) -> str:
    return os.path.expandvars(p)


def _default_browser_progid() -> Optional[str]:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        key = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, "ProgId")[0]
    except Exception:  # noqa: BLE001
        return None


def _exe_from_app_paths(exe: str) -> Optional[str]:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        sub = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}"
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, sub) as k:
                    val = winreg.QueryValueEx(k, None)[0]
                    if val and Path(val).exists():
                        return val
            except FileNotFoundError:
                continue
    except Exception:  # noqa: BLE001
        return None
    return None


def _find_executable(spec: dict) -> Optional[str]:
    found = _exe_from_app_paths(spec["exe"])
    if found:
        return found
    for cand in spec["paths"]:
        p = _expand(cand)
        if p and Path(p).exists():
            return p
    return None


def _running_windows() -> list[dict]:
    """Visible browser windows from the desktop driver (excludes the test browser)."""
    try:
        from app.desktop import service as desktop

        if not desktop.available():
            return []
        r = desktop.execute("list_windows", {"max_windows": 80})
        return r.get("windows", []) if r.get("success") else []
    except Exception:  # noqa: BLE001
        return []


def _is_test_window(w: dict) -> bool:
    blob = f"{w.get('title', '')} {w.get('process_name', '')}".lower()
    return any(m in blob for m in _TEST_MARKERS) or not is_main_window(w)


# A browser's own windows carry its name at the end of the title (「新分頁 - Google
# Chrome」); its pop-ups do not. Chrome's 「近期下載記錄」 bubble, shown after every
# download, is a window of chrome.exe too - it was taken for the owner's browser, the
# next request opened nowhere and a test's tab clean-up read the wrong window (2026-10-19).
_PRODUCT_RE = re.compile(r"[-—–]\s*(?:google chrome|microsoft.?edge|brave|mozilla firefox|firefox|opera|vivaldi)"
                         r"(?:\s+(?:beta|dev|canary))?\s*$", re.I)


def is_main_window(w: dict) -> bool:
    """A browser window with tabs, not a bubble / menu / pop-up of the same program."""
    title = str(w.get("title") or "").replace("\u200b", "")
    return bool(_PRODUCT_RE.search(title))


def discover(browser_key: str, spec: dict, default_progid: Optional[str],
             windows: list[dict]) -> dict[str, Any]:
    exe = _find_executable(spec)
    profile = _expand(spec["profile"])
    is_default = bool(default_progid and _PROGID_BROWSER.get(default_progid) == browser_key)
    proc = spec["process"].lower()
    running_win = next((w for w in windows
                        if (w.get("process_name", "").lower() == proc)
                        and not _is_test_window(w)), None)
    profile_exists = bool(profile and Path(profile).exists())
    return {
        "browser": browser_key,
        "executable_path": exe or "",
        "profile_path": profile if profile_exists else "",
        "channel": spec["channel"],
        "is_installed": bool(exe),
        "is_default": is_default,
        "is_running": running_win is not None,
        "window_title": (running_win or {}).get("title", ""),
        "window_handle": (running_win or {}).get("window_handle", ""),
        # we only check the profile DIR exists — never read cookies/passwords (§二.8)
        "logged_in_state_available": profile_exists,
    }


# ── macOS: 用 .app 安裝路徑 + 執行中 App 名稱(不碰 cookie/密碼) ────────────
_MAC_BROWSERS: dict[str, dict[str, Any]] = {
    "safari": {"app": "/Applications/Safari.app", "process": "Safari", "bundle": "com.apple.safari"},
    "chrome": {"app": "/Applications/Google Chrome.app", "process": "Google Chrome",
               "bundle": "com.google.chrome"},
    "edge": {"app": "/Applications/Microsoft Edge.app", "process": "Microsoft Edge",
             "bundle": "com.microsoft.edgemac"},
    "brave": {"app": "/Applications/Brave Browser.app", "process": "Brave Browser",
              "bundle": "com.brave.browser"},
    "firefox": {"app": "/Applications/Firefox.app", "process": "Firefox", "bundle": "org.mozilla.firefox"},
}
_MAC_BUNDLE_TO_KEY = {v["bundle"]: k for k, v in _MAC_BROWSERS.items()}


def _mac_default_browser() -> Optional[str]:
    """讀 LaunchServices 的 https 預設處理程式 → 瀏覽器 key。讀不到就 None(誠實)。"""
    try:
        import re
        import subprocess

        r = subprocess.run(
            ["defaults", "read", "com.apple.LaunchServices/com.apple.launchservices.secure", "LSHandlers"],
            capture_output=True, text=True, timeout=8)
        for bundle in _MAC_BUNDLE_TO_KEY:
            # 找到與 https scheme 同一區塊的 bundle id(粗略但夠用;失敗回 None)
            if re.search(re.escape(bundle), r.stdout or "", re.I) and "https" in (r.stdout or ""):
                return _MAC_BUNDLE_TO_KEY[bundle]
    except Exception:  # noqa: BLE001
        pass
    return None


def _mac_discover_all(default_key: Optional[str], windows: list[dict]) -> dict[str, Any]:
    """純函式:給定預設瀏覽器 key 與執行中視窗清單,產出與 Windows 版相同形狀的結果。"""
    results = []
    for key, spec in _MAC_BROWSERS.items():
        installed = Path(spec["app"]).exists()
        proc = spec["process"].lower()
        running_win = next((w for w in windows
                            if proc in (w.get("app_name", "") or w.get("process_name", "")).lower()), None)
        results.append({
            "browser": key,
            "executable_path": spec["app"] if installed else "",
            "profile_path": "",                    # Mac 不探 profile 目錄(不碰使用者資料)
            "channel": "chrome" if key in ("chrome", "brave", "edge") else key,
            "is_installed": installed,
            "is_default": key == default_key,
            "is_running": running_win is not None,
            "window_title": (running_win or {}).get("title", ""),
            "window_handle": "",
            "logged_in_state_available": installed,
        })
    inst = [r for r in results if r["is_installed"]]
    return {"default_progid": None, "default_browser": default_key, "browsers": results,
            "installed": inst, "running": [r for r in inst if r["is_running"]]}


def discover_all() -> dict[str, Any]:
    """Discover every supported normal browser + which is the user's default."""
    if sys.platform == "darwin":
        return _mac_discover_all(_mac_default_browser(), _running_windows())
    default = _default_browser_progid()
    windows = _running_windows()
    results = [discover(k, spec, default, windows) for k, spec in _BROWSERS.items()]
    installed = [r for r in results if r["is_installed"]]
    return {
        "default_progid": default,
        "default_browser": _PROGID_BROWSER.get(default or ""),
        "browsers": results,
        "installed": installed,
        "running": [r for r in installed if r["is_running"]],
    }
