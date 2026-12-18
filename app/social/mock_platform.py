"""A social platform that lives on this computer, for Phase 1 (owner, 2026-11-15: 「Use
local mock platforms only」). Posts go into a local feed file instead of a real site.

It behaves the way the real ones do where it matters for the engine: a post is given an
id and can be read back (that is the verification), and the owner can make it misbehave
from the preview page to test what 小言 does - the account restricted, signed out, a
failed post, or a post that went out but never shows (the uncertain case).
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from app import paths
from app.files import atomic

PLATFORMS = ("facebook", "threads", "instagram", "youtube", "tiktok")
CONDITIONS = {
    "ok": "正常",
    "restricted": "帳號受限（平台警告）",
    "login_required": "被登出（要重新登入）",
    "fail_once": "下一篇發送失敗一次",
    "fail": "每一篇都發送失敗",
    "silent": "按了發布但貼文沒出現（結果不確定）",
}
_LOCK = threading.Lock()


def _dir() -> Path:
    return Path(paths.DATA_ROOT) / "social_mock"


def _read(name: str, default: Any) -> Any:
    try:
        return json.loads((_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def condition(platform: str) -> str:
    return str(_read("conditions.json", {}).get(platform) or "ok")


def set_condition(platform: str, value: str) -> None:
    if value not in CONDITIONS:
        raise ValueError(value)
    with _LOCK:
        data = _read("conditions.json", {})
        data[platform] = value
        atomic.write_text(_dir() / "conditions.json", json.dumps(data, ensure_ascii=False))


def feed(platform: str | None = None) -> list[dict[str, Any]]:
    rows = _read("feed.json", [])
    return [r for r in rows if platform is None or r.get("platform") == platform][::-1]


def publish(platform: str, account: str, text: str, media: list[str] | None = None) -> dict[str, Any]:
    """Post to the local feed. {'ok', 'post_id'} or {'ok': False, 'error', 'message'}."""
    if platform not in PLATFORMS:
        return {"ok": False, "error": "unsupported_platform", "message": f"模擬平台沒有 {platform}"}
    state = condition(platform)
    if state == "restricted":
        return {"ok": False, "error": "account_restricted", "message": "您的帳號已被暫時限制，無法發佈貼文。"}
    if state == "login_required":
        return {"ok": False, "error": "login_required", "message": "請先登入才能發佈。"}
    if state in ("fail", "fail_once"):
        if state == "fail_once":
            set_condition(platform, "ok")
        return {"ok": False, "error": "publish_failed", "message": "發佈失敗，請稍後再試。"}
    for path in media or []:
        if not Path(path).is_file():
            return {"ok": False, "error": "media_missing", "message": f"找不到要上傳的檔案：{Path(path).name}"}
    post_id = uuid.uuid4().hex[:10]
    if state != "silent":
        with _LOCK:
            rows = _read("feed.json", [])
            rows.append({"id": post_id, "platform": platform, "account": account, "text": text,
                         "media": [Path(m).name for m in media or []], "at": time.time()})
            atomic.write_text(_dir() / "feed.json", json.dumps(rows[-500:], ensure_ascii=False, indent=1))
    return {"ok": True, "post_id": post_id}


def find(platform: str, post_id: str) -> dict[str, Any] | None:
    """Read the post back from the feed: the verification that it really went out."""
    return next((r for r in feed(platform) if r.get("id") == post_id), None)


def forget_all() -> None:
    for name in ("feed.json", "conditions.json"):
        try:
            (_dir() / name).unlink()
        except Exception:  # noqa: BLE001
            pass
