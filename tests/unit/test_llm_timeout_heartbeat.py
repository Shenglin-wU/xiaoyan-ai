"""LLM-call resilience (§ no silent freeze): a slow brain call must NOT freeze the UI
on 「規劃中」, and a real timeout must fail honestly instead of re-waiting ×3.

Root cause being fixed: a slow/timed-out provider.generate() showed 「規劃中」 with no
update, and the retry layer re-ran the whole 60s timeout up to 3× → multi-minute freeze.
Now: a THINKING heartbeat ticks while generate() runs, and a timeout is surfaced as an
honest 「想太久了」 envelope (not retried).
"""

from __future__ import annotations

import time
import threading

import pytest

from app.agent import cancellation, loop, progress_bus
from app.agent.cancel_token import CancelToken, CancelledError
from app.agent.providers.base import ProviderResponse


class _CapturingEmitter(progress_bus.Emitter):
    def __init__(self):
        self.events = []
        super().__init__(self.events.append)


# ── _is_timeout_error classification ─────────────────────────────────────────
def test_is_timeout_error():
    assert loop._is_timeout_error(TimeoutError("x")) is True
    import socket
    assert loop._is_timeout_error(socket.timeout("x")) is True

    class ReadTimeout(Exception):
        pass
    assert loop._is_timeout_error(ReadTimeout()) is True
    assert loop._is_timeout_error(ValueError("nope")) is False


# ── heartbeat while a slow generate() runs ───────────────────────────────────
def test_heartbeat_emitted_during_slow_generate(monkeypatch):
    monkeypatch.setattr(loop, "THINKING_HEARTBEAT_S", 0.05)
    em = _CapturingEmitter()

    class _SlowProvider:
        def generate(self, messages, schemas, on_delta=None, on_activity=None):
            time.sleep(0.18)                       # ~3 heartbeats
            return ProviderResponse(text="done")

    resp = loop._generate_with_heartbeat(_SlowProvider(), [], [], em)
    assert resp.text == "done"
    thinking = [e for e in em.events if e["event"] == progress_bus.THINKING]
    assert len(thinking) >= 1                       # the UI got a 「還在想」 tick
    assert "還在想" in thinking[0]["message"]


def test_streaming_deltas_emit_cumulative_text(monkeypatch):
    monkeypatch.setattr(loop, "THINKING_HEARTBEAT_S", 10.0)   # don't let heartbeat interfere
    em = _CapturingEmitter()

    class _StreamProvider:
        def generate(self, messages, schemas, on_delta=None, on_activity=None):
            for piece in ["台北", "101 是", "地標。"]:
                on_delta(piece)
            return ProviderResponse(text="台北101 是地標。")

    resp = loop._generate_with_heartbeat(_StreamProvider(), [], [], em)
    assert resp.text == "台北101 是地標。"
    streaming = [e for e in em.events if e["event"] == progress_bus.STREAMING]
    assert len(streaming) == 3                       # one per delta
    # each carries the CUMULATIVE text so far (逐字冒出)
    assert streaming[0]["data"]["text"] == "台北"
    assert streaming[-1]["data"]["text"] == "台北101 是地標。"
    # while text streams, NO 「還在想」 heartbeat fires
    assert not [e for e in em.events if e["event"] == progress_bus.THINKING]


def test_text_only_first_complete_sentence_starts_tts_preview():
    em = _CapturingEmitter()

    class _StreamProvider:
        def generate(self, messages, schemas, on_delta=None, on_activity=None):
            for piece in ["第一句", "完成。", "第二句稍後完成。"]:
                on_delta(piece)
            return ProviderResponse(text="第一句完成。第二句稍後完成。")

    resp = loop._generate_with_heartbeat(_StreamProvider(), [], [], em)
    previews = [e for e in em.events if e["event"] == progress_bus.SPEAKING_PREVIEW]
    assert [e["data"]["text"] for e in previews] == ["第一句完成。"]
    assert resp._speaking_preview_emitted == "第一句完成。"


def test_provider_wait_is_cancelled_without_waiting_for_timeout():
    cid = "cancel-provider-wait"
    cancellation.start(cid)
    token = CancelToken(cid)
    em = _CapturingEmitter()

    class _SlowProvider:
        def generate(self, messages, schemas, on_delta=None, on_activity=None):
            time.sleep(2.0)
            return ProviderResponse(text="too late")

    timer = threading.Timer(0.08, lambda: cancellation.request_cancel(cid))
    timer.start()
    started = time.monotonic()
    with pytest.raises(CancelledError):
        loop._generate_with_heartbeat(
            _SlowProvider(), [], [], em, cancel_token=token, timeout_s=8.0)
    assert time.monotonic() - started < 0.5


def test_heartbeat_stops_after_fast_generate(monkeypatch):
    monkeypatch.setattr(loop, "THINKING_HEARTBEAT_S", 0.05)
    em = _CapturingEmitter()

    class _FastProvider:
        def generate(self, messages, schemas, on_delta=None, on_activity=None):
            return ProviderResponse(text="quick")

    loop._generate_with_heartbeat(_FastProvider(), [], [], em)
    time.sleep(0.12)                                # let any stray beat fire
    assert not [e for e in em.events if e["event"] == progress_bus.THINKING]


# ── a timeout fails honestly (no hang, no ×3 re-wait) ────────────────────────
class _TimeoutProvider:
    name = "fake"
    model = "fake-1"

    def build_initial_messages(self, system, user, history=None):
        return [{"role": "user", "content": user}]

    def generate(self, messages, schemas, on_delta=None, on_activity=None):
        raise TimeoutError("model took too long")

    def append_assistant(self, messages, resp):
        pass


def test_loop_returns_honest_timeout_envelope(monkeypatch):
    monkeypatch.setattr(loop, "THINKING_HEARTBEAT_S", 0.05)
    env = loop.run_tool_loop(_TimeoutProvider(), "幫念三字經", conversation_id="t-timeout")
    assert env["status"] == "失敗"
    msg = env["friendly_message"]
    assert "想太久" in msg or "超過時間" in msg     # honest, human
    assert "當掉" in msg                            # reassures it's slowness, not a crash
