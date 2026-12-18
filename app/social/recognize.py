"""Read-only recognition of a social platform's screen (M9-C, owner 2026-11-16).

Given what the screen shows - the controls Windows UI Automation reads (role, name,
position), the page text, and/or the lines Windows' own OCR reads from a screenshot -
say WHAT is on it, and nothing else: which platform, which account is signed in, where
the navigation, the composer entry, the media entry and the publish button are, whether
a group lets this account post, which step of a multi-step composer is open, and whether
a sign-in wall, a security check, an account warning or an unexpected dialog is there.

It never acts. Its answer ends in a decision:
  "ok"    the screen is recognised, the account is the expected one, nothing in the way;
  "hold"  anything else - unknown or changed interface, two identities, a wall, a
          warning, an unknown dialog. A hold names its reasons; the next step is the
          owner's, never a guess and never a click.

Reuses what 小言 already has (no second vision framework):
  app/agent/session_readiness.detect_page_blockers   sign-in / CAPTCHA / 2FA
  app/browser/checkpoint_detector.detect              security checks
  app/social/account_guard.warning_in                 account warnings
  app/browser/obstruction_detector.detect             cookie / consent / modal popups
  app/social/visible_publisher                        identity lines, mock-site words
  app/browser/page_privacy.redact                     masking before anything is stored

The words real platforms use (`PLATFORMS`) are what is publicly known and what 小言 read
on the owner's screen during the read-only check of 2026-11-19 (CLAUDE.md); they are
DATA, expected to drift, and are NOT verified on live pages in this milestone - an
interface that does not match them is held, not guessed.
"""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlparse

HOSTS = {
    "facebook": ("facebook.com", "fb.com", "m.facebook.com"),
    "instagram": ("instagram.com",),
    "threads": ("threads.com", "threads.net"),
}
_LOCAL = ("127.0.0.1", "localhost", "::1")

# What each platform's interface calls things (zh-TW / English). Expected words, data.
PLATFORMS: dict[str, dict[str, tuple[str, ...]]] = {
    "facebook": {
        "brand": ("facebook", "臉書"),
        "nav": ("首頁", "動態消息", "社團", "粉絲專頁", "marketplace", "影片", "通知", "messenger", "選單",
                "你的個人檔案", "home", "groups", "pages", "notifications", "menu", "watch"),
        "entry": ("在想些什麼", "撰寫貼文", "撰寫內容", "寫點什麼", "建立貼文", "建立公開貼文", "what's on your mind",
                  "write something", "create post"),
        "box": ("在想些什麼", "撰寫貼文", "撰寫內容", "寫點什麼", "建立公開貼文", "what's on your mind", "write something"),
        "media": ("相片／影片", "相片/影片", "相片", "照片", "photo/video", "photo"),
        "publish": ("發佈", "發布", "post"),
        "next": ("下一步", "next"),
        "switch": ("切換身分", "切換個人檔案", "切換為", "switch profile", "switch to"),
    },
    "instagram": {
        "brand": ("instagram",),
        "nav": ("首頁", "搜尋", "探索", "reels", "訊息", "通知", "建立", "個人檔案", "更多", "home", "search",
                "explore", "messages", "notifications", "create", "profile"),
        "entry": ("建立新貼文", "新貼文", "建立", "create", "new post"),
        "box": ("說明文字", "caption"),
        "media": ("從電腦選擇", "select from computer"),
        "publish": ("分享", "share"),
        "next": ("下一步", "next"),
        "switch": ("切換帳號", "switch accounts"),
    },
    "threads": {
        "brand": ("threads",),
        "nav": ("首頁", "搜尋", "動態", "活動", "個人檔案", "為你推薦", "追蹤中", "home", "search", "activity",
                "profile", "for you", "following"),
        "entry": ("有什麼新鮮事", "新串文", "建立", "start a thread", "what's new", "create"),
        "box": ("有什麼新鮮事", "新串文", "start a thread", "what's new"),
        "media": ("附加媒體", "附加", "attach media", "attach"),
        "publish": ("發佈", "發布", "post"),
        "next": (),
        "switch": ("切換帳號", "switch accounts"),
    },
}

# How a page says who is signed in / who will post. Each pattern yields one name.
_IDENTITY_TEXT_RES = (
    re.compile(r"以「([^」]{1,60})」(?:的)?身[分份](?:發佈|發布|發文|留言|分享|建立)"),
    # The same statement written without brackets: 「以 林小雨 身分發佈」 (benchmark v1,
    # 2026-11-21: a page header and a composer each named who posts, and only the
    # bracketed one was read, so the contradiction went unseen).
    re.compile(r"以\s*([^\s「」，,。\n][^「」，,。\n]{0,38}?)\s*(?:的)?身[分份](?:發佈|發布|發文|留言|分享|建立)"),
    re.compile(r"目前身[分份][:：]\s*([^\n]{1,60})"),
    re.compile(r"(?:發佈|發布|發文)身[分份][:：]\s*([^\n]{1,60})"),
    re.compile(r"[Pp]osting as\s+([^\n]{1,60})"),
)
_IDENTITY_CONTROL_RES = (
    re.compile(r"在想些什麼[，,]\s*([^？?\n]{1,30})[？?]"),                 # FB composer entry
    # The real zh-TW Facebook writes the name FIRST: 「王小明，在想些什麼？」 (first real
    # observation, 2026-11-17 - the entry was found but the identity read as unknown).
    re.compile(r"^\s*([^\s，,？?\n]{1,30})[，,]\s*在想些什麼[？?]?\s*$"),
    re.compile(r"[Ww]hat's on your mind,\s*([^?\n]{1,30})\?"),
    re.compile(r"^以\s*([^\s].{0,40}?)\s*身[分份]$"),
)
# An avatar names whoever wrote something on the screen - the owner's own avatar in the
# navigation, but also every author in the feed. Weak: it may CONFIRM the expected
# account, never contradict a strong sign by itself.
_AVATAR_RES = (re.compile(r"^([^\s的]{1,40})的(?:大頭貼照|個人檔案相片)$"),
               re.compile(r"^([^\s']{1,40})'s profile picture$"),
               # Threads writes its own nav avatar as 「Threads 用戶大頭貼照 <handle> <display name>…」
               # (first real Threads composer look, 2026-11-18): the handle after the label.
               re.compile(r"用戶大頭貼照\s+([A-Za-z0-9._]{1,40})(?![A-Za-z0-9._])"))
_THREADS_AVATAR_RE = re.compile(
    r"用戶大頭貼照\s+([A-Za-z0-9._]{1,40})\s+(.{1,40}?)\s*(?:載入中[.…]*)?$")
# A control that IS somebody's picture carries their names (handle, display name) - never
# stored as written (the Threads nav avatar put the account's display name in the record).
_AVATAR_LABEL_RE = re.compile(r"大頭貼照|個人檔案相片|profile picture", re.I)
_GROUP = {
    "not_member": re.compile(r"加入社團|join group", re.I),
    "posting_closed": re.compile(r"只有管理員(?:可以|才能)(?:發佈|發文)|管理員(?:已)?關閉(?:了)?(?:發佈|發文)|"
                                 r"only admins can post", re.I),
    "needs_approval": re.compile(r"(?:貼文|發文)(?:須|需要|將)(?:經過?|由)?(?:社團)?管理員(?:審核|核准)|待審核|"
                                 r"等待(?:社團)?管理員(?:審核|核准)|pending (?:admin )?approval", re.I),
    "rules": re.compile(r"社團規則|group rules", re.I),
}
_AGREE_RE = re.compile(r"同意|接受|agree|accept", re.I)
_RULES_RE = re.compile(r"規則|條款|政策|守則|rules|terms|guidelines|policy", re.I)
_IG_STAGES = (("caption", re.compile(r"撰寫說明文字|write a caption", re.I)),
              ("edit", re.compile(r"(?:^|\n)\s*編輯\s*(?:\n|$)|濾鏡|filters|adjustments", re.I)),
              ("crop", re.compile(r"(?:^|\n)\s*裁切\s*(?:\n|$)|(?:^|\n)\s*crop\s*(?:\n|$)", re.I)),
              ("select_media", re.compile(r"從電腦選擇|將相片和影片拖曳到這裡|drag photos and videos here", re.I)))
# Chrome hands a web page's dialog to UIA as a 「window」 inside the page's document
# (measured 2026-11-17); the recognizer reads page elements only, never the browser frame.
_DIALOG_ROLES = ("dialog", "alertdialog", "window")
_PRESSABLE = ("button", "menuitem", "link", "tab")
_FIELD = ("edit", "textbox", "document")
# Controls that are never a composer entry to open, whatever else they say.
# 「建立」 is Instagram's / Threads' entry word, so their sign-in page's 「建立新帳號」 read as a
# composer entry (first real Instagram observation, 2026-11-18): making an account, a page
# or a group, and signing in, are never a composer entry either.
_NEVER_PROBE_RE = re.compile(r"發佈|發布|分享|傳送|送出|讚|喜歡|追蹤|留言|回覆|刪除|檢舉|封鎖|post|share|send|"
                             r"like|follow|comment|reply|delete|report|block|submit|"
                             r"帳號|帳戶|註冊|登入|登出|社團|粉絲專頁|account|sign ?up|log ?in|log ?out", re.I)

# A control that LOOKS AT a picture, or a picture's own description, is not where media is
# added: a public page's 「查看所有相片」, 「查看個人檔案封面相片」 and 「未提供相片說明。」
# were listed as media entries (first real look at someone else's page, 2026-11-18).
# A link to a policy is never a place to add media: Threads' feed (2026-11-18) links
# 「《Threads 附加隱私政策》」, and 附加 ("attach") read it as one.
_A_POLICY_RE = re.compile(r"政策|條款|規範|聲明|使用規則|\bpolicy\b|\bterms\b|\bnotice\b", re.I)
# Threads' composer offers 「附加文字」 (a longer text attachment) beside 「附加影音內容」:
# attaching words is not adding media.
_CREATE_MENU_WORDS = ("貼文", "post", "新貼文")
_CREATE_MENU_ALL = _CREATE_MENU_WORDS + ("直播視訊", "直播", "廣告", "live video", "live", "ad", "ads", "ai")
def _menu_word(name: str) -> str:
    """The create-menu word a control is named, also when the label is written twice
    (Instagram / Threads name controls 「首頁 首頁」: icon label + text)."""
    parts = [p for p in re.split(r"\s+", (name or "").strip()) if p]
    if parts and len({_norm(p) for p in parts}) == 1 and _is(parts[0], _CREATE_MENU_ALL):
        return parts[0]
    return ""


_NOT_MEDIA_RE = re.compile(r"附加文字|attach text", re.I)
_VIEWS_A_PICTURE_RE = re.compile(r"查看|瀏覽|說明|可能是|封面|\bview\b|\bsee\b|description|cover", re.I)

OK, HOLD = "ok", "hold"


def _norm(text: str) -> str:
    return re.sub(r"[\s：:…\.。？?！!「」『』（）()]+", "", text or "").lower()


def _has(name: str, words) -> bool:
    """A Chinese word anywhere in the name; an English word only as a whole word - the
    Threads feed (2026-11-18) listed an account named 「…home」 as navigation."""
    low = (name or "").lower()
    for w in words:
        w = w.lower()
        if re.fullmatch(r"[a-z0-9 ]+", w):
            if re.search(r"(?<![a-z0-9._])" + re.escape(w) + r"(?![a-z0-9._])", low):
                return True
        elif w in low:
            return True
    return False


def _is(name: str, words) -> bool:
    n = _norm(name)
    return bool(n) and any(n == _norm(w) for w in words)


def host_of(url: str) -> str:
    try:
        return (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def platform_of_host(host: str) -> str:
    for platform, hosts in HOSTS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return platform
    return ""


def is_local(url: str) -> bool:
    h = host_of(url)
    return h in _LOCAL or h.endswith(".localhost") or h.endswith(".test")


def _elements(obs: dict) -> list[dict]:
    out = []
    for e in obs.get("elements") or []:
        if isinstance(e, dict):
            out.append({"role": str(e.get("role") or "").lower(), "name": str(e.get("name") or e.get("label") or ""),
                        "bounds": e.get("bounds"), "ref": e.get("ref")})
    return out


# What Windows OCR does to a screen's words (measured, 2026-11-16): a space between every
# two Chinese characters (taken out by ocr.join_cjk), and a capital I read as l (「lnstagram」).
_OCR_WORDS = {"lnstagram": "Instagram", "Faceb00k": "Facebook", "Thread5": "Threads"}


def ocr_clean(line: str) -> str:
    from app.media import ocr

    line = ocr.join_cjk(line)               # one rule with the OCR reader itself
    for wrong, right in _OCR_WORDS.items():
        line = re.sub(rf"\b{re.escape(wrong)}\b", right, line)
    return re.sub(r"(?<=[一-鿿])\s*\?$", "？", line)


def _all_text(obs: dict, els: list[dict]) -> str:
    parts = [str(obs.get("title") or ""), str(obs.get("text") or ""),
             "\n".join(ocr_clean(x) for x in obs.get("ocr_lines") or [])]
    return "\n".join(p for p in parts if p)


def _distinctive(platform: str) -> tuple[str, ...]:
    """The platform's entry / media / navigation words that no other platform's list holds."""
    own = {x.lower() for k in ("entry", "media", "nav") for x in PLATFORMS[platform][k]}
    others = {x.lower() for p, w in PLATFORMS.items() if p != platform
              for k in ("entry", "media", "nav", "box", "publish", "next", "switch") for x in w[k]}
    return tuple(sorted(own - others))


def _platform(obs: dict, els: list[dict], text: str) -> dict[str, Any]:
    host = host_of(str(obs.get("url") or ""))
    by_host = platform_of_host(host)
    names = " ".join(e["name"] for e in els)
    pool = (text + "\n" + names).lower()
    scores = {}
    for platform, w in PLATFORMS.items():
        # A word every platform uses (首頁 / 搜尋 / 個人檔案 / 建立 / home…) says nothing about
        # WHICH platform this is; counted, it tipped a real Threads page (which also names
        # Instagram) to 「Instagram」 - first real Threads observation, 2026-11-18.
        score = sum(2 for b in w["brand"] if b in pool) + sum(
            1 for x in _distinctive(platform) if x in pool)
        scores[platform] = score
    by_cues = max(scores, key=scores.get) if any(scores.values()) else ""
    second = sorted(scores.values(), reverse=True)[1] if len(scores) > 1 else 0
    clear = bool(by_cues) and scores[by_cues] >= 3 and scores[by_cues] >= second + 2
    return {"host": host, "by_host": by_host, "by_cues": by_cues if clear else "", "scores": scores,
            "local": is_local(str(obs.get("url") or ""))}


def composer_entry_names(els: list[dict]) -> list[str]:
    """Who the composer entry says will post, one per entry found: a control that can be
    pressed whose WHOLE name is the entry - 「○○，在想些什麼？」 / 「在想些什麼，○○？」 /
    「What's on your mind, ○○?」 (the same forms as `_IDENTITY_CONTROL_RES`; the name-first one
    was read on a real profile, 2026-11-17). The same words inside a post, a comment or a
    heading are not the entry and are not counted."""
    out: list[str] = []
    for e in els or []:
        if not isinstance(e, dict) or str(e.get("role") or "").lower() not in _PRESSABLE:
            continue
        name = " ".join(str(e.get("name") or "").split())
        for rx in _IDENTITY_CONTROL_RES[:3]:
            m = rx.search(name)
            if m and m.group(0).strip() == name:
                out.append(m.group(1).strip())
                break
    return out


def posting_identity_names(els: list[dict]) -> list[str]:
    """Names the page gives as WHO acts here (「以○○身分」, 「以○○身分發佈／留言」, 「目前身分：○○」,
    「Posting as ○○」), from controls of any kind: a Page identity or a switch on the page."""
    return [c["name"] for c in posting_identity_controls(els)]


_SWITCH_WORD_RE = re.compile(r"切換|改用|switch", re.I)
_USE_OF_VERB = (("留言", "comment"), ("分享", "share"), ("建立", "create"), ("發佈", "post"), ("發布", "post"),
                ("發文", "post"))


def posting_identity_controls(els: list[dict]) -> list[dict[str, Any]]:
    """The controls `posting_identity_names` reads, each with what it is for (diagnosis, 2026-12-05:
    the live /me read found two and nothing said what they were). Per control: the name it gives,
    its role, `use` (comment / post / share / create / current / acting), `whole` (the phrase is the
    control's whole name, not words inside a longer one) and `switch` (the name offers to switch).
    A name here is never evidence of the signed-in account by itself; callers keep counts only."""
    out: list[dict[str, Any]] = []
    rxs = (_IDENTITY_CONTROL_RES[3], *_IDENTITY_TEXT_RES)
    for e in els or []:
        if not isinstance(e, dict):
            continue
        name = " ".join(str(e.get("name") or "").split())
        for i, rx in enumerate(rxs):
            m = rx.search(name)
            if not m:
                continue
            said = m.group(0)
            if i == 0:
                use = "acting"
            elif i == 3:
                use = "current"
            elif i in (4, 5):
                use = "post"
            else:
                use = next((u for v, u in _USE_OF_VERB if said.endswith(v)), "post")   # the verb ends the phrase
            out.append({"name": m.group(1).strip(), "role": str(e.get("role") or "").lower() or "unknown",
                        "use": use, "whole": said.strip() == name, "switch": bool(_SWITCH_WORD_RE.search(name))})
            break
    return out


_BARE_COMPOSER_RE = re.compile(r"^\s*(?:在想些什麼|有什麼新鮮事|[Ww]hat's on your mind)[？?]?\s*$")


def bare_composer_entries(els: list[dict]) -> int:
    """Pressable controls whose whole name is a composer entry that names NOBODY (「在想些什麼？」).
    Diagnosis only: it says a composer is there but not whose."""
    return sum(1 for e in els or [] if isinstance(e, dict)
               and str(e.get("role") or "").lower() in _PRESSABLE
               and _BARE_COMPOSER_RE.match(" ".join(str(e.get("name") or "").split())))


def switch_controls(els: list[dict]) -> int:
    """Pressable controls that offer to switch who acts (切換 / 改用 / switch). Diagnosis only."""
    return sum(1 for e in els or [] if isinstance(e, dict)
               and str(e.get("role") or "").lower() in _PRESSABLE
               and _SWITCH_WORD_RE.search(str(e.get("name") or "")))


# ── a Page's own page: which view is it, by its structure (2026-12-09) ─────────────────────
# Two read-only looks at a real Page (the owner's own test Page, one in each identity) found
# NO control that names who acts: the composer entry is just 「在想些什麼？」. What differs is
# the structure:
#   acting as the Page     - a composer entry, no control offering to switch, no 追蹤 / 發訊息
#   acting as the person   - no composer entry, controls offering to switch and/or 追蹤 / 發訊息
# A CANDIDATE rule from one Page, one look each. It lets a look say which view it sees; it is
# never a named identity: not enough for an unattended post, a binding or a resume.
PAGE_VIEW_RULE = "candidate_from_one_real_page_2026_12_09"
_VISITOR_BUTTON_RE = re.compile(r"^(?:追蹤|追蹤中|已追蹤|發送訊息|發訊息|傳送訊息|follow|following|message)$", re.I)
_SHORT_CONTROL = 30                  # a longer name is a post's words, not a control of the Page


def page_view(els: list[dict], *, on_own_address: bool) -> dict[str, Any]:
    """Pure. On a Page's own address: does the screen look like acting AS the Page, or like a
    person looking at it? {view: page | person | unclear, why, counts}. Off the Page's own
    address nothing is concluded - a home feed has a composer in every identity."""
    short = [e for e in els or [] if isinstance(e, dict) and str(e.get("role") or "").lower() in _PRESSABLE
             and 0 < len(" ".join(str(e.get("name") or "").split())) <= _SHORT_CONTROL]
    composer = bare_composer_entries(short) + len(composer_entry_names(short))
    switches = switch_controls(short)
    visitor = sum(1 for e in short if _VISITOR_BUTTON_RE.match(" ".join(str(e.get("name") or "").split())))
    counts = {"composer_entries": composer, "switch_controls": switches, "visitor_buttons": visitor}
    if not on_own_address:
        view, why = "unclear", "not_on_the_destinations_own_address"
    elif composer and not switches and not visitor:
        view, why = "page", "composer_entry_and_no_switch_or_visitor_buttons"
    elif not composer and (switches or visitor):
        view, why = "person", "switch_or_visitor_buttons_and_no_composer_entry"
    elif composer:
        view, why = "unclear", "composer_entry_beside_switch_or_visitor_buttons"
    else:
        view, why = "unclear", "no_sign_either_way"
    return {"view": view, "why": why, **counts, "on_own_address": bool(on_own_address), "rule": PAGE_VIEW_RULE}


def _on_own_address(url: str, expected: dict) -> bool:
    """Is the screen's address the destination's own page? With an address given: that very
    page. Without one: an address that names ONE page (or a local test page)."""
    from app.social import observation_record

    now = observation_record.page_ref(str(url or ""), keep_address=True)
    want = str(expected.get("address") or "")
    if want:
        ref = observation_record.page_ref(want, keep_address=True)
        a, b = str(now.get("address") or ""), str(ref.get("address") or "")
        if a and b:
            return a.replace("://www.", "://", 1) == b.replace("://www.", "://", 1)
        bare = str(url or "")
        bare = bare if "://" in bare else "http://" + bare           # the address bar hides http://
        return bool(is_local(bare)) and _normal_local(bare) == _normal_local(want)
    return bool(now.get("identifies_one_page")) or is_local(url)


def _normal_local(url: str) -> str:
    """A local address as compared: no fragment, no query, no trailing slash - and no scheme,
    which Chrome's address bar leaves out for http (「127.0.0.1:13553/d/fb-page」, 2026-12-13:
    a local test page read as 「another address」 than the one approved)."""
    u = str(url or "").split("#")[0].split("?")[0].rstrip("/")
    return re.sub(r"^https?://", "", u, flags=re.I)


def _identities(els: list[dict], text: str) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for e in els:
        for rx in _IDENTITY_CONTROL_RES:
            m = rx.search(e["name"].strip())
            if m:
                found.append({"name": m.group(1).strip(), "source": "control", "from": e["name"][:60]})
        for rx in _AVATAR_RES:
            m = rx.search(e["name"].strip())
            if m:
                found.append({"name": m.group(1).strip(), "source": "avatar", "from": e["name"][:60]})
        # The Threads label carries the display name after the handle too; an owner may
        # know the account by that name (「森林改造計畫」) rather than its handle.
        m = _THREADS_AVATAR_RE.search(e["name"].strip())
        if m and m.group(2).strip():
            found.append({"name": m.group(2).strip(), "source": "avatar", "from": e["name"][:60]})
    for rx in _IDENTITY_TEXT_RES:
        for m in rx.finditer(text or ""):
            found.append({"name": m.group(1).strip(), "source": "text", "from": m.group(0)[:60]})
    return found


# An account name followed by a role or description in brackets, at the END of what the screen
# shows: 「周曉雯（管理委員）」 is the account 周曉雯 with the role 管理委員 (M10-A, 2026-11-24).
_ROLE_RE = re.compile(r"^(?P<base>.+?)\s*[（(](?P<role>[^（）()]{1,20})[）)]\s*$")


def split_role(name: str) -> tuple[str, str]:
    """(account name, role) when the name ends with a bracketed role, else (name, "")."""
    m = _ROLE_RE.match(str(name or "").strip())
    return (m.group("base").strip(), m.group("role").strip()) if m else (str(name or "").strip(), "")


def _same_person(name: str, aliases: list[str]) -> bool:
    """The same account: the same name exactly (spacing / punctuation aside), or exactly that
    name followed by a bracketed role on the screen. Never a similarity: 周曉雯2 or 周曉 is not
    周曉雯, and an expected name that itself carries a role must match with that role."""
    n = _norm(name)
    if not n:
        return False
    base, role = split_role(name)
    for a in aliases:
        if not a:
            continue
        if n == _norm(a):
            return True
        if role and not split_role(a)[1] and _norm(base) == _norm(a):
            return True
    return False


def _dialogs(els: list[dict], words: dict, text: str) -> list[dict[str, str]]:
    out = []
    for e in els:
        if e["role"] not in _DIALOG_ROLES:
            continue
        name = e["name"]
        if _has(name, words.get("entry", ())) or _has(name, ("建立貼文", "建立新貼文", "新串文", "create post",
                                                               "new post", "new thread")):
            kind = "composer"
        elif _AGREE_RE.search(name) and _RULES_RE.search(name) or _RULES_RE.search(name):
            kind = "rules"
        else:
            kind = "unknown"
        entry = {"name": name[:60], "kind": kind, "role": e["role"], "size": _size_of(e.get("bounds"))}
        inside = _inside(e, els)
        if kind == "unknown" and not name.strip() and any(
                o["role"] in _PRESSABLE and words and (_is(o["name"], words.get("publish", ()))
                                                       or _is_media(o["name"], words)) for o in inside):
            # Threads' composer (2026-11-18) is an unnamed window holding 「發佈」 and its
            # 「附加影音內容」: known by what is in it, since it carries no name.
            entry["kind"] = "composer"
        if inside and not name.strip():
            # Only the KINDS of control inside, never their names (a feed's words are not kept).
            entry["inside_roles"] = sorted({o["role"] for o in inside})[:12]
        out.append(entry)
    return out


def _box(bounds):
    try:
        if isinstance(bounds, dict):
            left = float(bounds.get("left", bounds.get("x", 0)))
            top = float(bounds.get("top", bounds.get("y", 0)))
            right = float(bounds.get("right", left + float(bounds.get("width") or 0)))
            bottom = float(bounds.get("bottom", top + float(bounds.get("height") or 0)))
        else:
            left, top, right, bottom = (float(v) for v in bounds)
        return (left, top, right, bottom) if right > left and bottom > top else None
    except (TypeError, ValueError, KeyError, IndexError):
        return None


def _inside(dialog: dict, els: list[dict]) -> list[dict]:
    """The controls whose middle lies within the dialog's box (none when it has no box)."""
    b = _box(dialog.get("bounds"))
    if not b:
        return []
    out = []
    for o in els:
        if o is dialog:
            continue
        ob = _box(o.get("bounds"))
        if ob and b[0] <= (ob[0] + ob[2]) / 2 <= b[2] and b[1] <= (ob[1] + ob[3]) / 2 <= b[3]:
            out.append(o)
    return out


def _is_media(name: str, words: dict) -> bool:
    return (_has(name, words.get("media", ())) and not _VIEWS_A_PICTURE_RE.search(name)
            and not _A_POLICY_RE.search(name) and not _NOT_MEDIA_RE.search(name))


def _size_of(bounds) -> str:
    """How big a dialog is on screen, kept so an unnamed one can be told apart later (the
    first real Threads look held on an unnamed 「window」 nobody could name)."""
    try:
        if isinstance(bounds, dict):
            w = float(bounds.get("width") or (bounds["right"] - bounds["left"]))
            h = float(bounds.get("height") or (bounds["bottom"] - bounds["top"]))
        else:
            left, top, right, bottom = (float(v) for v in bounds)
            w, h = right - left, bottom - top
        return f"{int(w)}x{int(h)}"
    except (TypeError, ValueError, KeyError, IndexError):
        return ""


def identity_status(els: list[dict], text: str, expected: str = "", aliases=()) -> dict[str, Any]:
    """Who the screen says is signed in / will post, judged against who it should be. ONE
    rule for the recognizer and the visible publisher (M9-D). Statuses:
      ok            a strong sign names the expected account (or one of the owner's aliases)
      weak_ok       no strong sign; the expected account's avatar is on screen
      mismatch      one strong sign names another account (the page may offer a switch)
      conflict      strong signs name two different accounts (e.g. one inside a feed post)
      unknown       nothing says who it is (other people's avatars do not count)
    Strong: the composer's 「在想些什麼，○○？」, 「以…身分」, 「目前身分：」. Weak: avatars -
    a feed shows every author's, so they only ever confirm."""
    els = [{"role": str(e.get("role") or "").lower(), "name": str(e.get("name") or e.get("label") or "")}
           for e in els or [] if isinstance(e, dict)]
    found = _identities(els, text)
    avatars = [i["name"] for i in found if i["source"] == "avatar"]
    distinct: list[str] = []
    for i in found:
        if i["source"] != "avatar" and not any(_norm(i["name"]) == _norm(d) for d in distinct):
            distinct.append(i["name"])
    names = [n for n in [expected, *aliases] if n]
    sources = sorted({i["source"] for i in found})
    if not names:
        status = "conflict" if len(distinct) > 1 else "unknown" if not distinct else "seen"
        return {"status": status, "seen": distinct, "other": [], "sources": sources}
    mine = [d for d in distinct if _same_person(d, names)]
    others = [d for d in distinct if not _same_person(d, names)]
    if others and (mine or len(others) > 1):
        status = "conflict"
    elif others:
        status = "mismatch"
    elif mine:
        status = "ok"
    elif any(_same_person(a, names) for a in avatars):
        status, mine = "weak_ok", [a for a in avatars if _same_person(a, names)][:1]
    else:
        # Avatars only CONFIRM (owner, 2026-11-18): a feed shows every author's, so other
        # people's avatars are not another account signed in - they say nothing about who
        # is. Read as 「wrong account」 they withdrew the owner's own identity confirmation
        # on every Threads feed (first real Threads observation).
        status = "unknown"
    return {"status": status, "seen": (mine + others) if status != "weak_ok" else mine, "other": others,
            "sources": sources, "roles": [r for r in (split_role(m)[1] for m in mine) if r]}


_SIGN_IN_OFFER_RE = re.compile(
    r"(?:使用|以|用)\s*(?:Instagram|IG|Facebook|臉書|Google|Apple)\s*(?:帳號|帳戶)?\s*(?:繼續|登入)"
    r"|以\s*\S{1,40}\s*的?身分繼續"
    r"|(?:continue|log ?in|sign ?in) with (?:instagram|facebook|google|apple)|continue as\b", re.I)


def _sign_in_offer(els: list[dict], text: str) -> bool:
    return bool(_SIGN_IN_OFFER_RE.search(text) or any(_SIGN_IN_OFFER_RE.search(e["name"]) for e in els))


def recognize(obs: dict, expected: Optional[dict] = None) -> dict[str, Any]:
    """What the screen shows. `obs`: {url?, title?, elements?, text?, ocr_lines?, source}.
    `expected`: {platform, kind, identity, identity_aliases?, group_name?}. Pure."""
    from app.agent import session_readiness
    from app.browser import checkpoint_detector, obstruction_detector
    from app.social import account_guard

    expected = expected or {}
    els = _elements(obs)
    text = _all_text(obs, els)
    holds: list[str] = []
    result: dict[str, Any] = {"source": obs.get("source") or ("uia" if els else "screenshot")}

    # 1. what is the owner's to handle: walls, checks, warnings
    blockers = session_readiness.detect_page_blockers(
        [{"role": e["role"], "name": e["name"]} for e in els]
        or [{"role": "text", "name": line} for line in text.splitlines() if line.strip()])
    if not els and re.search(r"密碼|password", text, re.I) and re.search(r"登入|log in|sign in", text, re.I):
        blockers["login_required"] = True          # a screenshot of a sign-in page has no roles
    check = checkpoint_detector.detect(url=str(obs.get("url") or ""), text=text)
    warning = account_guard.warning_in(text)
    challenges = [k for k, v in blockers.items() if v]
    # An offer to sign in through another account (Threads, signed out, 2026-11-18: an
    # unnamed window 「使用 Instagram 繼續」 holding that account's avatar) is a sign-in wall.
    offer = _sign_in_offer(els, text)
    if offer and "login_required" not in challenges:
        challenges.append("login_required")
    if check.get("checkpoint") and not challenges:
        challenges.append("login_required" if str(check.get("marker") or "").startswith("/login")
                          else "security_check")
    result["challenges"] = challenges
    result["account_warning"] = warning
    if challenges:
        holds.append("needs_owner:" + ",".join(challenges))
    if warning:
        holds.append("account_warning")
    obstruction = obstruction_detector.detect([{"role": e["role"], "label": e["name"]} for e in els]) if els else {}
    if obstruction.get("present") and obstruction.get("blocking") and obstruction.get("obstructions"):
        result["obstruction"] = obstruction.get("obstructions") or []
        holds.append("blocking_popup:" + ",".join(map(str, obstruction.get("obstructions") or [])))

    # 2. which platform
    plat = _platform(obs, els, text)
    platform = plat["by_host"] or plat["by_cues"]
    if plat["by_host"] and plat["by_cues"] and plat["by_cues"] != plat["by_host"]:
        holds.append("platform_mismatch")
    if not platform and plat["local"] and expected.get("platform"):
        # A local test page (the mock site) stands in for the platform it is set up as;
        # a real site is known by its own address, never by what it is expected to be.
        platform = str(expected["platform"])
        plat["assumed_for_local_page"] = True
    result["platform"] = platform
    result["platform_evidence"] = plat
    if not platform and not challenges:
        holds.append("unknown_platform")
    if expected.get("platform") and platform and platform != expected["platform"]:
        holds.append("wrong_platform")
    words = PLATFORMS.get(platform or str(expected.get("platform") or "")) or {}

    # 3. who is signed in / who will post
    aliases = [str(a) for a in expected.get("identity_aliases") or []]
    ident = identity_status(els, text, str(expected.get("identity") or ""), aliases)
    if offer and ident["status"] == "weak_ok":
        # The avatar belongs to the offer to sign in, not to a signed-in account.
        ident = {**ident, "status": "unknown"}
    result["identity"] = {"seen": ident["seen"], "matches_expected": ident["status"] in ("ok", "weak_ok")
                          if expected.get("identity") else None, "sources": ident["sources"]}
    if ident["status"] == "weak_ok":
        # An avatar only: enough to look on, never enough for a press nobody watches.
        result["identity"]["weak"] = True
    result["identity"]["enough_for_unattended_post"] = ident["status"] == "ok"
    reason = {"conflict": "identity_conflict", "mismatch": "wrong_account", "wrong_account": "wrong_account",
              "unknown": "identity_unknown" if expected.get("identity") else ""}.get(ident["status"], "")
    if (reason == "identity_unknown" and str(expected.get("kind") or "") == "page" and platform == "facebook"
            and not challenges and not offer):
        # Nothing names who acts (a real Page's composer entry is just 「在想些什麼？」): the
        # screen's structure says which view this is. Never more than a weak identity.
        view = page_view(els, on_own_address=_on_own_address(str(obs.get("url") or ""), expected))
        result["identity"]["structure"] = view
        if view["view"] == "page":
            result["identity"].update(matches_expected=True, weak=True, by_structure=True,
                                      sources=sorted({*ident["sources"], "structure"}))
            reason = ""
        elif view["view"] == "person":
            reason = "acting_as_person"
    if reason:
        holds.append(reason)

    # 4. what is on the page (identified only - nothing here is ever pressed by this module)
    pressable = [e for e in els if e["role"] in _PRESSABLE]
    result["navigation"] = sorted({e["name"] for e in pressable if words and _has(e["name"], words["nav"])
                                   and not _has(e["name"], words["entry"])})[:12]
    result["composer_entries"] = [e["name"] for e in pressable if words and _has(e["name"], words["entry"])
                                  and not _NEVER_PROBE_RE.search(e["name"])][:5]
    result["composer_box"] = [e["name"] for e in els if e["role"] in _FIELD and words and _has(e["name"], words["box"])][:3]
    # A tab of the page (a Page's 「相片」 tab - on a real Page it is a link INSIDE a tab item of
    # the same name, second real look 2026-12-09) shows pictures; it is not where one is added.
    tab_names = {_norm(e["name"]) for e in els if e["role"] in ("tab", "tabitem") and e["name"].strip()}
    result["media_entries"] = [e["name"] for e in pressable if words and e["role"] not in ("tab", "tabitem")
                               and _norm(e["name"]) not in tab_names and _is_media(e["name"], words)][:5]
    result["publish_controls"] = [e["name"] for e in pressable if words and _is(e["name"], words["publish"])][:5]
    # Chrome hands one web dialog to UIA twice (the dialog and the 「window」 holding it):
    # the real composer of 2026-11-18 was listed as 「建立貼文」 two times.
    dialogs = list({(d.get("kind"), d.get("name")): d for d in _dialogs(els, words, text)}.values())
    result["dialogs"] = dialogs
    if not result["composer_box"]:
        # Threads' box (2026-11-18) is an `edit` inside the unnamed composer window whose
        # label is none of the box words: a text field inside a known composer IS its box.
        for e in els:
            if e["role"] in _DIALOG_ROLES and any(d["kind"] == "composer" and d["size"] == _size_of(e.get("bounds"))
                                                  and d["name"] == e["name"][:60] for d in dialogs):
                result["composer_box"] = [o["name"] or "（發文框）" for o in _inside(e, els) if o["role"] in _FIELD][:3]
                if result["composer_box"]:
                    break
    if offer:
        for d in dialogs:
            if d["kind"] == "unknown" and not d.get("name"):
                d["kind"] = "sign_in_offer"
    if any(d["kind"] == "unknown" for d in dialogs):
        holds.append("unexpected_dialog")
    if any(e["role"] in ("checkbox", "button") and _AGREE_RE.search(e["name"]) and _RULES_RE.search(e["name"])
           for e in els) or (not els and _AGREE_RE.search(text) and _RULES_RE.search(text) and "社團" in text):
        result["agreement_on_screen"] = True
        holds.append("agreement_needed")

    # 5. groups: may this account post here?
    if str(expected.get("kind") or "") == "group" or (platform == "facebook" and _GROUP["rules"].search(text)
                                                      and not expected.get("kind")):
        state = "unknown"
        names = " ".join(e["name"] for e in els) + "\n" + text
        if _GROUP["not_member"].search(names):
            state = "not_member"
        elif _GROUP["posting_closed"].search(names):
            state = "posting_closed"
        elif result.get("agreement_on_screen"):
            state = "rules_to_agree"
        elif result["composer_entries"] or result["composer_box"]:
            state = "needs_approval" if _GROUP["needs_approval"].search(names) else "can_post"
        result["group_posting"] = state
        if state in ("unknown", "not_member", "posting_closed"):
            holds.append(f"group_{state}")
        if expected.get("group_name") and _norm(str(expected["group_name"])) not in _norm(text + " ".join(
                e["name"] for e in els)):
            holds.append("wrong_group")

    # 6. which step of a multi-step composer
    # A create menu (Instagram's 「新貼文」 opens 貼文／直播… first) is listed by its short
    # item names only; a feed's words never are (menu items, ≤20 characters).
    menu = [e["name"] for e in els if e["role"] in ("menuitem", "option") and 0 < len(e["name"].strip()) <= 20]
    if not menu:
        # Instagram's 「建立」 opens 貼文／直播視訊／廣告 as plain links (owner's look,
        # 2026-11-18), not menu items: two or more of those names together are the menu.
        kinds = [_menu_word(e["name"]) for e in els
                 if e["role"] in ("link", "button", "menuitem", "option") and _menu_word(e["name"])]
        if len(set(kinds)) >= 2 and any(_is(n, _CREATE_MENU_WORDS) for n in kinds):
            menu = kinds
    result["menu_items"] = list(dict.fromkeys(menu))[:8]
    # How short controls naming a kind of post appear (role + name, ≤12 characters, those
    # words only): kept so a menu that is still not recognised can be seen in the record.
    result["menu_candidates"] = list(dict.fromkeys(
        f"{e['role']}:{e['name'].strip()}" for e in els
        if 0 < len(e["name"].strip()) <= 12 and re.search(r"貼文|直播|廣告|\bpost\b|\blive\b", e["name"], re.I)))[:10]
    stage = ""
    if any(_is(n, _CREATE_MENU_WORDS) for n in result["menu_items"]):
        stage = "choose_kind"
    elif platform == "instagram" or expected.get("platform") == "instagram":
        for name, rx in _IG_STAGES:
            if rx.search(text + "\n" + "\n".join(e["name"] for e in els)):
                stage = name
                break
    elif result["composer_box"] or any(d["kind"] == "composer" for d in dialogs):
        # An open composer window counts even when its box was not read (Threads' box has
        # no name): so a composer that did not close after Esc is still seen.
        stage = "compose"
    result["composer_stage"] = stage

    # 7. kind of page and whether it is recognised at all
    if challenges:
        kind = "security_check" if "security_check" in challenges else "sign_in_wall"
    elif stage or result["composer_box"]:
        kind = "composer"
    elif result["composer_entries"] or result["navigation"]:
        kind = "feed_or_profile"
    else:
        kind = "unknown"
    result["page_kind"] = kind
    if kind == "unknown" and platform and not challenges:
        holds.append("interface_unrecognized")

    result["hold_reasons"] = list(dict.fromkeys(holds))
    result["decision"] = HOLD if holds else OK
    result["next_safe_step"] = ("hold_for_owner" if holds else "observe_only")
    return result


# ── what may be stored ───────────────────────────────────────────────────────────
def _mask_name(name: str) -> str:
    name = str(name or "")
    return name[:1] + "＊" * max(1, min(6, len(name) - 1)) if name else ""


def redacted(result: dict, names: list[str] | tuple[str, ...] = ()) -> dict[str, Any]:
    """The recognition as it may be stored or reported: names masked, no page text, no
    raw control list. Screenshots are never part of it. `names`: the names the owner gave
    for this destination - masked too, even when the page was not read as naming them (the
    first real observation stored 「王小明，在想些什麼？」 whole, 2026-11-17)."""
    from app.browser import page_privacy

    result = {**result, "_also_mask": [str(n) for n in names or () if str(n or "").strip()]}
    out = {k: v for k, v in result.items() if k not in ("platform_evidence", "_also_mask")}
    ident = dict(result.get("identity") or {})
    ident["seen"] = [_mask_name(n) for n in ident.get("seen") or []]
    out["identity"] = ident
    if "platform_evidence" in result:
        out["platform_evidence"] = {k: result["platform_evidence"].get(k) for k in ("by_host", "by_cues", "local")}
    for key in ("navigation", "composer_entries", "composer_box", "media_entries", "publish_controls", "menu_items",
                "menu_candidates"):
        out[key] = ["（大頭貼）" if _AVATAR_LABEL_RE.search(str(x)) else
                    page_privacy.redact(_strip_names(str(x), result))[0] for x in result.get(key) or []]
    out["dialogs"] = [{"kind": d.get("kind"), "role": d.get("role"), "size": d.get("size"),
                       "name": page_privacy.redact(_strip_names(str(d.get("name")), result))[0],
                       **({"inside_roles": list(d["inside_roles"])} if d.get("inside_roles") else {})}
                      for d in result.get("dialogs") or []]
    if result.get("account_warning"):
        out["account_warning"] = page_privacy.redact(str(result["account_warning"]))[0]
    return out


def _strip_names(text: str, result: dict) -> str:
    names = list((result.get("identity") or {}).get("seen") or []) + list(result.get("_also_mask") or [])
    for n in sorted({str(n).strip() for n in names if str(n or "").strip()}, key=len, reverse=True):
        # However the screen spaces it: a Page the owner wrote 「好宅AI日常」 is shown
        # 「好宅 AI 日常」 (the second real Page look, 2026-12-09, stored the spaced name whole).
        chars = [re.escape(c) for c in n if not c.isspace()]
        if not chars:
            continue
        text = re.sub(r"\s*".join(chars), lambda _m, n=n: _mask_name(n), text, flags=re.I)
    return text
