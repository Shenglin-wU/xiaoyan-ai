"""通用 Agent 核心 §五: the browser-state detector tells the brain whether it may type /
paste / click now — generically (FB Photo Viewer / Chrome prompt are acceptance cases,
not per-site patches)."""

from __future__ import annotations

from app.browser import browser_state_detector as bsd


def _obs(labels, **kw):
    return {"elements": [{"label": x} for x in labels], **kw}


def test_editor_focused_allows_typing_and_paste():
    s = bsd.classify(_obs([], composer_dialog_visible=True))
    assert s["state"] in (bsd.COMPOSER_OPEN, bsd.EDITOR_FOCUSED)
    assert s["can_type"] and s["can_paste"]


def test_photo_viewer_blocks_paste():
    s = bsd.classify(_obs(["離開相片", "下一張"]))
    assert s["state"] == bsd.PHOTO_VIEWER and s["can_paste"] is False


def test_photo_viewer_by_url():
    s = bsd.classify({"elements": [], "url": "https://www.facebook.com/photo/?fbid=1"})
    assert s["state"] == bsd.PHOTO_VIEWER


def test_permission_prompt_state():
    s = bsd.classify(_obs(["顯示通知", "允許", "封鎖"]))
    assert s["state"] == bsd.PERMISSION_PROMPT


def test_login_and_captcha_block():
    assert bsd.classify(_obs(["請先登入"]))["state"] == bsd.LOGIN
    cap = bsd.classify(_obs(["我不是機器人"]))
    assert cap["state"] == bsd.CAPTCHA and cap["can_click"] is False


def test_logged_in_composer_surface_is_not_misclassified_as_login():
    s = bsd.classify(_obs(["王小明，在想些什麼？", "通知", "朋友", "登入"]))
    assert s["state"] == bsd.FEED
    assert s["reason"] == "on_feed_no_editor"
    assert s["can_click"] is True


def test_feed_blocks_paste():
    s = bsd.classify(_obs(["留言", "讚", "分享"]))
    assert s["state"] == bsd.FEED and s["can_paste"] is False


def test_can_paste_helper():
    assert bsd.can_paste(_obs([], composer_dialog_visible=True)) is True
    assert bsd.can_paste(_obs(["離開相片"])) is False
