"""learn_style_from_screen integration test (Gap 2 / C2 path 3).

Drives the tool through the executor against a FIXED post screenshot. The vision
provider is simulated (a real key + network is needed for live reading) so the
pipeline screenshot -> vision-read text -> extract_style -> save is verified
deterministically, and the manifest is recorded so the tool is exposed."""

from pathlib import Path

import pytest

from app.agent import executor, style_profile
from app.browser import vision_observer
from app.tools import manifest

_POSTS_JSON = (
    '{"posts":['
    '"今天又成交一間三房！😆 屋主超佛心 #房市 #成交",'
    '"週末帶看新案，景觀無敵 🏙️ 想看私訊我 #賞屋",'
    '"看房一定要看採光跟通風 ✨ 比裝潢重要 #買房筆記",'
    '"恭喜屋主交屋！🎉 謝謝信任 #房仲日常",'
    '"房市買氣回溫，自住客可以開始看了 😊 #房市分析"]}'
)


def _fixture_screenshot(tmp_path) -> str:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (800, 1000), "#ffffff")
    d = ImageDraw.Draw(img)
    d.text((20, 20), "我的個人頁（測試截圖）", fill="#000000")
    p = tmp_path / "profile_shot.png"
    img.save(p)
    return str(p)


def test_learn_style_from_screen_reads_and_extracts(monkeypatch, tmp_path):
    # Simulate a vision-capable provider reading the fixed screenshot.
    monkeypatch.setattr(vision_observer, "available",
                        lambda: {"available": True, "provider": "claude", "reason": "ok"})
    monkeypatch.setattr(vision_observer, "_vision_call", lambda b, m, p: _POSTS_JSON)

    style_profile.clear_profile()
    shot = _fixture_screenshot(tmp_path)
    r = executor.run_tool("learn_style_from_screen", {"image_path": shot}, confirmed=True)
    assert r.success and r.verified, f"{r.error_type}: {r.summary}"
    assert "vision_read_posts" in r.verification_evidence
    assert r.data["read_post_count"] == 5 and r.data["source"] == "vision"

    saved = style_profile.load_profile()
    assert saved and saved["sample_count"] == 5
    assert saved["uses_hashtags"] is True and saved["emoji_per_post"] > 0

    manifest.record([{"tool_name": "learn_style_from_screen",
                      "test_name": "test_learn_style_from_screen_reads_and_extracts",
                      "passed": True}])
    style_profile.clear_profile()


def test_learn_style_from_screen_honest_without_vision(monkeypatch, tmp_path):
    monkeypatch.setattr(vision_observer, "available",
                        lambda: {"available": False, "reason": "no_api_key"})
    shot = _fixture_screenshot(tmp_path)
    r = executor.run_tool("learn_style_from_screen", {"image_path": shot}, confirmed=True)
    # Specific reason now (no_api_key), NOT a generic needs_vision_model and NOT the
    # forbidden 'vision_unavailable' contract error.
    assert not r.success and r.error_type == "no_api_key"
    assert "金鑰" in (r.summary + r.error_message)
