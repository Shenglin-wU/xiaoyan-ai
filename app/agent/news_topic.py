"""News topic normalization (理解詞義,不靠死表).

The user's word is searched LITERALLY today: 「房地」→ query「房地 新聞」→ 房地合一稅 之類,
and misses real 房地產 news. We want SEMANTIC understanding, generic to any term/domain
(房地→房地產, 高科技→科技, 幣圈→加密貨幣, AI→人工智慧, 賴清德→賴清德…) — NOT a synonym table.

Approach: one cheap LLM call normalizes the term to the single best news-search keyword.
Cached per process (a repeated 「房地」 costs nothing the 2nd time). No AI key → return the
term as-is (graceful: behaves exactly like today, never worse). Injectable llm_call for tests.
"""

from __future__ import annotations

import re
from typing import Callable, Optional

_CACHE: dict[str, str] = {}
_MAX_LEN = 8          # a normalized topic keyword is short (2–8 漢字); longer → not a keyword
_BAD = re.compile(r"[\s，。、:：;；!！?？\"'「」『』()（）\[\]【】<>]")


def _sane(out: str) -> str:
    """Keep the FIRST clean keyword token; drop quotes/punctuation/explanations. '' if junk."""
    t = (out or "").strip()
    if not t:
        return ""
    parts = [p for p in _BAD.split(t) if p.strip()]   # first non-empty token (skip leading 「 等)
    t = parts[0].strip() if parts else ""
    return t if 1 <= len(t) <= _MAX_LEN else ""


def _default_llm_call(term: str) -> Optional[str]:
    """Ask the configured fast model for the best news-search keyword. None on no key/error."""
    try:
        from app.agent import model_router
        from app.agent.providers.select import build_provider_for
        from app.providers import provider_config

        name = provider_config.active_provider()   # 單一來源(鎖 gemini)
        prov, _err = build_provider_for(name)
        if prov is None:
            return None
        # 瑣事(正規化一個詞)用 FAST 腦:Flash ~0.8s,別走 provider 預設的 Pro(~14s)。
        prov.model = model_router.light_model(name)
        system = ("你是新聞搜尋助手。使用者的主題詞可能來自語音辨識,會有聽錯或多出來的雜字、"
                  "語助詞。請抽出『一個』最適合拿去搜尋新聞的標準中文關鍵詞,去掉不屬於主題的雜字。")
        user = (f"主題詞：{term}\n"
                "只回一個標準關鍵詞(2到6個中文字)。範例:房地→房地產、高科技→科技、幣圈→加密貨幣、"
                "AI→人工智慧、財經使者→財經、財金使者→財經、股票阿→股票、房地產喔→房地產。"
                "專有名詞(人名/公司/事件)原樣保留。只回那個關鍵詞,不要解釋、不要標點、不要引號。")
        resp = prov.generate(prov.build_initial_messages(system, user, history=[]), tools=[])
        return _sane(resp.text or "")
    except Exception:  # noqa: BLE001 — normalization is best-effort; fall back to the literal term
        return None


def normalize(term: str, *, llm_call: Optional[Callable[[str], Optional[str]]] = None) -> str:
    """Normalize a news topic to the single best search keyword. Cached; literal fallback
    when there is no model/key (so it never breaks, only improves)."""
    t = (term or "").strip()
    if not t:
        return t
    if t in _CACHE:
        return _CACHE[t]
    call = llm_call or _default_llm_call
    out = _sane(call(t) or "") if call else ""
    if not out:
        return t                 # graceful: the user's word, and NOT remembered - a missing key
                                 # or a busy minute is not this topic's answer
    if len(_CACHE) > 512:
        _CACHE.clear()
    _CACHE[t] = out
    return out
