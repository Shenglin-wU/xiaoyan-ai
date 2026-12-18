"""Gemini answers a wrong API key with HTTP 400 API_KEY_INVALID, and the probe
reported every status it did not list as 「ok」 — so a wrong key showed 正常."""
from __future__ import annotations

import json

import pytest

from app.providers import connectivity_probe, http_client_factory


class _Response:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self.text = json.dumps(body) if not isinstance(body, str) else body
        self._body = body

    def json(self):
        if isinstance(self._body, str):
            raise ValueError("not json")
        return self._body


class _Client:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, **kwargs):
        return self.response


def _probe(monkeypatch, status, body, provider="gemini"):
    monkeypatch.setattr(http_client_factory, "make_httpx_client",
                        lambda **kw: _Client(_Response(status, body)))
    return connectivity_probe.probe(provider, api_key="wrong-key-for-test")


GEMINI_INVALID_KEY = {"error": {
    "code": 400, "message": "API key not valid. Please pass a valid API key.",
    "status": "INVALID_ARGUMENT",
    "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo",
                 "reason": "API_KEY_INVALID", "domain": "googleapis.com"}]}}


def test_gemini_invalid_key_is_an_auth_error(monkeypatch):
    report = _probe(monkeypatch, 400, GEMINI_INVALID_KEY)
    assert report["status"] == "auth_error"
    assert report["error_type"] == "invalid_api_key"
    assert "wrong-key-for-test" not in repr(report)


@pytest.mark.parametrize("status", [400, 402, 404, 409, 422, 302])
def test_any_other_error_status_is_not_ok(monkeypatch, status):
    report = _probe(monkeypatch, status, "<html>nope</html>", provider="openai")
    assert report["status"] != "ok"
    assert report["http_status"] == status
    assert report.get("suggested_fix")


def test_success_is_still_ok(monkeypatch):
    assert _probe(monkeypatch, 200, {"models": []})["status"] == "ok"


def test_the_brain_label_is_not_normal_for_a_wrong_key():
    from app.providers import provider_health

    assert provider_health.brain_state({"gemini": "auth_error"})["code"] != "ok"
    assert provider_health.brain_state({"gemini": "request_error"})["code"] != "ok"
