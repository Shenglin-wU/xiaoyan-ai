"""S2-4 safety: the checkpoint / anomaly detector that makes profile reading STOP.

The rule is absolute — the moment any security checkpoint / identity verification /
captcha / 2FA / account restriction appears, reading must stop. These tests pin the
zh-Hant + English signal families and the bias-toward-stopping behaviour. Pure.
"""

from __future__ import annotations

from app.browser import checkpoint_detector as cd


# ── clear pages keep reading ─────────────────────────────────────────────────
def test_normal_profile_is_not_a_checkpoint():
    r = cd.detect(url="https://www.facebook.com/me",
                  text="我的個人檔案 動態時報 今天天氣很好，吃了拉麵")
    assert r["checkpoint"] is False
    assert r["signal"] == ""


# ── URL gates stop ───────────────────────────────────────────────────────────
def test_checkpoint_url_stops():
    for u in ("https://www.facebook.com/checkpoint/?next",
              "https://www.facebook.com/recover/initiate",
              "https://www.facebook.com/login.php?next=...",
              "https://m.facebook.com/two_step_verification/"):
        r = cd.detect(url=u, text="任意內容")
        assert r["checkpoint"] is True, u
        assert r["signal"] == "url"


# ── Traditional-Chinese text gates stop ──────────────────────────────────────
def test_chinese_text_checkpoints_stop():
    for t in ("請完成安全檢查以繼續",
              "我們偵測到不尋常的活動，請確認是你本人",
              "請輸入驗證碼",
              "你的帳號被暫時限制",
              "為了保護你的帳號，請完成驗證"):
        r = cd.detect(url="https://www.facebook.com/me", text=t)
        assert r["checkpoint"] is True, t
        assert r["signal"] == "text"


# ── English text gates stop ──────────────────────────────────────────────────
def test_english_text_checkpoints_stop():
    for t in ("Security check required",
              "Please confirm your identity",
              "We noticed unusual activity on your account",
              "Enter the code we sent you",
              "Your account has been temporarily restricted"):
        r = cd.detect(url="https://www.facebook.com/me", text=t)
        assert r["checkpoint"] is True, t


def test_case_insensitive_english():
    r = cd.detect(url="x", text="CONFIRM YOUR IDENTITY to continue")
    assert r["checkpoint"] is True


def test_empty_inputs_are_clear_not_crash():
    assert cd.detect()["checkpoint"] is False
    assert cd.detect(url="", text="")["checkpoint"] is False
