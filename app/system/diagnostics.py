"""Read-only checks of this computer's own state, for troubleshooting.

「電腦沒聲音」 was answered with four generic steps while this machine was, at that
moment, muted. 「印表機不能印」 got a web search and a checklist while the default
printer had a job stuck in its queue. 小言 could search for how to fix a computer
and could not look at the one it runs on.

Each area reports what it actually read. When it cannot read something it says so
(`available=False` + reason) rather than guessing. Reading is separate from the
findings, which are pure and tested offline.

Nothing here changes a setting. Document names in the print queue are not read;
only how many jobs are waiting on which printer.
"""

from __future__ import annotations

import ctypes
import json
import shutil
import socket
import subprocess
import sys
from ctypes import wintypes
from typing import Any

AREAS = ("audio", "printer", "network", "storage", "performance", "power", "bluetooth")
_NO_WINDOW = 0x08000000


def available() -> bool:
    return sys.platform == "win32"


def _ps_json(script: str, timeout: float = 20.0) -> Any:
    """Run a PowerShell snippet whose last output is JSON; return it parsed."""
    prefix = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "$ProgressPreference='SilentlyContinue'; ")
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-Command", prefix + script],
        capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0 or not out:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace").strip()[:200] or "no_output")
    return json.loads(out)


def _as_list(value: Any) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


# ---------------------------------------------------------------- audio
_MIC_CONSENT = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"


def _mic_allowed_for_apps() -> bool | None:
    """Windows privacy 「允許應用程式存取麥克風」. None when it cannot be read."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _MIC_CONSENT) as key:
            return str(winreg.QueryValueEx(key, "Value")[0]).lower() != "deny"
    except OSError:
        return None


def _read_audio() -> dict[str, Any]:
    from app.system import core_audio

    reading = core_audio.default_output()
    try:
        mic = core_audio.default_input()
        mic["apps_allowed"] = _mic_allowed_for_apps()
    except Exception as exc:  # noqa: BLE001 - the speaker reading stands on its own
        mic = {"available": False, "reason": f"{type(exc).__name__}: {str(exc)[:120]}"}
    reading["microphone"] = mic
    return reading


def audio_findings(r: dict[str, Any]) -> list[str]:
    if not r.get("available"):
        return []
    found = []
    if not r.get("device"):
        found.append("找不到預設的播放裝置（喇叭或耳機可能沒接上或被停用）。")
    # 「系統目前是靜音」 was read as the microphone being muted too, and 「麥克風沒聲音」
    # was told the whole system was muted. Each finding names its device.
    elif r.get("muted"):
        found.append("喇叭／耳機（播放聲音）目前是靜音。")
    elif (r.get("volume_percent") or 0) <= 3:
        found.append(f"喇叭／耳機的音量只有 {r.get('volume_percent')}%。")
    mic = r.get("microphone") or {}
    if mic.get("available"):
        if not mic.get("device"):
            found.append("找不到預設的麥克風（可能沒接上或被停用）。")
        elif mic.get("muted"):
            found.append("麥克風目前是靜音。")
        elif (mic.get("volume_percent") or 0) <= 3:
            found.append(f"麥克風音量只有 {mic.get('volume_percent')}%。")
        if mic.get("apps_allowed") is False:
            found.append("Windows 的隱私設定不允許應用程式使用麥克風。")
    return found


# ---------------------------------------------------------------- printer
_PRINTER_STATUS = {1: "其他", 2: "未知", 3: "待機", 4: "列印中", 5: "暖機中",
                   6: "已停止", 7: "離線"}
_PRINTER_ERROR = {3: "紙快用完", 4: "沒有紙", 5: "碳粉/墨水快用完", 6: "沒有碳粉/墨水",
                  7: "機蓋沒關", 8: "卡紙", 9: "離線", 10: "需要維修", 11: "出紙槽滿了"}
_VIRTUAL_PRINTERS = ("pdf", "xps", "onenote", "fax", "傳真")


def _read_printers() -> dict[str, Any]:
    printers = _as_list(_ps_json(
        "ConvertTo-Json -Compress -InputObject @(Get-CimInstance Win32_Printer | "
        "Select-Object Name,Default,WorkOffline,PrinterStatus,DetectedErrorState)"))
    jobs = _as_list(_ps_json(
        "ConvertTo-Json -Compress -InputObject @(Get-CimInstance Win32_PrintJob | "
        "Select-Object Name,JobStatus)"))
    waiting: dict[str, int] = {}
    for job in jobs:
        # Win32_PrintJob.Name is 「<printer>, <job id>」; the document name is not read.
        printer = str((job or {}).get("Name") or "").rsplit(",", 1)[0].strip()
        waiting[printer] = waiting.get(printer, 0) + 1
    rows = []
    for p in printers:
        name = str(p.get("Name") or "")
        rows.append({
            "name": name, "default": bool(p.get("Default")),
            "offline": bool(p.get("WorkOffline")) or p.get("PrinterStatus") == 7,
            "status": _PRINTER_STATUS.get(p.get("PrinterStatus"), "未知"),
            "error": _PRINTER_ERROR.get(p.get("DetectedErrorState"), ""),
            "jobs_waiting": waiting.get(name, 0),
            "virtual": any(v in name.lower() for v in _VIRTUAL_PRINTERS),
        })
    return {"available": True, "printers": rows}


def printer_findings(r: dict[str, Any]) -> list[str]:
    if not r.get("available"):
        return []
    real = [p for p in r.get("printers") or [] if not p.get("virtual")]
    if not real:
        return ["這台電腦沒有安裝任何實體印表機。"]
    found = []
    default = next((p for p in r["printers"] if p.get("default")), None)
    if default is None:
        found.append("沒有設定預設印表機。")
    elif default.get("virtual"):
        found.append(f"預設印表機是「{default['name']}」，它不是真的印表機，列印會變成存檔。")
    for p in real:
        if p.get("offline"):
            found.append(f"印表機「{p['name']}」離線。")
        if p.get("error"):
            found.append(f"印表機「{p['name']}」回報：{p['error']}。")
        if p.get("jobs_waiting"):
            found.append(f"印表機「{p['name']}」佇列裡有 {p['jobs_waiting']} 個工作還沒印出來。")
    return found


# ---------------------------------------------------------------- network
_CONNECTIVITY = {0: "沒有連線", 1: "沒有流量", 2: "只連到子網路", 3: "只連到區域網路",
                 4: "可以上網"}


def _can_reach(host: str, port: int = 443, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _read_network() -> dict[str, Any]:
    adapters = _as_list(_ps_json(
        "ConvertTo-Json -Compress -InputObject @(Get-NetAdapter | Where-Object Status -eq 'Up' | "
        "Select-Object Name,InterfaceDescription,LinkSpeed,MediaType)"))
    profiles = _as_list(_ps_json(
        "ConvertTo-Json -Compress -InputObject @(Get-NetConnectionProfile | "
        "Select-Object InterfaceAlias,IPv4Connectivity)"))
    try:
        socket.getaddrinfo("www.google.com", 443)
        dns_ok = True
    except OSError:
        dns_ok = False
    return {
        "available": True,
        "adapters": [{"name": a.get("Name"), "description": a.get("InterfaceDescription"),
                      "speed": a.get("LinkSpeed"),
                      "wifi": "802.11" in str(a.get("MediaType") or "")} for a in adapters],
        "connectivity": [{"adapter": p.get("InterfaceAlias"),
                          "state": _CONNECTIVITY.get(p.get("IPv4Connectivity"), "未知")}
                         for p in profiles],
        "internet_reachable": _can_reach("1.1.1.1") or _can_reach("8.8.8.8"),
        "dns_ok": dns_ok,
    }


def network_findings(r: dict[str, Any]) -> list[str]:
    if not r.get("available"):
        return []
    if not r.get("adapters"):
        return ["沒有任何網路介面是連線狀態（網路線沒插、Wi-Fi 沒連上，或網卡被停用）。"]
    found = []
    if not r.get("internet_reachable"):
        found.append("有連到網路，但連不到外面的網際網路。")
    elif not r.get("dns_ok"):
        found.append("連得到網際網路，但網址解析（DNS）失敗，所以網站打不開。")
    return found


# ---------------------------------------------------------------- storage
_GIB = 1024 ** 3


def _gib(nbytes: int | float) -> float:
    """Bytes as Windows shows them: File Explorer and Task Manager label 1024³ bytes
    「GB」. Dividing by 10⁹ called a 465 GB drive 500 GB and a nearly full disk less full
    than the owner could see it was."""
    return round(float(nbytes or 0) / _GIB, 1)


def _read_storage() -> dict[str, Any]:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetLogicalDrives.restype = wintypes.DWORD
    kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetDriveTypeW.restype = wintypes.UINT
    mask = kernel32.GetLogicalDrives()
    drives = []
    for i in range(26):
        if not mask & (1 << i):
            continue
        root = chr(65 + i) + ":\\"
        if kernel32.GetDriveTypeW(root) != 3:  # DRIVE_FIXED
            continue
        try:
            usage = shutil.disk_usage(root)
        except OSError:
            continue
        drives.append({"drive": chr(65 + i), "total_gb": _gib(usage.total),
                       "free_gb": _gib(usage.free),
                       "free_percent": round(usage.free * 100 / usage.total) if usage.total else 0})
    return {"available": True, "drives": drives}


def storage_findings(r: dict[str, Any]) -> list[str]:
    found = []
    for d in r.get("drives") or []:
        if d.get("free_percent", 100) < 10 or d.get("free_gb", 999) < 5:
            found.append(f"{d['drive']} 槽只剩 {d['free_gb']} GB（{d['free_percent']}%）。")
    return found


# ---------------------------------------------------------------- performance
class _MemoryStatus(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


_TOP_PROCESSES_PS = (
    "$c = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average; "
    "$p = @(Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 5 "
    "@{n='name';e={$_.ProcessName}}, @{n='memory_mb';e={[int]($_.WorkingSet64/1MB)}}); "
    "ConvertTo-Json -Compress -InputObject @{cpu=$c; top=$p}"
)


def _read_performance() -> dict[str, Any]:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(_MemoryStatus)
    kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    uptime_days = round(kernel32.GetTickCount64() / 86_400_000, 1)
    data = _ps_json(_TOP_PROCESSES_PS)
    return {"available": True, "memory_used_percent": int(status.dwMemoryLoad),
            "memory_total_gb": _gib(status.ullTotalPhys),
            "cpu_percent": data.get("cpu"), "uptime_days": uptime_days,
            "top_memory": _as_list(data.get("top"))}


def performance_findings(r: dict[str, Any]) -> list[str]:
    if not r.get("available"):
        return []
    found = []
    if (r.get("memory_used_percent") or 0) >= 85:
        found.append(f"記憶體用了 {r['memory_used_percent']}%，快不夠用了。")
    if (r.get("cpu_percent") or 0) >= 85:
        found.append(f"處理器正忙（{r['cpu_percent']}%）。")
    if (r.get("uptime_days") or 0) >= 7:
        found.append(f"電腦已經 {int(r['uptime_days'])} 天沒有重新開機。")
    return found


# ---------------------------------------------------------------- power
class _PowerStatus(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]


def _read_power() -> dict[str, Any]:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    status = _PowerStatus()
    if not kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return {"available": False, "reason": "power_status_unreadable"}
    # BatteryFlag 128 = no system battery, 255 = unknown.
    has_battery = not (status.BatteryFlag & 128) and status.BatteryFlag != 255
    return {"available": True, "has_battery": has_battery,
            "plugged_in": status.ACLineStatus == 1,
            "battery_percent": status.BatteryLifePercent if has_battery else None,
            "power_saver": bool(status.SystemStatusFlag)}


def power_findings(r: dict[str, Any]) -> list[str]:
    if not r.get("available") or not r.get("has_battery"):
        return []
    found = []
    if not r.get("plugged_in") and (r.get("battery_percent") or 100) <= 20:
        found.append(f"電池只剩 {r['battery_percent']}%，而且沒有插電。")
    if r.get("power_saver"):
        found.append("省電模式開著，效能會被壓低。")
    return found


# ---------------------------------------------------------------- bluetooth
def _read_bluetooth() -> dict[str, Any]:
    devices = _as_list(_ps_json(
        "ConvertTo-Json -Compress -InputObject @(Get-PnpDevice -Class Bluetooth "
        "-ErrorAction SilentlyContinue | Select-Object FriendlyName,Status,Present)"))
    # Present=False is a device paired once and not here now; it says nothing is wrong.
    return {"available": True,
            "devices": [{"name": d.get("FriendlyName"), "status": d.get("Status")}
                        for d in devices if d.get("Present")]}


def bluetooth_findings(r: dict[str, Any]) -> list[str]:
    if not r.get("available"):
        return []
    devices = r.get("devices") or []
    if not devices:
        return ["這台電腦看不到任何藍牙介面卡（沒有藍牙，或被停用了）。"]
    return [f"藍牙裝置「{d.get('name')}」狀態異常（{d.get('status')}）。"
            for d in devices if str(d.get("status") or "") in ("Error", "Degraded")]


# ---------------------------------------------------------------- fixes
def _ps_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def clear_print_queue(printer: str = "") -> dict[str, Any]:
    """Cancel every job waiting on one printer, then count what is left.

    The name is matched against the printers this machine actually has and only
    that name reaches PowerShell. No printer named means the default printer.
    """
    printers = _as_list(_ps_json(
        "ConvertTo-Json -Compress -InputObject @(Get-CimInstance Win32_Printer | "
        "Select-Object Name,Default)"))
    names = [str(p.get("Name") or "") for p in printers]
    if printer:
        target = next((n for n in names if n == printer), None)
        if target is None:
            close = [n for n in names if printer.lower() in n.lower()]
            if len(close) > 1:
                return {"ok": False, "reason": "printer_ambiguous", "printers": close}
            target = close[0] if close else None
    else:
        target = next((str(p.get("Name")) for p in printers if p.get("Default")), None)
    if not target:
        return {"ok": False, "reason": "printer_not_found", "printers": names}
    q = _ps_quote(target)
    r = _ps_json(
        "$j = @(Get-PrintJob -PrinterName " + q + "); "
        "$j | Remove-PrintJob -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 700; "
        "ConvertTo-Json -Compress -InputObject @{removed=$j.Count; "
        "left=@(Get-PrintJob -PrinterName " + q + ").Count}")
    return {"ok": True, "printer": target, "removed": int(r.get("removed") or 0),
            "left": int(r.get("left") or 0)}


def _dns_cache_count() -> int | None:
    try:
        return int(_ps_json("ConvertTo-Json -InputObject "
                            "@(Get-DnsClientCache -ErrorAction SilentlyContinue).Count"))
    except Exception:  # noqa: BLE001 - the count is evidence, not the action
        return None


def flush_dns() -> dict[str, Any]:
    """Empty the DNS resolver cache. Needs no administrator rights."""
    before = _dns_cache_count()
    proc = subprocess.run(["ipconfig", "/flushdns"], capture_output=True, timeout=15,
                          creationflags=_NO_WINDOW)
    after = _dns_cache_count()
    return {"ok": proc.returncode == 0, "cache_before": before, "cache_after": after}


_READERS = {"audio": _read_audio, "printer": _read_printers, "network": _read_network,
            "storage": _read_storage, "performance": _read_performance, "power": _read_power,
            "bluetooth": _read_bluetooth}
_FINDINGS = {"audio": audio_findings, "printer": printer_findings, "network": network_findings,
             "storage": storage_findings, "performance": performance_findings,
             "power": power_findings, "bluetooth": bluetooth_findings}


def check(areas: list[str] | tuple[str, ...]) -> dict[str, Any]:
    """Read each requested area; one that cannot be read says why."""
    wanted = [a for a in (areas or AREAS) if a in _READERS] or list(AREAS)
    report: dict[str, Any] = {}
    findings: list[str] = []
    for area in wanted:
        try:
            reading = _READERS[area]()
        except Exception as exc:  # noqa: BLE001 - one unreadable area must not hide the rest
            reading = {"available": False, "reason": f"{type(exc).__name__}: {str(exc)[:120]}"}
        reading["findings"] = _FINDINGS[area](reading) if reading.get("available") else []
        findings += reading["findings"]
        report[area] = reading
    return {"areas": report, "findings": findings}
