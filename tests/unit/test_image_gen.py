"""Module A — real AI image generation with honest local fallback.

The contract dict shape MUST stay stable and a missing key MUST fall back rather
than error."""

from __future__ import annotations

from app.agent import image_assets
from app.agent.providers import image_gen

CONTRACT_KEYS = {"artifact_id", "name", "mime_type", "prompt", "local_path"}


def test_theme_classification():
    assert image_gen.classify_theme("房市趨勢分析") == "real_estate"
    assert image_gen.classify_theme("中秋節快樂") == "festival"
    assert image_gen.classify_theme("今天心情分享") == "general"


def test_build_prompt_has_negative_constraints():
    p = image_gen.build_visual_prompt("房市趨勢")  # no key -> deterministic fallback
    assert "no text" in p and "no watermark" in p and "no logo" in p


def test_unavailable_without_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr("app.security.keystore.get_api_key", lambda p: None)
    assert image_gen.available() is False
    # generate_png honestly returns None (never raises, never fakes bytes)
    assert image_gen.generate_png("房市") is None


def test_create_social_image_contract_and_fallback(monkeypatch):
    # Force the AI path off so we exercise the local fallback.
    monkeypatch.setattr(image_assets, "_ai_png", lambda topic: None)
    res = image_assets.create_social_image("modA-test", topic="房市趨勢", label="AI測試中")
    assert set(res) == CONTRACT_KEYS
    assert res["mime_type"] == "image/png"
    assert res["artifact_id"] and res["local_path"]


def test_create_social_image_uses_ai_when_available(monkeypatch):
    # A 1x1 PNG stand-in for the AI backend output.
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
           b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00"
           b"\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82")
    monkeypatch.setattr(image_assets, "_ai_png", lambda topic: png)
    res = image_assets.create_social_image("modA-ai", topic="房市趨勢")
    assert set(res) == CONTRACT_KEYS
    assert "AI 生成" in res["prompt"]
