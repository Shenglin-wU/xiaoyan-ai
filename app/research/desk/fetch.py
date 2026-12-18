"""Reading a public address politely - the only place the research desk touches the network.

  * http / https only; the address and every redirect must be a PUBLIC host (the SSRF
    guard of app/browser/web_read: never the intranet or a metadata address);
  * the site's robots.txt is read first and obeyed (RFC 9309: a missing robots.txt
    allows, a server error or no answer forbids), for our own name and for 「*」, and
    its Crawl-delay is kept;
  * at least `MIN_GAP_S` between two requests to the same site;
  * an honest name (`USER_AGENT`), a size cap and a time limit; no cookies, no login,
    no JavaScript - a page that needs those is not read;
  * every request is written down (`journal`) so the owner can see exactly what was
    read, when, and what came back.

`TRANSPORT` lets tests answer from local fixtures; production uses urllib.
"""

from __future__ import annotations

import threading
import time
import urllib.error
import urllib.request
import urllib.robotparser
from typing import Any, Callable, Optional
from urllib.parse import urlparse

USER_AGENT = "XiaoyanAI-Research/0.1 (personal assistant; low volume; one request per site every few seconds)"
ROBOTS_NAME = "XiaoyanAI-Research"
MIN_GAP_S = 5.0
MAX_BYTES = 1_500_000
TIMEOUT_S = 10.0
ROBOTS_KEEP_S = 24 * 3600

# (url, headers, timeout) -> {"status", "final_url", "headers": {lower: value}, "body": bytes}
TRANSPORT: Optional[Callable[[str, dict, float], dict]] = None
SLEEP: Callable[[float], None] = time.sleep
_LOCK = threading.RLock()
_LAST: dict[str, float] = {}
_ROBOTS: dict[str, tuple[float, Any, float]] = {}      # host -> (read at, parser or bool, crawl delay)
JOURNAL: list[dict[str, Any]] = []                      # this process's requests, newest last


def _safe(url: str) -> bool:
    from app.browser import web_read

    if TRANSPORT is not None:                            # fixtures: no DNS for made-up hosts
        p = urlparse(url)
        return p.scheme in ("http", "https") and bool(p.hostname)
    return web_read._safe_url(url) is not None


def _raw(url: str) -> dict[str, Any]:
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.6",
               "Accept-Encoding": "gzip, deflate"}
    if TRANSPORT is not None:
        return TRANSPORT(url, headers, TIMEOUT_S)
    from app.providers import http_client_factory

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S, context=http_client_factory.urllib_context()) as r:
            return {"status": r.status, "final_url": r.geturl(),
                    "headers": {k.lower(): v for k, v in r.headers.items()}, "body": r.read(MAX_BYTES)}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "final_url": url, "headers": {k.lower(): v for k, v in (e.headers or {}).items()},
                "body": b""}


def _note(url: str, purpose: str, status: Any, error: str = "") -> None:
    p = urlparse(url)
    with _LOCK:
        JOURNAL.append({"at": time.time(), "host": (p.hostname or "").lower(), "path": (p.path or "/")[:120],
                        "purpose": purpose, "status": status, "error": error})
        del JOURNAL[:-300]


def _wait_turn(host: str, gap: float) -> None:
    with _LOCK:
        last = _LAST.get(host, 0.0)
        wait = last + gap - time.time()
    if wait > 0:
        SLEEP(wait)
    with _LOCK:
        _LAST[host] = time.time()


def _robots(url: str) -> tuple[bool, float, str]:
    """(allowed, crawl delay, why). Reads and keeps the site's robots.txt for a day."""
    p = urlparse(url)
    host = (p.hostname or "").lower()
    with _LOCK:
        cached = _ROBOTS.get(host)
    if cached is None or time.time() - cached[0] > ROBOTS_KEEP_S:
        robots_url = f"{p.scheme}://{p.netloc}/robots.txt"
        _wait_turn(host, MIN_GAP_S)
        try:
            r = _raw(robots_url)
            status = int(r.get("status") or 0)
            _note(robots_url, "robots", status)
        except Exception as exc:  # noqa: BLE001 - no answer: RFC 9309 says assume disallowed
            _note(robots_url, "robots", "error", type(exc).__name__)
            status = 0
        if 200 <= status < 300:
            parser = urllib.robotparser.RobotFileParser()
            from app.browser import web_read

            text = web_read.decode_body(r.get("body") or b"", (r.get("headers") or {}).get("content-encoding", "")) or ""
            parser.parse(text.splitlines())
            delay = parser.crawl_delay(ROBOTS_NAME) or parser.crawl_delay("*") or 0
            cached = (time.time(), parser, float(delay or 0))
        elif 400 <= status < 500:
            cached = (time.time(), True, 0.0)              # no robots.txt: nothing is forbidden
        else:
            cached = (time.time(), False, 0.0)             # unreachable / server error: forbidden for now
        with _LOCK:
            _ROBOTS[host] = cached
    rule = cached[1]
    if rule is True:
        return True, cached[2], "這個網站沒有 robots.txt 限制"
    if rule is False:
        return False, cached[2], "讀不到這個網站的 robots.txt，依規則先不讀"
    ok = rule.can_fetch(ROBOTS_NAME, url) and rule.can_fetch("*", url)
    return ok, cached[2], ("robots.txt 允許" if ok else "這個網站的 robots.txt 不允許自動讀取這個網址")


def get(url: str, *, purpose: str = "read") -> dict[str, Any]:
    """{ok, status, final_url, content_type, text, error, why}. Never raises."""
    if not _safe(url):
        return {"ok": False, "error": "unsafe_or_invalid_url", "why": "網址不安全或不是公開網站，沒有讀"}
    allowed, delay, why = _robots(url)
    if not allowed:
        _note(url, purpose, "skipped", "robots")
        return {"ok": False, "error": "robots_disallowed", "why": why}
    host = (urlparse(url).hostname or "").lower()
    _wait_turn(host, max(MIN_GAP_S, delay))
    try:
        r = _raw(url)
    except Exception as exc:  # noqa: BLE001
        _note(url, purpose, "error", type(exc).__name__)
        return {"ok": False, "error": "fetch_failed", "why": f"連不上（{type(exc).__name__}）"}
    status = int(r.get("status") or 0)
    final = str(r.get("final_url") or url)
    _note(url, purpose, status)
    if not 200 <= status < 300:
        return {"ok": False, "error": f"http_{status}", "status": status, "why": f"網站回應 {status}，沒有讀到"}
    if final != url and not _safe(final):
        return {"ok": False, "error": "unsafe_redirect", "why": "被轉到不安全的地方，沒有讀"}
    from app.browser import web_read

    headers = r.get("headers") or {}
    ctype = str(headers.get("content-type") or "").lower()
    charset = ""
    if "charset=" in ctype:
        charset = ctype.split("charset=", 1)[1].split(";")[0].strip()
    text = web_read.decode_body(r.get("body") or b"", str(headers.get("content-encoding") or ""), charset)
    if text is None:
        return {"ok": False, "error": "unsupported_encoding", "why": "網站送來的格式讀不懂"}
    return {"ok": True, "status": status, "final_url": final, "content_type": ctype, "text": text, "why": why}


def reset() -> None:
    """Forget robots.txt answers and spacing (tests)."""
    with _LOCK:
        _LAST.clear()
        _ROBOTS.clear()
        JOURNAL.clear()
