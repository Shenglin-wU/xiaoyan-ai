"""Source validation (開發指令 §2) — validate a candidate research source BEFORE
opening it, so 小言 never navigates to a guessed / 404 / DNS-fail / irrelevant /
fake-punycode URL. Format checks are pure + offline; reachability is best-effort
(network) and optional.

The model must not invent URLs or stitch non-existent paths — only real search
result URLs / official entries pass. Site-agnostic.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any, Optional
from urllib.parse import urlparse

_ALLOWED_SCHEMES = ("http", "https")
# obviously non-result / junk hosts a model might hallucinate
_SUSPICIOUS_HOST_RE = re.compile(r"(example\.com|test\.test|localhost|invalid|"
                                 r"\.local$|your-?site|placeholder)", re.I)


def validate_url(url: str, *, expect_location: Optional[str] = None,
                 expect_data_type: Optional[str] = None) -> dict[str, Any]:
    """Pure format/relevance validation. Returns {valid, reason, host, flags}."""
    flags: list[str] = []
    u = (url or "").strip()
    if not u:
        return {"valid": False, "reason": "empty_url", "host": "", "flags": flags}
    try:
        p = urlparse(u)
    except Exception:  # noqa: BLE001
        return {"valid": False, "reason": "unparseable", "host": "", "flags": flags}
    if p.scheme not in _ALLOWED_SCHEMES:
        return {"valid": False, "reason": "bad_scheme", "host": p.netloc, "flags": flags}
    host = p.hostname or ""
    if not host:
        return {"valid": False, "reason": "no_host", "host": "", "flags": flags}
    # raw IP hosts are almost never legit research sources from a model
    try:
        ipaddress.ip_address(host)
        return {"valid": False, "reason": "raw_ip_host", "host": host, "flags": flags}
    except ValueError:
        pass
    if "." not in host:
        return {"valid": False, "reason": "host_not_fqdn", "host": host, "flags": flags}
    if _SUSPICIOUS_HOST_RE.search(host):
        return {"valid": False, "reason": "suspicious_host", "host": host, "flags": flags}
    # punycode / IDN homograph: flag xn-- and require it be intentional
    if "xn--" in host:
        flags.append("punycode")
        return {"valid": False, "reason": "punycode_host", "host": host, "flags": flags}
    # relevance (soft): if a location/data-type is expected, note whether the URL
    # hints at it — used as a signal, not a hard reject (path may be opaque).
    if expect_location:
        loc = (expect_location or "").lower()
        if loc and loc in u.lower():
            flags.append("location_match")
    return {"valid": True, "reason": "ok", "host": host, "flags": flags}


def encode_for_request(url: str) -> str:
    """Percent-encode a URL so an HTTP library can send it.

    https://zh.wikipedia.org/wiki/楊梅區 raised UnicodeEncodeError inside the
    reachability check, which reported 「unreachable」 and refused to open a page
    web_fetch reads without trouble. Every Chinese Wikipedia article, government
    page and any路徑 with Chinese in it was unreachable to this check - which is
    most of what a Taiwanese user opens.
    """
    from urllib.parse import quote, urlsplit, urlunsplit

    try:
        parts = urlsplit(url)
        host = parts.netloc.encode("idna").decode("ascii") if any(
            ord(ch) > 127 for ch in parts.netloc) else parts.netloc
        return urlunsplit((
            parts.scheme, host,
            quote(parts.path, safe="/%:@!$&'()*+,;=~"),
            quote(parts.query, safe="=&%:@!$'()*+,;/?~"),
            quote(parts.fragment, safe="%:@!$&'()*+,;=/?~"),
        ))
    except Exception:  # noqa: BLE001 - an unencodable URL is the caller's problem
        return url


def reachable(url: str, *, timeout: float = 4.0) -> dict[str, Any]:
    """Best-effort reachability (network). Returns {ok, status, title?, reason}.

    Used to exclude 404 / DNS failures before opening in the browser. Never
    raises; on any error returns ok=False with a reason. Offline-safe (callers
    skip it when there's no network)."""
    import urllib.error
    import urllib.request

    fmt = validate_url(url)
    if not fmt["valid"]:
        return {"ok": False, "status": None, "reason": fmt["reason"]}
    req = urllib.request.Request(encode_for_request(url), method="HEAD",
                                 headers={"User-Agent": "Mozilla/5.0 XiaoyanBot"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            ok = 200 <= int(status) < 400
            return {"ok": ok, "status": status, "reason": "ok" if ok else "http_error"}
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code, "reason": f"http_{e.code}"}
    except Exception as e:  # noqa: BLE001 — DNS / TLS / timeout
        return {"ok": False, "status": None, "reason": f"unreachable:{type(e).__name__}"}


def filter_candidates(urls: list[str], *, expect_location: Optional[str] = None,
                      check_reachable: bool = False) -> dict[str, Any]:
    """Validate a list of candidate URLs; return the usable ones + the rejected
    ones with reasons (so the agent picks a real source, not a guess)."""
    good, rejected = [], []
    for u in urls or []:
        v = validate_url(u, expect_location=expect_location)
        if v["valid"] and check_reachable:
            r = reachable(u)
            if not r["ok"]:
                rejected.append({"url": u, "reason": r["reason"]})
                continue
        (good if v["valid"] else rejected).append(
            {"url": u, "reason": v["reason"], "flags": v.get("flags", [])})
    return {"usable": [g["url"] for g in good if isinstance(g, dict) and "url" in g],
            "good": good, "rejected": rejected}
