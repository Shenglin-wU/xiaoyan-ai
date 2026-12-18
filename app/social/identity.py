"""Who a post goes out as: the owner themself, or one of their pages.

Nothing here is a fixed path through a site. What the owner said is read into
{platform, as: "person" | "page", name}, the pages the owner has are remembered once
they were seen in the platform's own list (`remember_pages`), and the model is told in
plain words how to make sure the composer shows that identity before it presses.
"""

from __future__ import annotations

import re
from typing import Any, Optional

PERSON, PAGE = "person", "page"
_SETTING = "social_identities"

_PAGE_WORDS_RE = re.compile(r"粉絲專頁|粉絲頁|粉專|專頁|粉絲團|fan\s*page", re.I)
_PERSON_WORDS_RE = re.compile(r"個人(?:帳號|頁面|頁|動態|版|的)?|我自己的?(?:帳號|頁面|臉書|FB)|本人", re.I)
_NAMED_RE = re.compile(r"[「『“\"]([^」』”\"]{1,40})[」』”\"]\s*(?:這個|那個)?(?:粉絲專頁|粉絲頁|粉專|專頁|粉絲團)"
                       r"|(?:粉絲專頁|粉絲頁|粉專|專頁|粉絲團)\s*[「『“\"]([^」』”\"]{1,40})[」』”\"]")


# A page named WITHOUT quotes, the way people say it: 「用好宅日常粉專的身分發」, 「以好宅日常
# 粉絲專頁的名義」. Only with 身分 / 名義 after it, so 「用我的粉專」 or 「在粉專發」 name nothing.
_NAMED_AS_RE = re.compile(r"(?:用|以)\s*([^\s，,。、「」『』]{2,30}?)\s*(?:這個|那個)?(?:粉絲專頁|粉絲頁|粉專|專頁|粉絲團)"
                          r"\s*的?\s*(?:身分|身份|名義)")
_NOT_A_NAME = ("我", "我的", "我們", "我們的", "自己", "自己的", "這個", "那個")
# Making a Page is done as the person - the Page does not exist yet. 「幫我建立一個小言 AI 的
# Facebook 粉絲專頁」 was read as 「post as a Page whose name is not known」 and the creation press
# was refused (2026-12-04). Only a making verb BEFORE the Page word: 「在粉專「X」建立貼文」 posts
# as X.
_MAKES_A_PAGE_RE = re.compile(r"(?:建立|創立|創建|開設|新開|開一個|開個|申請一個|新增一個)\s*(?:一個|個|新的?)?"
                              r"[^，,。；;]{0,24}?(?:粉絲專頁|粉絲頁|粉專|專頁|粉絲團)", re.I)


def makes_a_page(text: str) -> bool:
    return bool(_MAKES_A_PAGE_RE.search(text or ""))


def post_as(text: str) -> dict[str, str]:
    """{as, name} from what the owner said. A page named in quotes, or named before
    「粉專的身分」, is that page; a page named without one is 「one of my pages」 (name "");
    nothing said is the person, and so is making a new Page."""
    t = text or ""
    if makes_a_page(t):
        return {"as": PERSON, "name": ""}
    named = _NAMED_RE.search(t)
    if named:
        return {"as": PAGE, "name": (named.group(1) or named.group(2) or "").strip()}
    said = _NAMED_AS_RE.search(t)
    if said and said.group(1).strip() not in _NOT_A_NAME:
        return {"as": PAGE, "name": said.group(1).strip()}
    if _PAGE_WORDS_RE.search(t) and not _PERSON_WORDS_RE.search(t):
        return {"as": PAGE, "name": ""}
    return {"as": PERSON, "name": ""}


def _store() -> dict[str, Any]:
    from app.db import database

    value = database.get_setting(_SETTING, None)
    return value if isinstance(value, dict) else {}


def _account_key(name: str) -> str:
    return "".join(str(name or "").split()).casefold()


def _lists(platform: str) -> dict[str, dict[str, Any]]:
    """The Pages lists kept for a platform, one per account they were read under. A list
    kept before accounts were told apart is under "" (whose it was is not known)."""
    entry = _store().get(platform) or {}
    out = {str(k): dict(v) for k, v in (entry.get("by_account") or {}).items() if isinstance(v, dict)}
    if entry.get("pages") and "" not in out:
        out[""] = {"name": "", "pages": list(entry.get("pages") or [])}
    return out


def known_pages(platform: str, account: Optional[str] = None, *, every: bool = False) -> list[str]:
    """The Pages the platform listed for the owner.

    A list belongs to the account it was read under (2026-12-04: one list per platform let
    account A's Pages be offered as 「your Pages」 while account B was signed in, and each read
    overwrote the other account's). `account` names whose list; with none named, the list is
    known only when there is no doubt whose - a single list kept, or the one list of the one
    account the owner confirmed - never a list whose account is not known (one kept before
    accounts were told apart) and never another account's list only because it is the one
    kept (2026-12-05: account B signed in was offered A's Pages). `every` = all of them."""
    lists = _lists(platform)
    if every:
        seen: list[str] = []
        for v in lists.values():
            seen += [p for p in v.get("pages") or [] if p not in seen]
        return seen
    if account is not None:
        return list((lists.get(_account_key(account)) or {}).get("pages") or []) if _account_key(account) else []
    try:
        from app.safety import action_authorization as aa

        people = [a["name"] for a in aa.confirmed(platform) if (a.get("kind") or "person") == "person"]
    except Exception:  # noqa: BLE001
        people = []
    if len(people) == 1 and _account_key(people[0]) and _account_key(people[0]) in lists:
        return list(lists[_account_key(people[0])].get("pages") or [])
    return []


def remember_pages(platform: str, names: list[str], account: str = "") -> list[str]:
    """Keep the page names the platform listed for `account` (replacing that account's old
    list, never another account's)."""
    from app.db import database

    clean = []
    for n in names or []:
        n = " ".join(str(n or "").split())[:60]
        if n and n not in clean:
            clean.append(n)
    store = _store()
    entry = dict(store.get(platform) or {})
    by = {k: v for k, v in _lists(platform).items()}
    by[_account_key(account)] = {"name": " ".join(str(account or "").split())[:80], "pages": clean[:20]}
    entry.pop("pages", None)
    entry["by_account"] = by
    store[platform] = entry
    database.set_setting(_SETTING, store)
    return clean


def resolve(platform: str, who: dict[str, str]) -> dict[str, str]:
    """A page asked for by part of its name, or the only page there is, by its full name."""
    if who.get("as") != PAGE:
        return who
    pages = known_pages(platform)
    name = (who.get("name") or "").strip()
    if name:
        hits = [p for p in pages if name.lower() in p.lower()]
        return {"as": PAGE, "name": hits[0] if len(hits) == 1 else name}
    if len(pages) == 1:
        return {"as": PAGE, "name": pages[0]}
    return who


def describe(platform_name: str, who: dict[str, str]) -> str:
    if who.get("as") == PAGE:
        return f"{platform_name}粉絲專頁「{who['name']}」" if who.get("name") else f"{platform_name}的粉絲專頁"
    return f"{platform_name}個人帳號"


def guidance(platform: str, who: dict[str, str]) -> str:
    """What the model is told about WHO posts, for this post. General on purpose: the
    sites change their screens; what must hold is that the composer shows the right
    identity before anything is pressed."""
    pages = known_pages(platform)
    if who.get("as") == PAGE:
        if not who.get("name") and len(pages) != 1:
            listed = f"已知的專頁有：{'、'.join(pages)}。" if pages else ""
            return ("這篇要用粉絲專頁的身分發，但使用者沒說是哪一個專頁。" + listed
                    + "先用 social_accounts 看他有哪些專頁；只有一個就用它，好幾個就問他一次要用哪個。")
        return (f"這篇要用粉絲專頁「{who.get('name') or pages[0]}」的身分發，不是個人帳號。"
                "先打開那個專頁（在平台的專頁清單或搜尋專頁名稱），切換成用專頁身分操作，"
                "在專頁自己的發文框發；按發布前看清楚發文框上方顯示的名字是這個專頁，"
                "不是就先切換身分，切換不了就停下來說明，不要用個人帳號代發。")
    return ("這篇用使用者的個人帳號發。按發布前看清楚發文框上方顯示的是他本人的名字；"
            "如果顯示的是某個粉絲專頁，先切回個人身分。")


def known_handle() -> str:
    return str((_store().get("handle") or "")).strip()


def remember_handle(handle: str) -> None:
    from app.db import database

    store = _store()
    store["handle"] = (handle or "").strip()[:40]
    database.set_setting(_SETTING, store)
