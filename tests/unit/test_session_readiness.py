"""通用化 §五/§七: precommit readiness names WHY a real commit can't proceed
(needs_user_attention), generically — locked screen / login / CAPTCHA / 2FA / disabled
button. Page blockers are detected from generic element labels, no per-site selector."""

from __future__ import annotations

from app.agent import session_readiness as sr


def test_locked_session_blocks():
    r = sr.precommit_check(elements=[], commit_button_enabled=True,
                           desktop_interactive=False)
    assert r["ready"] is False and r["reason"] == sr.BROWSER_LOCKED


def test_login_captcha_2fa_detected_from_labels():
    assert sr.precommit_check(elements=[{"label": "請先登入"}], desktop_interactive=True
                              )["reason"] == sr.LOGIN_REQUIRED
    assert sr.precommit_check(elements=[{"label": "我不是機器人"}], desktop_interactive=True
                              )["reason"] == sr.CAPTCHA_DETECTED
    assert sr.precommit_check(elements=[{"label": "兩步驟驗證"}], desktop_interactive=True
                              )["reason"] == sr.TWO_FACTOR_REQUIRED


def test_two_factor_takes_priority_over_login():
    els = [{"label": "請先登入"}, {"label": "輸入驗證碼"}]
    assert sr.precommit_check(elements=els, desktop_interactive=True
                             )["reason"] == sr.TWO_FACTOR_REQUIRED


def test_incidental_login_word_does_not_block_authenticated_surface():
    els = [
        {"label": "王小明，在想些什麼？"},
        {"label": "通知"},
        {"label": "朋友"},
        {"label": "登入"},
    ]
    assert sr.detect_page_blockers(els)["login_required"] is False
    assert sr.precommit_check(elements=els, desktop_interactive=True)["ready"] is True


def test_password_gate_still_blocks_even_with_other_surface_text():
    els = [{"label": "首頁"}, {"label": "輸入密碼"}]
    assert sr.precommit_check(elements=els, desktop_interactive=True
                             )["reason"] == sr.LOGIN_REQUIRED


def test_disabled_button_blocks_when_page_clean():
    r = sr.precommit_check(elements=[{"label": "在想什麼"}], commit_button_enabled=False,
                           desktop_interactive=True)
    assert r["ready"] is False and r["reason"] == sr.COMMIT_BUTTON_DISABLED


def test_ready_when_all_clear():
    r = sr.precommit_check(elements=[{"label": "發布"}], commit_button_enabled=True,
                           desktop_interactive=True)
    assert r["ready"] is True and r["reason"] == ""


def test_attention_message_is_honest_no_fake():
    for reason in (sr.BROWSER_LOCKED, sr.LOGIN_REQUIRED, sr.CAPTCHA_DETECTED,
                   sr.TWO_FACTOR_REQUIRED, sr.COMMIT_BUTTON_DISABLED,
                   sr.COMMIT_VERIFICATION_FAILED):
        m = sr.attention_message(reason)
        assert "沒有送出" in m or "沒有真的" in m or "不會假裝" in m
