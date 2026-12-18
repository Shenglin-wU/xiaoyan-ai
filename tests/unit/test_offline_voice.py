"""The offline neural voice (2026-10-22, item 9 of the GitHub list): installed only after
a yes, checked and unpacked safely, and used between the network voice and the Windows
voice. No real download here (a fake archive)."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from app.agent import safety
from app.voice.tts import sherpa_melo


@pytest.fixture(autouse=True)
def _own_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(sherpa_melo, "model_dir", lambda: tmp_path / "sherpa_melo" / sherpa_melo.MODEL_NAME)
    monkeypatch.setattr(sherpa_melo, "_status_path", lambda: tmp_path / "sherpa_melo" / "status.json")


def _archive(members: dict[str, bytes], pad_mb: int = 0) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        if pad_mb:
            import os

            blob = os.urandom(pad_mb * 1_000_000)          # random: bz2 cannot shrink it
            info = tarfile.TarInfo(f"{sherpa_melo.MODEL_NAME}/pad.bin")
            info.size = len(blob)
            tar.addfile(info, io.BytesIO(blob))
    return buf.getvalue()


def test_a_checked_model_is_unpacked_into_its_folder(monkeypatch):
    monkeypatch.setattr(sherpa_melo, "MODEL_MB", 1)
    files = {f"{sherpa_melo.MODEL_NAME}/{n}": b"x" for n in ("model.onnx", "lexicon.txt", "tokens.txt")}
    data = _archive(files, pad_mb=1)
    r = sherpa_melo.install(fetch=lambda url, to, progress: Path(to).write_bytes(data))
    assert r["ok"] and sherpa_melo.installed() and sherpa_melo.status()["state"] == "installed"


def test_a_short_download_or_an_unsafe_archive_installs_nothing(monkeypatch):
    monkeypatch.setattr(sherpa_melo, "MODEL_MB", 1)
    tiny = _archive({f"{sherpa_melo.MODEL_NAME}/model.onnx": b"x"})
    assert not sherpa_melo.install(fetch=lambda u, to, p: Path(to).write_bytes(tiny))["ok"]
    assert sherpa_melo.status()["state"] == "failed" and not sherpa_melo.installed()
    evil = _archive({"../../escape.txt": b"x"}, pad_mb=1)
    assert not sherpa_melo.install(fetch=lambda u, to, p: Path(to).write_bytes(evil))["ok"]
    assert not (sherpa_melo.model_dir().parent.parent / "escape.txt").exists()


def test_installing_asks_first_and_names_size_and_source():
    v = safety.evaluate("offline_voice_install", {})
    assert v["requires_confirmation"] and "167 MB" in v["summary"] and "k2-fsa/sherpa-onnx" in v["summary"]
    assert not safety.evaluate("offline_voice_status", {})["requires_confirmation"]


def test_the_orb_tries_the_offline_voice_before_the_windows_voice(monkeypatch):
    from app.orb import voice_out

    order = []
    monkeypatch.setattr(voice_out, "_edge", lambda text, g: order.append("edge") or False)
    monkeypatch.setattr(voice_out, "_edge_resting", lambda now=None: True)
    monkeypatch.setattr(voice_out, "_offline_neural", lambda text, g: order.append("offline") or True)
    monkeypatch.setattr(voice_out, "_sapi", lambda text, g: order.append("sapi"))
    assert voice_out._speak_one_chunk("你好", voice_out._gen["n"])
    assert order == ["edge", "offline"]
    monkeypatch.setattr(voice_out, "_offline_neural", lambda text, g: order.append("offline") or False)
    order.clear()
    voice_out._speak_one_chunk("你好", voice_out._gen["n"])
    assert order == ["edge", "offline", "sapi"]


def test_not_installed_says_nothing_and_never_pretends():
    assert not sherpa_melo.available() and sherpa_melo.synthesize("你好") is None
