"""Open one of the owner's platform pages in their Chrome and read what it says.

The pages that list notifications, the owner's pages, or their own posts move their
buttons around; what they SAY is stable enough to read. Each reader opens the address,
reads the page text through the one browser runtime (accessibility only, nothing sent
anywhere by this step), and leaves the interpreting to small, honest parsers.
"""

from __future__ import annotations

import re
from typing import Any

# Where each platform shows the owner what happened and who they are. Data, not flow:
# a site that moves its pages is one line here.
INBOX = {"facebook": "https://www.facebook.com/notifications",
         "threads": "https://www.threads.com/activity",
         "instagram": "https://www.instagram.com/notifications/"}
OWN_PAGES = {"facebook": "https://www.facebook.com/pages/?category=your_pages"}
# Where the signed-in account is named on the page itself (the feed's composer, 「○○，在想些
# 什麼？」): the Pages list does not say who is signed in (live run, 2026-12-04).
SAYS_WHO = {"facebook": "https://www.facebook.com/me"}     # the signed-in account's own profile
OWN_PROFILE = {"facebook": "https://www.facebook.com/me",
               "threads": "https://www.threads.com/",
               "instagram": "https://www.instagram.com/"}


# Measured on the owner's Facebook / Threads / Instagram (2026-11-05): the page TEXT holds
# little (a pages list read 4 lines, a profile its first post only) - names, counts and
# comments are the names of links, list items and buttons, and a profile shows its
# posts only as it is scrolled. Each notification also appears three times (the item,
# its link, its 「標示為已讀」 button).
_CHROME_NAMES = re.compile(r"^(?:首頁|Reel|朋友|Marketplace|遊戲|Facebook|Messenger|搜尋.*|Threads|Instagram|"
                           r"帳號.*|你的個人檔案|通知.*|全部|未讀|更多|讚|傳達心情|留言……|分享|轉發|"
                           r"管理.*通知設定|編輯通知設定|探索.*|為你推薦|追蹤對方|追蹤|顯示更多|"
                           r"個人檔案 個人檔案|訊息 訊息|搜尋 搜尋|通知 動態|直欄.*|新串文|.{0,1})$")
_EMOJI_SPACE_RE = re.compile(r"[^\w\u4e00-\u9fff]+")


def _key(line: str) -> str:
    t = re.sub(r"^(?:未讀|標示為已讀，?)\s*", "", line)
    return _EMOJI_SPACE_RE.sub("", t)[:90]


def _lines(text: str, names: list[str]) -> list[str]:
    out, seen = [], set()
    for raw in list((text or "").splitlines()) + list(names or []):
        line = " ".join(str(raw).split())
        if not line or line.startswith("標示為已讀") or _CHROME_NAMES.match(line):
            continue
        k = _key(line)
        if not k or k in seen:
            continue
        seen.add(k)
        out.append(re.sub(r"^未讀\s*", "", line))
    return out


def read_here(*, scrolls: int = 0, max_chars: int = 30000) -> dict[str, Any]:
    """Read the page in front: its text and the names of its controls, scrolling
    `scrolls` screens further for pages that load as they are scrolled."""
    import time

    from app.browser import runtime_router

    text_parts: list[str] = []
    names: list[str] = []
    title = url = ""
    for i in range(scrolls + 1):
        read = runtime_router.execute("read_page", {"max_chars": max_chars}, timeout=30)
        if read.get("success"):
            text_parts.append(str(read.get("text") or ""))
            title, url = read.get("title") or title, read.get("url") or url
        snap = runtime_router.execute("snapshot", {}, timeout=40)
        if snap.get("success"):
            names += [c["name"] for c in runtime_router.page_controls() if c.get("name")]
        if i < scrolls:
            runtime_router.execute("scroll", {"direction": "down", "times": 3}, timeout=15)
            time.sleep(2.5)
    lines = _lines("\n".join(text_parts), names)
    if not lines:
        return {"ok": False, "reason": "no_page_text"}
    text = "\n".join(lines)
    if signed_out(text):
        return {"ok": False, "reason": "login_required", "text": ""}
    # The controls alone, in screen order: a list (the owner's pages) is read from these.
    # Joined after the page text, the 「你管理的粉絲專頁」 heading (the text's last line)
    # was followed by the menu button 「Facebook 功能表」, which was taken for a page.
    return {"ok": True, "text": text, "lines": lines, "controls": _lines("", names),
            "url": url, "title": title}


# Threads and Instagram keep the owner's own profile behind a link the page itself names
# 「個人檔案」 (measured 2026-11-05); 小言's generic 「open my profile」 needed a look at
# the screen and did not find it there.
_PROFILE_LINK_RE = re.compile(r"^(?:個人檔案(?: 個人檔案)?|Profile(?: Profile)?|你的個人檔案)$", re.I)


def open_own_profile(home_url: str) -> bool:
    """Open the platform's home, then the link the page calls 「個人檔案」."""
    import time

    from app.browser import runtime_router

    if not runtime_router.execute("open_url", {"url": home_url}, timeout=30).get("success"):
        return False
    link, snap = None, {}
    for wait in (5.0, 3.0, 4.0):          # the page fills in after the first paint
        time.sleep(wait)
        snap = runtime_router.execute("snapshot", {}, timeout=40)
        if not snap.get("success"):
            continue
        link = next((c for c in runtime_router.page_controls()
                     if c.get("role") in ("link", "button")
                     and _PROFILE_LINK_RE.match(str(c.get("name") or "").strip())), None)
        if link is not None:
            break
    if link is None:
        return False
    clicked = runtime_router.execute("act_by_ref", {"act": "click", "target_ref": link["ref"],
                                                    "revision": snap.get("revision")}, timeout=40)
    time.sleep(4.0)
    return bool(clicked.get("success"))


def current_address() -> str:
    """What the address bar of the window 小言 works in shows."""
    from app.browser import runtime_router

    return runtime_router.current_address()


_HANDLE_RE = re.compile(r"threads\.(?:com|net)/@([A-Za-z0-9._]{1,40})", re.I)


def own_handle() -> str:
    """The signed-in person's handle: Threads profiles live at /@handle, and a Threads
    account IS the person's Instagram account, so the same handle opens both. Learned once
    from the Threads profile and kept; never typed in by 小言."""
    from app.social import identity

    known = identity.known_handle()
    if known:
        return known
    if not open_own_profile(OWN_PROFILE["threads"]):
        return ""
    m = _HANDLE_RE.search(current_address())
    if not m:
        return ""
    identity.remember_handle(m.group(1))
    return m.group(1)


def open_and_read(url: str, *, wait_s: float = 6.0, scrolls: int = 0, max_chars: int = 30000,
                  same_tab: bool = False) -> dict[str, Any]:
    """{ok, text, lines, url, title} or {ok: False, reason}. Never claims a page it did not read.
    `same_tab`: go there in the tab in front instead of opening one."""
    import time

    from app.browser import runtime_router

    opened = runtime_router.execute("open_url", {"url": url, **({"same_tab": True} if same_tab else {})},
                                    timeout=30)
    if not opened.get("success"):
        return {"ok": False, "reason": opened.get("error_type") or opened.get("error") or "open_failed"}
    time.sleep(wait_s)                    # these pages fill in after the first paint
    return read_here(scrolls=scrolls, max_chars=max_chars)


_SIGN_IN_RE = re.compile(r"忘記密碼|建立新帳號|使用手機|登入你的帳號|登入以|Forgot password|Create new account|"
                         r"Log in to|Sign up|Continue with", re.I)


def signed_out(text: str) -> bool:
    """A sign-in page: its words, and too little else on it to be the owner's feed."""
    t = text or ""
    return bool(_SIGN_IN_RE.search(t)) and len(t) < 2500


# ── notifications → comments ────────────────────────────────────────────────────
_COMMENT_RE = re.compile(r"留言|回覆|回應|提及|標註|tagged|mentioned|commented|replied|comment|reply", re.I)
_NOISE_RE = re.compile(r"^(?:通知|全部|未讀|較早|今天|昨天|新通知|查看全部|標示為已讀|Notifications?|All|Unread|"
                       r"Earlier|New|Today|Yesterday)$", re.I)
_AGO_RE = re.compile(r"(?:大約\s*)?\d+\s*(?:分鐘|小時|天|週|秒)前?|\b\d+\s*[mhdw]\b|剛剛")


def comments_from(text: str, *, limit: int = 20) -> list[dict[str, str]]:
    """Lines that SAY someone commented or replied (「王小明在你的貼文留言：…」), judged on
    the words before the quoted post - a group post that merely contains 留言 is not
    one. Threads shows a reply as its bare text; the model reads those from the lines."""
    out: list[dict[str, str]] = []
    seen = set()
    for raw in (text or "").splitlines():
        line = " ".join(raw.split())
        lead = re.split(r"[：:「\"“]", line, maxsplit=1)[0]
        if len(line) < 6 or _NOISE_RE.match(line) or not _COMMENT_RE.search(lead):
            continue
        key = _key(_AGO_RE.sub("", line))
        if key in seen:
            continue
        seen.add(key)
        when = _AGO_RE.search(line)
        out.append({"line": line[:240], "ago": when.group(0) if when else ""})
        if len(out) >= limit:
            break
    return out


# ── the owner's pages ─────────────────────────────────────────────────────────────
_PAGE_LINE_NOISE_RE = re.compile(r"^(?:你的粉絲專頁|粉絲專頁|建立新的粉絲專頁|建立粉絲專頁|探索|邀請|查看|"
                                 r"Meta Business Suite|Your Pages|Pages|Create new Page|Discover|Liked Pages|"
                                 r"追蹤|按讚|分享|發佈|廣告|設定|動態|洞察報告)$", re.I)


_PAGES_HEAD_RE = re.compile(r"^(?:你管理的粉絲專頁|你的粉絲專頁|Pages you manage|Your Pages)$", re.I)
_PAGES_END_RE = re.compile(r"^(?:建立粉絲專頁|建立新的粉絲專頁|Create new Page|Meta Business Suite|探索|Discover|"
                           r"Followed Pages|追蹤的粉絲專頁|邀請.*|Invites.*)$", re.I)


def page_names_from(text: str, *, limit: int = 20) -> list[str]:
    """Names listed under the 「你管理的粉絲專頁」 heading of the owner's own pages list,
    up to the page's own buttons. Measured on the owner's account (2026-11-05): with no
    page managed, the heading is followed straight by 「建立粉絲專頁」 - an empty list, not
    the page's section titles taken for page names."""
    names: list[str] = []
    inside = False
    for raw in (text or "").splitlines():
        line = " ".join(raw.split())
        if _PAGES_HEAD_RE.match(line):
            inside = True
            continue
        if not inside:
            continue
        if _PAGES_END_RE.match(line):
            break
        if not (2 <= len(line) <= 60) or _PAGE_LINE_NOISE_RE.match(line):
            continue
        if re.search(r"\d+\s*(?:則|個|位|次|人|%)|通知|訊息|建議|按讚的|追蹤者|管理|立即|開始|試用|頁首|首頁內容", line):
            continue
        if line not in names:
            names.append(line)
        if len(names) >= limit:
            break
    return names


# ── how posts did ────────────────────────────────────────────────────────────────
_NUM = r"(\d[\d,.]*\s*(?:萬|千|K|k|M)?)"
_STAT_RES = {
    "likes": re.compile(_NUM + r"\s*(?:個讚|人按讚|讚|likes?|個心情)|(?:讚|心情|likes?)[:：]\s*" + _NUM + r"\s*人?", re.I),
    "comments": re.compile(_NUM + r"\s*(?:則留言|留言|則回覆|回覆|comments?|replies)|(?:留言|回覆|comments?)[:：]\s*" + _NUM,
                           re.I),
    "shares": re.compile(_NUM + r"\s*(?:次分享|分享|shares?|reposts?|轉發)|(?:分享|shares?)[:：]\s*" + _NUM, re.I),
    "views": re.compile(_NUM + r"\s*(?:次(?:最近)?瀏覽(?:次數)?|次觀看|觀看次數|觀看|views?|plays?|瀏覽)"
                        r"|(?:觀看|views?)[:：]\s*" + _NUM, re.I),
    # Threads shows 「124位粉絲」 on the profile (measured 2026-11-05).
    "followers": re.compile(_NUM + r"\s*(?:位粉絲|名粉絲|粉絲|followers?)", re.I),
}


def number(s: str) -> int:
    s = (s or "").replace(",", "").strip()
    m = re.match(r"([\d.]+)\s*(萬|千|K|k|M)?", s)
    if not m:
        return 0
    v = float(m.group(1))
    return int(v * {"萬": 10000, "千": 1000, "K": 1000, "k": 1000, "M": 1_000_000}.get(m.group(2) or "", 1))


def stats_from(text: str) -> dict[str, Any]:
    """Every count the page shows, added up, and how many lines carried one. The page
    is the owner's own; what is read is what anyone visiting it sees."""
    totals = {k: 0 for k in _STAT_RES}
    found = 0
    for raw in (text or "").splitlines():
        line = " ".join(raw.split())
        hit = False
        for key, rx in _STAT_RES.items():
            for m in rx.finditer(line):
                totals[key] += number(next(g for g in m.groups() if g))
                hit = True
        found += 1 if hit else 0
    return {"totals": totals, "lines_with_counts": found}
