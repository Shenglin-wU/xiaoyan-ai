"""A week of posts, written now and posted at their times without asking again.

Each post becomes one one-off routine whose instruction carries the post word for word,
the platform and who posts it. When it runs, the scheduler's turn is a booked post
(`router._routine_post`): authorized when the owner approved the plan, posted and then
checked on the page - the same path 「每天早上九點在脆發一篇」 already takes.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from app.social import identity

TITLE_PREFIX = "排程貼文"
from app.agent import site_catalog  # noqa: E402

# The platforms a post can be booked on, called what every other reply calls them.
PLATFORM_WORDS = {key: site_catalog.PLATFORM_NAMES[key] for key in ("facebook", "threads", "instagram")}
_ISO_RE = re.compile(r"^\s*(\d{4})[-/](\d{1,2})[-/](\d{1,2})[ T]+(\d{1,2}):(\d{2})\s*$")


def _tz():
    from app.agent import one_off_time

    return one_off_time._tz(one_off_time.DEFAULT_TZ)


def when_of(when: str, *, now: datetime | None = None) -> datetime | None:
    """「2026-11-10 09:00」 (what the model is asked for), or the way people say it."""
    now = now or datetime.now(_tz())
    m = _ISO_RE.match(when or "")
    if m:
        y, mo, d, h, mi = (int(x) for x in m.groups())
        try:
            return datetime(y, mo, d, h, mi, tzinfo=_tz())
        except ValueError:
            return None
    from app.agent import routine_intent

    intent = routine_intent.classify(f"{when}提醒我發文")
    run_at = intent.get("run_at") if intent.get("kind") == "create_once" else None
    return run_at if isinstance(run_at, datetime) else None


def instruction_for(post: dict[str, Any]) -> str:
    platform = str(post.get("platform") or "").lower()
    who = identity.resolve(platform, {"as": post.get("as") or identity.PERSON, "name": post.get("page") or ""})
    where = identity.describe(PLATFORM_WORDS.get(platform, platform), who)
    text = str(post.get("text") or "").strip()
    lines = [f"在{where}發這篇貼文，照下面的原文發，一個字都不要改："]
    account = account_of(post)
    if account and who.get("as") != identity.PAGE:
        # The account the booking question named: at the time, the page must show it, or
        # nothing is posted (app/safety/action_authorization).
        lines.append(f"發文帳號：「{account}」")
    if post.get("image"):
        lines.append(f"配圖：{post['image']}")
    # No 「make a picture first」: a scheduled run never draws with AI unasked (it may cost
    # money and nobody saw the picture). A post that needs one is booked with its file.
    lines += ["", text]
    return "\n".join(lines)


def book(posts: list[dict[str, Any]], *, now: datetime | None = None) -> dict[str, Any]:
    """Book every post; the ones that cannot be booked are listed with why."""
    from app.routines import store

    booked, refused = [], []
    for post in posts or []:
        platform = str(post.get("platform") or "").lower()
        text = str(post.get("text") or "").strip()
        at = when_of(str(post.get("when") or ""), now=now)
        if platform not in PLATFORM_WORDS:
            refused.append({**post, "why": "不支援的平台"})
            continue
        if not text:
            refused.append({**post, "why": "沒有內容"})
            continue
        if platform == "instagram" and not str(post.get("image") or "").strip():
            # Instagram posts need a picture; one is never drawn unasked at posting time.
            refused.append({**post, "why": "IG 一定要配圖：請給圖片檔案（或先做好圖再排）"})
            continue
        if at is None:
            refused.append({**post, "why": "看不懂時間"})
            continue
        if at <= (now or datetime.now(_tz())) + timedelta(minutes=1):
            refused.append({**post, "why": "時間已經過了"})
            continue
        title = f"{TITLE_PREFIX}：{PLATFORM_WORDS[platform]} {at:%m/%d %H:%M}"
        try:
            routine = store.create_once(title=title, instruction=instruction_for(post), run_at=at,
                                        requires_confirmation=False, auto_run_allowed=True)
        except ValueError:
            refused.append({**post, "why": "時間已經過了"})
            continue
        # The owner's yes to the booking question (which showed this post) approves exactly
        # these words - and this picture - for one unattended post (P0b S7). Anything else in
        # the composer at that time is not posted.
        try:
            from app.safety import action_authorization as aa

            aa.approve_content(platform, text, account=account_of(post), source="booking")
            if str(post.get("image") or "").strip():
                aa.approve_content(platform, file_path=str(post["image"]).strip(),
                                   account=account_of(post), source="booking")
        except Exception:  # noqa: BLE001 - not approved is the safe result: it will not post itself
            pass
        booked.append({"id": routine.get("id"), "title": title, "at": at.isoformat(timespec="minutes"),
                       "platform": platform, "preview": text[:40]})
    return {"booked": booked, "refused": refused}


def upcoming() -> list[dict[str, Any]]:
    from app.routines import store

    return [r for r in store.list_routines() if str(r.get("title") or "").startswith(TITLE_PREFIX)]


def cancel(ids: list[int] | None = None, *, everything: bool = False) -> list[int]:
    from app.routines import store

    stopped = []
    for r in upcoming():
        if everything or int(r.get("id") or 0) in set(int(i) for i in ids or []):
            store.disable(int(r["id"]))
            stopped.append(int(r["id"]))
    return stopped


def booked_text(instruction: str) -> str:
    """The post a booked instruction carries word for word (what follows its first blank
    line); "" when the instruction is not one that `instruction_for` wrote."""
    head, sep, body = str(instruction or "").partition("\n\n")
    if not sep or "照下面的原文發" not in head:
        return ""
    return body.strip()


def is_exact_booking(instruction: str, platform: str) -> bool:
    """This run is a post whose exact words the owner approved when it was booked, and that
    approval has not been used."""
    text = booked_text(instruction)
    if not text:
        return False
    try:
        from app.safety import action_authorization as aa

        return aa.content_approved(str(platform or "").lower(), aa.digest(text))
    except Exception:  # noqa: BLE001
        return False


def account_of(post: dict[str, Any]) -> str:
    """The account a booked post goes out as: the page it names, else the ONE account the
    owner confirmed for that platform ("" when there is none or more than one)."""
    platform = str(post.get("platform") or "").lower()
    if str(post.get("as") or "") == identity.PAGE:
        return str(identity.resolve(platform, {"as": identity.PAGE, "name": post.get("page") or ""}).get("name") or "")
    try:
        from app.safety import action_authorization as aa

        who = aa.intended_account(platform)
        return str(who.get("name") or "")
    except Exception:  # noqa: BLE001
        return ""


def summary(posts: list[dict[str, Any]], *, now: datetime | None = None) -> str:
    """The one question for the whole plan: how many, where, when, and as which account."""
    parts, unknown = [], 0
    for post in posts or []:
        at = when_of(str(post.get("when") or ""), now=now)
        platform = PLATFORM_WORDS.get(str(post.get("platform") or "").lower(), str(post.get("platform") or ""))
        account = account_of(post)
        unknown += 0 if account else 1
        who = f"（帳號「{account}」）" if account else "（帳號還沒確認）"
        text = " ".join(str(post.get("text") or "").split())
        # The words themselves: this yes is the approval of exactly this text.
        shown = f"「{text[:160]}{'…' if len(text) > 160 else ''}」（共 {len(text)} 字）" if text else "（沒有內容）"
        picture = f"，配圖 {str(post['image']).strip()}" if str(post.get("image") or "").strip() else ""
        parts.append((f"{at:%m/%d %H:%M} {platform}" if at else f"{post.get('when')} {platform}") + who
                     + "：" + shown + picture)
    head = f"排好 {len(parts)} 篇貼文：" + "；".join(parts[:7]) + (f" 等 {len(parts)} 篇" if len(parts) > 7 else "")
    tail = ("（你同意的是上面每一篇的原文：時間到小言會核對畫面上明確顯示是這個帳號、發文框裡就是這篇原文，"
            "都對才自己發、發完確認，不會再問；有任何一項對不上就不發。說「取消排程貼文」可以取消）")
    if unknown:
        tail += (f"。其中 {unknown} 篇還沒有確認過帳號：到時候畫面上如果無法確認是你的帳號，就不會自動發；"
                 "先跟我說你在那個平台的帳號名稱就可以")
    return head + tail
