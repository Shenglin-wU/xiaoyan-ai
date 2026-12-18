"""Gemini 原生生圖:解析 inline 圖、429/失敗優雅回 None(呼叫端回退本機 SVG)。urllib mock。"""
from __future__ import annotations

import base64

from app.agent.providers import image_gen


class _Resp:
    def __init__(self, status, payload=None):
        self.status_code = status
        self._p = payload or {}

    def json(self):
        return self._p


class _Client:
    def __init__(self, resp):
        self._resp = resp

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def post(self, url, json=None, headers=None):
        return self._resp


def _patch(monkeypatch, resp):
    from app.providers import http_client_factory
    monkeypatch.setattr(image_gen, "_api_key", lambda: "k-gem")
    monkeypatch.setattr(http_client_factory, "make_httpx_client", lambda timeout=0: _Client(resp))


def test_generate_png_parses_inline_image(monkeypatch):
    raw = b"\x89PNG\r\n_fake_image_bytes_"
    payload = {"candidates": [{"content": {"parts": [
        {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(raw).decode()}}]}}]}
    _patch(monkeypatch, _Resp(200, payload))
    out = image_gen.generate_png("台灣房市")
    assert out == raw


def test_generate_png_429_falls_back_to_none(monkeypatch):
    _patch(monkeypatch, _Resp(429, {"error": {"code": 429, "message": "quota"}}))
    assert image_gen.generate_png("台灣房市") is None


def test_generate_png_no_image_part_returns_none(monkeypatch):
    payload = {"candidates": [{"content": {"parts": [{"text": "只有文字沒圖"}]}}]}
    _patch(monkeypatch, _Resp(200, payload))
    assert image_gen.generate_png("x") is None


def test_available_requires_key(monkeypatch):
    monkeypatch.setattr(image_gen, "_api_key", lambda: "")
    assert image_gen.available() is False
    monkeypatch.setattr(image_gen, "_api_key", lambda: "k")
    assert image_gen.available() is True
