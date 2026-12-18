"""賈維斯化 §二: provider connectivity classification + brain-state labels."""

from __future__ import annotations

from app.providers import connectivity_probe, provider_health


class _Response:
    def __init__(self, status_code):
        self.status_code = status_code


class _Transport:
    def __init__(self, result, seen):
        self.result = result
        self.seen = seen

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url, **kwargs):
        self.seen.append((url, kwargs))
        if isinstance(self.result, Exception):
            raise self.result
        return _Response(self.result)


def _probe_openrouter(monkeypatch, result, key="private-test-key"):
    from app.providers import http_client_factory

    seen = []
    monkeypatch.setattr(
        http_client_factory,
        "make_httpx_client",
        lambda **kwargs: _Transport(result, seen),
    )
    report = connectivity_probe.probe("openrouter", api_key=key)
    return report, seen


def test_missing_key_is_not_failure():
    d = connectivity_probe.probe("claude", api_key=None)
    assert d["status"] == "missing_key"


def test_openrouter_transport_statuses_and_secret_safety(monkeypatch):
    for status, expected in (
        (200, "ok"), (401, "auth_error"), (429, "rate_limited"),
        (500, "network_error"),
    ):
        report, seen = _probe_openrouter(monkeypatch, status)
        assert report["status"] == expected
        assert seen[0][0] == "https://openrouter.ai/api/v1/models"
        assert seen[0][1]["headers"]["Authorization"] == "Bearer private-test-key"
        assert "private-test-key" not in seen[0][0]
        assert "private-test-key" not in repr(report)


def test_openrouter_timeout_tls_and_missing_key(monkeypatch):
    import httpx

    timeout, _ = _probe_openrouter(monkeypatch, httpx.ReadTimeout("private-test-key"))
    tls, _ = _probe_openrouter(
        monkeypatch,
        httpx.ConnectError("CERTIFICATE_VERIFY_FAILED private-test-key"),
    )
    missing = connectivity_probe.probe("openrouter", api_key=None)

    assert timeout["status"] == "network_error"
    assert tls["status"] == "tls_error"
    assert missing["status"] == "missing_key"
    assert "private-test-key" not in repr(timeout)
    assert "private-test-key" not in repr(tls)


def test_tls_error_classified(monkeypatch):
    import httpx
    from app.providers import http_client_factory

    class _C:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def get(self, *a, **k):
            raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")
    monkeypatch.setattr(http_client_factory, "make_httpx_client", lambda **k: _C())
    d = connectivity_probe.probe("claude", api_key="sk-test")
    assert d["status"] == "tls_error" and d["error_type"] == "certificate_error"
    assert "suggested_fix" in d


def test_auth_error_classified(monkeypatch):
    from app.providers import http_client_factory

    class _R: status_code = 401
    class _C:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def get(self, *a, **k): return _R()
    monkeypatch.setattr(http_client_factory, "make_httpx_client", lambda **k: _C())
    d = connectivity_probe.probe("openai", api_key="bad")
    assert d["status"] == "auth_error"


def test_brain_state_labels():
    assert provider_health.brain_state({"claude": "ok"})["code"] == "ok"
    assert provider_health.brain_state({"claude": "tls_error"})["code"] == "tls_error"
    assert provider_health.brain_state({"claude": "missing_key", "openai": "missing_key"})["code"] == "missing_key"
    assert provider_health.brain_state({"claude": "network_error"})["code"] == "network_error"


def test_summary_for_status_shape(monkeypatch):
    monkeypatch.setattr(provider_health, "check",
                        lambda *a, **k: {"providers": {"claude": "ok"},
                                         "active_provider": "claude", "active_status": "ok",
                                         "ssl_backend": "windows_system_store",
                                         "brain_state": {"code": "ok", "label": "正常"}, "details": {}})
    s = provider_health.summary_for_status()
    assert s["providers"]["claude"] == "ok" and s["ssl_backend"] == "windows_system_store"


def test_health_includes_openrouter_and_selected_provider_owns_state(monkeypatch):
    from app.providers import connectivity_probe, provider_config

    provider_health._CACHE.update(data=None, ts=0.0)
    monkeypatch.setattr(provider_config, "active_provider", lambda: "openrouter")
    monkeypatch.setattr(connectivity_probe, "probe", lambda provider, **_kwargs: {
        "provider": provider,
        "status": "auth_error" if provider == "openrouter" else "ok",
    })
    monkeypatch.setattr("app.providers.http_client_factory.ssl_backend", lambda: "test")
    report = provider_health.check(force=True)
    assert set(report["providers"]) == {"gemini", "openai", "claude", "openrouter"}
    assert report["active_provider"] == "openrouter"
    assert report["active_status"] == "auth_error"
    assert report["brain_state"]["code"] == "auth_error"
    assert report["any_ok"] is False


def test_cached_never_performs_a_network_probe(monkeypatch):
    provider_health._CACHE.update(data=None, ts=0.0)
    monkeypatch.setattr(
        connectivity_probe,
        "probe",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("cached health must not probe the network")
        ),
    )

    assert provider_health.cached() is None

    snapshot = {"any_ok": True, "brain_state": {"code": "ok"}}
    provider_health._CACHE.update(data=snapshot, ts=__import__("time").monotonic())
    assert provider_health.cached() is snapshot


def test_router_brain_gate_uses_cache_only(monkeypatch):
    from app.agent import router

    monkeypatch.setattr(provider_health, "cached", lambda: None)
    monkeypatch.setattr(
        provider_health,
        "check",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("chat path must not perform a health probe")
        ),
    )
    assert router._ai_brain_reachable() is True

    monkeypatch.setattr(
        provider_health,
        "cached",
        lambda: {"any_ok": False, "brain_state": {"code": "missing_key"}},
    )
    assert router._ai_brain_reachable() is False

    monkeypatch.setattr(
        provider_health,
        "cached",
        lambda: {"any_ok": False, "brain_state": {"code": "network_error"}},
    )
    assert router._ai_brain_reachable() is True
