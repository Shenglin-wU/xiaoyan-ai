"""「同樣一句話…不要固定語句 我希望他幽默一點」."""
from __future__ import annotations

import time
from types import SimpleNamespace

from app.agent import quick_line as ql


def test_the_models_line_is_used_when_it_answers():
    line = ql.say(ql.STANDBY, "待機", "BOSS", ask=lambda *a: "好，我去角落充電，BOSS 叫我就回來。")
    assert line == "好，我去角落充電，BOSS 叫我就回來。"


def test_an_unusable_or_missing_answer_falls_back_to_a_varied_line():
    assert ql.say(ql.WAKE, "小言", ask=lambda *a: "") in ql.LOCAL_LINES[ql.WAKE]
    assert ql._clean('```json {"a": 1}```') == ""
    assert ql._clean("這是一句" + "非常" * 20 + "長到不行的回覆內容") == ""


def test_the_local_line_never_repeats_twice_in_a_row():
    seen = [ql.local_line(ql.STANDBY) for _ in range(20)]
    assert all(a != b for a, b in zip(seen, seen[1:]))
    assert len(set(seen)) > 2


def test_a_title_is_put_in_front():
    assert ql.local_line(ql.WAKE, "BOSS").startswith("BOSS，")


def test_a_slow_model_does_not_hold_the_turn(monkeypatch):
    """The real _ask_model gives up at its deadline and the local line is used."""
    from app.agent import model_router
    from app.agent.providers import select

    class Slow:
        name = "gemini"
        model = ""

        def build_initial_messages(self, system, user):
            return []

        def generate(self, messages, tools):
            time.sleep(2)
            return SimpleNamespace(text="太慢了")

    monkeypatch.setattr(select, "select_provider", lambda: (Slow(), "ok"))
    monkeypatch.setattr(model_router, "select_model", lambda *a, **k: "fast-model")
    start = time.monotonic()
    line = ql.say(ql.STANDBY, "待機", timeout_s=0.2, ask=ql._ask_model_impl)
    assert time.monotonic() - start < 1.5
    assert line in ql.LOCAL_LINES[ql.STANDBY]
