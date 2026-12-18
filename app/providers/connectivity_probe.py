"""Provider connectivity probe (賈維斯化 §二) — classify each LLM provider's
brain-connection status honestly: ok / missing_key / tls_error / network_error /
auth_error. Uses the unified TLS context; never disables verification, never fakes
success, never swallows a cert error.
"""

from __future__ import annotations

from typing import Any, Optional

# A cheap authenticated endpoint per provider (a models list).
_ENDPOINTS = {
    "claude": "https://api.anthropic.com/v1/models",
    "openai": "https://api.openai.com/v1/models",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/models",
    "openrouter": "https://openrouter.ai/api/v1/models",
}


def _headers(provider: str, key: str) -> dict[str, str]:
    if provider == "claude":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if provider in {"openai", "openrouter"}:
        return {"Authorization": f"Bearer {key}"}
    # gemini:金鑰走 x-goog-api-key header,絕不放 URL——這個 probe 的例外訊息(含 URL)
    # 會進 certificate_error 欄位回給前端,URL 帶 key 就等於把金鑰洩進 HTTP 回應。
    return {"x-goog-api-key": key}


def _url(provider: str, key: str) -> str:
    return _ENDPOINTS[provider]


def _invalid_key_reply(response: Any) -> bool:
    """Whether an error reply says the API key itself is invalid.

    Gemini: HTTP 400 with error.status INVALID_ARGUMENT and a details[].reason of
    API_KEY_INVALID (message 「API key not valid」). Read defensively: the body
    may not be JSON."""
    try:
        text = response.text or ""
    except Exception:  # noqa: BLE001
        return False
    if "API_KEY_INVALID" in text:
        return True
    try:
        err = (response.json() or {}).get("error") or {}
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(err, dict):
        return False
    msg = str(err.get("message") or "").lower()
    return "api key not valid" in msg or "invalid api key" in msg


def probe(provider: str, *, api_key: Optional[str] = None, timeout: float = 8.0) -> dict[str, Any]:
    """Return {provider, status, ssl_backend, http_status?, error_type?,
    certificate_error?, suggested_fix?}. status ∈ ok|missing_key|tls_error|
    network_error|auth_error|rate_limited|request_error."""
    from app.providers import http_client_factory as f

    backend = f.ssl_backend()
    if provider not in _ENDPOINTS:
        return {"provider": provider, "status": "unsupported", "ssl_backend": backend}
    if not api_key:
        return {"provider": provider, "status": "missing_key", "ssl_backend": backend}
    try:
        with f.make_httpx_client(timeout=timeout) as c:
            r = c.get(_url(provider, api_key), headers=_headers(provider, api_key))
        code = r.status_code
        if code == 200:
            return {"provider": provider, "status": "ok", "ssl_backend": backend, "http_status": 200}
        if code in (401, 403):
            return {"provider": provider, "status": "auth_error", "ssl_backend": backend,
                    "http_status": code, "error_type": "auth_error",
                    "suggested_fix": "API Key 可能無效或權限不足，請在設定頁重新輸入金鑰。"}
        if code == 429:
            # 額度用完不是「可用」——單供應商下要誠實回報,而不是拖到真任務才爆。
            return {"provider": provider, "status": "rate_limited", "ssl_backend": backend,
                    "http_status": 429, "error_type": "rate_limited",
                    "suggested_fix": "AI 免費額度暫時忙碌（可能達到每分鐘上限），稍等幾秒再試。"}
        if code >= 500 or code == 408:
            return {"provider": provider, "status": "network_error", "ssl_backend": backend,
                    "http_status": code, "error_type": "provider_unavailable",
                    "suggested_fix": "AI 服務暫時無法回應，稍後再試。"}
        if 200 <= code < 300:
            return {"provider": provider, "status": "ok", "ssl_backend": backend,
                    "http_status": code}
        # Anything else is NOT a working brain. Gemini answers a wrong key with
        # HTTP 400 API_KEY_INVALID, which this used to report as 「正常」.
        if _invalid_key_reply(r):
            return {"provider": provider, "status": "auth_error", "ssl_backend": backend,
                    "http_status": code, "error_type": "invalid_api_key",
                    "suggested_fix": "API Key 無效，請在設定頁重新輸入正確的金鑰。"}
        return {"provider": provider, "status": "request_error", "ssl_backend": backend,
                "http_status": code, "error_type": f"http_{code}",
                "suggested_fix": f"AI 服務拒絕了這次連線測試（HTTP {code}），"
                                 "請確認金鑰與帳號設定是否正確。"}
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        is_cert = ("CERTIFICATE_VERIFY_FAILED" in msg or "certificate verify failed" in msg
                   or "SSLCertVerificationError" in type(e).__name__ + msg)
        if is_cert:
            return {"provider": provider, "status": "tls_error", "ssl_backend": backend,
                    "error_type": "certificate_error",
                    "suggested_fix": ("系統信任的安全憑證（可能來自防毒軟體如 Avast）未被程式採用；"
                                      "已改用 Windows 系統憑證庫，若仍異常請確認系統憑證或防毒 HTTPS 掃描設定。")}
        return {"provider": provider, "status": "network_error", "ssl_backend": backend,
                "error_type": type(e).__name__,
                "suggested_fix": "目前連不到 AI 服務，請檢查網路連線後再試。"}


def list_models(provider: str, *, timeout: float = 15.0) -> Optional[list[str]]:
    """Model ids this key can call for text generation, or None when unknown.

    None (no key, no network, an error status) means 「nothing learned」, never
    「no models」. Only Gemini is listed for now; its list says which methods each
    model supports, so image, audio and embedding models are left out here.
    """
    if provider != "gemini":
        return None
    from app.providers import http_client_factory as f
    from app.security import keystore

    key = keystore.get_api_key(provider)
    if not key:
        return None
    ids: list[str] = []
    token = ""
    try:
        with f.make_httpx_client(timeout=timeout) as c:
            for _ in range(10):
                params = {"pageSize": 200}
                if token:
                    params["pageToken"] = token
                r = c.get(_ENDPOINTS[provider], headers=_headers(provider, key), params=params)
                if r.status_code != 200:
                    return None
                data = r.json()
                for m in data.get("models") or []:
                    if "generateContent" in (m.get("supportedGenerationMethods") or []):
                        ids.append(str(m.get("name") or "").split("/")[-1])
                token = str(data.get("nextPageToken") or "")
                if not token:
                    break
    except Exception:  # noqa: BLE001 - a failed listing teaches nothing
        return None
    return [i for i in ids if i]
