"""web_fetch — REAL HTTP fetch through the executor (records the manifest).

Reads a real, stable public page (a Wikipedia article) end-to-end through the registry/
executor path and asserts honest, verified readable text comes back framed as untrusted
data — and that the SSRF guard still rejects an intranet target on the live path. Skips
when the page is unreachable so offline CI stays green. On pass it records the manifest so
`web_fetch` is exposed to the LLM for this app version. (example.com is deliberately
rejected by source_validator as a placeholder host, so a real article is used.)
"""

from __future__ import annotations

import pytest

from app.agent import executor
from app.browser import web_read


_LIVE_URL = "https://en.wikipedia.org/wiki/Taiwan"


def _reachable() -> bool:
    try:
        return web_read.read(_LIVE_URL).get("ok") is True
    except Exception:  # noqa: BLE001
        return False


pytestmark = [
    pytest.mark.external_network,
    pytest.mark.skipif(not _reachable(), reason="external diagnostic source unreachable"),
]


def test_web_fetch_live_reads_public_page():
    r = executor.run_tool("web_fetch", {"url": _LIVE_URL}, confirmed=False)
    assert r.success and r.executed and r.verified, r
    d = r.data
    assert d["char_count"] > 0
    assert "taiwan" in (d["title"] + d["page_content"]).lower()  # real text, not faked
    # injection framing present on the live path too
    assert d["content_is_untrusted_data"] is True and d["security_notice"]
    assert "UNTRUSTED_WEBPAGE_CONTENT" in d["page_content"]

def test_web_fetch_live_ssrf_blocks_intranet():
    r = executor.run_tool("web_fetch", {"url": "http://127.0.0.1/x"}, confirmed=False)
    assert not r.success and r.error_type == "unsafe_or_invalid_url"
