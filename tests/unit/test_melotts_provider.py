"""Voice stage 2 (TTS / speak) — the isolated-venv MeloTTS bridge + provider (offline).

These run WITHOUT the heavy engine installed: the subprocess is injected/mocked, so they
lock the bridge's progress-tolerant JSON parsing, the provider's honest behaviour, and
its place in the pluggable registry. The REAL synthesis (MeloTTS on CPU → a wav) lives in
tests/integration/test_melotts_speak.py and skips when the engine is absent.
"""

from __future__ import annotations

import subprocess

import pytest

from app.voice.providers.melotts import MeloTTS
from app.voice.tts import melo_bridge as mb


# ── bridge: worker-output parsing (MeloTTS prints progress before the JSON) ───
def test_parse_output_valid():
    r = mb._parse_output('{"ok": true, "out": "a.wav", "bytes": 100}')
    assert r["ok"] is True and r["out"] == "a.wav"


def test_parse_output_scans_past_progress_lines():
    out = (" > Text split to sentences.\n"
           "100%|####| 2/2 [00:20<00:00]\n"
           '{"ok": true, "out": "x.wav", "bytes": 42}\n')
    r = mb._parse_output(out)
    assert r["ok"] is True and r["bytes"] == 42


def test_parse_output_empty_and_bad():
    assert mb._parse_output("")["ok"] is False
    assert mb._parse_output("   ")["error"] == "empty_worker_output"
    assert mb._parse_output("just progress, no json")["error"] == "bad_worker_output"


# ── bridge: synthesize_file ──────────────────────────────────────────────────
def test_synthesize_engine_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(mb, "engine_available", lambda: False)
    r = mb.synthesize_file("你好", str(tmp_path / "o.wav"))
    assert r["ok"] is False and r["error"] == "melotts_engine_not_installed"


def test_synthesize_empty_text(monkeypatch):
    monkeypatch.setattr(mb, "engine_available", lambda: True)
    assert mb.synthesize_file("   ", "o.wav")["error"] == "empty_text"


def test_synthesize_with_injected_runner(monkeypatch, tmp_path):
    monkeypatch.setattr(mb, "engine_available", lambda: True)
    seen = {}

    def runner(cmd, timeout):
        seen["cmd"] = cmd
        return '{"ok": true, "out": "o.wav", "bytes": 1234, "language": "ZH", "speed": 1.2}'

    r = mb.synthesize_file("小言你好", str(tmp_path / "o.wav"), speed=1.2, runner=runner)
    assert r["ok"] is True and r["bytes"] == 1234
    cmd = seen["cmd"]
    assert "--text" in cmd and "小言你好" in cmd
    assert "--speed" in cmd and "1.2" in cmd and "--out" in cmd


def test_synthesize_timeout(monkeypatch, tmp_path):
    monkeypatch.setattr(mb, "engine_available", lambda: True)

    def runner(cmd, timeout):
        raise subprocess.TimeoutExpired(cmd, timeout)

    r = mb.synthesize_file("你好", str(tmp_path / "o.wav"), runner=runner)
    assert r["ok"] is False and r["error"] == "synthesize_timeout"


# ── provider: honest behaviour + registry placement ──────────────────────────
def test_provider_unavailable_raises(monkeypatch):
    monkeypatch.setattr(mb, "engine_available", lambda: False)
    p = MeloTTS()
    assert p.available() is False
    assert p.diagnose()["reason"] == "isolated_melotts_venv_not_installed"
    with pytest.raises(RuntimeError):
        p.synthesize("你好世界")


def test_provider_empty_text_raises(monkeypatch):
    monkeypatch.setattr(mb, "engine_available", lambda: True)
    with pytest.raises(ValueError):
        MeloTTS().synthesize("   ")


def test_provider_returns_artifact_dict(monkeypatch):
    monkeypatch.setattr(mb, "engine_available", lambda: True)
    monkeypatch.setattr(mb, "synthesize_file",
                        lambda text, out, **k: {"ok": True, "out": out, "bytes": 999})
    res = MeloTTS().synthesize("小言會說話了", speed=1.0)
    assert res["provider"] == "melotts" and res["bytes"] == 999
    assert res["artifact_path"].endswith(".wav")


def test_provider_failure_is_honest_not_faked(monkeypatch):
    monkeypatch.setattr(mb, "engine_available", lambda: True)
    monkeypatch.setattr(mb, "synthesize_file",
                        lambda text, out, **k: {"ok": False, "error": "boom"})
    with pytest.raises(RuntimeError):
        MeloTTS().synthesize("你好")


def test_provider_license_is_mit():
    d = MeloTTS().diagnose()
    assert d["license_code"] == "MIT"
    assert d["requires_gpu"] is False


def test_registry_includes_melotts_in_priority_order():
    from app.voice import tts_provider_registry as reg

    names = [p.name for p in reg.all_providers()]
    # 神經語音在前;OS 內建保底(Windows SAPI / macOS say)在最後一層(每台機器只會有一個 available)
    assert names == ["cosyvoice", "melotts", "gpt_sovits", "windows_sapi", "macos_say"]
    # MeloTTS sits above GPT-SoVITS and below CosyVoice
    assert names.index("melotts") < names.index("gpt_sovits")
    assert names.index("cosyvoice") < names.index("melotts")
    # 兩個 OS 保底 provider 都排在神經語音之後
    assert names.index("windows_sapi") > names.index("gpt_sovits")
    assert names.index("macos_say") > names.index("gpt_sovits")
    assert reg.status()["priority"][-2:] == ["windows_sapi", "macos_say"]
