"""Unified HTTP client / TLS context factory for LLM SDKs (賈維斯化 §二).

The real bug (proven on this machine): Avast injects a TLS MITM root that lives in
the WINDOWS cert store but NOT in certifi, so anthropic/httpx/pip fail with
CERTIFICATE_VERIFY_FAILED while the OS trusts the connection. The fix is to verify
against the Windows system store:

  backend priority:
    1. truststore (if installed)            — OS-native verification
    2. windows_system_store                 — stdlib ssl.enum_certificates(ROOT/CA)
    3. certifi_default                       — normal default (non-Windows / fallback)

We NEVER disable TLS verification and NEVER use a trusted host bypass. Cached.
"""

from __future__ import annotations

import ssl
import sys
import threading
from typing import Any

_STATE: dict[str, Any] = {"ctx": None, "backend": "", "loaded_certs": 0}


def _windows_store_context():
    """Build an SSLContext that verifies against the Windows ROOT/CA stores (so an
    Avast/corporate MITM root the OS already trusts is honoured). Real verification."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    n = 0
    for store in ("ROOT", "CA"):
        try:
            for cert, enc, _trust in ssl.enum_certificates(store):
                if enc == "x509_asn":
                    try:
                        ctx.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(cert))
                        n += 1
                    except Exception:  # noqa: BLE001 — skip a single unparseable cert
                        pass
        except Exception:  # noqa: BLE001
            pass
    return ctx, n


def _build():
    # 1) truststore (preferred) — OS-native chain verification
    try:
        import truststore  # type: ignore

        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT), "truststore", -1
    except Exception:  # noqa: BLE001
        pass
    # 2) Windows system store via stdlib
    if sys.platform == "win32":
        try:
            ctx, n = _windows_store_context()
            if n > 0:
                return ctx, "windows_system_store", n
        except Exception:  # noqa: BLE001
            pass
    # 3) default (certifi) — still REAL verification, never an unverified context
    return ssl.create_default_context(), "certifi_default", -1


def ssl_context() -> ssl.SSLContext:
    if _STATE["ctx"] is None:
        ctx, backend, n = _build()
        _STATE.update(ctx=ctx, backend=backend, loaded_certs=n)
    return _STATE["ctx"]


def ssl_backend() -> str:
    ssl_context()
    return _STATE["backend"]


def info() -> dict[str, Any]:
    ssl_context()
    return {"ssl_backend": _STATE["backend"], "loaded_certs": _STATE["loaded_certs"],
            "verify_disabled": False}


def make_httpx_client(*, timeout=60.0, **kw):
    """An httpx client that verifies against the trusted context (never unverified).

    Used as `with make_httpx_client(timeout=…) as client:` per call. Plain calls share
    ONE pooled connection set: a new client per model call paid a new TLS handshake every
    round - 254 ms against 8-18 ms on a kept connection to Google's API host (speed
    review, 2026-11-07). Closing the handle leaves the pool open; anything with its own
    options (proxies, redirects…) still gets a client of its own."""
    import httpx

    if kw:
        return httpx.Client(verify=ssl_context(), timeout=timeout, **kw)
    return _PooledHandle(timeout)


_POOL: dict[str, Any] = {"client": None}
_POOL_LOCK = threading.Lock()


def _pool():
    import httpx

    with _POOL_LOCK:
        if _POOL["client"] is None:
            _POOL["client"] = httpx.Client(
                verify=ssl_context(), timeout=60.0,
                limits=httpx.Limits(max_connections=32, max_keepalive_connections=8, keepalive_expiry=90.0))
        return _POOL["client"]


class _PooledHandle:
    """A per-call view of the shared client: its timeout, the pool's connections."""

    _METHODS = ("stream", "request", "get", "post", "put", "patch", "delete", "head", "options", "send")

    def __init__(self, timeout) -> None:
        self._timeout = timeout

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None

    def close(self) -> None:
        return None

    def __getattr__(self, name):
        target = getattr(_pool(), name)
        if name in self._METHODS and name != "send":
            def call(*args, **kwargs):
                kwargs.setdefault("timeout", self._timeout)
                return target(*args, **kwargs)
            return call
        return target


def urllib_context() -> ssl.SSLContext:
    """SSLContext for stdlib urllib.request callers (openai_compat)."""
    return ssl_context()

