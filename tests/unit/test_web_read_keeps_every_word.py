"""A page is read as it was written: no word lost after a stripped tag, no two table
cells glued into a number that was never there, no page refused for its XML header,
and no charset label or large gzip body turned into 「unsupported」.
"""
from __future__ import annotations

import gzip

from app.browser import web_read as wr
from app.tools import web_fetch


def test_text_after_a_stripped_tag_is_kept():
    html = ("<html><body><p>颱風假：<svg><path/></svg>臺北市明天停班停課</p>"
            "<p>地震規模<script>var x=1;</script>5.8，深度10公里</p></body></html>")
    text = wr.extract_readable(html)["text"]
    assert "颱風假：臺北市明天停班停課" in text
    assert "地震規模5.8，深度10公里" in text
    assert "var x" not in text


def test_table_cells_and_blocks_are_kept_apart():
    html = ("<html><body><table><tr><th>年度</th><th>平均</th></tr>"
            "<tr><td>2024</td><td>35.2</td></tr></table>"
            "<div>第一段</div><div>第二段</div></body></html>")
    text = wr.extract_readable(html)["text"]
    assert "202435.2" not in text
    assert "2024 | 35.2" in text
    lines = text.splitlines()
    assert "第一段" in lines and "第二段" in lines


def test_a_page_with_an_xml_declaration_is_read():
    html = ('<?xml version="1.0" encoding="utf-8"?>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>公告</title></head>'
            "<body><p>明天停水一天</p></body></html>")
    out = wr.extract_readable(html)
    assert out["title"] == "公告" and "明天停水一天" in out["text"]
    # bytes work as well: lxml honours the declared encoding itself
    assert "明天停水一天" in wr.extract_readable(html.encode("utf-8"))["text"]


def test_gb2312_is_read_as_its_superset():
    raw = "朱镕基".encode("gb18030")
    assert wr.decode_body(raw, "", "gb2312") == "朱镕基"


def test_charset_labels_pages_actually_send():
    assert wr.decode_body("中文".encode("gbk"), "", "x-gbk") == "中文"
    for label in ("cn-big5", "x-x-big5", "big5"):
        assert wr.decode_body("臺灣".encode("cp950"), "", label) == "臺灣"


def test_a_large_gzip_body_is_read_not_refused():
    # a body that stays larger than the read cap once compressed
    import random

    noise = random.Random(0).randbytes(3_000_000).hex()
    body = "<html><body><p>開頭文字</p>" + noise + "</body></html>"
    packed = gzip.compress(body.encode("utf-8"))
    assert len(packed) > wr.MAX_BYTES
    cut = packed[:wr.MAX_BYTES]                     # what a capped read hands over
    text = wr.decode_body(cut, "gzip", "utf-8")
    assert text is not None and "開頭文字" in text


def test_a_decompression_bomb_is_capped():
    packed = gzip.compress(b"a" * (wr.MAX_DECOMPRESSED + 1_000_000))
    text = wr.decode_body(packed, "gzip", "utf-8")
    assert text is not None and len(text) <= wr.MAX_DECOMPRESSED


def test_corrupt_gzip_is_still_unsupported():
    assert wr.decode_body(b"not gzip at all" * 100, "gzip", "utf-8") is None


def test_unsupported_encoding_is_an_attempted_fetch_with_words(monkeypatch):
    monkeypatch.setattr(web_fetch.web_read, "read",
                        lambda url, **kw: {"ok": False, "error": "unsupported_encoding",
                                           "final_url": url})
    r = web_fetch._do_fetch({"url": "https://example.org/x"})
    assert r.success is False and r.executed is True
    assert r.error_type == "unsupported_encoding"
    assert "讀不到" not in r.error_message and "編碼" in r.error_message
