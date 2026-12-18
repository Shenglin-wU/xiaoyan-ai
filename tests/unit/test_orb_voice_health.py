from __future__ import annotations

from app.orb import voice_native as V


class _Thread:
    def is_alive(self) -> bool:
        return True


def _voice(tmp_path):
    return V.NativeVoice(str(tmp_path), "", lambda text: None,
                         lambda: "Friday", lambda status: None)


def test_native_voice_health_marks_alive_but_stuck_loop_stale(tmp_path):
    nv = _voice(tmp_path)
    nv._run = True
    nv._thread = _Thread()
    nv._model = object()
    nv._last_loop_t = 1000.0

    h = nv.health(now=1121.0)

    assert h["alive"] is True
    assert h["last_loop_age_s"] == 121.0
    assert h["last_rms"] == 0.0
    assert h["noise"] == 0.0
    assert h["threshold"] == 0.0
    assert h["last_confidence"] is None
    assert h["last_stt_source"] == ""
    assert h["last_cloud_reason"] == ""
    assert "calibration" in h
    assert h["stale"] is True


def test_native_voice_health_does_not_restart_during_model_load(tmp_path):
    nv = _voice(tmp_path)
    nv._run = True
    nv._thread = _Thread()
    nv._model = None
    nv._last_loop_t = 1000.0

    h = nv.health(now=1200.0)

    assert h["alive"] is True
    assert h["stale"] is False


def test_native_voice_health_reports_calibration_samples(tmp_path):
    nv = _voice(tmp_path)
    nv._run = True
    nv._thread = _Thread()
    nv._model = object()
    nv._last_loop_t = 1000.0
    nv._noise_samples.extend([0.004, 0.005, 0.006])
    nv._speech_samples.extend([0.05, 0.055, 0.06])
    nv._last_confidence = 0.88
    nv._last_stt_source = "cloud:interactions"
    nv._last_cloud_reason = "ok"

    h = nv.health(now=1001.0)

    assert h["calibration"]["status"] == "good"
    assert h["last_confidence"] == 0.88
    assert h["last_stt_source"] == "cloud:interactions"
    assert h["last_cloud_reason"] == "ok"


def test_native_voice_exposes_current_instance_for_diagnostics(tmp_path, monkeypatch):
    nv = _voice(tmp_path)
    started = []
    monkeypatch.setattr(V.threading, "Thread",
                        lambda target, name, daemon: type(
                            "T",
                            (),
                            {"start": lambda self: started.append((target, name, daemon)),
                             "is_alive": lambda self: True},
                        )())

    nv.start()

    assert V.NativeVoice._instance is nv
    assert started and started[0][1] == "orb-native-voice"

    nv.stop()

    assert V.NativeVoice._instance is None


def test_native_voice_resets_transport_after_sleep_gap(tmp_path, monkeypatch):
    statuses = []
    nv = V.NativeVoice(str(tmp_path), "", lambda text: None,
                       lambda: "Friday", statuses.append)
    reset = []
    stopped = []
    monkeypatch.setattr(V.cloud_stt, "reset_connection", lambda: reset.append(True))
    monkeypatch.setattr(V.voice_out, "stop", lambda: stopped.append(True))

    assert nv._recover_capture_after_gap(0.5) is False
    assert nv._recover_capture_after_gap(3600) is True

    assert reset == [True]
    assert stopped == [True]
    assert nv.health()["resume_count"] == 1
    assert statuses[-1] == "系統已喚醒 · 重新連線語音…"


def test_microphone_retry_is_fast_and_bounded(tmp_path):
    nv = _voice(tmp_path)

    assert [nv._mic_retry_delay(i) for i in range(1, 8)] == [0.5, 1.0, 2.0, 4.0, 8.0, 16.0, 32.0]


def test_microphone_errors_have_actionable_status(tmp_path):
    nv = _voice(tmp_path)

    assert nv._classify_mic_error(RuntimeError("device busy"))[0] == "device_busy"
    assert nv._classify_mic_error(RuntimeError("permission denied"))[0] == "permission_denied"
    assert nv._classify_mic_error(RuntimeError("no default input device"))[0] == "device_removed"


def test_health_reports_privacy_safe_microphone_recovery_state(tmp_path):
    nv = _voice(tmp_path)
    nv._mic_open = False
    nv._mic_open_failures = 3
    nv._mic_error_kind = "device_busy"
    nv._last_mic_failure_at = 1000.0
    nv._next_mic_retry_at = 1003.0

    mic = nv.health(now=1001.0)["microphone"]

    assert mic == {
        "open": False,
        "failure_count": 3,
        "error_kind": "device_busy",
        "device_index": None,
        "device_name": "",
        "device_id": nv._mic_device_id,
        "profile": {},
        "last_open_age_s": None,
        "last_failure_age_s": 1.0,
        "retry_in_s": 2.0,
    }


def test_input_device_candidates_include_default_then_explicit_inputs(tmp_path):
    class SD:
        class default:
            device = (2, None)

        @staticmethod
        def query_devices(index=None, kind=None):
            if index is not None:
                return {"name": "Laptop Mic", "max_input_channels": 1}
            return [
                {"name": "Speaker", "max_input_channels": 0},
                {"name": "USB Mic", "max_input_channels": 1},
                {"name": "Laptop Mic", "max_input_channels": 1},
            ]

    candidates = V.NativeVoice._input_device_candidates(SD)

    assert candidates[0] == (2, "Laptop Mic")
    assert (1, "USB Mic") in candidates


def test_healthy_microphone_is_reused_until_failure(tmp_path):
    opened = []

    class Stream:
        def __init__(self, **kwargs):
            opened.append(kwargs.get("device"))

        def start(self):
            return None

    class SD:
        InputStream = Stream

        class default:
            device = (2, None)

        @staticmethod
        def query_devices(index=None, kind=None):
            if index is not None:
                return {"name": "Laptop Mic", "max_input_channels": 1}
            return [
                {"name": "Webcam Mic", "max_input_channels": 1},
                {"name": "USB Mic", "max_input_channels": 1},
                {"name": "Laptop Mic", "max_input_channels": 1},
            ]

    nv = _voice(tmp_path)
    nv._open_input_stream(SD, 480)
    nv._open_input_stream(SD, 480)

    assert opened == [2, 2]
    nv._advance_mic_candidate()
    nv._open_input_stream(SD, 480)
    assert opened[-1] == 0
