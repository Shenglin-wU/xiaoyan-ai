"""pop / ding / tick / impact play CC0 recordings (Kenney); whoosh / swish / riser stay
synthesised; a recording that cannot be read falls back to the formula."""

from __future__ import annotations

import numpy as np

from app.media import sound_fx as fx


def test_recorded_kinds_play_a_recording_each_a_little_different():
    for kind in ("pop", "ding", "tick", "impact"):
        assert fx._recordings(kind), kind
        a, b = fx.make(kind, seed=1), fx.make(kind, seed=2)
        assert a.shape[0] == 2 and a.dtype == np.float32 and 0.5 < float(np.abs(a).max()) <= 0.81
        assert a.shape != b.shape or not np.allclose(a, b)


def test_transitions_stay_synthesised():
    for kind in ("whoosh", "swish", "riser"):
        assert not fx._recordings(kind)
        assert fx.make(kind, seed=3).shape[1] == int(fx.seconds_of(kind) * fx.RATE)


def test_an_unreadable_recording_falls_back(monkeypatch, tmp_path):
    broken = tmp_path / "pop_broken.ogg"
    broken.write_bytes(b"not audio")
    monkeypatch.setattr(fx, "_recordings", lambda kind: [broken])
    fx._DECODED.pop(str(broken), None)
    out = fx.make("pop", seed=5)
    assert out.shape[1] == int(0.09 * fx.RATE)                  # the synthesised pop


def test_the_licence_and_credits_ship_with_them():
    from pathlib import Path

    folder = Path(fx.__file__).resolve().parent / "sfx"
    assert "CC0" in (folder / "Kenney-License.txt").read_text(encoding="utf-8")
    assert "Kenney" in (folder / "README.md").read_text(encoding="utf-8")
