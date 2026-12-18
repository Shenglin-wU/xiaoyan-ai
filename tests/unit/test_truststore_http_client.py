"""賈維斯化 §二/§九: the unified HTTP client never disables TLS verification and uses
a real trusted SSL context."""

from __future__ import annotations

import ssl

from app.providers import http_client_factory as f


def test_ssl_context_is_real_and_verifying():
    ctx = f.ssl_context()
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True


def test_backend_is_a_known_trusted_backend():
    assert f.ssl_backend() in ("truststore", "windows_system_store", "certifi_default")


def test_info_never_disables_verification():
    info = f.info()
    assert info["verify_disabled"] is False
    assert info["ssl_backend"] in ("truststore", "windows_system_store", "certifi_default")


def test_factory_source_has_no_verify_false_or_trusted_host():
    import inspect
    src = inspect.getsource(f)
    assert "verify=False" not in src
    assert "trusted-host" not in src and "trusted_host" not in src


def test_make_httpx_client_uses_context():
    import httpx
    # A plain call is a handle onto ONE pooled, verifying client (2026-11-07): closing the
    # handle leaves the pool open, so the next call reuses the connection.
    with f.make_httpx_client(timeout=5) as c:
        assert c.close() is None
    pool = f._pool()
    assert isinstance(pool, httpx.Client) and not pool.is_closed
    assert f._pool() is pool
    # Anything with options of its own still gets a client of its own.
    own = f.make_httpx_client(timeout=5, follow_redirects=True)
    assert isinstance(own, httpx.Client) and own is not pool
    own.close()
