"""「幫我看看這個 https://zh.wikipedia.org/wiki/楊梅區」 → 「這個網址我連不上」.

It reads fine. source_validator.reachable built the request from the raw string,
so a non-ASCII path raised UnicodeEncodeError inside urllib and was reported as
unreachable — which excluded Chinese Wikipedia, government pages, and anything
else with Chinese in the path. That is most of what a Taiwanese user opens.

The same check is what stops 小言 opening a guessed or dead URL, so it had to keep
refusing those.
"""
from __future__ import annotations

from app.agent import source_validator


def test_a_chinese_path_is_encoded_not_rejected():
    encoded = source_validator.encode_for_request(
        "https://zh.wikipedia.org/wiki/楊梅區")
    assert encoded.isascii()
    assert encoded.startswith("https://zh.wikipedia.org/wiki/%E6%A5%8A")


def test_an_ascii_url_is_left_alone():
    for url in ("https://lvr.land.moi.gov.tw/",
                "https://example.com/a/b?c=d&e=f#g"):
        assert source_validator.encode_for_request(url) == url


def test_an_already_encoded_url_is_not_double_encoded():
    url = "https://zh.wikipedia.org/wiki/%E6%A5%8A%E6%A2%85%E5%8D%80"
    assert source_validator.encode_for_request(url) == url


def test_an_international_host_becomes_punycode():
    encoded = source_validator.encode_for_request("https://例子.測試/路徑")
    assert encoded.isascii()
    assert "xn--" in encoded
