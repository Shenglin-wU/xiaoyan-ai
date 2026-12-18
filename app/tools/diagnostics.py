"""system_check: look at this computer before advising on it.

「電腦沒聲音」 was answered with generic steps while the machine was muted, and
「印表機不能印」 with a web search while a job sat in the default printer's queue.
The tool reads; it changes nothing, so it is low risk.
"""

from __future__ import annotations

from app.system import diagnostics
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_AREA_NAMES = {"audio": "聲音", "printer": "印表機", "network": "網路", "storage": "硬碟空間",
               "performance": "效能", "power": "電源",
               "bluetooth": "藍牙"}


def _check(payload: dict) -> ToolResult:
    report = diagnostics.check(payload.get("areas") or [])
    read = [a for a, r in report["areas"].items() if r.get("available")]
    unread = {a: r.get("reason", "") for a, r in report["areas"].items() if not r.get("available")}
    if not read:
        return results.fail("system_check_unavailable",
                            "這次讀不到這台電腦的狀態。", data={"unreadable": unread})
    names = "、".join(_AREA_NAMES.get(a, a) for a in read)
    if report["findings"]:
        summary = f"檢查了{names}，發現：" + " ".join(report["findings"])
    else:
        summary = f"檢查了{names}，沒有看到明顯的問題。"
    return results.ok(summary, {**report, "unreadable": unread},
                      executed=True, verified=True,
                      verification_evidence=[f"read_{a}" for a in read])


def _map(args: dict) -> dict:
    areas = args.get("areas")
    if isinstance(areas, str):
        areas = [areas]
    return {"areas": [a for a in (areas or []) if a in diagnostics.AREAS]}


register(ToolSpec(
    name="system_check", capability_category="system",
    description="檢查這台電腦目前的實際狀態（唯讀，不會改任何設定）：聲音（音量、是否靜音、"
                "預設播放裝置）、印表機（離線、錯誤、佇列裡卡住的工作）、網路（有沒有連上、"
                "能不能上網、DNS）、硬碟剩餘空間、效能（記憶體、處理器、多久沒重開機、"
                "最吃記憶體的程式）、電源（電量、是否插電、省電模式）、藍牙（介面卡與裝置狀態）。使用者說電腦哪裡不對"
                "（沒聲音、不能印、上不了網、很慢、空間不夠、沒電）時，先用這個看實際狀況，"
                "再依結果建議或動手，不要只給通用步驟。",
    parameters_schema={"type": "object", "properties": {
        "areas": {"type": "array", "description": "要檢查哪些部分；不給就全部檢查",
                  "items": {"type": "string", "enum": list(diagnostics.AREAS)}}}},
    handler=_check, capability=diagnostics.available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))


def _set_audio(payload: dict) -> ToolResult:
    from app.system import core_audio

    if payload.get("muted") is None and payload.get("volume_percent") is None:
        return results.fail("missing_argument", "要說明是解除/開啟靜音，或要調到多少音量。")
    kind = payload.get("device") or "speaker"
    r = core_audio.set_output(muted=payload.get("muted"), volume_percent=payload.get("volume_percent"),
                              kind=kind)
    if "after" not in r:
        return results.fail(r.get("reason", "set_audio_failed"), "找不到可以調整的播放裝置。")
    after = r["after"]
    what = "麥克風" if kind == "microphone" else "喇叭"
    state = f"{what}靜音" if after.get("muted") else f"{what}有聲音，音量 {after.get('volume_percent')}%"
    if not r["ok"]:
        return results.ok(f"已送出調整，但讀回來的狀態是：{state}。", {"after": after},
                          executed=True, verified=False, verification_evidence=["readback_mismatch"])
    return results.ok(f"已調整「{after.get('device')}」，現在{state}。", {"after": after},
                      executed=True, verified=True, verification_evidence=["readback_match"])


def _map_set_audio(args: dict) -> dict:
    out: dict = {}
    if isinstance(args.get("muted"), bool):
        out["muted"] = args["muted"]
    if args.get("device") in ("speaker", "microphone"):
        out["device"] = args["device"]
    volume = args.get("volume_percent")
    if isinstance(volume, (int, float)) and not isinstance(volume, bool):
        out["volume_percent"] = max(0, min(100, int(volume)))
    return out


register(ToolSpec(
    name="system_set_audio", capability_category="system",
    description="調整這台電腦預設的喇叭或麥克風：解除或開啟靜音、把音量調到指定百分比。"
                "調整後會讀回確認。使用者說沒聲音、太小聲、太大聲、麥克風收不到音，或 system_check 發現靜音時用；麥克風的問題要設 device=microphone。",
    parameters_schema={"type": "object", "properties": {
        "muted": {"type": "boolean", "description": "false = 解除靜音；true = 靜音"},
        "volume_percent": {"type": "integer", "description": "音量 0 到 100"},
        "device": {"type": "string", "enum": ["speaker", "microphone"],
                   "description": "speaker = 喇叭/耳機（預設）；microphone = 麥克風"}}},
    handler=_set_audio, capability=diagnostics.available, payload_mapper=_map_set_audio,
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))


def _clear_queue(payload: dict) -> ToolResult:
    r = diagnostics.clear_print_queue(payload.get("printer", ""))
    if not r.get("ok"):
        if r.get("reason") == "printer_ambiguous":
            return results.fail("printer_ambiguous", "符合的印表機不只一台：" + "、".join(r["printers"]),
                                data={"printers": r["printers"]})
        return results.fail(r.get("reason", "clear_queue_failed"), "找不到這台印表機。",
                            data={"printers": r.get("printers", [])})
    if r["removed"] == 0:
        return results.ok(f"「{r['printer']}」的佇列本來就是空的。", r,
                          executed=True, verified=True, verification_evidence=["queue_empty"])
    verified = r["left"] == 0
    summary = (f"已清除「{r['printer']}」佇列裡的 {r['removed']} 個工作。" if verified else
               f"已要求清除「{r['printer']}」的 {r['removed']} 個工作，但還剩 {r['left']} 個。")
    return results.ok(summary, r, executed=True, verified=verified,
                      verification_evidence=["queue_empty_after"] if verified else ["jobs_remain"])


def _flush_dns(_payload: dict) -> ToolResult:
    r = diagnostics.flush_dns()
    if not r["ok"]:
        return results.fail("flush_dns_failed", "清除 DNS 快取沒有成功。", data=r)
    before, after = r.get("cache_before"), r.get("cache_after")
    verified = before is not None and after is not None and after <= before
    return results.ok("已清除這台電腦的 DNS 快取。", r, executed=True, verified=verified,
                      verification_evidence=["cache_count_dropped"] if verified else ["command_succeeded"])


def _map_printer(args: dict) -> dict:
    return {"printer": str(args.get("printer") or "").strip()}


def _map_none(_args: dict) -> dict:
    return {}


register(ToolSpec(
    name="printer_clear_queue", capability_category="system",
    description="取消某台印表機佇列裡所有還沒印出來的工作（會先請使用者同意，取消的工作不會印出）。"
                "system_check 發現有工作卡住、或使用者說印表機不能印時用。不給印表機名稱就是預設印表機。",
    parameters_schema={"type": "object", "properties": {
        "printer": {"type": "string", "description": "印表機名稱（可省略，代表預設印表機）"}}},
    handler=_clear_queue, capability=diagnostics.available, payload_mapper=_map_printer,
    risk_level="medium", state=STABLE, has_integration_test=True, domain="system",
))

register(ToolSpec(
    name="network_flush_dns", capability_category="system",
    description="清除這台電腦的 DNS 快取（網址解析的暫存）。system_check 發現 DNS 失敗，或網路有通"
                "但某些網站打不開時用。不需要系統管理員權限，也不會斷線。",
    parameters_schema={"type": "object", "properties": {}},
    handler=_flush_dns, capability=diagnostics.available, payload_mapper=_map_none,
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))
