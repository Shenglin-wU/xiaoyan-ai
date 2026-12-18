from app.voice import runtime, session
from app.voice.session import VoiceSession


def test_standby_requires_mic_authorization():
    s = VoiceSession()
    assert s.enable_standby()["ok"] is False
    s.authorize_mic(True)
    assert s.enable_standby()["ok"] is True
    assert s.state == session.ALWAYS_LISTENING


def test_continuous_window_skips_wakeword():
    s = VoiceSession(continuous_enabled=True)
    s.authorize_mic(True)
    s.enable_standby()
    assert s.needs_wakeword(now=100.0) is True
    s.open_window("conv-1", now=100.0)
    assert s.needs_wakeword(now=250.0) is False
    assert s.needs_wakeword(now=290.0) is True


def test_continuous_disabled_always_needs_wakeword():
    s = VoiceSession(continuous_enabled=False)
    s.authorize_mic(True)
    s.open_window("c", now=0.0)
    assert s.needs_wakeword(now=1.0) is True


def test_auto_submit_policy():
    runtime.configure(voice_auto_submit=True)


def test_calibration_report_flags_good_and_noisy_samples():
    good = runtime.calibration_report(noise_rms=[0.004, 0.005, 0.006],
                                      speech_rms=[0.05, 0.055, 0.06])
    assert good["ok"] is True
    assert good["status"] == "good"

    noisy = runtime.calibration_report(noise_rms=[0.02, 0.022, 0.024],
                                       speech_rms=[0.035, 0.038, 0.04])
    assert noisy["ok"] is False
    assert noisy["status"] == "noisy_environment"
    assert runtime.should_auto_submit("幫我整理資料", 0.94)["auto_submit"] is True
    assert runtime.should_auto_submit("", 0.9)["auto_submit"] is False
    assert runtime.should_auto_submit("模糊聲音", 0.2)["reason"] == "low_confidence"
    assert runtime.should_auto_submit("幫我發", 0.9, high_risk_incomplete=True)["auto_submit"] is False
    runtime.configure(voice_auto_submit=False)
    assert runtime.should_auto_submit("幫我整理資料", 0.94)["reason"] == "auto_submit_disabled"
    runtime.configure(voice_auto_submit=True)


def test_status_is_honest_about_server_stt():
    st = runtime.status()
    assert st["server_stt_enabled"] is False
    assert st["client_layer"] == "web_speech_api"
    assert st["input_policy"]["primary"] == "desktop_native_voice"
    assert st["label"] in ("待命中", "正在聆聽", "正在回覆", "麥克風已關閉")
