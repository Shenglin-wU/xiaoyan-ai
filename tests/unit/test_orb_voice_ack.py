from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.orb.app import (_command_summary, _is_mic_status_question, _local_voice_reply, _speak_with_latency,
                         _voice_status_for, _voice_task_kind, _spoken_reply_text, _thinking_text, ChatPanel, Orb,
                         _voice_ack_text)

pytestmark = pytest.mark.usefixtures("friday_owner")


def test_voice_ack_skips_general_conversation():
    assert _voice_ack_text("早安") == ""
    assert _voice_ack_text("你覺得呢？") == ""
    assert _voice_ack_text("有聽到我說話嗎?") == ""


def test_speak_with_latency_records_tts_start_without_text(monkeypatch):
    calls = []

    def fake_speak(text, on_started=None):
        calls.append(("speak", text))
        assert on_started is not None
        on_started()
        return True

    monkeypatch.setattr("app.orb.app._TTS_SCHEDULER._speak_fn", fake_speak)
    monkeypatch.setattr("app.orb.app.latency_metrics.record_response",
                        lambda **kw: calls.append(("metric", kw)))

    _speak_with_latency("測試朗讀內容", started_at=0.0, capture_mode="physical_mic")

    assert calls[0] == ("speak", "測試朗讀內容")
    assert calls[1][0] == "metric"
    assert calls[1][1]["capture_mode"] == "physical_mic"
    assert calls[1][1]["response_to_tts_ms"] >= 0
    assert "測試朗讀內容" not in str(calls[1][1])


def test_speak_with_latency_records_not_queued(monkeypatch):
    calls = []

    monkeypatch.setattr(
        "app.orb.app._TTS_SCHEDULER._speak_fn",
        lambda text, on_started=None: False,
    )
    monkeypatch.setattr("app.orb.app.voice_out.is_enabled", lambda: True)
    monkeypatch.setattr("app.orb.app.latency_metrics.record_response",
                        lambda **kw: calls.append(kw))

    _speak_with_latency("測試朗讀內容", capture_mode="physical_mic")

    assert calls == [{
        "success": False,
        "capture_mode": "physical_mic",
        "reason": "tts_not_queued",
    }]


def test_speak_with_latency_records_voice_output_disabled(monkeypatch):
    calls = []

    monkeypatch.setattr(
        "app.orb.app._TTS_SCHEDULER._speak_fn",
        lambda text, on_started=None: False,
    )
    monkeypatch.setattr("app.orb.app.voice_out.is_enabled", lambda: False)
    monkeypatch.setattr("app.orb.app.latency_metrics.record_response",
                        lambda **kw: calls.append(kw))

    _speak_with_latency("測試朗讀內容", capture_mode="physical_mic")

    assert calls == [{
        "success": False,
        "capture_mode": "physical_mic",
        "reason": "voice_output_disabled",
    }]


def test_voice_reply_records_empty_spoken_reply(monkeypatch):
    calls = []

    monkeypatch.setattr("app.orb.app.latency_metrics.record_response",
                        lambda **kw: calls.append(("metric", kw)))
    monkeypatch.setattr("app.orb.app._speak_with_latency",
                        lambda text, **kw: calls.append(("speak", text, kw)))

    panel = SimpleNamespace(
        clear_thinking=lambda: calls.append(("clear",)),
        render_blocks=lambda reply: calls.append(("render", reply)),
        apply_fresh_start=lambda reply: None,     # 「清空對話」 meta (conversation_start_fresh)
    )
    orb = SimpleNamespace(
        _voice_latency_turns={1: 100.0},
        is_latest_voice_turn=lambda seq: True,
        set_busy=lambda value: calls.append(("busy", value)),
        _voice_active=True,
        _interrupted=False,
        panel=panel,
        _voice_status=lambda label: calls.append(("status", label)),
        _run_pending_followup=lambda: calls.append(("followup",)),
    )

    Orb._voice_reply(orb, {"display": "", "speakable": "", "status": "done"}, seq=1)

    assert not any(item[0] == "speak" for item in calls)
    assert ("metric", {
        "success": False,
        "capture_mode": "physical_mic",
        "reason": "empty_spoken_reply",
    }) in calls


def test_pending_followup_reuses_existing_user_bubble():
    calls = []
    orb = SimpleNamespace(
        _pending_followup="幫我打開 LINE",
        panel=SimpleNamespace(
            _send_text=lambda text, **kwargs: calls.append((text, kwargs))
        ),
        after=lambda delay, callback: callback(),
    )

    Orb._run_pending_followup(orb)

    assert orb._pending_followup is None
    assert calls == [("幫我打開 LINE", {"display": False})]


def test_pending_followup_does_not_override_a_newer_busy_command():
    callbacks = []
    calls = []
    orb = SimpleNamespace(
        _pending_followup="older followup",
        _busy=False,
        panel=SimpleNamespace(
            _send_text=lambda text, **kwargs: calls.append((text, kwargs))
        ),
        after=lambda delay, callback: callbacks.append(callback),
    )

    Orb._run_pending_followup(orb)
    orb._busy = True
    callbacks[0]()

    assert calls == []


def test_stale_typed_reply_never_renders_over_new_command():
    calls = []
    orb = SimpleNamespace(
        _voice_turn_seq=2,
        _request_inflight_seq=1,
        _interrupted=True,
        is_latest_voice_turn=lambda seq: seq == 2,
        set_busy=lambda value: calls.append(("busy", value)),
        _run_pending_followup=lambda: calls.append(("followup",)),
    )
    panel = SimpleNamespace(
        orb=orb,
        clear_thinking=lambda: calls.append(("clear",)),
        render_blocks=lambda reply: calls.append(("render", reply)),
        apply_fresh_start=lambda reply: None,     # 「清空對話」 meta (conversation_start_fresh)
    )

    ChatPanel._reply(panel, {"display": "old reply", "status": "done"}, seq=1)

    assert ("busy", False) in calls
    assert ("clear",) in calls
    assert ("followup",) in calls
    assert not any(item[0] == "render" for item in calls)


def test_stale_voice_reply_never_renders_or_speaks(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "app.orb.app.latency_metrics.record_response",
        lambda **kw: calls.append(("metric", kw)),
    )
    monkeypatch.setattr(
        "app.orb.app._speak_with_latency",
        lambda text, **kw: calls.append(("speak", text)),
    )
    panel = SimpleNamespace(
        clear_thinking=lambda: calls.append(("clear",)),
        render_blocks=lambda reply: calls.append(("render", reply)),
        apply_fresh_start=lambda reply: None,     # 「清空對話」 meta (conversation_start_fresh)
    )
    orb = SimpleNamespace(
        _voice_latency_turns={1: 100.0},
        _voice_turn_seq=2,
        _request_inflight_seq=1,
        is_latest_voice_turn=lambda seq: seq == 2,
        set_busy=lambda value: calls.append(("busy", value)),
        _voice_active=True,
        _interrupted=False,
        panel=panel,
        _run_pending_followup=lambda: calls.append(("followup",)),
    )

    Orb._voice_reply(orb, {"display": "old reply", "speakable": "old"}, seq=1)

    assert ("busy", False) in calls
    assert not any(item[0] == "render" for item in calls)
    assert not any(item[0] == "speak" for item in calls)


def test_followup_starts_when_interrupt_reply_arrives_after_old_task_finished():
    calls = []
    orb = SimpleNamespace(
        _busy=False,
        _interrupted=False,
        _pending_followup=None,
        panel=SimpleNamespace(_add=lambda *args: calls.append(("panel", args))),
        _run_pending_followup=lambda: calls.append(("followup",)),
    )

    Orb._after_interrupt(
        orb,
        {"ok": True, "needs_followup_turn": True, "reply": "switching"},
        "new task",
    )

    assert orb._pending_followup == "new task"
    assert orb._interrupted is False
    assert ("followup",) in calls


def test_native_voice_status_records_tts_start_without_text(monkeypatch):
    from app.orb import voice_native

    calls = []

    def fake_speak(text, on_started=None):
        calls.append(("speak", text))
        assert on_started is not None
        on_started()
        return True

    monkeypatch.setattr(voice_native.voice_out, "speak", fake_speak)
    monkeypatch.setattr(voice_native.latency_metrics, "record_response",
                        lambda **kw: calls.append(("metric", kw)))

    assert voice_native._speak_status_with_latency("我在，請說。", started_at=0.0) is True

    assert calls[0] == ("speak", "我在，請說。")
    assert calls[1][0] == "metric"
    assert calls[1][1]["capture_mode"] == "physical_mic"
    assert calls[1][1]["response_to_tts_ms"] >= 0
    assert "我在，請說" not in str(calls[1][1])


def test_native_voice_status_records_not_queued(monkeypatch):
    from app.orb import voice_native

    calls = []
    monkeypatch.setattr(voice_native.voice_out, "speak",
                        lambda text, on_started=None: False)
    monkeypatch.setattr(voice_native.latency_metrics, "record_response",
                        lambda **kw: calls.append(kw))

    assert voice_native._speak_status_with_latency("我在，請說。") is False

    assert calls == [{
        "success": False,
        "capture_mode": "physical_mic",
        "reason": "tts_not_queued",
    }]


def test_voice_command_feedback_passes_text_shown_baseline(monkeypatch):
    calls = []

    monkeypatch.setattr("app.orb.app.voice_out.stop", lambda: calls.append(("stop",)))
    monkeypatch.setattr("app.orb.app._voice_ack_text", lambda text, user, name: "收到，正在處理。")
    monkeypatch.setattr("app.orb.app._speak_with_latency",
                        lambda text, **kw: calls.append(("speak", text, kw)))

    panel = SimpleNamespace(_add=lambda *args: calls.append(("panel", args)))
    orb = SimpleNamespace(
        _voice_turn_seq=0,
        _user_title="BOSS",
        name="小言",
        panel=panel,
        _voice_status=lambda label: calls.append(("status", label)),
    )

    seq = Orb.begin_command_feedback(orb, "幫我開 YouTube", source="voice", started_at=123.456)

    assert seq == 1
    speak_call = next(item for item in calls if item[0] == "speak")
    assert speak_call[2]["capture_mode"] == "physical_mic"
    assert speak_call[2]["started_at"] == 123.456


def test_busy_voice_interrupt_stops_old_speech_without_acknowledging_new_task(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "app.orb.app.voice_out.stop",
        lambda: calls.append(("stop_speech",)),
    )
    panel = SimpleNamespace(
        clear_thinking=lambda: calls.append(("clear",)),
        _add=lambda *args: calls.append(("panel", args)),
    )
    orb = SimpleNamespace(
        panel=panel,
        _busy=True,
        _voice_turn_seq=4,
        interrupt_task=lambda text, modality: calls.append(("interrupt", text, modality)),
        _continues_last_voice_command=lambda text: False,
    )

    Orb._on_voice_text(orb, "取 消")

    assert ("interrupt", "取 消", "voice") in calls
    assert ("stop_speech",) in calls
    # The running request is given up only once the server says this stops it
    # (Orb._after_interrupt); ordinary chat mid-task must not lose its answer.
    assert orb._voice_turn_seq == 4
    assert not any(item[0] == "speak" for item in calls)


def test_voice_callback_deduplicates_before_rendering_second_bubble(monkeypatch):
    calls = []
    now = 100.0
    monkeypatch.setattr("app.orb.app.time.monotonic", lambda: now)
    panel = SimpleNamespace(
        clear_thinking=lambda: calls.append(("clear",)),
        _add=lambda *args: calls.append(("panel", args)),
    )
    orb = SimpleNamespace(
        panel=panel,
        _last_voice_input_key="幫我打開fb",
        _last_voice_input_at=99.0,
        _native_voice=None,
    )

    Orb._on_voice_text(orb, "幫我打開 FB。")

    assert calls == []


def test_spoken_reply_uses_short_speakable_by_default():
    reply = {
        "display": "第一句。第二句。第三句。第四句。",
        "speakable": "第一句。",
    }
    assert _spoken_reply_text(reply) == reply["speakable"]


def test_spoken_reply_can_read_full_display_for_read_aloud(monkeypatch):
    monkeypatch.setenv("XIAOYAN_TTS_READ_FULL", "1")
    reply = {
        "display": "第一句。第二句。第三句。第四句。",
        "speakable": "第一句。",
    }
    assert _spoken_reply_text(reply) == reply["display"]


def test_spoken_reply_falls_back_to_speakable():
    assert _spoken_reply_text({"display": "", "speakable": "短句"}) == "短句"


def test_spoken_reply_does_not_read_urls_aloud():
    spoken = _spoken_reply_text({
        "display": "資料整理好了：https://twfzai.com/download/XiaoyanAI-Setup.exe",
        "speakable": "",
    })
    assert "https://" not in spoken
    assert "連結" in spoken


def test_voice_ack_for_search_or_analysis():
    assert _voice_ack_text("幫我查桃園房價") == (
        "收到，我現在查資料，結果會放在畫面上。"
    )
    assert _voice_ack_text("分析這份資料") == (
        "收到，我現在查資料，結果會放在畫面上。"
    )


def test_voice_ack_for_file_outputs():
    assert _voice_ack_text("整理成 PDF 給我下載") == (
        "收到，我現在整理檔案，完成後放在對話裡。"
    )
    assert _voice_ack_text("幫我查天氣", "老闆") == "老闆，收到，我現在查天氣，結果會放在畫面上。"
    assert _voice_ack_text("幫我截圖") == "收到，我現在幫您截圖。"
    assert _voice_ack_text("現在幾點") == "收到，我看一下。"


def test_voice_ack_for_computer_operation():
    assert _voice_ack_text("打開 YouTube") == (
        "好的，我現在幫您打開YouTube。"
    )
    assert _voice_ack_text("幫我開啟YOUTUBE撥放熱血音樂", "BOSS") == (
        "BOSS，好的，我現在幫您播放熱血音樂。"
    )
    assert _voice_ack_text("幫我打開 Google", "老闆") == (
        "老闆，好的，我現在幫您打開Google。"
    )


def test_voice_ack_for_stop_command():
    assert _voice_ack_text("停") == "收到，我先停止目前動作。"


def test_voice_ack_is_short_for_fast_first_audio():
    assert len(_voice_ack_text("幫我查桃園市楊梅區中正路附近實價登錄並整理成 PDF")) < 32
    assert "我聽到你要我" not in _voice_ack_text("幫我查桃園房價")


def test_command_summary_is_short_and_generic():
    assert _command_summary("Friday 幫我查桃園市楊梅區中正路附近實價登錄並整理成 PDF",
                            assistant_name="Friday") == (
        "幫我查桃園市楊梅區中正路附近實價登錄並整理成…"
    )


def test_mic_status_question_is_local_intent():
    assert _is_mic_status_question("你可以聽到麥克風嗎") is True
    assert _is_mic_status_question("你聽得到我說話嗎") is False
    assert _is_mic_status_question("有聽到我說話嗎?") is False
    assert _is_mic_status_question("你有聽到我說話嗎？") is False
    assert "聽到了" in _local_voice_reply("有聽到嗎", "Friday")
    assert _local_voice_reply("Fry Day", "Friday") == "我在，請說。"
    assert _is_mic_status_question("幫我查桃園房價") is False


def test_thinking_text_matches_task_kind():
    assert _thinking_text("小言", "幫我查資料") == "小言正在查資料…"
    assert _thinking_text("小言", "整理成 PDF") == "小言正在整理檔案…"
    assert _thinking_text("小言", "幫我查天氣") == "小言正在查天氣…"
    assert _thinking_text("小言", "現在幾點") == "小言正在確認時間…"
    assert _thinking_text("小言", "幫我截圖") == "小言正在擷取畫面…"
    assert _thinking_text("小言", "YouTube 播放熱血音樂") == "小言正在準備播放…"
    assert _thinking_text("小言", "打開 YouTube") == "小言正在操作電腦…"
    assert _thinking_text("小言", "早安") == "小言思考中…"


def test_voice_stage_status_matches_task_kind():
    assert _voice_status_for("received", "幫我截圖") == "已收到 · 截圖"
    assert _voice_status_for("executing", "幫我查天氣") == "查天氣…"
    assert _voice_status_for("done") == "完成"
    assert _voice_status_for("failed") == "卡住 · 請看畫面"


def test_voice_task_kind_classifies_common_jarvis_tasks():
    assert _voice_task_kind("幫我開啟 YouTube 播放音樂") == "media"
    assert _voice_task_kind("整理成 PDF") == "file"
    assert _voice_task_kind("查明天桃園天氣") == "weather"
    assert _voice_task_kind("現在幾點") == "time"
    assert _voice_task_kind("截圖") == "screenshot"
    assert _voice_task_kind("查實價登錄") == "research"
    assert _voice_task_kind("開 LINE") == "operate"


def test_local_voice_reply_for_tiny_social_turns():
    assert _local_voice_reply("早安", "Friday").startswith("早安")
    assert _local_voice_reply("Friday 早安", "Friday").startswith("早安")
    assert "醒著" in _local_voice_reply("Friday 起床", "Friday")
    assert "醒著" in _local_voice_reply("小美起床", "小美")
    assert "待命" in _local_voice_reply("Friday 你在嗎", "Friday")
    assert "每一句話" in _local_voice_reply("Friday 講話", "Friday")
    assert "每一句話" in _local_voice_reply("回答我", "小美")
    assert _local_voice_reply("幫我查天氣", "Friday") == ""
