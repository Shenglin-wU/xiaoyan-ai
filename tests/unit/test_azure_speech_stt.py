from __future__ import annotations

import numpy as np
import pytest
import threading
import time

from app.voice.stt import azure_provider


class _Response:
    def __init__(self, status_code=200):
        self.status_code = status_code

    def json(self):
        return {
            "RecognitionStatus": "Success",
            "DisplayText": "幫我開 YouTube。",
            "NBest": [
                {"Display": "幫我開 YouTube。", "Confidence": 0.81},
                {"Display": "幫我開啟 YouTube。", "Confidence": 0.72},
            ],
        }


class _Client:
    def __init__(self, response=None, error=None):
        self.response = response or _Response()
        self.error = error
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def post(self, url, content=None, headers=None):
        self.calls.append((url, content, headers))
        if self.error:
            raise self.error
        return self.response


@pytest.fixture(autouse=True)
def _configured(monkeypatch):
    azure_provider._breaker.reset()
    monkeypatch.setattr(azure_provider, "internal_byok_enabled", lambda: True)
    monkeypatch.setattr(azure_provider, "get_key", lambda: "credential-manager-key")
    monkeypatch.setattr(azure_provider, "get_region", lambda: "eastasia")


def test_dedicated_provider_returns_punctuated_nbest_with_confidence(monkeypatch):
    client = _Client()
    monkeypatch.setattr(azure_provider.http_client_factory, "make_httpx_client",
                        lambda **kwargs: client)
    result = azure_provider.AzureSpeechSTT().transcribe(
        np.zeros(1600, dtype=np.float32), sample_rate=16000)
    assert result["ok"] is True
    assert len(result["candidates"]) == 2
    assert result["candidates"][0]["confidence"] == 0.81
    assert "language=zh-TW" in client.calls[0][0]
    assert client.calls[0][2]["Ocp-Apim-Subscription-Key"] == "credential-manager-key"


@pytest.mark.parametrize(("status", "reason"), [
    (401, "unauthorized"), (403, "forbidden"), (429, "rate_limited"),
    (500, "service_unavailable"),
])
def test_azure_classifies_http_failures(monkeypatch, status, reason):
    client = _Client(_Response(status))
    monkeypatch.setattr(azure_provider.http_client_factory, "make_httpx_client",
                        lambda **kwargs: client)
    result = azure_provider.AzureSpeechSTT().transcribe(
        np.zeros(1600, dtype=np.float32), sample_rate=16000)
    assert result["ok"] is False
    assert result["reason"] == reason


def test_azure_timeout_opens_circuit_after_two_failures(monkeypatch):
    client = _Client(error=TimeoutError("slow"))
    monkeypatch.setattr(azure_provider.http_client_factory, "make_httpx_client",
                        lambda **kwargs: client)
    provider = azure_provider.AzureSpeechSTT()
    assert provider.transcribe(np.zeros(1600, dtype=np.float32))["reason"] == "timeout"
    assert provider.transcribe(np.zeros(1600, dtype=np.float32))["reason"] == "timeout"
    assert provider.available() is False
    assert provider.transcribe(np.zeros(1600, dtype=np.float32))["reason"] == "circuit_open"


def test_untrusted_endpoint_is_refused(monkeypatch):
    monkeypatch.setenv("XIAOYAN_AZURE_SPEECH_ENDPOINT", "https://evil.example/stt")
    assert azure_provider.AzureSpeechSTT().available() is False


def test_direct_azure_is_disabled_outside_internal_byok(monkeypatch):
    monkeypatch.setattr(azure_provider, "internal_byok_enabled", lambda: False)
    assert azure_provider.AzureSpeechSTT().available() is False


def test_azure_inflight_request_is_cancellable(monkeypatch):
    class SlowClient(_Client):
        def close(self):
            self.closed = True

        def post(self, url, content=None, headers=None):
            time.sleep(1.0)
            return _Response()

    client = SlowClient()
    monkeypatch.setattr(azure_provider.http_client_factory, "make_httpx_client",
                        lambda **kwargs: client)
    cancelled = threading.Event()
    threading.Timer(0.05, cancelled.set).start()
    started = time.perf_counter()
    result = azure_provider.AzureSpeechSTT().transcribe(
        np.zeros(1600, dtype=np.float32), cancel_event=cancelled)
    assert result["reason"] == "cancelled"
    assert time.perf_counter() - started < 0.4
    assert azure_provider._breaker.status()["failure_count"] == 0
    assert client.closed is True
