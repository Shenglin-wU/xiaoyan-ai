"""Social site profiles are data adapters only: they provide semantic hints for the
generic composer classifier, not site-specific selectors or flows."""

from __future__ import annotations

from app.browser import candidate_classifier as cc
from app.browser import site_profiles as sp


def test_instagram_profile_classifies_create_and_caption():
    profile = sp.get_profile(platform="instagram")
    trigger = cc.classify_candidate(role="button", label="建立", profile=profile)
    caption = cc.classify_candidate(role="textbox", label="撰寫說明", profile=profile)
    commit = cc.classify_candidate(role="button", label="分享", profile=profile)
    assert trigger["semantic_type"] == cc.COMPOSER_TRIGGER
    assert caption["semantic_type"] == cc.EDITABLE_AREA
    assert commit["semantic_type"] == cc.COMMIT_ACTION


def test_threads_and_x_profiles_resolve_by_platform():
    assert sp.get_profile(platform="threads").platform == "threads"
    assert sp.get_profile(platform="twitter").platform == "twitter"
    th = cc.classify_candidate(role="button", label="開始串文",
                               profile=sp.get_profile(platform="threads"))
    x = cc.classify_candidate(role="textbox", label="發生什麼事？",
                              profile=sp.get_profile(platform="twitter"))
    assert th["semantic_type"] == cc.COMPOSER_TRIGGER
    assert x["semantic_type"] == cc.EDITABLE_AREA
