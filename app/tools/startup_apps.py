"""Programs that start with Windows: list them, turn one off or back on.

「我的電腦開機很慢，哪些程式會開機自動執行」 opened the Settings page and told the owner
to switch things off themselves. The list comes from where Windows keeps it (the Run
keys and the Startup folders), and the on / off switch is the one Task Manager's
「啟動」 tab writes (Explorer\\StartupApproved), so it is reversible and nothing is
deleted. Entries of the whole machine need administrator rights and are said so.
"""

from __future__ import annotations

import os
import struct
import sys
import time
from pathlib import Path

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"


def _available() -> bool:
    return sys.platform == "win32"


def _approved_state(hive, sub: str, name: str):
    import winreg

    try:
        with winreg.OpenKey(hive, f"{_APPROVED}\\{sub}") as k:
            data, _ = winreg.QueryValueEx(k, name)
            return not (isinstance(data, bytes) and data[:1] in (b"\x03", b"\x01"))
    except OSError:
        return True


def list_entries() -> list[dict]:
    import winreg

    out: list[dict] = []
    for hive, scope in ((winreg.HKEY_CURRENT_USER, "user"), (winreg.HKEY_LOCAL_MACHINE, "machine")):
        try:
            with winreg.OpenKey(hive, _RUN) as k:
                for i in range(winreg.QueryInfoKey(k)[1]):
                    name, command, _ = winreg.EnumValue(k, i)
                    out.append({"name": name, "command": str(command)[:200], "scope": scope, "kind": "Run",
                                "enabled": _approved_state(hive, "Run", name)})
        except OSError:
            pass
    folders = ((Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup", "user"),
               (Path(os.environ.get("PROGRAMDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\StartUp", "machine"))
    for folder, scope in folders:
        if folder.is_dir():
            hive = winreg.HKEY_CURRENT_USER if scope == "user" else winreg.HKEY_LOCAL_MACHINE
            for item in folder.iterdir():
                if item.name.lower() == "desktop.ini":
                    continue
                out.append({"name": item.name, "command": str(item), "scope": scope, "kind": "StartupFolder",
                            "enabled": _approved_state(hive, "StartupFolder", item.name)})
    return out


def _set(entry: dict, enabled: bool) -> str:
    import winreg

    hive = winreg.HKEY_CURRENT_USER if entry["scope"] == "user" else winreg.HKEY_LOCAL_MACHINE
    sub = "Run" if entry["kind"] == "Run" else "StartupFolder"
    # The 12 bytes Task Manager writes: 02 = on, 03 = off, then the time it was changed.
    stamp = struct.pack("<Q", int((time.time() + 11644473600) * 10_000_000))
    value = (b"\x02" if enabled else b"\x03") + b"\x00\x00\x00" + stamp
    try:
        with winreg.CreateKeyEx(hive, f"{_APPROVED}\\{sub}", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, entry["name"], 0, winreg.REG_BINARY, value)
        return ""
    except PermissionError:
        return "needs_admin"
    except OSError as e:
        return f"failed:{e}"


def _startup(payload: dict) -> ToolResult:
    action = str(payload.get("action") or "list")
    entries = list_entries()
    if action == "list":
        on = [e for e in entries if e["enabled"]]
        off = [e for e in entries if not e["enabled"]]
        text = (f"開機會自動執行 {len(on)} 個：" + "、".join(e["name"] for e in on) if on else "沒有找到會開機自動執行的程式。")
        if off:
            text += f"；已關掉的 {len(off)} 個：" + "、".join(e["name"] for e in off)
        text += "（Microsoft Store 安裝的程式有些要在 Windows 設定裡調）"
        return results.ok(text, {"entries": entries}, executed=True, verified=True,
                          verification_evidence=[f"entries:{len(entries)}"])
    wanted = requested_names(payload)
    if not wanted:
        return results.fail("missing_name", "要關掉（或打開）哪一個？")
    targets, unknown, unclear = resolve(entries, wanted, all_matching=bool(payload.get("all_matching")))
    if not targets:
        if unclear:
            return results.fail("ambiguous", "符合的有：" + "、".join(unclear) + "，是哪一個？"
                                "（全部都要的話一次放進 names，或設 all_matching）")
        return results.fail("not_found", "開機自動執行的清單裡沒有「" + "、".join(unknown) + "」。",
                            data={"names": [e["name"] for e in entries]})
    enable = action == "enable"
    word = "打開" if enable else "關掉"
    done, admin, failed = [], [], []
    for entry in targets:
        why = _set(entry, enable)
        if why == "needs_admin":
            admin.append(entry["name"])
        elif why:
            failed.append(entry["name"])
        else:
            done.append(entry)
    after = {(e["name"], e["kind"]): e for e in list_entries()}
    verified = [e["name"] for e in done if after.get((e["name"], e["kind"]), {}).get("enabled") == enable]
    unchanged = [e["name"] for e in done if e["name"] not in verified]
    parts = []
    if verified:
        parts.append(f"已{word} {len(verified)} 個的開機自動執行：" + "、".join(verified)
                     + "（下次開機生效；要改回來說一聲就好）")
    if admin:
        parts.append("這幾個是整台電腦共用的，要系統管理員權限才能改：" + "、".join(admin)
                     + "（可以在工作管理員的「啟動應用程式」分頁按右鍵停用）")
    if failed or unchanged:
        parts.append("沒有改成功：" + "、".join(failed + unchanged))
    if unknown:
        parts.append("清單裡沒有：" + "、".join(unknown))
    if unclear:
        parts.append("名字對到好幾個、這次沒動：" + "、".join(unclear))
    ok = bool(verified) and not (failed or unchanged)
    reason = "" if ok else ("needs_admin" if admin and not verified else "change_failed")
    return ToolResult(success=ok, executed=True, verified=bool(verified),
                      summary="；".join(parts) + "。", error_type=reason,
                      data={"changed": verified, "needs_admin": admin, "failed": failed + unchanged,
                            "not_found": unknown, "enabled": enable})


def requested_names(payload: dict) -> list[str]:
    names = payload.get("names") if isinstance(payload.get("names"), list) else []
    out = [str(n).strip() for n in names if str(n).strip()]
    single = str(payload.get("name") or "").strip()
    if single and single not in out:
        out.append(single)
    return out


def resolve(entries: list[dict], wanted: list[str], *, all_matching: bool = False):
    """The entries meant by each name: the exact one, else the only partial match, else -
    with all_matching - every partial match. Returns (entries, names not found, unclear)."""
    picked: list[dict] = []
    unknown: list[str] = []
    unclear: list[str] = []
    for name in wanted:
        low = name.lower()
        exact = [e for e in entries if e["name"].lower() == low]
        found = exact or [e for e in entries if low in e["name"].lower()]
        if not found:
            unknown.append(name)
        elif len(found) > 1 and not exact and not all_matching:
            unclear.extend(e["name"] for e in found)
        else:
            for e in found:
                if all(e is not p for p in picked):
                    picked.append(e)
    return picked, unknown, unclear


def change_summary(params: dict) -> str:
    """The confirmation names what will change: 「關掉這 3 個的開機自動執行：A、B、C」.
    It had been the tool's own description, the same words every time, so the owner
    answered 「繼續」 three times to one identical question (2026-11-05)."""
    word = "打開" if str(params.get("action") or "") == "enable" else "關掉"
    wanted = requested_names(params)
    try:
        targets, _, _ = resolve(list_entries(), wanted, all_matching=bool(params.get("all_matching")))
        names = [e["name"] for e in targets] or wanted
    except Exception:  # noqa: BLE001 - the question still names what was asked
        names = wanted
    shown = "、".join(names[:8]) + (f" 等 {len(names)} 個" if len(names) > 8 else "")
    return (f"{word}{'這 ' + str(len(names)) + ' 個' if len(names) > 1 else ''}開機自動執行的程式："
            f"{shown or '（沒有指定）'}（不會刪掉程式，下次開機生效，隨時可以改回來）")


register(ToolSpec(
    name="startup_apps", capability_category="system",
    description="開機自動執行的程式：list 列出（含已關掉的）、disable 關掉、enable 打開。"
                "跟工作管理員「啟動」分頁同一個開關，可以隨時改回來，不會刪掉程式。開機慢時先 list 再建議關哪些。"
                "要關好幾個時一次全部放進 names（用 list 列出的完整名稱），主人只會被問一次；"
                "名稱有共同開頭的一整組（例如好幾個 MicrosoftEdgeAutoLaunch_…）用那段開頭加 all_matching=true。",
    parameters_schema={"type": "object", "properties": {
        "action": {"type": "string", "enum": ["list", "disable", "enable"]},
        "names": {"type": "array", "items": {"type": "string"},
                  "description": "要關掉／打開的程式名稱，一次可以很多個"},
        "name": {"type": "string", "description": "只改一個時的程式名稱"},
        "all_matching": {"type": "boolean",
                         "description": "true 時，名稱裡含有這段字的全部都改"}}},
    handler=_startup, capability=_available,
    payload_mapper=lambda a: {"action": a.get("action") or "list", "name": a.get("name") or "",
                              "names": a.get("names") if isinstance(a.get("names"), list) else [],
                              "all_matching": bool(a.get("all_matching"))},
    risk_level="medium", state=STABLE, has_integration_test=True, domain="system",
))
