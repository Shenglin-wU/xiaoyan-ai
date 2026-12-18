"""voice_switch — turn 小言's own listening or spoken replies on and off.

「關閉你的麥克風接收」 matched none of the fixed phrasings in voice_control_intent, so it
reached the model, which had no switch to flip: it answered 「我現在停止語音接收」 and
the claim check had to add that nothing was turned off. Every new wording was one
more regex. The model understands the wording; this gives it the switch.

The switch itself lives in the client that owns the microphone (the orb, or the web
page). The tool records the request on the turn; the router hands it to the client in
the reply's meta, exactly as the fixed route does, and the client applies it.
"""

from __future__ import annotations

import re

from app.agent import voice_control_intent as vci
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

# tool action -> (meta key, value the client acts on, what to tell the model)
ACTIONS = {
    "listening_off": ("voice_input_action", vci.DISABLE, "已送出：關閉語音常駐（不再收音）"),
    "listening_on": ("voice_input_action", vci.ENABLE, "已送出：開啟語音常駐（開始收音）"),
    "replies_off": ("voice_output_action", vci.MUTE, "已送出：語音回覆關閉，只用文字"),
    "replies_on": ("voice_output_action", vci.UNMUTE, "已送出：語音回覆開啟"),
    # 「再機休息」 (待機, misheard) reached the model, which answered 「那我先退到背景待命
    # 休息」 - and had nothing to press, so the orb went on listening and answering
    # (installed log, 2026-11-10). Standby is the client's too; this is its switch.
    "standby": ("enter_standby", "1", "已送出：進入待機（不出聲，叫名字才回來）"),
}


def _available() -> bool:
    return True


# Switching OFF needs a sentence that says so. 「去啊」 - said to a colleague a few minutes
# after 「快點關閉語音接收」 - was read by the model as that request again, and the
# microphone it had just been switched back on with went off; the owner could not be heard
# until he turned it on by hand (installed log, 2026-11-20 20:14).
_SAYS_VOICE_RE = re.compile(
    r"聽|收音|收聲|麥克風|mic|語音|聲音|出聲|說話|講話|念|唸|讀出|安靜|閉嘴|噓|待機|休息|退下|睡|"
    r"沒事了|不用了|靜音|錄音|接收|回覆|回話|別吵|吵|小聲|關掉你|關閉你|standby|mute|quiet", re.I)
_TURNS_SOMETHING_OFF = ("listening_off", "replies_off", "standby")


def _asked_for(action: str) -> bool:
    from app.agent import turn_context

    said = (turn_context.owner_text() or "").strip()
    return not said or action not in _TURNS_SOMETHING_OFF or bool(_SAYS_VOICE_RE.search(said))


def _switch(payload: dict) -> ToolResult:
    action = str(payload.get("action") or "")
    if action not in ACTIONS:
        return results.fail("unknown_action", "action 只能是 listening_off / listening_on / "
                                              "replies_off / replies_on / standby。")
    if not _asked_for(action):
        return results.fail("not_asked", "使用者這句話沒有提到收音、語音或待機，沒有切換。"
                                         "不要把較早的要求當成這句的意思；照這句本身回應，不清楚就問。")
    key, value, said = ACTIONS[action]
    return results.ok(said + "。對話球收到這次回覆就會切換。", {key: value},
                      executed=True, verified=True,
                      verification_evidence=[f"{key}:{value}"])


def _map(args: dict) -> dict:
    return {"action": str(args.get("action") or "").strip()}


def meta_from_steps(steps) -> dict:
    """The switch requests a turn's voice_switch steps made, as reply meta."""
    meta: dict = {}
    for step in steps or ():
        if str(step.get("tool") or "") != "voice_switch" or not step.get("success", True):
            continue
        for ev in step.get("verification_evidence") or ():
            key, _, value = str(ev).partition(":")
            if key in ("voice_input_action", "voice_output_action") and value:
                meta[key] = value
            elif key == "enter_standby" and value:
                meta[key] = True
    return meta


_SPECS = [
    ToolSpec(
        name="voice_switch",
        description=("切換小言自己的語音：listening_off 關閉語音常駐、不再收使用者的聲音"
                     "（麥克風接收、聆聽、語音輸入都是這個）；listening_on 打開；"
                     "replies_off 不再把回覆念出來、只用文字；replies_on 恢復念出來；"
                     "standby 進入待機（使用者叫你休息、待機、先退下、沒事了，之後叫名字才回來）。"
                     "使用者要你別聽、別收音、關麥克風、別出聲、去待機休息，就用這個真的切換，"
                     "不要只用說的。"),
        parameters_schema={"type": "object", "properties": {
            "action": {"type": "string", "enum": list(ACTIONS),
                       "description": "要切換的開關"}},
            "required": ["action"]},
        handler=_switch, capability=_available, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="system",
        capability_category="system",
    ),
]

for _spec in _SPECS:
    register(_spec)
