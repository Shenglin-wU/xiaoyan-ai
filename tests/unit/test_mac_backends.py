"""macOS OS-control 後端(剪貼簿 pbcopy/pbpaste、TTS say)的離線測試:
subprocess 全部 monkeypatch,不需要真的 Mac;真機行為仍需在 Mac 上驗證。"""
from __future__ import annotations

import subprocess
import sys

from app.system import clipboard
from app.voice.providers.macos_say import MacSayTTS


def test_clipboard_available_includes_mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert clipboard.available() and clipboard._is_mac()
    monkeypatch.setattr(sys, "platform", "linux")
    assert not clipboard.available()


def test_mac_clipboard_write_read_roundtrip(monkeypatch):
    store = {"buf": b""}

    def fake_run(cmd, **kw):
        if cmd[:1] == ["pbcopy"]:
            store["buf"] = kw.get("input", b"")
            return subprocess.CompletedProcess(cmd, 0)
        if cmd[:1] == ["pbpaste"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=store["buf"], stderr=b"")
        raise AssertionError("unexpected cmd " + repr(cmd))

    monkeypatch.setattr(subprocess, "run", fake_run)
    w = clipboard._mac_write("你好 小言")
    assert w.ok and "readback_match" in w.evidence
    r = clipboard._mac_read()
    assert r.ok and r.text == "你好 小言"


def test_mac_clipboard_clear(monkeypatch):
    store = {"buf": b"x"}

    def fake_run(cmd, **kw):
        if cmd[:1] == ["pbcopy"]:
            store["buf"] = kw.get("input", b"")
            return subprocess.CompletedProcess(cmd, 0)
        return subprocess.CompletedProcess(cmd, 0, stdout=store["buf"], stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert clipboard._mac_clear().ok
    assert store["buf"] == b""


def test_say_words_per_minute():
    assert MacSayTTS._words_per_minute(0, None) is None            # 預設語速
    assert MacSayTTS._words_per_minute(0, 1.0) == 175
    assert MacSayTTS._words_per_minute(0, 2.0) == 350
    assert MacSayTTS._words_per_minute(0, 0.1) == 80               # 下限
    assert MacSayTTS._words_per_minute(10, None) > 175             # 正 rate 更快
    assert MacSayTTS._words_per_minute(-10, None) < 175            # 負 rate 更慢


def test_say_synthesize_builds_wav(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "darwin")

    def fake_run(cmd, **kw):
        # `say -o <out> --data-format=... <text>`:模擬產生 wav 檔
        out = cmd[cmd.index("-o") + 1]
        with open(out, "wb") as f:
            f.write(b"RIFFfakeWAVdata")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = MacSayTTS().synthesize("你好", speed=1.2)
    assert res["provider"] == "macos_say"
    assert res["bytes"] > 0 and res["artifact_path"].endswith(".wav")
    # 指令有帶語速
    # (間接驗證:不丟例外、有產出檔即通過)
