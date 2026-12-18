"""小言 produced a file called 呢.png.

The user had asked for a 房市海報, been asked what to draw, answered, and then —
when nothing appeared — asked 「有動作嗎? 圖片呢?」. That question was read as a new
image request whose subject was the two characters after 「圖片」.

Two faults met. Any message containing 圖 counted as a request to draw one, and
the subject was whatever followed, with two characters enough to qualify. The
same extractor found nothing in 「幫我畫一隻在海邊的貓」, because every pattern
required the subject to be FOLLOWED by 圖 — so the real request had to be asked
about twice while the non-request produced a file.
"""

from __future__ import annotations

import pytest

from app.agent import image_assets
from app.agent.router import _extract_image_topic


@pytest.mark.parametrize("message", [
    "有動作嗎? 圖片呢?",
    "圖片呢?",
    "圖好了嗎?",
    "有圖嗎",
    "圖在哪",
])
def test_asking_about_a_picture_does_not_order_one(message):
    assert image_assets.asks_about_an_image(message) is True, message
    assert _extract_image_topic(message) == "", message


@pytest.mark.parametrize("message,topic", [
    ("幫我畫一隻在海邊的貓", "在海邊的貓"),
    ("幫我用gpt生成 房市海報", "房市海報"),
    ("幫我畫一張房市趨勢圖", "房市趨勢"),
    ("圖片主題：台北天際線", "台北天際線"),
])
def test_a_real_request_yields_what_was_asked_for(message, topic):
    assert image_assets.wants_image(message) is True, message
    assert _extract_image_topic(message) == topic


def test_a_request_phrased_as_a_question_is_still_a_request():
    assert image_assets.wants_image("可以幫我做一張圖嗎？") is True


@pytest.mark.parametrize("fragment", ["呢?", "了", "的", "嗎", "  ", "。"])
def test_particles_are_never_a_subject(fragment):
    from app.agent.router import _is_real_topic

    assert _is_real_topic(fragment) is False


def test_with_nothing_pending_the_question_produces_no_picture():
    """It asked where the picture was and got 呢.png. With nothing to illustrate,
    the image route declines and the question is answered like any other."""
    import uuid

    from app.agent import router

    conv = "img-status-" + uuid.uuid4().hex
    assert router._resolve_image_asset_request(conv, "有動作嗎? 圖片呢?") is None


def test_the_same_words_do_ask_for_a_picture_when_a_draft_is_waiting(monkeypatch):
    """「配圖呢」 after a draft IS a request for that draft's illustration — the
    words are identical, so only the task state can tell them apart."""
    import uuid

    from app.agent import router
    from app.db import database

    conv = "img-draft-" + uuid.uuid4().hex
    database.save_task_state(conv, {"draft_body": "一篇房市貼文", "draft_topic": "房地產"})
    made = {}
    monkeypatch.setattr(router.image_assets, "create_social_image",
                        lambda *a, **k: made.setdefault("topic", k.get("topic")) and None
                        or {"artifact_id": "a1", "prompt": "p"})

    env = router._resolve_image_asset_request(conv, "配圖呢")
    assert env is not None and made["topic"] == "房地產"
