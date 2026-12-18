"""Mobile remote-control gateway API (Stage 1, local network).

A phone logs in (pairing code + owner passcode), gets a session token, and then
operates THIS computer: chat goes through the one ``router.handle_chat`` path and
stop goes through the same interrupt channel as the desktop UI — there is no
second agent loop. Member/login pages are served at /mobile.
"""

from __future__ import annotations

import platform
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel

from app.api import quality as api_quality
from app.logging_setup import get_logger
from app.mobile import auth

logger = get_logger("app.api.mobile")
api = APIRouter(prefix="/api/mobile")


# ── request models ─────────────────────────────────────────────────────────
class PasscodeSetupRequest(BaseModel):
    passcode: str
    current: str = ""


class LoginRequest(BaseModel):
    passcode: str
    pairing_code: str = ""


class MobileChatRequest(BaseModel):
    message: str
    conversation_id: str = "mobile"


class MobileInterruptRequest(BaseModel):
    transcript: str = "停"
    conversation_id: str = "mobile"


# ── session dependency ─────────────────────────────────────────────────────
def _require_session(authorization: str = Header(default="")) -> str:
    token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else authorization.strip()
    res = auth.verify_session(token)
    if not res.get("valid"):
        raise HTTPException(status_code=401, detail=res.get("reason", "unauthorized"))
    return res["device_id"]


def _member_view(device_id: str) -> dict:
    from app.agent import capabilities
    from app.product import store

    return {
        "computer_name": platform.node() or "這台電腦",
        "device_id": device_id,
        "account": store.account_status(),
        "capability_summary": capabilities.summary_sentence(),
        "stage": "local_pairing",  # stage 2: cloud account
    }


# ── login surface ──────────────────────────────────────────────────────────
@api.get("/status")
def mobile_status() -> dict:
    """What the login page needs: whether a passcode exists + this PC's name."""
    return {"ok": True, "passcode_set": auth.passcode_is_set(),
            "computer_name": platform.node() or "這台電腦",
            "stage": "local_pairing"}


def _is_localhost(request: Request) -> bool:
    host = (request.client.host if request and request.client else "") or ""
    return host in ("127.0.0.1", "::1", "localhost")


@api.post("/passcode/setup")
def passcode_setup(req: PasscodeSetupRequest, request: Request) -> dict:
    """Set/change the owner passcode.

    Security: the FIRST-time setup must come from THIS PC (localhost) — otherwise a
    device on the LAN could claim ownership by setting the passcode before the owner.
    Once a passcode exists, changing it requires the current one (enforced in set_passcode)."""
    if not auth.passcode_is_set() and not _is_localhost(request):
        raise HTTPException(status_code=403,
                            detail="首次設定通行碼只能在這台電腦上完成（不接受區網遠端設定）。")
    return auth.set_passcode(req.passcode, current=req.current)


@api.get("/connection-info")
def connection_info() -> dict:
    """The LAN URL the owner opens on the phone (the PC's local-network IP).

    Detected by opening a throwaway UDP socket to a public IP (no traffic sent) to
    learn which local interface routes out — never the 127.0.0.1 loopback the PC's
    own browser would otherwise show."""
    import socket

    ip = ""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        finally:
            s.close()
    except Exception:  # noqa: BLE001
        ip = ""
    port = 8800
    lan_url = f"http://{ip}:{port}/mobile" if ip else ""
    return {"ok": True, "lan_ip": ip, "port": port, "lan_url": lan_url,
            "passcode_set": auth.passcode_is_set()}


@api.post("/login")
def mobile_login(req: LoginRequest, request: Request) -> dict:
    client = (request.client.host if request and request.client else "") or ""
    res = auth.login(passcode=req.passcode, pairing_code=req.pairing_code, client=client)
    if not res.get("ok"):
        return res
    logger.info("mobile login ok device=%s", res["device_id"])
    return {**res, "member": _member_view(res["device_id"])}


# ── authenticated surface ──────────────────────────────────────────────────
@api.get("/member")
def mobile_member(device_id: str = Depends(_require_session)) -> dict:
    return {"ok": True, "member": _member_view(device_id)}


@api.post("/chat")
def mobile_chat(req: MobileChatRequest, device_id: str = Depends(_require_session)) -> dict:
    from app.agent import router

    if not (req.message or "").strip():
        return {"ok": False, "reason": "empty_message"}
    # 手機=遠端來源:handle_chat 會擋掉遠端核准高風險動作(必須本人到電腦前確認)。
    started = time.perf_counter()
    result = router.handle_chat(
        req.message, req.conversation_id, source="remote", client_mode="remote_relay")
    api_quality.ensure_total_elapsed(result, started)
    api_quality.record_result(result, source="remote", client_mode="remote_relay")
    logger.info("mobile chat device=%s conv=%s", device_id, req.conversation_id)
    return {"ok": True, "result": result}


@api.post("/interrupt")
def mobile_interrupt(req: MobileInterruptRequest,
                     device_id: str = Depends(_require_session)) -> dict:
    from app.agent import interrupt_controller

    intr = interrupt_controller.handle(req.conversation_id, req.transcript,
                                       modality="mobile", confidence=1.0, allow_new_task=True)
    return {"ok": True, **intr}
