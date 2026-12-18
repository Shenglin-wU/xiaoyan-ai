"""Social account tools: who posts, a week of posts booked, new comments and replies,
and how the posts did. Over app/social; every page is the owner's own, in their Chrome.

The page readers stay STAGED until each is checked on the owner's real Facebook / Threads / Instagram (the
owner, 2026-11-05: 「先把程式寫好，等你空出電腦再實測」): registered and runnable,
never offered to the model before that evidence exists.
"""

from __future__ import annotations

import logging
import re
import time

from app.social import identity, insights, pages, replies, schedule
from app.tools import results
from app.tools.contracts import STABLE, STAGED, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

logger = logging.getLogger(__name__)

_PLATFORMS = list(replies.SUPPORTED)
_NAMES = schedule.PLATFORM_WORDS


def _platform(payload: dict) -> str:
    return str(payload.get("platform") or "").strip().lower()


def _available() -> bool:
    return True


def _why(reason: str) -> str:
    return {"login_required": "那個平台在 Chrome 上是登出狀態，請先登入，登入後跟我說一聲。",
            "no_page_text": "頁面打開了，但讀不到內容（可能還在載入）。",
            }.get(reason, f"沒辦法打開或讀取那個頁面（{reason}）。")


# ── who posts ────────────────────────────────────────────────────────────────────
def _confirm_account(payload: dict) -> ToolResult:
    """The owner said which account is theirs on a platform (asked first, naming it). It is
    what a post, a reply or an upload is checked against on the page before it goes out."""
    from app.safety import action_authorization as aa

    from app.browser import task_binding

    platform, name = _platform(payload), " ".join(str(payload.get("name") or "").split())
    if platform not in aa.PLATFORM_HOSTS or not name:
        return results.fail("missing_account", "要記哪個平台的哪個帳號？平台和帳號名稱都要有。")
    kind = "page" if str(payload.get("as") or "") == "page" else "person"
    # The account the screen showed a moment ago in this conversation, by its own profile: the
    # owner's yes binds THAT profile (a keyed hash; the address is never kept).
    seen = aa.candidate(task_binding.task_key(), platform, name) if kind == "person" else None
    aa.confirm(platform, name, kind=kind, source="owner",
               profile_key=(seen or {}).get("key", ""), profile_kind=(seen or {}).get("kind", ""))
    if seen:
        aa.note_candidate(task_binding.task_key(), platform, "", "", "")
    kept = any(a.get("name") == name for a in aa.confirmed(platform))
    bound = bool(seen) and kept
    later = ("之後我每次都會自己用這個帳號的個人檔案核對，不一樣就先停下來問你。" if bound else
             "之後發文、回覆或上傳之前，我會先核對畫面上是不是這個帳號，不是就不會送出。")
    return results.ok(f"記下了：你在 {aa.platform_name(platform)} 的帳號是「{name}」。" + later,
                      {"platform": platform, "account": name, "kind": kind, "bound_to_profile": bound},
                      executed=True, verified=kept,
                      verification_evidence=(["account_confirmed"] + (["bound_to_profile"] if bound else []))
                      if kept else [])


def _confirmed_list(payload: dict) -> ToolResult:
    """The accounts the owner confirmed, for the owner to see (no profile key, no address)."""
    from app.safety import action_authorization as aa

    rows = aa.listed_for_owner(_platform(payload) if _platform(payload) in aa.PLATFORM_HOSTS else "")
    if not rows:
        return results.ok("還沒有確認過任何社群帳號。", {"accounts": []}, executed=True, verified=True)
    lines = [f"{aa.platform_name(r['platform'])}：「{r['name']}」" + ("（粉絲專頁）" if r["kind"] == "page" else "")
             + ("，會用它自己的個人檔案核對" if r["bound_to_profile"] else "，只記了名稱") for r in rows]
    return results.ok("你確認過的帳號：\n" + "\n".join(lines) + "\n要撤銷就跟我說「忘掉我的 Facebook 帳號」。",
                      {"accounts": rows}, executed=True, verified=True)


def _forget_confirmed(payload: dict) -> ToolResult:
    """The owner takes a confirmation back: from then on that account is asked about again."""
    from app.safety import action_authorization as aa

    platform, name = _platform(payload), " ".join(str(payload.get("name") or "").split())
    if platform not in aa.PLATFORM_HOSTS:
        return results.fail("missing_account", "要撤銷哪個平台的帳號確認？")
    removed = aa.forget_account(platform, name)
    left = [a for a in aa.confirmed(platform) if not name or a.get("name") == name]
    text = (f"已撤銷你在 {aa.platform_name(platform)} 確認過的帳號" + (f"「{name}」" if name else "")
            + "；下次需要時我會再問你一次。") if removed else "沒有找到要撤銷的帳號確認。"
    return results.ok(text, {"platform": platform, "removed": removed}, executed=True, verified=not left,
                      verification_evidence=["account_forgotten"] if removed and not left else [])


def _accounts(payload: dict) -> ToolResult:
    action = str(payload.get("action") or "")
    if action == "confirm":
        return _confirm_account(payload)
    if action == "confirmed":
        return _confirmed_list(payload)
    if action == "forget":
        return _forget_confirmed(payload)
    platform = _platform(payload)
    if platform not in _PLATFORMS:
        return results.fail("unsupported_platform", "目前支援 Facebook、Threads（脆）、Instagram。")
    url = pages.OWN_PAGES.get(platform)
    if not url:
        return results.ok(f"{_NAMES[platform]}用你登入的那個帳號發文（要換帳號就在平台上切換）。",
                          {"platform": platform, "pages": []}, executed=False, verified=True,
                          verification_evidence=["single_identity_platform"])
    # The work window this read may open stays the task's for the rest of the task: closing it
    # here, mid-task, made the next step open a second window, left open at the end (live
    # run 2026-12-04). It is closed when the task is over, by whoever ends it.
    read = pages.open_and_read(url)
    if read.get("reason") == "no_page_text":
        # The list read before Facebook had drawn it (fill-only live run 2, 2026-12-05: the
        # first call failed here and the model opened Facebook again in a tab of its own).
        # Read once more in the same tab; nothing is opened again.
        time.sleep(PAGE_SETTLE_S)
        read = pages.read_here()
    check = {"pages_read_ok": bool(read.get("ok"))}
    # What the pages of this check showed (in memory only): a verification, a sign-in page or
    # an account warning still on them lifts no pause, whoever the account turns out to be.
    shown: list[str] = [str(read.get("text") or ""), *[str(c) for c in read.get("controls") or []]]
    account = _account_on_page(platform) if read.get("ok") else {}
    from app.safety import action_authorization as aa

    # An account bound to its profile is checked by that profile every time: a name on the
    # Pages list (or two confirmed accounts of one name) never settles it.
    by_profile = aa.bound_to_profile(platform) and account.get("status") in ("ok", "several_confirmed")
    # A name on the list with nothing confirmed yet ("seen") is read at /me too: the one
    # question binds the account's own profile, not a display name.
    first = account.get("status") == "seen" and not aa.confirmed(platform)
    if read.get("ok") and (account.get("status") == "unknown" or by_profile or first)             and pages.SAYS_WHO.get(platform):
        # The Pages list names nobody (the second live run: 「看不出現在登入的是哪個帳號」), and
        # neither did the feed (the creation-form run). The account's own profile (/me) is
        # read for that, in the same tab (a new tab there was a tab more to account for).
        who = pages.open_and_read(pages.SAYS_WHO[platform], same_tab=True)
        check["profile_opened"] = who.get("reason") != "open_failed" and (
            bool(who.get("ok")) or who.get("reason") in ("no_page_text", "login_required"))
        shown += [str(who.get("text") or ""), *[str(c) for c in who.get("controls") or []]]
        if who.get("ok"):
            account = _profile_account(platform, who, check)
            if account.get("status") == "unknown" and check.get("reason") in _STILL_DRAWING:
                # Still being drawn: read the same page once more (no new open).
                time.sleep(PAGE_SETTLE_S)
                again = pages.read_here()
                if again.get("ok"):
                    check["read_again"] = True
                    account = _profile_account(platform, again, check)
        else:
            check["page_loaded"] = False
            check["reason"] = "profile_not_loaded" if check["profile_opened"] else "profile_not_opened"
    elif not read.get("ok"):
        check["reason"] = "pages_list_unreadable"
    else:
        check.setdefault("reason", "named_on_pages_list" if account.get("status") == "ok" else
                         str(account.get("status") or "unknown"))
    status = str(account.get("status") or "unknown")
    check["final_status"] = status
    check.setdefault("reason", status)
    if account:
        account["check"] = check
    from app.agent import turn_context

    turn_context.note_account_check(platform, status)
    logger.info("account check %s: %s", platform,
                " ".join(f"{k}={check[k]}" for k in _CHECK_KEYS if k in check))
    if not read.get("ok"):
        return results.fail(read.get("reason", "open_failed"), _why(read.get("reason", "")),
                            data={"platform": platform, "account": {"status": "unknown", "check": check}})
    names = pages.page_names_from("\n".join(read.get("controls") or []) or read["text"])
    if account.get("status") == "ok":
        # The page itself names the account the owner confirmed: only then is the list kept
        # as the owner's Pages (they refuse creating a duplicate later).
        # Kept under the account it was read under: 「ok」 means the page named the ONE
        # account the owner confirmed here (two confirmed ones read 「several_confirmed」), or the
        # one its own profile matched.
        mine = [a["name"] for a in aa.confirmed(platform) if (a.get("kind") or "person") == "person"]
        owner = str(account.get("confirmed_as") or (mine[0] if len(mine) == 1 else ""))
        kept = identity.remember_pages(platform, names, owner)
        from app.social import account_guard

        resumed_note = ""
        check = account.get("check") or {}
        by_profile = "profile_identifier" in (str(account.get("basis") or ""), str(check.get("basis") or "")) \
            and str(check.get("profile_match") or account.get("profile_match") or "") == "same"
        trouble = account_guard.trouble_shown(chr(10).join(x for x in shown if x))
        if account_guard.note_account_verified(platform, owner, by_profile=by_profile, page_trouble=trouble):
            # The owner had said to resume after a security verification or a wrong account:
            # the account is checked again here, so the platform's automation goes on.
            resumed_note = f"已重新核對帳號「{owner}」，{account_guard.name_of(platform)} 的自動操作恢復了。"
        elif account_guard.awaiting_account_check(platform):
            # Still held: a security or wrong-account pause is lifted only by the account's
            # own profile identifier, and this check matched it by the name the page shows.
            was = ("登入了錯的帳號" if (account_guard.paused(platform) or {}).get("kind")
                   == account_guard.WRONG_ACCOUNT else "帳號安全驗證")
            still = {"account_warning": "頁面上還有帳號警告", "security_challenge": "頁面上還在要求安全驗證",
                     "login_required": "頁面還在要求登入", "unreadable": "頁面的狀況判斷不出來"}.get(trouble, "")
            resumed_note = (f"{account_guard.name_of(platform)} 的自動操作還沒有恢復：上次是因為{was}而暫停，"
                            + (f"而這次核對時{still}，要等它消失才能恢復。" if still else
                               "要用帳號自己的個人檔案識別核對才算數，這次只比對到顯示的名稱。"))
        text = ("你可以用個人帳號，或這些粉絲專頁發文：" + "、".join(kept)) if kept else \
            "沒有在你的專頁清單裡讀到粉絲專頁，發文會用個人帳號。"
        text = resumed_note + text
        return results.ok(text, {"platform": platform, "pages": kept, "account": account}, executed=True,
                          verified=True, verification_evidence=[f"pages_read:{len(kept)}", "account:on_screen"])
    listed = "、".join(names) if names else "（清單裡沒有粉絲專頁）"
    text = f"讀到的粉絲專頁：{listed}。" + str(account.get("note") or "") + "這份清單還沒記成你的粉專。"
    offer = _offer(platform, account)
    if offer:
        account["offer_confirmation"] = offer
        text += _OFFER_NEXT.format(platform=platform, name=offer)
    return results.ok(text, {"platform": platform, "pages_unconfirmed": names, "account": account},
                      executed=True, verified=False,
                      verification_evidence=[f"pages_read:{len(names)}", f"account:{account.get('status', 'unknown')}"])


def _offer(platform: str, account: dict) -> str:
    """The name to ask about once, or "": only an account this check read at its own profile,
    with one identity acting (a screen candidate), that is not already the confirmed one."""
    from app.browser import task_binding
    from app.safety import action_authorization as aa

    if account.get("status") not in ("seen", "mismatch"):
        return ""
    cand = aa.candidate(task_binding.task_key(), platform)
    return str(cand["name"]) if cand else ""


def _account_on_page(platform: str) -> dict:
    """Who the page just read says is signed in, against the account the owner confirmed on
    this platform. Only a sign that NAMES the account counts (an avatar is on every post of
    that person in anyone's feed)."""
    from app.browser import runtime_router
    from app.safety import action_authorization as aa
    from app.social import recognize

    mine = [a["name"] for a in aa.confirmed(platform) if (a.get("kind") or "person") == "person"]
    if len(mine) > 1:
        return {"status": "several_confirmed", "seen": [],
                "note": "你在這個平台確認過不只一個帳號，我分不出這一頁該是哪一個。"}
    st = recognize.identity_status(runtime_router.page_controls(), "", mine[0] if mine else "")
    status, seen = str(st.get("status") or "unknown"), list(st.get("seen") or [])
    shown = "、".join(seen[:2])
    notes = {
        "weak_ok": f"畫面上只看到「{shown}」的大頭貼，沒有寫明登入的是哪個帳號，所以還不能確認是你的帳號。",
        "mismatch": f"畫面上登入的是「{shown}」，不是你確認過的帳號。",
        "conflict": f"畫面上同時出現不只一個帳號（{shown}），看不出登入的是哪一個。",
        "seen": f"畫面上顯示的帳號是「{shown}」；你還沒確認過這是不是你在這個平台的帳號，"
                f"跟我說「我的 Facebook 帳號是○○」我就記下。",
        "unknown": "畫面上看不出現在登入的是哪個帳號。",
    }
    return {"status": status, "seen": seen[:2], "note": notes.get(status, "")}


_PROFILE_TITLE_RE = re.compile(r"^\s*(?:\(\d+\+?\)\s*)?(.+?)\s*[|｜]\s*Facebook\s*(?:-\s*Google Chrome)?\s*$")
_NOT_A_NAME_RE = re.compile(r"^(?:Facebook|動態消息|首頁|個人檔案|你的個人檔案|貼文|關於|相片|朋友|影片|Reels|更多|"
                            r"登入|通知|Messenger|Marketplace|搜尋.*|Profile|Home|Posts|About|Photos|Friends)$", re.I)


# What an account check says about itself - states and counts only, never a name, a title or
# page text (2026-12-05: the second fill-only run said 「unknown」 and nothing told why).
_CHECK_KEYS = ("pages_read_ok", "profile_opened", "page_loaded", "read_again", "title_read", "title_name_found",
               "headings", "headings_usable", "heading_matches_title", "headings_with_level", "main_headings",
               "headings_source", "headings_offscreen", "address_ok", "moved_from_me", "matches_approved", "basis",
               "composer_source", "census_complete", "composer_entries", "composer_names", "posting_identities",
               "posting_identity_differs", "supporting_title", "supporting_heading",
               "me_address", "me_address_names_one_account", "identity_control_roles", "identity_control_uses",
               "identity_controls_whole_name", "identity_controls_offer_switch", "identity_control_names",
               "identity_controls_match_approved", "bare_composer_entries", "switch_controls", "identity_diagnosis",
               "profile_read", "acting_identity", "profile_match",
               "final_status", "reason")
# Reasons a page may simply not have been drawn yet: read once more before saying unknown.
_STILL_DRAWING = ("no_title", "title_has_no_name", "no_headings", "no_usable_heading", "no_single_main_heading",
                  "page_not_read_whole")
# Where /me must NOT have ended for the page to be the account's own profile.
_NOT_A_PROFILE_PATH_RE = re.compile(r"^/(?:login|checkpoint|recover|r\.php|help|pages|groups|watch|marketplace)?(?:[/?]|$)",
                                    re.I)


def _own_profile_address() -> tuple[bool, bool]:
    """(the task's own work tab shows a Facebook page that can be the account's own profile,
    it moved away from /me). Read from the work window's address bar only - the window this
    task opened; nothing else is read. Neither is known without a work window."""
    from urllib.parse import urlsplit

    from app.browser import task_binding, work_window

    w = work_window.of(task_binding.task_key())
    address = work_window._address(w["handle"]) if w else ""        # noqa: SLF001
    if not address:
        return False, False
    parts = urlsplit(address if "://" in address else "https://" + address)
    host = (parts.hostname or "").lower()
    on_facebook = host == "facebook.com" or host.endswith(".facebook.com")
    path = parts.path or "/"
    moved = path.rstrip("/").lower() != "/me"
    return bool(on_facebook and path not in ("", "/") and not _NOT_A_PROFILE_PATH_RE.match(path)), moved


_SIGN_IN_PATH_RE = re.compile(r"^/(?:login|checkpoint|recover|r\.php)(?:[/?]|$)", re.I)
_USERNAME_RE = re.compile(r"[A-Za-z0-9.]{5,50}")
_NAMES_ONE_ACCOUNT = ("numeric_id", "people_numeric_id", "username")


def _me_address() -> tuple[str, str]:
    """(WHAT KIND of address /me ended on in the task's own tab, the identifying part when the
    kind names one account). The part stays in memory: it is hashed before anything keeps it
    and never logged or returned (2026-12-05)."""
    from urllib.parse import parse_qs, urlsplit

    from app.browser import task_binding, work_window

    w = work_window.of(task_binding.task_key())
    if not w:
        return "no_work_window", ""
    address = work_window._address(w["handle"])                        # noqa: SLF001
    if not address:
        return "no_address", ""
    parts = urlsplit(address if "://" in address else "https://" + address)
    host = (parts.hostname or "").lower()
    if not (host == "facebook.com" or host.endswith(".facebook.com")):
        return "not_facebook", ""
    path = parts.path or "/"
    low = path.rstrip("/").lower()
    segs = [s for s in path.split("/") if s]
    if not segs:
        return "root", ""
    if low == "/me":
        return "stayed_me", ""
    if _SIGN_IN_PATH_RE.match(path):
        return "sign_in_or_check", ""
    if low == "/profile.php":
        pid = "".join(parse_qs(parts.query).get("id", []))
        return ("numeric_id", pid) if pid.isdigit() else ("profile_php_without_id", "")
    if segs[0].lower() == "people" and len(segs) >= 3 and segs[-1].isdigit():
        return "people_numeric_id", segs[-1]
    if _NOT_A_PROFILE_PATH_RE.match(path):
        return "other_section", ""
    if len(segs) == 1 and _USERNAME_RE.fullmatch(segs[0]):
        return "username", segs[0]
    return "other_path", ""


def _me_address_class() -> str:
    """WHAT KIND of address /me ended on in the task's own tab - never the address itself
    (diagnosis, 2026-12-05)."""
    return _me_address()[0]


def _identity_diagnosis(controls: list[dict], platform: str) -> dict:
    """States and counts about who the page says acts - for the record only; no decision is
    taken on them and no name leaves this function (2026-12-05, after the live /me read found
    two identity controls and no composer entry)."""
    from collections import Counter

    from app.safety import action_authorization as aa
    from app.social import recognize

    found = recognize.posting_identity_controls(controls)
    mine = [a["name"] for a in aa.confirmed(platform) if (a.get("kind") or "person") == "person"]
    distinct: list[str] = []
    for c in found:
        if not any(recognize._same_person(c["name"], [d]) for d in distinct):  # noqa: SLF001
            distinct.append(c["name"])
    me = _me_address_class()
    return {
        "me_address": me,
        "me_address_names_one_account": me in ("numeric_id", "people_numeric_id", "username"),
        "identity_control_roles": dict(sorted(Counter(c["role"] for c in found).items())),
        "identity_control_uses": dict(sorted(Counter(c["use"] for c in found).items())),
        "identity_controls_whole_name": sum(1 for c in found if c["whole"]),
        "identity_controls_offer_switch": sum(1 for c in found if c["switch"]),
        "identity_control_names": len(distinct),
        "identity_controls_match_approved": (sum(1 for c in found if recognize._same_person(c["name"], mine))  # noqa: SLF001
                                             if len(mine) == 1 else "no_single_confirmed"),
        "bare_composer_entries": recognize.bare_composer_entries(controls),
        "switch_controls": recognize.switch_controls(controls),
    }
PAGE_SETTLE_S = 3.0


def _profile_account(platform: str, read: dict, check: dict) -> dict:
    """Who the account's own profile (/me, in the task's own tab) says is signed in. The
    composer entry 「○○，在想些什麼？」 names the account that would post, read from the WHOLE
    page (it may be off screen); the title / main heading check stays as supporting evidence
    and as the way when the page shows no composer entry. Never a guess."""
    from app.browser import runtime_router

    check.pop("reason", None)
    check.pop("basis", None)
    census = runtime_router.page_census()
    account = _composer_account(platform, read, check, census=census)
    if account is None:
        account = _account_from_own_profile(platform, read, check)
    return _checked_against_profile(platform, account, census, check)


# ── the account the owner confirmed once, checked again by its own profile ────────────────────
_NOTE_FIRST = ("畫面上登入的是「{name}」（也讀到了這個帳號自己的個人檔案）。這是第一次在這台電腦核對這個平台的帳號，"
               "我會問你一次要不要把它記成你的帳號（會寫出帳號和授權範圍），你同意就記下；"
               "之後我每次都會自己核對，不用再告訴我你是誰。")
_NOTE_CHANGED = ("現在登入的帳號跟你上次確認的不一樣（可能換了帳號、改了使用者名稱，或是同名的另一個帳號），"
                 "所以我先停下來。畫面上的帳號是「{name}」；我會問你一次要不要也把它記成你的帳號。")
_NOTE_RENAMED = ("這是你上次確認的那個帳號，但畫面上的名稱變成「{name}」，跟記錄的不一樣，所以我先停下來；"
                 "我會問你一次要不要用新的名稱重新記下。")
# Said to the model, not shown: the ONE question is safety's own (owner, 2026-12-06: the first
# authorization is one explicit yes, to a question that shows the account and what it covers).
_OFFER_NEXT = ("下一步：直接呼叫 social_accounts（action=confirm、platform={platform}、name=「{name}」），"
               "系統會問使用者一次（寫出帳號和授權範圍），他同意才記下；不要先用文字問他，也不要改名稱。")
_NOTE_ACTING = "頁面上說目前操作的身分不只一個，或不是這個帳號本人（可能切換成了粉絲專頁），所以還不能確認。"


def _acting_name(controls: list[dict]) -> tuple[str, str]:
    """(the one account the page says acts as, why not) from the controls that name who would
    comment / post / currently act. Every such control must name the SAME account; any other
    name (a Page selected as the acting identity, a switch) means the person is not confirmed
    as the one acting."""
    from app.social import recognize

    # Only controls whose WHOLE name is the phrase (a comment box 「以○○的身分留言」, 「目前身分：○○」):
    # the same words inside a post are somebody's sentence, not the page saying who acts.
    found = [c for c in recognize.posting_identity_controls(controls) if c.get("whole")]
    if not found:
        return "", "no_acting_identity"
    names: list[str] = []
    for c in found:
        if not any(recognize._same_person(c["name"], [n]) for n in names):          # noqa: SLF001
            names.append(c["name"])
    if len(names) != 1 or any(c.get("switch") for c in found):
        return "", "acting_identity_ambiguous"
    if not any(c.get("use") in ("comment", "post") for c in found):
        # Only a selector naming someone (「以○○身分」, maybe a Page): not who the person is.
        return "", "no_acting_identity"
    return names[0], ""


# A page that already says two different things about who acts: the profile step never relabels it.
_CONFLICTING = ("composer_names_differ", "posting_identity_differs", "composer_differs_from_page",
                "heading_differs_from_title")


def _checked_against_profile(platform: str, account: dict, census: dict, check: dict) -> dict:
    """The rule (owner, 2026-12-05): the FIRST time, the owner confirms the account the screen
    shows; afterwards 小言 checks it by itself, on every check, against the profile the platform
    itself opened for the signed-in account (/me) and the name the page says acts. A different
    profile, a different acting name, or no profile read where one was bound: stop and ask again.

    A display name alone never tells two same-name accounts apart and never confirms an account
    bound to its profile. This confirms the PERSON account only - acting as a Page needs its own
    evidence at the moment it acts."""
    from app.browser import task_binding
    from app.safety import action_authorization as aa
    from app.social import recognize

    if not aa.is_account_platform(platform):
        return account
    if account.get("status") == "unknown" and check.get("reason") in _CONFLICTING:
        check["profile_match"] = "not_used"           # the page contradicts itself: stays unconfirmed
        return account
    complete = bool(census.get("available") and census.get("complete"))
    controls = list(census.get("controls") or []) if complete else []
    kind, value = _me_address()
    address_ok, _moved = _own_profile_address()
    acting, why_not = _acting_name(controls) if complete else ("", "page_not_read_whole")
    shown = [str(n) for n in (account.get("seen") or []) if n]
    if acting and shown and not recognize._same_person(acting, shown[:1]):       # noqa: SLF001
        acting, why_not = "", "acting_differs_from_profile"
    id_kind = "id" if kind in ("numeric_id", "people_numeric_id") else kind
    key = aa.profile_key(platform, id_kind, value) if (acting and kind in _NAMES_ONE_ACCOUNT and value
                                                      and address_ok) else ""
    check.update(profile_read=bool(key), acting_identity="one" if acting else why_not)
    people = [a for a in aa.confirmed(platform) if (a.get("kind") or "person") == "person"]
    bound = [a for a in people if a.get("profile_key")]
    if not key or not acting:
        if bound:
            # Bound once to its profile: a name on the screen alone no longer confirms it.
            check.update(profile_match="not_read", reason=why_not if not acting else "profile_not_read")
            return {"status": "unknown", "seen": shown, "source": "own_profile_identifier",
                    "note": (_NOTE_ACTING if why_not in ("acting_identity_ambiguous", "acting_differs_from_profile")
                             else "這次在頁面上沒有讀到目前是用哪個身分操作，所以還不能確認是你確認過的帳號。")
                    if not acting else "這次沒有讀到這個帳號自己的個人檔案，所以還不能確認是你確認過的帳號。"}
        check["profile_match"] = "not_read"
        return account
    task = task_binding.task_key()
    same = [a for a in bound if a.get("profile_key") == key]
    if len(same) == 1:
        if recognize._same_person(acting, [same[0]["name"]]):                     # noqa: SLF001
            check.update(profile_match="same", matches_approved=True, basis="profile_identifier", reason="ok")
            aa.note_candidate(task, platform, "", "", "")
            return {"status": "ok", "seen": [acting], "source": "own_profile_identifier", "note": "",
                    "confirmed_as": same[0]["name"], "verified_as": "person"}
        check.update(profile_match="same_profile_other_name", matches_approved=False, reason="name_changed")
        aa.note_candidate(task, platform, acting, key, id_kind)
        return {"status": "mismatch", "seen": [acting], "source": "own_profile_identifier",
                "note": _NOTE_RENAMED.format(name=acting)}
    aa.note_candidate(task, platform, acting, key, id_kind)
    if bound:
        check.update(profile_match="different", matches_approved=False, reason="profile_differs")
        return {"status": "mismatch", "seen": [acting], "source": "own_profile_identifier",
                "note": _NOTE_CHANGED.format(name=acting)}
    if people and not any(recognize._same_person(acting, [a["name"]]) for a in people):  # noqa: SLF001
        check.update(profile_match="none_bound", matches_approved=False, reason="different_account")
        return {"status": "mismatch", "seen": [acting], "source": "own_profile_identifier",
                "note": _NOTE_CHANGED.format(name=acting)}
    # Nothing bound yet (none confirmed, or confirmed by name only): the owner confirms once.
    check.update(profile_match="none_bound", matches_approved=False,
                 reason="first_confirmation" if not people else "confirmed_without_profile")
    return {"status": "seen", "seen": [acting], "source": "own_profile_identifier",
            "note": _NOTE_FIRST.format(name=acting), "first_confirmation": True}


def _composer_account(platform: str, read: dict, check: dict, census: dict | None = None) -> dict | None:
    """The account the composer entry names, from the whole-page census (no cap, on screen or
    not). None = no usable composer sign on the page (not read whole, or no entry) - the
    title / heading check then decides. Otherwise the answer, ok only when:
      * the census was complete and every composer entry names ONE account;
      * no control on the page gives a different posting identity (a Page, a switch);
      * the task's own tab is on the account's own profile page (/me, not a sign-in page);
      * the title and the one main heading, where they name someone, name the same account;
      * exactly one account is confirmed and it is that one.
    A same name inside a post, a comment or a heading is not the entry and counts for nothing."""
    from app.browser import runtime_router
    from app.safety import action_authorization as aa
    from app.social import recognize

    census = census if census is not None else runtime_router.page_census()
    complete = bool(census.get("available") and census.get("complete"))
    controls = list(census.get("controls") or []) if complete else []
    entries = recognize.composer_entry_names(controls)
    distinct: list[str] = []
    for n in entries:
        if not any(recognize._same_person(n, [d]) for d in distinct):          # noqa: SLF001
            distinct.append(n)
    acting = recognize.posting_identity_names(controls)
    check.update(composer_source="whole_page" if complete else "not_read_whole", census_complete=complete,
                 composer_entries=len(entries), composer_names=len(distinct), posting_identities=len(acting))
    try:
        check.update(_identity_diagnosis(controls, platform))
    except Exception:  # noqa: BLE001 - a diagnosis never changes or breaks the check
        check["identity_diagnosis"] = "unavailable"
    if not distinct:
        return None
    unconfirmed = {"status": "unknown", "seen": [], "source": "own_profile_composer",
                   "note": "個人檔案頁的發文框跟頁面上其他地方說的帳號對不起來，所以還不能確認帳號。"}
    if len(distinct) > 1:
        check["reason"] = "composer_names_differ"
        return unconfirmed
    name = distinct[0]
    differs = [a for a in acting if not recognize._same_person(a, [name])]     # noqa: SLF001
    check["posting_identity_differs"] = bool(differs)
    if differs:
        check["reason"] = "posting_identity_differs"         # a Page identity or a switch on the page
        return unconfirmed
    address_ok, moved = _own_profile_address()
    check.update(address_ok=address_ok, moved_from_me=moved)
    if not address_ok:
        check["reason"] = "not_the_own_profile_page"
        return unconfirmed
    # Supporting evidence: the title and the page's one main heading, where they name someone.
    m = _PROFILE_TITLE_RE.match(str(read.get("title") or ""))
    from_title = " ".join(m.group(1).split()) if m else ""
    if from_title and _NOT_A_NAME_RE.match(from_title):
        from_title = ""
    check["supporting_title"] = ("none" if not from_title else
                                 "agrees" if recognize._same_person(from_title, [name]) else "differs")  # noqa: SLF001
    whole = runtime_router.page_headings()
    main = [" ".join(str(h.get("name") or "").split()) for h in whole.get("headings") or []
            if int(h.get("level") or 0) == 1] if whole.get("available") and whole.get("complete") else []
    main = [h for h in main if 2 <= len(h) <= 40 and not _NOT_A_NAME_RE.match(h)]
    check["supporting_heading"] = ("none" if len(main) != 1 else
                                   "agrees" if recognize._same_person(main[0], [name]) else "differs")  # noqa: SLF001
    if "differs" in (check["supporting_title"], check["supporting_heading"]):
        check["reason"] = "composer_differs_from_page"
        return unconfirmed
    check["basis"] = "profile_composer"
    mine = [a["name"] for a in aa.confirmed(platform) if (a.get("kind") or "person") == "person"]
    if len(mine) > 1:
        check.update(matches_approved=False, reason="several_confirmed")
        return {"status": "several_confirmed", "seen": [name], "source": "own_profile_composer",
                "note": "你在這個平台確認過不只一個帳號，我分不出這一頁該是哪一個。"}
    if not mine:
        check.update(matches_approved=False, reason="no_confirmed_account")
        return {"status": "seen", "seen": [name], "source": "own_profile_composer",
                "note": f"你的個人檔案頁發文框寫的帳號是「{name}」；你還沒確認過這是不是你在這個平台的帳號，"
                        f"跟我說「我的 Facebook 帳號是○○」我就記下。"}
    if recognize._same_person(name, mine):                                       # noqa: SLF001
        check.update(matches_approved=True, reason="ok")
        return {"status": "ok", "seen": [name], "source": "own_profile_composer", "note": ""}
    check.update(matches_approved=False, reason="different_account")
    return {"status": "mismatch", "seen": [name], "source": "own_profile_composer",
            "note": f"你的個人檔案頁發文框寫的帳號是「{name}」，不是你確認過的帳號。"}


def _account_from_own_profile(platform: str, read: dict, check: dict | None = None) -> dict:
    """The account's own profile page (facebook.com/me opens the SIGNED-IN account's own
    profile, nobody else's) names it twice: the window title 「名字 | Facebook」 and the page's
    main heading. Both must say the same name - one alone is not taken. The name the owner
    confirmed is only what it is compared with: what the screen says decides (2026-12-04,
    owner: 「使用者提供的 Facebook 顯示名稱只能作為比對依據」). `check` gets what was seen, as
    states and counts (no name)."""
    from app.browser import runtime_router
    from app.safety import action_authorization as aa
    from app.social import recognize

    check = check if check is not None else {}
    title = str(read.get("title") or "")
    m = _PROFILE_TITLE_RE.match(title)
    from_title = " ".join(m.group(1).split()) if m else ""
    if from_title and _NOT_A_NAME_RE.match(from_title):
        from_title = ""
    # The headings of the WHOLE page (on screen or not), when the whole page could be read: the
    # page read the snapshot keeps holds only what is on screen, and the same /me page gave 6
    # headings one time and 1 the next (live, 2026-12-05). Otherwise what is on screen - and
    # then no 「only one main heading」 is concluded from it.
    whole = runtime_router.page_headings()
    whole_read = bool(whole.get("available") and whole.get("complete"))
    if whole_read:
        found = [(" ".join(str(h.get("name") or "").split()), int(h.get("level") or 0), bool(h.get("offscreen")))
                 for h in whole.get("headings") or []]
    else:
        found = [(" ".join(str(c.get("name") or "").split()), int(c.get("heading_level") or 0), False)
                 for c in runtime_router.page_controls() if str(c.get("role") or "").lower() == "heading"]
    every = [(h, lv) for h, lv, _off in found]
    check.update(headings_source="whole_page" if whole_read else "on_screen",
                 headings_offscreen=sum(1 for _h, _lv, off in found if off))
    headings = [(h, lv) for h, lv in every if 2 <= len(h) <= 40 and not _NOT_A_NAME_RE.match(h)]
    agrees = bool(from_title) and any(recognize._same_person(h, [from_title]) for h, _lv in headings)  # noqa: SLF001
    main = [h for h, lv in headings if lv == 1]
    check.update(page_loaded=bool(read.get("ok")), title_read=bool(title.strip()),
                 title_name_found=bool(from_title), headings=len(every), headings_usable=len(headings),
                 heading_matches_title=agrees, headings_with_level=sum(1 for _h, lv in every if lv),
                 main_headings=sum(1 for _h, lv in every if lv == 1))
    name = from_title if agrees else ""
    if agrees:
        check["basis"] = "title_and_heading"
    elif not every:
        check["reason"] = "no_headings"
    elif not headings:
        check["reason"] = "no_usable_heading"
    elif from_title:
        # The title names someone the headings do not: two different answers, none taken.
        check["reason"] = "heading_differs_from_title"
    elif not check["headings_with_level"]:
        check["reason"] = "heading_level_unknown"           # the browser did not say which is the main one
    elif not whole_read:
        check["reason"] = "page_not_read_whole"             # 「the only main heading」 needs the whole page
    elif len(main) != 1:
        check["reason"] = "no_single_main_heading"          # none, or more than one: which is the profile's?
    else:
        # The title names nobody (the live check, 2026-12-05: 「title_has_no_name」 with 6 headings
        # read). The account's own profile is then named by the page's ONE main heading - and
        # only on the page /me opened in this task's own tab, still on Facebook and not a
        # sign-in or checkpoint page. Another heading with the same words (a post, a friend)
        # is not the main heading and does not count; two main headings name nobody.
        address_ok, moved = _own_profile_address()
        check.update(address_ok=address_ok, moved_from_me=moved)
        if not address_ok:
            check["reason"] = "not_the_own_profile_page"
        else:
            name, check["basis"] = main[0], "profile_main_heading"
    if not name:
        check.setdefault("reason", "title_has_no_name")
        return {"status": "unknown", "seen": [], "source": "own_profile",
                "note": "我打開了你的個人檔案頁，但沒有從頁面標題或個人檔案的主標題確認出同一個名字，所以還不能確認帳號。"}
    from_title = name
    mine = [a["name"] for a in aa.confirmed(platform) if (a.get("kind") or "person") == "person"]
    if len(mine) > 1:
        check.update(matches_approved=False, reason="several_confirmed")
        return {"status": "several_confirmed", "seen": [from_title], "source": "own_profile",
                "note": "你在這個平台確認過不只一個帳號，我分不出這一頁該是哪一個。"}
    if not mine:
        check.update(matches_approved=False, reason="no_confirmed_account")
        return {"status": "seen", "seen": [from_title], "source": "own_profile",
                "note": f"你的個人檔案頁寫的帳號是「{from_title}」；你還沒確認過這是不是你在這個平台的帳號，"
                        f"跟我說「我的 Facebook 帳號是○○」我就記下。"}
    if recognize._same_person(from_title, mine):                                  # noqa: SLF001
        check.update(matches_approved=True, reason="ok")
        return {"status": "ok", "seen": [from_title], "source": "own_profile", "note": ""}
    check.update(matches_approved=False, reason="different_account")
    return {"status": "mismatch", "seen": [from_title], "source": "own_profile",
            "note": f"你的個人檔案頁寫的帳號是「{from_title}」，不是你確認過的帳號。"}


# ── a week of posts ──────────────────────────────────────────────────────────────
def _schedule(payload: dict) -> ToolResult:
    action = str(payload.get("action") or "book")
    if action in ("paused", "resume"):
        from app.social import account_guard

        if action == "resume":
            platform = str(payload.get("platform") or "").lower()
            if account_guard.resume_problem(platform) == "no_reliable_account_check":
                # A security or wrong-account pause on a platform whose account cannot be
                # checked by its bound profile: the go-ahead is not taken, nothing is lifted.
                name = account_guard.name_of(platform)
                return results.fail("no_reliable_account_check", (
                    f"{name} 還不能恢復：它是因為帳號安全（驗證或登入的帳號不對）而暫停的，而小言目前沒有可靠的方式"
                    f"核對 {name} 登入的是不是你確認過的帳號（只看名稱或大頭貼不算）。這個平台的自動操作會維持暫停，"
                    "你可以自己在瀏覽器上操作。"), data={"platform": platform, "still_paused": True})
            if not account_guard.resume(platform):
                return results.fail("not_paused", f"{account_guard.name_of(platform) or '這個平台'}的自動操作本來就沒有暫停。")
            if account_guard.awaiting_account_check(platform):
                # A security verification or a wrong account: the go-ahead is kept, and the
                # account is checked again by its bound profile before anything acts there.
                why = ("之前登入的不是你授權的帳號" if (account_guard.paused(platform) or {}).get("kind")
                       == account_guard.WRONG_ACCOUNT else "之前遇到帳號安全驗證")
                return results.ok(f"收到你恢復 {account_guard.name_of(platform)} 的授權。因為{why}，"
                                  "還要先重新核對帳號：下一次讀帳號（social_accounts）用帳號自己的個人檔案確認是你核對過的帳號，才會真正恢復。",
                                  {"resumed": platform, "awaiting_account_check": True}, executed=True,
                                  verified=False, verification_evidence=["owner_go_ahead_kept"])
            return results.ok(f"已恢復 {account_guard.name_of(platform)} 的自動操作，之後排好的發文會照常進行。",
                              {"resumed": platform}, executed=True, verified=account_guard.paused(platform) is None,
                              verification_evidence=["pause_removed"])
        held = account_guard.all_paused()
        text = ("暫停中的帳號：" + "；".join(f"{account_guard.name_of(p)}（{v.get('reason', '')}）"
                                         for p, v in held.items())) if held else "目前沒有暫停自動操作的帳號。"
        return results.ok(text, {"paused": held}, executed=True, verified=True,
                          verification_evidence=[f"paused:{len(held)}"])
    if action == "list":
        items = schedule.upcoming()
        text = ("排好的貼文：" + "；".join(f"#{r['id']} {r['title']}" for r in items)) if items else "目前沒有排好的貼文。"
        return results.ok(text, {"posts": items}, executed=True, verified=True,
                          verification_evidence=[f"scheduled:{len(items)}"])
    if action == "cancel":
        stopped = schedule.cancel(payload.get("ids") or [], everything=bool(payload.get("all")))
        if not stopped:
            return results.fail("nothing_cancelled", "沒有找到要取消的排程貼文。")
        return results.ok(f"取消了 {len(stopped)} 篇排程貼文。", {"cancelled": stopped},
                          executed=True, verified=True, verification_evidence=["routines_disabled"])
    posts = payload.get("posts") or []
    if not posts:
        return results.fail("missing_posts", "要排哪幾篇？每篇要有平台、時間和內容。")
    out = schedule.book(posts)
    booked, refused = out["booked"], out["refused"]
    lines = [f"排好 {len(booked)} 篇：" + "；".join(f"{b['at'].replace('T', ' ')} {_NAMES[b['platform']]}"
                                                 for b in booked)] if booked else []
    if refused:
        lines.append("沒排的：" + "；".join(f"{r.get('when')}（{r['why']}）" for r in refused))
    if not booked:
        return results.fail("nothing_booked", "；".join(lines) or "一篇都沒排成。", data=out)
    return results.ok("。".join(lines) + "。時間到會自己發、發完確認。", out, executed=True, verified=True,
                      verification_evidence=[f"routines_created:{len(booked)}"])


# ── comments ─────────────────────────────────────────────────────────────────────
def _inbox(payload: dict) -> ToolResult:
    platform = _platform(payload)
    if platform not in pages.INBOX:
        return results.fail("unsupported_platform", "目前支援 Facebook、Threads（脆）、Instagram。")
    read = pages.open_and_read(pages.INBOX[platform])
    if not read.get("ok"):
        return results.fail(read.get("reason", "open_failed"), _why(read.get("reason", "")))
    found = pages.comments_from(read["text"])
    lines = (read.get("lines") or read["text"].splitlines())[:60]
    text = (f"讀了{_NAMES[platform]}的通知（{len(lines)} 行，在 data.lines）。"
            + (f"其中 {len(found)} 則寫明是留言／回覆。" if found else "沒有一則寫明是留言或回覆；")
            + "請從這些行判斷哪些是別人對使用者貼文的留言或回覆（有的平台只顯示回覆的文字本身），"
              "只把那些整理給使用者，社團新貼文、按讚、追蹤不算。")
    return results.ok(text, {"platform": platform, "comments": found, "lines": lines}, executed=True,
                      verified=True, verification_evidence=[f"inbox_lines:{len(lines)}", f"comment_lines:{len(found)}"])


def _question_window_problem(task: str, platform: str) -> ToolResult | None:
    """In the owner's own browser a list is approved for the window its question was about,
    read again NOW (P0d L1.2, L2.3). None when the list may be approved; the refusal when no
    window is on record, or that window no longer counts - then nothing is approved and no
    other window takes its place."""
    try:
        from app.browser import runtime_router, task_binding

        if runtime_router._press_checks_step_aside() or not runtime_router.works_in_the_owners_browser():  # noqa: SLF001
            return None
        asked_in = replies.window_in_question(task, platform)
        if asked_in is None:
            if task_binding.get(task) is not None:
                return None                     # run by a task that has read the page itself
            return results.fail("no_bound_window", "這份回覆清單沒有對應到任何一個讀過的瀏覽器視窗，所以沒有核准。"
                                                   "先讀取留言所在的頁面，再提出清單。")
        why = runtime_router.why_window_no_longer_counts(asked_in)
        if not why:
            return None
        replies.note_window(task, platform, None)
        return results.fail("bound_window_lost", runtime_router.leave_task_with_its_lost_window(task, asked_in, why))
    except Exception:  # noqa: BLE001 - not knowable: the presses are still checked one by one
        return None


def _reply_plan(payload: dict) -> ToolResult:
    """Runs only after the owner said yes to the list (the confirmation names every reply)."""
    platform = _platform(payload)
    plan = [r for r in (payload.get("replies") or []) if str((r or {}).get("text") or "").strip()]
    if platform not in replies.SUPPORTED:
        # Said as what it is - 「要回哪幾則？」 was the answer to a list for YouTube (P0c T1).
        return results.fail(replies.UNSUPPORTED, replies.unsupported_message(platform))
    if not plan:
        return results.fail("missing_replies", "要回哪幾則、回什麼？")
    from app.agent import cancellation

    like = bool(payload.get("like"))
    task = cancellation.mine() or cancellation.active() or ""
    # The account the question named is the one the yes was for. (The answer arrives as a
    # new request with no browser window bound yet, so the page cannot be read again here.)
    name = replies.named_in_question(task, platform)
    if not name:
        who = replies.account_for(platform, payload)
        if not who.get("name"):
            return results.fail("account_not_named", who.get("message") or "還不知道要用哪個帳號回覆。")
        name = who["name"]
    stopped = _question_window_problem(task, platform)
    if stopped is not None:
        return stopped
    replies.approve(task, platform, plan, account=name, like=like)
    return results.ok(replies.notes_for_model(_NAMES[platform], plan, like=like),
                      {"platform": platform, "approved": len(plan), "like": like}, executed=True, verified=True,
                      verification_evidence=[f"replies_approved:{len(plan)}"])


# ── how posts did ────────────────────────────────────────────────────────────────
def _insights(payload: dict) -> ToolResult:
    platform = _platform(payload)
    if platform not in pages.OWN_PROFILE:
        return results.fail("unsupported_platform", "目前支援 Facebook、Threads（脆）、Instagram。")
    who = identity.resolve(platform, {"as": payload.get("as") or identity.PERSON, "name": payload.get("page") or ""})
    url = str(payload.get("url") or "")
    if who.get("as") == identity.PAGE and not url:
        return results.fail("page_address_needed",
                            "要看粉絲專頁的成效，先打開那個專頁（或給我它的網址），我再讀它的貼文數字。")
    if url or platform == "facebook":
        read = pages.open_and_read(url or pages.OWN_PROFILE["facebook"], scrolls=4)
    else:
        # Threads / Instagram profiles are at the owner's own handle: reached the way
        # 小言 already finds 「my profile」 (the current login, never a stored address).
        if platform == "instagram":
            # Instagram names no 「個人檔案」 link; the person's handle (from their Threads
            # profile - the same account) opens it.
            handle = pages.own_handle()
            if not handle:
                return results.fail("profile_not_reached", "找不到你自己的 IG 個人頁，所以沒有讀成效。")
            read = pages.open_and_read(f"https://www.instagram.com/{handle}/", scrolls=3)
        else:
            if not pages.open_own_profile(pages.OWN_PROFILE[platform]):
                return results.fail("profile_not_reached", "找不到你自己的個人頁，所以沒有讀成效。")
            read = pages.read_here(scrolls=4)
    if not read.get("ok"):
        return results.fail(read.get("reason", "open_failed"), _why(read.get("reason", "")))
    stats = pages.stats_from(read["text"])
    label = identity.describe(_NAMES[platform], who)
    before = insights.previous(platform, label)
    insights.record(platform, label, stats)
    return results.ok(f"{label}目前頁面上：" + insights.compare(stats, before), {**stats, "who": label},
                      executed=True, verified=True,
                      verification_evidence=[f"lines_with_counts:{stats['lines_with_counts']}"])


_PLATFORM_PARAM = {"type": "string", "enum": _PLATFORMS}

for spec in (
    ToolSpec(
        name="social_accounts", capability_category="browser", domain="browser",
        description="看使用者在某個平台可以用哪些身分發文（個人帳號、他管理的粉絲專頁）。使用者要你打開 Facebook 看他管理哪些粉絲專頁，就用這個（會自己在他的瀏覽器開頁面讀）。畫面寫明是他確認過的帳號時才記住專頁名稱，否則照實說還不能確認。"
                    "要用粉絲專頁發文但不知道是哪一個時先用這個。"
                    "action=confirm：使用者親口說了他在某個平台的帳號名稱（「我的臉書帳號是王小明」）時，"
                    "用 platform + name（粉絲專頁再加 as=page）記下來，會先問他一次；"
                    "發文、回覆、上傳前系統會用它核對畫面上的帳號。只記使用者自己說的名稱，不要猜。"
                    "list 讀到畫面上登入的帳號、結果帶 offer_confirmation 時（第一次，或帳號跟確認過的不一樣），"
                    "直接用 action=confirm、name 填那個名稱：系統只會問使用者一次（寫出帳號和授權範圍），"
                    "他同意才記下，之後自動核對；不要先用文字問他。"
                    "action=confirmed：使用者想看他確認過哪些帳號；action=forget：使用者要撤銷某個平台的帳號確認。",
        parameters_schema={"type": "object", "required": ["platform"], "properties": {
            "platform": {"type": "string", "enum": _PLATFORMS + [p for p in (
                "x", "youtube", "tiktok", "linkedin", "gmail") if p not in _PLATFORMS]},
            "action": {"type": "string", "enum": ["list", "confirm", "confirmed", "forget"]},
            "name": {"type": "string"}, "as": {"type": "string", "enum": ["person", "page"]}}},
        handler=_accounts, capability=_available,
        payload_mapper=lambda a: {"platform": a.get("platform"), "action": a.get("action") or "list",
                                  "name": a.get("name") or "", "as": a.get("as") or "person"},
        risk_level="low", state=STABLE, has_integration_test=True),
    ToolSpec(
        name="social_schedule_posts", capability_category="system", domain="system",
        description="一次排好多篇貼文（例如一週的內容），時間到小言會自己發、發完確認，不會再問。"
                    "action=book：posts 每篇給 platform、when（「2026-11-10 09:00」）、text（完整貼文）、"
                    "as（person 個人帳號／page 粉絲專頁）、page（專頁名稱）、image（配圖檔案路徑，可選）。"
                    "先把整週的貼文寫出來給使用者看，他同意再排。IG 一定要附 image（排程時不會自動做圖）。"
                    "action=list 看排了哪些；action=cancel 取消（ids 或 all）；"
                    "action=paused 看哪些帳號因為帳號警告或連續失敗被暫停自動操作；"
                    "action=resume + platform 在使用者說恢復時解除暫停（只有使用者說了才可以）。",
        parameters_schema={"type": "object", "properties": {
            "action": {"type": "string", "enum": ["book", "list", "cancel", "paused", "resume"]},
            "platform": _PLATFORM_PARAM,
            "posts": {"type": "array", "items": {"type": "object", "properties": {
                "platform": _PLATFORM_PARAM, "when": {"type": "string"}, "text": {"type": "string"},
                "as": {"type": "string", "enum": ["person", "page"]}, "page": {"type": "string"},
                "image": {"type": "string"}}}},
            "ids": {"type": "array", "items": {"type": "integer"}}, "all": {"type": "boolean"}}},
        handler=_schedule, capability=_available,
        payload_mapper=lambda a: {"action": a.get("action") or "book", "posts": a.get("posts") or [],
                                  "ids": a.get("ids") or [], "all": bool(a.get("all")),
                                  "platform": a.get("platform") or ""},
        risk_level="medium", state=STABLE, has_integration_test=True),
    ToolSpec(
        name="social_inbox", capability_category="browser", domain="browser",
        description="讀使用者在某個平台的通知，找出新的留言和回覆（只讀不回）。讀完幫他擬回覆給他看。",
        parameters_schema={"type": "object", "required": ["platform"], "properties": {"platform": _PLATFORM_PARAM}},
        handler=_inbox, capability=_available, payload_mapper=lambda a: {"platform": a.get("platform")},
        risk_level="low", state=STABLE, has_integration_test=True),
    ToolSpec(
        name="social_reply_plan", capability_category="browser", domain="browser",
        description="使用者看過擬好的留言回覆後，用這個把整批回覆送去給他一次確認（每則回覆都列出來）；"
                    "他同意後，這幾則回覆按送出時不會再一則一則問。replies 每則給 to（回誰）、text（回覆內容）、"
                    "where（那則留言在哪，網址或貼文描述）；like=true 會在回覆前先按那則留言的讚。"
                    "回覆要像本人寫的：每則針對那則留言的內容、說法都不一樣、不放網址；一樣的話對很多人說、"
                    "或一次太多則，平台會當成自動程式而限制帳號，系統會退回要你改寫。"
                    "按讚和回覆的速度、每小時與每天的量由系統控制，到量就停，告訴使用者下次什麼時候繼續。",
        parameters_schema={"type": "object", "required": ["platform", "replies"], "properties": {
            "platform": _PLATFORM_PARAM,
            "replies": {"type": "array", "items": {"type": "object", "properties": {
                "to": {"type": "string"}, "text": {"type": "string"}, "where": {"type": "string"}}}},
            "like": {"type": "boolean", "description": "回覆前先按那則留言的讚"}}},
        handler=_reply_plan, capability=_available,
        payload_mapper=lambda a: {"platform": a.get("platform"), "replies": a.get("replies") or [],
                                  "like": bool(a.get("like"))},
        risk_level="medium", state=STABLE, has_integration_test=True),
    ToolSpec(
        name="social_insights", capability_category="browser", domain="browser",
        description="讀使用者自己的頁面上貼文的讚、留言、分享、觀看數，記錄下來並和上次比較，用來做成效報告。"
                    "as=page 時給那個粉絲專頁的網址 url。",
        parameters_schema={"type": "object", "required": ["platform"], "properties": {
            "platform": _PLATFORM_PARAM, "as": {"type": "string", "enum": ["person", "page"]},
            "page": {"type": "string"}, "url": {"type": "string"}}},
        handler=_insights, capability=_available,
        payload_mapper=lambda a: {k: a.get(k) for k in ("platform", "as", "page", "url")},
        risk_level="low", state=STABLE, has_integration_test=True),
):
    register(spec)
