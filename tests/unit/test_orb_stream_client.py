from __future__ import annotations

import json
from urllib.error import HTTPError, URLError

from app.orb import app as orb_app


class _FakeStream:
    def __init__(self, events):
        self._events = events

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def __iter__(self):
        for event in self._events:
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n".encode("utf-8")
            yield b"\n"


class _FakeJsonResponse:
    status = 200

    def __init__(self, payload):
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return json.dumps(self._payload, ensure_ascii=False).encode("utf-8")


def test_backend_health_keeps_reachable_stale_release_available(monkeypatch):
    monkeypatch.setattr(
        orb_app.urllib.request,
        "urlopen",
        lambda req, timeout=1.0: _FakeJsonResponse(
            {"ok": True, "release_version": "0.0.68"}
        ),
    )

    healthy, reason = orb_app._backend_health_detail()

    assert healthy is True
    assert reason == f"version_mismatch:0.0.68->{orb_app.RELEASE_VERSION}"


def test_backend_recovery_does_not_recycle_after_one_transient_probe(monkeypatch):
    from app.runtime import service_manager

    restart_requests = []
    monkeypatch.setattr(
        orb_app, "_backend_health_detail", lambda timeout=1.0: (False, "TimeoutError")
    )
    monkeypatch.setattr(orb_app, "_start_supervisor_if_needed", lambda: False)
    monkeypatch.setattr(orb_app, "_backend_health", lambda timeout=1.0: True)
    monkeypatch.setattr(
        service_manager,
        "request_server_restart",
        lambda reason: restart_requests.append(reason) or True,
    )

    assert orb_app._ensure_backend_ready(max_wait_s=1.0) is True
    assert restart_requests == []


def test_post_chat_stream_returns_result_and_reports_progress(monkeypatch):
    progress = []
    streamed = []
    previews = []

    events = [
        {"event": "accepted", "message": "收到，開始處理。"},
        {"event": "executing", "message": "正在操作電腦。"},
        {"event": "streaming", "message": "我正在回覆…", "data": {"text": "完成"}},
        {"event": "speaking_preview", "message": "開始回覆。", "data": {"text": "完成，已打開 YouTube。"}},
        {
            "event": "result",
            "result": {
                "display_text": "完成，已打開 YouTube。",
                "speakable_text": "完成，已打開 YouTube。",
                "status_message": "完成",
                "content_blocks": [{"type": "paragraph", "text": "完成"}],
                "artifacts": [],
            },
        },
    ]

    monkeypatch.setattr(
        orb_app.urllib.request,
        "urlopen",
        lambda req, timeout=180: _FakeStream(events),
    )

    reply = orb_app._post_chat_stream(
        "打開 YouTube",
        "orb",
        client_mode="voice_direct",
        on_progress=progress.append,
        on_stream_text=streamed.append,
        on_speak_preview=previews.append,
    )

    assert progress == ["收到，開始處理。", "正在操作電腦。"]
    assert streamed == ["完成"]
    assert previews == ["完成，已打開 YouTube。"]
    assert reply["display"] == "完成，已打開 YouTube。"
    assert reply["speakable"] == "完成，已打開 YouTube。"
    assert reply["status"] == "完成"
    assert reply["blocks"] == [{"type": "paragraph", "text": "完成"}]
    assert reply["spoken_preview"] == "完成，已打開 YouTube。"


def test_remaining_spoken_text_removes_already_spoken_preview():
    reply = {
        "speakable": "好的，我已經打開 YouTube。畫面已經準備好了。",
        "spoken_preview": "好的，我已經打開 YouTube。",
    }
    assert orb_app._remaining_spoken_text(reply) == "畫面已經準備好了。"


def test_post_chat_stream_falls_back_to_plain_chat(monkeypatch):
    sentinel = {"display": "fallback", "speakable": "fallback", "blocks": [], "status": ""}

    monkeypatch.setattr(
        orb_app.urllib.request,
        "urlopen",
        lambda req, timeout=180: (_ for _ in ()).throw(URLError("offline")),
    )
    monkeypatch.setattr(orb_app, "_post_chat", lambda *args, **kwargs: sentinel)

    assert orb_app._post_chat_stream("測試", "orb") is sentinel


def test_post_chat_recovers_backend_and_retries(monkeypatch):
    calls = []
    recovered = []

    def fake_urlopen(req, timeout=180):
        calls.append(req.full_url)
        if len(calls) == 1:
            raise URLError("refused")
        return _FakeJsonResponse({
            "display_text": "恢復後完成。",
            "speakable_text": "恢復後完成。",
        })

    monkeypatch.setattr(orb_app.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(orb_app, "_ensure_backend_ready",
                        lambda **kwargs: recovered.append(kwargs) or True)

    reply = orb_app._post_chat("測試", "orb")

    assert len(calls) == 2
    assert recovered
    assert reply["display"] == "恢復後完成。"
    assert reply["status"] == ""


def test_post_chat_returns_failure_only_after_recovery_fails(monkeypatch):
    monkeypatch.setattr(
        orb_app.urllib.request,
        "urlopen",
        lambda req, timeout=180: (_ for _ in ()).throw(URLError("refused")),
    )
    monkeypatch.setattr(orb_app, "_ensure_backend_ready", lambda **kwargs: False)

    reply = orb_app._post_chat("測試", "orb")

    assert reply["status"] == "failed"
    assert "已嘗試重新啟動" in reply["display"]


def test_post_chat_does_not_restart_backend_for_http_application_error(monkeypatch):
    monkeypatch.setattr(
        orb_app.urllib.request,
        "urlopen",
        lambda req, timeout=180: (_ for _ in ()).throw(
            HTTPError(req.full_url, 500, "boom", {}, None)
        ),
    )
    monkeypatch.setattr(
        orb_app,
        "_ensure_backend_ready",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("an HTTP response proves the backend is reachable")
        ),
    )

    reply = orb_app._post_chat("測試", "orb")

    assert reply["status"] == "failed"
    assert "HTTP 500" in reply["display"]
    assert "主程式目前無法連線" not in reply["display"]


def test_post_chat_stream_does_not_restart_backend_for_response_parse_error(monkeypatch):
    class _BrokenStream:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def __iter__(self):
            raise ValueError("bad stream")

    monkeypatch.setattr(
        orb_app.urllib.request,
        "urlopen",
        lambda req, timeout=180: _BrokenStream(),
    )
    monkeypatch.setattr(
        orb_app,
        "_ensure_backend_ready",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("response parsing errors must not recycle the backend")
        ),
    )

    reply = orb_app._post_chat_stream("測試", "orb")

    assert reply["status"] == "failed"
    assert "處理回覆時發生錯誤" in reply["display"]


def test_post_chat_stream_recovers_and_retries_stream(monkeypatch):
    calls = []
    progress = []

    success_events = [
        {"event": "result", "result": {"display_text": "串流恢復完成。"}},
    ]

    def fake_urlopen(req, timeout=180):
        calls.append(req.full_url)
        if len(calls) == 1:
            raise URLError("offline")
        return _FakeStream(success_events)

    monkeypatch.setattr(orb_app.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(orb_app, "_ensure_backend_ready",
                        lambda **kwargs: kwargs["on_progress"]("小言主程式重新連線中…") or True)

    reply = orb_app._post_chat_stream("測試", "orb", on_progress=progress.append)

    assert len(calls) == 2
    assert progress == ["小言主程式重新連線中…"]
    assert reply["display"] == "串流恢復完成。"


def test_both_transports_carry_local_control_meta(monkeypatch):
    """A local-control action must survive BOTH orb transports.

    The orb applies microphone/standby/update actions from `meta`. If the plain
    /api/chat path dropped it, a stream fallback would show 「已關閉」 while the
    listener kept running — a fake success.
    """
    envelope = {
        "display_text": "好的，麥克風收聽已關閉。",
        "meta": {"reason": "voice_input_control", "voice_input_action": "disable"},
    }

    monkeypatch.setattr(orb_app.urllib.request, "urlopen",
                        lambda req, timeout=180: _FakeJsonResponse(envelope))
    plain = orb_app._post_chat("關閉麥克風", "orb")

    monkeypatch.setattr(
        orb_app.urllib.request,
        "urlopen",
        lambda req, timeout=180: _FakeStream([{"event": "result", "result": envelope}]),
    )
    streamed = orb_app._post_chat_stream("關閉麥克風", "orb")

    assert plain["meta"]["voice_input_action"] == "disable"
    assert streamed["meta"]["voice_input_action"] == "disable"
