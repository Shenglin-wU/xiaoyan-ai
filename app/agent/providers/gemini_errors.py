"""What a refusal from Google's Gemini API says - read once, from its own fields.

The brain's request loop and the helpers' loop (footage watching, speech, screen reading)
each decided what an error meant with their own chain of words looked for in the error
text: 「perday」, 「free_tier」, 「limit: 0」, 「retry in 35s」, 「invalid argument」. Google
sends the same facts as fields:

    {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "...",
               "details": [{"@type": ".../google.rpc.QuotaFailure", "violations": [
                               {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                                "quotaMetric": ".../generate_content_free_tier_requests",
                                "quotaValue": "20"}]},
                           {"@type": ".../google.rpc.RetryInfo", "retryDelay": "71580s"},
                           {"@type": ".../google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}]}}

`read` takes them from there; the words are the fallback for a body that is not JSON (a
proxy's page, a body cut short). One reading, one name for what it means (`kind`), used by
both loops - what each then DOES (walk to which model, wait how long) stays theirs.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Optional

# What a refusal means for the request that got it.
SPEND_CAP = "spend_cap"                  # the project's monthly cap: no model of this key answers
SPENT_TODAY = "spent_today"              # this model's daily allowance is used up
NOT_CALLABLE = "not_callable"            # this key cannot call this model at all (404, a limit of 0)
MINUTE_USED = "minute_used"              # this minute's allowance on this model
BUSY = "busy"                            # the model is overloaded / the server failed
NO_THINKING_BUDGET = "no_thinking_budget"   # the request's thinking setting was refused
BAD_KEY = "bad_key"                      # the key itself is refused
OTHER = "other"

_BUSY_STATUS = (500, 502, 503, 504, 529)
_DELAY_RE = re.compile(r"^\s*(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:([0-9.]+)s)?\s*$")
_RETRY_IN_RE = re.compile(r"retry in ((?:\d+h)?(?:\d+m)?(?:[0-9.]+s)?)", re.I)
_RETRY_FIELD_RE = re.compile(r'retryDelay"\s*:\s*"([0-9hms.]+)"')


@dataclass(frozen=True)
class Refusal:
    status: int = 0
    grpc: str = ""                       # error.status: RESOURCE_EXHAUSTED, UNAVAILABLE, …
    message: str = ""
    quota_ids: tuple = ()
    per_day: bool = False
    per_minute: bool = False
    free_tier: bool = False
    limit_zero: bool = False
    spend_cap: bool = False
    bad_key: bool = False
    thinking_refused: bool = False
    retry_after_s: Optional[float] = None
    structured: bool = False             # the fields came from Google's JSON, not from words

    @property
    def kind(self) -> str:
        """One name for it, in the order the request loops have always asked."""
        if self.status == 429 and self.spend_cap:
            return SPEND_CAP
        # A limit of 0 is 「never with this key」 even when the quota it names is a daily one
        # (Pro on a free key): read as 「spent today」 it was asked again every morning.
        if self.status == 404 or (self.status == 429 and self.limit_zero):
            return NOT_CALLABLE
        if self.status == 429 and self.per_day:
            return SPENT_TODAY
        if self.status == 429:
            return MINUTE_USED
        if self.status in _BUSY_STATUS:
            return BUSY
        if self.status == 400 and self.thinking_refused:
            return NO_THINKING_BUDGET
        if self.bad_key or self.status in (401, 403):
            return BAD_KEY
        return OTHER


def _seconds(value: Any) -> Optional[float]:
    """「71580s」, 「37.3s」, 「19h53m11s」 → seconds."""
    m = _DELAY_RE.match(str(value or ""))
    if not m or not any(m.groups()):
        return None
    try:
        return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + float(m.group(3) or 0)
    except ValueError:
        return None


def _error_object(text: str) -> Optional[dict]:
    """Google's error object out of a body, or out of an exception's text that holds one."""
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start < 0:
        return None
    try:
        value, _end = json.JSONDecoder().raw_decode(text[start:])
    except ValueError:
        return None
    if isinstance(value, list):                    # the stream endpoint answers [{"error": …}]
        value = next((v for v in value if isinstance(v, dict)), None)
    if not isinstance(value, dict):
        return None
    err = value.get("error") if isinstance(value.get("error"), dict) else value
    return err if isinstance(err, dict) and ("message" in err or "status" in err or "details" in err) else None


def read(status: int, text: str) -> Refusal:
    """The facts of a refusal. `status` is the HTTP status (0 when only the text is known)."""
    text = str(text or "")
    low = text.lower()
    err = _error_object(text)
    grpc = message = ""
    quota_ids: list[str] = []
    per_day = per_minute = free_tier = limit_zero = bad_key = False
    retry_after: Optional[float] = None
    if err is not None:
        grpc = str(err.get("status") or "")
        message = str(err.get("message") or "")
        status = status or int(err.get("code") or 0)
        for detail in err.get("details") or []:
            if not isinstance(detail, dict):
                continue
            kind = str(detail.get("@type") or "")
            if kind.endswith("QuotaFailure"):
                for v in detail.get("violations") or []:
                    if not isinstance(v, dict):
                        continue
                    qid = str(v.get("quotaId") or "")
                    quota_ids.append(qid)
                    q = qid.lower()
                    per_day = per_day or "perday" in q
                    per_minute = per_minute or "perminute" in q
                    free_tier = free_tier or "freetier" in q or "free_tier" in str(v.get("quotaMetric") or "").lower()
                    limit_zero = limit_zero or str(v.get("quotaValue") or "").strip() == "0"
            elif kind.endswith("RetryInfo"):
                retry_after = _seconds(detail.get("retryDelay"))
            elif kind.endswith("ErrorInfo"):
                bad_key = bad_key or str(detail.get("reason") or "").upper().startswith("API_KEY_")
    # The words: all there is when the body was not JSON, and what an older body said.
    per_day = per_day or "perday" in low or "per_day" in low or "requests per day" in low
    free_tier = free_tier or "free_tier" in low or "freetier" in low
    limit_zero = limit_zero or "limit: 0" in low
    spend_cap = "spending cap" in low or "spend cap" in low
    bad_key = bad_key or "api_key_invalid" in low or "api key not valid" in low
    if retry_after is None:
        m = _RETRY_IN_RE.search(text) or _RETRY_FIELD_RE.search(text)
        retry_after = _seconds(m.group(1)) if m else None
    said = (message or text).lower()
    thinking_refused = not bad_key and ("thinking" in said or "invalid argument" in said)
    return Refusal(status=int(status or 0), grpc=grpc, message=message, quota_ids=tuple(quota_ids),
                   per_day=per_day, per_minute=per_minute, free_tier=free_tier, limit_zero=limit_zero,
                   spend_cap=spend_cap, bad_key=bad_key, thinking_refused=thinking_refused,
                   retry_after_s=retry_after, structured=err is not None)


def of(exc: BaseException) -> Refusal:
    """The refusal an HTTP error carries (its status, and Google's body kept as its reason)."""
    return read(int(getattr(exc, "code", 0) or 0), f"{getattr(exc, 'reason', '')} {exc}")
