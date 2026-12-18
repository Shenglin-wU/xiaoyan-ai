"""`read_image` — let 小言 actually SEE an image the user uploaded (describe it, read
text in it, or answer a question about it) via the same vision provider the browser uses.

Read-only: it loads the image bytes and sends them to the vision MODEL only — the bytes
never enter the tool-result / conversation (mirrors vision_observer's design). Honest:
exposed only when a vision provider is ready; a failed call returns an honest error, never
a fabricated description.
"""

from __future__ import annotations

import base64
from pathlib import Path

from app import paths
from app.browser import vision_observer
from app.logging_setup import get_logger
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

logger = get_logger("app.tools.image_read")

_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
         ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp"}
_MAX_BYTES = 20 * 1024 * 1024


def _resolve_within_allowed(p: Path):
    """Return the RESOLVED path if it lives under a root 小言 may read (uploads / artifacts /
    a user workspace), else None. Returning the resolved path (and using it for stat+read)
    closes a symlink TOCTOU: the boundary is checked on the SAME path the bytes are read from.
    Hard boundary HERE because the bytes leave the machine to an external vision model."""
    try:
        rp = p.resolve()
    except OSError:
        return None
    roots = [paths.UPLOADS_PATH, paths.ARTIFACTS_PATH]
    try:
        from app.db import database
        roots += [Path(r) for r in (database.workspace_roots(None) or [])]
    except Exception:  # noqa: BLE001
        pass
    for root in roots:
        try:
            rp.relative_to(root.resolve())
            return rp
        except (ValueError, OSError):
            continue
    return None


def _available() -> bool:
    try:
        return bool(vision_observer.available().get("available"))
    except Exception:  # noqa: BLE001
        return False


def _build_prompt(question: str) -> str:
    if question:
        return (f"請看這張圖片，用繁體中文回答使用者的問題：「{question}」。"
                "只根據圖片真正看得到的內容回答；看不到或不確定就說看不到，絕不編造。")
    return ("請用繁體中文描述這張圖片：主要畫面、物件、場景與重點；"
            "如果圖片裡有文字，把文字也一字不漏讀出來。看不清楚的地方就說看不清楚，不要編造。")


def _read_image(payload: dict) -> ToolResult:
    path = str(payload.get("path") or "").strip()
    question = str(payload.get("question") or "").strip()
    if not path:
        return results.fail("missing_path", "沒有指定要看哪一張圖片。")
    p = Path(path)
    if not p.exists() or not p.is_file():
        return results.fail("file_not_found", f"找不到這張圖片：{p.name}")
    rp = _resolve_within_allowed(p)              # boundary check + the SAME path we read from
    if rp is None:
        return results.fail("path_not_allowed",
                            "這張圖不在我可以讀取的範圍（請從上傳的附件給我，或放到授權的資料夾）。")
    ext = rp.suffix.lower()
    if ext not in _MIME:
        return results.fail("not_an_image", f"這個檔案不是我能看的圖片格式（{ext or '未知'}）。")
    try:
        if rp.stat().st_size > _MAX_BYTES:       # check size BEFORE reading the bytes
            return results.fail("image_too_large", "這張圖太大了（超過 20MB），我先不看。")
        data = rp.read_bytes()
    except OSError:
        return results.fail("read_failed", "讀不到這張圖片檔。")
    if not data:
        return results.fail("read_failed", "這張圖片是空的。")
    text = vision_observer._vision_call(base64.b64encode(data).decode(),
                                        _MIME[ext], _build_prompt(question))
    if not text or not text.strip():
        why = (vision_observer.last_error() or {}).get("message") or ""
        logger.info("read_image vision returned nothing: %s", why)
        return results.fail("image_vision_failed",
                            "我這次沒能看懂這張圖（視覺服務暫時沒有回應），可以再試一次。")
    text = text.strip()
    return results.ok(text, {"path": path, "chars": len(text), "question": question},
                      executed=True, verified=True, verification_evidence=["vision_read"])


def _map(args: dict) -> dict:
    return {"path": args.get("path", ""), "question": args.get("question", "")}


_SPEC = ToolSpec(
    name="read_image",
    description="看一張圖片檔（使用者上傳的照片/截圖）並用繁體中文描述內容、讀出圖中文字，或回答關於這張圖的問題。"
                "使用者上傳圖片、或要你『看這張圖／這張圖在說什麼／幫我讀圖裡的字』時用這個。",
    parameters_schema={"type": "object", "required": ["path"], "properties": {
        "path": {"type": "string", "description": "圖片檔的完整路徑（來自使用者上傳的附件）"},
        "question": {"type": "string", "description": "（選填）想針對這張圖問的問題；不填就整體描述+讀字"}}},
    handler=_read_image, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="analysis",
    capability_category="query",
)

register(_SPEC)
