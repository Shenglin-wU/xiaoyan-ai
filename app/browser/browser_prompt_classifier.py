"""Browser-level (Chrome/Edge) prompt classifier (通用 Web Agent §三).

A page obstruction lives in the DOM; a BROWSER-CHROME obstruction is the browser's own
permission bubble (顯示通知 / 使用你的位置 / 使用相機 / 允許多個檔案下載 …) with 允許／封鎖
buttons. These are NOT page elements but, when the agent reads the browser window via
UIA, their labels/buttons appear among the observed elements. This module classifies
them into a uniform format + a SAFE action, so the web task can clear them and resume.

Safe-action policy (§3.3):
  notification  -> block          (auto-click 封鎖/Block; never 允許/Allow)
  location      -> block          (unless the task needs location -> needs_user_attention)
  camera/mic    -> needs_user_attention  (never auto-allow)
  download      -> needs_user_attention  (allow only when the task IS a download)
  unknown bubble-> needs_user_attention  (safe default)

Pure + offline-testable. Site-agnostic; keyword-based, no coordinates.
"""

from __future__ import annotations

from typing import Any, Optional

BROWSER_CHROME = "browser_chrome"

NOTIFICATION = "notification_permission"
LOCATION = "location_permission"
CAMERA = "camera_permission"
MICROPHONE = "microphone_permission"
DOWNLOAD = "download_permission"
UNKNOWN = "unknown_browser_prompt"

BLOCK = "block"
DISMISS = "dismiss"
NOT_NOW = "not_now"
NEEDS_USER_ATTENTION = "needs_user_attention"

_NOTIFICATION_WORDS = ("顯示通知", "傳送通知", "通知權限", "show notifications",
                       "wants to show notifications", "send you notifications")
_LOCATION_WORDS = ("使用你的位置", "知道你的位置", "存取你的位置", "位置權限",
                   "use your location", "know your location", "wants to know your location")
_CAMERA_WORDS = ("使用你的相機", "使用相機", "存取相機", "use your camera", "access your camera")
_MIC_WORDS = ("使用你的麥克風", "使用麥克風", "存取麥克風", "use your microphone",
              "access your microphone")
_DOWNLOAD_WORDS = ("允許多個檔案下載", "多個檔案下載", "allow multiple downloads",
                   "download multiple files")
# Generic "browser is asking for a permission" framing. MUST be specific phrases — bare 「想要」/
# 「要求」/「wants to」/「permission」 matched ordinary page text (FB 內容裡的「你想要分享什麼」「要求
# 加好友」), so a normal FB compose page was mis-classified as a permission prompt and the publish
# stopped with 「頁面要求授權」(使用者實測『重複授權』). Real browser-chrome permission bubbles are still
# caught by the typed word lists above (notification/location/camera/mic/download) and the
# Allow+Block button pair (has_allow and has_block) — this frame is only a backstop.
_PERMISSION_FRAME = ("要求下列權限", "要求授權給", "要求允許這個網站",
                     "wants to use your", "wants to access your", "wants to show",
                     "is requesting permission", "requests your permission")
# Buttons.
_ALLOW = ("允許", "允許這次", "always allow", "allow")
_BLOCK = ("封鎖", "拒絕", "不允許", "block", "deny", "don't allow")
_DISMISS_BTN = ("關閉", "稍後", "封鎖", "不用了", "no thanks", "block", "dismiss", "x")


def _label(e: dict) -> str:
    return (e.get("label") or e.get("name") or e.get("text") or "")


def _any(elements: list[dict], words) -> bool:
    for e in elements or []:
        s = _label(e)
        low = s.lower()
        if any((w in s) or (w.lower() in low) for w in words):
            return True
    return False


def _find_button(elements: list[dict], words) -> Optional[dict]:
    for e in elements or []:
        s = _label(e).strip()
        low = s.lower()
        role = (e.get("role") or "").lower()
        if role and role not in ("button", "link", "menuitem", ""):
            continue
        if any(s == w or s.lower() == w.lower() or w in s or w.lower() in low for w in words):
            return e
    return None


def classify(elements: list[dict], *, task_needs_location: bool = False,
             task_is_download: bool = False) -> dict[str, Any]:
    """Classify a browser-chrome permission prompt. Returns the §3.2 format plus the
    button to press (action_button) when a safe auto-action exists. present=False when
    no browser-chrome prompt is detected."""
    els = elements or []
    has_allow = _any(els, _ALLOW)
    has_block = _any(els, _BLOCK)
    # A browser permission bubble has an Allow/Block pair OR a permission frame.
    permissiony = (has_allow and has_block) or _any(els, _PERMISSION_FRAME)

    def out(ptype: str, safe_action: str, *, button_words=None, confidence: float = 0.8) -> dict:
        btn = _find_button(els, button_words) if button_words else None
        return {"present": True, "obstruction_scope": BROWSER_CHROME,
                "obstruction_type": ptype, "blocking": True, "safe_action": safe_action,
                "requires_user_attention": safe_action == NEEDS_USER_ATTENTION,
                "confidence": confidence, "action_button": btn}

    if _any(els, _NOTIFICATION_WORDS):
        return out(NOTIFICATION, BLOCK, button_words=_BLOCK, confidence=0.9)
    if _any(els, _LOCATION_WORDS):
        if task_needs_location:
            return out(LOCATION, NEEDS_USER_ATTENTION, confidence=0.85)
        return out(LOCATION, BLOCK, button_words=_BLOCK, confidence=0.85)
    if _any(els, _CAMERA_WORDS):
        return out(CAMERA, NEEDS_USER_ATTENTION, confidence=0.9)
    if _any(els, _MIC_WORDS):
        return out(MICROPHONE, NEEDS_USER_ATTENTION, confidence=0.9)
    if _any(els, _DOWNLOAD_WORDS):
        # Download is only auto-handled when the task IS a download (keep); otherwise it
        # needs the user. Even for a download task we keep (not allow-multiple) safely.
        if task_is_download:
            return out(DOWNLOAD, DISMISS, button_words=("保留", "keep"), confidence=0.7)
        return out(DOWNLOAD, NEEDS_USER_ATTENTION, confidence=0.8)
    if permissiony and has_block:
        # an unknown permission bubble — safe default is to dismiss via Block.
        return out(UNKNOWN, NEEDS_USER_ATTENTION, button_words=_BLOCK, confidence=0.5)
    return {"present": False, "obstruction_scope": BROWSER_CHROME, "obstruction_type": "",
            "blocking": False, "safe_action": "", "requires_user_attention": False,
            "confidence": 0.0, "action_button": None}
