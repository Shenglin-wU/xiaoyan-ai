from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "voice_tts_self_test.py"
SPEC = importlib.util.spec_from_file_location("voice_tts_self_test", SCRIPT)
mod = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(mod)


def test_tts_self_test_success_report_is_diagnostic_only(monkeypatch):
    def fake_post(url, payload, *, timeout):
        assert url == "http://local/api/voice/tts-self-test"
        assert "text" in payload
        return 200, {
            "ok": True,
            "reason": "started",
            "latency_ms": 123.4,
            "capture_mode": "desktop_tts_self_test",
            "formal_evidence": False,
        }

    monkeypatch.setattr(mod, "_post_json", fake_post)

    out = mod.run(base_url="http://local", timeout=1)

    assert out["ok"] is True
    assert out["formal_evidence"] is False
    assert out["capture_mode"] == "desktop_tts_self_test"
    assert out["checks"]["diagnostic_only"] is True
    assert "no_text_no_audio" in out["privacy"]
    assert "text" not in out
    assert "audio" not in out
    assert "payload" not in out


def test_tts_self_test_connection_error_is_actionable(monkeypatch):
    import urllib.error

    def fake_post(url, payload, *, timeout):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(mod, "_post_json", fake_post)

    out = mod.run(base_url="http://local", timeout=1)

    assert out["ok"] is False
    assert out["formal_evidence"] is False
    assert out["checks"]["local_api_reachable"] is False
    assert any("Start the Xiaoyan local service" in item for item in out["next_actions"])


def test_tts_self_test_404_means_old_running_service(monkeypatch):
    import urllib.error

    def fake_post(url, payload, *, timeout):
        raise urllib.error.HTTPError(url, 404, "not found", hdrs=None, fp=None)

    monkeypatch.setattr(mod, "_post_json", fake_post)

    out = mod.run(base_url="http://local", timeout=1)

    assert out["ok"] is False
    assert out["status"] == 404
    assert out["checks"]["local_api_reachable"] is True
    assert any("Restart the Xiaoyan local service" in item for item in out["next_actions"])


def test_tts_self_test_cli_writes_report(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "argv", [
        "voice_tts_self_test.py",
        "--output", str(tmp_path / "voice-tts-self-test.json"),
    ])
    monkeypatch.setattr(mod, "run", lambda **kwargs: {
        "ok": True,
        "formal_evidence": False,
        "privacy": "status_reason_latency_only_no_text_no_audio_no_account_no_path",
    })

    assert mod.main() == 0
    saved = json.loads((tmp_path / "voice-tts-self-test.json").read_text(encoding="utf-8"))
    assert saved["ok"] is True
    assert saved["formal_evidence"] is False
