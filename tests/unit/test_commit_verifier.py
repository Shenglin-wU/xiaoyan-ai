"""通用化 §四: pressing commit is not success. The verifier needs real evidence;
an unverifiable commit is partial (never faked); a login/CAPTCHA/2FA page after the
click is needs_user_attention. Site-agnostic."""

from __future__ import annotations

from app.browser import candidate_classifier as cc
from app.browser import commit_verifier as cv
from app.browser import site_profiles as sp


def _obs(*, classified=None, dialog=False, commit=False, elements=None, url="", title=""):
    classified = classified or []
    return {"classified": classified,
            "elements": (elements if elements is not None
                         else [{"label": c.get("label", "")} for c in classified]),
            "composer_dialog_visible": dialog, "commit_visible": commit,
            "url": url, "title": title}


def test_success_via_dialog_closed_and_button_gone():
    before = _obs(dialog=True, commit=True)
    after = _obs(dialog=False, commit=False)
    r = cv.verify(before, after, expected_text="端午節快樂", profile=sp.FACEBOOK)
    assert r["result"] == "success" and r["verified"] is True
    assert "composer_dialog_closed" in r["evidence"]
    assert "commit_button_disappeared" in r["evidence"]


def test_success_via_toast():
    before = _obs(dialog=True, commit=True)
    after = _obs(dialog=True, commit=True, elements=[{"label": "貼文已發布"}])
    r = cv.verify(before, after, profile=sp.FACEBOOK)
    assert r["result"] == "success" and "success_toast" in r["evidence"]


def test_unverifiable_is_partial_not_fake():
    before = _obs(dialog=True, commit=True)
    after = _obs(dialog=True, commit=True)            # nothing changed
    r = cv.verify(before, after, profile=sp.FACEBOOK)
    assert r["result"] == "partial" and r["verified"] is False
    assert r["reason"] == "commit_verification_failed"


def test_login_prompt_after_click_needs_user_attention():
    before = _obs(dialog=True, commit=True)
    after = _obs(elements=[{"label": "請先登入"}])
    r = cv.verify(before, after, profile=sp.FACEBOOK)
    assert r["result"] == "needs_user_attention" and r["reason"] == "login_required"


def test_content_in_non_editor_counts():
    posted = {"candidate_id": "feed", "semantic_type": cc.AD_OR_FEED,
              "label": "端午節快樂，闔家平安"}
    before = _obs(dialog=True, commit=True)
    after = _obs(classified=[posted], dialog=False, commit=False)
    r = cv.verify(before, after, expected_text="端午節快樂", profile=sp.FACEBOOK)
    assert r["verified"] is True and "content_in_non_editor" in r["evidence"]


def test_success_when_expected_content_appears_in_feed_elements():
    expected = "台灣房市警訊頻傳，最近房地產市場值得關注。"
    before = _obs(dialog=True, commit=True)
    after = _obs(
        classified=[{
            "candidate_id": "comment-box",
            "semantic_type": cc.EDITABLE_AREA,
            "label": "留言…",
        }],
        elements=[
            {"role": "textbox", "label": "留言…"},
            {"role": "article", "label": "王小明 " + expected + " #房市"},
        ],
        dialog=True,
        commit=True,
    )
    r = cv.verify(before, after, expected_text=expected, profile=sp.FACEBOOK)
    assert r["result"] == "success"
    assert "content_in_non_editor" in r["evidence"]
