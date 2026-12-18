from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace
from urllib.error import URLError

import numpy as np
import pytest

from app.agent import (
    cancellation,
    direct_local_tasks,
    interrupt_controller,
    router,
    weather_direct,
)
from app.agent.skills import youtube_play
from app.api import chat as chat_api
from app.api import voice as voice_api
from app.interfaces.input import voice_input
from app.orb import app as orb_app
from app.orb import voice_native as native
from app.tools.results import ToolResult
from app.voice import acceptance


def _listener(tmp_path, callback):
    return native.NativeVoice(
        str(tmp_path), "", callback, lambda: "Friday", lambda _status: None
    )


def test_active_coherent_command_is_not_overturned_by_low_acoustic_confidence():
    decision = acceptance.decide(
        "打開 YouTube 播放音樂",
        wake_name="Friday",
        active_conversation=True,
        wake_matched=False,
        avg_logprob=-2.0,
        no_speech_prob=0.8,
        candidate_gate={"ok": False, "reason": "low_confidence"},
        confidence=0.31,
    )

    assert decision.status == "accepted"
    assert decision.reason == "active_semantic_override"


def test_web_voice_route_uses_the_same_final_acceptance_decision():
    routed = voice_input.route_utterance(
        "打開 YouTube 播放音樂",
        conversation_id="voice-active",
        confidence=0.31,
        needs_wakeword=False,
        wake_name="Friday",
    )

    assert routed["route"] == "command"
    assert routed["voice_decision"]["status"] == "accepted"


def test_one_utterance_id_produces_one_callback_and_distinct_ids_are_allowed(tmp_path):
    calls: list[tuple[str, str]] = []
    listener = _listener(tmp_path, lambda text, utterance_id: calls.append((text, utterance_id)))

    listener._dispatch_text("打開 YouTube", "local", utterance_id="utterance-1")
    listener._dispatch_text("打開 YouTube", "callback-reentry", utterance_id="utterance-1")
    listener._dispatch_text("打開 YouTube", "new-utterance", utterance_id="utterance-2")

    assert calls == [
        ("打開 YouTube", "utterance-1"),
        ("打開 YouTube", "utterance-2"),
    ]


def test_fifty_utterances_each_produce_exactly_one_callback(tmp_path):
    calls: list[tuple[str, str]] = []
    listener = _listener(tmp_path, lambda text, utterance_id: calls.append((text, utterance_id)))

    for index in range(50):
        utterance_id = f"field-utterance-{index}"
        listener._dispatch_text("幫我查楊梅天氣", "local", utterance_id=utterance_id)
        listener._dispatch_text(
            "幫我查楊梅天氣", "callback-reentry", utterance_id=utterance_id
        )

    assert len(calls) == 50
    assert {utterance_id for _text, utterance_id in calls} == {
        f"field-utterance-{index}" for index in range(50)
    }


def test_twenty_recent_tts_echoes_never_become_commands(tmp_path, monkeypatch):
    calls: list[tuple[str, str]] = []
    listener = _listener(tmp_path, lambda text, utterance_id: calls.append((text, utterance_id)))
    monkeypatch.setattr(native.voice_out, "is_recent_echo", lambda _text: True)

    for index in range(20):
        listener._dispatch_text(
            f"好的，我現在幫您處理第 {index + 1} 件事情",
            "speaker-loopback",
            utterance_id=f"echo-{index}",
        )

    assert calls == []


def test_custom_assistant_name_is_the_only_wake_name():
    routed = voice_input.route_utterance(
        "雅典娜 幫我查楊梅天氣",
        conversation_id="custom-wake-name",
        confidence=0.92,
        needs_wakeword=True,
        wake_name="雅典娜",
    )

    assert routed["route"] == "command"
    assert routed["command"] == "幫我查楊梅天氣"
    assert routed["wake_triggered"] is True

    legacy_name = voice_input.route_utterance(
        "Friday 幫我查楊梅天氣",
        conversation_id="legacy-wake-name-must-not-match",
        confidence=0.92,
        needs_wakeword=True,
        wake_name="雅典娜",
    )
    assert legacy_name["route"] == "needs_wakeword"


def test_callback_type_error_is_not_mistaken_for_an_old_callback_signature(tmp_path):
    calls = []

    def callback(text, utterance_id):
        calls.append((text, utterance_id))
        raise TypeError("callback implementation failed")

    listener = _listener(tmp_path, callback)

    with pytest.raises(TypeError, match="callback implementation failed"):
        listener._dispatch_text("早安", "local", utterance_id="utterance-error")

    assert calls == [("早安", "utterance-error")]


@pytest.mark.parametrize("sample_rate", [44100.0, 48000.0])
def test_native_microphone_rate_is_opened_then_resampled_to_16khz(tmp_path, sample_rate):
    opened = []

    class Stream:
        def __init__(self, **kwargs):
            opened.append(kwargs)

        def start(self):
            return None

        def read(self, frames):
            return np.ones((frames, 1), dtype=np.float32), False

        def stop(self):
            return None

        def close(self):
            return None

    class SD:
        InputStream = Stream

        class default:
            device = (0, None)

        @staticmethod
        def query_devices(index=None, kind=None):
            item = {
                "name": "Laptop Microphone",
                "max_input_channels": 2,
                "default_samplerate": sample_rate,
            }
            return item if index is not None else [item]

    stream = _listener(tmp_path, lambda _text: None)._open_input_stream(SD, 480)
    audio, overflowed = stream.read(16000)

    assert opened[0]["samplerate"] == sample_rate
    assert opened[0]["blocksize"] == round(sample_rate * native.BLOCK_S)
    assert audio.shape == (16000, 1)
    assert overflowed is False


def test_loopback_and_line_inputs_are_never_primary_microphones():
    class SD:
        class default:
            device = (0, None)

        @staticmethod
        def query_devices(index=None, kind=None):
            devices = [
                {"name": "Stereo Mix", "max_input_channels": 2},
                {"name": "Line Input", "max_input_channels": 2},
                {"name": "Laptop Microphone", "max_input_channels": 1},
            ]
            return devices[index] if index is not None else devices

    assert native.NativeVoice._input_device_candidates(SD) == [(2, "Laptop Microphone")]


def test_environment_sound_cannot_reopen_a_locked_speech_tail():
    # Once a real pause has crossed the tail lock, even a loud fan/table pulse
    # belongs to the next utterance and cannot extend the completed segment.
    assert native._should_hold_speech_tail(
        rms=0.4,
        thresh=0.02,
        peak=0.12,
        silence=native.VOICE_TAIL_LOCK_S,
        speech_len=max(native.MIN_SPEECH_S, 0.5),
    ) is True


def test_stop_and_new_task_takeover_flip_cancel_token_under_one_second():
    for text in ("停", "取消", "等一下", "幫我打開 LINE"):
        cid = "p0-interrupt-" + str(abs(hash(text)))
        cancellation.start(cid)
        started = time.perf_counter()
        result = interrupt_controller.handle(cid, text)
        elapsed = time.perf_counter() - started

        assert result["handled"] is True
        assert cancellation.is_cancelled(cid) is True
        assert elapsed < 1.0


@pytest.mark.parametrize("message", ["現在幾點", "今天日期"])
def test_simple_local_route_starts_under_three_seconds_without_provider(message):
    started = time.perf_counter()
    result = direct_local_tasks.maybe_handle(message, "p0-fast-route")
    elapsed = time.perf_counter() - started

    assert result is not None
    assert result["meta"]["route_class"] == "deterministic"
    assert result["meta"]["tool_loop"] is False
    assert elapsed < 3.0


@pytest.mark.parametrize(
    ("message", "reason", "tool_name"),
    [
        ("打開 Gmail", "direct_open_site", "browser_navigate"),
        ("打開 LINE", "direct_open_app", "desktop_open_app"),
    ],
)
def test_open_site_and_app_routes_start_under_three_seconds(
    monkeypatch, message, reason, tool_name
):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="ok", verified=True, data=args)

    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)
    started = time.perf_counter()
    result = direct_local_tasks.maybe_handle(message, "p0-fast-open")
    elapsed = time.perf_counter() - started

    assert result is not None
    assert result["meta"]["reason"] == reason
    assert result["meta"]["route_class"] == "deterministic"
    assert result["meta"]["tool_loop"] is False
    assert calls[0][0] == tool_name
    assert elapsed < 3.0


def test_weather_route_starts_under_three_seconds(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="楊梅目前晴朗", verified=True)

    monkeypatch.setattr(weather_direct.registry, "dispatch", fake_dispatch)
    started = time.perf_counter()
    result = weather_direct.maybe_handle("楊梅今天天氣如何", "p0-fast-weather")
    elapsed = time.perf_counter() - started

    assert result is not None
    assert result["meta"]["reason"] == "weather_direct"
    assert calls[0][0] == "weather"
    assert elapsed < 3.0


def test_youtube_play_route_starts_under_three_seconds(monkeypatch):
    from app.agent import executor
    from app.browser import youtube_search

    calls = []
    monkeypatch.setattr(
        youtube_search,
        "fetch_results",
        lambda _query, **_kwargs: [
            {"video_id": "AAAAAAAAAAA", "title": "熱血音樂", "length_seconds": 240}
        ],
    )
    monkeypatch.setattr(
        executor,
        "run_tool",
        lambda name, payload, confirmed=False: calls.append((name, payload))
        or SimpleNamespace(success=True, error_type=None),
    )
    started = time.perf_counter()
    result = youtube_play.run("播放熱血音樂", "p0-fast-youtube")
    elapsed = time.perf_counter() - started

    assert result is not None
    assert result["meta"]["reason"] == "youtube_play"
    assert calls[0][0] == "browser_navigate"
    assert elapsed < 3.0


class _AcceptedThenDisconnected:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def __iter__(self):
        yield b'data: {"event":"accepted"}\n'
        yield b"\n"
        raise URLError("stream disconnected")


class _JsonResponse:
    status = 200

    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


def test_sse_disconnect_after_accepted_polls_original_result_without_resubmit(monkeypatch):
    urls = []

    def urlopen(request, timeout=180):
        urls.append(request.full_url)
        if request.full_url.endswith("/api/chat/stream"):
            return _AcceptedThenDisconnected()
        if "/api/chat/result?" in request.full_url:
            return _JsonResponse({
                "ok": True,
                "status": "completed",
                "result": {"display_text": "原任務已完成", "status": "done"},
            })
        raise AssertionError(f"unexpected resubmit: {request.full_url}")

    monkeypatch.setattr(orb_app.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(
        orb_app,
        "_post_chat",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("accepted request must never be submitted again")
        ),
    )

    result = orb_app._post_chat_stream(
        "打開 YouTube", "orb", request_id="stable-request-id"
    )

    assert result["display"] == "原任務已完成"
    assert len([url for url in urls if url.endswith("/api/chat/stream")]) == 1
    assert len([url for url in urls if "/api/chat/result?" in url]) == 1


def test_sync_and_stream_adapters_use_identical_shared_turn_decision(monkeypatch):
    calls = []

    def shared_core(message, conversation_id="", *, source="local", client_mode="",
                    _emitter=None, _metrics=None):
        calls.append((message, conversation_id, source, client_mode))
        return {
            "status": "done",
            "friendly_message": "共同核心結果",
            "meta": {"reason": "shared_core"},
        }

    monkeypatch.setattr(router, "_ensure_conversation", lambda value: value or "same-conv")
    monkeypatch.setattr(router, "_execute_turn_core", shared_core)

    sync_result = router.handle_chat(
        "打開 LINE", "same-conv", source="local", client_mode="voice_direct"
    )
    frames = list(router.handle_chat_stream(
        "打開 LINE", "same-conv", source="local", client_mode="voice_direct"
    ))
    stream_result = json.loads(frames[-1][6:].strip())["result"]

    assert sync_result["meta"]["reason"] == stream_result["meta"]["reason"] == "shared_core"
    assert calls == [
        ("打開 LINE", "same-conv", "local", "voice_direct"),
        ("打開 LINE", "same-conv", "local", "voice_direct"),
    ]


def test_stream_result_callback_survives_disconnect_after_accepted(monkeypatch):
    release = threading.Event()
    persisted = threading.Event()
    results = []

    def slow_core(*args, **kwargs):
        release.wait(1.0)
        return {"status": "done", "friendly_message": "完成", "meta": {}}

    monkeypatch.setattr(router, "_ensure_conversation", lambda value: value or "disconnect")
    monkeypatch.setattr(router, "_execute_turn_core", slow_core)
    stream = router.handle_chat_stream(
        "執行任務",
        "disconnect",
        _on_result=lambda result: (results.append(result), persisted.set()),
    )

    accepted = json.loads(next(stream)[6:].strip())
    assert accepted["event"] == "accepted"
    stream.close()
    release.set()

    assert persisted.wait(1.0) is True
    assert results[0]["friendly_message"] == "完成"


def test_voice_utterance_id_is_the_durable_chat_request_id(monkeypatch):
    calls = []

    class Session:
        @staticmethod
        def needs_wakeword():
            return False

        @staticmethod
        def open_window(_conversation_id):
            return None

    monkeypatch.setattr(voice_api.voice_runtime, "get", lambda: Session())
    monkeypatch.setattr(voice_api.voice_runtime, "settings", lambda: {"wakeword": "Friday"})
    monkeypatch.setattr(
        chat_api.agent_router,
        "handle_chat",
        lambda *args, **kwargs: calls.append((args, kwargs)) or {
            "status": "done",
            "friendly_message": "已完成",
            "meta": {},
        },
    )
    request = voice_api.VoiceUtteranceRequest(
        transcript="打開 LINE",
        conversation_id="voice-idempotent",
        confidence=0.9,
        utterance_id="utterance-durable-1",
    )

    first = voice_api.voice_utterance(request)
    second = voice_api.voice_utterance(request)

    assert first["route"] == second["route"] == "command"
    assert first["utterance_id"] == second["utterance_id"] == "utterance-durable-1"
    assert len(calls) == 1
