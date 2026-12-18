"""Background standby voice runtime manager (Stage 3) — offline, no mic/subprocess.

The KWS probe and the service are faked, so these lock the manager's contract: enable
persists + starts, an untokenisable name fails HONESTLY (started=False + error, nothing
running), disable stops + persists off, and startup is a no-op while disabled.
"""

from __future__ import annotations

import pytest

from app.db import database
from app.voice import standby_runtime as sr


class _FakeSvc:
    def __init__(self, name, **kw):
        self.name = name
        self.state = "待命中"
        self._run = False

    def start(self):
        self._run = True
        return True

    def stop(self):
        self._run = False

    @property
    def running(self):
        return self._run


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    database.init_db()
    sr._service = None
    database.set_setting("voice_standby_enabled", False)
    monkeypatch.setattr(sr.kws_bridge, "live_available", lambda: True)
    monkeypatch.setattr(sr, "StandbyVoiceService", _FakeSvc)
    yield
    sr._service = None


def test_wake_word_default_and_custom():
    database.set_setting("assistant_nickname", "小安")
    assert sr.wake_word() == "小安"
    database.set_setting("assistant_nickname", "")
    assert sr.wake_word() == "小言"            # no valid name → product default, never invented


def test_enable_probes_then_starts(monkeypatch):
    monkeypatch.setattr(sr.kws_bridge, "probe_wake_word", lambda n: {"ok": True, "tokens": "x"})
    res = sr.enable()
    assert res["started"] is True and res["enabled"] is True and res["running"] is True
    assert sr.is_enabled() is True


def test_enable_is_honest_when_name_untokenisable(monkeypatch):
    monkeypatch.setattr(sr.kws_bridge, "probe_wake_word",
                        lambda n: {"ok": False, "error": "tokenize_failed:01"})
    res = sr.enable()
    assert res["started"] is False and res["error"] == "tokenize_failed:01"
    # enabled must NOT persist on a failed probe → no boot retry / no silent auto-start later
    assert res["enabled"] is False and sr.is_enabled() is False
    assert res["running"] is False and sr._service is None   # nothing is listening


def test_disable_stops_and_persists_off(monkeypatch):
    monkeypatch.setattr(sr.kws_bridge, "probe_wake_word", lambda n: {"ok": True})
    sr.enable()
    res = sr.disable()
    assert res["enabled"] is False and res["running"] is False
    assert sr._service is None and sr.is_enabled() is False


def test_start_if_enabled_is_noop_while_disabled(monkeypatch):
    probed = {"n": 0}

    def _probe(n):
        probed["n"] += 1
        return {"ok": True}

    monkeypatch.setattr(sr.kws_bridge, "probe_wake_word", _probe)
    res = sr.start_if_enabled()                # disabled by the fixture
    assert res["running"] is False and probed["n"] == 0   # never probes/starts when off


def test_start_if_enabled_starts_when_enabled(monkeypatch):
    monkeypatch.setattr(sr.kws_bridge, "probe_wake_word", lambda n: {"ok": True})
    monkeypatch.setenv("XIAOYAN_HEADLESS_STANDBY_VOICE", "1")
    database.set_setting("voice_standby_enabled", True)
    res = sr.start_if_enabled()
    assert res["running"] is True


def test_old_persisted_standby_setting_cannot_compete_with_desktop_orb(monkeypatch):
    monkeypatch.delenv("XIAOYAN_HEADLESS_STANDBY_VOICE", raising=False)
    database.set_setting("voice_standby_enabled", True)
    res = sr.start_if_enabled()
    assert res["running"] is False
    assert res["suppressed"] is True
    assert res["reason"] == "desktop_orb_owns_microphone"
