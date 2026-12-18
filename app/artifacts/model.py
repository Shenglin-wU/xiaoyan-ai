"""Artifact data model (開發指令 Phase 2, §七).

A value type describing one task output. `public_dict()` is what crosses to the
mobile / remote client — it deliberately omits `local_path` so a device never
sees a real filesystem path (§十四.12), and omits download/preview URLs for
sensitive artifacts (those require a per-request token, never a public link).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional

# Artifact types (the brief's set).
TEXT = "text"
IMAGE = "image"
SCREENSHOT = "screenshot"
FILE = "file"
PDF = "pdf"
DOCX = "docx"
XLSX = "xlsx"
CSV = "csv"
ZIP = "zip"
AUDIO = "audio"
VIDEO = "video"
URL = "url"
TABLE = "table"
REPORT = "report"

_PREVIEWABLE = {IMAGE, SCREENSHOT, PDF, TEXT, TABLE, REPORT, URL}


@dataclass
class Artifact:
    artifact_id: str
    task_id: str
    type: str
    name: str
    mime_type: str = "application/octet-stream"
    size: int = 0
    local_path: str = ""
    url_value: str = ""              # for type == url
    created_at: float = field(default_factory=time.time)
    expires_at: Optional[float] = None
    sensitive: bool = False
    allowed_devices: list = field(default_factory=list)  # empty = all paired devices

    def is_expired(self, now: Optional[float] = None) -> bool:
        if self.expires_at is None:
            return False
        return (now if now is not None else time.time()) >= self.expires_at

    def previewable(self) -> bool:
        return self.type in _PREVIEWABLE

    def to_dict(self) -> dict[str, Any]:
        """Full record for the local index (includes local_path)."""
        return {
            "artifact_id": self.artifact_id, "task_id": self.task_id, "type": self.type,
            "name": self.name, "mime_type": self.mime_type, "size": self.size,
            "local_path": self.local_path, "url_value": self.url_value,
            "created_at": self.created_at, "expires_at": self.expires_at,
            "sensitive": self.sensitive, "allowed_devices": list(self.allowed_devices),
        }

    def public_dict(self, *, download_url: str = "", preview_url: str = "") -> dict[str, Any]:
        """What crosses to a remote/mobile client: metadata + token URLs, NO
        local_path. Sensitive artifacts expose only token URLs (never a public
        link), and a caller that could not mint a token gets no URL at all."""
        d = {
            "artifact_id": self.artifact_id, "task_id": self.task_id, "type": self.type,
            "name": self.name, "mime_type": self.mime_type, "size": self.size,
            "created_at": self.created_at, "expires_at": self.expires_at,
            "sensitive": self.sensitive, "previewable": self.previewable(),
        }
        if self.type == URL:
            d["url_value"] = self.url_value
        if download_url:
            d["download_url"] = download_url
        if preview_url and self.previewable():
            d["preview_url"] = preview_url
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Artifact":
        return cls(
            artifact_id=d["artifact_id"], task_id=d.get("task_id", ""), type=d.get("type", FILE),
            name=d.get("name", ""), mime_type=d.get("mime_type", "application/octet-stream"),
            size=int(d.get("size", 0)), local_path=d.get("local_path", ""),
            url_value=d.get("url_value", ""), created_at=d.get("created_at", time.time()),
            expires_at=d.get("expires_at"), sensitive=bool(d.get("sensitive", False)),
            allowed_devices=list(d.get("allowed_devices", [])),
        )
