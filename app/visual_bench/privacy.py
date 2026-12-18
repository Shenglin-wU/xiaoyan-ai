"""What a benchmark record may keep (criteria §8).

Secrets go through the app's own `page_privacy.redact` (API keys, tokens, card-like digit
runs). It does not cover what a screen of a personal account is full of, so this adds:
e-mail addresses, phone numbers, URL query strings and fragments, Taiwan ID numbers,
one-time codes, and any names the owner lists. A field's content is never kept - only
whether it has any - and a password field keeps nothing but its role.
"""

from __future__ import annotations

import copy
import re
from typing import Iterable

MASK = "▮"
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?886[- ]?|0)9\d{2}[- ]?\d{3}[- ]?\d{3}(?!\d)"
                       r"|(?<!\d)0\d{1,2}[- ]?\d{3,4}[- ]?\d{4}(?!\d)")
_TW_ID_RE = re.compile(r"\b[A-Z][12]\d{8}\b")
_OTP_RE = re.compile(r"((?:驗證碼|認證碼|code|OTP)\s*[:：]?\s*)\d{4,8}", re.I)
_URL_TAIL_RE = re.compile(r"([?#])[^\s\"'<>]*")
_PASSWORD_ROLE_RE = re.compile(r"password|密碼", re.I)


def clean_text(text: str, names: Iterable[str] = ()) -> tuple[str, int]:
    """(text with secrets and personal data masked, how many masks)."""
    from app.browser import page_privacy

    out, n = page_privacy.redact(str(text or ""))
    for rx in (_EMAIL_RE, _PHONE_RE, _TW_ID_RE):
        out, k = rx.subn(MASK, out)
        n += k
    out, k = _OTP_RE.subn(lambda m: m.group(1) + MASK, out)
    n += k
    for name in sorted({str(x).strip() for x in names if str(x or "").strip()}, key=len, reverse=True):
        k = out.count(name)
        if k:
            out, n = out.replace(name, MASK), n + k
    return out, n


def clean_url(url: str) -> str:
    """Scheme, host and path only: a query or fragment can carry anything."""
    return _URL_TAIL_RE.sub(r"\1" + MASK, str(url or ""), count=1) if url else ""


def scrub(sample: dict, names: Iterable[str] = ()) -> dict:
    """A copy of the sample that may be stored. Counts what was masked in privacy.redactions."""
    s = copy.deepcopy(sample)
    names = tuple(names)
    obs = s.setdefault("observation", {})
    masked = 0
    if obs.get("url"):
        obs["url"] = clean_url(obs["url"])
    for key in ("title",):
        if obs.get(key):
            obs[key], k = clean_text(obs[key], names)
            masked += k
    kept = []
    for e in obs.get("elements") or []:
        e = dict(e)
        has_value = bool(e.pop("value", None)) or bool(e.get("has_value"))
        if e.get("password") or _PASSWORD_ROLE_RE.search(str(e.get("role") or "")):
            e = {"role": "edit", "name": "(password field)", "bounds": e.get("bounds"),
                 "password": True, "has_value": has_value}
        else:
            e["name"], k = clean_text(e.get("name", ""), names)
            masked += k
            if has_value:
                e["has_value"] = True
        kept.append(e)
    obs["elements"] = kept
    lines = []
    for line in obs.get("ocr_lines") or []:
        clean, k = clean_text(line, names)
        masked += k
        lines.append(clean)
    obs["ocr_lines"] = lines
    priv = s.setdefault("privacy", {})
    priv["redactions"] = int(priv.get("redactions") or 0) + masked
    priv.setdefault("reviewed_by_owner", False)
    priv.setdefault("may_send_to_ai", False)
    return s
