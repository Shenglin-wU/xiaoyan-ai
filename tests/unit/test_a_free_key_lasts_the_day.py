"""A free Gemini key keeps working through the day.

Owner, 2026-10-10: 「使用者用免費金鑰是不是可以？是不是我們調用的模型版本高，所以免費金鑰無法
使用？」 The brain's models ARE free-tier models; what a free key runs out of is each
model's small DAILY allowance. Google answers that with 429 and 「Please retry in 35s」,
so the brain waited, retried, failed - every request ~40 s then a failure, and the next
turn started on the same spent model. Now a spent model is remembered until the reset
and the next free model is asked; when every free model is spent the person is told when
it comes back.
"""

from __future__ import annotations

import json
import urllib.error

import pytest

from app.agent import model_availability, model_router
from app.agent.providers import gemini

DAILY = ('{"error": {"code": 429, "message": "You exceeded your current quota. Quota exceeded for metric: '
         'generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 20, model: gemini-3.8-flash'
         '\nPlease retry in 35.2s.", "status": "RESOURCE_EXHAUSTED", "details": [{"violations": [{"quotaId": '
         '"GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}')
MINUTE = ('{"error": {"code": 429, "message": "Quota exceeded ... Please retry in 7s.", "details": [{"violations": '
          '[{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]}]}}')


def test_the_days_allowance_is_told_apart_from_the_minutes():
    assert gemini._daily_allowance_spent(DAILY)
    assert not gemini._daily_allowance_spent(MINUTE)


def test_every_model_in_the_free_chain_is_a_flash_model_a_free_key_can_call():
    chain = model_router.free_tier_chain("gemini")
    assert chain[0] == model_router.select_model("gemini", model_router.REASONING)
    assert len(set(chain)) == len(chain) >= 4
    assert not any("pro" in m or "image" in m for m in chain)


def test_a_spent_model_is_skipped_until_the_reset(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(model_availability, "_now", lambda: now[0])
    model_availability.mark_spent_today("gemini", "gemini-3.8-flash")
    assert "gemini-3.8-flash" in model_availability.unusable("gemini")
    assert gemini._next_free_model("gemini-3.8-flash") == model_router.free_tier_chain("gemini")[1]
    now[0] = model_availability.next_daily_reset(1_000_000.0) + 1
    assert "gemini-3.8-flash" not in model_availability.unusable("gemini")


def test_the_reset_is_pacific_midnight_within_a_day():
    import datetime as dt

    at = dt.datetime(2026, 10, 10, 2, 0, tzinfo=dt.timezone.utc).timestamp()     # 19:00 Pacific, 10/9
    reset = model_availability.next_daily_reset(at)
    hours = (reset - at) / 3600
    assert 4.5 <= hours <= 6.5                                                     # 07:00 / 08:00 UTC


def test_helpers_walk_on_to_the_next_free_model(monkeypatch):
    """Watching footage and hearing speech ask the next free model too."""
    asked = []

    class Resp:
        def __init__(self, data):
            self._d = data

        def read(self):
            return json.dumps(self._d).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=0, context=None):
        model = req.full_url.split("/models/")[1].split(":")[0]
        asked.append(model)
        if len(asked) == 1:
            import io

            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(DAILY.encode()))
        return Resp({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})

    monkeypatch.setattr(model_availability, "_now", lambda: 2_000_000.0)
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    out = gemini.generate_once("gemini-3.8-flash", b"{}", "AQ.fake", timeout=5)
    assert out["candidates"][0]["content"]["parts"][0]["text"] == "ok"
    assert asked == ["gemini-3.8-flash", model_router.free_tier_chain("gemini")[1]]


def test_a_spent_day_is_said_with_when_it_comes_back():
    from app.agent import router

    class Spent(Exception):
        code = 429
        reason = DAILY

    out = router._run_loop_safely(lambda: (_ for _ in ()).throw(Spent("429")), "c1")
    # The exact time in Taiwan's clock (quota_notice.back_at), not 「下午 3～4 點」.
    assert out["meta"]["reason"] == "daily_quota" and "會恢復" in out["friendly_message"]
    assert ":00" in out["friendly_message"]


def test_a_minutes_limit_walks_on_instead_of_waiting(monkeypatch):
    """5 requests a minute per model on a free key: the next free model answers at
    once instead of a 60 s wait."""
    from app.providers import http_client_factory

    asked, slept = [], []

    class _Resp:
        status_code = 200

        def __init__(self, model):
            self.model = model

        def iter_lines(self):
            yield 'data: {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}'

        def read(self):
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, method, url, json=None, headers=None):
            model = url.split("/models/")[1].split(":")[0]
            asked.append(model)
            if len(asked) == 1:
                raise urllib.error.HTTPError(url, 429, MINUTE, None, None)
            return _Resp(model)

    monkeypatch.setattr(http_client_factory, "make_httpx_client", lambda timeout=None: _Client())
    monkeypatch.setattr(model_availability, "_now", lambda: 3_000_000.0)
    p = gemini.GeminiAgentProvider(api_key="AQ.fake", model="gemini-3.8-flash")
    monkeypatch.setattr(p, "sleep_alive", lambda s, alive=None: slept.append(s))
    p.generate(p.build_initial_messages("hi", "hi"), [])
    assert asked[:2] == ["gemini-3.8-flash", model_router.free_tier_chain("gemini")[1]] and not slept


def _stream_client(asked, bodies, fail_first):
    class _Resp:
        status_code = 200

        def iter_lines(self):
            yield 'data: {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}'

        def read(self):
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, method, url, json=None, headers=None):
            asked.append(url.split("/models/")[1].split(":")[0])
            bodies.append(json)
            if len(asked) == 1:
                raise urllib.error.HTTPError(url, fail_first[0], fail_first[1], None, None)
            return _Resp()

    return _Client()


def test_the_next_model_keeps_thinking_off(monkeypatch):
    """Another person's free key (2026-10-28): every walk to another model was sent with no
    thinkingConfig, so that model thought at Google's default in silence past the stall
    window and the person was told 「我這次想太久」. The walk keeps this call's setting."""
    from app.providers import http_client_factory

    for first in ((429, MINUTE), (429, DAILY), (503, "high demand")):
        asked, bodies = [], []
        monkeypatch.setattr(http_client_factory, "make_httpx_client",
                            lambda timeout=None: _stream_client(asked, bodies, first))
        monkeypatch.setattr(model_availability, "_now", lambda: 3_000_000.0 + len(first[1]))
        p = gemini.GeminiAgentProvider(api_key="AQ.fake", model="gemini-3.8-flash")
        p.generate(p.build_initial_messages("hi", "hi"), [])
        assert len(asked) == 2 and asked[1] != asked[0], (first, asked)
        assert bodies[1]["generationConfig"].get("thinkingConfig") == {"thinkingBudget": 0}, first


def test_a_known_wait_keeps_the_request_alive(monkeypatch):
    """Waiting out Google's 「retry in Ns」 is not a stall: the loop is told, slice by slice."""
    p = gemini.GeminiAgentProvider(api_key="AQ.fake", model="gemini-3.8-flash")
    pings = []
    monkeypatch.setattr(gemini.time, "sleep", lambda s: None)
    p.sleep_alive(1.0, alive=lambda: pings.append(1))
    assert len(pings) >= 4


def test_a_connection_that_never_opened_is_not_called_thinking_too_long():
    import httpx

    from app.agent import loop

    assert loop._never_connected(httpx.ConnectTimeout("x"))
    assert loop._never_connected(httpx.ConnectError("x"))
    assert not loop._never_connected(httpx.ReadTimeout("x"))
    assert not loop._never_connected(TimeoutError("provider stalled (75.0s idle / 180s total)"))


def test_a_busy_model_is_skipped_for_a_while(monkeypatch):
    """A free key's gemini-3.8-flash held requests 19-90 s and then said 503 「high demand」
    while 3.5-flash / 3-flash-preview answered in 1-4 s (2026-10-29, measured)."""
    now = [5_000_000.0]
    monkeypatch.setattr(model_availability, "_now", lambda: now[0])
    model_availability.mark_busy("gemini", "gemini-3.8-flash")
    assert "gemini-3.8-flash" in model_availability.unusable("gemini")
    assert gemini._next_free_model("gemini-3.5-flash") != "gemini-3.8-flash"
    now[0] += model_availability.BUSY_SECONDS + 1
    assert "gemini-3.8-flash" not in model_availability.unusable("gemini")


def test_a_stalled_round_goes_once_to_another_model(monkeypatch):
    """The loop's stall used to end the turn 「我這次想太久」; the same round now goes once
    to another model, and only a second stall says so."""
    from app.agent import loop as loop_module
    from app.agent.providers.base import ProviderResponse
    from app.agent.providers.scripted import ScriptedProvider

    class _FirstStalls(ScriptedProvider):
        model = "gemini-3.8-flash"
        calls = 0

        def generate(self, messages, tools, on_delta=None, on_activity=None):
            type(self).calls += 1
            if self.model == "gemini-3.8-flash":
                raise TimeoutError("provider stalled (20.0s idle / 180s total)")
            return ProviderResponse(text="剪好了。", tool_calls=[])

        def step_aside_from_a_stalled_model(self):
            self.model = "gemini-3-flash-preview"
            return self.model

    env = loop_module.run_tool_loop(_FirstStalls([]), "幫我想幾個推廣管道")
    assert "想太久" not in str(env.get("friendly_message")) and _FirstStalls.calls == 2


def test_a_short_answer_keeps_the_tools_of_the_work_before_it():
    from app.agent import tool_selection

    tool_selection.remember_used("conv-short", ["video_find"])
    for answer in ("要", "不用", "好，請繼續做", "好的"):
        assert "video" in tool_selection.select_families(answer, {}, "conv-short"), answer
    assert "video" not in tool_selection.select_families("今天天氣如何", {}, "conv-short")


def test_a_helper_that_waits_too_long_moves_on(monkeypatch):
    """Footage looks and speech waited ~8 minutes on models a free key's Google held for
    90 s each (2026-10-29): a timed-out model is marked busy and the next one asked, and a
    busy model is not asked first."""
    import socket

    asked = []

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}).encode()

    def fake_urlopen(req, timeout=None, context=None):
        model = req.full_url.split("/models/")[1].split(":")[0]
        asked.append(model)
        if model == "gemini-3.8-flash":
            raise urllib.error.URLError(socket.timeout("timed out"))
        return _Resp()

    now = [6_000_000.0]
    monkeypatch.setattr(model_availability, "_now", lambda: now[0])
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    data = gemini.generate_once("gemini-3.8-flash", b"{}", "AQ.fake", timeout=1)
    assert data["candidates"] and asked[0] == "gemini-3.8-flash" and asked[1] != "gemini-3.8-flash"
    assert "gemini-3.8-flash" in model_availability.unusable("gemini")
    asked.clear()
    gemini.generate_once("gemini-3.8-flash", b"{}", "AQ.fake", timeout=1)
    assert asked[0] != "gemini-3.8-flash"             # the busy one is not asked first


def test_a_model_that_refuses_the_thinking_setting_is_asked_without_it(monkeypatch):
    """gemini-3.5-flash-lite answers thinkingBudget 0 with a bare 400 「invalid argument」
    (free key, 2026-10-29) and the person was told 「請求沒被接受」."""
    from app.providers import http_client_factory

    asked, bodies = [], []
    monkeypatch.setattr(gemini, "_NO_THINKING_BUDGET", set())
    INVALID = '{"error": {"code": 400, "message": "Request contains an invalid argument.", "status": "INVALID_ARGUMENT"}}'

    class _Resp:
        status_code = 200

        def iter_lines(self):
            yield 'data: {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}'

        def read(self):
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, method, url, json=None, headers=None):
            asked.append(url.split("/models/")[1].split(":")[0])
            bodies.append(json)
            if "thinkingConfig" in json["generationConfig"]:
                raise urllib.error.HTTPError(url, 400, INVALID, None, None)
            return _Resp()

    monkeypatch.setattr(http_client_factory, "make_httpx_client", lambda timeout=None: _Client())
    p = gemini.GeminiAgentProvider(api_key="AQ.fake", model="gemini-3.5-flash-lite")
    assert p.generate(p.build_initial_messages("hi", "hi"), []).text == "ok"
    assert asked == ["gemini-3.5-flash-lite"] * 2
    p.generate(p.build_initial_messages("hi", "hi"), [])
    assert len(asked) == 3                                 # remembered: asked without it at once
    assert "gemini-3.8-flash" not in gemini._NO_THINKING_BUDGET


def test_a_promise_to_start_cutting_is_not_a_finished_turn():
    from app.agent import completion_claim

    assert completion_claim.promises_future_work("我要開始幫你剪輯這段 2 分鐘的精華影片了。")
    assert not completion_claim.promises_future_work("要不要另外存一份 CapCut 專案？")
    assert not completion_claim.promises_future_work("影片剪好了，存在原本的資料夾。")


def test_a_turn_that_only_looked_and_promised_is_sent_back():
    from app.agent import completion_claim, loop

    assert completion_claim.promises_future_work("沒問題，我來幫你把資料夾裡的影片剪成 2 分鐘的精華。")
    assert not completion_claim.promises_future_work("我來幫你整理重點：1. 房價 2. 利率")
    assert loop._only_looked([{"tool": "video_find"}, {"tool": "file_list"}, {"tool": "video_info"}])
    assert not loop._only_looked([{"tool": "video_find"}, {"tool": "video_edit"}])


def test_a_making_request_answered_after_only_looking_is_sent_back(monkeypatch):
    from app.agent import executor, loop
    from app.agent.providers.base import ProviderResponse, ToolCall
    from app.agent.providers.scripted import ScriptedProvider
    from app.tools import results

    monkeypatch.setattr(executor, "run_tool", lambda name, args, **kw: results.ok("找到 6 支", data={}, verified=True))
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("video_find", {"query": "x"}, "s1")]),
        ProviderResponse(text="沒問題，我可以用資料夾裡的影片幫你剪一支 2 分鐘的精華。"),
        ProviderResponse(text="要不要另外存一份 CapCut 專案？"),
    ])
    res = loop.run_tool_loop(provider, "把這裡面的影片剪2分鐘", conversation_id="ss-1",
                             task_profile={"intent": "edit_video"})
    assert "CapCut" in str(res.get("friendly_message"))


def test_a_walk_tries_the_models_that_answered_lately_first(monkeypatch):
    """A free key's 3.5-flash said 503; the walk went to 3.8-flash and 3.7-flash, which
    each held the round 75 s with nothing back, while 3-flash-preview wrote a long tool
    call in 15 s (2026-10-29, measured). Models that answered go first, models that held
    a request go last - until they answer again."""
    now = [9_000_000.0]
    monkeypatch.setattr(model_availability, "_now", lambda: now[0])
    monkeypatch.setattr(model_availability, "_ANSWER_NOTED", {})
    model_availability._save({})                                          # notes left by other tests
    chain = list(model_router.free_tier_chain("gemini"))
    gemma = [m for m in chain if model_router.brain_only(m)]
    flash = [m for m in chain if not model_router.brain_only(m)]
    first, second, late = flash[0], flash[1], flash[-1]
    assert model_availability.walk_order("gemini", chain) == chain       # no notes: as authored

    model_availability.mark_busy("gemini", first)
    model_availability.mark_busy("gemini", second)
    model_availability.mark_answered("gemini", late)
    model_availability.mark_answered("gemini", gemma[0])                 # last resort stays last
    now[0] += model_availability.BUSY_SECONDS + 1                        # the busy spell is over
    order = model_availability.walk_order("gemini", chain)
    assert order[0] == late and order[len(flash) - 2:len(flash)] == [first, second]
    assert order[len(flash):] == gemma
    assert gemini._next_free_model("gemini-3.5-flash") == late

    now[0] += 200
    model_availability.mark_answered("gemini", first)                    # answered again
    assert model_availability.walk_order("gemini", chain)[0] == first

    now[0] += model_availability.TROUBLED_KEEP_SECONDS + 1               # all of it is old
    assert model_availability.walk_order("gemini", chain) == chain


def test_a_stalled_round_goes_on_until_a_model_answers():
    """On another computer's free key 3.8-flash and 3.7-flash both held the round and the
    turn said 「想太久」 while 3-flash-preview answered that minute (2026-11-02)."""
    from app.agent import loop as loop_module
    from app.agent.providers.base import ProviderResponse
    from app.agent.providers.scripted import ScriptedProvider

    order = ["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3-flash-preview"]

    class _TwoStall(ScriptedProvider):
        model = order[0]

        def generate(self, messages, tools, on_delta=None, on_activity=None):
            if self.model != "gemini-3-flash-preview":
                raise TimeoutError("provider stalled (20.0s idle / 180s total)")
            return ProviderResponse(text="有三個管道可以試。", tool_calls=[])

        def step_aside_from_a_stalled_model(self):
            self.model = order[order.index(self.model) + 1]
            return self.model

    env = loop_module.run_tool_loop(_TwoStall([]), "幫我想幾個推廣管道")
    assert "想太久" not in str(env.get("friendly_message"))


def test_the_last_model_to_stall_is_not_where_the_next_turn_starts():
    """Stalls end the turn only after MAX_STALL_RETRIES other models, and the last one is
    marked too: the next turn had begun on it and waited 71 s (free key, 2026-10-29)."""
    from app.agent import loop as loop_module
    from app.agent.providers.scripted import ScriptedProvider

    stepped = []

    class _AlwaysStalls(ScriptedProvider):
        model = "m0"

        def generate(self, messages, tools, on_delta=None, on_activity=None):
            raise TimeoutError("provider stalled (20.0s idle / 180s total)")

        def step_aside_from_a_stalled_model(self):
            stepped.append(self.model)
            self.model = f"m{len(stepped)}"
            return self.model

    env = loop_module.run_tool_loop(_AlwaysStalls([]), "幫我想幾個推廣管道")
    assert "想太久" in str(env.get("friendly_message"))
    assert stepped == [f"m{i}" for i in range(loop_module.MAX_STALL_RETRIES + 1)]


def test_a_free_key_does_not_start_on_a_model_that_held_its_last_request(monkeypatch):
    now = [20_000_000.0]
    monkeypatch.setattr(model_availability, "_now", lambda: now[0])
    monkeypatch.setattr(model_availability, "_ANSWER_NOTED", {})
    model_availability._save({})
    chain = list(model_router.free_tier_chain("gemini"))
    model_availability.mark_busy("gemini", chain[0])
    now[0] += model_availability.BUSY_SECONDS + 1                       # busy spell over
    assert model_availability.start_model("gemini", chain[0], chain) == chain[0]   # paid: kept
    gemini._note_free_tier('Quota exceeded for metric: generate_content_free_tier_requests')
    assert model_availability.is_free_key("gemini")
    assert model_availability.start_model("gemini", chain[0], chain) == chain[1]
    model_availability.mark_answered("gemini", chain[0])                # it answered again
    assert model_availability.start_model("gemini", chain[0], chain) == chain[0]


def test_another_name_for_a_busy_model_is_busy_too(monkeypatch):
    """gemini-flash-latest is 3.8-flash under another name: with 3.8 busy the footage look
    started on it and waited 90 s (free key, 2026-10-29)."""
    now = [12_000_000.0]
    monkeypatch.setattr(model_availability, "_now", lambda: now[0])
    model_availability._save({})
    model_availability.mark_busy("gemini", "gemini-3.8-flash")
    assert "gemini-flash-latest" in model_availability.unusable("gemini")
    now[0] += model_availability.BUSY_SECONDS + 1
    assert "gemini-flash-latest" not in model_availability.unusable("gemini")
    model_availability.mark_unusable("gemini", "gemini-3.8-flash", "retired_or_unknown")
    assert "gemini-flash-latest" not in model_availability.unusable("gemini")   # a retired id is not the alias


def test_a_film_made_before_the_allowance_ran_out_is_not_thrown_away(monkeypatch):
    """「他想剪另一部，小言就罷工」 (2026-11-02): the cut finished, then the next round found
    every free model spent - and the turn said only 「額度用完了」. The work is reported."""
    from app.agent import executor, loop
    from app.agent.providers.base import ProviderResponse, ToolCall
    from app.agent.providers.scripted import ScriptedProvider
    from app.tools import results

    monkeypatch.setattr(executor, "run_tool", lambda name, args, **kw: results.ok(
        "影片剪好了：派對精華.mp4（29.9 秒），存在 桌面\剪影片", data={}, executed=True, verified=True))

    class _SpentAfterTheCut(ScriptedProvider):
        def generate(self, messages, tools, on_delta=None, on_activity=None):
            if self._i >= 1:
                raise urllib.error.HTTPError("", 429, "no free model left today", None, None)
            return super().generate(messages, tools, on_delta=on_delta, on_activity=on_activity)

    provider = _SpentAfterTheCut([ProviderResponse(tool_calls=[ToolCall("video_edit", {"clips": []}, "c1")])])
    res = loop.run_tool_loop(provider, "幫我把這些影片剪成30秒", conversation_id="q-1")
    said = str(res.get("friendly_message"))
    assert "派對精華.mp4" in said and "額度" in said and "繼續" in said


def test_running_out_with_nothing_done_is_still_the_quota_message():
    from app.agent import loop
    from app.agent.providers.scripted import ScriptedProvider

    class _Spent(ScriptedProvider):
        def generate(self, messages, tools, on_delta=None, on_activity=None):
            raise urllib.error.HTTPError("", 429, "no free model left today", None, None)

    with pytest.raises(urllib.error.HTTPError):
        loop.run_tool_loop(_Spent([]), "幫我把這些影片剪成30秒", conversation_id="q-2")



def test_gemma_is_the_brains_last_resort_never_a_helpers(monkeypatch):
    """Every Gemini model spent: the brain goes on with Gemma 4 on the same key (a user,
    2026-11-02: 「想剪另一部，小言就罷工」); a helper (pictures, sound) does not."""
    flash = [m for m in model_router.free_tier_chain("gemini") if not model_router.brain_only(m)]
    monkeypatch.setattr(model_availability, "unusable", lambda provider: list(flash))
    assert gemini._next_free_model(flash[0]).startswith("gemma-4")
    assert gemini._next_free_model(flash[0], helper=True) == ""


def test_gemma_thinks_minimally_and_its_reasoning_is_never_the_reply():
    p = gemini.GeminiAgentProvider("k", "gemma-4-31b-it")
    assert p._generation_config(with_thinking=True)["thinkingConfig"] == {"thinkingLevel": "minimal"}
    acc = gemini._new_acc()
    gemini._apply_chunk({"candidates": [{"content": {"parts": [
        {"text": "The user wants the Downloads folder.", "thought": True}, {"text": "好的，"}]}}]}, acc)
    assert "".join(acc["text"]) == "好的，"


def test_a_request_too_big_for_gemmas_minute_is_not_sent_to_it(monkeypatch):
    """Gemma 4 takes 16,000 input tokens a minute (measured); a film turn's first request
    was 24,600 - sending it only earns a 429."""
    flash = [m for m in model_router.free_tier_chain("gemini") if not model_router.brain_only(m)]
    monkeypatch.setattr(model_availability, "unusable", lambda provider: list(flash))
    assert gemini._next_free_model(flash[0], request_bytes=20_000).startswith("gemma-4")
    assert gemini._next_free_model(flash[0], request_bytes=90_000) == ""


def test_a_helper_asks_a_model_that_refuses_a_thinking_budget_without_it(monkeypatch):
    """gemini-3.5-flash-lite answers thinkingBudget 0 with a bare 400 「invalid argument」.
    The brain dropped the setting for it; the helpers did not, and on a free key every
    footage look and caption that walked onto it failed (stability check, 2026-11-03)."""
    import io

    sent = []

    class Resp:
        def read(self):
            return json.dumps({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=0, context=None):
        body = json.loads(req.data.decode())
        sent.append(("thinkingConfig" in body.get("generationConfig", {}),
                     req.full_url.split("/models/")[1].split(":")[0]))
        if "thinkingConfig" in body.get("generationConfig", {}):
            bad = '{"error": {"code": 400, "message": "Request contains an invalid argument."}}'
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(bad.encode()))
        return Resp()

    monkeypatch.setattr(gemini, "_NO_THINKING_BUDGET", set())
    monkeypatch.setattr(model_availability, "unusable", lambda *_a, **_k: [])
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    body = json.dumps({"contents": [], "generationConfig": {"thinkingConfig": {"thinkingBudget": 0},
                                                           "temperature": 0.2}}).encode()
    out = gemini.generate_once("gemini-3.5-flash-lite", body, "AQ.fake", timeout=5)
    assert out["candidates"][0]["content"]["parts"][0]["text"] == "ok"
    assert sent == [(True, "gemini-3.5-flash-lite"), (False, "gemini-3.5-flash-lite")]
    sent.clear()
    gemini.generate_once("gemini-3.5-flash-lite", body, "AQ.fake", timeout=5)
    assert sent == [(False, "gemini-3.5-flash-lite")]          # remembered: asked without it at once


def test_pro_on_a_free_key_hands_over_along_the_free_chain(monkeypatch):
    """A writing request picked gemini-3.1-pro-preview; the free key answered 「limit: 0」.
    The usual fallbacks (fast / vision) were spent or busy, so Pro was retried four times
    and the turn failed while other free models still had allowance (2026-11-03)."""
    from app.providers import http_client_factory

    asked, slept = [], []
    pro_refusal = ('{"error": {"code": 429, "message": "You exceeded your current quota. Quota exceeded for '
                   'metric: generativelanguage.googleapis.com/generate_content_free_tier_input_token_count, '
                   'limit: 0, model: gemini-3.1-pro"}}')
    chain = model_router.free_tier_chain("gemini")
    spent = set(chain[:3])                                   # 3.8 / 3.7 / 3.6 gone for the day
    open_model = chain[3]

    class _Resp:
        status_code = 200

        def iter_lines(self):
            yield 'data: {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}'

        def read(self):
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, method, url, json=None, headers=None):
            model = url.split("/models/")[1].split(":")[0]
            asked.append(model)
            if "pro" in model:
                raise urllib.error.HTTPError(url, 429, pro_refusal, None, None)
            return _Resp()

    usual = {model_router.select_model("gemini", model_router.FAST),
             model_router.select_model("gemini", model_router.VISION)}
    real_unusable = model_availability.unusable
    monkeypatch.setattr(model_availability, "unusable",
                        lambda p: sorted((set(real_unusable(p)) | spent | usual) - {open_model}))
    # The known-good list held only the usual models, all spent or busy.
    monkeypatch.setattr(model_availability, "candidates", lambda *a, **k: sorted(spent | usual))
    monkeypatch.setattr(http_client_factory, "make_httpx_client", lambda timeout=None: _Client())
    p = gemini.GeminiAgentProvider(api_key="AQ.fake", model="gemini-3.1-pro-preview")
    monkeypatch.setattr(p, "sleep_alive", lambda s, alive=None: slept.append(s))
    p.generate(p.build_initial_messages("寫一篇短文", "寫一篇短文"), [])
    assert asked.count("gemini-3.1-pro-preview") == 1 and asked[-1] not in spent and not slept


def test_with_every_model_busy_the_one_back_first_is_waited_for(monkeypatch):
    """Right after the 16:00 reset (free-key check, 2026-11-03) the first model was out of
    this minute's 5 requests and every other one answered 503 「high demand」: the walk
    ended backing off on a busy model and the turn failed. The model whose minute comes
    back first is waited for and asked again."""
    from app.providers import http_client_factory

    asked, slept = [], []
    first = "gemini-3.8-flash"

    class _Resp:
        status_code = 200

        def iter_lines(self):
            yield 'data: {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}'

        def read(self):
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, method, url, json=None, headers=None):
            model = url.split("/models/")[1].split(":")[0]
            asked.append(model)
            if model == asked[0]:            # whichever model the turn starts on
                if asked.count(model) == 1:
                    raise urllib.error.HTTPError(url, 429, MINUTE, None, None)
                return _Resp()
            raise urllib.error.HTTPError(url, 503, "high demand", None, None)

    monkeypatch.setattr(http_client_factory, "make_httpx_client", lambda timeout=None: _Client())
    monkeypatch.setattr(model_availability, "_now", lambda: 3_100_000.0)
    monkeypatch.setattr(model_availability, "mark_busy", lambda *a, **k: None)
    p = gemini.GeminiAgentProvider(api_key="AQ.fake", model=first)
    monkeypatch.setattr(p, "sleep_alive", lambda s, alive=None: slept.append(s))
    out = p.generate(p.build_initial_messages("hi", "hi"), [])
    assert out.text == "ok" and asked[-1] == asked[0] and asked.count(asked[0]) == 2
    assert len(set(asked)) > 2, asked                # the busy ones were walked past, not retried
    assert any(5 <= s <= 9 for s in slept), slept


def test_a_busy_brain_is_said_to_be_busy_not_our_fault():
    from app.agent import router

    def boom():
        raise urllib.error.HTTPError("x", 503, '{"error": {"code": 503, "message": "high demand"}}', None, None)

    out = router._run_loop_safely(boom, "c")
    assert out["meta"]["reason"] == "overloaded"
    assert "忙" in out["friendly_message"] and "小言這邊" not in out["friendly_message"]
