"""Headline-level re-rank/filter for a news list (分層聰明: 快又準,不讀內文).

After the topic is normalized + searched, a fast model looks ONLY at the TITLES and:
  - drops the CLEARLY off-topic (pure tax/legal, a single-case dispute, an ad piece,
    unrelated) — conservatively (寧可漏判不錯殺: when unsure, keep);
  - orders the rest by relevance to the topic's main thread.
No article bodies are read, so listing stays fast (~1–2s for this pass). Reading a body to
write a digest is the DEEP path (整理第N則), done per chosen article — not here.

Generic across domains, no synonym/keyword table. No AI key → return the list unchanged
(newest-first), so it never breaks — only improves.
"""

from __future__ import annotations

import re
from functools import partial
from typing import Callable, Optional


# The list is already found when this is asked; ranking only improves it. Measured on a
# new install with a free key (2026-11-15): this one call took 9-23 s while fetching the
# news took 0.25 s, so 「最近有什麼重要新聞」 waited 23 s for an ordering. No answer in time
# = the list as fetched (one event shown once).
RANK_WAIT_S = 4.0


def _default_llm_call(topic: str, titles: list[str], *,
                      importance: bool = False) -> Optional[list[int]]:
    """Ask the fast model to keep+rank the relevant titles. Returns 0-based indices (best
    first) or None on no key / error / no answer within RANK_WAIT_S."""
    import time as _time

    from app.agent.providers import base as _base

    names = ("cancel_event", "timeout_s", "deadline_at", "forbid_tool_calls")
    bound = {n: getattr(_base._REQUEST, n) for n in names if hasattr(_base._REQUEST, n)}
    try:
        _base.bind_request(cancel_event=bound.get("cancel_event"), timeout_s=RANK_WAIT_S,
                           deadline_at=_time.monotonic() + RANK_WAIT_S)
        return _ranked(topic, titles, importance=importance)
    finally:
        _base.clear_request()
        for n, v in bound.items():               # whatever the turn had bound stays bound
            setattr(_base._REQUEST, n, v)


def _ranked(topic: str, titles: list[str], *, importance: bool = False) -> Optional[list[int]]:
    try:
        from app.agent import model_router
        from app.agent.providers.select import build_provider_for
        from app.providers import provider_config

        name = provider_config.active_provider()   # 單一來源(鎖 gemini),不讀可能過期的 DB 值
        prov, _err = build_provider_for(name)
        if prov is None:
            return None
        # 瑣事(只看標題排序)用輕量模型(light_model, ~1s),別走會先想的大腦模型。
        prov.model = model_router.light_model(name)
        numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(titles))
        system = "你是新聞編輯,幫使用者把新聞清單依主題相關性排序、剔除明顯離題的。"
        user = (
            f"主題：{topic}\n候選標題(已編號)：\n{numbered}\n\n"
            f"把和「{topic}」這個主題【明顯離題】的(例如純稅務法規、單一個案糾紛、廣告稿、"
            "與主題無關)剔除;其餘【依與主題相關性由高到低】排序。"
            "保守:只剔明顯離題,不確定就保留。"
            "只回要保留的編號,由高到低、用半形逗號分隔(例如 3,1,5),不要解釋、不要其他字。")
        if importance:
            # 「最近台灣有什麼重大新聞」: every headline is 「about Taiwan」, so relevance
            # ranks nothing. The judge read the list as 「標題堆疊」 - five on one rally.
            system = "你是新聞主編,替一般民眾挑今天最值得知道的新聞。"
            user = (f"範圍：{topic}\n候選標題(已編號)：\n{numbered}\n\n"
                    "挑出對一般民眾最重要、影響最大的新聞:同一件事只留一則(不同媒體報同一事件算同一件),"
                    "盡量涵蓋不同領域(政治、社會、天氣與災害、經濟民生、國際);"
                    "八卦、口水、網友反應、評論專欄排後面或不選。"
                    "只回要保留的編號,由重要到次要、用半形逗號分隔(例如 3,1,5),不要解釋、不要其他字。")
        resp = prov.generate(prov.build_initial_messages(system, user, history=[]), tools=[])
        nums = [int(n) - 1 for n in re.findall(r"\d+", resp.text or "")]   # 1-based → 0-based
        order = [i for i in nums if 0 <= i < len(titles)]
        return order or None
    except Exception:  # noqa: BLE001 — ranking is best-effort; fall back to newest-first
        return None


_SOURCE_TAIL_RE = re.compile(r"\s+[-|｜]\s*[^-|｜]{1,24}$")
_HAN_RE = re.compile(r"[\u4e00-\u9fff]")


def _bigrams(headline: str) -> set[str]:
    han = "".join(_HAN_RE.findall(_SOURCE_TAIL_RE.sub("", headline or "")))
    return {han[i:i + 2] for i in range(len(han) - 1)}


def same_story(a: str, b: str) -> bool:
    """Two outlets' headlines for one event share much of their wording.

    Deliberately strict - a shared name alone (one mayor in four different stories) is not
    the same story. The model does the real grouping; this only stops a list showing one
    event twice when there is no model to ask.
    """
    x, y = _bigrams(a), _bigrams(b)
    if not x or not y:
        return False
    return len(x & y) / min(len(x), len(y)) >= 0.45


def _distinct(items: list[dict]) -> list[dict]:
    out: list[dict] = []
    for it in items:
        if not any(same_story(it.get("headline") or "", o.get("headline") or "") for o in out):
            out.append(it)
    return out


def rank_headlines(topic: str, items: list[dict], *,
                   llm_call: Optional[Callable[[str, list], Optional[list]]] = None,
                   importance: bool = False) -> list[dict]:
    """Re-rank + conservatively filter news items by their headline's relevance to `topic`.
    Graceful: no model/result → items unchanged. 保守不錯殺: if the model would drop MORE
    than half, distrust the cull — keep the dropped ones, just ranked last (reorder, never
    lose them). Small, confident drops are honoured."""
    if not items or not (topic or "").strip():
        return items
    call = llm_call or (partial(_default_llm_call, importance=True) if importance
                        else _default_llm_call)
    order = call(topic, [(it.get("headline") or "") for it in items]) if call else None

    kept_idx: list[int] = []
    if order:
        seen: set[int] = set()
        for i in order:
            if isinstance(i, int) and 0 <= i < len(items) and i not in seen:
                seen.add(i)
                kept_idx.append(i)
    if not kept_idx:
        # no/garbage result → unchanged (one event shown once when importance was asked)
        return _distinct(items) if importance else items

    out = [items[i] for i in kept_idx]
    dropped = [items[i] for i in range(len(items)) if i not in set(kept_idx)]
    if importance:
        # Dropping repeats of one event is the point here, not an over-eager cull.
        out = _distinct(out)
        if len(out) >= 5:
            # The editor chose these; padding with what it passed over put an app
            # giveaway and a clinic advert under 「重大新聞」.
            return out
        return out + [d for d in _distinct(dropped)
                      if not any(same_story(d.get("headline") or "", o.get("headline") or "")
                                 for o in out)]
    if len(out) < (len(items) + 1) // 2:              # dropped >半 → 太激進,不錯殺:留在後面
        return out + dropped
    return out
