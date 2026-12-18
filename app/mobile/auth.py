"""Mobile remote auth — owner passcode + signed session tokens (Stage 1, local).

The phone operates this PC over the LAN. Stage-1 login = a 6-digit pairing code
(the PC authorises the device, reusing ``app.product.store``) AND an owner
passcode, so a leaked code alone is not enough. A successful login mints a short-
lived HMAC-signed session token the phone presents on every subsequent call; the
agent path itself (``router.handle_chat`` / interrupt channel) is unchanged.

Stage 2 (email/password/Google account + cloud relay) can layer on top of the
same token contract without touching the agent core.

Stdlib only; the signing secret is install-local (same approach as artifact
tokens) and tokens expire, so this is scoped to the local network gateway.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from typing import Optional

from app.db import database

_PASSCODE_KEY = "mobile_owner_passcode"
_PBKDF2_ROUNDS = 120_000
SESSION_TTL_S = 12 * 3600  # 12 hours


# ── signing secret (install-local, high-entropy — NOT derived from a path) ──
def _secret() -> bytes:
    from app.security import keystore

    # domain-separate the mobile-session use from the artifact use of the same install secret
    base = keystore.get_or_create_app_secret()
    # Bind every session to the CURRENT passcode record. set_passcode makes a new
    # salt each time, so changing the passcode invalidates every phone session
    # signed under the old one (they used to stay valid for up to 12 hours).
    rec = database.get_setting(_PASSCODE_KEY, None) or {}
    epoch = str(rec.get("salt") or "") if isinstance(rec, dict) else ""
    return hashlib.sha256(("mobile-session:" + base + ":" + epoch).encode("utf-8")).digest()


# ── owner passcode ─────────────────────────────────────────────────────────
def passcode_is_set() -> bool:
    rec = database.get_setting(_PASSCODE_KEY, None)
    return bool(rec and rec.get("hash") and rec.get("salt"))


def _hash_passcode(passcode: str, salt: str) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", passcode.encode("utf-8"),
                             bytes.fromhex(salt), _PBKDF2_ROUNDS)
    return dk.hex()


def set_passcode(passcode: str, *, current: str = "") -> dict:
    """Set or change the owner passcode. Changing requires the current one.

    Called from the trusted PC side. Minimum 4 chars (a short PIN is fine on a
    LAN gateway that also needs the pairing code)."""
    passcode = (passcode or "").strip()
    if len(passcode) < 4:
        return {"ok": False, "reason": "passcode_too_short"}
    if passcode_is_set() and not verify_passcode(current):
        return {"ok": False, "reason": "current_passcode_wrong"}
    salt = secrets.token_hex(16)
    database.set_setting(_PASSCODE_KEY, {"salt": salt, "hash": _hash_passcode(passcode, salt)})
    return {"ok": True}


def verify_passcode(passcode: str) -> bool:
    rec = database.get_setting(_PASSCODE_KEY, None)
    if not rec or not rec.get("hash") or not rec.get("salt"):
        return False
    candidate = _hash_passcode((passcode or "").strip(), rec["salt"])
    return hmac.compare_digest(candidate, rec["hash"])


# ── session tokens ─────────────────────────────────────────────────────────
def make_session(device_id: str, *, ttl_s: int = SESSION_TTL_S,
                 now: Optional[float] = None) -> str:
    exp = int((now if now is not None else time.time()) + ttl_s)
    payload = f"{device_id}:{exp}"
    sig = hmac.new(_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return base64.urlsafe_b64encode(f"{payload}:{sig}".encode("utf-8")).decode("ascii")


def verify_session(token: str, *, now: Optional[float] = None) -> dict:
    """Return {valid, device_id, reason}."""
    try:
        raw = base64.urlsafe_b64decode((token or "").encode("ascii")).decode("utf-8")
        device_id, exp_s, sig = raw.rsplit(":", 2)
    except Exception:  # noqa: BLE001
        return {"valid": False, "reason": "malformed_token"}
    expected = hmac.new(_secret(), f"{device_id}:{exp_s}".encode("utf-8"),
                        hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, expected):
        return {"valid": False, "reason": "bad_signature"}
    if (now if now is not None else time.time()) >= int(exp_s):
        return {"valid": False, "reason": "expired"}
    return {"valid": True, "device_id": device_id, "reason": "ok"}


# ── login ──────────────────────────────────────────────────────────────────
# 登入節流:通行碼可能只有 4 碼,無節流時區網可暴力枚舉。
# Throttling is PER CLIENT (remote address). One global counter let any device on
# the LAN lock the owner out with five wrong guesses. Each consecutive lockout of
# the same client doubles (5 min, 10, 20 … capped at 1 hour); a success clears it.
_LOGIN_LOCK = threading.Lock()
_LOGIN_STATE: dict[str, dict] = {}
_MAX_FAILS = 5
_FAIL_WINDOW_S = 300.0
_LOCKOUT_S = 300.0
_MAX_LOCKOUT_S = 3600.0
_MAX_TRACKED_CLIENTS = 1024


def _client_key(client: str) -> str:
    return (client or "").strip() or "unknown"


def _login_locked(now: float, client: str = "") -> bool:
    with _LOGIN_LOCK:
        st = _LOGIN_STATE.get(_client_key(client))
        return bool(st) and now < st.get("locked_until", 0.0)


def _prune(now: float) -> None:
    if len(_LOGIN_STATE) < _MAX_TRACKED_CLIENTS:
        return
    for key in [k for k, v in _LOGIN_STATE.items()
                if v.get("locked_until", 0.0) <= now
                and not any(now - t < _FAIL_WINDOW_S for t in v.get("fails", []))]:
        _LOGIN_STATE.pop(key, None)
    while len(_LOGIN_STATE) >= _MAX_TRACKED_CLIENTS:
        _LOGIN_STATE.pop(next(iter(_LOGIN_STATE)))


def _record_login_fail(now: float, client: str = "") -> None:
    key = _client_key(client)
    with _LOGIN_LOCK:
        if key not in _LOGIN_STATE:
            _prune(now)
        st = _LOGIN_STATE.setdefault(key, {"fails": [], "locked_until": 0.0, "lockouts": 0})
        fails = [t for t in st["fails"] if now - t < _FAIL_WINDOW_S]
        fails.append(now)
        st["fails"] = fails
        if len(fails) >= _MAX_FAILS:
            st["lockouts"] = int(st.get("lockouts", 0)) + 1
            st["locked_until"] = now + min(_MAX_LOCKOUT_S,
                                           _LOCKOUT_S * (2 ** (st["lockouts"] - 1)))
            st["fails"] = []


def _reset_login_fails(client: Optional[str] = None) -> None:
    """Clear one client's failures, or every client's when called without one."""
    with _LOGIN_LOCK:
        if client is None:
            _LOGIN_STATE.clear()
        else:
            _LOGIN_STATE.pop(_client_key(client), None)


def pairing_required() -> bool:
    """Whether a login must carry a pairing code.

    Once the owner has started pairing devices (any pending or active pairing on
    this PC), the passcode alone is not enough: the documented Stage-1 login is
    pairing code AND passcode. Before any pairing exists the passcode-only login
    still works, so first-time setup is unchanged."""
    from app.product import store

    try:
        st = store.remote_status()
    except Exception:  # noqa: BLE001 — cannot tell: be strict, ask for the code
        return True
    return bool(st.get("active_devices") or st.get("pending_devices"))


def login(*, passcode: str, pairing_code: str = "", client: str = "") -> dict:
    """Stage-1 login: verify owner passcode (+ activate the pairing code, required
    once any device pairing exists) and mint a session token. Honest, specific
    reasons on failure. ``client`` is the caller's address, used for throttling.
    節流:同一來源連續失敗達上限即鎖定(逐次加長),防止 4 碼 PIN 被區網暴力枚舉。"""
    from app.product import store

    if not passcode_is_set():
        return {"ok": False, "reason": "passcode_not_set"}
    now = time.time()
    if _login_locked(now, client):
        return {"ok": False, "reason": "too_many_attempts"}
    pairing_code = (pairing_code or "").strip()
    if not pairing_code and pairing_required():
        # Checked before the passcode so this reply says nothing about whether
        # the passcode was right.
        return {"ok": False, "reason": "pairing_required",
                "message": "請輸入電腦上產生的 6 位數配對碼。"}
    if not verify_passcode(passcode):
        _record_login_fail(now, client)
        return {"ok": False, "reason": "wrong_passcode"}

    device_id = "owner"
    if pairing_code:
        act = store.activate_pairing(pairing_code)
        if not act.get("ok"):
            _record_login_fail(now, client)
            return {"ok": False, "reason": act.get("reason", "pairing_failed")}
        device_id = f"device-{act['device']['id']}"
    _reset_login_fails(client)

    token = make_session(device_id)
    return {"ok": True, "token": token, "device_id": device_id,
            "expires_in_s": SESSION_TTL_S}
