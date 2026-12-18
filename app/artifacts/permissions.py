"""Artifact access control + short-lived download tokens (開發指令 Phase 2, §七.6-7,
§十二, §十四.12).

Tokens are HMAC-signed (stdlib only) and carry the artifact id + an expiry, so a
download/preview link is valid only briefly and cannot be forged. Sensitive
artifacts never get a public link — only a freshly minted, expiring token. A
device allow-list (empty = any paired device) gates which device may fetch.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from typing import Optional

from app.artifacts.model import Artifact
from app.security import keystore

DEFAULT_TTL_S = 600  # 10 minutes


def _secret() -> bytes:
    """A high-entropy, install-local secret for signing artifact download tokens.
    Uses the keystore's app secret (NOT a guessable path) so a known install path can
    never forge an artifact token."""
    from app.runtime import lineage

    base = keystore.get_or_create_app_secret()
    return hashlib.sha256(b"artifact-token:" + lineage.namespace() + b":"
                          + base.encode("utf-8")).digest()


def make_token(artifact_id: str, *, ttl_s: int = DEFAULT_TTL_S, now: Optional[float] = None) -> str:
    exp = int((now if now is not None else time.time()) + ttl_s)
    payload = f"{artifact_id}:{exp}"
    sig = hmac.new(_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    raw = f"{payload}:{sig}"
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def verify_token(artifact_id: str, token: str, *, now: Optional[float] = None) -> dict:
    """Return {valid, reason}."""
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8")
        aid, exp_s, sig = raw.rsplit(":", 2)
    except Exception:  # noqa: BLE001
        return {"valid": False, "reason": "malformed_token"}
    if aid != artifact_id:
        return {"valid": False, "reason": "artifact_mismatch"}
    expected = hmac.new(_secret(), f"{aid}:{exp_s}".encode("utf-8"),
                        hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, expected):
        return {"valid": False, "reason": "bad_signature"}
    if (now if now is not None else time.time()) >= int(exp_s):
        return {"valid": False, "reason": "expired"}
    return {"valid": True, "reason": "ok"}


def device_allowed(artifact: Artifact, device_id: Optional[str]) -> bool:
    """A device may access the artifact if the allow-list is empty (any paired
    device) or explicitly contains it."""
    if not artifact.allowed_devices:
        return True
    return bool(device_id) and device_id in artifact.allowed_devices


def can_emit_public_url(artifact: Artifact) -> bool:
    """Sensitive artifacts never get a public (token-less) URL (§七.6)."""
    return not artifact.sensitive
