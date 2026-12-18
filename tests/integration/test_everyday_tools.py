"""Everyday AI requests that 小言 could not do well, through the real executor.

「下週三下午三點跟王經理開會，前30分鐘提醒我」 was a 15:00 reminder titled with the
whole sentence; 「做一張活動海報…」 was asked what to draw; a QR code came from an
outside website. Calendar, create_image (picture + real-font words) and make_qr_code.
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.agent import executor
from app.tools import manifest


def _run(name, args, confirmed=False):
    return executor.run_tool(name, args, confirmed=confirmed)


@pytest.fixture()
def calendar_clean():
    from app.routines import calendar_events as ce

    if ce._file().exists():
        ce._file().unlink()
    yield ce
    if ce._file().exists():
        ce._file().unlink()


def _next_wednesday_iso(hour: int) -> str:
    from app.routines import calendar_events as ce

    now = ce._now()
    day = now + timedelta(days=(2 - now.weekday()) % 7 + 7)
    return day.replace(hour=hour, minute=0, second=0, microsecond=0).isoformat()


def test_a_meeting_is_an_event_with_its_own_reminder_before(calendar_clean):
    from app.routines import store

    ce = calendar_clean
    r = _run("calendar_add_event", {"title": "跟王經理開會", "when": "下週三下午三點",
                                    "location": "公司三樓會議室", "remind_before_minutes": 30})
    assert r.success and r.verified, r.error_message
    event = r.data["event"]
    start = ce._at(event["start"])
    assert (start.hour, start.minute) == (15, 0) and start.weekday() == 2
    assert ce._at(event["end"]) - start == timedelta(hours=1)
    ring = ce._at(r.data["reminder"]["at"])
    assert start - ring == timedelta(minutes=30)
    booked = store.get_routine(int(event["reminder_id"]))
    assert booked and "跟王經理開會" in booked["instruction"] and "15:00" in booked["instruction"]
    assert "提醒你" in r.summary and "跟王經理開會" in r.summary

    clash = _run("calendar_add_event", {"title": "牙醫", "when": event["start"], "minutes": 30})
    assert clash.success and "重疊" in clash.summary

    listed = _run("calendar_list_events", {"from_date": start.date().isoformat(),
                                           "to_date": start.date().isoformat()})
    assert listed.success and "跟王經理開會" in listed.summary and "牙醫" in listed.summary
    manifest.record([{"tool_name": "calendar_add_event",
                      "test_name": "test_a_meeting_is_an_event_with_its_own_reminder_before", "passed": True},
                     {"tool_name": "calendar_list_events",
                      "test_name": "test_a_meeting_is_an_event_with_its_own_reminder_before", "passed": True}])


def test_removing_asks_first_and_takes_the_reminder_with_it(calendar_clean):
    from app.routines import store

    ce = calendar_clean
    added = _run("calendar_add_event", {"title": "同學會", "when": _next_wednesday_iso(19),
                                        "remind_before_minutes": 60})
    rid = int(added.data["event"]["reminder_id"])
    asked = _run("calendar_remove_event", {"query": "同學會"})
    assert asked.needs_confirmation and ce.find("同學會")
    done = _run("calendar_remove_event", {"query": "同學會"}, confirmed=True)
    assert done.success and done.verified and not ce.find("同學會")
    assert not (store.get_routine(rid) or {}).get("enabled")
    manifest.record([{"tool_name": "calendar_remove_event",
                      "test_name": "test_removing_asks_first_and_takes_the_reminder_with_it", "passed": True}])


def test_the_calendar_exports_for_google_and_outlook(calendar_clean, tmp_path, monkeypatch):
    from app.files import protected_folders

    monkeypatch.setattr(protected_folders, "place", lambda target: tmp_path / Path(target).name)
    _run("calendar_add_event", {"title": "社區二手市集", "when": _next_wednesday_iso(9)[:10]})
    _run("calendar_add_event", {"title": "看牙醫", "when": _next_wednesday_iso(14), "remind_before_minutes": 15})
    r = _run("calendar_export", {})
    assert r.success and r.verified and r.data["count"] == 2
    ics = Path(r.data["local_path"]).read_text(encoding="utf-8")
    assert ics.startswith("BEGIN:VCALENDAR") and "DTSTART;VALUE=DATE:" in ics and "TRIGGER:-PT15M" in ics
    manifest.record([{"tool_name": "calendar_export",
                      "test_name": "test_the_calendar_exports_for_google_and_outlook", "passed": True}])


def test_a_qr_code_is_made_here_and_scans_back(tmp_path):
    r = _run("make_qr_code", {"content": "https://twfzai.com", "label": "小言官網", "color": "blue",
                              "path": str(tmp_path)})
    assert r.success and r.verified, r.error_message
    assert r.data["scanned_ok"] and "沒有經過其他網站" in r.summary
    wifi = _run("make_qr_code", {"wifi_name": "HomeWiFi", "wifi_password": "abc;123", "path": str(tmp_path)})
    assert wifi.success and wifi.data["scanned_ok"]             # the ; is escaped and survives a scan
    chinese = _run("make_qr_code", {"wifi_name": "家裡WiFi", "wifi_password": "abc123", "path": str(tmp_path)})
    assert chinese.success                                      # OpenCV cannot read UTF-8 back; not claimed
    manifest.record([{"tool_name": "make_qr_code",
                      "test_name": "test_a_qr_code_is_made_here_and_scans_back", "passed": True}])


def _fake_png(color=(90, 140, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (1024, 1024), color).save(buf, "PNG")
    return buf.getvalue()


def test_a_poster_is_drawn_and_its_words_set_in_a_real_font(tmp_path, monkeypatch):
    from app.agent.providers import image_gen

    asked = {}

    def fake(prompt, *, aspect, references=None, timeout=150.0, **_):
        asked.update(prompt=prompt, aspect=aspect)
        return {"ok": True, "png": _fake_png()}

    monkeypatch.setattr(image_gen, "generate", fake)
    r = _run("create_image", {"prompt": "a lively community flea market in a sunny park", "style": "illustration",
                              "aspect": "3:4", "title": "社區二手市集", "lines": ["10月25日（六）", "中正公園"],
                              "path": str(tmp_path)})
    assert r.success and r.verified, r.error_message
    img = Image.open(r.data["local_path"])
    assert img.size == (1536, 2048) and r.data["drawn_by_ai"]
    assert "no text" in asked["prompt"].lower() and asked["aspect"] == "3:4"
    assert (np.asarray(img.convert("L")) != 132).mean() > 0.01        # words were set
    assert "不會有錯字" in r.summary
    # Where the words go is a design decision: asked for, it is obeyed.
    r = _run("create_image", {"prompt": "a lively community flea market", "title": "社區二手市集",
                              "text_position": "bottom", "text_style": "accent", "font": "楷體",
                              "aspect": "3:4", "path": str(tmp_path)})
    gray = np.asarray(Image.open(r.data["local_path"]).convert("L")).astype(np.float32)
    assert gray[1400:].std() > 20 and gray[:600].std() < 1
    assert "楷體" in r.summary and "主色色塊" in r.summary
    manifest.record([{"tool_name": "create_image",
                      "test_name": "test_a_poster_is_drawn_and_its_words_set_in_a_real_font", "passed": True}])


def test_when_ai_cannot_draw_a_text_card_is_made_and_said(tmp_path, monkeypatch):
    from app.agent.providers import image_gen

    monkeypatch.setattr(image_gen, "generate", lambda *a, **k: {"ok": False, "error": "http_429"})
    card = _run("create_image", {"prompt": "moon festival", "title": "中秋快樂", "path": str(tmp_path)})
    assert card.success and not card.data["drawn_by_ai"] and "漸層" in card.summary
    nothing = _run("create_image", {"prompt": "a cat", "path": str(tmp_path)})
    assert nothing.error_type == "image_not_drawn"


def test_a_reminder_is_listed_at_its_own_local_time(calendar_clean):
    """The routine store keeps UTC without a zone: a 15:00 reminder was listed at 07:00."""
    from app.routines import store

    ce = calendar_clean
    at = (ce._now() + timedelta(days=2)).replace(hour=15, minute=0, second=0, microsecond=0)
    store.create_once(run_at=at, title="繳電費", instruction="提醒我：繳電費")
    day = at.date().isoformat()
    listed = _run("calendar_list_events", {"from_date": day, "to_date": day})
    assert "15:00 提醒：繳電費" in listed.summary, listed.summary
