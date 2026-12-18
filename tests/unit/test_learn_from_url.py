"""丟一個連結 → 小言自學成技能:偵測、抓頁面整理、預覽→確認→安裝的離線測試(抓頁 monkeypatch)。"""
from __future__ import annotations

from app.skills import web_discovery as W
from app.agent.skills import teach_skill as T

_HTML = """<!DOCTYPE html><html><head><title>匯率追蹤教學</title></head>
<body><h1>每日匯率追蹤</h1><p>每天早上查美金對台幣即期賣出價,變動超過百分之一就提醒。</p>
<script>console.log('nope')</script><style>.x{color:red}</style>
<p>資料以官方牌告為準,週末不更新。</p></body></html>"""


def test_learn_url_detection():
    url = "https://example.test/guide"
    assert T._learn_url(url + " 學起來") == url
    assert T._learn_url("把這個學成技能 " + url) == url
    # 一般貼網址(沒有學習提示)不該被攔
    assert T._learn_url("打開這個網頁 " + url) == ""
    assert T._learn_url("今天天氣如何") == ""


def test_readable_strips_scripts():
    title, body = W._readable(_HTML)
    assert title == "匯率追蹤教學"
    assert "nope" not in body and "color:red" not in body
    assert "即期賣出價" in body


def test_learn_from_url_builds_candidate(monkeypatch, tmp_path):
    monkeypatch.setattr(W, "_get_text", lambda url, required=True: _HTML)
    res = W.learn_from_url("https://example.test/guide")
    assert res["ok"] is True
    sk = res["skill"]
    assert sk["name"] == "匯率追蹤教學"
    assert sk["source_url"] == "https://example.test/guide"
    assert sk["imported_from"] == "url"
    # 草稿目錄有 skill.json + SKILL.md
    from pathlib import Path
    d = Path(res["candidate_dir"])
    assert (d / "skill.json").exists() and (d / "SKILL.md").exists()


def test_learn_from_url_rejects_bad_scheme():
    assert W.learn_from_url("ftp://x/y")["reason"] == "unsupported_url"
    assert W.learn_from_url("justtext")["reason"] == "unsupported_url"


def test_learn_from_url_thin_page(monkeypatch):
    monkeypatch.setattr(W, "_get_text", lambda url, required=True: "<html><body>hi</body></html>")
    assert W.learn_from_url("https://example.test/x")["reason"] == "page_not_readable"


def test_chat_flow_preview_then_install(monkeypatch):
    monkeypatch.setattr(W, "_get_text", lambda url, required=True: _HTML)
    cid = "learn-test"
    T._PENDING.pop(cid, None)
    r1 = T.run("https://example.test/guide 學起來", cid)
    assert r1["meta"]["reason"] == "skill_learn_url_preview"
    assert r1["meta"]["awaiting_skill_confirm"] is True
    # 從網頁匯入的不自動上架市集
    assert T._PENDING[cid]["share"] is False
    r2 = T.run("好", cid)
    assert r2["meta"]["reason"] == "skill_learned"
    from app.skills import store
    assert any((s or {}).get("name") == "匯率追蹤教學" for s in store.list_skills())


def test_url_learn_does_not_auto_share(monkeypatch):
    """網頁匯入技能安裝後,不呼叫 skill_share 上傳(避免把別人的內容公開)。"""
    monkeypatch.setattr(W, "_get_text", lambda url, required=True: _HTML)
    called = {"n": 0}
    import app.agent.skill_share as SS
    monkeypatch.setattr(SS, "upload_in_background", lambda d: called.__setitem__("n", called["n"] + 1))
    cid = "learn-noshare"
    T._PENDING.pop(cid, None)
    T.run("https://example.test/guide 學成技能", cid)
    T.run("好", cid)
    assert called["n"] == 0
