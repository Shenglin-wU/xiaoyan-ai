"""Briefing, speaking early, the real voice state and spreadsheet analysis.

「給我晨報」 gathers the day in one call and is HEARD, not 「清單在畫面上」; a reply's
first sentence is said while the rest is written, without saying anything the gates
have not checked; the orb queues the rest after it; the voice state is what is really
happening; and an owner's own sheet is grouped and charted without the model adding
up a column."""

from __future__ import annotations

import datetime as dt
import threading
import time
from pathlib import Path

import pytest

from app.agent import briefing, loop, progress_bus, read_aloud
from app.agent import voice_response_planner as vrp
from app.agent.providers.base import ProviderResponse


# ── 1. briefing ─────────────────────────────────────────────────────────────

def _now() -> dt.datetime:
    # Tomorrow morning: the calendar refuses a time that has already passed, so a
    # 「today 14:00」 event could not be booked when the suite ran after two.
    return (dt.datetime.now(briefing._TAIPEI) + dt.timedelta(days=1)).replace(hour=7, minute=30, second=0,
                                                                             microsecond=0)


def test_the_briefing_gathers_the_owners_day(monkeypatch):
    from app.routines import calendar_events as ce
    from app.routines import store

    store.clear_all()
    for e in ce._load():
        ce.remove(e["id"])
    now = _now()
    day = now.date()
    ce.add(title="跟李小姐看房", when=f"{day.isoformat()} 14:00")
    ce.add(title="繳卡費", when=f"{(day + dt.timedelta(days=3)).isoformat()} 09:00")
    monkeypatch.setattr(briefing, "weather_section", lambda place: {
        "status": "ok", "location": place, "condition": "晴", "temp_min": 21, "temp_max": 28, "rain_prob": 10})
    monkeypatch.setattr(briefing, "news_section", lambda: {"status": "ok", "items": [{"title": "颱風動態", "source": "x"}]})
    monkeypatch.setattr(briefing, "region", lambda: ("台北", "default"))
    found = briefing.gather(now=now)
    assert found["schedule"]["today"][0]["title"] == "跟李小姐看房"
    assert [p["title"] for p in found["payments"]["items"]] == ["繳卡費"]
    text = briefing.summary(found)
    assert "跟李小姐看房" in text and "繳卡費（3 天後）" in text and "颱風動態" in text
    assert "預設地區" in text                                # the owner's region is not known: said so


def test_a_section_that_cannot_be_read_is_said_never_filled(monkeypatch):
    def broken(place):
        raise TimeoutError("down")

    monkeypatch.setattr(briefing, "weather_section", broken)
    found = briefing.gather(("date", "weather"), now=_now())
    assert found["date"]["status"] == "ok" and found["weather"]["status"] == "unavailable"
    assert "查不到" in briefing.summary(found)


def test_paying_words_need_more_than_fee():
    assert briefing._PAYMENT_RE.search("繳電費") and briefing._PAYMENT_RE.search("信用卡扣款")
    assert not briefing._PAYMENT_RE.search("免費講座") and not briefing._PAYMENT_RE.search("浪費時間")


def test_the_briefing_tool_is_always_at_hand_and_only_reads():
    from app.agent import safety, tool_selection

    assert "today_briefing" in tool_selection.CORE
    assert safety._TOOL_ACTION["today_briefing"] == "read"


# ── 2. heard in full ────────────────────────────────────────────────────────

_BRIEF_BLOCKS = [
    {"type": "paragraph", "text": "為您整理今天的晨報："},
    {"type": "list", "items": ["天氣：陰，21–28°C", "行程：14:00 跟李小姐看房", "提醒：18:30 倒垃圾"]},
    {"type": "source_list", "items": ["https://example.com"]},
]


def test_a_briefing_is_read_whole_not_pointed_at_the_screen():
    short = vrp.to_speakable("為您整理今天的晨報：\n・天氣：陰\n・行程：看房\n・提醒：倒垃圾")
    assert "在畫面上" in short                 # the short form points at the screen
    whole = vrp.read_whole({"content_blocks": _BRIEF_BLOCKS})
    assert "陰" in whole and "跟李小姐看房" in whole and "倒垃圾" in whole and "http" not in whole
    assert "在畫面上" not in whole
    # An ordinary reply's list is still read by its labels.
    assert "倒垃圾" not in read_aloud.plan_blocks(_BRIEF_BLOCKS)["speak_text"]


def test_reading_whole_stops_at_a_sentence():
    long = {"speak_text": "。".join(f"第{i}件事要記得處理一下" for i in range(80)) + "。"}
    text = vrp.read_whole(long)
    assert len(text) <= vrp.READ_WHOLE_CHARS + 20 and text.endswith("其餘在畫面上。")


def test_a_routine_report_is_read_whole():
    from app.runtime import proactive

    result = {"speakable_text": "共 3 項，清單在畫面上。", "content_blocks": _BRIEF_BLOCKS,
              "read_aloud": read_aloud.plan_blocks(_BRIEF_BLOCKS)}
    spoken = proactive.spoken_report(result)
    assert "看房" in spoken and "清單在畫面上" not in spoken
    assert "21到28度" in spoken                               # said the spoken way


# ── 3. said early, never untrue ─────────────────────────────────────────────

def test_a_lead_before_a_list_is_its_own_sentence():
    assert read_aloud.first_sentence("為您整理今天的晨報：\n・天氣：陰") == "為您整理今天的晨報："
    assert read_aloud.first_sentence("為您整理今天") == ""              # still being written


def test_the_early_sentence_is_checked_like_the_reply():
    steps = [{"tool": "weather", "success": True}]
    check = loop._early_speech_check(steps, {}, memory_before="x")
    assert check("台北今天陰天，氣溫二十一到二十八度。")
    assert not check("Excel 檔已經做好並儲存了。")                    # no file-making tool ran
    assert not check("請稍等，我馬上幫你整理報告。")                  # a promise is not said early
    made = loop._early_speech_check([{"tool": "create_spreadsheet", "success": True}], {}, "x")
    assert made("Excel 檔已經做好並儲存了。")
    assert loop._early_speech_check(steps, {"requested_actions": ["publish"]}, "x") is None


class _Emitter:
    def __init__(self):
        self.events = []

    def emit(self, event_type, message=None, tool=None, data=None):
        self.events.append({"event": event_type, "message": message, "data": data})


def test_with_tools_the_first_sentence_is_said_while_the_rest_is_written():
    em = _Emitter()

    class _Stream:
        def generate(self, messages, schemas, on_delta=None, on_activity=None):
            for piece in ["台北今天陰天", "，下午 14:00 有看房。", "其餘行程都空著。"]:
                on_delta(piece)
                time.sleep(0.01)
            return ProviderResponse(text="台北今天陰天，下午 14:00 有看房。其餘行程都空著。")

    loop._generate_with_heartbeat(_Stream(), [], [{"name": "weather"}], em,
                                  may_say_early=lambda s: True)
    previews = [e["data"] for e in em.events if e["event"] == progress_bus.SPEAKING_PREVIEW]
    assert previews and previews[0]["text"] == "台北今天陰天，下午 14:00 有看房。"
    assert "14點" in previews[0]["spoken"]                   # the form that will be heard

    quiet = _Emitter()
    loop._generate_with_heartbeat(_Stream(), [], [{"name": "weather"}], quiet,
                                  may_say_early=lambda s: False)
    assert not [e for e in quiet.events if e["event"] == progress_bus.SPEAKING_PREVIEW]
    none = _Emitter()
    loop._generate_with_heartbeat(_Stream(), [], [{"name": "weather"}], none)
    assert not [e for e in none.events if e["event"] == progress_bus.SPEAKING_PREVIEW]


# ── 4. the orb says the rest after it ───────────────────────────────────────

def test_chained_speech_waits_in_order_and_a_stop_drops_it(monkeypatch):
    from app.orb import voice_out

    said, gate = [], threading.Event()

    def fake_now(text, on_started=None, on_completed=None, on_failed=None):
        said.append(text)
        voice_out._speaking.set()

        def finish():
            gate.wait(2)
            voice_out._speaking.clear()
            if on_completed:
                on_completed()

        threading.Thread(target=finish, daemon=True).start()
        return True

    monkeypatch.setattr(voice_out, "_speak_now", fake_now)
    voice_out.set_enabled(True)
    voice_out._speaking.set()                                # something is already playing
    assert voice_out.speak("第一句。", after_current=True)
    assert voice_out.speak("第二句。", after_current=True)
    time.sleep(0.1)
    assert said == []                                       # waits for what is playing
    voice_out._speaking.clear()
    time.sleep(0.15)
    assert said == ["第一句。"]                              # in order, one at a time
    gate.set()
    time.sleep(0.2)
    assert said == ["第一句。", "第二句。"]

    said.clear()
    gate.clear()
    voice_out._speaking.set()
    voice_out.speak("不要說出來。", after_current=True)
    monkeypatch.setattr(voice_out, "_gen", {"n": voice_out._gen["n"]})
    voice_out._drop_chain()                                  # what stop() does first
    voice_out._speaking.clear()
    time.sleep(0.15)
    assert said == []
    gate.set()


def test_a_chained_piece_does_not_supersede_the_sentence_it_follows():
    from app.orb.tts_scheduler import ReplyTTSScheduler

    started = {}

    def speak_fn(text, on_started=None, on_completed=None, on_failed=None, after_current=False):
        started[text] = on_started
        return True

    stops = []
    sched = ReplyTTSScheduler(speak_fn, lambda: stops.append(1))
    sched.speak_once("r:early", "第一句。")
    sched.speak_once("r", "其餘的話。", after_current=True)
    started["第一句。"]()                                    # the first sentence starts AFTER the rest was queued
    assert stops == []
    sched.speak_once("other", "新的回覆。")
    started["其餘的話。"]()                                   # a new reply superseded it: stopped
    assert stops == [1]


def test_the_orb_says_what_the_server_says_is_left():
    from app.orb import app as orb_app

    reply = {"speakable": "台北今天陰天。下午有看房。", "spoken_preview": "台北今天陰天。",
             "voice_continuation": "下午有看房。"}
    assert orb_app._remaining_spoken_text(reply) == "下午有看房。"
    assert orb_app._remaining_spoken_text({**reply, "voice_continuation": ""}) == ""
    assert orb_app._remaining_spoken_text({"speakable": "只有一句。"}) == "只有一句。"


# ── 5. the voice state is what is happening ─────────────────────────────────

def test_recording_and_speaking_are_real_states_and_expire():
    from app.voice import session as s

    sess = s.VoiceSession(mic_authorized=True, state=s.ALWAYS_LISTENING)
    sess.mark_activity("recording", True, source="orb", now=100.0)
    assert sess.current_state(100.5) == s.ACTIVE_RECORDING
    sess.mark_activity("speaking", True, source="orb", now=101.0)
    assert sess.current_state(101.5) == s.SPEAKING           # speaking wins
    sess.mark_activity("speaking", False, now=102.0)
    assert sess.current_state(102.5) == s.ACTIVE_RECORDING
    assert sess.current_state(100.0 + s.ACTIVITY_TTL_S + 1) == s.ALWAYS_LISTENING   # a crashed client
    web = s.VoiceSession(mic_authorized=False)
    web.mark_activity("recording", True, source="web", now=1.0)
    assert web.current_state(1.5) == s.IDLE                  # no mic authorised, no recording


def test_the_voice_activity_api_and_the_server_echo_check():
    from fastapi.testclient import TestClient

    from app.main import app
    from app.orb import voice_out
    from app.voice import runtime as voice_runtime

    voice_runtime.get().authorize_mic(True)
    c = TestClient(app)
    r = c.post("/api/voice/runtime/activity", json={"kind": "recording", "active": True, "source": "orb"})
    assert r.json()["state"] == "active_recording"
    assert c.get("/api/voice/runtime").json()["label"] == "正在聆聽"
    c.post("/api/voice/runtime/activity", json={"kind": "recording", "active": False, "source": "orb"})
    assert voice_runtime.get().current_state() != "active_recording"
    voice_out._remember_speech("排程報告。今天台北陰天，下午有看房。")
    assert c.post("/api/voice/runtime/echo", json={"text": "今天台北陰天下午有看房"}).json()["echo"] is True
    assert c.post("/api/voice/runtime/echo", json={"text": "幫我開記事本"}).json()["echo"] is False


def test_a_scheduled_report_waits_for_the_owner_to_finish():
    from app.voice import runtime as voice_runtime

    voice_runtime.get().authorize_mic(True)
    voice_runtime.mark_activity("recording", True, source="orb")
    assert voice_runtime.wait_until_owner_is_quiet(timeout_s=0.2, poll_s=0.05) is False
    threading.Timer(0.1, lambda: voice_runtime.mark_activity("recording", False, source="orb")).start()
    assert voice_runtime.wait_until_owner_is_quiet(timeout_s=2.0, poll_s=0.02) is True


# ── 6. the owner's sheet, grouped ───────────────────────────────────────────

def _ledger(path: Path) -> Path:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "2026 年家庭帳本"
    ws.append([])
    ws.append(["日期", "分類", "金額"])
    ws.append([dt.date(2026, 1, 5), "餐飲", 120])
    ws.append(["115/01/20", "交通", "1,200 元"])                  # 民國 date, amount with 元
    ws.append([dt.datetime(2026, 2, 3, 9, 30), "餐飲", 300])
    ws.append(["2026/02/14", "娛樂", "看不懂"])
    ws.append(["", "", ""])
    ws.append(["小計", "", "=SUM(C4:C7)"])                         # no date: not a month
    wb.save(path)
    return path


def test_a_ledger_is_grouped_by_month_and_by_category(tmp_path):
    from app.files import sheet_analysis as sa

    t = sa.read_table(_ledger(tmp_path / "帳本.xlsx"))
    assert t.headers == ["日期", "分類", "金額"]
    assert sa.column_kinds(t) == ["date", "text", "number"]
    month = sa.analyze(t)
    assert month["rows"] == [["2026-01", 1320.0], ["2026-02", 300.0]]
    assert month["skipped_no_group"] == 1 and month["skipped_not_a_number"] == 1
    cat = sa.analyze(t, group_by="分類")
    assert cat["rows"][0] == ["交通", 1200.0] and cat["totals"] == [1620.0]
    assert sa.analyze(t, group_by="分類", how="count")["rows"][0][1] == 2.0
    food = sa.analyze(t, group_by="B", filter_column="分類", filter_value="餐飲")
    assert food["rows"] == [["餐飲", 420.0]]
    assert sa.analyze(t, period="quarter")["rows"] == [["2026-Q1", 1620.0]]
    with pytest.raises(sa.SheetError):
        sa.analyze(t, group_by="不存在的欄")


def test_a_csv_in_the_windows_encoding_is_read(tmp_path):
    from app.files import sheet_analysis as sa

    p = tmp_path / "銷售.csv"
    p.write_bytes("客戶,金額\n王先生,100\n李小姐,250\n王先生,50\n".encode("cp950"))
    found = sa.analyze(sa.read_table(p))
    assert found["rows"] == [["李小姐", 250.0], ["王先生", 150.0]]


def test_charts_are_drawn_for_each_kind(tmp_path):
    from PIL import Image

    from app.media import chart_image

    for kind in ("bar", "line", "pie"):
        out = chart_image.render(kind, ["一月", "二月", "三月"], [("金額", [120, 300, 50])], "測試", tmp_path / f"{kind}.png")
        with Image.open(out) as im:
            assert im.size == (chart_image.W, chart_image.H)
            assert len(set(im.convert("RGB").getdata())) > 20     # something was drawn
