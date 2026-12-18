"""Stop working an account the moment the platform warns about it.

Phase 0 (owner, 2026-11-15): pause account automation on account restrictions, security
warnings, unexpected sign-in requests or repeated failures - conservatively, and never
by getting around the platform's own protection. The owner's Threads account was
suspended once (2026-11-06); going on posting into a warning is how a suspension
becomes permanent.

A platform is PAUSED here (kept on disk with a copy, survives a restart; an unreadable
record holds every platform) when:
  * a page of that platform asks the account holder for a security verification - an SMS
    or e-mail code, an authenticator code, a security or identity check
    (app/browser/account_challenge), in any run (2026-12-07);
  * a page of that platform says the account is restricted, locked, suspended, under a
    security check or that it saw unusual activity (`warning_in`);
  * a scheduled run meets the platform's sign-in or verification page - nobody is there
    to sign in, and an unexpected sign-in request is itself a warning sign;
  * scheduled posts there failed (or ended uncertain) twice in a row.

While paused, nothing that ACTS on that platform runs - not a click, not a key, not a
post - and its scheduled posts are skipped and said. Reading the page is still allowed,
so the owner can look. Only the owner resumes it (`resume`), never 小言 by itself.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from app import paths
from app.files import atomic

REFUSED = "social_account_paused"

# Phrases platforms use for a restricted or challenged account (zh-TW / zh-CN / English).
_WARNING_RE = re.compile(
    # Only a statement ABOUT this account: a settings menu's 「安全性檢查」 or 「限制名單」
    # is not a warning (Facebook shows both on every settings page).
    r"(?:你的|您的)帳[號户]\S{0,6}(?:已被|已遭|遭到|被|暫時|目前)\S{0,2}(?:停用|停權|鎖定|限制|封鎖|暫停)|"
    r"帳[號户](?:已被|已遭|遭到)(?:停用|停權|鎖定|限制|封鎖|暫停)|"
    r"我們(?:已)?(?:限制|暫停|停用|鎖定)了?(?:你|您)的|"
    r"(?:偵測到|發現|注意到)\S{0,4}(?:異常|可疑)(?:的)?(?:活動|登入|行為)|可疑(?:的)?(?:活動|登入)|異常活動|"
    r"確認(?:這是|是)?(?:你|您)本人|確認(?:你|您)的身[分份]|"
    r"違反(?:了)?(?:我們的)?(?:社群守則|社群規範|使用條款|社群標準)|暫時(?:被)?封鎖|已被封鎖|動作(?:已)?被封鎖|"
    r"your account (?:has been|is|was) (?:temporarily )?(?:suspended|restricted|disabled|locked|limited|blocked)|"
    r"we(?:'|’)?ve (?:temporarily )?(?:restricted|suspended|limited|locked)|"
    r"action blocked|suspicious (?:activity|login)|unusual activity|confirm (?:it(?:'|’)?s|that it(?:'|’)?s) you|"
    r"automated (?:behavior|behaviour|activity)|violat(?:ed|es|ion of) our community (?:standards|guidelines)|"
    r"temporarily blocked|account (?:is )?(?:locked|suspended|restricted)",
    re.I)

# Hosts that belong to each platform (the same accounts the posting tools work on).
_PLATFORM_HOSTS = {
    "facebook": ("facebook.com", "fb.com", "messenger.com"),
    "threads": ("threads.com", "threads.net"),
    "instagram": ("instagram.com",),
    "x": ("x.com", "twitter.com"),
    "tiktok": ("tiktok.com",),
    "youtube": ("youtube.com", "studio.youtube.com"),
    "linkedin": ("linkedin.com",),
}
_NAMES = {"facebook": "Facebook", "threads": "Threads（脆）", "instagram": "Instagram", "x": "X",
          "tiktok": "TikTok", "youtube": "YouTube", "linkedin": "LinkedIn"}
FAILURES_BEFORE_PAUSE = 2

# Runtime actions that ACT on a page (reading is still allowed while paused): the same one
# list the challenge-page hold uses (set_field and paste were missing here, 2026-12-08).
from app.browser.account_challenge import ACTS_ON_THE_PAGE as _ACTING  # noqa: E402

_LOCK = threading.Lock()


def _path() -> Path:
    return Path(paths.DATA_ROOT) / "social" / "paused.json"


# A record that cannot be read never means 「nothing is paused」: every platform is held
# until the owner looks (a damaged file must not lift a security pause by itself).
UNREADABLE = "*"


def _read(path: Path) -> Optional[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _load() -> dict[str, Any]:
    main = _path()
    copy = main.with_name(main.name + ".bak")
    if not main.exists() and not copy.exists():
        return {}
    for path in (main, copy):
        data = _read(path)
        if data is not None:
            return data
    return {UNREADABLE: {"reason": "暫停紀錄讀不到，先全部暫停，請你看過後再恢復", "at": time.time(),
                         "kind": "record_unreadable"}}


def _save(data: dict[str, Any]) -> None:
    body = json.dumps(data, ensure_ascii=False, indent=1)
    atomic.write_text(_path(), body)
    try:
        atomic.write_text(_path().with_name(_path().name + ".bak"), body)
    except Exception:  # noqa: BLE001 - the main record stands
        pass


def name_of(platform: str) -> str:
    return _NAMES.get(platform, platform)


def platform_of_host(host: str) -> str:
    h = (host or "").lower().removeprefix("www.").removeprefix("m.")
    for platform, hosts in _PLATFORM_HOSTS.items():
        if any(h == x or h.endswith("." + x) for x in hosts):
            return platform
    return ""


def warning_in(text: str) -> str:
    """The warning phrase on the page, or ""."""
    m = _WARNING_RE.search(text or "")
    return m.group(0) if m else ""


def _entry(data: dict[str, Any], platform: str) -> Optional[dict[str, Any]]:
    """What holds this platform: its own entry, or the 「record could not be read」 hold -
    unless the owner already took this platform out of that hold."""
    own = data.get(platform)
    if own:
        return own
    hold = data.get(UNREADABLE)
    if hold and platform not in (hold.get("lifted") or []):
        return hold
    return None


def paused(platform: str) -> Optional[dict[str, Any]]:
    if not platform:
        return None
    with _LOCK:
        return _entry(_load(), platform)


def all_paused() -> dict[str, Any]:
    with _LOCK:
        return _load()


SECURITY_CHALLENGE = "security_challenge"
# The browser was signed in to an account that is not the authorised one (2026-12-09).
WRONG_ACCOUNT = "wrong_account"
# Pauses the owner's go-ahead ALONE does not lift: the signed-in account is checked again
# first. A wrong account was an ordinary pause - 「恢復 Facebook 自動發文」 lifted it at once,
# with the wrong account possibly still signed in.
CHECK_BEFORE_LIFT = frozenset({SECURITY_CHALLENGE, WRONG_ACCOUNT})


def reliable_check(platform: str) -> bool:
    """Can the account signed in on this platform be checked against the one the owner
    confirmed, by the account's own BOUND profile identifier? Only where that check exists
    (the account's own profile page: pages.SAYS_WHO). A name a page shows, or an avatar, is
    not such a check - so on a platform without one a security or wrong-account pause is
    not lifted by 小言 at all (owner, 2026-12-09)."""
    try:
        from app.social import pages

        return bool(pages.SAYS_WHO.get(str(platform or "")))
    except Exception:  # noqa: BLE001 - not known: no
        return False


def pause(platform: str, reason: str, evidence: str = "", *, kind: str = "") -> bool:
    """Pause automation on this platform. True when it was not paused before (said once).

    A security challenge (kind security_challenge) also replaces a pause the owner had
    already lifted and that was waiting for the account to be checked again: a new
    challenge is never overridden by an earlier go-ahead (2026-12-07). A wrong account
    replaces an ordinary pause the same way (never a security one, which is the stricter)."""
    if not platform:
        return False
    with _LOCK:
        data = _load()
        old = data.get(platform)
        # A go-ahead the owner gave BEFORE this was seen does not cover it: any new pause
        # replaces a pause that was only waiting for the account check (a warning shown after
        # 「恢復」 used to leave that wait in place, and the next clean read lifted it).
        first = (old is None or bool(old.get("owner_resumed_at") or old.get("awaiting_account_check"))
                 or (kind == SECURITY_CHALLENGE and old.get("kind") != SECURITY_CHALLENGE)
                 or (kind == WRONG_ACCOUNT and old.get("kind") not in CHECK_BEFORE_LIFT))
        if first:
            # What replaces a pause that waits for an account check is never a LESSER pause:
            # a warning shown after the owner's go-ahead used to turn a security / wrong-account
            # pause into an ordinary one, which the next 「恢復」 lifted with no account check.
            keep = old is not None and old.get("kind") in CHECK_BEFORE_LIFT and kind not in CHECK_BEFORE_LIFT
            data[platform] = {"reason": reason[:120], "evidence": (evidence or "")[:80], "at": time.time(),
                              "kind": old["kind"] if keep else (kind or "warning")}
            if keep:
                data[platform]["was"] = str(old.get("reason") or "")[:120]
            _save(data)
    if first:
        try:
            from app.runtime import notifications

            if kind == SECURITY_CHALLENGE:
                body = (f"{name_of(platform)} 要求帳號安全驗證（{evidence or reason}）。小言已停止這個平台的所有自動操作，"
                        "不會輸入或讀取驗證碼，也不會按重新傳送。請你本人在官方頁面完成驗證；"
                        f"完成後跟我說「恢復 {name_of(platform)} 自動發文」，我會先重新核對帳號，核對通過才繼續。")
            elif kind == WRONG_ACCOUNT:
                body = (f"{name_of(platform)} 目前登入的不是你授權的帳號" + (f"（{evidence}）" if evidence else "") + "。"
                        "小言已停止這個平台的所有自動操作，沒有用別的帳號做任何事，也不會自己重新登入。"
                        f"請改用正確的帳號登入，再跟我說「恢復 {name_of(platform)} 自動發文」；"
                        "我會先重新核對是不是你確認過的那個帳號，核對通過才恢復。")
            else:
                body = (f"原因：{reason}。" + (f"頁面上寫著「{evidence}」。" if evidence else "")
                        + f"排好的發文先不會發。請你自己看一下帳號狀況，沒問題後跟我說「恢復 {name_of(platform)} 自動發文」。")
            notifications.add("alert", f"已暫停 {name_of(platform)} 的自動操作", body=body,
                              key=f"account_pause:{platform}:{int(time.time())}")
        except Exception:  # noqa: BLE001 - the pause itself stands
            pass
    return first


def resume_problem(platform: str) -> str:
    """Why the owner's go-ahead cannot be taken for this platform ("" when it can):
    `not_paused`, or `no_reliable_account_check` - a security / wrong-account pause (or one
    whose record cannot be read) on a platform where the account cannot be checked by its
    bound profile identifier."""
    if not platform or platform == UNREADABLE:
        return "not_paused"
    with _LOCK:
        data = _load()
        if _entry(data, platform) is None:
            return "not_paused"
        entry = data.get(platform) or {}
        careful = entry.get("kind") in CHECK_BEFORE_LIFT or (not entry and bool(data.get(UNREADABLE)))
    return "no_reliable_account_check" if careful and not reliable_check(platform) else ""


def resume(platform: str) -> bool:
    """The owner's go-ahead. A pause for a security challenge or for a wrong account
    (CHECK_BEFORE_LIFT) is not lifted by it alone: the platform stays held until the
    signed-in account has been checked again on that platform BY ITS BOUND PROFILE
    IDENTIFIER (`note_account_verified(by_profile=True)`). On a platform where no such check
    exists the go-ahead is not taken at all (False, nothing recorded): a go-ahead nothing
    can ever honour must not lie waiting. Other pauses are lifted at once, as before."""
    if resume_problem(platform):
        return False
    with _LOCK:
        data = _load()
        if _entry(data, platform) is None:
            return False
        entry = data.get(platform) or {}
        hold = data.get(UNREADABLE)
        if not entry and hold:
            # The record could not be read, so what this platform was paused FOR is not
            # known - it may have been a security verification. The go-ahead is for this
            # platform only (the others stay held), and it is treated as the careful case:
            # the account is checked again before anything acts there.
            hold["lifted"] = sorted(set(hold.get("lifted") or []) | {platform})
            entry = {"reason": "暫停紀錄讀不到，原因不明", "at": time.time(), "kind": SECURITY_CHALLENGE}
        if entry.get("kind") in CHECK_BEFORE_LIFT:
            entry["owner_resumed_at"] = time.time()
            entry["awaiting_account_check"] = True
            data[platform] = entry
        else:
            data.pop(platform, None)
        _save(data)
    return True


def trouble_shown(text: str, elements: Optional[list] = None, url: str = "") -> str:
    """What a page read for the account check still shows that must be gone before anything
    is lifted: `account_warning`, `security_challenge`, `login_required`, or "". The readers
    are the ones every other check uses (warning_in, account_challenge.detect, the sign-in
    reader) - nothing of its own."""
    text = str(text or "")
    if warning_in(text):
        return "account_warning"
    try:
        from app.browser import account_challenge

        if account_challenge.detect(url=str(url or ""), text=text, elements=list(elements or [])).get("challenge"):
            return SECURITY_CHALLENGE
        from app.social import pages

        if pages.signed_out(text):
            return "login_required"
    except Exception:  # noqa: BLE001 - what cannot be judged is not called clean
        return "unreadable"
    return ""


def awaiting_account_check(platform: str) -> bool:
    entry = paused(platform) or {}
    return bool(entry.get("awaiting_account_check"))


def note_account_verified(platform: str, name: str = "", *, by_profile: bool = False,
                          page_trouble: str = "") -> bool:
    """The account on this platform was checked again and is the owner's confirmed one. Lifts
    a pause that waits for this ONLY when the owner had already said to resume. True when lifted.

    `by_profile`: the account was matched by its OWN profile identifier (the one the owner's
    first confirmation was bound to) - not by a name it shows. Every pause that waits for an
    account check - a security verification as much as a wrong account - is lifted only
    then: a display name or an avatar does not say which account this is (2026-12-09; a
    security pause used to be lifted by either, on any page read).

    `page_trouble`: what the pages read for that check still showed (`trouble_shown`) - a
    verification, a sign-in page or an account warning that is still there lifts nothing,
    whoever the account is."""
    if not by_profile or page_trouble:
        return False
    with _LOCK:
        data = _load()
        entry = data.get(platform) or {}
        if not entry.get("awaiting_account_check"):
            return False
        data.pop(platform, None)
        _save(data)
    try:
        from app.runtime import notifications

        notifications.add("info", f"{name_of(platform)} 的自動操作已恢復",
                          body=f"已重新核對帳號{('「' + name + '」') if name else ''}，照你的授權恢復自動操作。")
    except Exception:  # noqa: BLE001
        pass
    return True


def refusal(platform: str) -> dict[str, Any]:
    info = paused(platform) or {}
    if info.get("awaiting_account_check"):
        return {"success": False, "executed": False, "error_type": REFUSED,
                "error_message": (f"你已經說要恢復 {name_of(platform)}，但還沒有重新核對帳號，這個動作沒有做。"
                                  "先讀一次帳號（social_accounts），用帳號自己的個人檔案確認是你核對過的帳號後才會恢復。")}
    if (info.get("kind") in CHECK_BEFORE_LIFT or info.get("kind") == "record_unreadable")             and not reliable_check(platform):
        return {"success": False, "executed": False, "error_type": REFUSED,
                "error_message": (f"{name_of(platform)} 的自動操作已經暫停（{info.get('reason') or '帳號有狀況'}），這個動作沒有做。"
                                  f"小言目前沒有可靠的方式核對 {name_of(platform)} 登入的是不是你確認過的帳號，"
                                  "所以還不能恢復這個平台的自動操作；你可以自己在瀏覽器上操作。")}
    return {"success": False, "executed": False, "error_type": REFUSED,
            "error_message": (f"{name_of(platform)} 的自動操作已經暫停（{info.get('reason', '帳號有狀況')}），"
                              f"這個動作沒有做。請使用者先看一下帳號，確認沒問題後說「恢復 {name_of(platform)} 自動發文」。")}


def before(action: str, *, address: Callable[[], str], last_platform: str = "") -> Optional[dict[str, Any]]:
    """Refuse an ACTING call on a paused platform. Cheap when nothing is paused.
    `last_platform`: the platform this window was last seen on - used only when the address
    cannot be read now (an unreadable address bar does not lift a pause)."""
    if action not in _ACTING or not all_paused():
        return None
    try:
        from app.social import pacing

        url = address() or ""
        platform = platform_of_host(pacing.host_of(url)) if url else (last_platform or "")
    except Exception:  # noqa: BLE001 - unknown page: the window's last platform decides
        platform = last_platform or ""
    return refusal(platform) if platform and paused(platform) else None


def pause_for_wall(platform: str, wall_reason: str, evidence: str = "") -> bool:
    """Pause for what a page reader called the wall. ONE mapping for every caller: a
    verification (2FA, a code, a security check, a CAPTCHA) is a SECURITY pause - the owner's
    go-ahead alone does not lift it - whatever the caller's own words for it were (the
    scheduled publisher used to record it as a plain warning, 2026-12-08)."""
    if wall_reason in CHALLENGE_REASONS:
        return pause(platform, "帳號安全驗證", evidence or wall_reason, kind=SECURITY_CHALLENGE)
    if wall_reason == "account_warning":
        return pause(platform, "平台顯示帳號警告", evidence)
    return pause(platform, "畫面要求登入或驗證", evidence)


def _texts(value: Any, out: list[str], budget: list[int]) -> None:
    if budget[0] <= 0:
        return
    if isinstance(value, str):
        out.append(value)
        budget[0] -= len(value)
    elif isinstance(value, dict):
        for k, v in value.items():
            if k in ("bounds", "clickable_point", "ref", "revision", "automation_id"):
                continue
            _texts(v, out, budget)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _texts(v, out, budget)


# The reasons the obstruction detector really returns (session_readiness), and the older
# names some callers used: 「two_factor_required」 had never matched 「two_factor」, so a
# verification wall paused nothing (investigation, 2026-12-07).
CHALLENGE_REASONS = frozenset({"two_factor_required", "captcha_detected", SECURITY_CHALLENGE,
                               "verification_required", "two_factor", "captcha", "security_check"})
SIGN_IN_REASONS = frozenset({"login_required"})


def after(result: Any, *, address: Callable[[], str], scheduled: bool) -> str:
    """Look at what a browser call brought back. Pauses the platform (and returns the
    reason) when it shows an account warning or an account security challenge - in EVERY
    run, attended or scheduled (2026-12-07) - or, in a scheduled run, a sign-in page.
    "" when nothing was seen. (A clean read used to check the account again by the name or
    avatar the page shows and lift a security pause after the owner's go-ahead; that is
    gone - only the account check by the bound profile lifts it, 2026-12-09.)"""
    if not isinstance(result, dict):
        return ""
    from app.browser import account_challenge

    found: list[str] = []
    _texts(result, found, [40_000])
    warning = warning_in("\n".join(found))
    wall = (result.get("obstruction") or (result.get("page_after") or {}).get("obstruction") or {})
    wall_reason = str((wall or {}).get("reason") or "") if isinstance(wall, dict) else ""
    url, text, elements = account_challenge.page_of(result)
    verdict = account_challenge.detect(url=url, text=text, elements=elements) if (elements or text) else {}
    challenged = bool(verdict.get("challenge")) or wall_reason in CHALLENGE_REASONS
    signed_out = scheduled and wall_reason in SIGN_IN_REASONS
    try:
        from app.social import pacing

        platform = platform_of_host(pacing.host_of(url or str(result.get("url") or "") or (address() or "")))
    except Exception:  # noqa: BLE001
        return ""
    if not platform:
        return ""
    if challenged:
        evidence = str(verdict.get("evidence") or wall_reason)
        pause(platform, "帳號安全驗證", evidence, kind=SECURITY_CHALLENGE)
        return "帳號安全驗證"
    if warning or signed_out:
        reason = "平台顯示帳號警告" if warning else "排程執行時遇到登入或驗證頁面"
        pause(platform, reason, warning)
        return reason
    return ""


def note_run(platform: str, ok: bool) -> None:
    """After a scheduled post on this platform: two failures in a row pause it."""
    if ok or not platform:
        return
    from app.runtime import run_ledger

    if run_ledger.consecutive_failures(platform=platform, kind="post") >= FAILURES_BEFORE_PAUSE:
        pause(platform, f"排程發文連續 {FAILURES_BEFORE_PAUSE} 次沒有成功")


def forget_all() -> None:
    """For tests."""
    with _LOCK:
        for path in (_path(), _path().with_name(_path().name + ".bak")):
            try:
                path.unlink()
            except Exception:  # noqa: BLE001 - missing, or a test pretending to be another OS
                pass
