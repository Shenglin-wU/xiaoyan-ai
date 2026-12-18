"""Product console API: account, billing, remote access, updates, marketplace."""

from __future__ import annotations

from pydantic import BaseModel
from fastapi import APIRouter

from app.product import store

api = APIRouter(prefix="/api/product")


class OwnerRequest(BaseModel):
    email: str = ""
    display_name: str = "本機主人"
    status: str = "local"


class SubscriptionRequest(BaseModel):
    plan: str = "free"
    status: str = "inactive"
    billing_provider: str = ""


class PairingRequest(BaseModel):
    device_name: str = "手機瀏覽器"
    scopes: list[str] = ["chat", "interrupt", "artifacts", "routines"]


class PairingActivateRequest(BaseModel):
    code: str


class UpdateNoticeRequest(BaseModel):
    version: str
    title: str
    notes: str = ""
    download_url: str = ""
    channel: str = "stable"


class UpdateStatusRequest(BaseModel):
    status: str = "dismissed"


@api.get("/overview")
def overview() -> dict:
    return {"ok": True, "overview": store.overview()}


@api.get("/account")
def account() -> dict:
    return {"ok": True, "account": store.account_status()}


@api.post("/account/local-owner")
def upsert_owner(req: OwnerRequest) -> dict:
    return {"ok": True, "account": store.upsert_local_owner(
        email=req.email, display_name=req.display_name, status=req.status)}


@api.get("/subscription")
def subscription() -> dict:
    return {"ok": True, "subscription": store.subscription_status()}


@api.post("/subscription")
def set_subscription(req: SubscriptionRequest) -> dict:
    return {"ok": True, "subscription": store.set_subscription(
        plan=req.plan, status=req.status, billing_provider=req.billing_provider)}


@api.get("/remote")
def remote() -> dict:
    return {"ok": True, "remote": store.remote_status()}


@api.post("/remote/pairing")
def create_pairing(req: PairingRequest) -> dict:
    return {"ok": True, "pairing": store.create_pairing(
        device_name=req.device_name, scopes=req.scopes)}


@api.post("/remote/activate")
def activate_pairing(req: PairingActivateRequest) -> dict:
    return store.activate_pairing(req.code)


@api.get("/updates")
def updates() -> dict:
    return {"ok": True, "updates": store.update_status()}


@api.post("/updates/check")
def check_updates() -> dict:
    """Check for a newer version (cloud source not wired yet → honest 'up to date')."""
    return {"ok": True, "result": store.check_for_updates()}


@api.post("/updates/{notice_id}/status")
def set_update_notice_status(notice_id: int, req: UpdateStatusRequest) -> dict:
    try:
        return {"ok": True, "update": store.set_notice_status(notice_id, req.status)}
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}


@api.post("/updates/notice")
def create_update_notice(req: UpdateNoticeRequest) -> dict:
    return {"ok": True, "update": store.publish_update_notice(
        version=req.version,
        title=req.title,
        notes=req.notes,
        download_url=req.download_url,
        channel=req.channel,
    )}


@api.get("/marketplace")
def marketplace() -> dict:
    return {"ok": True, "listings": store.marketplace_list()}
