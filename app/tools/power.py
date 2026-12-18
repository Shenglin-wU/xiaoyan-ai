"""The computer's power and screen: shut down / restart / sleep / lock (now or later),
cancel a scheduled shutdown, and screen brightness.

「一小時後關機」 is one of the commonest things asked of a home computer and had no tool.
Shutting down and restarting ask first (safety: power); locking and cancelling do
not. Windows' own commands are used (shutdown.exe, LockWorkStation, the monitor's
WMI brightness), and the result is what Windows reports.
"""

from __future__ import annotations

import ctypes
import subprocess

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _available() -> bool:
    import sys

    return sys.platform == "win32"


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=30, creationflags=_NO_WINDOW)


def _power(payload: dict) -> ToolResult:
    action = str(payload.get("action") or "")
    minutes = max(0, int(payload.get("after_minutes") or 0))
    if action in ("shutdown", "restart"):
        flag = "/s" if action == "shutdown" else "/r"
        seconds = max(30, minutes * 60)            # never instant: the owner can still say 取消
        r = _run(["shutdown", flag, "/t", str(seconds)])
        if r.returncode != 0:
            text = (r.stderr or r.stdout or "").strip()
            if "1190" in text or "已排定" in text or "already" in text.lower():
                return results.fail("already_scheduled", "已經有一個關機或重開機排程了；要改時間先說「取消關機」。")
            return results.fail("power_failed", f"Windows 沒有接受這個指令：{text[:120]}")
        word = "關機" if action == "shutdown" else "重新開機"
        when = f"{minutes} 分鐘後" if minutes else "30 秒後"
        return results.ok(f"已排定{when}{word}；要取消就說「取消關機」。",
                          {"action": action, "after_seconds": seconds}, executed=True, verified=True,
                          verification_evidence=["shutdown_accepted"])
    if action == "cancel":
        r = _run(["shutdown", "/a"])
        if r.returncode != 0:
            return results.ok("目前沒有排定的關機或重開機，不用取消。", {"action": action, "had_schedule": False},
                              executed=True, verified=True)
        return results.ok("已取消排定的關機／重開機。", {"action": action, "had_schedule": True},
                          executed=True, verified=True, verification_evidence=["shutdown_aborted"])
    if action == "lock":
        ok = bool(ctypes.windll.user32.LockWorkStation())
        return ToolResult(success=ok, executed=ok, verified=ok, summary="已鎖定螢幕。" if ok else "鎖定沒有成功。",
                          data={"action": action})
    if action == "sleep":
        if minutes:
            return results.fail("not_supported", "睡眠沒辦法排時間；要的話我可以設提醒，或現在就讓電腦睡眠。")
        # SetSuspendState(hibernate=False, force=False, disableWakeEvents=False)
        ok = bool(ctypes.windll.powrprof.SetSuspendState(False, False, False))
        return ToolResult(success=ok, executed=ok, verified=False,
                          summary="電腦進入睡眠。" if ok else "Windows 沒有讓電腦睡眠（可能被設定或程式擋住）。",
                          data={"action": action})
    return results.fail("unknown_action", "要關機、重新開機、睡眠、鎖定，還是取消關機？")


def _brightness(payload: dict) -> ToolResult:
    level = payload.get("level")
    change = payload.get("change")
    get = _run(["powershell", "-NoProfile", "-Command",
                "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness"])
    current = (get.stdout or "").strip().splitlines()
    if get.returncode != 0 or not current or not current[0].strip().isdigit():
        return results.fail("brightness_unsupported",
                            "這台電腦的螢幕不能由 Windows 調亮度（桌機外接螢幕通常要用螢幕上的按鈕調）。")
    now = int(current[0])
    target = now
    if level is not None:
        target = int(level)
    elif change is not None:
        target = now + int(change)
    else:
        return results.ok(f"目前螢幕亮度 {now}%。", {"brightness": now}, executed=True, verified=True)
    target = max(5, min(100, target))
    _run(["powershell", "-NoProfile", "-Command",
          f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods)"
          f" | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1;Brightness={target}}}"])
    after = _run(["powershell", "-NoProfile", "-Command",
                  "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness"])
    read = (after.stdout or "").strip().splitlines()
    got = int(read[0]) if read and read[0].strip().isdigit() else None
    ok = got is not None and abs(got - target) <= 5
    return ToolResult(success=ok, executed=True, verified=ok,
                      summary=f"螢幕亮度已從 {now}% 調到 {got}%。" if ok else "調亮度沒有生效。",
                      data={"before": now, "after": got})


def _read_qr(payload: dict) -> ToolResult:
    from pathlib import Path

    import cv2
    import numpy as np
    from PIL import Image

    from app.files import workspace_policy

    src = Path(str(payload.get("path") or ""))
    if not workspace_policy.can_read(str(src)):
        from app.tools.file_work import _denied

        return _denied(str(src), "read")
    if not src.is_file():
        return results.fail("file_not_found", f"找不到這張圖片：{src}")
    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    except Exception:  # noqa: BLE001
        pass
    img = cv2.cvtColor(np.array(Image.open(src).convert("RGB")), cv2.COLOR_RGB2BGR)
    detector = cv2.QRCodeDetector()
    found: list[str] = []
    try:
        ok, decoded, _, _ = detector.detectAndDecodeMulti(img)
        found = [d for d in (decoded if ok else []) if d]
    except Exception:  # noqa: BLE001
        found = []
    if not found:
        text, _, _ = detector.detectAndDecode(img)
        found = [text] if text else []
    if not found:
        return results.fail("no_qr_found", "這張圖裡讀不到 QR Code（可能太小、太模糊或被遮住）。")
    return results.ok("讀到 QR Code 內容：" + "；".join(found), {"contents": found},
                      executed=True, verified=True, verification_evidence=[f"qr_decoded:{len(found)}"])


for _spec in (
    ToolSpec(
        name="system_power", capability_category="system",
        description="電腦電源：shutdown 關機、restart 重新開機（可用 after_minutes 排幾分鐘後，最少 30 秒）、"
                    "sleep 睡眠、lock 鎖定螢幕、cancel 取消已排定的關機。關機和重開機會先請使用者同意。"
                    "使用者只說「待機／休息」而沒提到電腦，是叫你自己待機：用 voice_switch 的 standby，"
                    "不是讓電腦睡眠；說「電腦待機／電腦睡眠／讓電腦休眠」才是這個工具的 sleep。",
        parameters_schema={"type": "object", "required": ["action"], "properties": {
            "action": {"type": "string", "enum": ["shutdown", "restart", "sleep", "lock", "cancel"]},
            "after_minutes": {"type": "integer", "description": "幾分鐘後執行（關機、重開機用）"}}},
        handler=_power, capability=_available,
        payload_mapper=lambda a: {"action": a.get("action"), "after_minutes": a.get("after_minutes")},
        risk_level="high", state=STABLE, has_integration_test=True, domain="system",
    ),
    ToolSpec(
        name="screen_brightness", capability_category="system",
        description="查看或調整筆電螢幕亮度：level 直接設定 5-100，或 change 加減（例如 -20 變暗）。"
                    "桌機外接螢幕通常不支援，會照實說。",
        parameters_schema={"type": "object", "properties": {
            "level": {"type": "integer", "description": "亮度 5-100"},
            "change": {"type": "integer", "description": "相對調整，例如 +20 或 -20"}}},
        handler=_brightness, capability=_available,
        payload_mapper=lambda a: {"level": a.get("level"), "change": a.get("change")},
        risk_level="low", state=STABLE, has_integration_test=True, domain="system",
    ),
    ToolSpec(
        name="read_qr_code", capability_category="file",
        description="讀出一張圖片（截圖、照片）裡的 QR Code 內容，例如網址、發票、Wi-Fi 設定。",
        parameters_schema={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "圖片完整路徑"}}},
        handler=_read_qr, capability=lambda: True, payload_mapper=lambda a: {"path": a.get("path")},
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
):
    register(_spec)
