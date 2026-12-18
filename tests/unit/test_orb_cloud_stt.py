from __future__ import annotations

import numpy as np

from app.orb import cloud_stt


def test_cloud_stt_default_timeout_covers_observed_healthy_latency():
    assert 1.8 <= cloud_stt._TIMEOUT_S <= 2.3


def test_cloud_stt_parses_supported_language_tag():
    assert cloud_stt._tagged_transcript("zh-TW|Friday 早安") == ("zh-TW", "Friday 早安")
    assert cloud_stt._tagged_transcript("en|please open YouTube") == (
        "en", "please open YouTube")


class _Resp:
    def __init__(self, status_code=200, data=None):
        self.status_code = status_code
        self._data = data or {}

    def json(self):
        return self._data


class _Client:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def close(self):
        return None

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "json": json, "headers": headers or {},
                           "timeout": timeout})
        return self.responses.pop(0)


def test_cloud_stt_prefers_generate_content(monkeypatch):
    """Measured on the same 3.9s clip, three runs each: generateContent 0.95-1.32s,
    Interactions 4.87-5.07s, identical transcript. Interactions ignores
    thinkingConfig and burns ~665 thought tokens on a mechanical task."""
    client = _Client([_Resp(200, {"candidates": [
        {"content": {"parts": [{"text": "zh-TW|Friday 早安"}]}}]})])
    monkeypatch.setattr(cloud_stt.keystore, "get_api_key", lambda provider: "k")
    monkeypatch.setattr(cloud_stt.http_client_factory, "make_httpx_client", lambda timeout: client)

    res = cloud_stt.transcribe(np.zeros(1600, dtype=np.float32), wake_name="Friday")

    assert res["ok"] is True
    assert res["text"] == "Friday 早安"
    assert res["source"] == "generateContent"
    assert res["language"] == "zh-TW"
    assert ":generateContent" in client.calls[0]["url"]
    parts = client.calls[0]["json"]["contents"][0]["parts"]
    assert parts[1]["inline_data"]["mime_type"] == "audio/wav"
    assert client.calls[0]["timeout"]        # the request carries its own deadline
    prompt = parts[0]["text"]
    assert "Threads" in prompt
    assert "脆文" in prompt
    assert "YouTube" in prompt
    assert "LINE" in prompt
    assert "楊梅" in prompt
    assert "熱血音樂" not in prompt
    assert "開啟 YouTube" not in prompt
    assert "整理成 PDF" not in prompt
    assert "使用者詞" not in prompt


def test_cloud_stt_falls_back_to_interactions(monkeypatch):
    """Making generateContent primary must not remove the second chance the old
    ordering provided."""
    monkeypatch.setenv("XIAOYAN_STT_MODEL", "gemini-3.1-flash-lite")   # one model: endpoints only
    client = _Client(
        [
            _Resp(404, {"error": "not found"}),
            _Resp(200, {"output_text": "小言 早安"}),
        ]
    )
    monkeypatch.setattr(cloud_stt.keystore, "get_api_key", lambda provider: "k")
    monkeypatch.setattr(cloud_stt.http_client_factory, "make_httpx_client", lambda timeout: client)

    res = cloud_stt.transcribe(np.zeros(1600, dtype=np.float32), wake_name="小言")

    assert res["ok"] is True
    assert res["text"] == "小言 早安"
    assert res["source"] == "interactions"
    assert ":generateContent" in client.calls[0]["url"]
    assert "/interactions" in client.calls[1]["url"]


def test_cloud_stt_caches_missing_interactions_endpoint(monkeypatch):
    """A dead fallback is not retried on every utterance."""
    monkeypatch.setenv("XIAOYAN_STT_MODEL", "gemini-3.1-flash-lite")   # one model: endpoints only
    ok = {"candidates": [{"content": {"parts": [{"text": "小言 早安"}]}}]}
    first = _Client([
        _Resp(500, {"error": "boom"}),          # generateContent stumbles once
        _Resp(404, {"error": "not found"}),     # interactions is not there at all
        _Resp(200, ok),                          # second utterance: straight through
    ])
    calls = []
    monkeypatch.setattr(cloud_stt, "_INTERACTIONS_DISABLED_UNTIL", 0.0)
    # Only a Gemini key: this test is about the two Gemini endpoints, not about the
    # second ear that a configured OpenAI key would add.
    monkeypatch.setattr(cloud_stt.keystore, "get_api_key",
                        lambda provider: "k" if provider == "gemini" else "")
    monkeypatch.setattr(
        cloud_stt.http_client_factory,
        "make_httpx_client",
        lambda timeout: calls.append(timeout) or first,
    )

    assert cloud_stt.transcribe(np.zeros(1600, dtype=np.float32), wake_name="小言")["ok"] is False
    assert cloud_stt.transcribe(np.zeros(1600, dtype=np.float32), wake_name="小言")["ok"] is True

    assert ":generateContent" in first.calls[0]["url"]
    assert "/interactions" in first.calls[1]["url"]
    assert ":generateContent" in first.calls[2]["url"]
    assert len(first.calls) == 3                 # the dead endpoint is not tried again
    assert len(calls) == 1


def test_cloud_stt_reconnects_once_after_stale_keepalive(monkeypatch):
    class RemoteProtocolError(Exception):
        pass

    stale = _Client([])
    stale.post = lambda *args, **kwargs: (_ for _ in ()).throw(RemoteProtocolError("stale"))
    fresh = _Client([_Resp(200, {"candidates": [
        {"content": {"parts": [{"text": "Friday 早安"}]}}]})])
    clients = [stale, fresh]
    monkeypatch.setattr(cloud_stt, "_INTERACTIONS_DISABLED_UNTIL", 0.0)
    # A Gemini key only: with both keys the other ear listens at the same time, on the
    # same clients this test counts.
    monkeypatch.setattr(cloud_stt.keystore, "get_api_key",
                        lambda provider: "k" if provider == "gemini" else "")
    monkeypatch.setattr(
        cloud_stt.http_client_factory,
        "make_httpx_client",
        lambda timeout: clients.pop(0),
    )

    result = cloud_stt.transcribe(np.zeros(1600, dtype=np.float32), wake_name="Friday")

    assert result["ok"] is True
    assert result["text"] == "Friday 早安"
    assert result["reconnected"] is True
    assert clients == []


def test_cloud_stt_does_not_double_wait_on_read_timeout(monkeypatch):
    class ReadTimeout(Exception):
        pass

    client = _Client([])
    client.post = lambda *args, **kwargs: (_ for _ in ()).throw(ReadTimeout("slow"))
    factory_calls = []
    # Only a Gemini key: this test measures the Gemini path's own retry, not the
    # second ear that a configured OpenAI key would add.
    monkeypatch.setattr(cloud_stt.keystore, "get_api_key",
                        lambda provider: "k" if provider == "gemini" else "")
    monkeypatch.setattr(
        cloud_stt.http_client_factory,
        "make_httpx_client",
        lambda timeout: factory_calls.append(timeout) or client,
    )

    result = cloud_stt.transcribe(np.zeros(1600, dtype=np.float32), wake_name="Friday")

    assert result["ok"] is False
    # The class name alone named nothing that could be acted on; the message says
    # which failure it was.
    assert result["reason"].startswith("ReadTimeout")
    assert "slow" in result["reason"]
    assert len(factory_calls) == 1


def test_speech_uses_the_measured_transcription_model(monkeypatch):
    """Not the brain's FAST tier: 3.8-flash ran past the socket deadline on 32 of 46
    utterances and heard words in 9 of 20 noise clips (2026-11-04)."""
    from app.agent import model_availability

    monkeypatch.delenv("XIAOYAN_STT_MODEL", raising=False)
    monkeypatch.setattr(model_availability, "unusable", lambda provider, **kw: [])
    assert cloud_stt._model() == "gemini-3.1-flash-lite"
    monkeypatch.setattr(model_availability, "unusable",
                        lambda provider, **kw: ["gemini-3.1-flash-lite"])
    assert cloud_stt._model() == "gemini-3.5-flash"


_HEARD = {"candidates": [{"content": {"parts": [{"text": "zh-TW|小言 早安"}]}}]}
_AUDIO = np.zeros(1600, dtype=np.float32)


def _gemini_only(monkeypatch, client):
    monkeypatch.delenv("XIAOYAN_STT_MODEL", raising=False)
    monkeypatch.setattr(cloud_stt, "_KEY_PAUSED_UNTIL", 0.0)
    monkeypatch.setattr(cloud_stt.keystore, "get_api_key",
                        lambda provider: "k" if provider == "gemini" else "")
    monkeypatch.setattr(cloud_stt.http_client_factory, "make_httpx_client", lambda timeout: client)


def _quota(quota_id, retry="30s", value="20"):
    return {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota", "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
         "violations": [{"quotaId": quota_id, "quotaValue": value}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry}]}}


def test_speech_asks_for_the_least_thinking_the_model_takes(monkeypatch):
    """A budget of 0 was written into the request for every model. One that refuses a
    budget answered 400 to every sentence, and each went to the slow endpoint."""
    from app.agent.providers import gemini

    client = _Client([_Resp(200, _HEARD), _Resp(200, _HEARD)])
    _gemini_only(monkeypatch, client)
    first = cloud_stt._model()
    cloud_stt.transcribe(_AUDIO, wake_name="小言")
    assert client.calls[0]["json"]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}
    gemini._NO_THINKING_BUDGET.add(first)                # the brain or a helper learned it
    cloud_stt.transcribe(_AUDIO, wake_name="小言")
    assert "thinkingConfig" not in client.calls[1]["json"]["generationConfig"]


def test_a_refused_thinking_budget_is_learned_and_the_same_model_asked_again(monkeypatch):
    from app.agent import model_facts

    refused = {"error": {"code": 400, "status": "INVALID_ARGUMENT",
                         "message": "Request contains an invalid argument."}}
    client = _Client([_Resp(400, refused), _Resp(200, _HEARD), _Resp(200, _HEARD)])
    _gemini_only(monkeypatch, client)
    model = cloud_stt._model()
    res = cloud_stt.transcribe(_AUDIO, wake_name="小言")
    assert res["ok"] and res["text"] == "小言 早安" and res["source"] == "generateContent"
    assert [f"{model}:generateContent" in c["url"] for c in client.calls] == [True, True]
    assert "thinkingConfig" not in client.calls[1]["json"]["generationConfig"]
    assert model_facts.known("gemini", model, model_facts.NO_THINKING_BUDGET) is True
    # The next sentence pays nothing: one request, no budget.
    assert cloud_stt.transcribe(_AUDIO, wake_name="小言")["ok"] and len(client.calls) == 3
    assert "thinkingConfig" not in client.calls[2]["json"]["generationConfig"]


def test_a_400_that_is_not_about_thinking_does_not_teach_anything(monkeypatch):
    from app.agent import model_facts

    refused = {"error": {"code": 400, "status": "INVALID_ARGUMENT",
                         "message": "Request contains an invalid argument."}}
    client = _Client([_Resp(400, refused), _Resp(400, refused), _Resp(404, {"error": "gone"})])
    _gemini_only(monkeypatch, client)
    monkeypatch.setattr(cloud_stt, "_INTERACTIONS_DISABLED_UNTIL", 0.0)
    model = cloud_stt._model()
    assert cloud_stt.transcribe(_AUDIO, wake_name="小言")["ok"] is False
    assert model_facts.known("gemini", model, model_facts.NO_THINKING_BUDGET) is None


def test_a_model_spent_for_the_day_is_not_asked_first_on_the_next_sentence(monkeypatch):
    """Speech wrote nothing down: with a free key's day on the first model used up, every
    sentence paid a refused request before the second model heard it."""
    from app.agent import model_availability

    client = _Client([_Resp(429, _quota("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "19h53m11s")),
                      _Resp(200, _HEARD), _Resp(200, _HEARD)])
    _gemini_only(monkeypatch, client)
    first, second = cloud_stt._models()[:2]
    assert cloud_stt.transcribe(_AUDIO, wake_name="小言")["text"] == "小言 早安"
    assert first in model_availability.spent_today("gemini")
    res = cloud_stt.transcribe(_AUDIO, wake_name="小言")
    assert res["ok"] and res["model"] == second and len(client.calls) == 3
    assert f"{second}:generateContent" in client.calls[2]["url"]


def test_a_minute_used_up_is_remembered_for_that_minute(monkeypatch):
    from app.agent.providers import gemini

    client = _Client([_Resp(429, _quota("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "18s")),
                      _Resp(200, _HEARD), _Resp(200, _HEARD)])
    _gemini_only(monkeypatch, client)
    first, second = cloud_stt._models()[:2]
    assert cloud_stt.transcribe(_AUDIO, wake_name="小言")["ok"]
    assert first in gemini.minute_used_up()
    assert cloud_stt.transcribe(_AUDIO, wake_name="小言")["model"] == second
    assert f"{second}:generateContent" in client.calls[2]["url"]


def test_a_busy_speech_model_rests_for_seconds_not_a_quarter_of_an_hour(monkeypatch):
    """The brain's busy mark lasts 15 minutes - right for a brain with six other models.
    Speech has two or three: one 「high demand」 must not take cloud recognition away."""
    import time

    from app.agent import model_availability
    from app.agent.providers import gemini

    busy = {"error": {"code": 503, "status": "UNAVAILABLE", "message": "high demand"}}
    client = _Client([_Resp(503, busy), _Resp(200, _HEARD)])
    _gemini_only(monkeypatch, client)
    first, second = cloud_stt._models()[:2]
    res = cloud_stt.transcribe(_AUDIO, wake_name="小言")
    assert res["ok"] and res["model"] == second            # the next model heard it
    assert first not in model_availability.unusable("gemini")
    assert first in gemini.minute_used_up()                 # resting, in this process
    assert gemini._MINUTE_OUT[first] - time.time() <= cloud_stt._BUSY_REST_S + 1


def test_a_model_slow_twice_in_a_row_steps_aside_for_the_next(monkeypatch):
    class ReadTimeout(Exception):
        pass

    class _Slow(_Client):
        def post(self, url, json=None, headers=None, timeout=None):
            self.calls.append({"url": url})
            if len(self.calls) <= 2:
                raise ReadTimeout("slow")
            return _Resp(200, _HEARD)

    client = _Slow([])
    _gemini_only(monkeypatch, client)
    monkeypatch.setattr(cloud_stt, "_SLOW_IN_A_ROW", {})
    first, second = cloud_stt._models()[:2]
    assert cloud_stt.transcribe(_AUDIO, wake_name="小言")["ok"] is False      # once: could be chance
    assert cloud_stt._model() == first
    assert cloud_stt.transcribe(_AUDIO, wake_name="小言")["ok"] is False      # twice in a row
    res = cloud_stt.transcribe(_AUDIO, wake_name="小言")
    assert res["ok"] and res["model"] == second
    assert f"{second}:generateContent" in client.calls[2]["url"]


def test_one_slow_answer_between_good_ones_changes_nothing(monkeypatch):
    class ReadTimeout(Exception):
        pass

    class _Mixed(_Client):
        def post(self, url, json=None, headers=None, timeout=None):
            self.calls.append({"url": url})
            if len(self.calls) in (1, 3):
                raise ReadTimeout("slow")
            return _Resp(200, _HEARD)

    client = _Mixed([])
    _gemini_only(monkeypatch, client)
    monkeypatch.setattr(cloud_stt, "_SLOW_IN_A_ROW", {})
    first = cloud_stt._model()
    for _ in range(4):
        cloud_stt.transcribe(_AUDIO, wake_name="小言")
    assert all(f"{first}:generateContent" in c["url"] for c in client.calls)


def test_a_quota_refusal_is_not_asked_again_on_the_other_endpoint(monkeypatch):
    """Every model out of this minute's requests: the slow endpoint would say the same
    429, 4-5 seconds later. The refusal is the answer (then the local recogniser)."""
    minute = _quota("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "18s")
    client = _Client([_Resp(429, minute), _Resp(429, minute), _Resp(429, minute)])
    _gemini_only(monkeypatch, client)
    monkeypatch.setattr(cloud_stt, "_INTERACTIONS_DISABLED_UNTIL", 0.0)
    res = cloud_stt.transcribe(_AUDIO, wake_name="小言")
    assert res["ok"] is False and res["reason"].startswith("generate_429")
    assert all(":generateContent" in c["url"] for c in client.calls)


def test_nothing_is_sent_while_every_transcription_model_is_resting(monkeypatch):
    """Measured on a free key: one model out of this minute's requests, the other out of
    today's - and every sentence asked both again before the local recogniser got it."""
    minute = _quota("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "18s")
    day = _quota("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "19h53m11s")
    client = _Client([_Resp(429, minute), _Resp(429, day)])
    _gemini_only(monkeypatch, client)
    # (The brain's own model was spent too on that key: only the two speech models here.)
    monkeypatch.setattr(cloud_stt.model_router, "select_model", lambda *a, **k: "")
    first = cloud_stt.transcribe(_AUDIO, wake_name="小言")
    assert first["ok"] is False and len(client.calls) == 2
    again = cloud_stt.transcribe(_AUDIO, wake_name="小言")
    assert again["ok"] is False and again["reason"] == "gemini_models_resting"
    assert len(client.calls) == 2                         # nothing more was sent
    assert cloud_stt.available()                          # and it comes back by itself


def test_a_refusal_with_the_slow_endpoint_gone_is_not_an_empty_transcript(monkeypatch):
    # It fell through and was reported ok with no words - 「nobody spoke」.
    import time

    client = _Client([_Resp(500, {"error": "boom"})])
    _gemini_only(monkeypatch, client)
    monkeypatch.setenv("XIAOYAN_STT_MODEL", "gemini-3.1-flash-lite")
    monkeypatch.setattr(cloud_stt, "_INTERACTIONS_DISABLED_UNTIL", time.time() + 600)
    res = cloud_stt.transcribe(_AUDIO, wake_name="小言")
    assert res["ok"] is False and res["reason"].startswith("generate_500")


def test_the_keys_monthly_cap_is_asked_once_not_on_every_sentence(monkeypatch):
    cap = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                     "message": "Your project has exceeded its monthly spending cap."}}
    client = _Client([_Resp(429, cap)])
    _gemini_only(monkeypatch, client)
    first = cloud_stt.transcribe(_AUDIO, wake_name="小言")
    assert first["ok"] is False and "spend_cap" in first["reason"]
    assert len(client.calls) == 1                         # no other model, no other endpoint
    again = cloud_stt.transcribe(_AUDIO, wake_name="小言")
    assert again["ok"] is False and again["reason"] == "gemini_spend_cap"
    assert len(client.calls) == 1                         # nothing sent for ten minutes


def test_a_spent_transcription_model_hands_the_audio_to_the_next(monkeypatch):
    from app.agent import model_availability

    monkeypatch.delenv("XIAOYAN_STT_MODEL", raising=False)
    monkeypatch.setattr(model_availability, "unusable", lambda provider, **kw: [])
    client = _Client([
        _Resp(429, {"error": "quota"}),
        _Resp(200, {"candidates": [{"content": {"parts": [{"text": "zh-TW|小言 早安"}]}}]}),
    ])
    monkeypatch.setattr(cloud_stt.keystore, "get_api_key",
                        lambda provider: "k" if provider == "gemini" else "")
    monkeypatch.setattr(cloud_stt.http_client_factory, "make_httpx_client", lambda timeout: client)

    res = cloud_stt.transcribe(np.zeros(1600, dtype=np.float32), wake_name="小言")

    assert res["ok"] is True and res["text"] == "小言 早安"
    assert "gemini-3.1-flash-lite:generateContent" in client.calls[0]["url"]
    assert "gemini-3.5-flash:generateContent" in client.calls[1]["url"]
