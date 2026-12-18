"""Replies to comments: drafted by the model, shown to the owner, approved with ONE yes.

The owner asked for 「讀新留言、草擬回覆，問你一次再送出」. Each reply is pressed with
the platform's own button, and every press of a send/publish button asks the owner -
so ten replies would have been ten questions. The yes to the list (asked through
`social_reply_plan`'s confirmation, naming every reply) is kept here as a local
authorization for exactly that many presses on that platform, for 30 minutes. Safety
reads it; the model cannot write it.
"""

from __future__ import annotations

import threading
import time
from typing import Any

WINDOW_S = 30 * 60
SUPPORTED = ("facebook", "threads", "instagram")     # where a list of replies can be approved
UNSUPPORTED = "reply_list_platform_unsupported"
_LOCK = threading.Lock()
_APPROVED: dict[str, dict[str, Any]] = {}
_NAMED: dict[str, dict[str, Any]] = {}              # conversation -> the account its question named
_WINDOW: dict[str, dict[str, Any]] = {}             # conversation -> the window its question was about


def unsupported_message(platform: str) -> str:
    """Why a list of replies cannot be approved for this platform - said BEFORE the owner is
    asked anything (P0c T1: on YouTube the question was asked, the yes approved nothing)."""
    from app.agent import site_catalog

    names = "、".join(site_catalog.PLATFORM_NAMES.get(p, p) for p in SUPPORTED)
    key = " ".join(str(platform or "").split())
    where = f"「{site_catalog.PLATFORM_NAMES.get(key.lower(), key)}」" if key else "沒有指定平台的"
    return (f"{where}回覆清單目前不支援：一次核准一批回覆只有 {names} 可以用。"
            "這次沒有問你，也沒有核准任何回覆；這個平台的回覆請一則一則來，每一則送出前我會問你。")


def note_named(conversation_id: str, platform: str, name: str) -> None:
    """The reply-list question for this conversation names this account."""
    if not conversation_id or not name:
        return
    with _LOCK:
        _NAMED[conversation_id] = {"platform": platform, "name": name, "until": time.time() + WINDOW_S}
        while len(_NAMED) > 200:
            _NAMED.pop(next(iter(_NAMED)))


def named_in_question(conversation_id: str, platform: str) -> str:
    """The account the question the owner just answered named ("" when there was none, it
    was for another platform, or it is too old). Every press is still checked against the
    page (action_authorization.revalidate): this only says whom the yes was for."""
    with _LOCK:
        entry = _NAMED.get(conversation_id or "")
        if not entry or entry.get("platform") != platform or time.time() > float(entry.get("until") or 0):
            return ""
        return str(entry.get("name") or "")


def note_window(conversation_id: str, platform: str, window: dict | None) -> None:
    """The window the reply-list question of this conversation was about (its whole
    identity), verified again when the owner answered (P0d L1.2, L2.3)."""
    if not conversation_id:
        return
    with _LOCK:
        if window:
            _WINDOW[conversation_id] = {"platform": platform, "window": dict(window), "until": time.time() + WINDOW_S}
            while len(_WINDOW) > 200:
                _WINDOW.pop(next(iter(_WINDOW)))
        else:
            _WINDOW.pop(conversation_id, None)


def window_in_question(conversation_id: str, platform: str):
    """That window's identity, or None when no question named one for this platform."""
    from app.browser.window_identity import WindowIdentity

    with _LOCK:
        entry = _WINDOW.get(conversation_id or "")
        if not entry or entry.get("platform") != platform or time.time() > float(entry.get("until") or 0):
            return None
        return WindowIdentity.from_dict(entry.get("window"))


def approve(conversation_id: str, platform: str, replies: list[dict[str, Any]], *,
            account: str = "", like: bool = False) -> dict[str, Any]:
    entry = {"platform": platform, "left": len(replies), "replies": list(replies),
             "until": time.time() + WINDOW_S, "account": account}
    with _LOCK:
        _APPROVED[conversation_id or ""] = entry
    # The same yes as a BOUND authorization: this account, exactly these texts, the window
    # the question was about. The press is checked against it (P0 audit, 2026-11-30);
    # without an account named there is none, and no reply is pressed.
    try:
        from app.browser import task_binding
        from app.safety import action_authorization as aa

        # The window the QUESTION was about, from the start - not 「whichever window the
        # first reply happens to be typed in」 (P0d L2.3). A task that asked with a window
        # bound and no question on record (the tool run directly) keeps its own.
        asked_in = window_in_question(conversation_id or "", platform)
        bound = task_binding.get(conversation_id or "")
        aa.grant_reply_list(conversation_id or "", platform, account,
                            [str(r.get("text") or "") for r in replies], like=like,
                            window=asked_in or (bound.identity if bound is not None else None))
        task_binding.mark_consequential(conversation_id or "", "reply_list")
    except Exception:  # noqa: BLE001 - no authorization: the presses are refused
        pass
    return entry


def account_for(platform: str, params: dict[str, Any]) -> dict[str, str]:
    """Which account these replies go out as: {name, message}. The page the owner named,
    else the one account they confirmed for the platform; with neither, the ONE account the
    page in front clearly shows. No name: the list is not offered for a yes."""
    from app.safety import action_authorization as aa

    explicit = None
    if str(params.get("as") or "") == "page" and str(params.get("page") or "").strip():
        explicit = {"name": str(params["page"]).strip(), "kind": "page"}
    try:
        from app.agent import turn_context

        said = turn_context.owner_text() or ""
    except Exception:  # noqa: BLE001
        said = ""
    who = aa.intended_account(platform, said, explicit)
    if who.get("name"):
        return {"name": str(who["name"]), "message": ""}
    try:
        from app.browser import runtime_router

        ctx = runtime_router.authorization_context()
        if ctx is not None and ctx.platform == platform:
            seen = ctx.account("")
            if seen.get("status") == "seen" and len(seen.get("seen") or []) == 1:
                return {"name": str(seen["seen"][0]), "message": ""}
    except Exception:  # noqa: BLE001
        pass
    name = aa.platform_name(platform)
    return {"name": "", "message": f"還不知道這些回覆要用你在 {name} 的哪個帳號送出。"
                                   f"請先告訴我帳號名稱（例如「我的 {name} 帳號是○○」），我再把清單給你確認。"}


# The sites a platform's replies are pressed on.
_HOSTS = {"facebook": ("facebook.com", "fb.com"), "threads": ("threads.net", "threads.com"),
          "instagram": ("instagram.com",)}


def _on_platform(platform: str, url: str) -> bool:
    from urllib.parse import urlparse

    host = (urlparse(url if "://" in url else "https://" + url).hostname or "").lower()
    return bool(host) and any(host == h or host.endswith("." + h) for h in _HOSTS.get(platform, ()))


def allows(conversation_id: str, page_url: str) -> bool:
    """Does an approved list cover a press on this page? Nothing is used up here: safety
    looks twice per call (the loop's pre-flight and the executor), and a look counted as
    a press left N approved replies covering only about N/2 (review, 2026-11-07). Only a
    page of the approved platform: a 發佈 on a new Facebook post was covered by a yes
    to Threads replies."""
    with _LOCK:
        entry = _APPROVED.get(conversation_id or "")
        if not entry or entry["left"] <= 0 or time.time() > entry["until"]:
            _APPROVED.pop(conversation_id or "", None)
            return False
        return _on_platform(str(entry.get("platform") or ""), page_url or "")


def spend(conversation_id: str) -> None:
    """One approved reply went out (a verified press)."""
    with _LOCK:
        entry = _APPROVED.get(conversation_id or "")
        if entry:
            entry["left"] -= 1
            if entry["left"] <= 0:
                _APPROVED.pop(conversation_id or "", None)


def pending(conversation_id: str) -> dict[str, Any] | None:
    with _LOCK:
        entry = _APPROVED.get(conversation_id or "")
        if entry and entry["left"] > 0 and time.time() <= entry["until"]:
            return dict(entry)
        return None


_LINK_RE = None


def problems(replies: list[dict[str, Any]]) -> list[str]:
    """What makes a list of replies bulk / spam-like: the same words to several people,
    links, or more than the hour's allowance at once. No bulk engagement spam - said back
    to the model before the owner is asked."""
    import re

    global _LINK_RE
    if _LINK_RE is None:
        _LINK_RE = re.compile(r"https?://|www\.|\.com\b|\.tw\b|line\.me|lin\.ee", re.I)
    out = []
    texts = [re.sub(r"\W+", "", str(r.get("text") or "")) for r in replies]
    seen: dict = {}
    for i, t in enumerate(texts):
        key = re.sub(r"^[^，,]{0,6}[，,]?", "", t)[:30] if len(t) > 8 else t
        if key and key in seen:
            out.append(f"第 {seen[key] + 1} 則和第 {i + 1} 則回覆幾乎一樣")
        seen.setdefault(key, i)
    if any(_LINK_RE.search(str(r.get("text") or "")) for r in replies):
        out.append("回覆裡有網址或連結")
    from app.social import budget

    if len(replies) > budget.LIMITS["reply"][0]:
        out.append(f"一次 {len(replies)} 則超過一小時能回的 {budget.LIMITS['reply'][0]} 則")
    return out


def summary(platform_name: str, replies: list[dict[str, Any]]) -> str:
    shown = []
    for r in replies[:6]:
        to = str(r.get("to") or "").strip()
        text = str(r.get("text") or "").strip()
        shown.append((f"回 {to}：" if to else "回覆：") + (text[:40] + ("…" if len(text) > 40 else "")))
    more = f"；另外 {len(replies) - 6} 則" if len(replies) > 6 else ""
    return f"在{platform_name}送出 {len(replies)} 則留言回覆：" + "；".join(shown) + more


def notes_for_model(platform_name: str, replies: list[dict[str, Any]], like: bool = False) -> str:
    lines = [f"使用者已同意在{platform_name}送出下面這 {len(replies)} 則回覆（只有這些，照原文）："]
    for i, r in enumerate(replies, 1):
        where = str(r.get("where") or "").strip()
        lines.append(f"{i}. 回 {r.get('to') or '那則留言'}：{r.get('text')}" + (f"（在 {where}）" if where else ""))
    lines.append("一則一則做：打開那則留言所在的貼文或通知，"
                 + ("先按那則留言的「讚」，" if like else "")
                 + "在那則留言的「回覆」框打上這段文字，用 browser_commit_action 按送出（已授權，不會再問），"
                 "確認回覆出現了再做下一則。系統會照平台的使用頻率上限固定間隔，不要用別的方法加快；"
                 "如果系統說這個小時或今天的量到了，就停下來，告訴使用者做了幾則、剩下的什麼時候可以繼續。")
    return "\n".join(lines)
