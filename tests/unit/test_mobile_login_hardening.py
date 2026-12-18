"""Phone login: the pairing code is required once pairing is in use, a wrong-guessing
device locks only itself out (and longer each time), and changing the passcode ends
every phone session signed under the old one."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app.db import database
from app.db.models import DevicePairing
from app.mobile import auth
from app.product import store


def _clear_pairings():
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


def test_first_login_without_any_pairing_still_works():
    auth.set_passcode("1234")
    assert auth.login(passcode="1234", client="192.168.1.20")["ok"] is True


def test_once_a_pairing_exists_the_passcode_alone_is_not_enough():
    auth.set_passcode("1234")
    pairing = store.create_pairing(device_name="手機")
    res = auth.login(passcode="1234", client="192.168.1.20")
    assert res["ok"] is False and res["reason"] == "pairing_required"
    ok = auth.login(passcode="1234", pairing_code=pairing["pairing_code"],
                    client="192.168.1.20")
    assert ok["ok"] is True and ok["device_id"].startswith("device-")
    # the code is single use, and a paired device now exists: passcode alone still refused
    assert auth.login(passcode="1234", client="192.168.1.20")["reason"] == "pairing_required"


def test_the_pairing_requirement_does_not_reveal_the_passcode():
    auth.set_passcode("1234")
    store.create_pairing(device_name="手機")
    wrong = auth.login(passcode="0000", client="10.0.0.9")
    right = auth.login(passcode="1234", client="10.0.0.9")
    assert wrong["reason"] == right["reason"] == "pairing_required"


def test_a_guessing_device_locks_only_itself_out():
    auth.set_passcode("1234")
    for _ in range(auth._MAX_FAILS):
        assert auth.login(passcode="0000", client="10.0.0.9")["reason"] == "wrong_passcode"
    assert auth.login(passcode="1234", client="10.0.0.9")["reason"] == "too_many_attempts"
    owner = auth.login(passcode="1234", client="192.168.1.20")
    assert owner["ok"] is True, "the owner's phone is not locked out by someone else's guesses"


def test_each_lockout_of_the_same_device_is_longer():
    client = "10.0.0.9"
    t = 1000.0
    for _ in range(auth._MAX_FAILS):
        auth._record_login_fail(t, client)
    first = auth._LOGIN_STATE[client]["locked_until"] - t
    t2 = t + first + 1
    for _ in range(auth._MAX_FAILS):
        auth._record_login_fail(t2, client)
    second = auth._LOGIN_STATE[client]["locked_until"] - t2
    assert first == auth._LOCKOUT_S and second == 2 * first
    assert auth._login_locked(t2 + 1, client) is True
    assert auth._login_locked(t2 + 1, "192.168.1.20") is False


def test_changing_the_passcode_ends_old_sessions():
    auth.set_passcode("1234")
    token = auth.login(passcode="1234", client="192.168.1.20")["token"]
    assert auth.verify_session(token)["valid"] is True
    assert auth.set_passcode("5678", current="1234")["ok"] is True
    assert auth.verify_session(token)["valid"] is False
    fresh = auth.login(passcode="5678", client="192.168.1.20")["token"]
    assert auth.verify_session(fresh)["valid"] is True


def test_the_api_throttles_by_remote_address():
    from app.main import create_app

    auth.set_passcode("4321")
    c = TestClient(create_app())
    for _ in range(auth._MAX_FAILS):
        c.post("/api/mobile/login", json={"passcode": "0000"})
    assert c.post("/api/mobile/login",
                  json={"passcode": "4321"}).json()["reason"] == "too_many_attempts"
    # A different device on the LAN is not affected.
    assert auth.login(passcode="4321", client="192.168.1.77")["ok"] is True
