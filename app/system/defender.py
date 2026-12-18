"""Windows' own antivirus (Microsoft Defender), driven without administrator rights.

小言 is not an antivirus engine: real protection needs a kernel driver, a database updated
every day and years of samples. Defender is on every Windows 10 / 11 and is what scans
here - a file, a folder, a quick or full scan - and its own history says what it caught.
Everything below was checked as a standard user on this machine (2026-11-03): a custom
scan of one file took 49 ms, the threat history is readable, nothing needs elevation.
A threat found is dealt with by Defender itself (quarantine), as it would be on its own.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional

from app.logging_setup import get_logger

logger = get_logger("app.system.defender")

_NO_WINDOW = 0x08000000

# Defender's ThreatStatusID, in the owner's words.
_STATUS = {0: "狀態不明", 1: "已偵測到", 2: "已清除", 3: "已隔離", 4: "已移除", 5: "已允許（你放行的）",
           6: "已封鎖", 102: "隔離失敗", 103: "移除失敗（檔案在唯讀的位置，例如系統還原備份）",
           104: "放行失敗", 105: "已放棄處理", 107: "封鎖失敗"}


def mpcmdrun() -> Optional[Path]:
    for root in (os.environ.get("ProgramFiles", r"C:\Program Files"), r"C:\Program Files"):
        p = Path(root) / "Windows Defender" / "MpCmdRun.exe"
        if p.is_file():
            return p
    return None


def available() -> bool:
    return os.name == "nt" and mpcmdrun() is not None


def _powershell(script: str, timeout: float = 25) -> Optional[object]:
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script],
            capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
        text = done.stdout.decode("utf-8", "replace").strip()
        return json.loads(text) if text else None
    except (subprocess.TimeoutExpired, OSError, ValueError) as e:
        logger.info("defender query failed: %s", e)
        return None


def _when(value) -> str:
    """PowerShell dates arrive as '/Date(1700000000000)/' or ISO text."""
    if value in (None, ""):
        return ""
    m = re.search(r"/Date\((-?\d+)", str(value))
    if m:
        ms = int(m.group(1))
        if ms <= 0:
            return ""
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(ms / 1000))
    return str(value)[:16].replace("T", " ")


def _days_since(stamp: str) -> Optional[int]:
    try:
        then = time.mktime(time.strptime(stamp[:16], "%Y-%m-%d %H:%M"))
    except (ValueError, TypeError):
        return None
    return max(0, int((time.time() - then) // 86400))


def _other_products(found) -> list[dict]:
    """The antivirus programs registered with Windows besides Defender, with what Windows
    Security Center says of each: is it running, is its database current.

    `productState` is a bit field (the layout is the one the community documents; Microsoft
    publishes none). The 0xF000 nibble is the product's state: 0x0000 off, 0x1000 on,
    0x2000 snoozed, 0x3000 expired; 0x10 = its database is out of date (Defender on this
    machine: 0x061100 = on, current). A trial that ran out stays registered and keeps
    Defender switched off - 「裝了別家防毒，所以 Defender 關著是正常的」 was said of a computer
    nothing was protecting. Reading one bit (0x1000) called an EXPIRED product running:
    0x3000 has that bit set. Snoozed is the owner's own pause and anything else is not
    known: neither is 「off」.

    Defender itself is known by its registration id or its whole name - 「defender」 inside
    the name also took Bitdefender out of the list."""
    if isinstance(found, dict):
        found = [found]
    out = []
    for item in found if isinstance(found, list) else []:
        if isinstance(item, str):                           # an older answer: names only
            item = {"name": item, "state": None}
        name = str(item.get("name") or "").strip()
        if not name or _is_defender(name, item.get("guid")):
            continue
        try:
            state = int(item.get("state"))
        except (TypeError, ValueError):
            state = None
        mode = None if state is None else state & 0xF000
        out.append({"name": name,
                    "on": {0x1000: True, 0x0000: False, 0x3000: False}.get(mode),
                    "current": None if state is None else not (state & 0x10)})
    return out


_DEFENDER_GUID = "d68ddc3a-831f-4fae-9e44-da132c1acf46"
_DEFENDER_NAME_RE = re.compile(r"^(windows|microsoft)\s+defender\b", re.I)


def _is_defender(name: str, guid=None) -> bool:
    return str(guid or "").strip("{} ").lower() == _DEFENDER_GUID or bool(_DEFENDER_NAME_RE.match(name.strip()))


def status() -> dict:
    """Is protection on, how old is the virus database, when was the last scan, and what
    other antivirus is registered with Windows (Defender is then passive) - and whether
    THAT one is running."""
    got = _powershell(
        "$s = Get-MpComputerStatus; [pscustomobject]@{rt=$s.RealTimeProtectionEnabled; "
        "av=$s.AntivirusEnabled; mode=$s.AMRunningMode; sig=$s.AntivirusSignatureLastUpdated; "
        "quick=$s.QuickScanEndTime; full=$s.FullScanEndTime} | ConvertTo-Json -Compress")
    products = _other_products(_powershell(
        "@(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct | "
        "ForEach-Object { [pscustomobject]@{name=$_.displayName; state=$_.productState; "
        "guid=$_.instanceGuid} }) | "
        "ConvertTo-Json -Compress"))
    others = {"others": [p["name"] for p in products],
              # A product whose state could not be read is taken as running: unknown is not
              # a reason to tell the owner nothing protects the computer.
              "others_on": [p["name"] for p in products if p["on"] is not False],
              "others_stale": [p["name"] for p in products if p["on"] and p["current"] is False]}
    if not isinstance(got, dict):
        return {"ok": False, "reason": "defender_unreadable", "products": others["others"], **others}
    sig, quick, full = _when(got.get("sig")), _when(got.get("quick")), _when(got.get("full"))
    scans = [s for s in (quick, full) if s]
    last = max(scans) if scans else ""
    return {"ok": True, "realtime": bool(got.get("rt")), "enabled": bool(got.get("av")),
            "mode": str(got.get("mode") or ""), "signatures": sig, "signature_days": _days_since(sig),
            "last_scan": last, "scan_days": _days_since(last) if last else None, **others}


def protected_by_another(st: dict) -> bool:
    """Another antivirus is registered AND running: Defender being off is then as it should be."""
    return bool(st.get("others_on")) if "others_on" in st else bool(st.get("others"))


def defender_rests(st: dict) -> bool:
    """Another antivirus runs AND Defender is not itself protecting: its scans and its
    database are then the other one's business. With Defender fully on - a leftover
    registration of an antivirus that was removed badly reads 「on」 for ever - Defender is
    looked after as usual."""
    return protected_by_another(st) and not (st.get("ok") and st.get("enabled") and st.get("realtime"))


def unprotected(st: dict) -> str:
    """'' when something protects this computer, else why nothing does, in plain words."""
    if protected_by_another(st):
        return ""
    if st.get("ok") and st.get("enabled") and st.get("realtime"):
        return ""
    names = "、".join(st.get("others") or [])
    if names and not st.get("ok"):                          # unreadable is not known to be off
        return (f"這台電腦裝了「{names}」，但它現在沒有在運作（常見的是試用期過了或被關掉），"
                "Windows 自己的防毒狀態也讀不到：現在可能沒有防毒在保護")
    if names:
        return (f"這台電腦裝了「{names}」，但它現在沒有在運作（常見的是試用期過了或被關掉），"
                "Windows 自己的防毒也因此沒開：現在沒有任何防毒在保護")
    if not st.get("ok"):
        return ""                                           # unreadable is not 「off」
    return "Windows 防毒的即時保護沒有開"


def problems(st: dict) -> list[str]:
    """What is wrong with the protection, in plain words ([] when all is well)."""
    other = protected_by_another(st)
    out = []
    if st.get("others_stale"):
        out.append("「" + "、".join(st["others_stale"]) + "」的病毒資料庫過期了，打開它更新一下")
    if not st.get("ok"):
        if other:
            return out                                      # the other one is on; Defender rests
        return out + [unprotected(st) or "讀不到 Windows 防毒（Defender）的狀態"]
    off = not st.get("enabled") or not st.get("realtime")
    if off and not other:
        out.append(unprotected(st))
    if off and other:
        return out                                          # its database and scans are the other one's
    if (st.get("signature_days") or 0) > 3:
        out.append(f"病毒資料庫已經 {st['signature_days']} 天沒更新")
    if st.get("scan_days") is None:
        out.append("找不到上次掃毒的時間")
    elif st["scan_days"] > 14:
        out.append(f"已經 {st['scan_days']} 天沒掃毒")
    return out


def update_signatures(timeout: float = 240) -> dict:
    """Ask Defender to fetch its newest virus database now. Windows does this by itself
    about once a day; this is for the day it did not (measured here as a standard user,
    2026-11-13: 18 s, version 1.463.274 -> 1.463.281, no elevation)."""
    exe = mpcmdrun()
    if exe is None:
        return {"ok": False, "reason": "defender_missing"}
    started = time.time()
    try:
        done = subprocess.run([str(exe), "-SignatureUpdate"], capture_output=True, timeout=timeout,
                              creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "timeout", "seconds": round(time.time() - started)}
    except OSError as e:
        return {"ok": False, "reason": f"failed:{e}"}
    text = (done.stdout or b"").decode("utf-8", "replace") + (done.stderr or b"").decode("utf-8", "replace")
    if done.returncode == 0:
        return {"ok": True, "seconds": round(time.time() - started, 1)}
    logger.info("signature update failed: exit %s %s", done.returncode, " ".join(text.split())[-160:])
    return {"ok": False, "reason": f"exit_{done.returncode}", "seconds": round(time.time() - started, 1)}


def threats(days: int = 90) -> list[dict]:
    """What Defender caught, newest first: name, when, the file, what was done."""
    found = _powershell(
        "$names=@{}; Get-MpThreat | ForEach-Object { $names[[string]$_.ThreatID]=$_.ThreatName }; "
        "@(Get-MpThreatDetection | ForEach-Object { [pscustomobject]@{id=[string]$_.ThreatID; "
        "name=$names[[string]$_.ThreatID]; when=$_.InitialDetectionTime; status=$_.ThreatStatusID; "
        "ok=$_.ActionSuccess; files=($_.Resources -join '; ')} }) | ConvertTo-Json -Compress -Depth 3",
        timeout=40) or []
    if isinstance(found, dict):
        found = [found]
    out = []
    for t in found if isinstance(found, list) else []:
        when = _when(t.get("when"))
        age = _days_since(when)
        if age is not None and age > days:
            continue
        files = [re.sub(r"^\w+:_?", "", f.strip()) for f in str(t.get("files") or "").split(";") if f.strip()]
        sid = int(t.get("status") or 0)
        out.append({"name": str(t.get("name") or "未知威脅"), "when": when, "files": files[:5],
                    "status": _STATUS.get(sid, f"狀態 {sid}"), "handled": bool(t.get("ok")) and sid in (2, 3, 4, 6, 103),
                    "allowed": sid == 5,
                    "guessed": str(t.get("name") or "").endswith("!ml"),
                    "in_backup": any("ShadowCopy" in f for f in files)})
    return sorted(out, key=lambda x: x["when"], reverse=True)


def scan_path(path: str, timeout: float = 900) -> dict:
    """Scan one file or folder now. Defender quarantines what it finds, as it does on its own."""
    exe = mpcmdrun()
    if exe is None:
        return {"ok": False, "reason": "defender_missing"}
    target = Path(path)
    if not target.exists():
        return {"ok": False, "reason": "not_found"}
    return _run([str(exe), "-Scan", "-ScanType", "3", "-File", str(target)], timeout)


def _run(args: list[str], timeout: float) -> dict:
    started = time.time()
    try:
        done = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "timeout", "seconds": round(time.time() - started)}
    except OSError as e:
        return {"ok": False, "reason": f"failed:{e}"}
    text = (done.stdout or b"").decode("utf-8", "replace") + (done.stderr or b"").decode("utf-8", "replace")
    m = re.search(r"found (\d+) threats?", text, re.I)
    clean = bool(re.search(r"found no threats", text, re.I))
    count = int(m.group(1)) if m else (0 if clean else None)
    if count is None and done.returncode == 2:
        count = 1                                          # MpCmdRun: 2 = threats found
    if count is None and done.returncode == 0 and re.search(r"scan finished", text, re.I):
        count = 0                                          # a quick / full scan says only this

    if count is None:
        tail = " ".join(text.split())[-200:]
        if re.search(r"0x80508023|not.{0,20}(?:enabled|running)|disabled", text, re.I):
            return {"ok": False, "reason": "defender_off", "detail": tail}
        return {"ok": False, "reason": f"exit_{done.returncode}", "detail": tail}
    return {"ok": True, "threats": count, "seconds": round(time.time() - started, 1)}


# --- scans that run longer than a turn ---------------------------------------------
_JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()


def start_scan(kind: str, path: str = "", on_done=None) -> dict:
    """quick / full / path scan in a thread; the same kind already running is joined."""
    exe = mpcmdrun()
    if exe is None:
        return {"ok": False, "reason": "defender_missing"}
    key = f"{kind}:{path}"
    with _LOCK:
        job = _JOBS.get(key)
        if job and not job["done"].is_set():
            return job
        args = {"quick": [str(exe), "-Scan", "-ScanType", "1"],
                "full": [str(exe), "-Scan", "-ScanType", "2"]}.get(kind) or \
            [str(exe), "-Scan", "-ScanType", "3", "-File", path]
        job = {"ok": True, "kind": kind, "path": path, "started": time.time(), "done": threading.Event(),
               "result": None}
        _JOBS[key] = job

    def run():
        job["result"] = _run(args, timeout=6 * 3600 if kind == "full" else 3600)
        job["done"].set()
        if on_done is not None:
            try:
                on_done(job)
            except Exception:  # noqa: BLE001 - a report never breaks the scan
                logger.exception("scan report failed")

    threading.Thread(target=run, name=f"defender-{kind}", daemon=True).start()
    return job


def from_internet(path: str) -> bool:
    """Windows marks a downloaded file (its Zone.Identifier stream says ZoneId=3 or 4)."""
    try:
        with open(f"{path}:Zone.Identifier", encoding="utf-8", errors="replace") as f:
            m = re.search(r"ZoneId\s*=\s*(\d)", f.read())
        return bool(m) and int(m.group(1)) >= 3
    except OSError:
        return False


# Kinds of file that run code when opened.
RISKY_SUFFIXES = {".exe", ".msi", ".msix", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf",
                  ".scr", ".com", ".pif", ".hta", ".lnk", ".jar", ".zip", ".rar", ".7z", ".iso", ".img",
                  ".docm", ".xlsm", ".pptm", ".dotm", ".xlam", ".apk", ".reg", ".cpl", ".dll"}


def check_before_opening(path: str, *, downloaded: bool = False) -> dict:
    """A file from the internet is scanned before it is opened (documents carry exploits too;
    one file takes ~0.05 s). {"scanned": bool, "threats": n}; a local file is left alone."""
    p = Path(path)
    if not available() or not p.is_file() or not (downloaded or from_internet(str(p))):
        return {"scanned": False}
    got = scan_path(str(p), timeout=120)
    if not got.get("ok"):
        return {"scanned": False, "reason": got.get("reason")}
    return {"scanned": True, "threats": got["threats"]}


# 「快速掃毒已完成…沒有發現任何威脅，電腦目前很安全」: a scan that found nothing says nothing
# about what it does not know. The fact stays; the clause that promises safety goes.
_SAFE_CLAUSE_RE = re.compile(r"(?:很|十分|非常|完全|絕對|相當)安全|是安全的|安全無虞|可以(?:放心|安心)|"
                             r"(?:電腦|系統|檔案|它)(?:目前|現在)?(?:很|是)?乾淨|沒有?中毒|沒有問題")


def soften_clean_claim(text: str) -> str:
    raw = text or ""
    if not _SAFE_CLAUSE_RE.search(raw):
        return raw
    out = []
    for clause in re.split(r"(?<=[，,。！？!?；;])", raw):
        if _SAFE_CLAUSE_RE.search(clause):
            end = clause[-1] if clause and clause[-1] in "。！？!?" else ""
            if out and end and out[-1] and out[-1][-1] in "，,；;":
                out[-1] = out[-1][:-1] + end              # the sentence still ends
            continue
        out.append(clause)
    kept = "".join(out).rstrip("，, ") or "掃描沒有發現威脅"
    if kept[-1] not in "。！？!?":
        kept += "。"
    return kept + "（掃毒沒找到東西不代表一定安全，新的手法防毒不一定認得。）"
