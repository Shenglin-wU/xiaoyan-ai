import numpy as np
import threading
import time

import pytest

from app.voice.stt import relay_provider, runtime_state


@pytest.fixture(autouse=True)
def _relay_switched_on(monkeypatch):
    # These tests are about the relay itself; it is off unless switched on.
    monkeypatch.setenv("XIAOYAN_STT_RELAY", "1")


def test_the_relay_is_off_unless_switched_on(monkeypatch):
    monkeypatch.delenv("XIAOYAN_STT_RELAY", raising=False)
    assert relay_provider.relay_enabled() is False
    assert relay_provider.SpeechRelaySTT().available() is False


class _Response:
    status_code = 200
    headers = {}

    def json(self):
        return {"text": "幫我開 YouTube 播放 lo-fi 音樂。", "confidence": 0.88,
                "language": "zh-TW", "candidates": []}


class _Client:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def post(self, url, content=None, headers=None):
        self.url = url
        self.headers = headers
        return _Response()


def test_commercial_relay_uses_desktop_token_not_azure_key(monkeypatch):
    from app.orb import auth

    relay_provider._breaker.reset()
    client = _Client()
    monkeypatch.setattr(auth, "SITE", "https://twfzai.com")
    monkeypatch.setattr(auth, "stored_token", lambda: "desktop-session-token")
    monkeypatch.setattr(relay_provider.http_client_factory, "make_httpx_client",
                        lambda **kwargs: client)
    result = relay_provider.SpeechRelaySTT().transcribe(
        np.zeros(1600, dtype=np.float32), sample_rate=16000)
    assert result["ok"] is True
    assert result["route"] == "commercial_relay"
    assert client.url == "https://twfzai.com/api/desktop/stt/transcribe"
    assert client.headers["Authorization"] == "Bearer desktop-session-token"
    assert "Ocp-Apim-Subscription-Key" not in client.headers
    assert relay_provider.SpeechRelaySTT().capabilities()["availability_state"] == "available"


def test_relay_requires_authenticated_official_site(monkeypatch):
    from app.orb import auth

    monkeypatch.setattr(auth, "SITE", "https://untrusted.example")
    monkeypatch.setattr(auth, "stored_token", lambda: "token")
    assert relay_provider.SpeechRelaySTT().available() is False


def test_relay_inflight_request_is_cancellable(monkeypatch):
    from app.orb import auth

    class SlowClient(_Client):
        def close(self):
            self.closed = True

        def post(self, url, content=None, headers=None):
            time.sleep(1.0)
            return _Response()

    relay_provider._breaker.reset()
    client = SlowClient()
    monkeypatch.setattr(auth, "SITE", "https://twfzai.com")
    monkeypatch.setattr(auth, "stored_token", lambda: "desktop-session-token")
    monkeypatch.setattr(relay_provider.http_client_factory, "make_httpx_client",
                        lambda **kwargs: client)
    cancelled = threading.Event()
    threading.Timer(0.05, cancelled.set).start()
    started = time.perf_counter()
    result = relay_provider.SpeechRelaySTT().transcribe(
        np.zeros(1600, dtype=np.float32), cancel_event=cancelled)
    assert result["reason"] == "cancelled"
    assert time.perf_counter() - started < 0.4
    assert relay_provider._breaker.status()["failure_count"] == 0
    assert client.closed is True


def test_relay_diagnostics_distinguish_configuration_from_verified_availability(monkeypatch):
    from app.orb import auth

    class MissingResponse(_Response):
        status_code = 404

    class MissingClient(_Client):
        def post(self, url, content=None, headers=None):
            return MissingResponse()

    runtime_state.reset()
    relay_provider._breaker.reset()
    monkeypatch.setattr(auth, "SITE", "https://twfzai.com")
    monkeypatch.setattr(auth, "stored_token", lambda: "desktop-session-token")
    provider = relay_provider.SpeechRelaySTT()
    before = provider.capabilities()
    assert before["configured"] is True
    assert before["selectable"] is True
    assert before["available"] is False
    assert before["availability_state"] == "not_tested"

    monkeypatch.setattr(relay_provider.http_client_factory, "make_httpx_client",
                        lambda **kwargs: MissingClient())
    result = provider.transcribe(np.zeros(1600, dtype=np.float32), sample_rate=16000)
    after = provider.capabilities()
    assert result["reason"] == "relay_endpoint_missing"
    assert after["available"] is False
    assert after["availability_state"] == "unavailable"
    assert after["last_reason"] == "relay_endpoint_missing"


def test_relay_auth_failure_opens_circuit_until_token_changes(monkeypatch):
    from app.orb import auth

    class UnauthorizedResponse(_Response):
        status_code = 401

    class UnauthorizedClient(_Client):
        def post(self, url, content=None, headers=None):
            return UnauthorizedResponse()

    token = {"value": "expired-token"}
    relay_provider._breaker.reset()
    monkeypatch.setattr(auth, "SITE", "https://twfzai.com")
    monkeypatch.setattr(auth, "stored_token", lambda: token["value"])
    monkeypatch.setattr(relay_provider.http_client_factory, "make_httpx_client",
                        lambda **kwargs: UnauthorizedClient())
    provider = relay_provider.SpeechRelaySTT()

    failed = provider.transcribe(np.zeros(1600, dtype=np.float32), sample_rate=16000)
    assert failed["reason"] == "unauthorized"
    assert failed["route"] == "commercial_relay"
    assert provider.available() is False
    assert relay_provider._breaker.status()["state"] == "open"

    token["value"] = "fresh-token"
    assert provider.available() is True
    assert relay_provider._breaker.status()["state"] == "closed"


def test_relay_rate_limit_honors_retry_after_and_does_not_retry_next_utterance(monkeypatch):
    from app.orb import auth

    class LimitedResponse(_Response):
        status_code = 429
        headers = {"Retry-After": "37"}

    class LimitedClient(_Client):
        def post(self, url, content=None, headers=None):
            return LimitedResponse()

    relay_provider._breaker.reset()
    monkeypatch.setattr(auth, "SITE", "https://twfzai.com")
    monkeypatch.setattr(auth, "stored_token", lambda: "rate-limited-token")
    monkeypatch.setattr(relay_provider.http_client_factory, "make_httpx_client",
                        lambda **kwargs: LimitedClient())
    provider = relay_provider.SpeechRelaySTT()

    assert provider.transcribe(np.zeros(1600, dtype=np.float32))["reason"] == "rate_limited"
    assert provider.available() is False
    status = relay_provider._breaker.status()
    assert status["state"] == "open"
    assert 35.0 <= status["cooldown_remaining_s"] <= 37.0


def test_relay_maps_gateway_timeout_separately():
    assert relay_provider._http_reason(502) == "service_unavailable"
    assert relay_provider._http_reason(504) == "timeout"
