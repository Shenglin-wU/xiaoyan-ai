"""Phase 3: social_image_asset is the first "tool-type, does not seize the computer"
skill. It wraps the existing local image renderer (router._resolve_image_asset_request)
with a skill precondition that mirrors the legacy guard EXACTLY (zero behaviour change).

The behaviour of the image render itself stays covered by test_image_gen /
test_sticker_composite; this file covers the skill wiring + the precondition
equivalence + mutual exclusivity with the other skills.
"""

from __future__ import annotations

import uuid

import pytest

from app.agent import image_assets, router
from app.agent.skills import registry as skill_registry
from app.agent.skills import social_image_asset as image_skill
from app.agent.skills import style_learning_from_paste as paste
from app.agent.skills import style_learning_from_profile as profile


@pytest.fixture(autouse=True)
def _registry():
    skill_registry._reset_for_tests(autoload=True)
    yield
    skill_registry._reset_for_tests(autoload=True)


def test_skill_registered_tool_type_tier2():
    spec = skill_registry.get("social_image_asset")
    assert spec is not None and spec.enabled
    assert spec.kind == "tool" and spec.tier == 2


# ── precondition EXACTLY mirrors the legacy _resolve_image_asset_request guard ──
_CORPUS = [
    "幫我配一張圖",
    "畫一張母親節的封面",
    "生成一張社群配圖",
    "幫我發一篇FB貼文配張圖",     # social-post-with-image -> NOT this skill (draft path)
    "幫我發一篇FB貼文",           # no image cue
    "學我這些貼文的風格",         # style learning
    "每天9點提醒我吃藥",          # routine
    "你好",
]


@pytest.mark.parametrize("msg", _CORPUS)
def test_eligibility_mirrors_legacy_guard(msg):
    legacy = image_assets.wants_image(msg) and not router._looks_like_social_post_request(msg)
    assert image_skill._eligible(msg, {}) is legacy


def test_direct_image_request_is_eligible():
    assert image_skill._eligible("幫我配一張圖", {}) is True


def test_social_post_with_image_goes_to_draft_not_image_skill():
    # a real "發一篇貼文配圖" is the draft path's job, not the image-only skill
    assert image_skill._eligible("幫我發一篇FB貼文配張圖", {}) is False


# ── mutual exclusivity with paste / profile (no intent fight) ────────────────
def test_image_request_excludes_paste_and_profile():
    msg = "幫我配一張圖"
    assert paste._eligible(msg, {}) is False
    assert profile._eligible(msg, {}) is False


def test_paste_blob_is_not_an_image_request():
    blob = "學習我的風格：\n\n今天看了一場很棒的電影真心推薦\n\n週末去爬山天氣超好心情很棒"
    assert paste._eligible(blob, {}) is True
    assert image_skill._eligible(blob, {}) is False


# ── end-to-end behaviour preserved: image-only request still renders locally ──
def test_handle_chat_image_only_still_renders_via_resolver():
    conv = "img_" + uuid.uuid4().hex
    # Was 「幫我配一張圖」, which names no subject: that yielded the topic 「一張」 and
    # drew a picture of a measure word. A subjectless request asks now, so this
    # covers the wiring with a request that actually says what to draw.
    env = router.handle_chat("幫我配一張社區外觀圖", conv)
    assert env["meta"]["reason"] == "local_image_generation"
    assert env.get("generated_image")
