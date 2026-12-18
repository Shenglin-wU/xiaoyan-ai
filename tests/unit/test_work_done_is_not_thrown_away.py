"""A minute of research, and the person got nothing.

A live turn spent 57 seconds on 「幫我查中正路的行情」, ran five searches that DID find
the right street and the right transactions, hit the turn's time ceiling and answered
「抱歉，我這次想太久」. Everything gathered was discarded.

When the ceiling arrives with tool results already in hand, the honest move is to
give the answer those results support and say which part is unfinished — under a
tight deadline of its own, because the turn is already over time.
"""
from __future__ import annotations

from app.agent import loop


class _Resp:
    def __init__(self, text):
        self.text = text
        self.is_incomplete = False
        self.usage = {}
        self.tool_calls: list = []


def test_nothing_gathered_means_nothing_to_salvage(monkeypatch):
    called = {"n": 0}

    def generate(*a, **k):
        called["n"] += 1
        return _Resp("這是不該被呼叫的")

    monkeypatch.setattr(loop, "_generate_with_heartbeat", generate)
    provider = type("P", (), {"append_user_nudge": lambda *a: None})()
    assert loop._partial_wrapup(provider, [], [], None, None, None) == ""
    assert loop._partial_wrapup(
        provider, [], [{"tool": "x", "executed": False, "verified": False}],
        None, None, None) == ""
    assert called["n"] == 0


def test_a_finished_search_is_worth_reporting(monkeypatch):
    monkeypatch.setattr(loop, "_generate_with_heartbeat",
                        lambda *a, **k: _Resp("目前初步查到 275 巷有成交紀錄，價格還沒查完。"))
    nudges: list[str] = []
    provider = type("P", (), {
        "append_user_nudge": lambda self, messages, text: nudges.append(text)})()
    text = loop._partial_wrapup(
        provider, [], [{"tool": "web_search", "executed": True, "verified": True}],
        None, None, None)
    assert "275" in text
    # The directive must forbid both halves of a dishonest answer: inventing numbers
    # it never saw, and promising to carry on when the loop has stopped.
    assert "不要捏造" in nudges[0]
    assert "說清楚" in nudges[0] and "說清樂" not in nudges[0]
    assert "不要說你會繼續處理" in nudges[0]


def test_a_provider_failure_falls_back_to_the_honest_message(monkeypatch):
    def boom(*a, **k):
        raise TimeoutError("still too slow")

    monkeypatch.setattr(loop, "_generate_with_heartbeat", boom)
    provider = type("P", (), {"append_user_nudge": lambda *a: None})()
    assert loop._partial_wrapup(
        provider, [], [{"tool": "web_search", "executed": True, "verified": True}],
        None, None, None) == ""


def test_the_salvage_deadline_is_shorter_than_the_turn():
    from app.agent import latency_policy

    assert loop._PARTIAL_DEADLINE_S <= latency_policy.provider_timeout_s({})
