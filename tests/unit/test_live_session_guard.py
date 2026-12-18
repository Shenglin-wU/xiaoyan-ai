"""The live identity session's guard (owner, 2026-11-28): inactivity is not approval; no
outside network; a stopped run never continues by itself. Nothing here opens a window or
touches the desktop: each check refuses BEFORE a session would start."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts" / "uia_identity_heldout_run.py"


def _run(tmp_path, *args, approved=False):
    env = {k: v for k, v in os.environ.items() if not k.startswith("XIAOYAN_LIVE_SESSION")}
    env["XIAOYAN_HELDOUT_OUT"] = str(tmp_path)
    if approved:
        env["XIAOYAN_LIVE_SESSION_APPROVAL"] = "not-a-granted-token"
    return subprocess.run([sys.executable, str(RUNNER), *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


def test_without_the_owners_approval_nothing_starts(tmp_path):
    r = _run(tmp_path, "--run")
    assert "REFUSED: live_session_not_approved" in r.stdout
    assert not (tmp_path / "record.json").exists()


def test_a_token_nobody_granted_is_no_approval(tmp_path):
    r = _run(tmp_path, "--run", approved=True)
    assert "REFUSED: approval_not_for_this_session" in r.stdout and r.returncode == 4


def test_the_session_refuses_without_approval(monkeypatch):
    from tests.integration import live_session_guard as guard

    monkeypatch.delenv(guard.APPROVAL_ENV, raising=False)
    monkeypatch.setenv("XIAOYAN_FORCE_FERNET", "1")
    try:
        guard.Session("http://127.0.0.1:1", run_dir=Path("."), scope="read_only_uia", read_only=True)
    except guard.GuardViolation as exc:
        assert "not_approved" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a session started without approval")


def test_outside_network_is_refused_and_this_computer_is_not():
    code = (
        "import socket, threading, http.server\n"
        "from tests.integration import live_session_guard as g\n"
        "s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), http.server.BaseHTTPRequestHandler)\n"
        "threading.Thread(target=s.serve_forever, daemon=True).start()\n"
        "g.block_outside_network()\n"
        "c = socket.create_connection(('127.0.0.1', s.server_address[1]), timeout=2); c.close()\n"
        "for target in (('8.8.8.8', 443), ('generativelanguage.googleapis.com', 443)):\n"
        "    try:\n"
        "        socket.create_connection(target, timeout=2)\n"
        "        print('CONNECTED', target)\n"
        "    except g.GuardViolation as e:\n"
        "        print('REFUSED', e)\n"
        "s.shutdown()\n")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.stdout.count("REFUSED outside_network_refused") == 2 and "CONNECTED" not in r.stdout, r.stdout + r.stderr


def test_the_sealed_case_file_is_unchanged():
    import hashlib

    from scripts.uia_identity_heldout_run import CASES_FILE, SEALED_SHA

    body = CASES_FILE.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(body).hexdigest() == SEALED_SHA
