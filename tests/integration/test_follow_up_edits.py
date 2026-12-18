"""「接著改」: edits to what was just made, through the real executor and loop.

Put to the installed app: 「改到四點」 and 「地點寫…」 added two more copies of a
viewing instead of changing it; 「日期改成10月26日」 and 「整體換成藍色系」 after a
poster were answered 「已重新產生並覆蓋儲存」 with no tool run at all.
"""

from __future__ import annotations

import io
from datetime import timedelta

import pytest
from PIL import Image

from app.agent import executor, loop
from app.agent.providers.base import ProviderResponse
from app.agent.providers.scripted import ScriptedProvider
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


def test_a_viewing_is_moved_not_copied(calendar_clean):
    from app.routines import store

    ce = calendar_clean
    added = _run("calendar_add_event", {"title": "跟李小姐看房", "when": "後天下午兩點", "remind_before_minutes": 30})
    first = added.data["event"]
    moved = _run("calendar_update_event", {"query": "看房", "when": "四點"})
    assert moved.success and moved.verified, moved.error_message
    event = moved.data["event"]
    s, f = ce._at(event["start"]), ce._at(event["end"])
    assert (s.hour, s.date()) == (16, ce._at(first["start"]).date()) and f - s == timedelta(hours=1)
    assert ce._at(event["reminder_at"]) == s - timedelta(minutes=30)          # the reminder moved too
    assert not (store.get_routine(int(first["reminder_id"])) or {}).get("enabled")
    placed = _run("calendar_update_event", {"query": "看房", "location": "信義路五段7號"})
    assert placed.success and placed.data["event"]["location"] == "信義路五段7號"
    later = _run("calendar_update_event", {"query": "看房", "when": "大後天"})
    t = ce._at(later.data["event"]["start"])
    assert t.hour == 16 and t.date() == s.date() + timedelta(days=1)          # a day only keeps the time
    assert len(ce._load()) == 1                                               # moved, never copied
    manifest.record([{"tool_name": "calendar_update_event",
                      "test_name": "test_a_viewing_is_moved_not_copied", "passed": True}])


def _png(color) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (1024, 1024), color).save(buf, "PNG")
    return buf.getvalue()


def test_a_poster_is_revised_not_redrawn(tmp_path, monkeypatch):
    from app.agent.providers import image_gen

    calls = []

    def fake(prompt, *, aspect, references=None, timeout=150.0, **_):
        calls.append({"prompt": prompt, "refs": references or []})
        return {"ok": True, "png": _png((40, 120, 200) if references else (200, 120, 40))}

    monkeypatch.setattr(image_gen, "generate", fake)
    first = _run("create_image", {"prompt": "a flea market", "aspect": "3:4", "title": "社區二手市集",
                                  "lines": ["10月25日", "中正公園"], "path": str(tmp_path)})
    assert first.success and len(calls) == 1
    dated = _run("create_image", {"revise_last": True, "lines": ["10月26日", "中正公園"], "path": str(tmp_path)})
    assert dated.success and len(calls) == 1                     # words only: the same picture
    assert "只重排文字" in dated.summary and "10月26日" in dated.summary
    a = Image.open(first.data["local_path"]).convert("RGB").getpixel((50, 50))
    b = Image.open(dated.data["local_path"]).convert("RGB").getpixel((50, 50))
    assert a == b                                                # top of the picture unchanged
    blue = _run("create_image", {"revise_last": True, "adjust": "recolor in a blue palette", "path": str(tmp_path)})
    assert blue.success and len(calls) == 2
    assert calls[1]["refs"] and "blue palette" in calls[1]["prompt"] and "same composition" in calls[1]["prompt"]


def test_a_claimed_redraw_with_no_tool_is_sent_back(monkeypatch):
    """The reply says the poster was redrawn; nothing ran. The model is sent back once."""
    provider = ScriptedProvider([
        ProviderResponse(text="日期已經改好，海報檔案已重新產生並覆蓋儲存至 社區二手市集.png。", stop_reason="STOP"),
        ProviderResponse(text="抱歉，剛剛其實還沒改到海報。", stop_reason="STOP"),
    ])
    res = loop.run_tool_loop(provider, "日期改成10月26日")
    assert "還沒改到" in res["friendly_message"]
    assert "已重新產生" not in res["friendly_message"]


def test_what_counts_as_a_claim_about_a_file():
    from app.agent import completion_claim as cc

    assert cc.claims_a_file("海報檔案已重新產生並覆蓋儲存至 社區二手市集.png")
    assert cc.claims_a_file("更新後的圖檔已覆蓋儲存至「圖片\\小言作品」")
    assert not cc.claims_a_file("要我幫你把海報日期改成 26 日嗎？")
    assert not cc.claims_a_file("剛剛其實還沒改到海報。")
    assert cc.makes_a_file("create_image") and not cc.makes_a_file("calendar_list_events")


def test_the_same_description_sent_again_keeps_the_picture(tmp_path, monkeypatch):
    from app.agent.providers import image_gen

    calls = []
    monkeypatch.setattr(image_gen, "generate",
                        lambda prompt, **k: calls.append(prompt) or {"ok": True, "png": _png((90, 90, 160))})
    _run("create_image", {"prompt": "a flea market", "aspect": "3:4", "title": "市集", "lines": ["10月25日"],
                          "path": str(tmp_path)})
    again = _run("create_image", {"revise_last": True, "prompt": "a flea market", "aspect": "3:4",
                                  "lines": ["10月26日"], "path": str(tmp_path)})
    assert again.success and len(calls) == 1 and "只重排文字" in again.summary


def test_a_change_right_after_adding_is_to_the_one_just_added(calendar_clean):
    """「下週一上午十點看牙醫排進行事曆」 then 「改下午兩點」 with older 「看牙醫」 events on the same
    day: the owner was asked which (accuracy benchmark, 2026-11-09)."""
    import json

    ce = calendar_clean
    old_a = _run("calendar_add_event", {"title": "看牙醫", "when": "下週一上午九點"}).data["event"]
    old_b = _run("calendar_add_event", {"title": "看牙醫", "when": "下週一下午三點"}).data["event"]
    events = ce._load()
    long_ago = (ce._now() - timedelta(hours=3)).isoformat()
    for e in events:
        e["created"] = long_ago                               # made in an earlier session
    ce._file().write_text(json.dumps(events, ensure_ascii=False), encoding="utf-8")
    new = _run("calendar_add_event", {"title": "看牙醫", "when": "下週一上午十點"}).data["event"]
    moved = _run("calendar_update_event", {"query": "看牙醫", "when": "下午兩點"})
    assert moved.success, moved.error_message
    assert moved.data["event"]["id"] == new["id"] and ce._at(moved.data["event"]["start"]).hour == 14
    starts = {e["id"]: ce._at(e["start"]).hour for e in ce._load()}
    assert starts[old_a["id"]] == 9 and starts[old_b["id"]] == 15     # the older ones untouched
    # with nothing just made, several look-alikes are still asked about
    for e in (events := ce._load()):
        e["created"] = long_ago
    ce._file().write_text(json.dumps(events, ensure_ascii=False), encoding="utf-8")
    assert _run("calendar_update_event", {"query": "看牙醫", "when": "下午四點"}).error_type == "ambiguous_event"
