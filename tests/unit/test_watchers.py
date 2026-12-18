"""Website watchers (2026-10-22, item 4 of the GitHub list): a public page compared
locally now and then, the owner told once when it changed, a word appeared or a price
crossed a value."""

from __future__ import annotations

import time

import pytest

from app.agent import routine_intent, tool_selection
from app.routines import watchers


class Page:
    """A page whose text the test changes between checks."""

    def __init__(self, text: str, ok: bool = True):
        self.text, self.ok = text, ok

    def __call__(self, url, timeout=10.0):
        if not self.ok:
            return {"ok": False, "error": "fetch_failed"}
        return {"ok": True, "final_url": url, "title": "測試商店", "text": self.text}


@pytest.fixture(autouse=True)
def _own_store(tmp_path, monkeypatch):
    monkeypatch.setattr(watchers, "_path", lambda: tmp_path / "watchers.json")


SHOP = "測試商店\n2026/10/22 10:31\n藍牙耳機 X1\nNT$ 1,290\n狀態：缺貨\n3 分鐘前更新\n"


def test_a_clock_or_minutes_ago_on_the_page_is_not_news():
    page = Page(SHOP)
    r = watchers.create("https://shop.example/x1", reader=page)
    assert r["ok"]
    w = watchers._load()[0]
    page.text = SHOP.replace("10:31", "11:02").replace("3 分鐘前", "8 分鐘前")
    assert watchers.check(w, reader=page) is None
    page.text = SHOP.replace("狀態：缺貨", "狀態：缺貨\n新色上市：午夜藍")
    said = watchers.check(w, reader=page)
    assert said and "午夜藍" in said and "https://shop.example/x1" in said
    assert watchers.check(w, reader=page) is None          # said once
    page.text += "今天特價 990元\n"
    assert "990" in (watchers.check(w, reader=page) or "")   # a price line is news


def test_only_the_watched_part_counts():
    page = Page(SHOP + "\n今日推薦：滑鼠\n")
    assert watchers.create("https://shop.example/x1", look_for="藍牙耳機", reader=page)["ok"]
    w = watchers._load()[0]
    page.text = SHOP + "\n今日推薦：鍵盤\n"
    assert watchers.check(w, reader=page) is None
    page.text = SHOP.replace("NT$ 1,290", "NT$ 990")
    assert "990" in (watchers.check(w, reader=page) or "")


def test_a_word_appearing_is_said_once_and_again_after_it_went():
    page = Page(SHOP)
    assert watchers.create("https://shop.example/x1", look_for="有貨", kind="appears", reader=page)["ok"]
    w = watchers._load()[0]
    assert watchers.check(w, reader=page) is None
    page.text = SHOP.replace("缺貨", "有貨")
    assert "有貨" in watchers.check(w, reader=page)
    assert watchers.check(w, reader=page) is None
    page.text = SHOP
    assert watchers.check(w, reader=page) is None
    page.text = SHOP.replace("缺貨", "有貨")
    assert watchers.check(w, reader=page)


def test_a_price_crossing_the_value_is_said_once():
    page = Page(SHOP)
    r = watchers.create("https://shop.example/x1", look_for="藍牙耳機", kind="below", value=1000, reader=page)
    assert r["ok"] and r["watcher"]["now"] == 1290
    w = watchers._load()[0]
    page.text = SHOP.replace("1,290", "1,190")
    assert watchers.check(w, reader=page) is None
    page.text = SHOP.replace("1,290", "990")
    said = watchers.check(w, reader=page)
    assert said and "990" in said and "1,000" in said
    page.text = SHOP.replace("1,290", "950")
    assert watchers.check(w, reader=page) is None


def test_a_year_is_not_a_price():
    assert watchers.number_in(["2026 年新款", "售價 1,290 元"]) == 1290
    assert watchers.number_in(["只剩 3 件"]) is None


def test_a_page_it_cannot_watch_is_refused_at_once():
    assert watchers.create("https://x.example", reader=Page("", ok=False))["reason"] == "unreadable"
    assert watchers.create("https://x.example", look_for="耳罩", reader=Page(SHOP))["reason"] == "not_on_page"
    assert watchers.create("https://x.example", kind="below", reader=Page(SHOP))["reason"] == "no_value"
    assert watchers.create("https://x.example", look_for="狀態", kind="below", value=10,
                           reader=Page("狀態：缺貨"))["reason"] == "no_number"
    assert watchers._load() == []


def test_three_failed_reads_pause_it_and_say_so_once():
    page = Page(SHOP)
    watchers.create("https://shop.example/x1", reader=page)
    w = watchers._load()[0]
    page.ok = False
    assert watchers.check(w, reader=page) is None and watchers.check(w, reader=page) is None
    said = watchers.check(w, reader=page)
    assert "暫停" in said and w["active"] is False


def test_only_due_watchers_are_read_and_their_state_is_kept():
    page = Page(SHOP)
    watchers.create("https://shop.example/x1", every_min=60, reader=page)
    told = []
    assert watchers.run_due(reader=page, tell=lambda w, m: told.append(m)) == []   # just made
    later = time.time() + 61 * 60
    page.text = SHOP + "\n新品到貨\n"
    said = watchers.run_due(now=later, reader=page, tell=lambda w, m: told.append(m))
    assert said and told == said and watchers._load()[0]["last_fired"] > 0
    assert watchers.due(now=later) == []                    # checked just now


def test_stopping_by_name_or_words():
    watchers.create("https://shop.example/x1", look_for="耳機", name="耳機價格", reader=Page(SHOP))
    watchers.create("https://news.example", name="公告", reader=Page("最新公告\n停水通知"))
    assert [w["name"] for w in watchers.remove("耳機")] == ["耳機價格"]
    assert [w["name"] for w in watchers.list_watchers()] == ["公告"]
    assert watchers.remove(everything=True) and watchers.list_watchers() == []


def test_watching_a_page_is_not_booked_as_a_routine():
    for text in ("每小時幫我看 https://shop.example/x1 有沒有降價，降了就通知我",
                 "這個網頁有貨就跟我說 https://shop.example/x1",
                 "幫我盯著這個商品頁的價格，低於 900 叫我"):
        assert watchers.asks_to_watch(text), text
        assert routine_intent.classify(text).get("kind") is None, text
        assert "lookups" in tool_selection.select_families(text, {}, text), text
    for text in ("每天早上八點提醒我吃藥", "明天下午三點提醒我開會", "幫我查一下這個網頁在說什麼"):
        assert not watchers.asks_to_watch(text), text


def test_the_scheduler_tick_checks_the_watched_pages(monkeypatch):
    import threading

    from app.runtime import proactive

    ran = threading.Event()
    monkeypatch.setattr(watchers, "run_due", lambda **kw: ran.set() or [])
    proactive.tick(handler=lambda message, conversation_id: {"outcome": "done"})
    assert ran.wait(5)


def test_the_list_says_when_each_one_speaks_up():
    from app.tools import watch

    watchers.create("https://shop.example/x1", look_for="藍牙耳機", kind="below", value=1000, reader=Page(SHOP))
    r = watch._list({})
    assert "「藍牙耳機」那一段低於 1,000 就通知" in r.summary and "below" not in r.summary
