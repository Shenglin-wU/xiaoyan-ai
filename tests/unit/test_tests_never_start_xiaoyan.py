"""The suite must never launch a real 小言.

With the owner's 小言 closed, an orb transport test reached the recovery path and
started a real supervisor, server and orb on the test data folder - the orb the owner
then used kept asking to sign in. conftest now stubs the start; this proves it holds
even when the brain is unreachable.
"""

from __future__ import annotations

import subprocess

import pytest

orb_app = pytest.importorskip("app.orb.app")


def test_an_unreachable_brain_does_not_launch_anything(monkeypatch):
    launched = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: launched.append(a) or None)
    monkeypatch.setattr(orb_app, "_backend_health_detail", lambda timeout=1.0: (False, "refused"))
    monkeypatch.setattr(orb_app, "_backend_health", lambda timeout=1.0: False)
    assert orb_app._ensure_backend_ready(max_wait_s=0.5) is False
    assert launched == [], "a test started a real 小言"
