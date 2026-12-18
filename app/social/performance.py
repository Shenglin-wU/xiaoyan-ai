"""How an account's posts did, and what 小言 changes or suggests because of it (M7).

Built on the generic app/performance (store + analysis); this module says what the
numbers MEAN for a social account:

  metrics   likes count least, comments / shares / saves more (a reader acted on it).
            Views, impressions and follower changes are SHOWN but never scored: chasing
            views is how accounts end up writing bait, and a follower change cannot be
            pinned on one post.
  sources   simulated (made up, labelled 模擬), manual (the owner typed it), verified
            (read back from the platform - not possible yet). Simulated numbers steer the
            plan only while the account publishes to the local mock platform; for a real
            account they are shown but never used.
  planning  `adjustments` gives the topic score's 「過去成效」 part (0-5 of 100 points):
            the topic's category, else its pillar, else its kind, from at least MIN_SAMPLE
            posts, shrunk towards ordinary. Only for kinds of topic the owner agreed to
            (a proposal is never promoted), only while the owner leaves it on, and only
            once the account has MIN_ACCOUNT posts with numbers.
  never     expands a permission, changes the schedule, the number of posts, the tone or
            the goal, relaxes a content or freshness check, stops a pillar the owner set.
            Those are SUGGESTIONS for the owner, with the reason.
"""

from __future__ import annotations

import random
from datetime import datetime
from typing import Any, Optional

from app.performance import analysis
from app.performance import store as pstore

METRICS: dict[str, dict[str, Any]] = {
    "views": {"zh": "觀看／觸及", "weight": 0, "why": "只看觸及，不算分（不追求觀看數）"},
    "impressions": {"zh": "曝光", "weight": 0, "why": "只看觸及，不算分"},
    "likes": {"zh": "讚／心情", "weight": 1, "why": "按讚最容易，算得最輕"},
    "comments": {"zh": "留言", "weight": 3, "why": "讀者願意回應"},
    "shares": {"zh": "分享", "weight": 3, "why": "讀者覺得值得轉給別人"},
    "saves": {"zh": "收藏", "weight": 3, "why": "讀者覺得有用、想留著"},
    "followers_change": {"zh": "粉絲增減", "weight": 0, "signed": True,
                         "why": "很難算到單一篇上，只列出來不計分"},
}
WEIGHTS = {k: float(v["weight"]) for k, v in METRICS.items()}
MIN_ACCOUNT = 5
PERF_WEIGHT = 5
MEDIA_ZH = {"text": "純文字", "image": "照片", "video": "影片"}
KIND_ZH = {"news": "時事", "occasion": "節日", "evergreen": "常青", "owner": "你指定", "rotation": "主題輪替"}
GROUP_ZH = {"category": "主題類別", "pillar": "主軸", "kind": "題型", "media_type": "素材", "time": "發文時段"}
PRINCIPLES = [
    "成效分數只看留言、分享、收藏和讚（讚算最輕）；觀看數和粉絲數只列出來，不拿來追。",
    "不會為了數字寫釣讚、引戰或「留言+1」的內容，內容和事實檢查照舊。",
    "只在你同意過的主題類別裡小幅調整排序（最多影響 5 分，滿分 100）；不會自己加新類別、加發文次數、改時間或改語氣。",
    "篇數太少不下結論；單篇特別紅的最多算平常的 3 倍。",
    "模擬數字只在發到本機模擬平台時參考；接上真的帳號後，模擬數字只顯示、不採用。",
]


def owner_key(assignment_id: int) -> str:
    return f"assignment:{int(assignment_id)}"


def _band(hour: int) -> str:
    return "早上" if 5 <= hour < 11 else "中午" if hour < 14 else "下午" if hour < 18 else "晚上" if hour < 23 else "深夜"


def _media_type(draft: dict) -> str:
    media = draft.get("media") or []
    if not media:
        return "text"
    from app.media_library import index

    return "video" if (index.kind_of(media[0]) or "image") == "video" else "image"


def attributes(assignment: dict, draft: dict) -> dict[str, Any]:
    plan = draft.get("plan") or {}
    cal = plan.get("calendar") or {}
    research = plan.get("research") or {}
    kind = str(cal.get("kind") or "rotation")
    pillar = str(cal.get("pillar") or research.get("pillar") or plan.get("topic") or "")
    try:
        slot = datetime.fromisoformat(str(draft.get("slot")))
        hour, weekday = slot.hour, slot.weekday()
    except (TypeError, ValueError):
        hour, weekday = 0, 0
    spec = assignment.get("spec") or {}
    return {"subject": str(plan.get("subject") or plan.get("topic") or ""), "topic": str(plan.get("topic") or ""),
            "angle": str(plan.get("angle") or ""), "pillar": pillar, "kind": kind,
            "category": str(cal.get("category") or ""), "media_type": _media_type(draft),
            "platform": str(draft.get("platform") or spec.get("platform") or ""),
            "account": str(spec.get("account") or ""), "post_id": str(draft.get("post_id") or ""),
            "hour": hour, "time": _band(hour), "weekday": weekday}


def note_published(assignment: dict, draft: dict) -> None:
    """A post went out: it can now carry results (called from the social handler)."""
    pstore.put_item(owner_key(assignment["id"]), str(draft["id"]), occurred_at=str(draft.get("slot") or ""),
                    attrs=attributes(assignment, draft))


def sync(assignment: dict) -> int:
    """Make sure every published post of the account is known (older drafts included)."""
    from app.assignments import engine

    known = {i["item"] for i in pstore.items(owner_key(assignment["id"]))}
    n = 0
    for d in engine.store.drafts(assignment["id"]):
        if d.get("status") == engine.DONE and str(d["id"]) not in known:
            note_published(assignment, d)
            n += 1
    return n


def _counted_sources(assignment: dict) -> set[str]:
    real = str((assignment.get("spec") or {}).get("publisher") or "mock") != "mock"
    return {"verified", "manual"} if real else {"verified", "manual", "simulated"}


def record(assignment: dict, draft_id: str, metrics: dict[str, Any], *, source: str = "manual",
           observed_at: Optional[float] = None, note: str = "") -> dict[str, Any]:
    """Keep one reading for one of THIS account's published posts."""
    from app.assignments import engine

    if source == "verified":
        raise pstore.RecordError("「已驗證」只能由小言從平台讀回，不能手動標")
    draft = engine.store.get_draft(str(draft_id))
    if not draft or int(draft.get("assignment_id") or 0) != int(assignment["id"]):
        raise pstore.RecordError("這一篇不屬於這個帳號")
    if draft.get("status") != engine.DONE:
        raise pstore.RecordError("這一篇還沒有發出，不能記成效")
    note_published(assignment, draft)
    return pstore.add_reading(owner_key(assignment["id"]), str(draft_id), metrics, source=source,
                              allowed=METRICS, observed_at=observed_at, note=note)


def adjust_on(assignment: dict) -> bool:
    return bool((assignment.get("spec") or {}).get("performance_adjust", True))


# ── the analysis ────────────────────────────────────────────────────────────────
def _rows(assignment: dict) -> tuple[list[dict], list[dict], dict[str, float]]:
    """(rows used for planning, every row with numbers, typical values)."""
    owner = owner_key(assignment["id"])
    items = {i["item"]: i for i in pstore.items(owner)}
    counted = _counted_sources(assignment)
    best_all = pstore.latest(owner)
    best_counted = pstore.latest(owner, sources=counted)
    base = analysis.baselines([{"metrics": r["metrics"]} for r in best_counted.values()], WEIGHTS)
    every, used = [], []
    for item, r in best_all.items():
        it = items.get(item)
        if not it:
            continue
        reading = best_counted.get(item)
        idx, metrics_used = (analysis.index_of(reading["metrics"], base, WEIGHTS) if reading else (None, []))
        row = {"item": item, "occurred_at": it["occurred_at"], **it["attrs"], "metrics": r["metrics"],
               "source": r["source"], "source_zh": r["source_zh"], "observed_at": r["observed_at"],
               "index": idx, "metrics_used": metrics_used, "counted": reading is not None and idx is not None,
               "counted_source": (reading or {}).get("source")}
        if reading is None:
            row["not_counted_why"] = "模擬數字不用在真的帳號上"
        elif idx is None:
            row["not_counted_why"] = "只有觀看或粉絲數，沒有可以計分的數字（留言、分享、收藏、讚）"
        every.append(row)
        if row["counted"]:
            used.append(row)
    every.sort(key=lambda r: r["occurred_at"])
    used.sort(key=lambda r: r["occurred_at"])
    return used, every, base


def _name(group_key: str, value: str) -> str:
    if group_key == "category":
        pillar, kind = (value + "|").split("|")[:2]
        return f"{pillar}（{kind}）"
    if group_key == "kind":
        return KIND_ZH.get(value, value)
    if group_key == "media_type":
        return MEDIA_ZH.get(value, value)
    return value


def _groups(used: list[dict]) -> dict[str, list[dict]]:
    order = lambda r: r["occurred_at"]  # noqa: E731
    out = {}
    for key in ("category", "pillar", "kind", "media_type", "time"):
        gs = analysis.groups(used, lambda r, k=key: str(r.get(k) or ""), order=order)
        for g in gs:
            g["name"] = _name(key, g["value"])
            g["sources"] = sorted({r["counted_source"] for r in used if str(r.get(key) or "") == g["value"]})
        out[key] = gs
    return out


def adjustments(assignment: dict) -> dict[str, Any]:
    """What the topic score's 「過去成效」 part reads (scoring.performance)."""
    from app.social import editorial_memory as memory

    used, _every, _base = _rows(assignment)
    out: dict[str, Any] = {"active": False, "why": "", "approved": set(memory.approved_categories(assignment["id"])),
                           "by": {}, "weight": PERF_WEIGHT, "points_for": points_for,
                           "simulated": any(r["counted_source"] == "simulated" for r in used)}
    if not adjust_on(assignment):
        out["why"] = "你關掉了「依成效調整排序」"
        return out
    if len(used) < MIN_ACCOUNT:
        out["why"] = f"有成效數字的貼文只有 {len(used)} 篇，至少 {MIN_ACCOUNT} 篇才開始調整"
        return out
    out["active"] = True
    out["total"] = len(used)
    for key, gs in _groups(used).items():
        if key in ("category", "pillar", "kind"):
            out["by"][key] = {g["value"]: g for g in gs}
    return out


def points_for(candidate: dict, results: Optional[dict]) -> tuple[float, str]:
    """(points out of PERF_WEIGHT, why) for one candidate topic."""
    mid = PERF_WEIGHT / 2
    if not results:
        return mid, "還沒有成效資料，給中間值"
    if not results.get("active"):
        return mid, (results.get("why") or "成效資料還不能用") + "，給中間值"
    kind = candidate.get("kind")
    if kind in ("news", "occasion") and candidate.get("category") not in results.get("approved", set()):
        return mid, "這一類主題你還沒同意，不依成效調整"
    for key in ("category", "pillar", "kind"):
        value = str(candidate.get(key) or "")
        g = results["by"].get(key, {}).get(value)
        if g and results.get("total") and g["n"] >= results["total"]:
            continue                        # every post is in it: that is the account itself, not a comparison
        if g and g["n"] >= analysis.MIN_SAMPLE:
            pts, _f = analysis.as_points(g, PERF_WEIGHT)
            sim = "（含模擬數字）" if "simulated" in g.get("sources", []) else ""
            low = "，最近 3 篇都偏低" if g["verdict"] == "repeated_low" else ""
            return pts, (f"「{_name(key, value)}」{g['n']} 篇的成效約平常的 {g['shrunk']:.2f} 倍"
                         f"（{g['confidence_zh']}{low}）{sim}")
    return mid, "這類主題發過的篇數還太少，不下結論，給中間值"


def _similar_line(row: dict, used: list[dict]) -> str:
    earlier = [r for r in used if r["occurred_at"] < row["occurred_at"] and r["item"] != row["item"]]
    parts = []
    for key, zh in (("pillar", "同主軸"), ("media_type", "同素材類型")):
        same = [r["index"] for r in earlier if r.get(key) == row.get(key)]
        if len(same) >= 2 and row.get("index") is not None:
            typical = sorted(same)[len(same) // 2]
            ratio = row["index"] / typical if typical else 0
            parts.append(f"比之前{zh}的 {len(same)} 篇{'好' if ratio >= 1.15 else '差' if ratio <= 0.85 else '差不多'}"
                         f"（{ratio:.1f} 倍）")
    return "；".join(parts) or "之前同類的貼文還不夠，無法比"


def _suggestions(assignment: dict, used: list[dict], grouped: dict[str, list[dict]], adj: dict) -> list[dict]:
    out: list[dict] = []
    if len(used) < MIN_ACCOUNT:
        out.append({"kind": "wait", "text": f"資料還太少：目前 {len(used)} 篇有成效數字，至少 {MIN_ACCOUNT} 篇才會開始調整主題排序。",
                    "why": "篇數太少時，好壞多半是運氣", "applied": False, "decision": ""})
        return out
    applied = adj.get("active", False)
    approved = adj.get("approved", set())
    seen_pillars = set()
    for g in grouped["category"] + grouped["pillar"]:
        if g["n"] < analysis.MIN_SAMPLE:
            continue
        pillar = g["value"].split("|")[0]
        is_cat = "|" in g["value"]
        if is_cat and g["value"].split("|")[1] in ("時事", "節日") and g["value"] not in approved:
            continue                                     # never steers a kind the owner has not agreed to
        if pillar in seen_pillars and not is_cat:
            continue
        sim = "（根據的數字含模擬）" if "simulated" in g["sources"] else ""
        if g["verdict"] == "better":
            seen_pillars.add(pillar)
            out.append({"kind": "more", "text": f"「{g['name']}」表現比較好，接下來會稍微多排這類主題。",
                        "why": f"{g['confidence_zh']}，成效約平常的 {g['shrunk']:.2f} 倍{sim}",
                        "applied": applied, "decision": ""})
        elif g["verdict"] == "repeated_low":
            seen_pillars.add(pillar)
            out.append({"kind": "less", "text": f"「{g['name']}」最近 3 篇都低於平常，接下來會稍微少排。",
                        "why": f"最近三篇是平常的 {'、'.join(f'{v:.1f}' for v in g['last'])} 倍{sim}",
                        "applied": applied,
                        "decision": "要不要換個寫法、或暫停這個主軸？這要你決定，小言不會自己停掉你設定的主軸。"})
        elif g["verdict"] == "weaker":
            seen_pillars.add(pillar)
            out.append({"kind": "less", "text": f"「{g['name']}」整體比平常差一些，排序會稍微往後。",
                        "why": f"{g['confidence_zh']}，成效約平常的 {g['shrunk']:.2f} 倍{sim}",
                        "applied": applied, "decision": ""})
    media = [g for g in grouped["media_type"] if g["n"] >= analysis.MIN_SAMPLE]
    if len(media) >= 2 and media[0]["shrunk"] >= media[-1]["shrunk"] * 1.3:
        best, worst = media[0], media[-1]
        ask = ("素材只會用你核准資料夾裡的檔案；要多用" + best["name"] + "，請在素材庫加入。"
               if best["value"] != "text" else "")
        out.append({"kind": "media", "text": f"「{best['name']}」的貼文比「{worst['name']}」好（{best['shrunk']:.2f} 倍對 {worst['shrunk']:.2f} 倍）。",
                    "why": f"{best['confidence_zh']}；{worst['confidence_zh']}", "applied": False,
                    "decision": ask or "建議就好，不會自己改素材的用法。"})
    times = [g for g in grouped["time"] if g["n"] >= analysis.MIN_SAMPLE]
    if len(times) >= 2 and times[0]["shrunk"] >= times[-1]["shrunk"] * 1.3:
        out.append({"kind": "time", "text": f"「{times[0]['name']}」發的比「{times[-1]['name']}」好。",
                    "why": f"{times[0]['confidence_zh']}；{times[-1]['confidence_zh']}", "applied": False,
                    "decision": "改發文時間要你決定，小言不會自己改排程。"})
    thin = [g for g in grouped["pillar"] if g["n"] < analysis.MIN_SAMPLE]
    if thin:
        out.append({"kind": "wait", "text": "、".join(f"「{g['name']}」" for g in thin[:4]) + " 發過的篇數還太少，先不下結論。",
                    "why": f"每一類至少要 {analysis.MIN_SAMPLE} 篇有數字", "applied": False, "decision": ""})
    if not any(s["kind"] in ("more", "less") for s in out):
        out.append({"kind": "steady", "text": "各類主題的成效都差不多，排序先不調整。", "why": "沒有明顯比較好或比較差的主題",
                    "applied": False, "decision": ""})
    if not applied and any(s["kind"] in ("more", "less") for s in out):
        for s in out:
            if s["kind"] in ("more", "less"):
                s["applied"] = False
        out.insert(0, {"kind": "off", "text": adj.get("why") or "目前沒有依成效調整排序", "why": "",
                       "applied": False, "decision": ""})
    return out


def view(assignment: dict) -> dict[str, Any]:
    """What the page shows: overview, every post, groups, suggestions, what it changed."""
    sync(assignment)
    owner = owner_key(assignment["id"])
    used, every, base = _rows(assignment)
    grouped = _groups(used)
    adj = adjustments(assignment)
    from app.social import research_link

    cal = research_link.load_calendar(assignment["id"])
    sources_count = {s: sum(1 for r in every if r["source"] == s) for s in pstore.SOURCES}
    totals = {}
    for m in METRICS:
        vals = [r["metrics"][m] for r in every if m in r["metrics"]]
        if vals:
            totals[m] = {"sum": sum(vals), "posts": len(vals), "zh": METRICS[m]["zh"]}
    posts = []
    all_items = {i["item"]: i for i in pstore.items(owner)}
    # A metric is 「missing」 from a post only when this account's other posts have it
    # (a platform that never shows saves would otherwise mark every post).
    seen_metrics = {k for r in every for k in r["metrics"]}
    with_data = {r["item"] for r in every}
    for r in every:
        m = r["metrics"]
        acts = sum(m.get(k, 0) for k in ("likes", "comments", "shares", "saves"))
        rate = f"{acts / m['views'] * 100:.1f}%" if m.get("views") else ""
        posts.append({**{k: r.get(k) for k in ("item", "occurred_at", "subject", "pillar", "kind", "category", "media_type",
                                              "time", "source", "source_zh", "counted", "not_counted_why",
                                              "metrics_used", "post_id")},
                      "kind_zh": KIND_ZH.get(r.get("kind"), r.get("kind")), "media_zh": MEDIA_ZH.get(r.get("media_type"), ""),
                      "metrics": m, "index": round(r["index"], 2) if r["index"] is not None else None,
                      "missing": [METRICS[k]["zh"] for k in METRICS if k not in m and k in seen_metrics],
                      "rate": rate, "compare": _similar_line(r, used) if r["counted"] else "",
                      "readings": len(pstore.readings(owner, r["item"]))})
    waiting = [{"item": i, "occurred_at": it["occurred_at"], "subject": it["attrs"].get("subject", ""),
                "media_zh": MEDIA_ZH.get(it["attrs"].get("media_type"), "")}
               for i, it in all_items.items() if i not in with_data]
    waiting.sort(key=lambda w: w["occurred_at"])
    def _distinct(verdicts: tuple[str, ...]) -> list[dict]:
        """Category groups, plus a pillar group only when it is not the same posts as one of
        its categories (a pillar written only as 常青 would otherwise be listed twice)."""
        cats = [g for g in grouped["category"] if g["verdict"] in verdicts]
        out = list(cats)
        for g in grouped["pillar"]:
            if g["verdict"] in verdicts and not any(c["value"].split("|")[0] == g["value"] and c["n"] == g["n"]
                                                    for c in grouped["category"]):
                out.append(g)
        return out

    working = _distinct(("better",))
    improve = _distinct(("weaker", "repeated_low"))
    return {
        "metrics": {k: {"zh": v["zh"], "weight": v["weight"], "why": v["why"], "signed": bool(v.get("signed"))}
                    for k, v in METRICS.items()},
        "sources_zh": pstore.SOURCES, "counted_sources": sorted(_counted_sources(assignment)),
        "published": len(all_items), "with_data": len(every), "used": len(used), "sources": sources_count,
        "typical": {k: round(v, 1) for k, v in base.items()}, "totals": totals,
        "posts": posts[::-1], "waiting": waiting[::-1][:30],
        "groups": {k: v for k, v in grouped.items()}, "group_names": GROUP_ZH,
        "working": working, "improve": improve,
        "suggestions": _suggestions(assignment, used, grouped, adj),
        "active": adj["active"], "inactive_why": adj["why"], "adjust_on": adjust_on(assignment),
        "simulated_in_use": adj["simulated"], "min_account": MIN_ACCOUNT, "min_sample": analysis.MIN_SAMPLE,
        "weight": PERF_WEIGHT, "principles": PRINCIPLES, "version": pstore.version(owner),
        "calendar_effect": cal.get("results_effect"),
    }


# ── fictional demo numbers ──────────────────────────────────────────────────────
def simulate(assignment: dict, *, seed: int = 7, leaning: Optional[dict[str, float]] = None,
             media_lift: Optional[dict[str, float]] = None, only_missing: bool = True,
             noise: float = 0.15, drop_some: bool = True) -> dict[str, Any]:
    """Made-up numbers for the account's published posts (labelled 模擬, never verified).

    `leaning`: pillar -> how it tends to do (1.0 ordinary). Without it each pillar gets a
    seeded leaning. Some metrics are left out on purpose (a platform that shows no saves,
    a post whose views were not read), as real numbers often are."""
    sync(assignment)
    owner = owner_key(assignment["id"])
    rng = random.Random(f"{seed}:{assignment['id']}")
    have = set(pstore.latest(owner)) if only_missing else set()
    media_lift = media_lift or {"text": 0.9, "image": 1.0, "video": 1.25}
    added = 0
    for it in pstore.items(owner):
        if it["item"] in have:
            continue
        a = it["attrs"]
        pillar = a.get("pillar") or ""
        lean = (leaning or {}).get(pillar)
        if lean is None:
            lean = 0.7 + (sum(map(ord, pillar)) % 7) / 10
        f = lean * media_lift.get(a.get("media_type") or "text", 1.0) * rng.uniform(1 - noise, 1 + noise)
        views = int(800 * f * rng.uniform(1 - noise / 2, 1 + noise / 2))
        metrics: dict[str, Any] = {"views": views, "likes": int(40 * f), "comments": int(6 * f),
                                   "shares": int(4 * f), "saves": int(5 * f),
                                   "followers_change": rng.randint(-2, 4)}
        if drop_some and rng.random() < 0.25:
            metrics.pop("saves")                       # not every platform shows saves
        if drop_some and rng.random() < 0.15:
            metrics.pop("views")                       # a reading without views
        pstore.add_reading(owner, it["item"], metrics, source="simulated", allowed=METRICS,
                           note="虛構示範數據（模擬）")
        added += 1
    return {"added": added}


def forget_simulated(assignment: dict) -> int:
    return pstore.forget_source(owner_key(assignment["id"]), "simulated")

