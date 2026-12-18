"""Artifact API (開發指令 Phase 2, §七) — metadata + short-lived token download /
preview, used by both the desktop UI and the mobile client. A download requires a
valid, unexpired token (and device permission); the raw bytes are streamed from
the local store and never embedded in chat JSON.
"""

from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse, JSONResponse

from app.artifacts import service
from app.logging_setup import get_logger

logger = get_logger("app.api.artifacts")
api = APIRouter(prefix="/api")


@api.get("/artifacts/{artifact_id}")
def artifact_metadata(artifact_id: str, device_id: str = Query("")) -> dict:
    art = service.get(artifact_id)
    if art is None:
        return {"ok": False, "reason": "not_found"}
    return {"ok": True, "artifact": service.public_view(art, device_id=device_id or None)}


@api.get("/tasks/{task_id}/artifacts")
def task_artifacts(task_id: str, device_id: str = Query("")) -> dict:
    return {"ok": True, "task_id": task_id,
            "artifacts": service.task_artifacts_view(task_id, device_id=device_id or None)}


def _serve(artifact_id: str, token: str, device_id: str, *, inline: bool):
    res = service.open_for_download(artifact_id, token, device_id=device_id or None)
    if not res["ok"]:
        # Nothing to serve is 404; a bad token / device / expiry is 403.
        code = 404 if res["reason"] in ("not_found", "no_local_file", "file_missing") else 403
        return JSONResponse({"ok": False, "reason": res["reason"]}, status_code=code)
    disposition = "inline" if inline else "attachment"
    return FileResponse(res["path"], media_type=res["mime"], filename=res["name"],
                        content_disposition_type=disposition)


@api.get("/artifacts/{artifact_id}/download")
def artifact_download(artifact_id: str, token: str = Query(...), device_id: str = Query("")):
    return _serve(artifact_id, token, device_id, inline=False)


@api.get("/artifacts/{artifact_id}/preview")
def artifact_preview(artifact_id: str, token: str = Query(...), device_id: str = Query("")):
    return _serve(artifact_id, token, device_id, inline=True)
