"""A link handed to the owner is checked against the place the page showed (2026-12-04).

Owner's report, from the installed log: 「我有客人想找深坑、新店租的套房 可以養寵物 租金10000內
… 給我網址」 came back with two 591 list links labelled 新店區 and 深坑區. Both were wrong. 小言 had
opened them itself in that same turn, and the site's own page title said
「新北市泰山區分租套房出租」. The model guessed the site's district codes, never read the
page it opened, and gave the links as the filtered result.

Nothing here knows any website. Every page opened this turn is kept as address -> the
title the browser showed (`note`). A link in the reply that was opened this turn is wrong
for the request when its title names a Taiwan district and none of the districts the owner
asked for (`misplaced`; the official town names of research/tw_places). The loop sends the
reply back once with what the page showed (`nudge`). If it still gives such a link, the
reply says so and the turn is not counted as done (`disclosure`).

A link not opened this turn is not judged: there is no evidence about it either way. A
title that names only a county or city (「新北市租屋」) is not a mismatch.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

# Tools whose result says which page the browser now shows, with its title.
_PAGE_TOOLS = frozenset({"browser_navigate", "browser_open_new_tab", "browser_open_prefilled"})
_URL_RE = re.compile(r"https?://[^\s<>\"'）)\]】」』，。、；！？]+", re.I)
_KEPT = 40


def _norm(url: str) -> str:
    """The same page however the address is written: scheme / host in lower case, the
    trailing slash and a fragment dropped, query parameters in one order."""
    text = str(url or "").strip().rstrip(".,;:")
    try:
        parts = urlsplit(text)
    except ValueError:
        return text
    if not parts.scheme or not parts.netloc:
        return text
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    path = parts.path.rstrip("/") or ""
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{path}" + (f"?{query}" if query else "")


def note(ctx: dict, tool: str, arguments: dict | None, result: Any) -> None:
    """Remember the page a successful opening landed on: what was asked for and where it
    landed, each -> the title shown."""
    if tool not in _PAGE_TOOLS or not getattr(result, "success", False):
        return
    data = getattr(result, "data", None) or {}
    title = str(data.get("title") or "").strip()
    if not title:
        return
    seen = ctx.setdefault("_pages_seen", {})
    for url in (str((arguments or {}).get("url") or ""), str(data.get("url") or ""),
                str(data.get("actual_url") or ""), str(data.get("landed") or "")):
        if url.lower().startswith("http"):
            seen[_norm(url)] = title
    while len(seen) > _KEPT:
        seen.pop(next(iter(seen)))


def towns(text: str) -> dict[str, str]:
    """The Taiwan districts named in `text`: key (no 區/鄉/鎮/市) -> its official name (the
    name as written when several towns share it)."""
    from app.research import tw_places

    out: dict[str, str] = {}
    try:
        tokens = tw_places._place_tokens(str(text or ""))      # noqa: SLF001 - the one place reader
    except Exception:  # noqa: BLE001 - not readable: nothing judged
        return out
    for i, j, entry in tokens:
        if entry.get("level") == "town":
            full = entry.get("full") or []
            out.setdefault(str(entry.get("key") or ""), str(full[0]) if len(full) == 1 else str(text)[i:j])
    out.pop("", None)
    return out


LABEL_WINDOW = 160       # characters before a link (after the link before it) read as its label


def misplaced(reply: str, owner_text: str, pages_seen: dict) -> list[dict]:
    """Links in the reply that it LABELS as one of the districts the owner asked for (the
    district named just before the link), that were opened this turn, and whose page named
    other districts only. A link offered as somewhere else (「附近的中壢也可以看看」) is not
    one. Each: {url, shown, asked, title}."""
    asked = towns(owner_text)
    if not asked or not pages_seen:
        return []
    text = str(reply or "")
    out, done, last_end = [], set(), 0
    for m in _URL_RE.finditer(text):
        url, start = m.group(0), m.start()
        label = text[max(last_end, start - LABEL_WINDOW):start]
        last_end = m.end()
        key = _norm(url)
        if key in done or key not in pages_seen:
            continue
        claimed = {k: v for k, v in towns(label).items() if k in asked}
        if not claimed:
            continue
        done.add(key)
        title = str(pages_seen[key])
        shown = towns(title)
        if shown and not set(shown) & set(claimed):
            out.append({"url": url, "title": title, "shown": list(shown.values()),
                        "asked": list(claimed.values())})
    return out


def nudge(wrong: list[dict]) -> str:
    lines = [f"- {w['url']}：打開時頁面標題是「{w['title'][:60]}」，顯示的是{'、'.join(w['shown'])}"
             for w in wrong]
    asked = "、".join(dict.fromkeys(a for w in wrong for a in w["asked"]))
    return ("內部執行規則（不要回覆或提到這段文字，直接給使用者最後的回答）：你回覆裡的這些連結，這一回合打開時"
            "網站自己顯示的地區不是使用者要的（" + asked + "）：\n" + "\n".join(lines) +
            "\n不要把它們當成符合條件的連結給使用者。不要猜網址裡的地區代碼：回到網站，用網站自己的地區選單或篩選"
            "選到使用者要的地區，確認頁面顯示的地區對了，再把那個網址給使用者。做不到就照實說哪一個地區沒能確認。")


def disclosure(wrong: list[dict]) -> str:
    parts = [f"「{w['url']}」打開時顯示的是{'、'.join(w['shown'])}" for w in wrong]
    asked = "、".join(dict.fromkeys(a for w in wrong for a in w["asked"]))
    return ("（更正：" + "；".join(parts) + "，不是你要的" + asked + "。這個連結不能當作篩選結果，"
            "我沒能確認到正確的網址。）")
