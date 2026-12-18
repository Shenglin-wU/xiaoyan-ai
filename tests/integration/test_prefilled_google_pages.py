"""browser_open_prefilled through the real executor.

The tool's own work is building the link and reading where the browser landed; the
navigation itself is browser_navigate's, proven by its own integration test against
a real browser. Here the navigation is recorded instead, so no window opens on the
owner's screen and no Google page is touched.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from app.agent import executor
from app.tools import manifest, results


def _with_navigation(monkeypatch, landed=None):
    from app.tools import prefill

    opened = []

    def fake_dispatch(name, args):
        assert name == "browser_navigate"
        opened.append(args["url"])
        return results.ok("已開啟", {"url": landed or args["url"]}, verified=True)

    monkeypatch.setattr(prefill, "dispatch", fake_dispatch)
    return opened


def _run(args):
    return executor.run_tool("browser_open_prefilled", args, confirmed=False)


def test_a_calendar_event_and_a_draft_open_filled_and_unsent(monkeypatch):
    opened = _with_navigation(monkeypatch)
    r = _run({"kind": "calendar_event", "title": "跟王經理開會", "start": "2026-10-05T15:00",
              "location": "公司"})
    assert r.success and r.verified and "還沒儲存" in r.summary
    q = parse_qs(urlsplit(opened[-1]).query)
    assert q["text"] == ["跟王經理開會"] and q["dates"] == ["20261005T150000/20261005T160000"]

    mail = _run({"kind": "gmail_compose", "to": "boss@example.com", "subject": "明天請假",
                 "body": "主管您好，明天請假一天，需要付款的單據我週三補上。"})
    assert mail.success and "還沒寄出" in mail.summary
    assert parse_qs(urlsplit(opened[-1]).query)["su"] == ["明天請假"]

    manifest.record([{"tool_name": "browser_open_prefilled",
                      "test_name": "test_a_calendar_event_and_a_draft_open_filled_and_unsent",
                      "passed": True}])


def test_missing_fields_and_a_signed_out_browser_are_said_plainly(monkeypatch):
    _with_navigation(monkeypatch)
    bad = _run({"kind": "calendar_event", "title": "沒有時間"})
    assert not bad.success and bad.error_type == "missing_fields"
    _with_navigation(monkeypatch, landed="https://accounts.google.com/signin")
    out = _run({"kind": "gmail_search", "query": "is:unread"})
    assert not out.success and out.error_type == "not_signed_in" and "登入" in out.summary


def test_a_schedule_question_names_its_day_and_offers_the_calendar():
    from app.agent import router_routines, task_semantics, understanding

    day, label = router_routines._asked_day("我下週一有什麼行程")
    assert label == "下週一" and day.weekday() == 0
    assert "Google 日曆" in router_routines._calendar_offer("我下週一有什麼行程", day)
    assert router_routines._calendar_offer("明天有什麼提醒", day) == ""
    u = understanding.understand("幫我寫一封 email 給 boss@example.com，說我明天請假", {})
    assert not task_semantics.is_pure_conversation(u)              # a destination needs tools
    assert task_semantics.is_pure_conversation(understanding.understand("幫我寫一首詩", {}))

