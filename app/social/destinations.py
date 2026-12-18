"""Where a post goes, who it is posted as, and how much of it 小言 may do by itself.

A destination is one place an assignment publishes to: a Facebook Page, a personal
Facebook profile, a Facebook Group, an Instagram account, a Threads account. Each one is
an assignment of its own (identity, permissions, schedule, publishing state, style,
media, history); a group of them is one instruction from the owner (app/assignments/
engine.create_group). An approval given for one destination never counts for another.

How the final 「發佈」 is pressed is decided per destination (`MODES`), and never beyond
what the platform is known to allow (`PLATFORMS`, from Meta's public terms and developer
pages, checked 2026-11-16):

  automatic      小言 presses publish itself, then verifies on screen
  owner_presses  小言 does everything visible up to the press - opens the composer, checks
                 the identity, types, attaches, fills the required choices - and the
                 OWNER presses; 小言 then verifies on screen (user-assisted completion)
  draft_only     小言 writes and checks the draft; the owner posts it

A local mock site may use any mode. On a real platform, operating the account through
its screen without the platform's permission is not established (Meta's terms forbid
「automated means」 without permission; an official API exists only for Pages,
Instagram professional accounts and Threads), so no real destination is `automatic`:
the most it gets is `owner_presses`, until the owner and the platform's permission
decide otherwise. No real destination is operated in this milestone at all.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

AUTOMATIC, OWNER_PRESSES, DRAFT_ONLY = "automatic", "owner_presses", "draft_only"
_ORDER = (DRAFT_ONLY, OWNER_PRESSES, AUTOMATIC)
MODES = {
    AUTOMATIC: "小言自己按發佈，再看畫面確認",
    OWNER_PRESSES: "小言把貼文放好，最後的「發佈」由你本人按，小言再確認",
    DRAFT_ONLY: "小言只準備草稿，由你自己發",
}
KINDS = {"page": "粉絲專頁", "profile": "個人檔案", "group": "社團", "account": "帳號"}

# What is publicly known about each platform (no claim beyond these pages). The most a
# REAL destination may be operated with is `real_max`.
PLATFORMS: dict[tuple[str, str], dict[str, Any]] = {
    ("facebook", "page"): {
        "official_api": "有：Pages API（/{page-id}/feed，需要 pages_manage_posts 權限與應用程式審查）",
        "screen_operation": "不明：Meta 服務條款 3.2 禁止未經許可以自動化方式存取",
        "real_max": OWNER_PRESSES},
    ("facebook", "profile"): {
        "official_api": "沒有：個人檔案發文的 publish_actions 權限 2018 年已移除",
        "screen_operation": "不明：同上條款；個人帳號更容易被判定為自動化",
        "real_max": OWNER_PRESSES},
    ("facebook", "group"): {
        "official_api": "沒有：社團發文的 publish_to_groups 權限 2024-04-22 已移除",
        "screen_operation": "不明：同上條款；社團還有自己的規則與管理員審核",
        "real_max": OWNER_PRESSES},
    ("instagram", "account"): {
        "official_api": "只限專業帳號：Instagram Content Publishing API（24 小時內有發文數上限）",
        "screen_operation": "不明：Meta 條款同上；上傳視窗本身讀不到內容，需要看畫面",
        "real_max": OWNER_PRESSES},
    ("threads", "account"): {
        "official_api": "有：Threads API（threads_content_publish，24 小時內有發文數上限）",
        "screen_operation": "不明：Threads 使用條款禁止未經許可的自動化程式",
        "real_max": OWNER_PRESSES},
}


def is_local(url: str) -> bool:
    host = (urlparse(url or "").hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1") or host.endswith(".localhost") or host.endswith(".test")


def bound(destination: dict) -> bool:
    """Is this destination tied to its page? A local mock page is, by its address. A real
    one only after the binding step wrote down what it checked on screen (`bound`): a Page
    name the owner typed, or an address alone, is not an account 小言 has seen (Phase 3)."""
    url = str(destination.get("entry_url") or "")
    if not url:
        return False
    return True if is_local(url) else not binding_problem(destination)


def binding_problem(destination: dict) -> str:
    """Why this destination's binding does not hold for the address it now has ("" when it
    does). A binding is the owner's yes to ONE look at ONE address for ONE identity:

      * made on a local test page, it says nothing about a real address;
      * made for another address, name, kind or platform, it is not this destination's;
      * not the owner's own, or not based on a sign that names who posts, it is none.

    (A local test page needs no record: it is the test's own page.)"""
    url = str(destination.get("entry_url") or "")
    rec = destination.get("bound")
    if not url:
        return "no_address"
    if not isinstance(rec, dict) or not rec.get("at"):
        return "no_binding_record"
    if rec.get("by") != "owner":
        return "not_confirmed_by_the_owner"
    if rec.get("local") or is_local(str(rec.get("address") or "")):
        return "bound_on_a_test_page_only"
    if rec.get("identity_strength") != "strong":
        return "identity_was_not_named_on_screen"
    try:
        from app.social import binding

        same_address = binding.normal_address(url) == str(rec.get("address") or "")
    except Exception:  # noqa: BLE001 - what cannot be compared is not the same
        same_address = False
    if not same_address:
        return "bound_to_another_address"
    for key in ("platform", "kind", "name"):
        if str(rec.get(key) or "") != str(destination.get(key) or ""):
            return f"bound_for_another_{key}"
    return ""


def facts(destination: dict) -> dict[str, Any]:
    key = (str(destination.get("platform") or ""), str(destination.get("kind") or "account"))
    return PLATFORMS.get(key) or {"official_api": "不明", "screen_operation": "不明", "real_max": DRAFT_ONLY}


def effective_mode(destination: dict) -> str:
    """The mode this destination is actually operated in: what the owner set, never more
    than the platform allows for a real destination. A destination with no page to open
    is draft-only."""
    asked = str(destination.get("mode") or AUTOMATIC)
    if asked not in _ORDER:
        asked = DRAFT_ONLY
    url = str(destination.get("entry_url") or "")
    if not url:
        return DRAFT_ONLY
    if is_local(url):
        return asked
    cap = str(facts(destination).get("real_max") or DRAFT_ONLY)
    return asked if _ORDER.index(asked) <= _ORDER.index(cap) else cap


def describe(destination: dict) -> dict[str, Any]:
    """For the overview page: who, where, and what 小言 does vs. what the owner does."""
    mode = effective_mode(destination)
    asked = str(destination.get("mode") or AUTOMATIC)
    local = is_local(str(destination.get("entry_url") or ""))
    you = []
    if mode == OWNER_PRESSES:
        you.append("按最後的「發佈」")
    if mode == DRAFT_ONLY:
        you.append("自己貼上並發佈")
    you += ["登入、驗證碼、帳號警告", "同意規則或條款", "核准含事實的貼文"]
    if str(destination.get("kind")) == "group":
        you.append("社團管理員的審核（平台那邊）")
    return {"platform": destination.get("platform"), "kind": destination.get("kind"),
            "kind_zh": KINDS.get(str(destination.get("kind") or ""), "帳號"), "name": destination.get("name"),
            "mode": mode, "mode_zh": MODES[mode], "asked_mode": asked, "limited": mode != asked,
            "local": local, "xiaoyan_does": _xiaoyan_does(mode), "you_do": you,
            "platform_facts": facts(destination)}


def _xiaoyan_does(mode: str) -> list[str]:
    base = ["規劃主題、撰寫並查核", "挑已授權資料夾裡的素材"]
    if mode == DRAFT_ONLY:
        return base + ["準備好草稿給你"]
    seen = ["開自己的瀏覽器視窗", "確認發文身分（必要時切換到這個身分）", "打字、附加素材、選必填項目"]
    if mode == OWNER_PRESSES:
        return base + seen + ["等你按發佈後在畫面上確認"]
    return base + seen + ["按發佈", "在畫面上確認發出、不重複發"]


def browser_profile(destination: dict) -> str:
    """The browser profile a destination is operated in: 小言's own (the one the owner signs
    in to by hand for this purpose - app/social/observation.profile_dir), never the owner's
    everyday profile with its saved sign-ins and sessions (M9-C / M9-D account isolation)."""
    from app.social import observation

    return observation.profile_dir()
