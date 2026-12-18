"""Artifact service facade (開發指令 Phase 2, §七).

The one entry the loop / tools / API use. Builds the public view (metadata +
short-lived token download/preview URLs, never a local path) and enforces the
download gate (valid token + device permission + not expired).
"""

from __future__ import annotations

from typing import Any, Optional

from app.artifacts import model, permissions, store
from app.artifacts.model import Artifact

# Re-export the creators so callers use one module.
create_from_bytes = store.create_from_bytes
create_from_path = store.create_from_path
create_text = store.create_text
create_url = store.create_url
register_existing = store.register_existing
get = store.get
list_for_task = store.list_for_task
delete = store.delete
cleanup_expired = store.cleanup_expired


def _download_url(artifact_id: str, ttl_s: int) -> str:
    tok = permissions.make_token(artifact_id, ttl_s=ttl_s)
    return f"/api/artifacts/{artifact_id}/download?token={tok}"


def _preview_url(artifact_id: str, ttl_s: int) -> str:
    tok = permissions.make_token(artifact_id, ttl_s=ttl_s)
    return f"/api/artifacts/{artifact_id}/preview?token={tok}"


def public_view(artifact: Artifact, *, device_id: Optional[str] = None,
                ttl_s: int = permissions.DEFAULT_TTL_S) -> dict[str, Any]:
    """Metadata + token URLs for a client. A device that is not allowed gets
    metadata only (no URLs). Sensitive artifacts still require a token (never a
    public link), which is exactly what we emit here."""
    if not permissions.device_allowed(artifact, device_id):
        return artifact.public_dict()  # no URLs — not authorized for this device
    if artifact.type == model.URL:
        return artifact.public_dict()
    return artifact.public_dict(
        download_url=_download_url(artifact.artifact_id, ttl_s),
        preview_url=_preview_url(artifact.artifact_id, ttl_s))


def task_artifacts_view(task_id: str, *, device_id: Optional[str] = None) -> list[dict[str, Any]]:
    return [public_view(a, device_id=device_id) for a in list_for_task(task_id)]


def open_for_download(artifact_id: str, token: str, *, device_id: Optional[str] = None) -> dict[str, Any]:
    """Validate a download/preview request. Returns {ok, reason, path?, mime?,
    name?, sensitive?}."""
    art = get(artifact_id)
    if art is None:
        return {"ok": False, "reason": "not_found"}
    if art.is_expired():
        return {"ok": False, "reason": "expired"}
    v = permissions.verify_token(artifact_id, token)
    if not v["valid"]:
        return {"ok": False, "reason": v["reason"]}
    if not permissions.device_allowed(art, device_id):
        return {"ok": False, "reason": "device_not_allowed"}
    if not art.local_path:
        return {"ok": False, "reason": "no_local_file"}
    import os

    if not os.path.isfile(art.local_path):
        # The index still names it but the file is gone (deleted, cleaned up).
        return {"ok": False, "reason": "file_missing"}
    return {"ok": True, "reason": "ok", "path": art.local_path,
            "mime": art.mime_type, "name": art.name, "sensitive": art.sensitive}


def register_screenshot(task_id: str, local_path: str, *, name: str = "") -> Optional[Artifact]:
    return register_existing(task_id, local_path, type=model.SCREENSHOT,
                             name=name, mime_type="image/png")
