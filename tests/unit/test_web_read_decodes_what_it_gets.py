"""python.org/about was summarised as 「全為無法閱讀的亂碼」: the page came back
compressed and was decoded as UTF-8 as it was. A Big5 page would read the same.
"""

from __future__ import annotations

import gzip
import zlib

from app.browser import web_read

PAGE = "<html><head><title>關於</title></head><body><p>Python 是一種程式語言。</p></body></html>"


def test_gzip_and_deflate_are_undone():
    assert web_read.decode_body(gzip.compress(PAGE.encode("utf-8")), "gzip", "utf-8") == PAGE
    assert web_read.decode_body(zlib.compress(PAGE.encode("utf-8")), "deflate", "utf-8") == PAGE


def test_the_named_charset_is_used_including_big5_in_the_page():
    big5 = PAGE.replace("<head>", '<head><meta charset="big5">').encode("cp950")
    assert "程式語言" in web_read.decode_body(big5, "", "")
    assert "程式語言" in web_read.decode_body(PAGE.encode("cp950"), "", "big5")


def test_an_encoding_it_cannot_undo_is_reported_not_read_as_noise():
    assert web_read.decode_body(b"\x8b\x00garbage", "compress", "") is None
    assert web_read.decode_body(b"not really gzip", "gzip", "") is None
