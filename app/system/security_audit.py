r"""A security check of this computer, read-only: what can see the owner's pages, what
lends their connection out, what came bundled with something else.

Owner, 2026-11-03, after some passwords leaked: a scan found a Bright Data proxy service
installed with a free FormatFactory build (C:\ProgramData\BrightData, service luminati_net_
updater…), an Allow Copy+ extension that can read every page, and Avast Secure Browser /
McAfee WebAdvisor / ReasonLabs that nobody remembered installing. None of it is a virus,
so a virus scan says nothing about it; this module looks for exactly these kinds of things,
by what they are able to do, and never changes anything - removal is asked for first and
done by the ordinary tools (app_uninstall, startup_apps, the browser's own extension page).

Nothing secret is read: extension manifests (what an extension may access), the names of
installed programs, services and processes, the proxy setting. Never cookies, saved
passwords or history.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Optional

from app.logging_setup import get_logger

logger = get_logger("app.system.security_audit")

_NO_WINDOW = 0x08000000

# Programs that resell the owner's internet connection ("proxyware"): paid apps and the
# SDKs bundled into free software. Names as they show up in services, processes, folders.
_RELAY_RE = re.compile(r"luminati|bright\s*data|brightdata|bright\s*sdk|honeygain|peer2profit|pawns(?:app)?|"
                       r"iproyal|packetstream|earnapp|traffmonetizer|repocket|proxyrack|infatica|"
                       r"speedshare|proxylite|grass\s*(?:desktop|node)|hola\s*(?:vpn|better)", re.I)

# Software that commonly arrives bundled with other installers - not viruses, but things
# people did not choose (the owner had three of these).
_BUNDLED_RE = re.compile(r"reasonlabs|rav endpoint|rav vpn|online security|mcafee webadvisor|webadvisor|"
                         r"avast secure browser|avg secure browser|norton safe web|wave browser|onelaunch|"
                         r"shift browser|web ?companion|bytefence|segurazo|santivirus|pc app store|"
                         r"opera gx.*installer|baidu|360 ?total ?security|driver ?support|reimage|restoro|"
                         r"advanced systemcare|iobit", re.I)

# What lets an extension read every site the owner opens.
_EVERY_SITE = ("<all_urls>", "*://*/*", "http://*/*", "https://*/*", "*://*/")

# Chrome's own component extensions, present on every install.
_BUILT_IN = {"ghbmnnjooekpmoecnnnilnnbdlolhkhi", "nmmhkkegccagdldgiimedpiccmgmieda",
             "pkedcjkdefgpdelpbcmbmeomcjbeemfm", "mhjfbmdgcfjbbpaeojofohoefgiehjai",
             "neajdppkdcdipfabeoofebfddakdcjhd", "jmjflgjpcpepeafmmgdpfkogkghcpiha"}

_BROWSERS = (("Chrome", r"Google\Chrome\User Data"), ("Chrome Beta", r"Google\Chrome Beta\User Data"),
             ("Edge", r"Microsoft\Edge\User Data"), ("Brave", r"BraveSoftware\Brave-Browser\User Data"))


def _ps(script: str, timeout: float = 30):
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                               "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script],
                              capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
        text = done.stdout.decode("utf-8", "replace").strip()
        got = json.loads(text) if text else []
        return got if isinstance(got, list) else [got]
    except (subprocess.TimeoutExpired, OSError, ValueError) as e:
        logger.info("security query failed: %s", e)
        return []


# --- browser extensions -------------------------------------------------------------
def _message(ext_dir: Path, value: str, default_locale: str) -> str:
    """Resolve a manifest's __MSG_name__ from its _locales."""
    m = re.fullmatch(r"__MSG_(\w+)__", value or "")
    if not m:
        return value
    key = m.group(1).lower()
    for loc in (default_locale, "zh_TW", "zh_CN", "en", "en_US"):
        f = ext_dir / "_locales" / loc / "messages.json"
        try:
            data = json.loads(f.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        for k, v in data.items():
            if k.lower() == key and isinstance(v, dict) and v.get("message"):
                return str(v["message"])
    return value


def extensions() -> list[dict]:
    """Every extension of every browser profile, with what it may access."""
    out: list[dict] = []
    base = Path(os.environ.get("LOCALAPPDATA", ""))
    for browser, rel in _BROWSERS:
        root = base / rel
        if not root.is_dir():
            continue
        for profile in sorted(p for p in root.iterdir() if p.is_dir() and (p.name == "Default" or p.name.startswith("Profile "))):
            ext_root = profile / "Extensions"
            if not ext_root.is_dir():
                continue
            settings = _extension_settings(profile)
            for ext in ext_root.iterdir():
                if ext.name in _BUILT_IN or not ext.is_dir():
                    continue
                versions = sorted((v for v in ext.iterdir() if (v / "manifest.json").is_file()),
                                  key=lambda v: v.stat().st_mtime)
                if not versions:
                    continue
                ver = versions[-1]
                try:
                    man = json.loads((ver / "manifest.json").read_text(encoding="utf-8-sig"))
                except (OSError, ValueError):
                    continue
                locale = str(man.get("default_locale") or "en")
                perms = [str(p) for p in (man.get("permissions") or []) + (man.get("host_permissions") or [])
                         + (man.get("optional_host_permissions") or []) if isinstance(p, str)]
                matches = [m for cs in man.get("content_scripts") or [] if isinstance(cs, dict)
                           for m in cs.get("matches") or [] if isinstance(m, str)]
                every_site = any(p in _EVERY_SITE for p in perms + matches)
                out.append({
                    "browser": browser, "profile": profile.name, "id": ext.name,
                    "name": _message(ver, str(man.get("name") or ext.name), locale)[:60],
                    "every_site": every_site,
                    "reads_typing": every_site and bool(matches),
                    "from_store": "clients2.google.com" in str(man.get("update_url") or "")
                                  or "edge.microsoft.com" in str(man.get("update_url") or ""),
                    "installed": settings.get(ext.name, {}).get("installed") or _date(ext.stat().st_ctime),
                    "enabled": settings.get(ext.name, {}).get("enabled", True),
                })
    return out


def _extension_settings(profile: Path) -> dict:
    """{id: {installed, enabled}} from the profile's own record - the folder dates are those
    of the newest version (Allow Copy+ read 「installed 10/29」; Chrome says 2024-09-04 and
    10/29 was an update). Only the extensions part is used."""
    import datetime

    out: dict = {}
    for name in ("Secure Preferences", "Preferences"):
        try:
            data = json.loads((profile / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for ext_id, s in ((data.get("extensions") or {}).get("settings") or {}).items():
            if not isinstance(s, dict) or ext_id in out:
                continue
            when = s.get("first_install_time") or s.get("install_time")
            try:
                day = (datetime.datetime(1601, 1, 1) + datetime.timedelta(microseconds=int(when))).strftime("%Y-%m-%d")
            except (TypeError, ValueError, OverflowError):
                day = ""
            out[ext_id] = {"installed": day, "enabled": not s.get("disable_reasons") and s.get("state", 1) != 0}
    return out


def _date(ts: float) -> str:
    import time

    return time.strftime("%Y-%m-%d", time.localtime(ts))


# --- programs, services, processes ---------------------------------------------------
def installed_programs() -> list[dict]:
    import winreg

    out, seen = [], set()
    keys = ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"))
    for hive, path in keys:
        try:
            root = winreg.OpenKey(hive, path)
        except OSError:
            continue
        with root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                        name = str(winreg.QueryValueEx(k, "DisplayName")[0])
                        def val(n):
                            try:
                                return str(winreg.QueryValueEx(k, n)[0])
                            except OSError:
                                return ""
                        if name and name not in seen:
                            seen.add(name)
                            out.append({"name": name, "publisher": val("Publisher"),
                                        "installed": val("InstallDate"), "location": val("InstallLocation")})
                except OSError:
                    continue
    return out


def _relay_folders() -> list[str]:
    roots = [Path(os.environ.get(v, "")) for v in ("ProgramData", "ProgramFiles", "ProgramFiles(x86)",
                                                    "LOCALAPPDATA", "APPDATA")]
    found = []
    for r in roots:
        try:
            for child in r.iterdir():
                if child.is_dir() and _RELAY_RE.search(child.name):
                    found.append(str(child))
        except OSError:
            continue
    return found


def relay_leftover(path: str) -> str:
    """The program's name when `path` is a folder lying directly in the owner's own AppData
    (Local or Roaming) and named like a program that lends the connection out - what
    `relays()` reports as 「資料夾」 - else "".

    The owner, 2026-11-19: the check flagged C:\\Users\\…\\AppData\\Local\\BrightData, and
    「幫我把它刪除」 got 「that folder is protected, delete it yourself」 - AppData is never a
    folder 小言 may work in (passwords, tokens, browser profiles live there), so nothing could
    remove it. Such a folder may be moved to the Recycle Bin, asked first; anything deeper,
    anything else in AppData, and the system folders (ProgramData, Program Files) stay out.
    """
    from app.agent import safety

    c = safety.canonicalize(str(path or ""))
    if c is None or not c.is_dir() or not _RELAY_RE.search(c.name):
        return ""
    for var in ("LOCALAPPDATA", "APPDATA"):
        root = safety.canonicalize(os.environ.get(var, ""))
        if root is not None and os.environ.get(var) and c.parent == root:
            return c.name
    return ""


def relays() -> list[dict]:
    """Programs that lend the internet connection out: services, processes, folders, programs."""
    found: dict[str, dict] = {}

    def add(name: str, where: str, detail: str = ""):
        found.setdefault(name.lower(), {"name": name, "where": [], "detail": detail})["where"].append(where)

    for s in _ps("@(Get-CimInstance Win32_Service | Select-Object Name,DisplayName,State,PathName) | "
                 "ConvertTo-Json -Compress"):
        blob = f"{s.get('Name')} {s.get('DisplayName')} {s.get('PathName')}"
        if _RELAY_RE.search(blob):
            add(str(s.get("DisplayName") or s.get("Name")), f"服務（{s.get('State')}）", str(s.get("PathName") or "")[:160])
    for p in _ps("@(Get-Process | Select-Object ProcessName,Path) | ConvertTo-Json -Compress"):
        if _RELAY_RE.search(f"{p.get('ProcessName')} {p.get('Path')}"):
            add(str(p.get("ProcessName")), "正在執行", str(p.get("Path") or "")[:160])
    for folder in _relay_folders():
        add(Path(folder).name, "資料夾", folder)
    for prog in installed_programs():
        if _RELAY_RE.search(f"{prog['name']} {prog['publisher']}"):
            add(prog["name"], "已安裝的程式")
    return list(found.values())


def bundled() -> list[dict]:
    return [p for p in installed_programs() if _BUNDLED_RE.search(f"{p['name']} {p['publisher']}")]


def system_proxy() -> Optional[str]:
    """The proxy Windows sends web traffic through, when one is set."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
            def val(n):
                try:
                    return winreg.QueryValueEx(k, n)[0]
                except OSError:
                    return None
            if val("AutoConfigURL"):
                return f"自動設定指令碼 {val('AutoConfigURL')}"
            if val("ProxyEnable") and val("ProxyServer"):
                return str(val("ProxyServer"))
    except OSError:
        pass
    return None


def odd_startup() -> list[dict]:
    """Startup entries that run from a temporary or download folder, or match the lists above."""
    from app.tools import startup_apps

    out = []
    for e in startup_apps.list_entries():
        cmd = e.get("command") or ""
        if re.search(r"\\(?:Temp|Downloads|下載)\\", cmd, re.I) or _RELAY_RE.search(cmd + e["name"]) \
                or _BUNDLED_RE.search(cmd + e["name"]):
            out.append(e)
    return out


def last_update_days() -> Optional[int]:
    got = _ps("$h = Get-HotFix | Where-Object InstalledOn | Sort-Object InstalledOn | Select-Object -Last 1; "
              "if ($h) { [pscustomobject]@{d=$h.InstalledOn.ToString('yyyy-MM-dd')} | ConvertTo-Json -Compress }",
              timeout=40)
    if not got or not got[0].get("d"):
        return None
    import time

    try:
        then = time.mktime(time.strptime(got[0]["d"], "%Y-%m-%d"))
    except ValueError:
        return None
    return int((time.time() - then) // 86400)


def check() -> dict:
    """The whole check; each part reports on its own so one slow source never sinks the rest."""
    from concurrent.futures import ThreadPoolExecutor

    from app.system import defender

    jobs = {"defender": defender.status, "threats": lambda: defender.threats(days=30),
            "extensions": extensions, "relays": relays, "bundled": bundled, "proxy": system_proxy,
            "startup": odd_startup, "update_days": last_update_days}
    out: dict = {}
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {k: pool.submit(f) for k, f in jobs.items()}
        for k, fut in futures.items():
            try:
                out[k] = fut.result(timeout=60)
            except Exception as exc:  # noqa: BLE001 - one part down never sinks the check
                out[k] = {"unavailable": type(exc).__name__}
    return out
