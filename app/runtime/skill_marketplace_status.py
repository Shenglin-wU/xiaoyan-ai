"""Privacy-safe status for user-taught skill marketplace sync.

The product requirement is: a user can teach Xiaoyan a skill, Xiaoyan uploads it
to the website marketplace, and another user can download/install it. This
module reports that pipeline without exposing tokens, emails, skill contents, or
local paths.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app import paths
from app.runtime import marketplace_evidence


REPORTS_DIR = paths.PROJECT_ROOT / "reports"


def _read_json(path: Path) -> dict[str, Any]:
    from app.runtime.release_status import read_json_dict

    return read_json_dict(path)


def _queue_status() -> dict[str, Any]:
    try:
        from app.agent import skill_share

        status = skill_share.queued_upload_status()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "queued": 0, "reasons": [f"{type(exc).__name__}"]}
    return {
        "ok": bool(status.get("ok")),
        "queued": int(status.get("queued") or 0),
        "reasons": [str(item)[:120] for item in list(status.get("reasons") or [])[:8]],
        "privacy": status.get("privacy") or "counts_and_reason_codes_only",
    }


def _live_summary(live: dict[str, Any]) -> dict[str, Any]:
    read_only = live.get("read_only") if isinstance(live.get("read_only"), dict) else {}
    published = live.get("publish_test_skill") if isinstance(live.get("publish_test_skill"), dict) else {}
    validation = marketplace_evidence.validate(live)
    return {
        "ok": live.get("ok") is True,
        "cross_user_verified": validation["passed"],
        "observed_cross_user_verified": live.get("cross_user_verified") is True,
        "evidence_validation": validation,
        "site": str(live.get("site") or ""),
        "read_only_api_ok": read_only.get("api_ok") is True,
        "read_only_download_install_verified": read_only.get("download_install_verified") is True,
        "public_skill_count": int(read_only.get("skill_count") or 0),
        "publish_test_ok": published.get("ok") is True,
        "publish_test_cross_user_verified": (
            published.get("cross_user_verified") is True and validation["passed"]
        ),
        "cleanup_ok": (live.get("cleanup_published_test_skill") or {}).get("ok") is True
        if isinstance(live.get("cleanup_published_test_skill"), dict) else False,
    }


def _preflight_summary(preflight: dict[str, Any]) -> dict[str, Any]:
    checks = preflight.get("checks") if isinstance(preflight.get("checks"), dict) else {}
    user_taught = (
        preflight.get("user_taught_auto_upload")
        if isinstance(preflight.get("user_taught_auto_upload"), dict)
        else {}
    )
    market = preflight.get("market") if isinstance(preflight.get("market"), dict) else {}
    return {
        "passed": preflight.get("passed") is True,
        "upload_contract_ok": checks.get("upload_ok") is True,
        "queue_retry_ok": checks.get("queue_retry_uploads") is True,
        "market_zip_install_ok": checks.get("market_zip_install_ok") is True,
        "user_taught_preview_mentions_marketplace": (
            checks.get("user_taught_preview_mentions_marketplace") is True
        ),
        "user_taught_confirm_installs": checks.get("user_taught_confirm_installs") is True,
        "user_taught_auto_upload_queued_when_logged_out": (
            checks.get("user_taught_auto_upload_queued_when_logged_out") is True
        ),
        "market_list_count": int(market.get("list_count") or 0),
        "queued_when_logged_out": int(user_taught.get("queued_when_logged_out") or 0),
    }


def summary(*, reports_dir: Path | None = None) -> dict[str, Any]:
    root = reports_dir or REPORTS_DIR
    live = _read_json(root / "skill-marketplace-live-smoke-current.json")
    preflight = _read_json(root / "skill-marketplace-preflight.json")
    queue = _queue_status()
    live_out = _live_summary(live)
    preflight_out = _preflight_summary(preflight)
    blockers: list[str] = []
    if queue["queued"] > 0:
        blockers.append("skill_upload_queue_pending")
    if not preflight_out["passed"]:
        blockers.append("offline_marketplace_contract_not_verified")
    if not live_out["cross_user_verified"]:
        blockers.append("live_cross_user_marketplace_not_verified")
    ready = not blockers
    next_actions: list[str] = []
    if queue["queued"] > 0:
        next_actions.append("Retry the skill upload queue from /api/skills/upload-queue/retry.")
    if not preflight_out["passed"]:
        next_actions.append("Run scripts/skill_marketplace_preflight.py and fix failed contract checks.")
    if not live_out["cross_user_verified"]:
        next_actions.append("Run a live marketplace smoke test that publishes, lists, downloads, and installs a test skill.")
    if ready:
        next_actions.append("Skill marketplace pipeline is verified; keep monitoring upload queue after user-taught skills.")
    return {
        "schema_version": 1,
        "ready": ready,
        "blockers": blockers,
        "queue": queue,
        "preflight": preflight_out,
        "live": live_out,
        "next_actions": next_actions,
        "privacy": "booleans_counts_and_reason_codes_only_no_tokens_no_emails_no_skill_content_no_paths",
    }
