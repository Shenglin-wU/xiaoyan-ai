"""通用化 §八/§九: real external commits need EXPLICIT live consent. Without it 小言
stays in Dry Run; a bare OK / 發布 is the per-task confirmation, NOT live consent."""

from __future__ import annotations

from app.safety import live_commit_consent as lcc


def test_explicit_phrase_is_consent():
    assert lcc.is_explicit_live_consent("我同意測試真實發布，內容可以公開") is True
    assert lcc.is_explicit_live_consent("我同意真實發布") is True


def test_agree_plus_public_combo():
    assert lcc.is_explicit_live_consent("可以，內容可以公開") is True


def test_bare_ok_or_publish_is_not_live_consent():
    for t in ("OK", "確定", "發布", "幫我發出去", "可以了"):
        assert lcc.is_explicit_live_consent(t) is False


def test_stored_setting_authorizes():
    assert lcc.is_live_commit_authorized(message="OK", stored_setting=True) is True
    assert lcc.is_live_commit_authorized(message="OK", stored_setting=False) is False
    assert lcc.is_live_commit_authorized(message="我同意測試真實發布，內容可以公開",
                                         stored_setting=False) is True
