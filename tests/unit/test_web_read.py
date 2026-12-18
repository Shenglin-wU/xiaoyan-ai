"""web_read — read a PUBLIC page as DATA (HTTP, no browser). Offline-testable parts:
readable extraction (lxml), the SSRF host guard, and the safe-URL gate. Network read() is
exercised only for the no-network early-rejects (unsafe/invalid URL).
"""

from __future__ import annotations

import pytest

from app.browser import web_read as wr

_HTML = """<html><head><title>測試標題</title></head><body>
<nav>導覽列 首頁 關於</nav>
<script>var secret=1;</script>
<style>.x{color:red}</style>
<article><h1>主標題</h1><p>第一段內容，這是文章主體。</p><p>第二段內容在這裡。</p></article>
<footer>頁尾 版權所有</footer>
</body></html>"""


def test_extract_readable_keeps_article_strips_chrome():
    out = wr.extract_readable(_HTML)
    assert out["title"] == "測試標題"
    assert "第一段內容" in out["text"] and "第二段內容" in out["text"] and "主標題" in out["text"]
    for noise in ("導覽列", "頁尾", "secret", "color:red"):
        assert noise not in out["text"]


def test_extract_readable_empty_on_junk():
    assert wr.extract_readable("")["text"] == ""
    assert wr.extract_readable("<html></html>")["text"] == ""


# ── SSRF host guard ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("host", [
    "127.0.0.1", "10.0.0.1", "192.168.1.5", "169.254.169.254", "::1", "0.0.0.0",
    "localhost",
])
def test_host_blocked_private_loopback_linklocal(host):
    assert wr._host_blocked(host) is True


def test_host_blocked_public_ip_allowed():
    assert wr._host_blocked("8.8.8.8") is False        # a public address resolves fine


def test_host_blocked_unresolvable_is_blocked():
    assert wr._host_blocked("no-such-host.invalid.") is True   # fail closed


# ── safe-URL gate (no network for these rejects) ────────────────────────────
@pytest.mark.parametrize("url", [
    "ftp://example.org/x",            # non-http scheme
    "http://localhost/admin",         # SSRF loopback
    "http://10.0.0.5/internal",       # SSRF private
    "http://169.254.169.254/latest",  # cloud metadata
    "https://1.2.3.4/x",              # raw IP host (source_validator rejects)
    "not a url",
])
def test_safe_url_rejects(url):
    assert wr._safe_url(url) is None


def test_encode_url_handles_raw_nonascii_idempotently():
    enc = wr._encode_url("https://zh.wikipedia.org/wiki/台灣")
    assert "台灣" not in enc and "%E5" in enc.upper()
    assert wr._encode_url(enc) == enc            # already-encoded stays the same (no double)


def test_read_rejects_unsafe_without_network():
    assert wr.read("http://localhost/x")["error"] == "unsafe_or_invalid_url"
    assert wr.read("ftp://x/y")["error"] == "unsafe_or_invalid_url"
