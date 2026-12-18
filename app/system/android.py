"""The owner's Android phone through adb (Android platform-tools, Apache-2.0).

adb is the phone's own debugging bridge: once the owner turns on USB debugging (or
wireless debugging and pairs once) and taps 「允許」 on the phone, a computer can read
the screen, find a control by its name (uiautomator dump - the phone's own
accessibility tree, the counterpart of UIA on Windows), tap it, open an app or a link,
press Back / Home, and copy the newest photos over. scrcpy and mobile-mcp drive phones
the same way (Apache-2.0, ideas only).

adb itself is downloaded only after a yes (platform-tools, ~8 MB, from Google), into
DATA_ROOT/tools/platform-tools; an adb already on PATH is used as it is. Every command
goes through one runner (injectable for tests); nothing here guesses a success - an
open app is checked by the window in focus, a tap by the screen changing.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Callable, Optional

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.system.android")

ADB_URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
ADB_MB = 8
ADB_SOURCE = "Google 官方 Android platform-tools"
_KEEP = ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll")

Runner = Callable[[list[str], float], tuple[int, bytes]]

# What people call an app, to the package Android knows it by (the common ones; others
# are found in the installed list by name).
APPS = {"line": "jp.naver.line.android", "賴": "jp.naver.line.android",
        "youtube": "com.google.android.youtube", "chrome": "com.android.chrome",
        "地圖": "com.google.android.apps.maps", "google地圖": "com.google.android.apps.maps",
        "maps": "com.google.android.apps.maps", "gmail": "com.google.android.gm",
        "facebook": "com.facebook.katana", "fb": "com.facebook.katana", "臉書": "com.facebook.katana",
        "instagram": "com.instagram.android", "ig": "com.instagram.android",
        "設定": "com.android.settings", "相簿": "com.google.android.apps.photos",
        "google相簿": "com.google.android.apps.photos", "photos": "com.google.android.apps.photos",
        "spotify": "com.spotify.music", "threads": "com.instagram.barcelona", "脆": "com.instagram.barcelona",
        "messenger": "com.facebook.orca", "whatsapp": "com.whatsapp", "telegram": "org.telegram.messenger",
        "uber": "com.ubercab", "foodpanda": "com.global.foodpanda.android", "ubereats": "com.ubercab.eats",
        "蝦皮": "com.shopee.tw", "shopee": "com.shopee.tw", "日曆": "com.google.android.calendar",
        "行事曆": "com.google.android.calendar", "keep": "com.google.android.keep",
        "時鐘": "com.google.android.deskclock", "鬧鐘": "com.google.android.deskclock",
        "計算機": "com.google.android.calculator", "相機": "com.android.camera"}
KEYS = {"home": "KEYCODE_HOME", "主畫面": "KEYCODE_HOME", "back": "KEYCODE_BACK", "返回": "KEYCODE_BACK",
        "上一頁": "KEYCODE_BACK", "enter": "KEYCODE_ENTER", "recent": "KEYCODE_APP_SWITCH",
        "多工": "KEYCODE_APP_SWITCH", "音量大": "KEYCODE_VOLUME_UP", "音量小": "KEYCODE_VOLUME_DOWN",
        "靜音": "KEYCODE_VOLUME_MUTE", "播放": "KEYCODE_MEDIA_PLAY_PAUSE", "暫停": "KEYCODE_MEDIA_PLAY_PAUSE",
        "鎖定": "KEYCODE_SLEEP", "喚醒": "KEYCODE_WAKEUP"}
_INSTALL = {"thread": None, "state": ""}


class PhoneError(Exception):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason, self.message = reason, message


# --- adb itself ------------------------------------------------------------------------
def _own_dir() -> Path:
    return paths.DATA_ROOT / "tools" / "platform-tools"


def adb_path() -> str:
    own = _own_dir() / "adb.exe"
    if own.is_file():
        return str(own)
    return shutil.which("adb") or ""


def install_adb(*, fetch: Optional[Callable[[str, Path], None]] = None) -> dict:
    """Download platform-tools and keep only adb and its two DLLs."""
    if adb_path():
        return {"ok": True, "already": True}
    work = Path(tempfile.mkdtemp(prefix="adb_"))
    try:
        zpath = work / "platform-tools.zip"
        (fetch or _download)(ADB_URL, zpath)
        if zpath.stat().st_size < 3_000_000:
            raise ValueError("download too small")
        dest = _own_dir()
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zpath) as z:
            for name in _KEEP:
                member = f"platform-tools/{name}"
                if member not in z.namelist():
                    raise ValueError(f"{name} missing")
                (dest / name).write_bytes(z.read(member))
        _INSTALL["state"] = "installed"
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001
        _INSTALL["state"] = f"failed: {type(exc).__name__}"
        return {"ok": False, "reason": type(exc).__name__}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _download(url: str, to: Path) -> None:
    from app.files import download

    download.to_file(url, to)


def install_in_background() -> bool:
    t = _INSTALL["thread"]
    if t is not None and t.is_alive():
        return False
    _INSTALL["state"] = "downloading"
    t = threading.Thread(target=install_adb, name="xiaoyan-adb-install", daemon=True)
    _INSTALL["thread"] = t
    t.start()
    return True


def install_state() -> str:
    return "installed" if adb_path() else (_INSTALL["state"] or "not_installed")


def _run(args: list[str], timeout: float = 20.0) -> tuple[int, bytes]:
    p = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=0x08000000)
    return p.returncode, p.stdout + (b"\n" + p.stderr if p.returncode else b"")


_RUNNER: dict = {"run": _run}


def adb(*args: str, serial: str = "", timeout: float = 20.0) -> tuple[int, bytes]:
    exe = adb_path()
    if not exe:
        raise PhoneError("adb_missing", "還沒裝手機連線工具（adb）。")
    cmd = [exe] + (["-s", serial] if serial else []) + list(args)
    return _RUNNER["run"](cmd, timeout)


def _text(args: tuple, serial: str = "", timeout: float = 20.0) -> str:
    code, out = adb(*args, serial=serial, timeout=timeout)
    text = out.decode("utf-8", "replace")
    if code != 0:
        raise PhoneError("adb_failed", text.strip()[:200] or "adb 沒有回應。")
    return text


# --- the phone -------------------------------------------------------------------------
def devices() -> list[dict]:
    out = _text(("devices", "-l"))
    found = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
        found.append({"serial": parts[0], "state": parts[1], "model": model.replace("_", " ")})
    return found


def the_phone(serial: str = "") -> str:
    """The one connected, authorized phone (or the one named). Says what to do otherwise."""
    found = devices()
    ready = [d for d in found if d["state"] == "device" and (not serial or d["serial"] == serial)]
    if len(ready) == 1:
        return ready[0]["serial"]
    if any(d["state"] == "unauthorized" for d in found):
        raise PhoneError("phone_unauthorized", "手機已經連上，但還沒按允許：請看手機畫面，"
                         "在「允許 USB 偵錯嗎？」按「允許」（可勾「一律允許這部電腦」）。")
    if not ready:
        raise PhoneError("no_phone", "沒有連上的手機。請在手機的「開發人員選項」打開「USB 偵錯」再用傳輸線接上電腦，"
                         "或打開「無線偵錯」後用配對碼配對。")
    raise PhoneError("which_phone", "連著好幾支手機：" + "、".join(d["model"] or d["serial"] for d in ready))


def battery(serial: str) -> dict:
    out = _text(("shell", "dumpsys", "battery"), serial)
    level = re.search(r"level:\s*(\d+)", out)
    status = re.search(r"status:\s*(\d+)", out)
    return {"level": int(level.group(1)) if level else None,
            "charging": bool(status and status.group(1) in ("2", "5"))}


def focused(serial: str) -> str:
    """The package of the window in front."""
    out = _text(("shell", "dumpsys", "window"), serial)
    m = re.search(r"mCurrentFocus=Window\{[^ ]+ [^ ]+ ([\w.]+)/", out) or \
        re.search(r"mFocusedApp=.*?([\w.]+)/", out)
    return m.group(1) if m else ""


def screenshot(serial: str, to: Path) -> Path:
    code, out = adb("exec-out", "screencap", "-p", serial=serial, timeout=30)
    if code != 0 or not out.startswith(b"\x89PNG"):
        raise PhoneError("screenshot_failed", "手機截圖沒有成功（畫面可能鎖著）。")
    to.write_bytes(out)
    return to


_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def controls(serial: str) -> list[dict]:
    """What the screen shows, by the phone's accessibility tree: [{name, kind, bounds, clickable}]."""
    _text(("shell", "uiautomator", "dump", "/sdcard/xiaoyan_ui.xml"), serial, timeout=30)
    code, raw = adb("exec-out", "cat", "/sdcard/xiaoyan_ui.xml", serial=serial)
    if code != 0 or b"<hierarchy" not in raw:
        raise PhoneError("screen_unreadable", "讀不到手機畫面上的內容（可能在鎖定畫面或安全畫面）。")
    out = []
    for node in ET.fromstring(raw.decode("utf-8", "replace")).iter("node"):
        name = (node.get("text") or node.get("content-desc") or "").strip()
        m = _BOUNDS_RE.search(node.get("bounds") or "")
        if not name or not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        if x2 - x1 < 4 or y2 - y1 < 4:
            continue
        out.append({"name": " ".join(name.split())[:60], "kind": (node.get("class") or "").split(".")[-1],
                    "bounds": [x1, y1, x2, y2], "clickable": node.get("clickable") == "true"})
    return out


def find(items: list[dict], name: str, which: str = "") -> dict:
    want = " ".join((name or "").split())
    exact = [c for c in items if c["name"] == want]
    pool = exact or [c for c in items if want and want in c["name"]]
    if not pool:
        raise PhoneError("not_on_screen", f"手機畫面上沒有「{name}」。")
    if len(pool) > 1:
        w = str(which or "").lower()
        if w in ("first", "1"):
            pool = pool[:1]
        elif w in ("last", "-1"):
            pool = pool[-1:]
        elif w.isdigit() and 1 <= int(w) <= len(pool):
            pool = [pool[int(w) - 1]]
        else:
            raise PhoneError("ambiguous", f"手機畫面上有 {len(pool)} 個「{name}」，要說第幾個。")
    return pool[0]


def tap(serial: str, x: int, y: int) -> None:
    _text(("shell", "input", "tap", str(int(x)), str(int(y))), serial)


def tap_named(serial: str, name: str, which: str = "") -> dict:
    """Tap the control named `name`; verified by the screen changing afterwards."""
    before = controls(serial)
    target = find(before, name, which)
    x1, y1, x2, y2 = target["bounds"]
    tap(serial, (x1 + x2) // 2, (y1 + y2) // 2)
    time.sleep(1.0)
    after = controls(serial)
    changed = {(c["name"], tuple(c["bounds"])) for c in after} != {(c["name"], tuple(c["bounds"])) for c in before}
    return {"tapped": target["name"], "changed": changed}


def key(serial: str, name: str) -> str:
    code = KEYS.get((name or "").strip().lower()) or KEYS.get((name or "").strip())
    if not code:
        raise PhoneError("unknown_key", f"不認得「{name}」這個按鍵。")
    _text(("shell", "input", "keyevent", code), serial)
    return code


def type_text(serial: str, text: str) -> None:
    """adb types plain ASCII only; Chinese needs an input app on the phone (said so)."""
    if not text:
        raise PhoneError("nothing_to_type", "沒有要打的字。")
    if any(ord(ch) > 126 for ch in text):
        raise PhoneError("needs_input_app", "手機要打中文，需要先在手機上裝「ADBKeyboard」這類輸入工具；"
                         "目前只能打英文、數字。")
    escaped = re.sub(r"([\\\"'`$&|;<>()* ])", r"\\\1", text).replace("\\ ", "%s")
    _text(("shell", "input", "text", escaped), serial)


def package_for(serial: str, app: str) -> str:
    key_name = re.sub(r"\s+", "", (app or "").lower())
    if key_name in APPS:
        return APPS[key_name]
    if re.fullmatch(r"[a-z][\w]*(\.[\w]+)+", key_name):
        return key_name
    listed = [ln.replace("package:", "").strip()
              for ln in _text(("shell", "pm", "list", "packages"), serial).splitlines() if ln.strip()]
    hits = [p for p in listed if key_name and key_name in p.lower()]
    if len(hits) == 1:
        return hits[0]
    raise PhoneError("app_not_found", f"手機上找不到「{app}」這個 App" +
                     (f"（像的有 {len(hits)} 個）" if hits else "") + "。")


def open_app(serial: str, app: str) -> dict:
    pkg = package_for(serial, app)
    _text(("shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"), serial)
    for _ in range(10):
        time.sleep(0.5)
        if focused(serial) == pkg:
            return {"package": pkg, "verified": True}
    return {"package": pkg, "verified": False}


def open_url(serial: str, url: str) -> dict:
    if not re.match(r"https?://", url or ""):
        raise PhoneError("bad_url", "只開 http / https 的網址。")
    _text(("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url), serial)
    time.sleep(1.5)
    return {"front": focused(serial)}


def newest_photos(serial: str, count: int, into: Path) -> list[Path]:
    """Copy the newest `count` photos / videos of the camera folder to `into`."""
    listing = _text(("shell", "ls", "-t", "/sdcard/DCIM/Camera/"), serial)
    names = [n.strip() for n in listing.splitlines()
             if re.search(r"\.(jpe?g|png|heic|heif|mp4|mov|dng)$", n.strip(), re.I)][:max(1, min(int(count), 200))]
    if not names:
        raise PhoneError("no_photos", "手機相機資料夾裡沒有照片。")
    into.mkdir(parents=True, exist_ok=True)
    got = []
    for n in names:
        target = into / n
        code, out = adb("pull", f"/sdcard/DCIM/Camera/{n}", str(target), serial=serial, timeout=120)
        if code == 0 and target.is_file():
            got.append(target)
    return got


def pair(host_port: str, code: str) -> str:
    out = _text(("pair", host_port, code), timeout=30)
    if "Successfully" not in out:
        raise PhoneError("pair_failed", "配對沒有成功：確認手機「無線偵錯 → 使用配對碼配對」畫面上的 IP、連接埠和六位數配對碼。")
    return out.strip()


def connect(host_port: str) -> str:
    out = _text(("connect", host_port), timeout=30)
    if "connected" not in out or "cannot" in out or "failed" in out:
        raise PhoneError("connect_failed", f"連不上 {host_port}：要用「無線偵錯」主畫面上顯示的 IP 和連接埠。")
    return out.strip()
