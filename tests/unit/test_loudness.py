"""Films are set to the loudness the platforms play at (-14 LUFS), measured per BS.1770.

The measurement is checked against EBU Tech 3341's own calibration cases.
"""

from __future__ import annotations

import numpy as np
import pytest

from app.media import loudness as L

RATE = 48_000


def _sine(db: float, seconds: float, hz: float = 1000.0):
    t = np.arange(int(RATE * seconds)) / RATE
    return np.vstack([10 ** (db / 20) * np.sin(2 * np.pi * hz * t)] * 2).astype("float32")


@pytest.mark.parametrize("db", [-23.0, -33.0])
def test_ebu_3341_stereo_sine_reads_its_level(db):
    s = _sine(db, 20)
    assert abs(L.integrated_lufs(s, s.shape[1], RATE) - db) <= 0.1


def test_the_relative_gate_leaves_out_the_quiet_parts():
    s = np.concatenate([_sine(-36, 10), _sine(-23, 60), _sine(-36, 10)], axis=1)
    assert abs(L.integrated_lufs(s, s.shape[1], RATE) - (-23.0)) <= 0.1


def test_k_weighting_discounts_rumble():
    s = _sine(-23, 10, hz=30)
    assert L.integrated_lufs(s, s.shape[1], RATE) < -28


def test_a_quiet_film_is_brought_up_and_never_clipped():
    rng = np.random.default_rng(1)
    s = (rng.standard_normal((2, RATE * 30)) * 0.03).astype("float32")
    s[:, RATE * 10:RATE * 10 + 200] = 0.5                       # a sudden loud knock
    r = L.normalise(s, s.shape[1], RATE)
    assert r["changed"] and abs(r["after"] - L.TARGET_LUFS) <= 0.6
    assert float(np.abs(s).max()) <= L.CEILING + 1e-6


def test_silence_and_a_film_already_at_level_are_left_alone():
    quiet = np.zeros((2, RATE * 5), dtype="float32")
    assert L.normalise(quiet, quiet.shape[1], RATE)["changed"] is False
    s = _sine(-14.0, 10)
    assert L.normalise(s, s.shape[1], RATE)["changed"] is False


def test_a_near_silent_film_is_not_blown_up():
    s = _sine(-60, 10)
    r = L.normalise(s, s.shape[1], RATE)
    assert r["gain_db"] == L.MAX_BOOST_DB
