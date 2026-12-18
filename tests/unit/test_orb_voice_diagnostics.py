from app.orb.app import (
    _is_mic_status_question,
    _skill_market_error_text,
    _speech_safe_text,
    _voice_race_summary,
)


def test_speech_safe_text_caps_long_reply(monkeypatch):
    monkeypatch.setenv("XIAOYAN_TTS_MAX_REPLY_CHARS", "20")

    text = _speech_safe_text("這是一段很長很長很長很長很長的回覆，畫面應該保留完整內容。")

    assert len(text) < 40
    assert "完整內容我放在畫面上" in text


def test_voice_race_summary_reports_parallel_results():
    text = _voice_race_summary({
        "mode": "parallel",
        "chosen": "cloud:interactions",
        "results": [
            {"source": "cloud:interactions", "ok": True, "reason": "ok", "latency_s": 0.3},
            {"source": "local", "ok": False, "reason": "empty_local", "latency_s": 0.7},
        ],
    })

    assert "cloud:interactions" in text
    assert "empty_local" in text


def test_voice_diagnostics_phrase_is_local_mic_status_question():
    assert _is_mic_status_question("語音診斷")
    assert _is_mic_status_question("幫我診斷語音")


def test_skill_market_error_text_explains_common_failures_without_secrets():
    assert _skill_market_error_text("market_rejected:404:找不到技能") == "找不到這個技能，可能已被移除。"
    assert _skill_market_error_text("market_rejected:503:市集維護中") == "技能市集暫時維護中，請稍後再試。"
    assert "連線失敗" in _skill_market_error_text("market_unreachable:TimeoutError")

    text = _skill_market_error_text(
        "market_rejected:400:bad Bearer SECRET_TOKEN user@example.com C:\\Users\\boss\\secret.txt"
    )
    assert "SECRET_TOKEN" not in text
    assert "user@example.com" not in text
    assert "C:\\Users" not in text
