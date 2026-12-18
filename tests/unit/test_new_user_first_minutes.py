"""A new user's first ten minutes on a free key (measured 2026-11-15 in a data folder that
had never been used): twelve everyday first requests, most answered in 0.1-3 s, but two
rounds waited 20 s and 60 s on a free model that sent nothing while the next model wrote
the same round in 2 s, the news list waited 9-23 s for a ranking of headlines it already
had, and 「幫我記住我住在桃園楊梅」 was answered 「記住了：桃園楊梅。之後會照這樣做」."""
from __future__ import annotations

import io
import threading
import time
import urllib.error
import urllib.request

from app.agent import loop, model_availability, news_rank, progress_bus, user_memory
from app.agent.providers import base as _base
from app.agent.providers import gemini
from app.agent.providers.base import ProviderResponse


class Silent:
    """A model that holds the request and sends nothing (it answers one word, though)."""

    name = "gemini"

    def __init__(self, rival=None):
        self.model, self._walked, self.rival, self.asked_rival = "silent-model", set(), rival, False

    def generate(self, messages, tools, on_delta=None, on_activity=None):
        stop = getattr(_base._REQUEST, "cancel_event", None)
        if stop is not None:
            stop.wait(30)
        raise TimeoutError("provider request cancelled")

    def stalled_model_is_alive(self, timeout=4.0):
        return True

    def hedge(self):
        self.asked_rival = True
        return self.rival


class Answers:
    model = "answering-model"

    def __init__(self, words="好的，台北明天有毛毛雨。"):
        self.words = words

    def _generate(self, messages, tools, *, with_thinking=True, on_delta=None, on_activity=None):
        time.sleep(0.1)
        for piece in (self.words[:4], self.words[4:]):
            on_delta(piece)
        return ProviderResponse(text=self.words)


def _run(provider, monkeypatch, timeout_s=10.0):
    monkeypatch.setattr(loop, "SILENT_DOUBT_S", 0.2)
    shown = []

    class Emit:
        def emit(self, kind, message="", data=None, **_kw):
            if kind == progress_bus.STREAMING:
                shown.append((data or {}).get("text"))

    started = time.monotonic()
    resp = loop._generate_with_heartbeat(provider, [], [], Emit(), timeout_s=timeout_s)
    return resp, time.monotonic() - started, shown


def test_a_silent_round_is_answered_by_the_model_that_answers_first(monkeypatch):
    marked = []
    monkeypatch.setattr("app.agent.model_availability.mark_busy", lambda p, m: marked.append(m))
    provider = Silent(rival=Answers())
    resp, took, shown = _run(provider, monkeypatch)
    assert resp.text == "好的，台北明天有毛毛雨。" and took < 3
    assert provider.model == "answering-model" and marked == ["silent-model"]
    assert shown[-1] == "好的，台北明天有毛毛雨。"            # the winner's words, once


def test_with_no_other_model_the_wait_is_as_before(monkeypatch):
    provider = Silent(rival=None)
    try:
        _run(provider, monkeypatch, timeout_s=7.0)
    except TimeoutError as e:
        assert "stalled" in str(e)
    else:
        raise AssertionError("a silent round with nobody else must still time out")
    assert provider.asked_rival and provider.model == "silent-model"


def test_a_model_that_is_answering_is_not_raced(monkeypatch):
    class Talks(Silent):
        def generate(self, messages, tools, on_delta=None, on_activity=None):
            on_delta("馬上")
            time.sleep(0.6)
            on_delta("好。")
            return ProviderResponse(text="馬上好。")

    provider = Talks(rival=Answers())
    resp, _took, _shown = _run(provider, monkeypatch)
    assert resp.text == "馬上好。" and not provider.asked_rival and provider.model == "silent-model"


def test_the_news_list_does_not_wait_long_for_its_ordering(monkeypatch):
    seen = {}

    def slow(topic, titles, *, importance=False):
        seen["timeout"] = getattr(_base._REQUEST, "timeout_s", None)
        seen["left"] = getattr(_base._REQUEST, "deadline_at", 0) - time.monotonic()
        return [1, 0]

    monkeypatch.setattr(news_rank, "_ranked", slow)
    _base.bind_request(timeout_s=90.0, deadline_at=time.monotonic() + 300)
    try:
        assert news_rank._default_llm_call("新聞", ["a", "b"]) == [1, 0]
        assert seen["timeout"] == news_rank.RANK_WAIT_S and seen["left"] <= news_rank.RANK_WAIT_S
        assert _base._REQUEST.timeout_s == 90.0                    # the turn's own binding is back
    finally:
        _base.clear_request()


def test_a_kept_fact_is_said_back_as_a_fact():
    home = {"kind": user_memory.PROFILE, "key": "home_region", "value": "桃園楊梅"}
    daughter = {"kind": "fact", "key": "我女兒叫小美", "value": "我女兒叫小美"}
    assert user_memory.said_back(home) == "你住在桃園楊梅"
    assert user_memory.said_back(daughter) == "你女兒叫小美"
    assert not user_memory.is_instruction(home)
    assert user_memory.is_instruction({"kind": "preference", "key": "rule:檔名", "value": "以後檔名加日期"})


def test_the_remember_reply_for_a_place(monkeypatch):
    from app.agent import router

    monkeypatch.setattr(router, "_save_message", lambda *a, **k: None)
    env = router._remember_only("幫我記住我住在桃園楊梅", f"t-{threading.get_ident()}")
    assert env and "記住了：你住在桃園楊梅" in env["friendly_message"]
    assert "之後會照這樣做" not in env["friendly_message"]


def test_a_saved_free_key_is_known_to_be_free_before_its_first_sentence(monkeypatch):
    """The paid-only model asked one word: a free key's refusal names a free-tier quota."""
    learn = gemini._real_learn_whether_free           # conftest keeps the real one aside
    pro_refused = ('{"error": {"code": 429, "message": "Quota exceeded, limit: 0", "details": [{"violations": '
                   '[{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier", "quotaValue": "0"}]}]}}')

    def refuse(req, timeout=0, context=None):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {}, io.BytesIO(pro_refused.encode()))

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    assert learn("free-key") is True and model_availability.is_free_key("gemini")

    class Answer(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0, context=None: Answer(b"{}"))
    assert learn("paid-key") is False


def test_a_made_file_said_to_be_on_the_desktop_is_put_right(tmp_path, monkeypatch):
    """「檔案已經存放在你的桌面了」 of a deck saved in 小言's own folder (new install)."""
    from app.agent import router
    from app.files import known_folders

    made = tmp_path / "generated"
    made.mkdir()
    deck = made / "台灣夜市文化全攻略：必吃、必逛與數據揭秘_1794736177.pptx"
    deck.write_bytes(b"x")
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setattr(known_folders, "all_places", lambda name: [desktop])
    step = {"tool": "create_presentation", "success": True,
            "summary": f"已做好簡報：{deck.name}（存在 {made}）。"}
    env = {"friendly_message": "這份簡報已經做好了！檔案已經存放在你的桌面了。", "steps": [step]}
    router._never_say_a_made_file_is_somewhere_else(env)
    assert f"實際存在「{made}」" in env["friendly_message"]

    right = {"friendly_message": "簡報存在你的桌面了。", "steps": [
        {"tool": "create_presentation", "success": True, "summary": f"已做好：{deck.name}（存在 {desktop}）"}]}
    (desktop / deck.name).write_bytes(b"x")
    router._never_say_a_made_file_is_somewhere_else(right)
    assert "更正" not in right["friendly_message"]

def test_a_walk_past_spent_models_is_not_the_model_talking(monkeypatch):
    """Pings sent while the request walks past spent models kept the race from starting:
    the walk ended on a silent model and the round waited 20 s (benchmark, 2026-11-15)."""
    from app.agent.providers.base import ping_waiting

    class WalksThenSilent(Silent):
        def generate(self, messages, tools, on_delta=None, on_activity=None):
            for _ in range(3):
                ping_waiting(on_activity)          # walking past spent models
                time.sleep(0.05)
            return super().generate(messages, tools, on_delta, on_activity)

    provider = WalksThenSilent(rival=Answers())
    resp, took, _shown = _run(provider, monkeypatch)
    assert provider.asked_rival and resp.text == "好的，台北明天有毛毛雨。" and took < 3