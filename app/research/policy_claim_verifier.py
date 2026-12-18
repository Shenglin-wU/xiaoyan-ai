# KEEP (stage-2 deep_deadcode_review): policy-fact verification (don't state a proposed
# policy as launched) — a real butler capability for the FB-news use case. Retained, to
# be wired with the research citation/freshness pipeline. Not on the formal path yet.
"""Policy-Claim Verifier (任務-FB §八) — don't state a PROPOSED policy as launched.

新青安 2.0 (and similar) may still be 研擬中 / 規劃中 — writing 「已正式推出」 would be
false. This classifies a policy claim's status from the language of the verified
sources and decides whether it is safe to publish AS FACT, plus a safe rephrasing
when it isn't.

status ∈ {confirmed, proposed, reported, denied, unknown}
safe_to_publish_as_fact is True only for `confirmed` backed by an official source.
Pure + offline; the source text comes from the agent loop's real reading.
"""

from __future__ import annotations

from typing import Any, Optional

# Cues in source text that establish a policy is actually in force vs. only planned.
_CONFIRMED = ("正式上路", "已上路", "正式實施", "開始實施", "已實施", "正式推出", "已推出",
              "三讀通過", "公布施行", "已生效", "正式啟動", "開放申請", "已開辦")
_PROPOSED = ("研擬", "規劃中", "規劃", "研議", "草案", "預計", "擬於", "擬議", "研擬中",
             "尚未定案", "討論中", "評估中", "計畫推出", "將推出", "可能推出", "研擬推動")
_REPORTED = ("傳出", "據傳", "消息指出", "媒體報導", "傳將", "外傳", "風聲", "市場傳言")
_DENIED = ("否認", "闢謠", "並無此", "沒有此", "不實", "假訊息", "澄清並無")

CONFIRMED = "confirmed"
PROPOSED = "proposed"
REPORTED = "reported"
DENIED = "denied"
UNKNOWN = "unknown"


def _has(text: str, words) -> bool:
    t = text or ""
    return any(w in t for w in words)


def classify_claim(claim: str, *, source_text: str = "",
                   is_official_source: bool = False) -> dict[str, Any]:
    """Classify a policy claim's status from the evidence text. Returns
    {claim, status, safe_to_publish_as_fact, suggested_phrasing, reason}."""
    blob = f"{claim}\n{source_text}"
    if _has(blob, _DENIED):
        status = DENIED
    elif _has(source_text, _CONFIRMED):
        status = CONFIRMED
    elif _has(blob, _PROPOSED):
        status = PROPOSED
    elif _has(blob, _REPORTED):
        status = REPORTED
    elif _has(claim, _CONFIRMED) and is_official_source:
        status = CONFIRMED
    else:
        status = UNKNOWN

    safe = status == CONFIRMED and is_official_source
    return {"claim": claim, "status": status,
            "safe_to_publish_as_fact": bool(safe),
            "is_official_source": bool(is_official_source),
            "suggested_phrasing": _phrasing(claim, status),
            "reason": _reason(status, is_official_source)}


def _phrasing(claim: str, status: str) -> str:
    """A safe way to word the claim given its status (§八). Never asserts a
    not-yet-confirmed policy as already in force."""
    base = (claim or "這項政策").strip()
    if status == CONFIRMED:
        return base
    if status == PROPOSED:
        return f"目前規劃／研擬中：{base}（尚未正式定案，實施前以官方公告為準）"
    if status == REPORTED:
        return f"據報導：{base}（尚待官方證實）"
    if status == DENIED:
        return f"相關單位已否認：{base}"
    return f"{base}（目前尚無法從官方來源確認，請以正式公告為準）"


def _reason(status: str, official: bool) -> str:
    if status == CONFIRMED and not official:
        return "confirmed_wording_but_no_official_source"
    return f"status_{status}"
