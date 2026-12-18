"""Wake-word block 1 — the isolated-venv KWS bridge contract (offline, engine-free).

These run WITHOUT sherpa-onnx installed: the subprocess is injected/mocked, so they
lock the bridge's parsing, the honest engine-absent / timeout / failure behaviour, and
the command the worker is driven with. The REAL detection (sherpa-onnx on SAPI fixtures)
lives in tests/integration/test_kws_detect.py and skips when the engine is absent.
"""

from __future__ import annotations

import subprocess

from app.voice.wakeword import kws_bridge as kb


# ── bridge: worker-output parsing ────────────────────────────────────────────
def test_parse_output_valid():
    r = kb._parse_output('{"ok": true, "detected": true, "keywords": ["小言"]}')
    assert r["detected"] is True and r["keywords"] == ["小言"]


def test_parse_output_takes_last_json_line_ignoring_warnings():
    out = "Creating a resampler:\n{\"ok\": true, \"detected\": false, \"keywords\": []}\n"
    assert kb._parse_output(out)["detected"] is False


def test_parse_output_empty_and_bad():
    assert kb._parse_output("")["ok"] is False
    assert kb._parse_output("   ")["error"] == "empty_worker_output"
    assert kb._parse_output("not json")["error"] == "bad_worker_output"


# ── bridge: detect_file ──────────────────────────────────────────────────────
def test_detect_file_engine_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(kb, "engine_available", lambda: False)
    r = kb.detect_file(str(tmp_path / "x.wav"))
    assert r["ok"] is False and r["error"] == "kws_engine_not_installed"


def test_detect_file_audio_missing(monkeypatch):
    monkeypatch.setattr(kb, "engine_available", lambda: True)
    r = kb.detect_file("does_not_exist.wav")
    assert r["ok"] is False and "audio_not_found" in r["error"]


def test_detect_file_with_injected_runner(monkeypatch, tmp_path):
    monkeypatch.setattr(kb, "engine_available", lambda: True)
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"RIFFxxxx")
    seen = {}

    def runner(cmd, timeout):
        seen["cmd"] = cmd
        return '{"ok": true, "detected": true, "keywords": ["小言"], "sample_rate": 22050}'

    r = kb.detect_file(str(audio), threshold=0.2, score=2.0, runner=runner)
    assert r["ok"] is True and r["detected"] is True and r["keywords"] == ["小言"]
    cmd = seen["cmd"]
    # the worker is driven with the model dir, the 小言 keyword file, and tuning args
    assert "--audio" in cmd and "--model-dir" in cmd and "--keywords-file" in cmd
    assert str(kb.keywords_file()) in cmd
    assert "--score" in cmd and "2.0" in cmd


def test_detect_file_timeout(monkeypatch, tmp_path):
    monkeypatch.setattr(kb, "engine_available", lambda: True)
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"x")

    def runner(cmd, timeout):
        raise subprocess.TimeoutExpired(cmd, timeout)

    r = kb.detect_file(str(audio), runner=runner)
    assert r["ok"] is False and r["error"] == "detect_timeout"


def test_detect_file_failure_is_honest_not_faked(monkeypatch, tmp_path):
    """A worker error must surface as ok=False — never a fabricated detection."""
    monkeypatch.setattr(kb, "engine_available", lambda: True)
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"x")

    def runner(cmd, timeout):
        return '{"ok": false, "error": "RuntimeError: boom"}'

    r = kb.detect_file(str(audio), runner=runner)
    assert r["ok"] is False and "boom" in r["error"]
    assert "detected" not in r or r.get("detected") is not True


# ── bridge: on-disk availability + repo keyword artifact ─────────────────────
def test_engine_available_false_when_python_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("XIAOYAN_KWS_PYTHON", str(tmp_path / "nope.exe"))
    assert kb.engine_available() is False


def test_keyword_file_ships_with_xiaoyan():
    kf = kb.keywords_file()
    assert kf.is_file()
    text = kf.read_text(encoding="utf-8")
    assert "@小言" in text                 # the 「小言」 wake word is defined
    assert text.split("@")[0].strip()       # pinyin tokens precede the display text


# ── bridge: LIVE microphone mode (wake word = the user's chosen name) ─────────
def test_live_command_uses_dynamic_wake_word():
    """The live command drives the worker with the user's NAME as --wake-word and the
    --listen flag — never a hard-coded 「小言」 keyword file (that is generated at runtime
    from the name, so renaming the assistant re-tokenises the wake word)."""
    cmd = kb.live_command("小美")
    assert "--listen" in cmd
    assert "--wake-word" in cmd and "小美" in cmd
    assert "--model-dir" in cmd
    assert "--keywords-file" not in cmd          # live mode generates its own keyword
    assert str(kb.kws_python()) in cmd and str(kb.worker_script()) in cmd


def test_live_command_strips_whitespace_in_name():
    cmd = kb.live_command("  小言  ")
    i = cmd.index("--wake-word")
    assert cmd[i + 1] == "小言"


def test_live_command_passes_tuning():
    cmd = kb.live_command("阿福", threshold=0.3, score=1.5)
    assert "--threshold" in cmd and "0.3" in cmd
    assert "--score" in cmd and "1.5" in cmd


def test_live_available_false_when_python_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("XIAOYAN_KWS_PYTHON", str(tmp_path / "nope.exe"))
    assert kb.live_available() is False


def test_probe_wake_word_ok(monkeypatch):
    monkeypatch.setattr(kb, "live_available", lambda: True)

    def runner(cmd, timeout):
        assert "--self-test" in cmd and "小安" in cmd
        return '{"event": "ready", "wake_word": "小安", "tokens": "x iǎo ān"}'

    r = kb.probe_wake_word("小安", runner=runner)
    assert r["ok"] is True and r["tokens"] == "x iǎo ān"


def test_probe_wake_word_tokenize_failed_is_honest(monkeypatch):
    monkeypatch.setattr(kb, "live_available", lambda: True)
    r = kb.probe_wake_word("01", runner=lambda cmd, timeout:
                           '{"event": "error", "error": "tokenize_failed:01"}')
    assert r["ok"] is False and "tokenize" in r["error"]


def test_probe_wake_word_empty_and_engine_absent(monkeypatch):
    assert kb.probe_wake_word("")["ok"] is False
    monkeypatch.setattr(kb, "live_available", lambda: False)
    assert kb.probe_wake_word("小安")["error"] == "kws_engine_not_installed"


def test_live_command_capture_flags():
    """Stage 2: capture_command adds --capture-command + the wav output dir."""
    cmd = kb.live_command("小安", capture_command=True, audio_out_dir="D:/aud")
    assert "--capture-command" in cmd
    i = cmd.index("--audio-out-dir")
    assert cmd[i + 1] == "D:/aud"
    # default (no capture) stays a pure wake listener
    assert "--capture-command" not in kb.live_command("小安")


# ── worker: post-wake command capture (energy VAD) — pure stdlib, no mic/sherpa ──
def test_capture_command_vad_writes_wav(tmp_path):
    import array
    import queue

    from app.voice.wakeword import kws_worker

    sr = 16000
    block = int(0.1 * sr)

    def frame(amp):
        return array.array("f", [amp] * block).tobytes()

    q: "queue.Queue" = queue.Queue()
    for _ in range(2):
        q.put(frame(0.0))      # initial quiet (within start_timeout)
    for _ in range(5):
        q.put(frame(0.1))      # speech (rms 0.1 > threshold) → records
    for _ in range(12):
        q.put(frame(0.0))      # ≥1.0s trailing silence → ends capture

    out = kws_worker._capture_command(q, sr, str(tmp_path), silence_sec=1.0, start_timeout=3.0)
    assert out and out["path"].endswith(".wav")
    import os
    assert os.path.isfile(out["path"]) and os.path.getsize(out["path"]) > 44  # has audio data
    assert out["duration"] > 0


def test_capture_command_returns_none_when_no_speech(tmp_path):
    import array
    import queue

    from app.voice.wakeword import kws_worker

    sr = 16000
    block = int(0.1 * sr)
    q: "queue.Queue" = queue.Queue()
    for _ in range(40):        # only silence past start_timeout → honest no-command
        q.put(array.array("f", [0.0] * block).tobytes())
    assert kws_worker._capture_command(q, sr, str(tmp_path), start_timeout=2.0) is None
