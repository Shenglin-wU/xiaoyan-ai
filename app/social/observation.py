"""Read-only observation of a social platform's screen, behind the owner's checkpoint (M9-C).

What a session does - nothing more:
  open    the destination's address in a browser window of the session's OWN, with a
          browser profile of its own (no saved sign-ins, cookies or sessions of the
          owner's; whoever signs in there does it by hand);
  look    read the screen: the controls Windows UI Automation exposes (the whole read,
          not the capped groups), the page text, and Windows' own OCR of a screenshot of
          that window only; then `recognize` says what it is;
  (only at the level the owner chose) open the composer and look, then close it with
          Escape and check it closed - no typing, no file, no 下一步, no publish.

Every tool call goes through `ReadOnlyGuard`: reading tools pass; opening an address
passes only for the approved host; a click passes only on the one composer entry the
recognizer found (never a publish / share / like / follow / comment / send control);
a key passes only if it is Escape. Anything else raises `ActionRefused` and the session
holds. A recognition that is not sure (decision "hold") stops the session where it is.

The checkpoint (`grant`): one destination, one session, a few minutes, at a chosen level,
with the owner's acknowledgements, given by the owner. Real (non-local) sites also need
`XIAOYAN_REAL_OBSERVATION=1` - off by default, and off in this milestone: the owner has
not yet allowed any real-platform observation (2026-11-16).

Stop and resume: a stop is honoured between steps; the session keeps what it found and
`resume` goes on (in a new window) while the consent is still valid.

What is stored: the steps, and `recognize.redacted` findings - names masked, no page
text, no control list. A real site's screenshot is read in memory and deleted at once;
only a local test page's screenshots are kept.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Optional

from app.social import recognize

logger = logging.getLogger(__name__)

REAL_ENV = "XIAOYAN_REAL_OBSERVATION"
READ_ATTEMPTS = 5          # reads of one look until the page has settled
READ_GAP_S = 2.0
MIN_CONTROLS = 15
LEVELS = {
    "look": "只看畫面（開頁、讀取畫面），不點任何東西",
    "look_and_open_composer": "看畫面，並打開發文框看一眼後按 Esc 關掉（入口先跳出選單的，例如 IG，再按一下選單裡的「貼文」；"
                              "不打字、不選檔、不按下一步或發佈）",
    "fill_draft": "打開發文框，確認是這個粉專的身分後，把你寫在這裡的那段文字填進去一次就停；"
                  "不按發佈、不選檔、不按發文框裡的任何東西，文字留在發文框裡",
    "fill_and_continue": "像「填文字」一樣填好、核對過之後，再按一次發文框裡的「繼續」，只看下一頁就停；"
                         "不按發佈、不按下一頁上的任何東西，草稿留在那一頁由你處理",
}
STEPS = {
    "look": ["open", "look"],
    "look_and_open_composer": ["open", "look", "open_composer", "look_composer", "close_composer", "look_after_close"],
    "fill_draft": ["open", "look", "open_composer", "look_composer", "fill", "look_filled"],
    "fill_and_continue": ["open", "look", "open_composer", "look_composer", "fill", "look_filled",
                          "continue", "look_after_continue"],
}
REQUIRED_ACKS = {
    "test_account": "這是測試帳號，不是我的主要帳號",
    "owner_present": "我人在電腦前，可以隨時接手或喊停",
    "sign_in_by_owner": "需要登入時由我本人在小言開的視窗裡登入，小言不輸入任何帳號密碼",
    "no_actions": "我了解這次只看不做：不發文、不留言、不按讚、不追蹤、不分享、不傳訊息",
    "can_stop": "我了解可以隨時按停止，小言會停在原地",
}
MAX_MINUTES = 30

# ── the owner's OWN personal account, read only (2026-12-04) ──────────────────────
# The consent above is for a test account and says so (「這是測試帳號」). Looking at the
# owner's own Pages list or the Page-creation form is the owner's personal account, so it
# gets a consent of its own - never the test one with a box ticked falsely. It is narrower:
# only the pages named here, word for word; only looking (no click, no key); at most 15
# minutes; and it cannot authorize anything else (creating a Page, editing the profile,
# posting, uploading, changing a setting) - those are never steps of a session.
TEST, PERSONAL = "test", "owner_personal"
PERSONAL_PAGES = {
    "facebook": {
        "https://www.facebook.com/pages/?category=your_pages": {
            "purpose": "managed_pages",
            "what": "確認目前登入的帳號，以及這個帳號管理中的粉絲專頁清單（包含有沒有列出指定的粉專）"},
        "https://www.facebook.com/pages/creation/": {
            "purpose": "creation_form",
            "what": "看「建立粉絲專頁」表單的結構：欄位標籤、哪些必填、類別欄的型態、建立鈕的名稱與目前身分；不填、不選、不送出"},
    },
}
PERSONAL_ACKS = {
    "own_personal_account": "這是我本人的個人帳號，我授權小言這一次只看下面指定的頁面",
    "read_only_only": "這份同意只能看：不能建立粉專、不能改個人檔案、不能發文、不能上傳、不能改任何設定",
    "owner_present": REQUIRED_ACKS["owner_present"],
    "sign_in_by_owner": REQUIRED_ACKS["sign_in_by_owner"],
    "no_actions": REQUIRED_ACKS["no_actions"],
    "can_stop": REQUIRED_ACKS["can_stop"],
}
PERSONAL_MAX_MINUTES = 15
PERSONAL_RETAINED = ("只留在這台電腦：帳號是否相符（名字遮蔽）、管理中的粉專名稱、表單欄位的標籤與性質、"
                     "已選定的項目、建立鈕的名稱。不留：動態牆內容、其他人的名字、欄位裡的值、截圖（只在本機讀字，讀完即刪）")
PERSONAL_STOP_WHEN = (
    "看不出登入的是哪個帳號，或畫面上的帳號不是你寫的那一個",
    "視窗不是小言自己開的那一個",
    "出現登入、驗證碼、兩步驟驗證或帳號警告",
    "頁面不是同意的那個網址",
    "同意過期、被你收回，或你按了停止",
)
PERSONAL_MAY_NOT = ("建立粉絲專頁", "修改個人檔案", "發文", "上傳", "修改設定", "點擊任何按鈕", "打字", "切換身分")

# Where a personal-account look happens (2026-12-04, owner: 「我的主要 Chrome 已經登入
# Facebook，不需要重新登入」): in 小言's own observation profile, or in the tab the OWNER
# opened in their own signed-in Chrome and put in front. In the owner's tab nothing is opened,
# switched, moved or sized; the window is the one P0d/P0e choose from the screen, the tab is
# the one selected in it, and both - with the address - are checked again before every read.
OWN_PROFILE, OWNER_TAB = "own_profile", "owner_tab"
OWNER_TAB_STEPS = ["check_tab", "look"]
# The owner presses 「開始」 on 小言's own page, so that page is in front at that moment: the
# session waits this long for the owner to put the approved page in front (it only reads
# which tab is selected and its address, compares, and keeps neither).
OWNER_TAB_WAIT_S = 60.0
OWNER_TAB_POLL_S = 2.0

# ── a Page the owner made with their OWN personal account (2026-12-09) ─────────────
# Owner: 「用個人帳號、只讀我開的分頁」 - the owner's test Page was made with the personal
# account, and the rule 「no personal account」 is lifted by the owner for exactly this:
#   * only in the tab the OWNER opened in their own Chrome and put in front - 小言 opens
#     no page, no window, no browser profile;
#   * only that one Page (its own address: a numeric id or a user name);
#   * only looking - the guard allows reading and nothing else, no key, no click, no scroll;
#   * at most 15 minutes, its own acknowledgements, used once.
# Nothing else about a personal account changes: the two PERSONAL_PAGES stay what they were.
OWNED_PAGE = "owned_page"
OWNED_PAGE_KINDS = ("numeric_id", "username")
PERSONAL_PAGE_ACKS = {
    **PERSONAL_ACKS,
    "own_page_own_tab": "這個粉專是我自己的；我自己在平常的 Chrome 打開它並放在最前面，小言只讀這一個分頁、不打開任何網頁",
}
# The owner's next step (2026-12-09: 「允許開發文框看」): on their own Page, in their own tab,
# 小言 may press the composer entry ONCE, read what opens, and press Esc. Nothing is typed,
# no file is chosen, nothing in the composer is pressed. Its own acknowledgement.
OWNER_TAB_COMPOSER_STEPS = ["check_tab", "look", "open_composer", "look_composer", "close_composer", "look_after_close"]
PERSONAL_PAGE_COMPOSER_ACKS = {
    **PERSONAL_PAGE_ACKS,
    "open_composer_once": "我同意小言在我的粉專上點一下發文入口、讀完就按 Esc 關掉；不打字、不選檔、不按發佈或發文框裡的任何東西",
}
PERSONAL_COMPOSER_MAY_NOT = ("建立粉絲專頁", "修改個人檔案", "發文", "上傳", "修改設定", "打字", "切換身分",
                             "點擊發文入口以外的任何東西", "按發文框裡的任何按鈕")
# 「只填文字、不發布」 (2026-12-09): after the composer is opened and the screen is VERIFIED to be
# the bound Page acting as the Page (page_composer.identity), the owner's own words from the
# consent are put into the composer's one field, once. Then it stops: nothing in the composer
# is pressed, and after typing no key at all (Esc on a composer that holds text asks about
# discarding it - that is the owner's to answer). The text stays in the composer.
OWNER_TAB_FILL_STEPS = ["check_tab", "look", "open_composer", "look_composer", "fill", "look_filled"]
FILL_ACK = {"fill_draft_once": "我同意小言把我寫在這張表單的那段文字填進發文框一次；填完就停，不按發佈，"
                               "文字會留在發文框裡，由我自己決定要關掉還是發佈"}
PERSONAL_PAGE_FILL_ACKS = {**PERSONAL_PAGE_COMPOSER_ACKS, **FILL_ACK}
TEST_FILL_ACKS = {**REQUIRED_ACKS, **FILL_ACK}
# Step 3 (2026-12-13): after the fill is read back exactly and the screen is still the verified
# Page, ONE press on the composer's button named exactly 「繼續／下一步」, then the next page is
# read and nothing more is pressed. Its own acknowledgement on top of the fill's.
OWNER_TAB_CONTINUE_STEPS = [*OWNER_TAB_FILL_STEPS, "continue", "look_after_continue"]
CONTINUE_ACK = {"press_continue_once": "我同意小言在文字填好、身分核對過之後，按一次發文框裡名稱就是「繼續」或「下一步」"
                                       "的按鈕，然後只看下一頁、停在那裡；不按發佈、不按下一頁的任何東西，草稿由我自己處理"}
PERSONAL_PAGE_CONTINUE_ACKS = {**PERSONAL_PAGE_FILL_ACKS, **CONTINUE_ACK}
TEST_CONTINUE_ACKS = {**TEST_FILL_ACKS, **CONTINUE_ACK}
FILL_LEVELS = ("fill_draft", "fill_and_continue")
# Facebook's own limit for one post (the figure every guide cites; Meta publishes none -
# 2026-12-13, owner: 「要跟 Facebook 對齊」). Facebook sets no line limit; this one only keeps a
# pasted file from passing for a post.
DRAFT_MAX_CHARS = 63206
DRAFT_MAX_LINES = 5000
COMPOSER_LEVELS = ("look_and_open_composer", "fill_draft", "fill_and_continue")
LEVEL_NAMES = {"look": "只看畫面", "look_and_open_composer": "打開發文框看一眼", "fill_draft": "填文字、不發布",
               "fill_and_continue": "填文字、按一次繼續、不發布"}


def normal_draft(text: str) -> str:
    """The draft as it will be typed: line ends written one way (a textarea may send CR LF)."""
    return str(text or "").replace(chr(13) + chr(10), chr(10)).replace(chr(13), chr(10))


def draft_problem(text: str) -> str:
    """'' when `text` may be filled in: the owner's own words, not too long. Line breaks are
    allowed (a real post has paragraphs, 2026-12-13); a tab or another control character is
    not - a tab moves the cursor out of the field."""
    t = normal_draft(text)
    if not t.strip():
        return "要填進發文框的文字是空的"
    if len(t) > DRAFT_MAX_CHARS:
        return f"要填的文字太長（最多 {DRAFT_MAX_CHARS} 個字）"
    if t.count(chr(10)) + 1 > DRAFT_MAX_LINES:
        return f"要填的文字行數太多（最多 {DRAFT_MAX_LINES} 行）"
    if any(ord(ch) < 32 and ch != chr(10) for ch in t) or chr(127) in t:
        return "要填的文字不能有定位字元或其他控制字元"
    return ""


# Reasons to hold that are only about who acts: the composer the look itself opened is closed.
_IDENTITY_HOLDS = frozenset({"identity_unknown", "wrong_account", "identity_conflict", "acting_as_person",
                             "identity_not_confirmed"})
OWNED_PAGE_WHAT = ("看你自己的粉絲專頁在你登入的狀態下長什麼樣子：畫面寫的發文身分是粉專還是個人帳號、"
                   "管理者才有的控制項、發文入口在哪一層與它的位置；不點、不打字、不捲動、不切換身分")


def _normal_url(url: str) -> str:
    """An address as the allowlist compares it: no fragment, no trailing slash on the path."""
    from urllib.parse import urlsplit, urlunsplit

    try:
        p = urlsplit(str(url or "").strip())
    except ValueError:
        return ""
    if p.scheme not in ("https", "http") or not p.netloc:
        return ""
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/") or "/", p.query, ""))


def personal_page(platform: str, url: str) -> Optional[dict]:
    """The approved personal read-only page this address is, or None."""
    want = _normal_url(url)
    for allowed, info in PERSONAL_PAGES.get(platform, {}).items():
        if want and _normal_url(allowed) == want:
            return {"url": allowed, **info}
    return None


def owned_page(platform: str, url: str) -> Optional[dict]:
    """The owner's own Page this address is (one page of the platform, by its numeric id or
    user name), as a personal read-only purpose - or None. The address kept is the page's
    own: nothing else of the query rides along."""
    from app.social import observation_record

    if recognize.is_local(url) or recognize.platform_of_host(recognize.host_of(url)) != platform:
        return None
    ref = observation_record.page_ref(str(url or "").strip(), keep_address=True)
    if ref.get("kind") not in OWNED_PAGE_KINDS or not ref.get("address"):
        return None
    return {"url": str(ref["address"]), "purpose": OWNED_PAGE, "what": OWNED_PAGE_WHAT}


def _same_page(a: str, b: str) -> bool:
    """The same ONE page of a platform (its numeric id or user name), whatever else the
    address carries - a tab of the page, a tracking parameter."""
    from app.social import observation_record

    def key(u: str) -> str:
        ref = observation_record.page_ref(str(u or "").strip(), keep_address=True)
        addr = str(ref.get("address") or "") if ref.get("kind") in OWNED_PAGE_KINDS else ""
        return addr.replace("://www.", "://", 1)

    return bool(key(a)) and key(a) == key(b)


def approved_address(now: str, consent: dict) -> bool:
    """Is `now` the address this consent is for?"""
    if _same_address(now, str(consent.get("url") or "")):
        return True
    return consent.get("purpose") == OWNED_PAGE and _same_page(now, str(consent.get("url") or ""))


class ActionRefused(Exception):
    """A tool call an observation session may not make."""


def real_sites_enabled() -> bool:
    return os.environ.get(REAL_ENV) == "1"


# The ONE level the observation page was started for (2026-12-10: an old link brought a
# 「填文字」 consent into a run the owner had approved as 「看一眼」). Set by
# scripts/observe_real_page.ps1 -Level; every consent of another level is refused, at the
# form and again when it would start.
LEVEL_LOCK_ENV = "XIAOYAN_OBSERVATION_LEVEL"


def locked_level() -> str:
    """The level this page was started for, or "" when none was named."""
    v = str(os.environ.get(LEVEL_LOCK_ENV) or "").strip()
    return v if v in LEVELS else ""


def _level_lock_problem(level: str) -> str:
    want = locked_level()
    if want and level != want:
        return (f"這次觀察頁只開放「{LEVEL_NAMES.get(want, want)}」，這份是「{LEVEL_NAMES.get(level, level)}」，"
                "不能用（舊連結帶進來的等級不算數）")
    return ""


def _dir() -> Path:
    from app import paths

    d = Path(paths.DATA_ROOT) / "social" / "observation"
    d.mkdir(parents=True, exist_ok=True)
    return d


def profile_dir() -> str:
    """The session's own browser profile (never the owner's). Always an absolute path: a
    relative one is resolved by the browser against ITS folder, not ours."""
    return str((_dir() / "browser_profile").resolve())


def _read(name: str, default: Any) -> Any:
    try:
        return json.loads((_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(name: str, value: Any) -> None:
    from app.files import atomic

    atomic.write_text(_dir() / name, json.dumps(value, ensure_ascii=False, indent=1))


# ── the owner's checkpoint ───────────────────────────────────────────────────────
def grant(*, platform: str, kind: str, destination_name: str, url: str, identity: str, minutes: int = 15,
          level: str = "look", acknowledged: list[str] | tuple[str, ...] = (), identity_aliases: list[str] | None = None,
          group_name: str = "", by: str = "owner", now: Optional[float] = None,
          account_kind: str = TEST, look_for_pages: list[str] | None = None,
          where: str = OWN_PROFILE, manager_account: str = "", draft_text: str = "") -> dict[str, Any]:
    """The owner allows ONE observation session of ONE destination. Refuses anything not
    given by the owner, an address that is not that platform's (or a local test page), a
    level that does not exist, or a missing acknowledgement.

    `account_kind` "test" (the M9-C consent, unchanged) or "owner_personal": the owner's own
    account, read only, on one of `PERSONAL_PAGES` exactly, level "look", 15 minutes at most,
    its own acknowledgements (never the test-account one)."""
    if by != "owner":
        raise ValueError("只有你本人可以同意觀察")
    if platform not in recognize.HOSTS:
        raise ValueError("不認得的平台")
    if level not in LEVELS:
        raise ValueError("不認得的觀察等級")
    if _level_lock_problem(level):
        raise ValueError(_level_lock_problem(level))
    host = recognize.host_of(url)
    local = recognize.is_local(url)
    if not local and recognize.platform_of_host(host) != platform:
        raise ValueError(f"網址「{host}」不是 {platform} 的網址")
    personal = None
    if where not in (OWN_PROFILE, OWNER_TAB):
        raise ValueError("不認得的觀察地點")
    if where == OWNER_TAB and account_kind != PERSONAL:
        raise ValueError("「你自己開的 Chrome 分頁」只用在你本人帳號的唯讀觀察")
    if account_kind == PERSONAL:
        personal = personal_page(platform, url)
        own_page = None if personal else owned_page(platform, url)
        if not personal and not own_page:
            raise ValueError("用你的個人帳號只能看指定的頁面：" + ("、".join(PERSONAL_PAGES.get(platform, {})) or "（這個平台沒有）")
                             + "，或你自己的粉絲專頁（它自己的網址）")
        if level != "look" and not (own_page and level in COMPOSER_LEVELS):
            raise ValueError("用你的個人帳號只能「只看畫面」，不能打開發文框或點任何東西"
                             "（只有你自己的粉專可以另外同意「點一下發文入口看一眼」）")
        if "test_account" in set(acknowledged or ()):
            raise ValueError("這是你的個人帳號，不能勾「這是測試帳號」")
        if own_page:
            if where != OWNER_TAB:
                raise ValueError("你自己的粉專只能在「你自己開的 Chrome 分頁」裡看：小言不替你的個人帳號打開任何網頁")
            personal = own_page
            acks = (PERSONAL_PAGE_CONTINUE_ACKS if level == "fill_and_continue" else
                    PERSONAL_PAGE_FILL_ACKS if level == "fill_draft" else
                    PERSONAL_PAGE_COMPOSER_ACKS if level == "look_and_open_composer" else PERSONAL_PAGE_ACKS)
            cap, url, kind = PERSONAL_MAX_MINUTES, own_page["url"], "page"
        else:
            acks, cap, url, kind = PERSONAL_ACKS, PERSONAL_MAX_MINUTES, personal["url"], "profile"
    elif account_kind == TEST:
        acks, cap = (TEST_CONTINUE_ACKS if level == "fill_and_continue" else
                     TEST_FILL_ACKS if level == "fill_draft" else REQUIRED_ACKS), MAX_MINUTES
        if level in FILL_LEVELS and not local:
            # A test account on a real site is only looked at; filling is tried on local test
            # pages, and on the owner's own Page in the owner's own tab.
            raise ValueError("在真實網站上用測試帳號還不能填文字：只能用在本機測試頁，或你自己的粉專")
    else:
        raise ValueError("不認得的帳號種類")
    missing = [k for k in acks if k not in set(acknowledged or ())]
    if missing:
        raise ValueError("還沒勾選：" + "；".join(acks[k] for k in missing))
    if not identity.strip():
        raise ValueError("要寫出這個目的地應該是哪個帳號／身分")
    if level in FILL_LEVELS and draft_problem(draft_text):
        raise ValueError(draft_problem(draft_text))
    now = time.time() if now is None else now
    consent = {"id": uuid.uuid4().hex[:10], "platform": platform, "kind": kind, "destination_name": destination_name,
               "url": url, "host": host, "local": local, "identity": identity.strip(),
               "identity_aliases": [a for a in (identity_aliases or []) if a], "group_name": group_name,
               "level": level, "acknowledged": sorted(set(acknowledged)), "granted_at": now,
               "expires_at": now + 60 * max(1, min(cap, int(minutes))), "session_id": None, "revoked": False,
               "account_kind": account_kind, "where": where,
               # The PERSON account that manages this destination (a Page is posted to as the
               # Page, by a person): given so a look can tell the two apart. Optional.
               "manager_account": " ".join(str(manager_account or "").split())[:80]}
    if level in FILL_LEVELS:
        consent["draft_text"] = normal_draft(draft_text)   # the owner's own words; typed exactly, once
    if personal:
        consent.update(purpose=personal["purpose"], purpose_text=personal["what"], allowed_urls=[personal["url"]],
                       retained=PERSONAL_RETAINED, stop_when=list(PERSONAL_STOP_WHEN),
                       may_not=list(PERSONAL_COMPOSER_MAY_NOT if level in COMPOSER_LEVELS else PERSONAL_MAY_NOT),
                       look_for_pages=[" ".join(str(n).split())[:80] for n in (look_for_pages or []) if str(n).strip()][:5]
                       if personal["purpose"] == "managed_pages" else [])
    rows = _read("consents.json", [])
    rows.append(consent)
    _write("consents.json", rows[-200:])
    return consent


def get_consent(consent_id: str) -> Optional[dict]:
    return next((c for c in _read("consents.json", []) if c.get("id") == consent_id), None)


def _update_consent(consent_id: str, **changes: Any) -> None:
    rows = _read("consents.json", [])
    for c in rows:
        if c.get("id") == consent_id:
            c.update(changes)
    _write("consents.json", rows)


def revoke(consent_id: str) -> bool:
    if not get_consent(consent_id):
        return False
    _update_consent(consent_id, revoked=True)
    return True


def consent_problem(consent: Optional[dict], *, session_id: str = "", now: Optional[float] = None) -> str:
    """'' when the consent allows this session to run now; otherwise why not."""
    now = time.time() if now is None else now
    if not consent:
        return "沒有你的同意紀錄"
    if consent.get("revoked"):
        return "你已經收回這次同意"
    if now > float(consent.get("expires_at") or 0):
        return "這次同意已經過期，要重新同意"
    if consent.get("session_id") and consent["session_id"] != session_id:
        return "這份同意已經用在另一次觀察，一份同意只能用一次"
    if _level_lock_problem(str(consent.get("level") or "")):
        return _level_lock_problem(str(consent.get("level") or ""))
    if not consent.get("local") and not real_sites_enabled():
        return "真實社群網站的觀察還沒開放（要等你明確同意開始 M9-C 真實觀察）"
    kind = consent.get("account_kind") or TEST
    if kind == PERSONAL:
        # Read again at every start: a record changed by hand still has to be what the owner
        # could have agreed to.
        page = personal_page(str(consent.get("platform") or ""), str(consent.get("url") or ""))
        needed, levels = PERSONAL_ACKS, ("look",)
        if not page and consent.get("purpose") == OWNED_PAGE:
            page = owned_page(str(consent.get("platform") or ""), str(consent.get("url") or ""))
            needed = (PERSONAL_PAGE_CONTINUE_ACKS if consent.get("level") == "fill_and_continue" else
                      PERSONAL_PAGE_FILL_ACKS if consent.get("level") == "fill_draft" else
                      PERSONAL_PAGE_COMPOSER_ACKS if consent.get("level") == "look_and_open_composer"
                      else PERSONAL_PAGE_ACKS)
            levels = ("look", "look_and_open_composer", *FILL_LEVELS)
            if page and consent.get("where") != OWNER_TAB:
                return "你自己的粉專只能在你自己開的 Chrome 分頁裡看，這份同意不是"
        if not page or consent.get("url") != page["url"] or consent.get("level") not in levels:
            return "這份個人帳號的同意不是指定頁面的「只看」，不能用"
        if float(consent.get("expires_at") or 0) - float(consent.get("granted_at") or 0) > 60 * PERSONAL_MAX_MINUTES + 1:
            return "個人帳號的觀察最多 15 分鐘，這份同意超過了"
        if not set(needed) <= set(consent.get("acknowledged") or ()):
            return "個人帳號的同意少了必要的確認"
    elif kind != TEST or "test_account" not in set(consent.get("acknowledged") or ()):
        return "這份同意沒有寫清楚是測試帳號還是你的個人帳號"
    if consent.get("level") in FILL_LEVELS:
        test_acks = TEST_CONTINUE_ACKS if consent.get("level") == "fill_and_continue" else TEST_FILL_ACKS
        if kind == TEST and not (consent.get("local") and set(test_acks) <= set(consent.get("acknowledged") or ())):
            return "這份同意不能用來填文字"
        if draft_problem(str(consent.get("draft_text") or "")):
            return "這份同意沒有可以填的文字：" + draft_problem(str(consent.get("draft_text") or ""))
    if (consent.get("where") or OWN_PROFILE) not in (OWN_PROFILE, OWNER_TAB) or (
            consent.get("where") == OWNER_TAB and kind != PERSONAL):
        return "這份同意的觀察地點不對，不能用"
    return ""


# ── the read-only guard ──────────────────────────────────────────────────────────
class ReadOnlyGuard:
    READING = frozenset({"browser_snapshot", "browser_read_page"})

    def __init__(self, dispatch: Callable, *, host: str, level: str, exact_url: str = "",
                 may_open: bool = True, before_read: Optional[Callable[[], str]] = None,
                 session_id: str = ""):
        self._dispatch = dispatch
        self.session_id = session_id
        # In the owner's own tab nothing is opened at all, and every read is preceded by a
        # check that the window, the selected tab and the address are still the approved ones.
        self.may_open = may_open
        self.before_read = before_read
        self.host = host
        self.level = level
        # A personal-account session opens exactly the approved address and nothing else
        # on that host (the test account may open any page of the platform it named).
        self.exact_url = exact_url
        self.allowed_refs: set[str] = set()
        self.calls: list[dict] = []
        self.refused: list[dict] = []

    def allow_probe(self, ref: str) -> None:
        if self.level not in COMPOSER_LEVELS:
            raise ActionRefused("這個等級不能打開發文框")
        self.allowed_refs = {str(ref)}

    # The menu choice that leads to the composer (owner, 2026-11-18: 「可以多按『貼文』」 -
    # Instagram's 「建立」 opens 貼文／直播視訊／廣告 first). Once per session, and only a
    # control named exactly that: never 直播, 廣告, 下一步 or anything that sends.
    MENU_CHOICES = frozenset({"貼文", "post"})

    def allow_menu_choice(self, ref: str, name: str) -> None:
        if self.level != "look_and_open_composer":
            raise ActionRefused("這個等級不能打開發文框")
        if getattr(self, "menu_choice_used", False):
            raise ActionRefused("選單只能再按一次")
        if recognize._menu_word(name).lower() not in self.MENU_CHOICES:
            raise ActionRefused("選單裡只能按「貼文」")
        self.menu_choice_used = True
        self.allowed_refs = {str(ref)}

    def __call__(self, tool: str, args: dict) -> Any:
        if self.session_id and self.session_id in _ABANDONED:
            # Stopped from outside for making no progress: whatever was holding it up may
            # come back now, and nothing it does afterwards reaches the page.
            self.refused.append({"tool": tool, "why": "stuck"})
            raise ActionRefused("這次觀察卡住、已經被停下，之後不再讀也不再按")
        why = self._why_not(tool, args or {})
        if why:
            self.refused.append({"tool": tool, "why": why})
            raise ActionRefused(f"{tool}：{why}")
        args = dict(args or {})
        if self.before_read is not None:
            # Reading, the one click and Esc alike: only while it is still the approved tab.
            changed = self.before_read()
            if changed:
                self.refused.append({"tool": tool, "why": changed})
                raise ActionRefused(changed)
        if tool == "browser_snapshot":
            # Never a picture model (2026-11-17): the first real look sent a screenshot of
            # a signed-in Facebook page to Gemini, although real AI is off and this plan
            # promises screenshots never leave the computer. Accessibility + Windows' own
            # OCR only.
            args["want_vision"] = False
        self.calls.append({"tool": tool, "args": {k: v for k, v in args.items() if k != "text"}})
        result = self._dispatch(tool, args)
        self._did(tool)
        return result

    def _did(self, tool: str) -> None:
        if tool == "browser_click":
            self.allowed_refs = set()                    # one click per allowance

    def _why_not(self, tool: str, args: dict) -> str:
        if tool in self.READING:
            return ""
        if tool == "browser_open_new_tab":
            if not self.may_open:
                return "這次只看你自己打開的分頁，不開任何網址"
            url = str(args.get("url") or "")
            if self.exact_url:
                return "" if _normal_url(url) == _normal_url(self.exact_url) else "只能打開同意的那個網址"
            return "" if recognize.host_of(url) == self.host else "只能打開同意的那個網址"
        if tool == "browser_click":
            if self.level not in COMPOSER_LEVELS:
                return "這個等級只能看，不能點"
            return "" if str(args.get("target_ref") or "") in self.allowed_refs else "只能點辨識出來的發文框入口"
        if tool == "browser_press_key":
            if self.level in COMPOSER_LEVELS and str(args.get("key") or "") == "Escape":
                return ""
            return "只能按 Esc 關掉發文框"
        return "觀察時不做任何會改變東西的動作"


# ── sessions ─────────────────────────────────────────────────────────────────────
def _session_path(session_id: str) -> str:
    return f"session_{session_id}.json"


def get_session(session_id: str) -> Optional[dict]:
    return _read(_session_path(session_id), None)


def _save(session: dict, *, reset_stop: bool = False) -> dict:
    """Write the session. A stop the owner asked for meanwhile (written to the file by
    `stop`) is never overwritten by the runner's own copy."""
    on_disk = get_session(session["id"]) or {}
    if on_disk.get("stuck"):
        # The watchdog's verdict stands: the stuck thread's own copy never undoes it, however
        # it ends afterwards (stopped, finished, held for another reason).
        session.update(stuck=on_disk["stuck"], state="held", stop=True,
                       hold_reasons=list(on_disk.get("hold_reasons") or ["stuck_no_progress"]))
    elif reset_stop:
        session["stop"] = False
    elif on_disk.get("stop"):
        session["stop"] = True
    session["updated_at"] = time.time()
    _write(_session_path(session["id"]), session)
    return session


def sessions(limit: int = 20) -> list[dict]:
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(_dir().glob("session_*.json"),
                                                                       key=lambda p: p.stat().st_mtime)[-limit:]]
    return rows[::-1]


def start(consent_id: str) -> dict:
    """A session for this consent (one consent, one session). Nothing is opened yet."""
    consent = get_consent(consent_id)
    sid = uuid.uuid4().hex[:10]
    why = consent_problem(consent, session_id=sid)
    if why:
        raise PermissionError(why)
    _update_consent(consent_id, session_id=sid)
    return _save({"id": sid, "consent_id": consent_id, "platform": consent["platform"], "kind": consent["kind"],
                  "destination_name": consent["destination_name"], "local": consent["local"],
                  "level": consent["level"], "where": consent.get("where") or OWN_PROFILE,
                  "steps": list(_steps_for(consent)),
                  "done": [], "state": "ready",
                  "findings": [], "hold_reasons": [], "refused": [], "created_at": time.time(), "stop": False})


def _steps_for(consent: dict) -> list[str]:
    if consent.get("where") == OWNER_TAB:
        return {"look_and_open_composer": OWNER_TAB_COMPOSER_STEPS,
                "fill_draft": OWNER_TAB_FILL_STEPS,
                "fill_and_continue": OWNER_TAB_CONTINUE_STEPS}.get(str(consent.get("level") or ""), OWNER_TAB_STEPS)
    return STEPS[consent["level"]]


def stop(session_id: str) -> Optional[dict]:
    s = get_session(session_id)
    if not s:
        return None
    s["stop"] = True
    return _save(s)


def _bound(consent: dict) -> dict:
    """What the owner tied this session's destination to, for the formal Page check: the
    address and the name the owner gave before the session began."""
    return {"platform": consent.get("platform") or "", "kind": consent.get("kind") or "",
            "address": consent.get("url") or "", "name": consent.get("identity") or "",
            "aliases": [consent.get("destination_name") or "", *(consent.get("identity_aliases") or [])],
            "manager": consent.get("manager_account") or ""}


def _expected(consent: dict) -> dict:
    return {"platform": consent["platform"], "kind": consent["kind"], "identity": consent["identity"],
            "identity_aliases": consent.get("identity_aliases") or [], "group_name": consent.get("group_name") or "",
            "manager_account": consent.get("manager_account") or "", "address": consent.get("url") or ""}


# One session at a time (2026-12-09: 「開始」 pressed for two consents ran two fill sessions on
# the same tab at once). A second one is refused while the first is still running - also
# while a first one that got stuck has not come back (2026-12-10: one waited 47 minutes on
# a call that never returned; whatever it waited on may still come back).
_STATE = threading.Lock()
_RUNNING: dict[str, Any] = {"id": "", "thread": 0}
_ABANDONED: set[str] = set()

# No progress (no step done, nothing saved) for this long = stuck. The longest honest gap is
# the wait for the owner's tab (OWNER_TAB_WAIT_S) plus one look.
STUCK_AFTER_S = 90.0
WATCH_EVERY_S = 2.0


def run(session_id: str, **kw: Any) -> dict:
    """Carry out (or go on with) a session - never two at once: a session started while
    another is still running is refused with nothing opened, read or pressed."""
    with _STATE:
        busy = _RUNNING["id"]
        if not busy:
            _RUNNING.update(id=session_id, thread=threading.get_ident())
    if busy:
        s = get_session(session_id)
        if not s:
            raise KeyError(session_id)
        reason = "previous_session_stuck_restart_the_page" if busy in _ABANDONED else "another_session_is_running"
        s.update(state="refused", hold_reasons=[reason])
        return _save(s)
    done = threading.Event()
    threading.Thread(target=_watch, args=(session_id, threading.get_ident(), done),
                     name="xiaoyan-observe-watch", daemon=True).start()
    try:
        return _run(session_id, **kw)
    finally:
        done.set()
        with _STATE:
            if _RUNNING["id"] == session_id:
                _RUNNING.update(id="", thread=0)


def _watch(session_id: str, thread_id: int, done: threading.Event, *,
           stuck_after_s: Optional[float] = None, every_s: Optional[float] = None) -> None:
    """Stop a session that makes no progress: say where its thread was, mark it stuck,
    refuse whatever it does afterwards, and take its consent back."""
    limit = STUCK_AFTER_S if stuck_after_s is None else stuck_after_s
    step = WATCH_EVERY_S if every_s is None else every_s
    while not done.wait(step):
        s = get_session(session_id) or {}
        if s.get("state") in ("finished", "held", "stopped", "refused") or s.get("stuck"):
            return
        quiet = time.time() - float(s.get("updated_at") or s.get("created_at") or time.time())
        if quiet < limit:
            continue
        _ABANDONED.add(session_id)
        stack = _where_the_thread_is(thread_id)
        logger.warning("observation %s stuck %.0fs without progress; thread at: %s",
                       session_id, quiet, " <- ".join(stack[-6:]) or "unknown")
        s.update(stop=True, state="held", hold_reasons=["stuck_no_progress"],
                 stuck={"after_s": round(quiet, 1), "at": time.time(), "stack": stack,
                        "steps_done": list(s.get("done") or [])})
        s["updated_at"] = time.time()
        _write(_session_path(session_id), s)
        if s.get("consent_id"):
            revoke(s["consent_id"])
        return


def _where_the_thread_is(thread_id: int) -> list[str]:
    """The thread's call stack as `file:line function`, outermost first - no values."""
    import sys
    import traceback

    frame = sys._current_frames().get(thread_id)  # noqa: SLF001
    if frame is None:
        return []
    out = []
    for f in traceback.extract_stack(frame):
        name = Path(f.filename)
        try:
            shown = name.resolve().relative_to(Path(__file__).resolve().parents[2]).as_posix()
        except ValueError:
            shown = name.name
        out.append(f"{shown}:{f.lineno} {f.name}")
    return out


def _run(session_id: str, *, dispatch: Optional[Callable] = None, window: Optional[Callable] = None,
        observe: Optional[Callable] = None, owns_window: Optional[Callable] = None,
        evidence_dir: Optional[Path] = None, tab_now: Optional[Callable] = None,
        address_now: Optional[Callable[[], str]] = None) -> dict:
    """Carry out (or go on with) a session. The defaults are the real ones: the tool
    registry, a job window with the session's own profile, a full read of the page, the
    window-ownership check. Tests pass stand-ins."""
    s = get_session(session_id)
    if not s:
        raise KeyError(session_id)
    consent = get_consent(s["consent_id"])
    why = consent_problem(consent, session_id=session_id)
    if why:
        s.update(state="refused", hold_reasons=[why])
        return _save(s)
    if s["state"] in ("finished", "held"):
        return s
    in_owner_tab = consent.get("where") == OWNER_TAB
    if dispatch is None and not _visible_runtime():
        # Only the visible browser on this desktop, in the session's own window: a test
        # browser in the background would read a page nobody sees (found live, 2026-11-16).
        s.update(state="held", hold_reasons=["not_the_visible_browser"])
        return _save(s)
    from app.browser import job_window
    from app.tools.registry import dispatch as real_dispatch

    tab_now = tab_now or _tab_now
    if in_owner_tab:
        window = window or (lambda: _owner_tab(
            tab_now, approved=lambda url: approved_address(url, consent),
            wait_s=OWNER_TAB_WAIT_S if dispatch is None else 0.0,
            stopped=lambda: bool((get_session(session_id) or {}).get("stop"))))
    else:
        window = window or (lambda: job_window.window(profile_dir=profile_dir()))
    personal = (consent.get("account_kind") or TEST) == PERSONAL
    seen_tab: dict = {}

    def tab_problem() -> str:
        """'' while the window, its selected tab and the address are the approved ones."""
        return _tab_problem(seen_tab, consent, session_id, tab_now) if in_owner_tab else ""

    # On a real site only the ONE address the owner approved is opened and read - for a test
    # account too (owner, 2026-12-09: 「只能讀取我指定的粉專網址」). A local test page keeps the
    # host rule (its pages are the test's own).
    one_address = personal or not consent.get("local")
    guard_class = ReadOnlyGuard
    if s["level"] in FILL_LEVELS:
        # The levels that put text on a page (and press 「繼續」 once) are not carried out by this
        # module: their guards and steps live in app/social/draft_fill.py (typing, never a
        # click) and app/social/draft_continue.py (the one press on 「繼續」).
        from app.social import draft_continue, draft_fill

        guard_class = draft_continue.ContinueGuard if s["level"] == "fill_and_continue" else draft_fill.FillGuard
    guard = guard_class(dispatch or (lambda t, a: real_dispatch(t, a)), host=consent["host"], level=s["level"],
                          exact_url=consent["url"] if one_address else "", may_open=not in_owner_tab,
                          before_read=tab_problem if in_owner_tab else None, session_id=session_id)
    observe = observe or _observe_page
    expected = _expected(consent)
    # In the owner's tab the page's parts are hit-tested only while that tab is still the one.
    still_ok = (lambda: not tab_problem()) if in_owner_tab else None
    s.update(state="running")
    _save(s, reset_stop=True)
    from app.browser import runtime_router

    import contextlib

    with contextlib.ExitStack() as scope:
        scope.enter_context(runtime_router.no_picture_model())
        if in_owner_tab:
            # The owner's own window: never sized, never a browser started; and NOT the job
            # window's own account rule - the P0b press checks stay as they are everywhere.
            scope.enter_context(runtime_router.keep_window_as_is())
        else:
            scope.enter_context(runtime_router.own_account_rule())
        win = scope.enter_context(window())
        if not win.get("ok"):
            s.update(state="held", hold_reasons=[
                f"找不到你放在最前面的那個 Chrome 分頁（{win.get('reason')}）" if in_owner_tab
                else f"沒能開自己的瀏覽器視窗（{win.get('reason')}）"])
            return _save(s)
        handle = str(win.get("handle") or "")
        if in_owner_tab:
            seen_tab.update(handle=handle, tab_id=str(win.get("tab_id") or ""))
            owns = owns_window or (lambda: not tab_problem())
        else:
            owns = owns_window or (lambda: _window_is_ours(handle))

        def end(state: str, reasons: list[str] | None = None) -> dict:
            s.update(state=state)
            if reasons is not None:
                s["hold_reasons"] = reasons
            s["refused"] = s.get("refused", [])[:0] + guard.refused
            s["calls"] = s.get("calls", []) + [c["tool"] for c in guard.calls]
            guard.calls.clear()
            return _save(s)

        def close_own_composer(step: str, reasons: list[str]) -> None:
            """In the owner's own tab, a composer THIS look opened is not left open when the
            look stops only over who acts: Esc, the one key the consent allows. For any other
            reason (a wall, a warning, an unknown window) no key is pressed at all."""
            if not (in_owner_tab and step == "look_composer" and reasons and set(reasons) <= _IDENTITY_HOLDS):
                return
            try:
                guard("browser_press_key", {"key": "Escape"})
                s["composer_closed_on_hold"] = True
            except ActionRefused:
                s["composer_closed_on_hold"] = False

        def close_before_typing(reasons: list[str]) -> None:
            """The composer this session opened, with nothing typed in it yet: Esc closes it.
            Not when the reason is a wall or a warning - no key is pressed on those."""
            if any(str(r).startswith(("needs_owner", "account_warning", "refused")) for r in reasons):
                return
            try:
                guard("browser_press_key", {"key": "Escape"})
                s["composer_closed_on_hold"] = True
            except ActionRefused:
                s["composer_closed_on_hold"] = False

        last: dict = {}
        last_obs: dict = {}
        first_look: dict = {}
        first_obs: dict = {}
        try:
            for step in s["steps"]:
                # Opening and looking are done again on a resume (a new window); the
                # composer steps that were done are not.
                if step in s["done"] and step not in ("open", "look"):
                    continue
                if (get_session(session_id) or s).get("stop"):
                    return end("stopped")
                if step != "open" and not owns():
                    return end("held", [(tab_problem() or "tab_changed") if in_owner_tab else "window_not_ours"])
                if step == "check_tab":
                    # Nothing is opened: the owner put the approved page in front themselves.
                    why = tab_problem()
                    if why:
                        return end("held", [why])
                elif step == "open":
                    r = guard("browser_open_new_tab", {"url": consent["url"]})
                    if not getattr(r, "success", False):
                        return end("held", ["page_did_not_open"])
                    time.sleep(1.0 if dispatch is None else 0)
                elif step in ("look", "look_composer", "look_after_close"):
                    if one_address and not in_owner_tab:
                        # Before the page is read at all: is this still the approved address?
                        # (A redirect - to a sign-in page, or to the page's other address -
                        # is not it; the owner's own tab has its own check before every read.)
                        away = _away_from_the_approved_address(consent, address_now)
                        if away:
                            s["landed"] = away
                            return end("held", [away["reason"]])
                    last_obs = observe(guard, handle, consent, evidence_dir, step)
                    rec = recognize.recognize(last_obs, expected)
                    if step == "look":
                        first_look, first_obs = rec, last_obs
                    else:
                        rec = _carry_identity(rec, first_look)
                    last = rec
                    # The owner's Pages are kept (and refuse a duplicate later) only from a page
                    # whose account is the one expected: another account's list must not become
                    # 「the owner's Pages」.
                    trusted = bool((rec.get("identity") or {}).get("matches_expected"))
                    # The owner's personal Pages are never kept as theirs by the look itself:
                    # they wait, unconfirmed, until the owner confirms the account (confirm_pages).
                    extra = form_and_pages(last_obs, consent["platform"], remember=trusted and not personal and not (rec.get("identity") or {}).get("by_structure"),
                                           account=consent.get("identity") or "")
                    if personal and "pages_listed" in extra:
                        extra["pages_unconfirmed"] = True
                    if personal and consent.get("look_for_pages") and "pages_listed" in extra:
                        extra["looked_for"] = looked_for(consent["look_for_pages"], extra["pages_listed"])
                    masked = recognize.redacted(
                        rec, names=[expected["identity"], *expected["identity_aliases"], expected["group_name"],
                                    expected["manager_account"]])
                    s["findings"].append({"step": step, "at": time.time(), **masked, **extra,
                                          "evidence": _look_evidence(last_obs, rec, masked, consent, handle,
                                                                     still_ok)})
                    if personal and not trusted and rec["decision"] != recognize.HOLD:
                        # A personal account is looked at only while the page itself says it is
                        # that account: nothing else on the screen is enough.
                        close_own_composer(step, ["identity_not_confirmed"])
                        return end("held", ["identity_not_confirmed"])
                    if step not in s["done"]:
                        s["done"].append(step)
                    if step == "look_after_close" and (rec.get("composer_box") or rec.get("composer_stage")):
                        return end("held", ["composer_did_not_close"])
                    if step == "look_composer" and rec["decision"] != recognize.HOLD:
                        # The one approved click must show a composer, or the run says so -
                        # Instagram's 「新貼文」 (2026-11-18) opened something nothing could read
                        # and the session had been reported finished.
                        choice = (_menu_choice_target(rec, last_obs)
                                  if rec.get("composer_stage") == "choose_kind" and not personal else "")
                        if choice:
                            ref, name = choice
                            guard.allow_menu_choice(ref, name)
                            guard("browser_click", {"target_ref": ref})
                            time.sleep(1.2 if dispatch is None else 0)
                            last_obs = observe(guard, handle, consent, evidence_dir, "look_composer")
                            rec = _carry_identity(recognize.recognize(last_obs, expected), first_look)
                            last = rec
                            masked = recognize.redacted(rec, names=[
                                expected["identity"], *expected["identity_aliases"], expected["group_name"],
                                expected["manager_account"]])
                            s["findings"].append({"step": "look_composer_after_menu", "at": time.time(), **masked,
                                                  "evidence": _look_evidence(last_obs, rec, masked, consent, handle,
                                                                     still_ok)})
                            if rec["decision"] == recognize.HOLD:
                                guard("browser_press_key", {"key": "Escape"})
                                return end("held", rec["hold_reasons"])
                        if rec.get("composer_stage") == "choose_kind":
                            guard("browser_press_key", {"key": "Escape"})
                            return end("held", ["composer_menu_needs_second_click"])
                        if not (rec.get("composer_box") or rec.get("composer_stage")):
                            guard("browser_press_key", {"key": "Escape"})
                            return end("held", ["composer_not_seen"])
                        if consent.get("level") == "look_and_open_composer":
                            # The formal check, read only: does the open composer say it is the
                            # bound Page posting (its author line, by the accessibility tree)?
                            # Another identity on screen stops the look here, Esc closing the
                            # composer this look opened; anything merely missing is recorded.
                            from app.social import page_composer

                            check = page_composer.identity(first_obs, last_obs, _bound(consent))
                            s["page_identity"] = check
                            s["findings"][-1]["page_identity"] = check
                            if check["status"] == page_composer.MISMATCH:
                                guard("browser_press_key", {"key": "Escape"})
                                s["composer_closed_on_hold"] = True
                                return end("held", ["page_identity_mismatch", *check["reasons"]])
                    if rec["decision"] == recognize.HOLD:
                        close_own_composer(step, rec["hold_reasons"])
                        return end("held", rec["hold_reasons"])
                elif step == "open_composer":
                    ref = _probe_target(last, last_obs)
                    if not ref:
                        return end("held", ["no_safe_composer_entry"])
                    guard.allow_probe(ref)
                    guard("browser_click", {"target_ref": ref})
                    time.sleep(0.8 if dispatch is None else 0)
                elif step == "close_composer":
                    guard("browser_press_key", {"key": "Escape"})
                    time.sleep(0.6 if dispatch is None else 0)
                elif step in ("fill", "look_filled", "continue", "look_after_continue"):
                    from app.social import draft_continue, draft_fill

                    ctx = draft_fill.Context(
                        guard=guard, session=s, consent=consent, expected=expected, bound=_bound(consent),
                        first_obs=first_obs, last_obs=last_obs, real=dispatch is None,
                        observe=lambda st: observe(guard, handle, consent, evidence_dir, st),
                        evidence=lambda o, r, m: _look_evidence(o, r, m, consent, handle, still_ok),
                        close_before_typing=close_before_typing)
                    stop = {**draft_fill.STEPS, **draft_continue.STEPS}[step](ctx)
                    last_obs = ctx.last_obs
                    if stop:
                        return end("held", stop)
                if step not in s["done"]:
                    s["done"].append(step)
                _save(s)
        except ActionRefused as exc:
            return end("held", [f"refused:{exc}"])
        result = end("finished")
    if consent:
        _update_consent(consent["id"], used_at=time.time())
    return result


ADDRESS_TRIES = 3


def _away_from_the_approved_address(consent: dict, address_now: Optional[Callable[[], str]] = None) -> dict:
    """{} while the window shows the address the owner approved. Otherwise why - and the page
    is NOT read: `not_the_approved_address` (with the KIND of address it is on; for a test
    destination that names one page, the address itself, so the owner can approve that one
    next time) or `address_unreadable` (what cannot be shown to be the approved page is not
    read as if it were)."""
    from app.browser import runtime_router
    from app.social import observation_record

    read = address_now or runtime_router.current_address
    now = ""
    for attempt in range(ADDRESS_TRIES):
        try:
            now = str(read() or "")
        except Exception:  # noqa: BLE001 - unreadable
            now = ""
        if now and _same_address(now, consent["url"]):
            return {}
        if attempt + 1 < ADDRESS_TRIES:
            time.sleep(0.7 if address_now is None else 0)
    if not now:
        return {"reason": "address_unreadable"}
    personal = (consent.get("account_kind") or TEST) == PERSONAL
    return {"reason": "not_the_approved_address",
            "now": observation_record.page_ref(now, keep_address=not personal)}


def _look_evidence(obs: dict, rec: dict, masked: dict, consent: dict, handle: Any,
                   still_ok: Optional[Callable[[], bool]] = None) -> dict:
    """What a look keeps besides its recognition (app/social/observation_record): which page
    it was, the evidence of who acts or why that could not be told, where the composer's
    parts are, and the window / monitor / DPI they were read on. It only asks Windows about
    the window; a failure here never changes what the look decided."""
    try:
        from app.social import observation_record

        geom = observation_record.geometry(handle)
        ask = bool(geom.get("readable")) and (still_ok is None or bool(still_ok()))
        levels = observation_record.hierarchy(handle, obs, rec) if ask else None
        title = observation_record.window_title(handle) if ask else None
        out = observation_record.evidence(obs, rec, masked, consent, geom, levels, title)
        if ask:
            # Could the composer's field be acted on right now, and if not, why - the same
            # question a fill is held to, asked without filling (reading only).
            out["composer_field_check"] = observation_record.field_check(handle, obs)
        return out
    except Exception as exc:  # noqa: BLE001 - recorded as missing, the look goes on
        return {"unavailable": type(exc).__name__}


def resume(session_id: str, **kw: Any) -> dict:
    """Go on with a stopped session (a new window; what it found is kept), while the
    owner's consent for it is still valid."""
    s = get_session(session_id)
    if not s:
        raise KeyError(session_id)
    if s["state"] not in ("stopped", "ready"):
        return s
    return run(session_id, **kw)


def _carry_identity(rec: dict, before: dict) -> dict:
    """A composer window that covers the page hides who is signed in (Instagram's 「建立新貼文」,
    2026-11-18, held on identity_unknown). Opening it changes no account: when that is the
    ONLY reason to hold and the look before the click confirmed the account, that holds.
    Any other reason, or an account that was not confirmed, still holds."""
    if set(rec.get("hold_reasons") or []) != {"identity_unknown"}:
        return rec
    if not ((before or {}).get("identity") or {}).get("matches_expected"):
        return rec
    ident = {**(before.get("identity") or {}), "carried_from_look_before_click": True}
    return {**rec, "identity": ident, "hold_reasons": [], "decision": recognize.OK, "next_safe_step": "observe_only"}


def _menu_choice_target(rec: dict, observed: dict) -> tuple[str, str] | None:
    """The create menu's 「貼文」 item, found by its exact (possibly doubled) name among the
    pressable controls read - only when exactly one control is named that."""
    hits = [e for e in observed.get("elements") or []
            if str(e.get("role") or "").lower() in ("link", "button", "menuitem", "option") and e.get("ref")
            and recognize._menu_word(str(e.get("name") or "")).lower() in ReadOnlyGuard.MENU_CHOICES]
    if len(hits) != 1:
        return None
    return str(hits[0]["ref"]), str(hits[0].get("name") or "")


def _probe_target(rec: dict, observed: dict) -> str:
    """The composer entry to open, from the last read: the first one the recognizer named,
    found again by its exact name among the controls read, and only if no word on it means
    sending, sharing, liking, following or commenting."""
    for name in rec.get("composer_entries") or []:
        if recognize._NEVER_PROBE_RE.search(name):
            continue
        hit = next((e for e in observed.get("elements") or [] if str(e.get("name") or "") == name
                    and str(e.get("role") or "").lower() in ("button", "link", "menuitem") and e.get("ref")), None)
        if hit:
            return str(hit["ref"])
    return ""


def _visible_runtime() -> bool:
    from app.browser import runtime_router

    return runtime_router._backend(runtime_router.runtime_mode()) == runtime_router.EXISTING_UIA


def _window_is_ours(handle: str) -> bool:
    from app.browser import runtime_router

    win = runtime_router._window_we_work_in() or {}
    return bool(handle) and str(win.get("window_handle") or "") == str(handle)


# ── the owner's own tab ──────────────────────────────────────────────────────────
def _same_address(a: str, b: str) -> bool:
    """The same page: scheme, host, path and query as `_normal_url` reads them. Chrome's
    address bar hides 「https://」 and usually 「www.」, so a host with or without 「www.」 is
    the same host; nothing else is allowed to differ."""
    from urllib.parse import urlsplit

    x, y = _normal_url(a), _normal_url(b)
    if not x or not y:
        return False
    px, py = urlsplit(x), urlsplit(y)

    def host(p) -> str:
        return p.netloc[4:] if p.netloc.startswith("www.") else p.netloc

    return (px.scheme, host(px), px.path, px.query) == (py.scheme, host(py), py.path, py.query)


def _tab_now(handle: str) -> dict[str, Any]:
    """The selected tab of this window - its own identity and the address bar - and nothing
    about the other tabs: their names are read by the tab strip and dropped here, never
    returned or kept."""
    from app.browser import windows_uia_bridge as bridge

    try:
        tabs = bridge.tab_items_for_window(handle).get("elements") or []
    except Exception:  # noqa: BLE001 - unreadable is unknown, and unknown stops
        tabs = []
    selected = [str(t.get("tab_id") or "") for t in tabs if t.get("selected")]
    if len(selected) != 1 or not selected[0]:
        return {"tab_id": "", "url": "", "reason": "tab_unknown"}
    try:
        url = str(bridge.address_bar_url(handle).get("url") or "")
    except Exception:  # noqa: BLE001
        url = ""
    return {"tab_id": selected[0], "url": url, "reason": "" if url else "address_unreadable"}


def _front_tab(tab_now: Callable[[str], dict]) -> dict[str, Any]:
    from app.browser import runtime_router

    with runtime_router.keep_window_as_is():
        win = runtime_router._ensure_normal_window()                     # noqa: SLF001
    if not win.get("ok") or not win.get("handle"):
        return {"ok": False, "reason": str(win.get("reason") or "window_unknown")}
    now = tab_now(str(win["handle"]))
    if not now.get("tab_id"):
        return {"ok": False, "reason": str(now.get("reason") or "tab_unknown")}
    return {"ok": True, "handle": str(win["handle"]), "tab_id": now["tab_id"], "url": str(now.get("url") or "")}


@contextmanager
def _owner_tab(tab_now: Callable[[str], dict], *, approved: Optional[Callable[[str], bool]] = None,
               wait_s: float = 0.0, stopped: Optional[Callable[[], bool]] = None):
    """The window the owner put in front (P0d/P0e choose it from the screen, as for every
    task) and its selected tab. Nothing is opened, sized, brought forward or switched; the
    window is released when the session ends.

    `approved` + `wait_s`: the owner starts the session from 小言's own page, so that page is
    in front then. For up to `wait_s` the front tab is looked at again (which tab is selected
    and its address - compared, never kept) until it is the approved page; a tab that is not
    it is never read, and the wait ends at once on a stop."""
    from app.browser import task_binding

    me = task_binding.task_key()
    deadline = time.time() + max(0.0, float(wait_s or 0))
    try:
        while True:
            out = _front_tab(tab_now)
            if out.get("ok") and approved is not None and not approved(out.get("url") or ""):
                out = {"ok": False, "reason": "not_the_approved_page"}
            if out.get("ok") or time.time() >= deadline or (stopped is not None and stopped()):
                break
            task_binding.unbind(me)                       # the next look chooses the front window anew
            time.sleep(OWNER_TAB_POLL_S)
        out.pop("url", None)
        yield out
    finally:
        task_binding.unbind(me)


def _tab_problem(seen: dict, consent: dict, session_id: str, tab_now: Callable[[str], dict]) -> str:
    """'' while the consent still holds and the window, its selected tab and the address
    are the approved ones; otherwise why not. Never repaired: the session stops."""
    from app.browser import runtime_router

    why = consent_problem(get_consent(consent["id"]) or consent, session_id=session_id)
    if why:
        return f"consent:{why}"
    handle = str(seen.get("handle") or "")
    win = runtime_router._window_we_work_in() or {}                       # noqa: SLF001
    if not handle or str(win.get("window_handle") or "") != handle:
        return "window_changed"
    now = tab_now(handle)
    if not now.get("tab_id"):
        return str(now.get("reason") or "tab_unknown")
    if now["tab_id"] != seen.get("tab_id"):
        return "tab_changed"
    if not approved_address(str(now.get("url") or ""), consent):
        return "not_the_approved_page"
    return ""


def confirm_pages(session_id: str, *, account_confirmed: bool, by: str = "owner") -> dict[str, Any]:
    """The owner looked at the account a personal-account look found and says it is theirs:
    only now are the Pages it listed kept as the owner's (they refuse a duplicate Page later).
    An avatar alone never confirms an account - the owner does."""
    from app.social import identity

    if by != "owner" or not account_confirmed:
        raise PermissionError("要你本人確認這是你的帳號，才會把粉專清單記成你的")
    s = get_session(session_id)
    if not s:
        raise KeyError(session_id)
    consent = get_consent(s["consent_id"]) or {}
    if (consent.get("account_kind") or TEST) != PERSONAL:
        raise PermissionError("只有你本人帳號的觀察需要這一步")
    found = [f for f in s.get("findings") or [] if "pages_listed" in f]
    if not found or s.get("state") != "finished":
        raise PermissionError("這次觀察沒有完整讀到粉專清單，沒有可以確認的")
    names = list(found[-1].get("pages_listed") or [])
    kept = identity.remember_pages(consent.get("platform") or "facebook", names, consent.get("identity") or "")
    s["pages_confirmed"] = {"at": time.time(), "count": len(names), "by": "owner"}
    for f in s["findings"]:
        f.pop("pages_unconfirmed", None)
    _save(s)
    return {"ok": True, "pages": list(kept or names)}


def _observe_page(guard: ReadOnlyGuard, handle: str, consent: dict, evidence_dir: Optional[Path], step: str) -> dict:
    """The screen as it is: the whole UIA read, the page text, and the OCR of a picture of
    the session's own window (deleted at once on a real site)."""
    from app.browser import runtime_router

    # A page just opened (and a browser profile whose accessibility tree is only built on
    # the first ask) reads nearly empty: the first real look at Facebook found no control at
    # all and held as 「interface unrecognized」. Read again until two reads agree on a page
    # that has something on it - reading only, nothing pressed.
    elements: list = []
    text = ""
    for attempt in range(READ_ATTEMPTS):
        guard("browser_snapshot", {"goal": "帳號 身分 發文 相片 社團"})
        page = guard("browser_read_page", {"max_chars": 20000})
        now_text = str((getattr(page, "data", None) or {}).get("text") or "")
        now = runtime_router.page_controls()
        settled = (len(now) >= MIN_CONTROLS and abs(len(now) - len(elements)) <= max(3, len(now) // 10)
                   and attempt > 0)
        elements, text = now, now_text
        if settled or not READ_GAP_S:
            break
        time.sleep(READ_GAP_S)
    ocr_lines: list[str] = []
    try:
        if consent.get("where") == OWNER_TAB:
            # The owner's own window: no picture of it is taken at all (its tab strip,
            # bookmarks and anything else it shows are not this task's).
            raise LookupError("no picture of the owner's window")
        from app.desktop import window_capture
        from app.media import ocr

        cap = window_capture.capture_window(handle)
        if cap.get("ok") and cap.get("path"):
            pic = Path(cap["path"])
            ocr_lines = ocr.read_lines(pic, timeout=60) or []
            if consent.get("local") and evidence_dir:
                Path(evidence_dir).mkdir(parents=True, exist_ok=True)
                (Path(evidence_dir) / f"{step}.png").write_bytes(pic.read_bytes())
            pic.unlink(missing_ok=True)              # never kept where it was taken
    except Exception:  # noqa: BLE001 - no picture: the read alone decides
        pass
    elements, containment = _with_dialog_membership(handle, elements)
    return {"url": runtime_router.current_address() or consent["url"], "elements": elements, "text": text,
            "containment": containment,
            "ocr_lines": ocr_lines, "source": "uia" if consent.get("where") == OWNER_TAB else "uia+ocr"}


def _with_dialog_membership(handle: str, elements: list) -> tuple[list, str]:
    """Each control marked with the dialogs it is INSIDE, by the accessibility tree (reading
    only). What merely lies under a dialog's box - the page behind an open composer - is not in
    it. Returns the controls and how containment is known: "ancestry", or "position" when the
    tree could not be asked (then nothing that needs to know what is IN a composer goes on)."""
    try:
        from app.browser import windows_uia_bridge as bridge

        got = bridge.dialog_membership(handle)
    except Exception:  # noqa: BLE001 - not read is said
        got = {"available": False}
    if not got.get("available"):
        return elements, "position"
    inside: dict[str, list[str]] = {}
    for d in got.get("dialogs") or []:
        for member in d.get("members") or []:
            inside.setdefault(str(member), []).append(str(d.get("runtime_id") or ""))
    marked = [{**e, "dialogs": inside[str(e.get("runtime_id"))]} if isinstance(e, dict) and str(e.get("runtime_id") or "") in inside
              else e for e in elements]
    return marked, "ancestry"


def looked_for(names: list[str], listed: list[str]) -> list[dict[str, Any]]:
    """Whether each Page the owner asked about is in the list read. 「Not listed」 is only
    that: a Page may be deactivated, waiting to be deleted, or managed by another account -
    an empty list never says it was deleted for good."""
    def norm(x: str) -> str:
        return "".join(str(x or "").split()).casefold()

    have = [norm(n) for n in listed or []]
    out = []
    for n in names:
        want = norm(n)
        hit = bool(want) and any(want == h or (len(h) >= 4 and (h in want or want in h)) for h in have)
        out.append({"name": n, "listed": hit,
                    "note": "" if hit else "這個帳號的清單裡沒有列出；不代表已經永久刪除（可能停用、在刪除等待期，或屬於另一個帳號）"})
    return out


def form_and_pages(obs: dict, platform: str, *, remember: bool = True, account: str = "") -> dict[str, Any]:
    """What a look may add about creating a Page (2026-12-04), stored like the rest - no page
    text, no field VALUES:
      * `pages_listed`: the owner's own Pages, when the look is their 「你管理的粉絲專頁」 list
        (kept, so creating one that already exists is refused - action_authorization);
      * `form`: a form's fields by their UI labels (role, required, type-ahead, filled or not),
        the chosen tokens a type-ahead holds, the controls that would create something, and
        whether the P0b creation check could read the form whole (`creation_check`)."""
    from app.browser import page_privacy
    from app.safety import action_authorization as aa
    from app.safety import outward_controls as oc
    from app.social import identity, pages as social_pages

    out: dict[str, Any] = {}
    els = [e for e in obs.get("elements") or [] if isinstance(e, dict)]
    url = str(obs.get("url") or "")
    if social_pages.OWN_PAGES.get(platform) and "your_pages" in url:
        names = social_pages.page_names_from("\n".join(str(e.get("name") or "") for e in els)
                                             or str(obs.get("text") or ""))
        out["pages_listed"] = identity.remember_pages(platform, names, account) if remember else list(names)
    fields = []
    for e in els:
        role, name = str(e.get("role") or "").lower(), " ".join(str(e.get("name") or "").split())
        if role not in aa._FIELD_ROLES:                       # noqa: SLF001
            continue
        fields.append({"label": page_privacy.redact(name)[0][:60], "role": role,
                       "required": bool(aa._REQUIRED_RE.search(name)),                       # noqa: SLF001
                       "type_ahead": role == "combobox" or bool(e.get("suggests"))
                       or bool(aa._TYPE_AHEAD_RE.search(name)),                              # noqa: SLF001
                       "filled": bool(str(e.get("value") or "").strip())})
    creating = [" ".join(str(e.get("name") or "").split()) for e in els
                if oc.creates(str(e.get("name") or "")) and str(e.get("role") or "").lower() in ("button", "link")]
    if fields or creating:
        problem = aa.creation_problem(els, platform)
        out["form"] = {"fields": fields[:20],
                       "chosen": [page_privacy.redact(c)[0][:40] for c in aa.selections_of(els)][:10],
                       "create_controls": creating[:5],
                       "creation_check": problem[0] if problem else "readable"}
    return out


# ── the owner's own screenshot (the user-guided way: no access to the site at all) ──
def recognize_screenshot(path: str, expected: Optional[dict] = None) -> dict[str, Any]:
    """Recognise a screenshot the owner took (Windows' own OCR, on this computer). The
    picture is read, never copied or kept; the answer is the redacted recognition."""
    from app.media import ocr

    p = Path(path)
    if not p.is_file() or p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".bmp"):
        raise FileNotFoundError("找不到這張截圖（要 png 或 jpg）")
    lines = ocr.read_lines(p, timeout=90)
    if lines is None:
        return {"decision": recognize.HOLD, "hold_reasons": ["ocr_unavailable"]}
    rec = recognize.recognize({"url": "", "elements": [], "ocr_lines": lines, "source": "screenshot"}, expected)
    e = expected or {}
    return recognize.redacted(rec, names=[e.get("identity") or "", *(e.get("identity_aliases") or []),
                                          e.get("group_name") or ""])


# ── the observation profile: the owner signs in there by hand, and can remove it ───
SIGN_IN_PAGES = {"facebook": "https://www.facebook.com/", "instagram": "https://www.instagram.com/",
                 "threads": "https://www.threads.com/"}


def open_for_sign_in(platform: str) -> dict[str, Any]:
    """Open the observation profile's browser at the platform's home page so the OWNER
    can sign in to the test account by hand. 小言 reads nothing in it and types nothing;
    the window is the owner's to use and close. Real sites only once they are allowed."""
    import subprocess

    if platform not in SIGN_IN_PAGES:
        raise ValueError("不認得的平台")
    if not real_sites_enabled():
        raise PermissionError("真實社群網站的觀察還沒開放（要等你明確同意開始 M9-C 真實觀察）")
    from app.browser import job_window

    inst = job_window._installed_browser()
    if not inst or not inst.get("executable_path"):
        raise RuntimeError("找不到已安裝的瀏覽器")
    Path(profile_dir()).mkdir(parents=True, exist_ok=True)
    subprocess.Popen([inst["executable_path"], f"--user-data-dir={profile_dir()}", "--no-first-run",
                      "--no-default-browser-check", "--new-window", SIGN_IN_PAGES[platform]], close_fds=True)
    return {"ok": True, "message": "已開啟小言觀察用的瀏覽器視窗，請你自己登入測試帳號，完成後關掉那個視窗。小言不會讀取或輸入任何東西。"}


def forget_profile() -> dict[str, Any]:
    """Remove the observation profile (its sign-ins, cookies, history). Refused while a
    session is running."""
    import shutil

    if any(s.get("state") == "running" for s in sessions(50)):
        return {"ok": False, "message": "還有觀察正在進行，先停止再刪"}
    shutil.rmtree(profile_dir(), ignore_errors=True)
    gone = not Path(profile_dir()).exists()
    return {"ok": gone, "message": "已刪除小言觀察用的瀏覽器設定檔（登入狀態、cookie、紀錄都清掉了）" if gone
            else "設定檔還在使用中（可能有視窗沒關），關掉後再試"}
