"""Gemini vision stability + observability + load-timing — without touching the
judgment/locating logic. Retry transient/empty; flash for vision (pro for brain);
record the specific failure reason; don't judge a still-loading page."""

from __future__ import annotations

import json
import urllib.error

import pytest

from app.agent import model_router as mr
from app.browser import vision_observer as vo


# ── (d) vision uses flash, brain stays pro ───────────────────────────────────
def test_d_vision_flash_brain_pro():
    assert mr.select_model("gemini", mr.VISION) == "gemini-3.5-flash"
    assert mr.default_model("gemini") == "gemini-3.8-flash"   # brain unchanged


# ── (a) 200-but-no-text -> retried; succeeds on retry -> returns text ────────
def test_a_empty_then_text_retries_and_succeeds(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(req, *a, **k):
        calls["n"] += 1
        body = ({"candidates": [{"content": {"parts": []}, "finishReason": "MAX_TOKENS"}]}
                if calls["n"] == 1 else
                {"candidates": [{"content": {"parts": [{"text": "讀到的貼文"}]}}]})

        class _R:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps(body).encode()
        return _R()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    out = vo._gemini_vision_via_urllib("k", "B64", "image/png", "p", "gemini-2.5-flash")
    assert out == "讀到的貼文" and calls["n"] == 2   # retried once, then got text


def test_a_empty_twice_raises_and_classifies(monkeypatch):
    def fake_urlopen(req, *a, **k):
        class _R:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self):
                return json.dumps({"candidates": [{"content": {"parts": []},
                                                   "finishReason": "MAX_TOKENS"}]}).encode()
        return _R()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("app.agent.providers.select.get_selected_provider", lambda: "gemini")
    monkeypatch.setattr("app.security.keystore.get_api_key", lambda p: "k")
    assert vo._vision_call("B64", "image/png", "p") is None
    assert vo.last_error()["reason"] == "empty_vision_response"   # specific, not generic


def test_a_transient_503_is_retried(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(req, *a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.HTTPError("u", 503, "overloaded", {}, None)

        class _R:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps({"candidates": [{"content": {"parts": [
                {"text": "ok文字"}]}}]}).encode()
        return _R()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    out = vo._gemini_vision_via_urllib("k", "B", "image/png", "p", "gemini-2.5-flash")
    assert out == "ok文字" and calls["n"] == 2   # 503 retried, then succeeded


def test_a_real_401_not_retried(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(req, *a, **k):
        calls["n"] += 1
        raise urllib.error.HTTPError("u", 401, "bad key", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(urllib.error.HTTPError):
        vo._gemini_vision_via_urllib("k", "B", "image/png", "p", "gemini-2.5-flash")
    assert calls["n"] == 1   # 401 is a real error -> no retry


# ── (b) observe failure records the SPECIFIC last_error in the trace ─────────
def test_b_observe_failure_records_specific_reason(monkeypatch, tmp_path):
    import os
    monkeypatch.setenv("XIAOYAN_VISION_TRACE", "1")
    from app.browser import vision_trace
    vision_trace.clear()
    from app.browser import runtime_router as rr

    shot = tmp_path / "s.png"; shot.write_bytes(b"\x89PNG\r\n\x1a\n")
    monkeypatch.setattr("app.browser.scoped_capture.capture_target_window",
                        lambda **k: {"ok": True, "path": str(shot), "origin": (0, 0),
                                     "size": (10, 10), "image_size": (10, 10), "handle": "h"})
    monkeypatch.setattr(vo, "is_page_loading", lambda p: False)
    monkeypatch.setattr(vo, "observe",
                        lambda path, **k: {"available": False, "reason": "vision_call_failed"})
    monkeypatch.setattr(vo, "last_error",
                        lambda: {"reason": "empty_vision_response", "message": "回了空結果"})

    r = rr._vision_observe("進入個人頁")
    assert r["success"] is False
    rec = [e for e in vision_trace.timeline() if e["stage"] == "observe"][-1]
    assert rec["result"]["last_error"] == "empty_vision_response"   # specific in trace
    assert rec["result"]["reason"] == "vision_call_failed"
    vision_trace.clear()


# ── (c) still-loading page -> wait + re-capture, don't judge the skeleton ────
def test_c_waits_out_loading_then_uses_ready_frame():
    caps = iter([
        {"ok": True, "path": "skeleton1.png"},   # loading
        {"ok": True, "path": "skeleton2.png"},   # still loading
        {"ok": True, "path": "loaded.png"},      # ready
    ])
    waits = {"n": 0}
    loading = lambda path: path.startswith("skeleton")  # noqa: E731
    cap = vo.capture_until_ready(lambda: next(caps), max_waits=3,
                                 wait_fn=lambda: waits.__setitem__("n", waits["n"] + 1),
                                 loading_fn=loading)
    assert cap["path"] == "loaded.png" and waits["n"] == 2   # waited until loaded


def test_c_bounded_by_max_waits():
    caps = iter([{"ok": True, "path": f"skel{i}.png"} for i in range(10)])
    waits = {"n": 0}
    cap = vo.capture_until_ready(lambda: next(caps), max_waits=2,
                                 wait_fn=lambda: waits.__setitem__("n", waits["n"] + 1),
                                 loading_fn=lambda p: True)   # never becomes ready
    assert waits["n"] == 2   # stops at the cap, no infinite loop


def test_c_ready_first_frame_no_wait():
    waits = {"n": 0}
    cap = vo.capture_until_ready(lambda: {"ok": True, "path": "loaded.png"}, max_waits=2,
                                 wait_fn=lambda: waits.__setitem__("n", waits["n"] + 1),
                                 loading_fn=lambda p: False)
    assert cap["path"] == "loaded.png" and waits["n"] == 0   # no needless wait
