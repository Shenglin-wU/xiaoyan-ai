"""Mobile remote-control gateway: owner passcode, session tokens, login, and the
token-gated API that runs the one agent path."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.db import database
from app.mobile import auth
from app.product import store


def _clear_pairings():
    # Once any device pairing exists, a login needs a pairing code; a pairing left
    # by one test must not change what the next one is testing.
    from sqlmodel import select

    from app.db.models import DevicePairing

    database.init_db()
    with database.get_session() as s:
        for row in s.exec(select(DevicePairing)).all():
            s.delete(row)
        s.commit()


@pytest.fixture(autouse=True)
def _clean():
    database.set_setting(auth._PASSCODE_KEY, None)
    _clear_pairings()
    auth._reset_login_fails()
    yield
    database.set_setting(auth._PASSCODE_KEY, None)
    _clear_pairings()
    auth._reset_login_fails()


# ── passcode ───────────────────────────────────────────────────────────────
def test_passcode_set_and_verify():
    assert auth.passcode_is_set() is False
    assert auth.set_passcode("1234")["ok"] is True
    assert auth.passcode_is_set() is True
    assert auth.verify_passcode("1234") is True
    assert auth.verify_passcode("9999") is False


def test_passcode_too_short_rejected():
    assert auth.set_passcode("12")["reason"] == "passcode_too_short"


def test_passcode_change_requires_current():
    auth.set_passcode("1234")
    assert auth.set_passcode("5678", current="wrong")["reason"] == "current_passcode_wrong"
    assert auth.set_passcode("5678", current="1234")["ok"] is True
    assert auth.verify_passcode("5678") is True


# ── session tokens ─────────────────────────────────────────────────────────
def test_session_token_roundtrip():
    t = auth.make_session("owner")
    res = auth.verify_session(t)
    assert res["valid"] is True and res["device_id"] == "owner"


def test_session_token_tampered_rejected():
    import base64

    t = auth.make_session("owner")
    raw = base64.urlsafe_b64decode(t.encode()).decode()  # device:exp:sig
    device, exp, sig = raw.rsplit(":", 2)
    forged = base64.urlsafe_b64encode(f"hacker:{exp}:{sig}".encode()).decode()
    assert auth.verify_session(forged)["valid"] is False  # signature no longer matches
    assert auth.verify_session("garbage")["reason"] == "malformed_token"


def test_session_token_expired():
    t = auth.make_session("owner", ttl_s=10, now=1000.0)
    assert auth.verify_session(t, now=1005.0)["valid"] is True
    assert auth.verify_session(t, now=2000.0)["reason"] == "expired"


# ── login ──────────────────────────────────────────────────────────────────
def test_login_requires_passcode_set():
    assert auth.login(passcode="1234")["reason"] == "passcode_not_set"


def test_login_wrong_passcode():
    auth.set_passcode("1234")
    assert auth.login(passcode="0000")["reason"] == "wrong_passcode"


def test_login_ok_without_pairing():
    auth.set_passcode("1234")
    res = auth.login(passcode="1234")
    assert res["ok"] is True and auth.verify_session(res["token"])["valid"]


def test_login_with_pairing_code():
    auth.set_passcode("1234")
    pairing = store.create_pairing(device_name="手機")
    res = auth.login(passcode="1234", pairing_code=pairing["pairing_code"])
    assert res["ok"] is True
    assert res["device_id"].startswith("device-")


# ── API ────────────────────────────────────────────────────────────────────
def _client() -> TestClient:
    from app.main import create_app

    return TestClient(create_app())


def test_first_setup_rejected_from_lan_only_localhost():
    """安全:首次設定通行碼只能在本機(localhost)完成,區網遠端一律 403——
    否則區網上的裝置可搶先設定 owner 通行碼。"""
    import pytest
    from fastapi import HTTPException, Request

    from app.api import mobile

    remote_request = Request({"type": "http", "client": ("192.168.1.50", 40000)})
    assert mobile.mobile_status()["passcode_set"] is False
    with pytest.raises(HTTPException) as exc:
        mobile.passcode_setup(mobile.PasscodeSetupRequest(passcode="4321"), remote_request)
    assert exc.value.status_code == 403
    assert mobile.mobile_status()["passcode_set"] is False


def test_api_status_and_setup_and_login_flow():
    from fastapi import Request
    from fastapi.testclient import TestClient

    from app.api import mobile
    from app.main import create_app
    c = TestClient(create_app())
    assert c.get("/api/mobile/status").json()["passcode_set"] is False
    local_request = Request({"type": "http", "client": ("127.0.0.1", 12345)})
    assert mobile.passcode_setup(mobile.PasscodeSetupRequest(passcode="4321"), local_request)["ok"] is True
    assert c.get("/api/mobile/status").json()["passcode_set"] is True

    bad = c.post("/api/mobile/login", json={"passcode": "0000"}).json()
    assert bad["ok"] is False
    good = c.post("/api/mobile/login", json={"passcode": "4321"}).json()
    assert good["ok"] is True and good["member"]["computer_name"]
    token = good["token"]

    # member needs a valid token
    assert c.get("/api/mobile/member").status_code == 401
    ok = c.get("/api/mobile/member", headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200 and ok.json()["member"]["device_id"] == "owner"


def test_api_chat_requires_session():
    c = _client()
    assert c.post("/api/mobile/chat", json={"message": "hi"}).status_code == 401


def test_api_connection_info_shape():
    c = _client()
    info = c.get("/api/mobile/connection-info").json()
    assert info["ok"] is True and "lan_url" in info and info["port"] == 8800


def test_mobile_chat_records_remote_relay_quality(monkeypatch):
    from app.agent import progress
    from app.api import mobile
    from app.api import quality as api_quality

    recorded = []

    def fake_chat(message, conversation_id, **kwargs):
        assert kwargs == {"source": "remote", "client_mode": "remote_relay"}
        return {
            "status": progress.DONE,
            "friendly_message": "完成",
            "steps": [],
            "meta": {"quality_intent": "remote_task"},
        }

    monkeypatch.setattr("app.agent.router.handle_chat", fake_chat)
    monkeypatch.setattr(api_quality.quality_metrics, "record_turn",
                        lambda result, understanding: recorded.append((result, understanding)))

    res = mobile.mobile_chat(
        mobile.MobileChatRequest(message="幫我查天氣", conversation_id="m-quality"),
        device_id="owner",
    )

    assert res["ok"] is True
    assert res["result"]["metrics"]["total_elapsed_ms"] >= 0
    assert len(recorded) == 1
    assert recorded[0][1]["intent"] == "remote_task"
    assert recorded[0][1]["quality_source"] == "remote"
    assert recorded[0][1]["quality_client_mode"] == "remote_relay"
