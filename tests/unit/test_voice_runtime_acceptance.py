from app.voice import runtime


def test_auto_submit_uses_structural_gate_for_coherent_mandarin():
    result = runtime.should_auto_submit("你有聽到我說話嗎", 0.42)

    assert result == {"auto_submit": True, "reason": "ok"}


def test_auto_submit_still_blocks_low_confidence_fragment():
    result = runtime.should_auto_submit("時的", 0.42)

    assert result["auto_submit"] is False
    assert result["reason"] == "low_confidence"
