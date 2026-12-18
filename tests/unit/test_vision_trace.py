"""Vision observability: each vision judgment leaves a reviewable record (input
screenshot + raw judgment + decision); default off; never alters operation logic."""

from __future__ import annotations

import pytest

from app.browser import vision_text_reader as vtr
from app.browser import vision_trace


@pytest.fixture()
def trace_on(monkeypatch, tmp_path):
    monkeypatch.setenv("XIAOYAN_VISION_TRACE", "1")
    vision_trace.clear()
    yield
    vision_trace.clear()


def _png(tmp_path, name="shot.png"):
    p = tmp_path / name
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    return str(p)


# ── default OFF: zero records when not enabled ───────────────────────────────
def test_disabled_by_default_records_nothing(monkeypatch, tmp_path):
    monkeypatch.delenv("XIAOYAN_VISION_TRACE", raising=False)
    monkeypatch.setattr("app.db.database.get_setting", lambda k, d=None: d)
    assert vision_trace.enabled() is False
    assert vision_trace.record("observe", screenshot=_png(tmp_path), result={"x": 1}) is None
    assert vision_trace.timeline() == []


# ── records the screenshot + judgment + decision, time-ordered ───────────────
def test_record_saves_screenshot_judgment_decision(trace_on, tmp_path):
    eid = vision_trace.record("observe", screenshot=_png(tmp_path),
                              result={"page_type": "profile", "targets": [{"label": "貼文"}]},
                              decision="clicked")
    assert eid
    tl = vision_trace.timeline()
    assert len(tl) == 1
    e = tl[0]
    assert e["stage"] == "observe" and e["decision"] == "clicked"
    assert e["result"]["page_type"] == "profile"
    # the input screenshot was actually copied into the trace dir
    assert (vision_trace.trace_dir() / e["screenshot"]).exists()


def test_timeline_is_time_ordered(trace_on, tmp_path):
    vision_trace.record("observe", result={"page_type": "feed"})
    vision_trace.record("read_posts", result={"reason": "ok"})
    vision_trace.record("expand", decision="expanded")
    stages = [e["stage"] for e in vision_trace.timeline()]
    assert stages == ["observe", "read_posts", "expand"]   # the sequence a human reviews


# ── (a)+(b) a style read leaves a record with the info to judge "看對沒看對" ──
def test_read_posts_records_authorship_and_truncation(trace_on, tmp_path):
    img = _png(tmp_path)
    vision = lambda b64, mime, prompt: (  # noqa: E731  injected vision -> raw JSON
        '{"posts":[{"text":"我的原創貼文","authored_by_user":true,"truncated":true,"expand":[810,640]},'
        '{"text":"朋友的轉貼","authored_by_user":false,"truncated":false,"expand":null}]}')
    res = vtr.read_posts(img, vision_call=vision)
    assert res["available"] is True and len(res["posts"]) == 2

    tl = vision_trace.timeline()
    rp = [e for e in tl if e["stage"] == "read_posts"]
    assert rp, "a read_posts judgment should be recorded"
    posts = rp[-1]["result"]["posts"]
    # enough to judge whether vision saw correctly: page text + 原創判定 + truncated + expand
    assert posts[0]["authored_by_user"] is True and posts[0]["truncated"] is True
    assert posts[0]["expand"] == [810, 640]
    assert posts[1]["authored_by_user"] is False
    assert (vision_trace.trace_dir() / rp[-1]["screenshot"]).exists()  # screenshot kept


def test_failed_vision_call_is_recorded_with_reason(trace_on, tmp_path, monkeypatch):
    monkeypatch.setattr(vtr.vision_observer, "available",
                        lambda: {"available": True, "provider": "openai", "reason": "ok"})
    monkeypatch.setattr(vtr.vision_observer, "last_error",
                        lambda: {"reason": "insufficient_balance", "message": "餘額不足"})
    res = vtr.read_posts(_png(tmp_path), vision_call=lambda *a: None)
    assert res["available"] is False
    rec = [e for e in vision_trace.timeline() if e["stage"] == "read_posts"][-1]
    assert rec["decision"] == "vision_call_failed"
