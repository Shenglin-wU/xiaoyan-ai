from app.voice import diagnostics as d


def test_voice_diagnostics_reports_good_health():
    summary = d.summarize_native_health({
        "alive": True,
        "calibration": {"status": "good"},
        "last_confidence": 0.9,
        "last_cloud_reason": "ok",
        "last_stt_race": {
            "results": [{"source": "cloud:interactions", "ok": True, "latency_s": 0.4}]
        },
    })

    assert summary["overall"] == "good"
    assert summary["issues"] == []
    assert "正常" in d.one_line(summary)


def test_voice_diagnostics_flags_mic_noise_and_low_confidence():
    summary = d.summarize_native_health({
        "alive": True,
        "calibration": {"status": "noisy_environment"},
        "last_confidence": 0.48,
        "last_cloud_reason": "ok",
    })

    assert summary["overall"] == "needs_attention"
    assert "noisy_environment" in summary["issues"]
    assert "last_low_confidence" in summary["issues"]


def test_voice_diagnostics_flags_vad_long_capture():
    summary = d.summarize_native_health({
        "alive": True,
        "calibration": {"status": "good"},
        "last_confidence": 0.9,
        "last_voice_timing": {"audio_duration_s": 7.2, "stt_elapsed_s": 0.4},
        "speech_end_ratio": 0.84,
        "max_utter_s": 5.8,
    })

    assert "vad_long_capture" in summary["issues"]
    assert summary["signals"]["speech_end_ratio"] == 0.84
    assert summary["signals"]["max_utter_s"] == 5.8
    assert any("收音段偏長" in item for item in summary["advice"])


def test_voice_diagnostics_flags_local_only_on_slow_laptop():
    summary = d.summarize_native_health({
        "alive": True,
        "calibration": {"status": "good"},
        "last_cloud_reason": "cloud_stt_unavailable",
        "last_stt_race": {"mode": "local_only", "chosen": "local"},
        "last_voice_timing": {"audio_duration_s": 4.2, "stt_elapsed_s": 1.4},
    })

    assert "cloud_stt_not_available" in summary["issues"]
    assert any("本機語音辨識" in item for item in summary["advice"])


def test_voice_diagnostics_flags_slow_or_failed_stt():
    summary = d.summarize_native_health({
        "alive": True,
        "calibration": {"status": "good"},
        "last_cloud_reason": "TimeoutException",
        "last_stt_race": {
            "results": [
                {"source": "cloud", "ok": False, "latency_s": 2.5},
                {"source": "local", "ok": True, "latency_s": 2.8},
            ]
        },
    })

    assert "slow_stt_backend" in summary["issues"]
    assert "cloud_stt_issue" in summary["issues"]
    assert any("TimeoutException" in item for item in summary["advice"])


def test_voice_diagnostics_flags_pipeline_timing():
    summary = d.summarize_native_health({
        "alive": True,
        "calibration": {"status": "good"},
        "last_voice_timing": {
            "queue_wait_s": 1.2,
            "stt_elapsed_s": 2.4,
            "dispatch_elapsed_s": 1.5,
        },
    })

    assert "stt_queue_delay" in summary["issues"]
    assert "stt_elapsed_slow" in summary["issues"]
    assert "voice_dispatch_delay" in summary["issues"]


def test_voice_diagnostics_flags_broken_thread():
    summary = d.summarize_native_health({"alive": False})

    assert summary["overall"] == "broken"
    assert "voice_thread_not_running" in summary["issues"]


def test_voice_diagnostics_write_report(tmp_path):
    log = tmp_path / "orb_voice.log"
    log.write_text("a\nb\nc\n", encoding="utf-8")

    res = d.write_report({"alive": True, "calibration": {"status": "good"}},
                         log_path=str(log), output_dir=tmp_path)

    path = tmp_path / res["path"].split("\\")[-1]
    assert res["ok"] is True
    assert path.exists()
    text = path.read_text(encoding="utf-8")
    assert "orb_voice_log_tail" in text
