"""Generic post-commit verifier (通用化 §四).

Pressing a commit button is NOT success. After a commit, look for real evidence the
action took effect, working from a before/after OBSERVATION of the page (UIA/visual —
no CDP required), and optionally CDP signals when available. Site-agnostic; the profile
only supplies success-toast wording.

Strong evidence (any ONE => verified):
  composer_dialog_closed / commit_button_disappeared / success_toast /
  url_or_title_changed / content_in_non_editor (the posted text now shows outside the
  editor, e.g. in the feed / sent box).

If the page instead shows a login / CAPTCHA / 2FA prompt after the click, that is
needs_user_attention, not success and not a plain failure.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.agent import session_readiness as sr
from app.browser import candidate_classifier as cc
from app.browser.site_profiles import GENERIC, SiteProfile

_SUCCESS_WORDS = ("發布成功", "貼文已發布", "已發佈", "已發布", "發佈成功", "張貼成功",
                  "已傳送", "傳送成功", "郵件已傳送", "訊息已送出", "送出成功", "已送出",
                  "已寄出", "感謝", "thank you", "published", "posted", "sent",
                  "message sent", "success", "submitted")
_ERROR_WORDS = ("發生錯誤", "錯誤", "失敗", "無法", "error", "failed", "try again", "出錯")


def _labels(obs: dict) -> list[dict]:
    return obs.get("elements") or [{"label": c.get("label", "")}
                                   for c in (obs.get("classified") or [])]


def _has_word(obs: dict, words) -> bool:
    for e in _labels(obs):
        s = (e.get("label") or e.get("name") or e.get("text") or "")
        low = s.lower()
        if any((w in s) or (w.lower() in low) for w in words):
            return True
    return False


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


def _expected_chunks(expected_text: str) -> list[str]:
    if not expected_text:
        return []
    lines = [x.strip() for x in re.split(r"[\r\n]+", expected_text) if len(_norm_text(x.strip())) >= 5]
    chunks = []
    for raw in lines[:4]:
        n = _norm_text(raw)
        if len(n) >= 5:
            chunks.append(n[:24])
    nall = _norm_text(expected_text)
    if len(nall) >= 5:
        chunks.append(nall[:28])
    out = []
    for c in chunks:
        if c and c not in out:
            out.append(c)
    return out


def _content_in_non_editor(after: dict, expected_text: str) -> bool:
    chunks = _expected_chunks(expected_text)
    if not chunks:
        return False
    for c in after.get("classified") or []:
        if c.get("semantic_type") == cc.EDITABLE_AREA:
            continue
        label = _norm_text(c.get("label") or "")
        if any(chunk in label for chunk in chunks):
            return True
    for e in _labels(after):
        role = (e.get("role") or "").lower()
        if role in ("textbox", "textarea"):
            continue
        label = _norm_text(e.get("label") or e.get("name") or e.get("text") or "")
        if any(chunk in label for chunk in chunks):
            return True
    return False


def verify(before: dict, after: dict, *, expected_text: str = "",
           profile: Optional[SiteProfile] = None,
           cdp_signals: Optional[dict] = None) -> dict[str, Any]:
    """Return {verified, result, evidence, reason}. result ∈ success / partial /
    needs_user_attention."""
    profile or GENERIC  # profile kept for symmetry / future wording weighting
    before = before or {}
    after = after or {}
    evidence: list[str] = []

    # A login / CAPTCHA / 2FA prompt after the click => needs the user.
    blockers = sr.detect_page_blockers(_labels(after))
    if blockers["two_factor_required"]:
        return {"verified": False, "result": "needs_user_attention",
                "evidence": evidence, "reason": sr.TWO_FACTOR_REQUIRED}
    if blockers["captcha_detected"]:
        return {"verified": False, "result": "needs_user_attention",
                "evidence": evidence, "reason": sr.CAPTCHA_DETECTED}
    if blockers["login_required"]:
        return {"verified": False, "result": "needs_user_attention",
                "evidence": evidence, "reason": sr.LOGIN_REQUIRED}

    if before.get("composer_dialog_visible") and not after.get("composer_dialog_visible"):
        evidence.append("composer_dialog_closed")
    if before.get("commit_visible") and not after.get("commit_visible"):
        evidence.append("commit_button_disappeared")
    if _has_word(after, _SUCCESS_WORDS):
        evidence.append("success_toast")
    bu, au = (before.get("url") or ""), (after.get("url") or "")
    bt, at = (before.get("title") or ""), (after.get("title") or "")
    if (bu and au and bu != au) or (bt and at and bt != at):
        evidence.append("url_or_title_changed")
    if _content_in_non_editor(after, expected_text):
        evidence.append("content_in_non_editor")

    # Merge CDP signals when present (strong/weak per outcome_verification).
    if cdp_signals:
        from app.browser import outcome_verification as ov
        ev = ov.classify_publish_evidence(cdp_signals)
        if ev["verified"]:
            evidence.extend(e for e in ev["evidence"] if e not in evidence)

    has_error = _has_word(after, _ERROR_WORDS) and not evidence
    verified = bool(evidence) and not has_error
    if verified:
        return {"verified": True, "result": "success", "evidence": evidence, "reason": ""}
    return {"verified": False, "result": "partial", "evidence": evidence,
            "reason": sr.COMMIT_VERIFICATION_FAILED}
