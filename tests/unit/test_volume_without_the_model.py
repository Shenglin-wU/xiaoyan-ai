"""「音量調到15」 had no fixed route (installed log, 2026-11-20 22:27): a model round for a
switch, which met Google's spend-cap rate limit and changed nothing."""
from __future__ import annotations

import pytest

from app.agent import volume_intent as v


@pytest.mark.parametrize("said, parsed", [
    ("音量調到15", {"volume_percent": 15}),
    ("音量調到 15%", {"volume_percent": 15}),
    ("音量調到百分之十五", {"volume_percent": 15}),
    ("把音量調到15", {"volume_percent": 15}),
    ("音量幫我，調到15", {"volume_percent": 15}),
    ("音量15", {"volume_percent": 15}),
    ("音量調到十五趴", {"volume_percent": 15}),
    ("聲音調小一點", {"delta": -v.STEP}),
    ("大聲一點", {"delta": v.STEP}),
    ("靜音", {"muted": True}),
    ("取消靜音", {"muted": False}),
    ("聲音打開", {"muted": False}),
])
def test_a_volume_sentence_is_read(said, parsed):
    assert v.parse(said) == parsed


@pytest.mark.parametrize("said", [
    "音量多少？", "麥克風音量調到50", "把影片的聲音調小", "你講話小聲一點",
    "音量調到150", "幫我把音量調到30，然後播音樂", "把配樂調小聲一點",
])
def test_what_is_not_the_speaker_volume_goes_to_the_model(said):
    assert v.parse(said) is None


def test_a_step_needs_the_current_volume():
    assert v.arguments({"delta": 10}, 25) == {"volume_percent": 35, "muted": False}
    assert v.arguments({"delta": -10}, 5) == {"volume_percent": 0, "muted": False}
    assert v.arguments({"delta": 10}, None) is None


def test_the_router_sets_it_without_a_model_round(monkeypatch):
    from app.agent import executor, router
    from app.tools.results import ToolResult

    calls = []

    def run_tool(name, args, **k):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", executed=True, verified=True,
                          data={"after": {"device": "MP242", "volume_percent": 15, "muted": False}})

    monkeypatch.setattr(executor, "run_tool", run_tool)
    env = router._set_volume({"volume_percent": 15})
    assert calls == [("system_set_audio", {"volume_percent": 15, "muted": False})]
    assert env["friendly_message"] == "音量調到 15% 了。" and env["meta"]["tool_loop"] is False


def test_the_spend_cap_reply_does_not_say_the_key_is_off_until_next_month():
    from app.agent import router
    from app.agent.providers.gemini import SPEND_CAP_MESSAGE

    msg = router._provider_failed("spend_cap")["friendly_message"]
    assert msg == SPEND_CAP_MESSAGE and "到下個月" not in msg and "稍等" in msg
