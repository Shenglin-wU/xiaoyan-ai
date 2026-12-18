"""通用 Web Agent §三: generic popup/overlay handler — safely dismiss low-risk
obstructions (cookie / announcement / overlay), but STOP (needs_user_attention) on
login / CAPTCHA / 2FA / high-risk consent / delete / publish confirmation. Site-agnostic."""

from __future__ import annotations

from app.browser import obstruction_detector as od


def _btn(label, point=(10, 10)):
    return {"label": label, "role": "button", "clickable_point": list(point)}


def test_cookie_banner_is_auto_dismissable():
    els = [{"label": "本網站使用 cookie 以提供服務", "role": "text"},
           _btn("接受全部")]
    d = od.detect(els)
    assert d["present"] and d["blocking"] and d["needs_user_attention"] is False
    assert od.COOKIE_CONSENT in d["obstructions"]
    assert d["dismiss_target"]["label"] == "接受全部"


def test_announcement_dismissed_with_got_it():
    els = [{"label": "系統公告：維護通知", "role": "text"}, _btn("我知道了")]
    d = od.detect(els)
    assert od.ANNOUNCEMENT in d["obstructions"]
    assert d["dismiss_target"]["label"] == "我知道了"


def test_feed_notification_and_close_button_is_not_obstruction():
    d = od.detect([
        {"label": "通知", "role": "button"},
        _btn("關閉"),
        {"label": "讚", "role": "button"},
    ])
    assert d["present"] is False
    assert d["dismiss_target"] is None


def test_generic_close_is_not_safe_dismiss_for_announcement():
    d = od.detect([
        {"label": "系統公告：維護通知", "role": "text"},
        _btn("關閉"),
    ])
    assert d["present"] is True
    assert d["needs_user_attention"] is True
    assert d["reason"] == "obstruction_no_safe_dismiss"
    assert d["dismiss_target"] is None


def test_login_captcha_2fa_need_user():
    assert od.detect([{"label": "請先登入"}])["reason"] == "login_required"
    assert od.detect([{"label": "我不是機器人"}])["reason"] == "captcha_detected"
    assert od.detect([{"label": "輸入驗證碼"}])["reason"] == "two_factor_required"
    for d in (od.detect([{"label": "請先登入"}]),):
        assert d["needs_user_attention"] is True


def test_high_risk_consent_and_confirmations_need_user():
    assert od.detect([{"label": "我已詳閱並同意法律聲明"}])["needs_user_attention"] is True
    assert od.detect([_btn("確定刪除")])["reason"] == "delete_confirmation"
    assert od.detect([_btn("確定發布")])["reason"] == "publish_confirmation"
    # a browser-chrome location prompt is now classified specifically (and, with no
    # Block button visible to auto-click, still needs the user).
    loc = od.detect([{"label": "允許存取你的位置"}])
    assert loc["obstruction_type"] == "location_permission"
    assert loc["needs_user_attention"] is True


def test_clean_page_has_no_obstruction():
    d = od.detect([{"label": "在想什麼？", "role": "button"}, {"label": "", "role": "textbox"}])
    assert d["present"] is False and d["blocking"] is False


def test_cookie_without_safe_button_needs_user():
    d = od.detect([{"label": "本網站使用 cookie", "role": "text"}])
    assert d["present"] and d["needs_user_attention"] is True
    assert d["reason"] == "obstruction_no_safe_dismiss"


def test_marketing_modal_close_button_is_auto_dismissable():
    d = od.detect([
        {"label": "AI接待首發！訂閱電子報", "role": "dialog"},
        {"label": "×", "role": "button", "clickable_point": [100, 50]},
    ])
    assert d["present"] is True
    assert d["needs_user_attention"] is False
    assert od.MODAL_POPUP in d["obstructions"]
    assert d["dismiss_target"]["label"] == "×"


def test_plain_feed_close_still_not_obstruction():
    d = od.detect([
        {"label": "一般貼文", "role": "article"},
        {"label": "×", "role": "button", "clickable_point": [100, 50]},
    ])
    assert d["present"] is False
    assert d["dismiss_target"] is None


def test_fb_video_photo_ui_not_mistaken_for_permission():
    """FB 首頁的直播/視訊/拍照/通話 UI 標籤含 相機/麥克風,但不是權限請求 — 不可誤判成
    『頁面要求授權』停下(使用者實測:打開FB 被卡)。真正的權限請求(完整片語)仍要攔。"""
    els = [{"label": "直播視訊", "role": "button"},
           {"label": "相機", "role": "button"},
           {"label": "麥克風", "role": "button"},
           {"label": "王小明，在想些什麼？", "role": "textbox"}]
    assert od.detect(els)["present"] is False, od.detect(els)
    # 真正的權限請求(完整片語)仍被攔(可能被更具體地分類成 microphone_permission)
    real = od.detect([{"label": "允許使用你的麥克風"}])
    assert real["present"] is True and real["needs_user_attention"] is True
