"""Rate limits for acting on web sites: how much and how often, never how human it looks.

History. The owner's Threads account was suspended on 2026-11-06, a day after 小言 opened
the profile, notifications and insights pages seconds apart. This module then made every
action wait a random 「time a person would take」, moved the pointer onto a control before a
press, waited the time a person would take to type a reply, and told the owner it did so
「免得你的帳號被當成機器人封鎖」.

Direction of 2026-11-16 (owner, M9-B): 小言 is an automated assistant that operates the
VISIBLE computer, openly. Nothing it does may be designed to disguise automation or to
defeat a platform's detection of it. So all of that is gone. What stays is what a platform
actually limits - volume and frequency - as fixed, predictable numbers:

* no more than HOURLY_OPEN_LIMIT pages opened on social sites (and AI chats) in an hour,
  and HOURLY_SITE_OPEN_LIMIT on any one other site;
* two page opens on such sites at least MIN_OPEN_GAP / LIGHT_OPEN_GAP seconds apart;
* likes and replies within the hour's and the day's allowance, a fixed minimum interval
  apart (app/social/budget.py).

A wait is said once when it is long, in plain words about the limit, and is cut short by
「停」. Reading a page (accessibility, a screenshot) sends nothing to the site and is never
limited. Local pages (127.0.0.1, files) are not limited.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from typing import Any, Callable, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# Turned off for unit tests (tests/conftest.py); the real browser always applies the limits.
ENABLED = True

SOCIAL_HOSTS = ("facebook.com", "fb.com", "messenger.com", "threads.com", "threads.net",
                "instagram.com", "x.com", "twitter.com", "tiktok.com", "linkedin.com",
                "dcard.tw", "plurk.com", "pinterest.com",
                # AI chats limit how often one account asks (the owner's ChatGPT asked for a
                # verification code, 2026-11-07): the same stricter limits.
                "chatgpt.com", "chat.openai.com", "claude.ai", "gemini.google.com",
                "copilot.microsoft.com", "perplexity.ai", "grok.com", "chat.deepseek.com",
                "poe.com", "duck.ai", "chat.mistral.ai", "huggingface.co")

OPENING = frozenset({"open_url", "navigate", "open_url_new_tab", "open_my_profile"})
_KIND = {
    "act_by_ref": "click", "click_visual_target": "click", "type": "type",
    "press_key": "key", "scroll": "scroll", "select_option": "select",
    "commit_action": "commit", "upload_image": "upload", "upload_file": "upload",
}
MIN_OPEN_GAP = 10.0               # seconds between two pages opened on social sites
HOURLY_OPEN_LIMIT = 30            # pages opened on social sites in any hour
LIGHT_OPEN_GAP = 3.0              # seconds between two pages opened on one other site
HOURLY_SITE_OPEN_LIMIT = 60       # pages opened on any ONE other site in an hour
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "[::1]")
_SITE_FRESH_S = 5.0               # how long a read of the address bar is trusted

_LOCK = threading.Lock()
_OPENS: deque = deque()           # monotonic times of social page opens
_SITE_OPENS: dict[str, deque] = {}
_STATE: dict[str, Any] = {"last_open": 0.0, "last_site": "", "host": "", "host_at": 0.0}

# A like button by its name, on the platforms' own pages (zh-TW and English): likes are
# counted against their own allowance.
LIKE_RE = re.compile(r"^(?:讚|按讚|說讚|收回讚|取消讚|喜歡|取消喜歡|愛心|like|unlike)$|說讚|按讚|收回讚|"
                     r"^(?:讚|like)\b|^對.{0,40}的(?:留言|回覆|貼文)(?:說讚|按讚)", re.I)

# A wait at least this long is said (the owner stopped jobs that were slow with no word
# why, 2026-11-14).
SAY_WHY_FROM_S = 4.0


def social_kind(kind: str, name: str) -> str:
    """'like' for a press of a like button, 'reply' for a press of the platform's send /
    post button; '' for everything else."""
    if kind == "commit":
        return "reply"
    if kind == "click" and LIKE_RE.search((name or "").strip()):
        return "like"
    return ""


def host_of(url: str) -> str:
    try:
        host = (urlparse(url if "//" in (url or "") else "https://" + (url or "")).hostname or "")
    except ValueError:
        return ""
    return host.lower().removeprefix("www.").removeprefix("m.")


def is_social(url_or_host: str) -> bool:
    host = host_of(url_or_host) if ("/" in (url_or_host or "") or ":" in (url_or_host or "")) \
        else (url_or_host or "").lower()
    return any(host == h or host.endswith("." + h) for h in SOCIAL_HOSTS)


def tier_of(host: str) -> str:
    """"social", "account" (any other web site) or "" (local, or no site known)."""
    h = (host or "").lower()
    if not h:
        return ""
    if is_social(h):
        return "social"
    if h in _LOCAL_HOSTS or h.endswith(".localhost") or h.endswith(".test") or "." not in h:
        return ""
    return "account"


def _site_limit_reached(site: str, now: float) -> Optional[dict]:
    opens = _SITE_OPENS.setdefault(site, deque())
    while opens and now - opens[0] > 3600:
        opens.popleft()
    if len(opens) < HOURLY_SITE_OPEN_LIMIT:
        return None
    wait_min = max(1, int((3600 - (now - opens[0])) / 60) + 1)
    return {"success": False, "error_type": "site_pace_limit",
            "error_message": (f"這一個小時在「{site}」已經開了 {len(opens)} 個頁面，到了我給自己訂的上限，"
                              f"大約 {wait_min} 分鐘後再繼續。已經做好的部分都保留著。"),
            "retry_after_min": wait_min}


def kind_of(action: str, payload: dict) -> str:
    if action in OPENING:
        return "open"
    if action == "act_by_ref" and (payload.get("act") == "fill" or payload.get("text") is not None):
        return "type"
    if action == "act_by_ref" and payload.get("act") == "select":
        return "select"
    return _KIND.get(action, "")


def _site_now(action: str, payload: dict, address: Callable[[], str], now: float) -> str:
    if action in OPENING:
        if action == "open_my_profile":
            return str(payload.get("platform") or "")
        return host_of(str(payload.get("url") or ""))
    if now - float(_STATE["host_at"]) > _SITE_FRESH_S:
        _STATE["host"] = host_of(address() or "")
        _STATE["host_at"] = now
    return str(_STATE["host"])


def _limit_reached(now: float) -> Optional[dict]:
    while _OPENS and now - _OPENS[0] > 3600:
        _OPENS.popleft()
    if len(_OPENS) < HOURLY_OPEN_LIMIT:
        return None
    wait_min = max(1, int((3600 - (now - _OPENS[0])) / 60) + 1)
    return {"success": False, "error_type": "social_pace_limit",
            "error_message": (f"這一個小時在社群網站上已經開了 {len(_OPENS)} 個頁面，到了使用頻率的上限，"
                              f"大約 {wait_min} 分鐘後再繼續。已經做好的部分都保留著。"),
            "retry_after_min": wait_min}


def _say_why(seconds: float) -> None:
    try:
        from app.agent import progress_bus

        progress_bus.report(f"這個網站有使用頻率上限，我照固定間隔操作，約 {int(round(seconds))} 秒後繼續")
    except Exception:  # noqa: BLE001 - progress must never break the action
        pass


def _wait_unless_stopped(seconds: float) -> bool:
    """Wait in short slices; True when the owner stopped the work meanwhile."""
    try:
        from app.agent import cancellation
    except Exception:  # noqa: BLE001
        cancellation = None
    end = time.monotonic() + seconds
    while True:
        left = end - time.monotonic()
        if left <= 0:
            return False
        if cancellation is not None:
            try:
                if cancellation.active_cancelled():
                    return True
            except Exception:  # noqa: BLE001
                pass
        time.sleep(min(0.25, left))


def before(action: str, payload: dict, *, address: Callable[[], str],
           name_of: Optional[Callable[[dict], str]] = None,
           sleep: Callable[[float], None] = time.sleep,
           clock: Callable[[], float] = time.monotonic) -> Optional[dict]:
    """Apply the rate limits before `action` when it acts on a web site.

    Returns a refusal (a limit reached) or None to go ahead, after any fixed minimum
    interval has passed. Never raises."""
    if not ENABLED:
        return None
    kind = kind_of(action, payload or {})
    if not kind:
        return None
    try:
        with _LOCK:
            now = clock()
            site = _site_now(action, payload or {}, address, now)
            platform_word = action == "open_my_profile" and site in (
                "facebook", "threads", "instagram", "x", "twitter")
            tier = "social" if platform_word else tier_of(site)
            if not tier:
                return None
            wait = 0.0
            if kind == "open":
                refusal = _limit_reached(now) if tier == "social" else _site_limit_reached(site, now)
                if refusal is not None:
                    logger.info("%s rate limit: hourly page limit reached on %s", tier, site)
                    return refusal
                if _STATE["last_open"] and (tier == "social" or _STATE["last_site"] == site):
                    gap = MIN_OPEN_GAP if tier == "social" else LIGHT_OPEN_GAP
                    wait = gap - (now - float(_STATE["last_open"]))
            act, platform = "", ""
            if tier == "social":
                name = ""
                if kind == "click" and name_of is not None:
                    try:
                        name = name_of(payload or {}) or ""
                    except Exception:  # noqa: BLE001
                        name = ""
                act = social_kind(kind, name)
        if act:
            # Likes and replies: the hour's and the day's allowance, then the fixed
            # minimum interval since the last one of the same kind (app/social/budget.py).
            from app.social import budget

            platform = budget.platform_of(site)
            refusal = budget.check(platform, act)
            if refusal is not None:
                logger.info("rate limit: %s allowance used up on %s", act, platform)
                return refusal
            wait = max(wait, budget.wait_before(platform, act))
        if wait > 0:
            if wait >= SAY_WHY_FROM_S:
                _say_why(wait)
            if sleep is time.sleep:
                if _wait_unless_stopped(wait):
                    return {"success": False, "error_type": "cancelled",
                            "error_message": "已經照你說的停下來了。"}
            else:
                sleep(wait)
        if act:
            from app.social import budget

            budget.note(platform, act)
        with _LOCK:
            done = clock()
            if kind == "open":
                _STATE["last_open"], _STATE["last_site"] = done, site
                if tier == "social":
                    _OPENS.append(done)
                else:
                    _SITE_OPENS.setdefault(site, deque()).append(done)
                _STATE["host"], _STATE["host_at"] = site, done
        if wait > 0:
            logger.info("%s rate limit: %s on %s waited %.1fs", tier, kind, site, wait)
        return None
    except Exception:  # noqa: BLE001 - limits must never break the action itself
        logger.exception("rate limit check failed; acting without it")
        return None


def reset() -> None:
    with _LOCK:
        _OPENS.clear()
        _SITE_OPENS.clear()
        _STATE.update({"last_open": 0.0, "last_site": "", "host": "", "host_at": 0.0})
