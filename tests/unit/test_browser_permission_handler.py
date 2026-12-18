"""通用 Web Agent §三: browser-level (Chrome/Edge) permission prompts. Notification +
location auto-block; camera/mic/download/unknown need the user. Site-agnostic."""

from __future__ import annotations

from app.browser import browser_prompt_classifier as bpc
from app.browser import browser_chrome_obstruction_detector as bcod
from app.browser import obstruction_detector as od


def _prompt(words):
    return [{"label": w, "role": "text"} for w in words[:-2]] + \
           [{"label": words[-2], "role": "button", "clickable_point": [5, 5]},
            {"label": words[-1], "role": "button", "clickable_point": [9, 9]}]


def test_notification_auto_blocks():
    els = _prompt(["lvr.land.moi.gov.tw 要求下列權限", "顯示通知", "允許", "封鎖"])
    c = bpc.classify(els)
    assert c["obstruction_type"] == bpc.NOTIFICATION
    assert c["safe_action"] == bpc.BLOCK
    assert c["action_button"]["label"] == "封鎖"
    assert c["requires_user_attention"] is False


def test_location_blocks_unless_task_needs_it():
    els = _prompt(["要求知道你的位置", "允許", "封鎖"])
    assert bpc.classify(els)["safe_action"] == bpc.BLOCK
    assert bpc.classify(els, task_needs_location=True)["safe_action"] == bpc.NEEDS_USER_ATTENTION


def test_camera_mic_need_user():
    assert bpc.classify(_prompt(["要使用你的相機", "允許", "封鎖"]))["safe_action"] == bpc.NEEDS_USER_ATTENTION
    assert bpc.classify(_prompt(["要使用你的麥克風", "允許", "封鎖"]))["safe_action"] == bpc.NEEDS_USER_ATTENTION


def test_never_clicks_allow():
    els = _prompt(["顯示通知", "允許", "封鎖"])
    btn = bpc.classify(els)["action_button"]
    assert btn["label"] != "允許"          # never the Allow button


def test_chrome_detector_facade():
    els = _prompt(["顯示通知", "允許", "封鎖"])
    d = bcod.detect(els)
    assert d["present"] and d["scope"] == "browser_chrome"
    assert d["action_taken"] == "block_notification"


def test_obstruction_detector_routes_browser_chrome_first():
    els = _prompt(["顯示通知", "允許", "封鎖"])
    d = od.detect(els)
    assert d["scope"] == "browser_chrome"
    assert d["needs_user_attention"] is False
    assert d["dismiss_target"]["label"] == "封鎖"   # auto-block, then resume


def test_camera_prompt_needs_user_via_obstruction_detector():
    els = _prompt(["要使用你的相機", "允許", "封鎖"])
    d = od.detect(els)
    assert d["scope"] == "browser_chrome" and d["needs_user_attention"] is True


def test_fb_content_with_xiangyao_yaoqiu_is_not_a_permission_prompt():
    """A normal FB page (compose/profile) whose text contains 「想要」「要求」 and has a 封鎖 button
    elsewhere must NOT be mis-classified as a browser permission prompt (使用者實測:發文卡在
    『頁面要求授權』). Real permission bubbles still match the typed lists + Allow/Block pair."""
    els = [
        {"label": "你想要分享什麼？", "role": "text"},
        {"label": "要求加好友", "role": "text"},
        {"label": "發佈", "role": "button"},
        {"label": "封鎖", "role": "button"},          # FB has 封鎖 (block a user) on the page
    ]
    c = bpc.classify(els)
    assert c["present"] is False, c          # NOT a permission prompt
    assert c["blocking"] is False


def test_real_notification_prompt_still_detected_after_narrowing():
    els = _prompt(["facebook.com 想要顯示通知", "顯示通知", "允許", "封鎖"])
    c = bpc.classify(els)
    assert c["obstruction_type"] == bpc.NOTIFICATION and c["safe_action"] == bpc.BLOCK
