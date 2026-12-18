"""Named helpers (小幫手) - a standing job with a name, a duty and working hours, that
remembers its last runs and can hand over to another helper (app/routines/helpers.py)."""

from __future__ import annotations

from app.routines import helpers
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    return True


def _create(payload: dict) -> ToolResult:
    out = helpers.create(payload.get("name") or "", payload.get("duty") or "",
                         {"every": payload.get("every") or "day", "times": payload.get("times") or ["09:00"],
                          "weekday": payload.get("weekday") or 0, "day": payload.get("day") or 1},
                         handoff_to=payload.get("handoff_to") or "")
    if not out.get("ok"):
        return results.fail("helper_not_made", out["why"])
    h = out["helper"]
    missing = f"（「{h['handoff_to']}」還沒有，記得也建一個）" if h["handoff_to"] and not helpers.get(h["handoff_to"]) else ""
    return results.ok(f"好了，{helpers.describe(h)}。每次上工都會接著上次的進度做，做完跟你回報{missing}。"
                      "要它現在就先做一次也可以跟我說。",
                      {"helper": h}, executed=True, verified=bool(h["routine_ids"]),
                      verification_evidence=[f"routines_booked:{len(h['routine_ids'])}"])


def _list(payload: dict) -> ToolResult:
    hs = helpers.all_helpers()
    if not hs:
        return results.ok("目前沒有小幫手。", {"helpers": []}, executed=True, verified=True,
                          verification_evidence=["helpers_read:0"])
    lines = []
    for h in hs:
        last = (h.get("notes") or [])[-1:]
        tail = f"（上次：{last[0]['summary'][:60]}）" if last else "（還沒上工過）"
        lines.append(helpers.describe(h) + tail)
    return results.ok("你的小幫手：" + "；".join(lines), {"helpers": hs}, executed=True, verified=True,
                      verification_evidence=[f"helpers_read:{len(hs)}"])


def _remove(payload: dict) -> ToolResult:
    name = helpers.clean_name(payload.get("name") or "")
    if not helpers.remove(name):
        return results.fail("no_such_helper", f"沒有叫「{name}」的小幫手。")
    return results.ok(f"小幫手「{name}」已經停掉了，之後不會再上工。", {"name": name}, executed=True,
                      verified=helpers.get(name) is None, verification_evidence=["helper_removed"])


def _run_now(payload: dict) -> ToolResult:
    name = helpers.clean_name(payload.get("name") or "")
    if not helpers.run_now(name):
        return results.fail("no_such_helper", f"沒有叫「{name}」的小幫手。")
    return results.ok(f"小幫手「{name}」等這件事做完就會上工一次，做完跟你回報。", {"name": name},
                      executed=True, verified=True, verification_evidence=["helper_run_booked"])


def _wake(payload: dict) -> ToolResult:
    from app.system import wake_timer

    action = str(payload.get("action") or "status")
    if action == "on":
        wake_timer._set(wake_timer.SETTING, True)
        wake_timer._set(wake_timer._LAST, "")
        set_now = wake_timer.keep_up_to_date()
        if set_now is not None and not set_now.get("ok"):
            wake_timer._set(wake_timer.SETTING, False)
            return results.fail("wake_task_failed", "Windows 沒有讓我建立喚醒工作：" + set_now.get("why", ""))
        return results.ok(wake_timer.status_text(), {"enabled": True, "task": wake_timer.exists()},
                          executed=True, verified=set_now is None or wake_timer.exists(),
                          verification_evidence=["wake_task_present"] if wake_timer.exists() else [])
    if action == "off":
        wake_timer._set(wake_timer.SETTING, False)
        gone = wake_timer.clear()
        return results.ok("關掉了：電腦睡眠時不會再為了排好的工作被叫醒。", {"enabled": False},
                          executed=True, verified=gone, verification_evidence=["wake_task_removed"] if gone else [])
    return results.ok(wake_timer.status_text(), {"enabled": wake_timer.enabled(),
                                                 "allowed": wake_timer.wake_timers_allowed()},
                      executed=True, verified=True, verification_evidence=["wake_status_read"])


_NAME = {"type": "string", "description": "小幫手的名字，例如「信箱管家」"}

for spec in (
    ToolSpec(
        name="helper_create", capability_category="system", domain="system",
        description="建立（或改掉）一個有名字、有職責的小幫手：它會在固定時間自己上工，記得上次做到哪，"
                    "做完回報，也可以交棒給另一個小幫手。使用者說「幫我找一個每天…的助手／小幫手」"
                    "「讓一個助理專門負責…」時用。duty 寫清楚它每次要做什麼、做到什麼程度算完成；"
                    "every：day 每天、weekday 週一到五、week 每週（weekday 0=週一）、month 每月（day）；"
                    "times 上工時間（可以好幾個，例如 [\"09:00\",\"14:00\"]）；handoff_to 做完交給誰。",
        parameters_schema={"type": "object", "required": ["name", "duty"], "properties": {
            "name": _NAME, "duty": {"type": "string"},
            "every": {"type": "string", "enum": ["day", "weekday", "week", "month"]},
            "times": {"type": "array", "items": {"type": "string"}},
            "weekday": {"type": "integer"}, "day": {"type": "integer"},
            "handoff_to": {"type": "string"}}},
        handler=_create, capability=_available,
        payload_mapper=lambda a: {k: a.get(k) for k in ("name", "duty", "every", "times", "weekday", "day",
                                                        "handoff_to")},
        risk_level="medium", state=STABLE, has_integration_test=True),
    ToolSpec(
        name="helper_list", capability_category="system", domain="system",
        description="列出使用者的小幫手：名字、職責、上工時間、交棒對象、上次做了什麼。",
        parameters_schema={"type": "object", "properties": {}},
        handler=_list, capability=_available, payload_mapper=lambda a: {},
        risk_level="low", state=STABLE, has_integration_test=True),
    ToolSpec(
        name="helper_remove", capability_category="system", domain="system",
        description="停掉一個小幫手（之後不再上工）。",
        parameters_schema={"type": "object", "required": ["name"], "properties": {"name": _NAME}},
        handler=_remove, capability=_available, payload_mapper=lambda a: {"name": a.get("name")},
        risk_level="low", state=STABLE, has_integration_test=True),
    ToolSpec(
        name="helper_run_now", capability_category="system", domain="system",
        description="叫一個小幫手現在就上工一次（等目前這件事做完就開始，做完回報）。",
        parameters_schema={"type": "object", "required": ["name"], "properties": {"name": _NAME}},
        handler=_run_now, capability=_available, payload_mapper=lambda a: {"name": a.get("name")},
        risk_level="low", state=STABLE, has_integration_test=True),
    ToolSpec(
        name="wake_for_routines", capability_category="system", domain="system",
        description="讓電腦睡眠時，排好的例行工作或小幫手上工前兩分鐘被叫醒（Windows 排程工作，"
                    "action=on 會先問使用者）；off 關掉；status 看現在的狀態和 Windows 允不允許喚醒。"
                    "電腦完全關機時叫不醒，要照實說。",
        parameters_schema={"type": "object", "properties": {
            "action": {"type": "string", "enum": ["on", "off", "status"]}}},
        handler=_wake, capability=_available, payload_mapper=lambda a: {"action": a.get("action") or "status"},
        risk_level="medium", state=STABLE, has_integration_test=True),
):
    register(spec)
