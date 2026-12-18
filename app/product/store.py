"""Local product console store.

This provides the offline contract for account, billing, update, remote-device,
and marketplace pages. Cloud identity, payment providers, and signed updates can
sync into these tables later without changing the local UI contract.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlmodel import select

from app import RELEASE_VERSION, __version__
from app.db import database
from app.db.models import (
    DevicePairing,
    ProductUser,
    SkillMarketListing,
    Subscription,
    SystemUpdateNotice,
)
from app.skills import catalog


def overview() -> dict[str, Any]:
    database.init_db()
    return {
        "account": account_status(),
        "subscription": subscription_status(),
        "remote": remote_status(),
        "updates": update_status(),
        "marketplace": marketplace_summary(),
        "version": __version__,
    }


def account_status() -> dict[str, Any]:
    database.init_db()
    with database.get_session() as session:
        users = session.exec(select(ProductUser).order_by(ProductUser.id)).all()
        owner = users[0] if users else None
        if owner is None:
            return {"signed_in": False, "role": "owner", "display_name": "本機主人", "email": ""}
        return {
            "signed_in": owner.status == "active",
            "role": owner.role,
            "display_name": owner.display_name,
            "email": owner.email,
            "status": owner.status,
        }


def upsert_local_owner(*, email: str = "", display_name: str = "本機主人",
                       status: str = "local") -> dict[str, Any]:
    database.init_db()
    with database.get_session() as session:
        row = None
        if email:
            row = session.exec(select(ProductUser).where(ProductUser.email == email)).first()
        if row is None:
            row = session.exec(select(ProductUser).order_by(ProductUser.id)).first()
        if row is None:
            row = ProductUser()
        row.email = email
        row.display_name = display_name or "本機主人"
        row.role = "owner"
        row.status = status
        row.updated_at = _now()
        session.add(row)
        session.commit()
        session.refresh(row)
        return _user(row)


def subscription_status() -> dict[str, Any]:
    database.init_db()
    with database.get_session() as session:
        sub = session.exec(select(Subscription).order_by(Subscription.id.desc())).first()
        if sub is None:
            return {
                "plan": "free",
                "status": "inactive",
                "can_use_agent": True,
                "billing_ready": False,
                "message": "目前使用本機免費模式；金流尚未接上。",
            }
        return {
            "plan": sub.plan,
            "status": sub.status,
            "can_use_agent": sub.status in {"trialing", "active"} or sub.plan == "free",
            "billing_ready": bool(sub.billing_provider),
            "renewal_at": sub.renewal_at.isoformat() if sub.renewal_at else None,
        }


def set_subscription(*, plan: str, status: str, billing_provider: str = "") -> dict[str, Any]:
    database.init_db()
    with database.get_session() as session:
        row = session.exec(select(Subscription).order_by(Subscription.id.desc())).first()
        if row is None:
            row = Subscription()
        row.plan = plan
        row.status = status
        row.billing_provider = billing_provider
        row.updated_at = _now()
        session.add(row)
        session.commit()
        session.refresh(row)
        return subscription_status()


def remote_status() -> dict[str, Any]:
    database.init_db()
    with database.get_session() as session:
        rows = session.exec(select(DevicePairing).order_by(DevicePairing.id.desc())).all()
        active = [r for r in rows if r.status == "active"]
        pending = [r for r in rows if r.status == "pending"]
        return {
            "enabled": True,
            "mode": "one_owner_to_one_pc",
            "active_devices": [_device(r, include_secret=False) for r in active],
            "pending_devices": [_device(r, include_secret=False) for r in pending],
            "login_url": "/mobile",
        }


def create_pairing(device_name: str = "手機瀏覽器",
                   scopes: list[str] | None = None) -> dict[str, Any]:
    database.init_db()
    code = f"{secrets.randbelow(1_000_000):06d}"
    scopes = scopes or ["chat", "interrupt", "artifacts", "routines"]
    now = _now()
    with database.get_session() as session:
        row = DevicePairing(
            device_name=device_name or "手機瀏覽器",
            device_type="mobile",
            pairing_code_hash=_hash(code),
            status="pending",
            allowed_scopes_json=json.dumps(scopes, ensure_ascii=False),
            created_at=now,
            expires_at=now + timedelta(minutes=10),
            updated_at=now,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return {**_device(row, include_secret=False), "pairing_code": code, "login_url": "/mobile"}


def activate_pairing(code: str) -> dict[str, Any]:
    database.init_db()
    code = (code or "").strip()
    if len(code) != 6 or not code.isdigit():
        return {"ok": False, "reason": "invalid_pairing_code"}
    now = _now()
    with database.get_session() as session:
        row = session.exec(
            select(DevicePairing).where(DevicePairing.pairing_code_hash == _hash(code))
        ).first()
        if row is None or row.status != "pending":
            return {"ok": False, "reason": "pairing_not_found"}
        if row.expires_at and _aware_utc(row.expires_at) < now:
            row.status = "revoked"
            row.updated_at = now
            session.add(row)
            session.commit()
            return {"ok": False, "reason": "pairing_expired"}
        row.status = "active"
        row.updated_at = now
        session.add(row)
        session.commit()
        session.refresh(row)
        return {"ok": True, "device": _device(row, include_secret=False)}


def update_status() -> dict[str, Any]:
    database.init_db()
    with database.get_session() as session:
        notices = session.exec(
            select(SystemUpdateNotice).where(SystemUpdateNotice.status == "available")
            .order_by(SystemUpdateNotice.id.desc())
        ).all()
        return {
            # The version the owner sees on the website, not the internal one. This
            # reported 0.6.0-slice4 while they were running 0.1.26 and 0.1.29 was
            # published - a number they could not compare with anything.
            "current_version": RELEASE_VERSION,
            "internal_version": __version__,
            "available": [_update(n) for n in notices],
            "requires_owner_confirmation": bool(notices),
        }


def publish_update_notice(*, version: str, title: str, notes: str,
                          download_url: str = "", channel: str = "stable") -> dict[str, Any]:
    database.init_db()
    now = _now()
    with database.get_session() as session:
        row = SystemUpdateNotice(
            version=version,
            title=title,
            notes=notes,
            channel=channel,
            status="available",
            download_url=download_url,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return _update(row)


def check_for_updates() -> dict[str, Any]:
    """Ask the SAME release feed the desktop orb asks.

    This used to report 「雲端更新來源尚未連接」 while the orb was already checking
    the published manifest and offering the update - so whether the owner heard
    about a new version depended on which window they happened to open. It was at
    least honest about being unwired, which is why nothing looked broken.
    """
    st = update_status()
    available = st.get("available") or []
    try:
        from app.orb import auth, updater

        info = auth.latest_version()
        plan = updater.update_plan(info, current_version=RELEASE_VERSION) if info else {}
    except Exception as exc:  # noqa: BLE001 - a feed outage is not an app failure
        return {**st, "update_source_connected": False, "up_to_date": not available,
                "message": f"現在連不上更新來源（{type(exc).__name__}），稍後再試。"}
    if not info:
        return {**st, "update_source_connected": False, "up_to_date": not available,
                "message": "現在查不到更新來源，稍後再試。"}
    latest = str(plan.get("version") or info.get("version") or "").strip()
    # A notice published locally still counts: it is an update the owner has been
    # told about and not yet dismissed, whatever the remote feed says.
    newer = bool(plan.get("can_install")) or bool(available)
    return {
        **st,
        "update_source_connected": True,
        "latest_version": latest,
        "up_to_date": not newer,
        "download_url": info.get("download_url", ""),
        "message": (f"有新版本 {latest} 可以更新（目前 {RELEASE_VERSION}）。"
                    if newer else f"已是最新版本（{RELEASE_VERSION}）。"),
    }


def set_notice_status(notice_id: int, status: str) -> dict[str, Any]:
    """Transition an update notice's state (available → accepted / dismissed / installed)."""
    if status not in ("available", "accepted", "dismissed", "installed"):
        raise ValueError("invalid status")
    database.init_db()
    with database.get_session() as session:
        row = session.get(SystemUpdateNotice, notice_id)
        if row is None:
            raise ValueError("notice not found")
        row.status = status
        row.updated_at = _now()
        session.add(row)
        session.commit()
        session.refresh(row)
        return _update(row)


def seed_marketplace_from_catalog() -> dict[str, Any]:
    database.init_db()
    with database.get_session() as session:
        existing = {r.skill_id for r in session.exec(select(SkillMarketListing)).all()}
        created = 0
        for item in catalog.list_catalog():
            if item["id"] in existing:
                continue
            row = SkillMarketListing(
                skill_id=item["id"],
                name=item["name"],
                description=item["description"],
                category=(item.get("permissions") or ["general"])[0],
                version="0.1.0",
                price_twd=0,
                status="listed",
                created_by="builtin",
            )
            session.add(row)
            created += 1
        session.commit()
    return {"ok": True, "created": created}


def marketplace_list() -> list[dict[str, Any]]:
    database.init_db()
    seed_marketplace_from_catalog()
    with database.get_session() as session:
        rows = session.exec(select(SkillMarketListing).order_by(SkillMarketListing.skill_id)).all()
        return [_listing(row) for row in rows]


def marketplace_summary() -> dict[str, Any]:
    listings = marketplace_list()
    return {
        "count": len(listings),
        "listed": sum(1 for x in listings if x["status"] == "listed"),
        "paid": sum(1 for x in listings if x["price_twd"] > 0),
    }


def _now() -> datetime:
    return datetime.now(timezone.utc)


from app.clock import aware_utc as _aware_utc  # noqa: E402


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _user(row: ProductUser) -> dict[str, Any]:
    return {
        "id": row.id,
        "email": row.email,
        "display_name": row.display_name,
        "role": row.role,
        "status": row.status,
    }


def _device(row: DevicePairing, *, include_secret: bool) -> dict[str, Any]:
    data = {
        "id": row.id,
        "device_name": row.device_name,
        "device_type": row.device_type,
        "status": row.status,
        "scopes": json.loads(row.allowed_scopes_json or "[]"),
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
    }
    if include_secret:
        data["pairing_code_hash"] = row.pairing_code_hash
    return data


def _update(row: SystemUpdateNotice) -> dict[str, Any]:
    return {
        "id": row.id,
        "version": row.version,
        "title": row.title,
        "notes": row.notes,
        "channel": row.channel,
        "status": row.status,
        "download_url": row.download_url,
    }


def _listing(row: SkillMarketListing) -> dict[str, Any]:
    return {
        "id": row.id,
        "skill_id": row.skill_id,
        "name": row.name,
        "description": row.description,
        "category": row.category,
        "source_url": row.source_url,
        "version": row.version,
        "price_twd": row.price_twd,
        "status": row.status,
        "created_by": row.created_by,
    }
