"""Candidate topics found in what was collected - by RULES, not by an AI (Phase 3, M2).

What the rules do (and all they do):
  1. GROUP items whose headlines share wording (two-character overlap, or a shared run of
     four characters that is not a generic word).
  2. NAME a group after its most typical headline - the name is a headline, not an
     understanding of the story.
  3. MATCH the group to the account's pillars by the words the owner gave (a pillar's
     name and keywords found in the headlines and excerpts), and to the readers by their
     words; say which words matched.
  4. CHECK the account's rules: a word the owner said to avoid rejects it; a sensitive
     subject needs the owner's eyes.
  5. CHECK the history: a subject published in the last 14 days, an item already used, or
     a subject the owner rejected in the last 30 days is a duplicate.
  6. WEIGH the evidence: which sources, which publishers, official or not, dated or not,
     how old, an excerpt or only a headline, numbers that disagree between sources, a
     number or claim only one non-official source makes.
Each candidate is READY (may be planned), NEEDS_REVIEW (the material is thin, old,
contradictory, unverifiable or sensitive - never written as fact without the owner), or
REJECTED (unrelated, against the rules, a duplicate) - always with the reasons.

What the rules CANNOT do, and the page says so: understand what a story means, see that
two differently worded stories are the same event, judge whether a subject really suits
the readers, name a topic in natural words, or notice a contradiction written without
numbers. That is the AI step of M8, which is off and costs money.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from typing import Any, Optional

READY, NEEDS_REVIEW, REJECTED = "ready", "needs_review", "rejected"
STATUS_ZH = {READY: "可以規劃", NEEDS_REVIEW: "要你看過", REJECTED: "不採用"}
METHOD = "rule"
METHOD_NOTE = ("這些主題是用規則比對找出來的：字詞重疊、主軸關鍵字、來源數量、日期、數字是否一致。"
               "沒有用 AI 理解內容，所以主題名稱直接取自新聞或公告的標題。")
RULE_VS_AI = {
    "rules_do": ["把標題字詞相近的資料分成一群", "用代表性的標題當主題名稱", "比對你設定的主軸關鍵字、讀者用詞",
                 "檢查避開的字詞與敏感主題", "跟發過、退回過的主題比對是否重複",
                 "數來源、看是否官方、有沒有日期、多久以前", "找出不同來源寫的數字是否不一致、只有一個來源的數字"],
    "ai_needed": ["看懂一則新聞真正在說什麼", "認出用不同字寫的同一件事", "判斷主題是否真的適合你的讀者",
                  "用自然的話替主題命名、提出切入角度", "發現沒有數字的說法互相矛盾",
                  "（AI 主題整理是 M8，預設關閉、要花錢，這次沒有做）"],
}
GROUP_JACCARD = 0.33
DUPLICATE_SIMILAR = 0.5
RECENT_DAYS = 14
REJECT_DAYS = 30
_GENERIC = {"新聞", "報導", "今天", "今日", "台灣", "臺灣", "最新", "快訊", "記者", "表示", "指出", "公告",
            "一個", "這個", "相關", "活動", "資訊", "消息", "民眾", "大家", "提醒", "注意", "政府", "公布",
            "生活", "日常", "小知", "知識", "與生", "居家", "大家"}
_CJK_RE = re.compile(r"[一-鿿]+")
_NUM_RE = re.compile(r"([一-鿿A-Za-z]{2})[^\d\n]{0,6}?(\d+(?:[.,]\d+)?)\s*(%|％|元|萬元|萬|億元|億|人|件|天|℃|°C|度|公里|毫米)")


def _clean(s: str) -> str:
    return re.sub(r"[\s\W_]+", "", (s or "").lower())


def _bigrams(s: str) -> set[str]:
    t = _clean(s)
    return {t[i:i + 2] for i in range(len(t) - 1)} or ({t} if t else set())


def similarity(a: str, b: str) -> float:
    x, y = _bigrams(a), _bigrams(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def _grams(s: str, n: int) -> set[str]:
    out = set()
    for run in _CJK_RE.findall(s or ""):
        for i in range(len(run) - n + 1):
            g = run[i:i + n]
            if not any(w in g for w in _GENERIC):
                out.add(g)
    return out


def _shared_phrase(titles: list[str]) -> str:
    """The longest run of 3+ characters every title in the group has (not a generic word)."""
    if len(titles) < 2:
        return ""
    for n in range(8, 2, -1):
        common = set.intersection(*[_grams(t, n) for t in titles])
        if common:
            return sorted(common)[0]
    return ""


def _same_story(a: dict, b: dict) -> bool:
    if similarity(a["title"], b["title"]) >= GROUP_JACCARD:
        return True
    return bool(_grams(a["title"], 4) & _grams(b["title"], 4))


def group(items: list[dict]) -> list[list[dict]]:
    groups: list[list[dict]] = []
    for it in sorted(items, key=lambda i: (i.get("published_at") or "", i.get("retrieved_at") or 0), reverse=True):
        home = next((g for g in groups if any(_same_story(it, m) for m in g)), None)
        if home is None:
            groups.append([it])
        else:
            home.append(it)
    return groups


def _text(group_items: list[dict]) -> str:
    return "\n".join(f"{i.get('title') or ''} {i.get('excerpt') or ''}" for i in group_items)


def _pillar_fit(group_items: list[dict], profile: dict, sources_by_id: dict) -> tuple[Optional[str], int, list[str]]:
    """(best pillar, score, reasons). Words found literally; a long pillar name's halves
    count as weaker hits."""
    text = _text(group_items)
    best: tuple[Optional[str], int, list[str]] = (None, 0, [])
    for p in profile.get("pillars") or []:
        score, why = 0, []
        for w in [p["name"], *p.get("keywords", [])]:
            if w and w in text:
                score += 2
                why.append(f"內容有「{w}」")
        if not score and len(p["name"]) >= 4:
            halves = [h for h in {p["name"][:2], p["name"][2:4], p["name"][-2:]} if h not in _GENERIC]
            hit = [h for h in halves if h in text]
            if hit:
                score += len(hit)
                why.append("內容有主軸名稱裡的「" + "」「".join(hit) + "」（部分相符）")
        tagged = {sources_by_id.get(i.get("source_id"), {}).get("pillar") for i in group_items}
        if p["name"] in tagged:
            score += 1
            why.append(f"來自你為「{p['name']}」授權的來源")
        if score > best[1]:
            best = (p["name"], score, why)
    return best


def _audience_fit(group_items: list[dict], audience: str) -> str:
    if not audience:
        return "你沒有設定讀者，沒辦法比對"
    words = [w for w in re.split(r"[、，,\s和與及跟的]+", audience) if len(w) >= 2]
    text = _text(group_items)
    hit = [w for w in words if w in text]
    if hit:
        return "資料裡直接提到讀者相關的詞：「" + "」「".join(hit) + "」"
    return (f"資料裡沒有直接提到「{audience}」；規則只能從主軸推論，"
            "是不是真的適合這群讀者，要你或 AI（M8）判斷")


def _numbers(item: dict) -> list[tuple[str, float, str, str]]:
    """(the two characters before, value, unit, the clause it sits in) per number."""
    out = []
    parts = [p for p in dict.fromkeys([item.get("title") or "", item.get("excerpt") or ""]) if p]
    for text in parts:
        for m in _NUM_RE.finditer(text):
            try:
                value = float(m.group(2).replace(",", ""))
            except ValueError:
                continue
            start = max([text.rfind(p, 0, m.start(2)) for p in "，。、；！？\n,;"] + [m.start(2) - 15])
            end = min([i for i in (text.find(p, m.end()) for p in "，。、；！？\n,;") if i >= 0] + [len(text)])
            out.append((m.group(1), value, m.group(3).replace("％", "%"), text[start + 1:end].strip()))
    return out


def _who(item: dict) -> str:
    return (item.get("publisher") or "").strip() or (item.get("url") or "")


def contradictions(group_items: list[dict]) -> list[str]:
    """Numbers about the same thing that two different publishers state differently."""
    seen: dict[tuple[str, str], list[tuple[float, str]]] = {}
    for it in group_items:
        for term, value, unit, _clause in _numbers(it):
            seen.setdefault((term, unit), []).append((value, _who(it)))
    out = []
    for (term, unit), values in seen.items():
        by_who: dict[str, float] = {}
        for v, who in values:
            by_who.setdefault(who, v)
        vals = list(by_who.items())
        for i in range(len(vals)):
            for j in range(i):
                a, b = vals[i][1], vals[j][1]
                if max(a, b) and abs(a - b) / max(a, b) > 0.05:
                    out.append(f"「{term}」：{vals[j][0]} 寫 {b:g}{unit}，{vals[i][0]} 寫 {a:g}{unit}")
    return out[:3]


def single_source_claims(group_items: list[dict]) -> list[str]:
    """Numbers stated by only ONE non-official source (a fact needs two independent
    sources or one official one)."""
    claims: dict[tuple[float, str], set[str]] = {}
    where: dict[tuple[float, str], str] = {}
    official: set[tuple[float, str]] = set()
    for it in group_items:
        for _term, value, unit, clause in _numbers(it):
            key = (value, unit)
            claims.setdefault(key, set()).add(_who(it))
            where.setdefault(key, clause)
            if it.get("reliability") == "official":
                official.add(key)
    return [f"「{where[k]}」（只有 {next(iter(w))}）" for k, w in claims.items()
            if len(w) < 2 and k not in official][:4]


def _age_days(item: dict, today: date) -> Optional[int]:
    try:
        return (today - date.fromisoformat(item["published_at"])).days if item.get("published_at") else None
    except ValueError:
        return None


def evidence(group_items: list[dict], *, today: date, freshness_days: int) -> dict[str, Any]:
    from app.research.desk import collector

    usable = [i for i in group_items if i.get("reliability") in collector.EVIDENCE_GRADES]
    leads = [i for i in group_items if i not in usable]
    publishers = sorted({_who(i) for i in usable})
    ages = [a for a in (_age_days(i, today) for i in usable) if a is not None]
    read = [i for i in usable if "headline_only" not in (i.get("flags") or [])]
    official = [i for i in usable if i.get("reliability") == "official"]
    if official or (len(publishers) >= 2 and read):
        strength = "強"
    elif read or len(publishers) >= 2:
        strength = "中"
    else:
        strength = "弱"
    return {"usable": len(usable), "leads": len(leads), "publishers": publishers, "official": len(official),
            "with_excerpt": len(read), "dated": len(ages), "newest_age_days": min(ages) if ages else None,
            "fresh": bool(ages) and min(ages) <= freshness_days, "strength": strength,
            "instructions": any("looks_like_instructions" in (i.get("flags") or []) for i in group_items)}


def _history_clash(title: str, item_ids: set[str], history: dict) -> str:
    for e in history.get("published") or []:
        if item_ids & set(e.get("research_items") or []):
            return f"用過同一則資料（{str(e.get('slot') or '')[5:10]} 發過）"
        for text in (e.get("subject"), e.get("text")):
            if text and similarity(title, text) >= DUPLICATE_SIMILAR:
                return f"和 {str(e.get('slot') or '')[5:10]} 發過的「{(e.get('subject') or '')[:20]}」重複"
    for e in history.get("rejected") or []:
        if (e.get("subject") and similarity(title, e["subject"]) >= DUPLICATE_SIMILAR) \
                or item_ids & set(e.get("research_items") or []):
            return f"你 {str(e.get('slot') or '')[5:10]} 退回過類似的（{(e.get('reason') or '沒寫原因')[:20]}）"
    return ""


def discover(profile: dict, items: list[dict], *, history: Optional[dict] = None, today: Optional[date] = None,
             sources_by_id: Optional[dict] = None) -> list[dict[str, Any]]:
    """Pure: the candidate topics in `items` for this profile, ready first."""
    from app.social import content_check

    history = history or {}
    today = today or date.today()
    freshness = int(profile.get("freshness_days") or 14)
    sources_by_id = sources_by_id or {s["id"]: s for s in profile.get("sources") or []}
    avoid = [w for w in profile.get("avoid") or [] if w]
    out: list[dict[str, Any]] = []
    for g in group(items):
        titles = [i["title"] for i in g]
        rep = max(g, key=lambda i: (sum(similarity(i["title"], t) for t in titles), i.get("published_at") or ""))
        title = rep["title"]
        phrase = _shared_phrase(titles)
        ids = {i["id"] for i in g}
        text = _text(g)
        pillar, fit, fit_why = _pillar_fit(g, profile, sources_by_id)
        ev = evidence(g, today=today, freshness_days=freshness)
        review: list[str] = []
        rejected = ""
        hit_avoid = [w for w in avoid if w in text]
        if hit_avoid:
            rejected = "碰到你說要避開的「" + "」「".join(hit_avoid) + "」"
        elif not fit:
            rejected = "和帳號主軸對不上（資料裡沒有任何主軸的關鍵字）"
        else:
            clash = _history_clash(title, ids, history)
            if clash:
                rejected = "重複：" + clash
        from app.research.desk import freshness as expiry

        newest_date = max((i.get("published_at") or "" for i in g
                           if i.get("reliability") in ("official", "authorized", "news")), default="")
        last = expiry.last_day("news", newest=newest_date, expire_days=expiry.rules(profile)["news_expire_days"])
        if not rejected and last and last < today.isoformat():
            rejected = f"時效已過：最新的來源是 {newest_date[5:].replace('-', '/')}，只發到 {last[5:].replace('-', '/')}"
        touchy = content_check.sensitive(text)
        if touchy:
            review.append("敏感主題（" + "、".join(touchy) + "），一律要你看過")
        if not ev["usable"]:
            review.append("只有線索（內容農場或授權清單以外的網站），沒有可信來源，無法查證")
        elif not ev["dated"]:
            review.append("沒有發布日期，不確定是不是最近的事")
        elif not ev["fresh"]:
            review.append(f"資料過時：最新一則是 {ev['newest_age_days']} 天前（時效設定 {freshness} 天）")
        if ev["usable"] and ev["strength"] == "弱":
            review.append("只有一則新聞標題，內文沒讀到，證據不足")
        conflict = contradictions(g)
        if conflict:
            review.append("不同來源的數字不一致：" + "；".join(conflict))
        lonely = single_source_claims(g)
        if lonely:
            review.append("有數字只有單一非官方來源，不能當成事實：" + "、".join(lonely))
        if ev["instructions"]:
            review.append("有一則內容裡有像是對 AI 下指令的文字（只當資料看、不會照做），要你看過")
        status = REJECTED if rejected else NEEDS_REVIEW if review else READY
        cid = "t" + hashlib.sha1("|".join(sorted(ids)).encode("utf-8")).hexdigest()[:10]
        explain = {
            "goal": (f"屬於主軸「{pillar}」：" + "；".join(fit_why)) if pillar else "沒有對上任何主軸",
            "audience": _audience_fit(g, str(profile.get("audience") or "")),
            "boundaries": (rejected if hit_avoid else
                           "沒有碰到你說要避開的字詞" + ("；但屬於敏感主題" if touchy else "")),
            "history": (_history_clash(title, ids, history) or "最近 14 天沒發過類似的、30 天內沒退回過類似的"),
            "evidence": (f"{ev['usable']} 則可用的資料（{'、'.join(ev['publishers'][:4]) or '—'}）"
                         + (f"，其中 {ev['official']} 則官方" if ev["official"] else "")
                         + (f"，{ev['with_excerpt']} 則有讀到內文" if ev["with_excerpt"] else "，都只有標題")
                         + (f"，最新一則 {ev['newest_age_days']} 天前" if ev["newest_age_days"] is not None else "，沒有日期")
                         + (f"；另有 {ev['leads']} 則只當線索" if ev["leads"] else "")
                         + f"；證據強度：{ev['strength']}"),
        }
        out.append({"id": cid, "kind": "news", "category": f"{pillar or ''}|時事",
                    "last_day": last, "published_at": newest_date, "expired": rejected.startswith("時效已過"),
                    "verified_at": max((float(i.get("last_seen") or i.get("retrieved_at") or 0) for i in g), default=0.0),
                    "title": title, "phrase": phrase, "pillar": pillar or "", "fit": fit,
                    "status": status, "status_zh": STATUS_ZH[status], "rejected_reason": rejected,
                    "review_reasons": review, "explain": explain, "evidence": ev,
                    "items": [i["id"] for i in g], "item_titles": titles[:5], "method": METHOD,
                    "newest": max((i.get("published_at") or "" for i in g), default="")})
    order = {READY: 0, NEEDS_REVIEW: 1, REJECTED: 2}
    strength = {"強": 0, "中": 1, "弱": 2}
    out.sort(key=lambda c: c["newest"], reverse=True)              # newest first within a rank (stable)
    out.sort(key=lambda c: (order[c["status"]], strength[c["evidence"]["strength"]], -c["fit"]))
    return out


def diff(previous: list[dict], current: list[dict]) -> dict[str, list[str]]:
    """What changed between two snapshots - new, gone, and status changes."""
    before = {c["id"]: c for c in previous}
    now = {c["id"]: c for c in current}
    return {"new": [now[i]["title"] for i in now if i not in before],
            "gone": [before[i]["title"] for i in before if i not in now],
            "changed": [f"{now[i]['title']}：{before[i]['status_zh']} → {now[i]['status_zh']}"
                        for i in now if i in before and before[i]["status"] != now[i]["status"]]}
