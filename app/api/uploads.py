"""User file/image uploads from the chat composer (PC or phone browser).

Saves the uploaded bytes to the dedicated, agent-readable `uploads` root (added to the
agent's allowed_roots), so 小言 can then read a document via `file_read_document` or look
at an image. Read-only storage: nothing here executes the file; the agent decides what to
do with it under the normal safety gate.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, UploadFile

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.api.uploads")
router = APIRouter()

_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic"}
_DOC_EXT = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".csv", ".txt", ".md", ".pptx", ".ppt",
            ".odt", ".ods", ".odp", ".rtf", ".json"}
_MAX_BYTES = 30 * 1024 * 1024   # 30 MB — a sane cap for a chat attachment


def _safe_name(name: str) -> str:
    base = Path(name or "upload").name           # strip any directory component
    base = re.sub(r"[^\w.\-]+", "_", base).strip("._") or "upload"
    return base[:120]


def _kind(name: str) -> str:
    ext = Path(name).suffix.lower()
    if ext in _IMAGE_EXT:
        return "image"
    if ext in _DOC_EXT:
        return "document"
    return "file"


@router.post("/api/uploads")
async def upload(file: UploadFile = File(...), conversation_id: str = Form("")) -> dict:
    """Receive one file, store it under the uploads root, return its metadata."""
    data = await file.read()
    if not data:
        return {"ok": False, "error": "empty_file"}
    if len(data) > _MAX_BYTES:
        return {"ok": False, "error": "too_large", "limit_mb": _MAX_BYTES // (1024 * 1024)}
    try:
        paths.UPLOADS_PATH.mkdir(parents=True, exist_ok=True)
        safe = _safe_name(file.filename or "upload")
        uid = uuid.uuid4().hex[:12]
        dest = paths.UPLOADS_PATH / f"{uid}_{safe}"
        dest.write_bytes(data)
    except OSError as exc:
        logger.warning("upload save failed: %s", exc)
        return {"ok": False, "error": "save_failed"}
    kind = _kind(safe)
    logger.info("upload saved: %s (%s, %d bytes)", dest.name, kind, len(data))
    return {"ok": True, "id": uid, "name": safe, "path": str(dest),
            "kind": kind, "size": len(data)}
