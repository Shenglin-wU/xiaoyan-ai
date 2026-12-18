"""Phase 2: tier-2 (post-understanding) task skills are registered and their
eligibility mirrors the legacy interceptor guards. Execution stays in the router
(_resolve_style_learning / _resolve_fast_draft_preview); these tests cover the
skill-spec eligibility used to gate those in-place checks.

Behaviour preservation of the underlying flows is covered by the existing
draft-preview / style-learning suites (unchanged).
"""

from __future__ import annotations

import pytest

from app.agent import publish_intent, router
from app.agent.skills import registry as skill_registry


@pytest.fixture(autouse=True)
def _real_registry():
    skill_registry._reset_for_tests(autoload=True)
    yield
    skill_registry._reset_for_tests(autoload=True)


def test_tier2_skills_registered_with_kind():
    profile = skill_registry.get("style_learning_from_profile")
    draft = skill_registry.get("social_draft_preview")
    assert profile is not None and profile.enabled and profile.kind == "operation"
    assert draft is not None and draft.enabled and draft.kind == "tool"


# --- style_learning_from_profile eligibility == _looks_like_style_learning_request --

def test_profile_eligible_matches_legacy_guard():
    msg = "去FB學我的發文習慣"
    assert router._looks_like_style_learning_request(msg) is True
    assert router._task_skill_eligible("style_learning_from_profile", msg, {}, object())


def test_profile_not_eligible_for_non_style_message():
    msg = "幫我寫一篇貼文"
    assert router._looks_like_style_learning_request(msg) is False
    assert not router._task_skill_eligible("style_learning_from_profile", msg, {}, object())


# --- social_draft_preview eligibility mirrors the _resolve_fast_draft_preview guard --

def _draft_u():
    return {"content_task_level": publish_intent.PREVIEW,
            "requested_actions": ["compose", "show_preview"]}


def test_draft_eligible_with_preview_understanding_and_provider():
    assert router._task_skill_eligible("social_draft_preview", "x", _draft_u(), object())


def test_draft_not_eligible_without_provider():
    assert not router._task_skill_eligible("social_draft_preview", "x", _draft_u(), None)


def test_draft_not_eligible_without_show_preview():
    u = {"content_task_level": publish_intent.PREVIEW, "requested_actions": ["compose"]}
    assert not router._task_skill_eligible("social_draft_preview", "x", u, object())


def test_draft_not_eligible_when_publish_requested():
    u = {"content_task_level": publish_intent.PREVIEW,
         "requested_actions": ["compose", "show_preview", "publish"]}
    assert not router._task_skill_eligible("social_draft_preview", "x", u, object())


def test_draft_not_eligible_for_wrong_level():
    u = {"content_task_level": "research_only", "requested_actions": ["show_preview"]}
    assert not router._task_skill_eligible("social_draft_preview", "x", u, object())


# --- learn EXISTING posts vs produce NEW content: exclude a paste from social_draft (root C) --

# a single-block paste of existing posts whose content has draft words (發文/文案);
# even if the understanding looks like a preview-draft, this is learning, not drafting.
_PASTE_BLOB = (
    "請學習我的文章風格 做房仲，每天最花時間的是帶看，"
    "我做了一套房仲AI助手幫同業省時間，雲端一鍵發文、物調表自動生成、傳單快速製作，"
    "歡迎同業一起使用看看，真正厲害的房仲懂得善用工具把服務做得更好")


def test_draft_excludes_a_pasted_posts_style_learning_request():
    from app.agent.skills import style_learning_from_paste as paste
    # the blob IS a paste-style-learning request...
    assert paste._eligible(_PASTE_BLOB, {}) is True
    # ...so social_draft is NOT eligible even with a preview-draft understanding
    assert not router._task_skill_eligible("social_draft_preview", _PASTE_BLOB, _draft_u(), object())


def test_draft_still_eligible_for_genuine_new_post_request():
    # producing NEW content (no pasted body) stays eligible — the fix is narrow
    assert router._task_skill_eligible(
        "social_draft_preview", "幫我寫一篇FB貼文先給我看", _draft_u(), object())
