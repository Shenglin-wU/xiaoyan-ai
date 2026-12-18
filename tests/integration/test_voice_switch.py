"""voice_switch through the real executor, and the switch reaching the client.

「關閉你的麥克風接收」 matched no fixed phrasing; the model said it had stopped
listening, had nothing to flip, and the claim check had to take it back.
"""

from __future__ import annotations

from app.agent import executor, router, voice_control_intent
from app.tools import manifest, voice_switch


def _run(args):
    return executor.run_tool("voice_switch", args, confirmed=False)


def test_each_switch_is_carried_to_the_client():
    expected = {"listening_off": ("voice_input_action", "disable"),
                "listening_on": ("voice_input_action", "enable"),
                "replies_off": ("voice_output_action", "mute"),
                "replies_on": ("voice_output_action", "unmute")}
    for action, (key, value) in expected.items():
        r = _run({"action": action})
        assert r.success and r.executed and r.verified, action
        assert r.data == {key: value}
        step = {"tool": "voice_switch", "success": True,
                "verification_evidence": list(r.verification_evidence)}
        assert voice_switch.meta_from_steps([step]) == {key: value}
    # Standby is the client's switch too (「那我先退到背景待命休息」 with nothing pressed).
    r = _run({"action": "standby"})
    assert r.success and r.executed and r.verified
    step = {"tool": "voice_switch", "success": True,
            "verification_evidence": list(r.verification_evidence)}
    assert voice_switch.meta_from_steps([step]) == {"enter_standby": True}
    assert _run({"action": "reboot"}).error_type == "unknown_action"

    manifest.record([{"tool_name": "voice_switch",
                      "test_name": "test_each_switch_is_carried_to_the_client", "passed": True}])


def test_a_reply_after_the_switch_is_not_taken_back():
    r = _run({"action": "listening_off"})
    envelope = {"friendly_message": "好，我把麥克風接收關閉了。",
                "steps": [{"tool": "voice_switch", "success": True,
                           "verification_evidence": list(r.verification_evidence)}]}
    envelope.setdefault("meta", {}).update(voice_switch.meta_from_steps(envelope["steps"]))
    router._never_claim_a_switch_it_did_not_flip(envelope)
    assert envelope["meta"]["voice_input_action"] == "disable"
    assert "更正" not in envelope["friendly_message"]
    # Without the tool the claim is still corrected.
    bare = {"friendly_message": "好，我把麥克風接收關閉了。", "steps": []}
    router._never_claim_a_switch_it_did_not_flip(bare)
    assert "更正" in bare["friendly_message"]


def test_the_owners_wording_is_also_the_instant_route():
    assert voice_control_intent.classify("關閉你的麥克風接收") == voice_control_intent.DISABLE
    assert voice_control_intent.classify("把麥克風收音關掉") == voice_control_intent.DISABLE
