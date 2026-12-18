"""Stored vision answers, used only for the exact screenshot they were given.

The first real vision evaluation (2026-11-24) kept the model's answer for each of the 19
frozen held-out screenshots. They are fixtures: an answer is returned only when the bytes
of the screenshot being looked at are the very bytes that answer was about (sha256 of the
original capture, the same task). A screen that changed by one pixel gets nothing - a
cached answer is never treated as a new look at a new screen.
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from typing import Optional

from app.paths import PROJECT_ROOT

RESULTS = PROJECT_ROOT / "benchmarks" / "visual" / "screens_v2_vision_results.json"
MANIFEST = PROJECT_ROOT / "benchmarks" / "visual" / "screens_v2_vision_manifest.json"
CRLF, LF = bytes([13, 10]), bytes([10])


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@lru_cache(maxsize=1)
def _index() -> dict:
    """{(source screenshot sha256, task): {'proposal', 'id', 'model'}}."""
    try:
        results = json.loads(RESULTS.read_text(encoding="utf-8"))
        raw = MANIFEST.read_bytes()
        manifest = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        return {}
    # The approval hash is of the manifest as written (LF); a Windows checkout may turn its
    # line endings into CRLF, which is the same manifest.
    if results.get("manifest_sha256") != sha256_of(raw.replace(CRLF, LF)):
        return {}                                  # the answers are not about these pictures
    by_id = {r["id"]: r for r in results.get("results") or [] if r.get("proposal")}
    out = {}
    for it in manifest.get("items") or []:
        r = by_id.get(it.get("id"))
        if r and it.get("source_screenshot_sha256"):
            out[(it["source_screenshot_sha256"], str(it.get("task") or ""))] = {
                "proposal": r["proposal"], "id": it["id"], "model": r.get("model_version") or results.get("model")}
    return out


def lookup(screenshot_sha256: str, task: str) -> Optional[dict]:
    """The stored answer for exactly this screenshot and task, or None."""
    return _index().get((str(screenshot_sha256 or ""), str(task or "")))


def known_screens() -> int:
    return len(_index())
