"""How good a candidate topic is, 0-100, with a reason for every point (Phase 3, M3).

Fixed weights (M7 moves only the 5 「過去成效」 points, from the account's own results):

  relevance   25  the account's pillars and keywords the material really contains
  evidence    20  sources, publishers, official or not, an excerpt or only a headline
  freshness   15  how recent the news is / how soon the day is / how long the pillar waited
  originality 15  how unlike the account's recent posts and the week's other topics
  audience    10  the readers' own words in the material (rules cannot judge fit beyond that)
  media       10  an approved picture or video that fits, when the platform needs one
  performance  5  past results of this kind of topic for this account (M7); the middle value
                  until there are enough posts with numbers

All rules; no AI. A candidate that is not READY is not scored for the calendar.
"""

from __future__ import annotations

from typing import Any, Optional

from app.research.desk import topics

WEIGHTS = {"relevance": 25, "evidence": 20, "freshness": 15, "originality": 15, "audience": 10,
           "media": 10, "performance": 5}
NAMES = {"relevance": "相關性", "evidence": "證據強度", "freshness": "時效", "originality": "原創性",
         "audience": "讀者適合度", "media": "素材", "performance": "過去成效"}


def _part(key: str, points: float, why: str) -> dict[str, Any]:
    points = max(0.0, min(float(WEIGHTS[key]), points))
    return {"key": key, "name": NAMES[key], "weight": WEIGHTS[key], "points": round(points, 1), "why": why}


def relevance(c: dict) -> dict:
    ai = c.get("ai") or {}
    if "relevance" in ai:          # M8-A: the editor's reading (simulated or a real model), with its reason
        return _part("relevance", 25 * int(ai["relevance"]) / 10,
                     f"{ai.get('label') or 'AI'}判斷相關程度 {ai['relevance']}/10：{str(ai.get('why') or '')[:60]}")
    if c["kind"] == "evergreen":
        return _part("relevance", 20, "就是你設定的主軸")
    if c["kind"] == "occasion":
        return _part("relevance", 12, "節日配主軸是規則組合，不確定有多相關")
    fit = int(c.get("fit") or 0)
    return _part("relevance", 25 * min(fit, 6) / 6, f"對到主軸關鍵字的程度 {fit}（{c.get('explain', {}).get('goal', '')[:40]}）")


def evidence(c: dict) -> dict:
    if c["kind"] != "news":
        return _part("evidence", 10, "不寫時事事實，不需要外部證據（給中間值）")
    strength = (c.get("evidence") or {}).get("strength")
    return _part("evidence", {"強": 20, "中": 12, "弱": 5}.get(strength, 0), f"證據強度：{strength}")


def freshness(c: dict) -> dict:
    if c["kind"] == "news":
        age = (c.get("evidence") or {}).get("newest_age_days")
        if age is None:
            return _part("freshness", 0, "沒有日期")
        pts = 15 if age <= 1 else 12 if age <= 3 else 8 if age <= 7 else 4 if age <= 14 else 0
        return _part("freshness", pts, f"最新一則 {age} 天前")
    if c["kind"] == "occasion":
        d = int(c.get("days_until") or 0)
        pts = 15 if 3 <= d <= 10 else 10 if d >= 1 else 8
        return _part("freshness", pts, f"{c.get('occasion')}在 {d} 天後")
    gap = c.get("gap_days")
    if gap is None:
        return _part("freshness", 12, "這個主軸還沒寫過")
    pts = 12 if gap >= 14 else 9 if gap >= 7 else 5 if gap >= 3 else 2
    return _part("freshness", pts, f"這個主軸 {gap} 天沒寫")


def originality(c: dict, recent_subjects: list[str], week_titles: list[str]) -> dict:
    worst, like = 0.0, ""
    for s in list(recent_subjects) + list(week_titles):
        sim = topics.similarity(c["title"], s)
        if sim > worst:
            worst, like = sim, s
    why = "和最近發的、這週排的都不像" if worst < 0.2 else f"和「{like[:16]}」有點像（相似度 {worst:.2f}）"
    return _part("originality", 15 * (1 - worst), why)


def audience(c: dict) -> dict:
    said = str((c.get("explain") or {}).get("audience") or "")
    if said.startswith("資料裡直接提到"):
        return _part("audience", 10, said)
    return _part("audience", 5, "資料沒有直接提到讀者；規則無法判斷適不適合（給中間值）")


def media(c: dict, *, needs_media: bool, media_names: list[str]) -> dict:
    if not media_names:
        if needs_media:
            return _part("media", 0, "這個平台一定要圖或影片，素材資料夾沒有可用的")
        return _part("media", 6, "純文字也可以發")
    best = max((topics.similarity(c["title"], n) for n in media_names), default=0.0)
    if best >= 0.15:
        return _part("media", 10, "素材資料夾有檔名相關的圖或影片")
    return _part("media", 4 if needs_media else 6, "素材資料夾沒有特別相關的檔案（會用最少用過的）")


def performance(c: dict, results: Optional[dict] = None) -> dict:
    """Past results of this kind of topic (M7): at most 5 of 100 points, the middle value
    without enough posts. The job that owns the results says how they score
    (`results["points_for"]`, e.g. app/social/performance.points_for). Never makes an
    expired topic usable - freshness and the mix rules decide that before any score."""
    judge = (results or {}).get("points_for")
    if not callable(judge):
        return _part("performance", WEIGHTS["performance"] / 2, "還沒有成效資料，給中間值")
    pts, why = judge(c, results)
    return _part("performance", pts, why)


def score(c: dict, *, recent_subjects: list[str], week_titles: list[str] = (), needs_media: bool = False,
          media_names: list[str] = (), results: Optional[dict] = None) -> dict[str, Any]:
    parts = [relevance(c), evidence(c), freshness(c), originality(c, recent_subjects, list(week_titles)),
             audience(c), media(c, needs_media=needs_media, media_names=list(media_names)), performance(c, results)]
    return {"total": round(sum(p["points"] for p in parts), 1), "parts": parts}
