"""「查東西他有問題」: the official real-price page could not find the county field,
and the lock that keeps one query on the official page outlived it - the next
question came back as 「目前任務已鎖定官方查詢頁，不會再開其他來源」. Each new
question starts unlocked; the real-price gate locks again in the turn that needs it.
"""
from __future__ import annotations

from app.agent import router
from app.browser import official_page_lock as opl


def test_the_next_question_starts_unlocked(monkeypatch):
    conv = "t_lock_release"
    opl.lock(conv, "https://lvr.land.moi.gov.tw/")
    assert not opl.allows(conv, "https://www.google.com/search?q=x")
    router._prepare_turn("查湖口鄉成功路的成交價", conv, [])
    assert opl.allows(conv, "https://www.google.com/search?q=x")
    opl.unlock(conv)
