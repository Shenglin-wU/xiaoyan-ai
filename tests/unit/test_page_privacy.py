"""read_page 隱私閘(安全審查修正):郵件/銀行帳務/後台/帳號金鑰頁不送雲端;
一般頁正文送出前遮罩疑似金鑰/卡號;讀不到正文=誠實失敗,不假裝已讀取。"""
from __future__ import annotations

from app.browser import page_privacy as P
from app.tools import browser as browser_tools


def test_sensitive_pages_classified():
    cases = [
        ("https://mail.google.com/mail/u/0/#inbox", "收件匣 (3)"),
        ("https://ebank.taipeifubon.com.tw/", "網路銀行"),
        ("https://example.com/admin/users", "管理後台"),
        ("https://aistudio.google.com/apikey", "API keys | Google AI Studio"),
    ]
    for url, title in cases:
        assert P.classify_sensitivity(url, title)["level"] == P.SENSITIVE, (url, title)


def test_normal_pages_not_blocked():
    cases = [
        ("https://zh.wikipedia.org/wiki/%E8%B2%93", "貓 - 維基百科"),
        ("https://www.ptt.cc/bbs/Gossiping/index.html", "看板 Gossiping"),
        ("https://tw.news.yahoo.com/story", "今日新聞"),
    ]
    for url, title in cases:
        assert P.classify_sensitivity(url, title)["level"] == P.NORMAL, (url, title)


def test_redact_masks_secret_like_strings():
    text = ("你的 key 是 AIza" "SyB1234567890abcdefghijklmnopqrstu 請保存。"
            "卡號 4111 1111 1111 1111。"
            "JWT eyJhbGci" "OiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N")
    out, n = P.redact(text)
    assert n >= 3
    assert "AIza" "SyB" not in out and "4111" not in out and "eyJhbGci" not in out
    # 一般文字不受影響
    plain, n2 = P.redact("今天天氣很好，貓咪在睡覺。")
    assert n2 == 0 and "貓咪" in plain


def test_read_page_blocks_sensitive_and_redacts(monkeypatch):
    def fake_exec(action, payload, timeout=30):
        return {"success": True, "text": "信件內容...", "text_len": 7,
                "title": "收件匣 - 信箱", "url": "https://mail.example.com/inbox"}
    monkeypatch.setattr(browser_tools.runtime_router, "execute", fake_exec)
    r = browser_tools._read_page({})
    assert not r.success and r.error_type == "sensitive_page_blocked"

    def fake_exec2(action, payload, timeout=30):
        return {"success": True, "text": "文章正文 AIza" "SyB1234567890abcdefghijklmnopqrstu 結尾",
                "text_len": 40, "title": "一篇文章", "url": "https://blog.example.com/post"}
    monkeypatch.setattr(browser_tools.runtime_router, "execute", fake_exec2)
    r2 = browser_tools._read_page({})
    assert r2.success and "AIza" "SyB" not in r2.data["text"]
    assert r2.data["redacted_segments"] >= 1


def test_read_page_empty_text_is_honest_failure(monkeypatch):
    def fake_exec(action, payload, timeout=30):
        return {"success": True, "text": "   ", "text_len": 0,
                "title": "空頁", "url": "https://example.com"}
    monkeypatch.setattr(browser_tools.runtime_router, "execute", fake_exec)
    r = browser_tools._read_page({})
    assert not r.success and r.error_type == "no_page_text"
