"""Unit tests for the Channel Selector (§7)."""

from app.agent import channel_selector as cs


def test_research_prefers_official_then_web_then_dom():
    out = cs.select({"intent": "research"})
    chans = [c["channel"] for c in out["ranked"]]
    assert chans[0] == cs.OFFICIAL_API
    assert chans.index(cs.OFFICIAL_API) < chans.index(cs.WEB_RESEARCH) < chans.index(cs.BROWSER_DOM)


def test_open_app_prefers_desktop_local_over_browser():
    out = cs.select({"intent": "open_app"})
    assert out["primary"] in (cs.LOCAL_API, cs.DESKTOP_UIA)
    assert cs.BROWSER_DOM not in [c["channel"] for c in out["ranked"]]


def test_file_op_uses_local_api():
    out = cs.select({"intent": "organize"})
    assert out["primary"] == cs.LOCAL_API


def test_human_operation_uses_visible_computer_channels_not_research():
    out = cs.select({"intent": "social_post"})
    chans = [c["channel"] for c in out["ranked"]]
    assert chans == [cs.BROWSER_DOM, cs.DESKTOP_UIA, cs.VISION, cs.COORDINATES]
    assert cs.WEB_RESEARCH not in chans


def test_human_operation_detected_from_task_type_even_when_intent_is_generic():
    out = cs.select({"intent": "general", "task_type": "social_post"})
    chans = [c["channel"] for c in out["ranked"]]
    assert chans[:2] == [cs.BROWSER_DOM, cs.DESKTOP_UIA]
    assert cs.WEB_RESEARCH not in chans


def test_unknown_intent_gets_safe_generic_set_ladder_ordered():
    out = cs.select({"intent": "???"})
    chans = [c["channel"] for c in out["ranked"]]
    # ladder order: web_research before browser_dom before local? no — ladder puts
    # local_api first globally, so any local in the set sorts ahead
    assert chans == [c for c in cs.LADDER if c in chans]


def test_principles_present():
    out = cs.select({"intent": "play_media"})
    assert any("不要先模擬滑鼠" in p for p in out["principles"])
    assert any("單一網站" in p for p in out["principles"])
