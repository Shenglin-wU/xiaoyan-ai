"""Router feature module: news listing + list-reference reading.

Extracted from `router.py` (god-file split, behavior-preserving). `router.py` re-exports
these names, so existing callers and tests using `router._resolve_news_list` etc. keep
working unchanged. This module imports only `progress` / `understanding` / `router_state`
(never `router.py`) — one-directional, no import cycle.

Deterministic 『列新聞』 → structured list (each headline a clickable per-article link) and
『第N個 / 某則 提取重點』 → read THAT article. Generic (news / web_search results); honest on
empty range (offer to widen, never pad old as today's) and on fetch failure (offer the link).
"""

from __future__ import annotations

import re

from app.agent import progress, router_state, understanding

_NEWS_TOPIC_STRIP = ("的新聞", "新聞", "頭條", "快訊", "報導", "時事", "今天", "今日",
                     "最新", "近期", "最近", "現在", "目前", "即時", "這幾天",
                     "這週", "本週", "這星期", "這禮拜", "這一週", "這個月", "本月",
                     "這一個月", "有哪些", "有什麼", "列出", "列一些", "列幾則", "幫我",
                     "我想看", "我想", "給我", "查一下", "查詢", "查", "一些", "幾則",
                     # Which stories, not what about: 「最近台灣有什麼重大新聞」 searched
                     # 「重大新聞」 and lost 台灣. The ranker reads them from the message.
                     "重大", "重要", "大事", "要聞", "熱門",
                     "幾條", "的", "請", "看看", "看", "報給我", "整理", "告訴我",
                     # 只放「不會出現在主題裡」的多字命令片語。刻意不放單字「找」「搜」「搜尋」：
                     # strip 是全字串 replace,單字會誤砍合法主題(搜救→救、搜尋引擎→引擎)。
                     "幫我找", "找一下", "找找看", "找找", "搜尋一下", "幫我搜尋", "幫我搜",
                     # 「幫我打開今天最新的新聞」 (owner's other computer, 2026-10-25) listed
                     # 「今天「打開」新聞」: the verb that asks to SEE the news is not a topic.
                     "打開", "開啟", "開一下", "念給我聽", "唸給我聽", "說給我聽", "講一下",
                     "說一下", "報一下",
                     # 「挑三則唸給我聽」 left 「挑」 as the topic; 「房地產 有嗎」 kept 「有嗎」
                     # (replay, 2026-11-07).
                     "挑出", "挑選", "挑", "選出", "精選", "有嗎", "嗎", "重點", "摘要")


# 數量要求(找N則/N篇/N條…)是個「參數」,不是搜尋關鍵字 — 抽出來、並從查詢字串移除。
# 前綴連同開頭客套詞「幫我/我」一起吃掉,否則「財經新聞我要10折」strip 後會殘留「我」污染主題。
_NEWS_COUNT_RE = re.compile(
    r"(?:幫我|我)?\s*(?:找|給我|列|要|想看|幫我看)?\s*(\d{1,3})\s*(?:則|篇|條|個|筆)")
# 「折」是語音把「則」聽錯的同音字,但更常是折扣(打10折/10折優惠)。所以只在『明確數量語境』
# (要/找/列/給我…前綴必填)才把 \d折 當成 \d則,避免把折扣誤判成新聞則數。
_NEWS_COUNT_ZHE_RE = re.compile(r"(?:幫我|我)?\s*(?:找|給我|列|要|想看|幫我看|報)\s*(\d{1,3})\s*折")
_NEWS_CN_COUNT_RE = re.compile(
    r"(十五|二十|三十|一|二|兩|三|四|五|六|七|八|九|十)\s*(?:則|篇|條|個|筆)")
_NEWS_COUNT_MAX = 30          # cap so 「找100則」 doesn't blow up the feed
_NEWS_COUNT_DEFAULT = 8


def _parse_news_count(message: str) -> int | None:
    """Extract a requested item count (找10則 / 5篇 / 二十條). None when unspecified.
    Capped at _NEWS_COUNT_MAX so an absurd 「找100則」 stays sane."""
    msg = message or ""
    m = _NEWS_COUNT_RE.search(msg) or _NEWS_COUNT_ZHE_RE.search(msg)  # 折 needs a count verb
    n = int(m.group(1)) if m else None
    if n is None:
        m2 = _NEWS_CN_COUNT_RE.search(msg)
        from app.agent import zh_numbers

        n = zh_numbers.to_int(m2.group(1)) if m2 else None
    if not n or n < 1:
        return None
    return min(n, _NEWS_COUNT_MAX)


def _strip_news_count(text: str) -> str:
    t = _NEWS_COUNT_RE.sub(" ", text or "")
    t = _NEWS_COUNT_ZHE_RE.sub(" ", t)
    return _NEWS_CN_COUNT_RE.sub(" ", t)


def _extract_news_topic(message: str) -> str:
    """Pull the news TOPIC out of a 『列新聞』 query (房市／國際／科技／台積電…). Generic;
    empty → general news. The count phrase (找N則) is removed so it never pollutes the
    search query."""
    t = _strip_news_count((message or "").strip())
    for w in sorted(_NEWS_TOPIC_STRIP, key=len, reverse=True):
        t = t.replace(w, " ")
    return re.sub(r"[，。、？！?!,.\s]+", " ", t).strip()


_ASKS_WHAT_MATTERS_RE = re.compile(r"重大|重要|頭條|大事|要聞")

# The news list answers 「what is the news」 and nothing else. 「幫我打開youtube 我要看最新
# 房地產新聞」 (watch it on YouTube) and 「我想發文 fb 關於最新的房地產新聞 幫我發文」 (write
# and post about it) were both answered with six headlines (owner, 2026-10-14).
_MORE_THAN_A_LIST_RE = re.compile(
    r"(?:打開|開啟|開一下|用|去|到|上)\s*(?:youtube|yt|臉書|fb|facebook|ig|instagram|threads|line|"
    r"抖音|tiktok|google|chrome|網站|網頁|瀏覽器)"
    r"|youtube|播放|播給我|發文|發布|發佈|貼文|po文|ＰＯ文|分享到|轉貼|寫一篇|寫成|做成|剪成"
    # 「幫我補最近AI的新聞」 right after 「幫我去FB發文」 meant 「put recent AI news in the
    # post」; it came back as a list searched for 「AI補助」 (owner's log, 2026-11-05).
    r"|(?:^|幫我|再|也|順便)\s*(?:補上|補充|補|加上|加入|加進|放進|放到|寫進|塞進)"
    r"|(?:加|放|補|塞|寫)(?:上去|進去|到裡面|到文章|到貼文)",
    re.IGNORECASE)


def asks_for_more_than_a_list(message: str) -> bool:
    """The sentence asks to open, play, post or make something with the news - or asks
    for a second thing besides (claim_gate). Checked inside every news route, because
    they are called twice: after the provider is chosen the claim gate was not applied,
    and 「列出今天的科技新聞，然後提醒我十點開會」 came back as news with the reminder
    dropped (searched as 「科技 然後提醒我十點開會」)."""
    if _MORE_THAN_A_LIST_RE.search(message or ""):
        return True
    # Whatever publish_intent reads as writing or posting is not a request for headlines:
    # 「幫我在脆發一篇今日新聞 科技業的」 (post on Threads, said with 發一篇) matched none of
    # the words above and came back as one headline (2026-11-03). Its own judgement knows
    # 脆 / IG / 發一篇; only research_only is the news list's.
    from app.agent import publish_intent

    if publish_intent.classify(message or "").get("level") not in (None, "", "research_only"):
        return True
    # A file, folder or address named is somewhere else: 「把文件資料夾的社區中秋晚會
    # 通知.docx 摘要成三個重點」 after a news list was answered with the news (2026-10-18).
    if _NAMES_ELSEWHERE_RE.search(message or ""):
        return True
    from app.agent import claim_gate

    return not claim_gate.may_claim(message or "")


def _resolve_news_list(conversation_id: str, message: str, u: dict | None) -> dict | None:
    """Deterministic news listing: a 『列新聞』 query (any topic) → a structured list from
    Google News RSS, where EACH headline is a clickable link to THAT article (per-article
    url, reliable) + source·date. Honest: no items → return None so the loop still tries.
    """
    from app.agent import deliverable_gate, freshness, news_rank, news_research
    from app.agent import news_topic, time_scope

    # The check lives HERE, not at the call site: there is more than one caller, and
    # gating one of them left 「查新聞…整理成 Word 檔」 still answered as a bare news
    # list with no file. A route that cannot produce a document declines a turn that
    # asked for one, wherever it is called from.
    if not deliverable_gate.allows_fast_route(message):
        return None
    if asks_for_more_than_a_list(message):
        return None
    # 「文章內容或主題？」 → 「房地產新聞」 answers 小言's question about a post; a news list
    # here dropped the post (owner, 2026-10-15). Late-bound: tests patch router.
    from app.agent import router as _router

    if _router._answers_xiaoyans_question(conversation_id, message):
        return None
    fresh = freshness.classify(message, u)
    if fresh.get("kind") != "news":          # only a real news-listing intent
        return None
    # 理解詞義(不靠死表): 把使用者的詞正規化成最佳搜尋主題詞(房地→房地產、高科技→科技…)。
    # 快取;無 AI 金鑰時降級為字面詞(不會壞)。
    topic = news_topic.normalize(_extract_news_topic(message))
    label = topic or "最新"
    want = _parse_news_count(message)            # 找N則 → 參數(已從 topic 移除);沒講→預設
    target = want or _NEWS_COUNT_DEFAULT
    fetch_limit = min(target * 2, 30)            # 多撈一些當緩衝,給標題層篩排後仍湊得到 target
    # 預設今天: news means TODAY's news. Only an explicit range (這週/這個月/最近/舊主題)
    # widens it. Empty in range → honest 「沒有」 + offer to widen (never pad old as today's).
    scope = time_scope.parse(message)
    if not scope["requested"]:
        scope = time_scope.default_today()
    res = news_research.recent_news(topic or "", limit=fetch_limit,
                                    max_age_days=scope["days"], strict=scope["strict"],
                                    today_only=(scope.get("kind") == "today"))
    items = [{"headline": (it.get("title") or "").strip(), "url": it.get("url") or "",
              "source": (it.get("source") or "").strip(),
              "date": it.get("published_at") or ""}
             for it in (res.get("items") or []) if it.get("url") and it.get("title")]
    if not items and fetch_failed(res):
        # The feed could not be read at all. That is not 「there is no news today」,
        # and offering to widen a search that never ran would repeat the same claim.
        return _news_fetch_failed_envelope(label, res)
    if not items:                            # honest: none in range → offer to widen, never pad
        router_state.PENDING_WIDEN[conversation_id] = {"topic": topic, "label": scope["label"]}
        return {"status": progress.DONE,
                "friendly_message": (f"{scope['label']}沒有找到「{label}」的新聞。"
                                     f"要不要我幫你找近期(這兩週內)的?"),
                "steps": [], "confirmation": None, "context_update": {},
                "metrics": {"llm_rounds": 0, "tool_calls": 1},
                "meta": {"reason": "news_none_in_range", "tool_loop": False,
                         "label": scope["label"], "topic": label}}
    # 標題層 LLM 篩選排序: 剔明顯離題、主軸相關排前(只看標題、不讀內文 → 快)。無金鑰→原序。
    # 「重大新聞」/ no topic at all: pick what matters most, one item per event.
    importance = (bool(_ASKS_WHAT_MATTERS_RE.search(message or ""))
                  or not news_research._without_generic_words(topic or ""))
    items = news_rank.rank_headlines(label, items, importance=importance)[:target]
    # If the initial request already asks for title + content/summary, do the same
    # deterministic digest used by the follow-up path. This saves a full user round
    # and avoids falling into the generic LLM/browser loop for a clear news task.
    if _wants_last_news_digest(message):
        candidates = _news_candidates(items)
        return _news_digest_envelope_from_candidates(
            candidates, conversation_id=conversation_id,
            intro=f"幫你找到 {len(items)} 則{scope['label']}「{label}」新聞，整理標題與內容摘要：",
        )
    # honest: asked for N but fewer exist → give the actual number, never 「找不到」.
    short = want is not None and len(items) < want
    return _news_envelope(label, items, scope["label"], requested=want if short else None)


def fetch_failed(res: dict) -> bool:
    """The feed was not read (network / parse), as opposed to read and empty."""
    reason = str((res or {}).get("reason") or "")
    return reason.startswith(("fetch_failed", "parse_failed")) or reason == "empty_query"


def _news_fetch_failed_envelope(label: str, res: dict) -> dict:
    return {"status": progress.FAILED,
            "friendly_message": (f"我現在抓不到新聞來源，所以查不到「{label}」的新聞；"
                                 "這不代表今天沒有新聞。可能是網路暫時不通，等一下再問我一次。"),
            "steps": [], "confirmation": None, "context_update": {},
            "metrics": {"llm_rounds": 0, "tool_calls": 1},
            "meta": {"reason": "news_fetch_failed", "tool_loop": False,
                     "topic": label, "error": str((res or {}).get("reason") or "")}}


def _news_envelope(topic_label: str, items: list[dict], scope_label: str = "",
                   requested: int | None = None) -> dict:
    """Build the news-list envelope + record each item as a candidate (for 「第N個」).
    When `requested` is set (user asked for more than exist), say so honestly."""
    tail = f"(你要 {requested} 則，目前就這 {len(items)} 則)" if requested else ""
    # No topic: 「今天「最新」新聞」 read like a label stuck on (2026-10-25).
    what = "重要新聞" if topic_label in ("最新", "") else f"「{topic_label}」新聞"
    intro = f"幫你找到 {len(items)} 則{scope_label}{what}{tail}，點標題就能直接看那篇："
    candidates = _news_candidates(items)
    return {
        "status": progress.DONE, "friendly_message": intro, "news": items,
        "steps": [], "confirmation": None,
        "context_update": {"last_candidates": candidates,
                           "last_summary": f"{topic_label}新聞清單"},
        "metrics": {"llm_rounds": 0, "tool_calls": 1},
        "meta": {"reason": "news_list", "tool_loop": False, "topic": topic_label,
                 "count": len(items)},
    }


def _news_candidates(items: list[dict]) -> list[dict]:
    return [{"index": i + 1, "name": it["headline"], "url": it["url"],
             "source": it["source"], "date": it["date"]}
            for i, it in enumerate(items)]


def _shape_news_items(raw_items: list) -> list[dict]:
    return [{"headline": (it.get("title") or "").strip(), "url": it.get("url") or "",
             "source": (it.get("source") or "").strip(), "date": it.get("published_at") or ""}
            for it in (raw_items or []) if it.get("url") and it.get("title")]


def _resolve_widen_news(conversation_id: str, message: str) -> dict | None:
    """Follow-up to 「{label}沒有找到…要不要找近期的?」: a yes widens the SAME topic to the
    last ~2 weeks; honest if even that is empty. Anything else clears the pending offer."""
    if asks_for_more_than_a_list(message):
        router_state.PENDING_WIDEN.pop(conversation_id, None)
        # 「幫我打開 youtube 我要看最新房地產新聞」 said 打開 and 新聞 after an earlier news
        # list, and this follow-up opened three of its web articles instead of YouTube
        # (owner, 2026-10-14). A sentence that names somewhere else is a new request.
        return None
    from app.agent import news_research, time_scope

    pend = router_state.PENDING_WIDEN.get(conversation_id)
    if not pend:
        return None
    # An explicit count (「幫我找財經新聞10則」) is a BRAND-NEW search, never a yes to widen the
    # old topic — drop the pending offer and let _resolve_news_list handle it fresh.
    if _parse_news_count(message) is not None:
        router_state.PENDING_WIDEN.pop(conversation_id, None)
        return None
    if not time_scope.is_widen_yes(message):
        router_state.PENDING_WIDEN.pop(conversation_id, None)  # not a yes → drop, treat as new msg
        return None
    router_state.PENDING_WIDEN.pop(conversation_id, None)
    topic = pend.get("topic") or ""
    label = topic or "近期"
    res = news_research.recent_news(topic or "", limit=8,
                                    max_age_days=time_scope.WIDEN_DAYS, strict=True)
    items = _shape_news_items(res.get("items"))
    if not items and fetch_failed(res):
        return _news_fetch_failed_envelope(label, res)
    if not items:
        return {"status": progress.DONE,
                "friendly_message": f"近期(這兩週內)也沒有找到「{label}」的新聞。",
                "steps": [], "confirmation": None, "context_update": {},
                "metrics": {"llm_rounds": 0, "tool_calls": 1},
                "meta": {"reason": "news_none_in_range", "tool_loop": False}}
    return _news_envelope(label, items, "近期")


_READ_DETAIL_CUES = ("提取重點", "重點", "詳細", "再詳細", "內容", "讀", "唸", "念",
                     "看內容", "說來聽", "說給我", "介紹", "講", "摘要", "總結", "說明",
                     "點進去", "打開", "看看", "是在說什麼", "在講什麼",
                     "標題和內容", "標題跟內容", "標題、以及內容", "只想知道")
_ALL_LIST_DETAIL_CUES = ("標題", "內容", "摘要", "全部", "每一則", "每篇", "每則", "整理出來",
                         "這些", "剛剛那些", "剛剛列出", "列出來的", "標題和內容",
                         "標題跟內容", "標題、以及內容", "標題以及內容")


def _wants_read_detail(message: str) -> bool:
    return any(w in (message or "") for w in _READ_DETAIL_CUES)


def _wants_last_news_digest(message: str) -> bool:
    t = message or ""
    return _wants_read_detail(t) and any(w in t for w in _ALL_LIST_DETAIL_CUES)


def _ordinal_target(conversation_id: str, message: str) -> dict | None:
    """Resolve 「第N個」 against the last listed candidates → that item ({name,url|path}).
    None when there is no list, it isn't an ordinal reference, or it's out of range."""
    cands = router_state.LAST_CANDIDATES.get(conversation_id) or []
    if not cands:
        return None
    ref = understanding.resolve_implicit_context(message, {"last_candidates": cands})
    if ref.get("reference_type") != "ordinal":          # concrete ordinal only (not 那個/這個)
        return None
    target = ref.get("resolved_target")
    if isinstance(target, dict) and (target.get("url") or target.get("path")):
        return target
    return None


def _looks_like_gn_shell(res: dict) -> bool:
    """A Google News redirect shell read as a page: title/text is just 「Google 新聞」 with
    no real body — not real content, so we must not summarise it as the article."""
    title = (res.get("title") or "").strip().lower()
    text = (res.get("text") or "").strip()
    if "google" in title and ("新聞" in title or "news" in title) and len(text) < 60:
        return True
    return len(text) < 25 and "google" in (title + text).lower()


_NAME_MATCH_STRIP = _READ_DETAIL_CUES + ("整理出來", "整理一下", "整理", "幫我", "幫忙",
                                         "幫", "的", "這則", "那則", "這篇", "那篇", "新聞",
                                         "報導", "這個", "那個", "出來", "一下", "我",
                                         "結束", "了", "給我", "關於")


def _name_match_target(conversation_id: str, message: str) -> dict | None:
    """『整理「川習會」重點』: match the named topic against the last listed candidates →
    that item, so we READ its real article instead of letting the model summarise from
    (stale) memory. Token-overlap match; needs a url-bearing candidate."""
    import re

    cands = router_state.LAST_CANDIDATES.get(conversation_id) or []
    if not cands:
        return None
    topic = message or ""
    for w in sorted(_NAME_MATCH_STRIP, key=len, reverse=True):
        topic = topic.replace(w, " ")
    tokens = [t for t in re.split(r"[，。、？！?!,.\s]+", topic) if len(t) >= 2]
    if not tokens:
        return None
    best, best_hits = None, 0
    for c in cands:
        if not c.get("url"):
            continue
        name = c.get("name", "")
        hits = sum(1 for t in tokens if t in name)
        if hits > best_hits:
            best, best_hits = c, hits
    return best if best_hits >= 1 else None


def _resolve_list_reference(conversation_id: str, message: str) -> dict | None:
    """『列清單 → 第N個 / 「某則」 提取重點/讀內容』: resolve the reference (ordinal OR a named
    topic matching a listed headline) and, when it has a url + a read/detail intent,
    web_fetch + summarise THAT page directly — never a search term, never (stale) memory.
    Generic (news / web_search results). Honest on fetch fail. Non-url items → loop hint."""
    if asks_for_more_than_a_list(message):
        # 「幫我打開 youtube 我要看最新房地產新聞」 said 打開 and 新聞 after an earlier news
        # list, and this follow-up opened three of its web articles instead of YouTube
        # (owner, 2026-10-14). A sentence that names somewhere else is a new request.
        return None
    if not _wants_read_detail(message):
        return None
    target = (_ordinal_target(conversation_id, message)
              or _name_match_target(conversation_id, message))
    if target is None or not target.get("url"):
        return None
    from app.agent import news_research
    from app.agent.skills import read_webpage
    from app.browser import web_read

    url, name = target["url"], (target.get("name") or "這一則")
    # A Google News RSS link is a redirect shell (reading it yields 「Google 新聞」). Resolve
    # it to the real publisher article (via headline search) BEFORE reading.
    read_url = url
    if news_research.is_google_news_url(url):
        real = news_research.resolve_article_url(name, target.get("source", ""))
        if real:
            read_url = real
    name = news_research.clean_headline(name, target.get("source", "")) or name
    keep = {"last_candidates": router_state.LAST_CANDIDATES.get(conversation_id) or []}  # chain 第三個…
    res = web_read.read(read_url)
    # Honest: a still-unresolved Google News shell ("Google 新聞") is NOT real content.
    if res.get("ok") and _looks_like_gn_shell(res):
        res = {"ok": False, "error": "google_news_shell"}
    if not res.get("ok"):
        err = res.get("error", "")
        if err == "google_news_shell":
            msg = ("我接住了你說的這一則，但它的連結是 Google 新聞的轉址、抓不到原文內容，"
                   f"沒辦法幫你整理重點。你可以點這個連結看原文：{read_url}")
        else:
            # Honest: couldn't read the real article — a 版面頁/即時列表頁, a login wall, or
            # the site blocks fetching. Never blank-fail or fake 重點; always offer the link.
            msg = (f"「{name}」我接住了，但抓不到它的原文內容"
                   "（可能是版面頁、需要登入，或站方擋抓取），沒辦法幫你整理重點。"
                   f"你可以點這個連結看原文：{read_url}")
        return {"status": progress.DONE, "friendly_message": msg,
                "sources": [{"title": name, "url": read_url, "kind": "read"}],
                "steps": [], "confirmation": None, "context_update": keep,
                "metrics": {"llm_rounds": 0, "tool_calls": 1},
                "meta": {"reason": "list_reference_unreadable", "tool_loop": False,
                         "error_type": err}}
    title = res.get("title") or name
    summary = read_webpage._summarize(title, res["text"])
    body = summary or (res["text"][:1200] +
                       "\n\n（先給你讀到的內容重點；要我幫你摘要可在設定頁加 AI 金鑰。）")
    return {"status": progress.DONE,
            "friendly_message": f"「{name}」的重點：\n\n{body}",
            "sources": [{"title": title, "url": res.get("final_url") or read_url,
                         "kind": "read"}],
            "steps": [], "confirmation": None, "context_update": keep,
            "metrics": {"llm_rounds": 1 if summary else 0, "tool_calls": 1},
            "meta": {"reason": "list_reference_read", "tool_loop": False,
                     "ordinal_name": name}}


_OPEN_LIST_REFERENCE_RE = re.compile(
    r"(?:(?:幫我|請|麻煩)?\s*(?:打開|開|開啟|開一下|點開|點選|點|選|前往|進入|進去|open)\s*"
    r"(?:剛剛|上一輪|上面|最新|第一|第二|第三|那個|這個|第\s*[0-9一二兩三四五六七八九十]+\s*)"
    r"(?:個|項|則|筆|篇|條|則新聞|篇新聞|篇報導|個連結|連結|結果)?"
    r"|(?:剛剛|上一輪|上面|最新|第一|第二|第三|那個|這個|第\s*[0-9一二兩三四五六七八九十]+\s*)"
    r"(?:個|項|則|筆|篇|條|則新聞|篇新聞|篇報導|個連結|連結|結果)?\s*"
    r"(?:打開|開|開啟|點開|前往|進入|進去|open))",
    re.I,
)


# 「我要他打開他給我的連結 他不会」: after a news list, 「幫我打開打房的新聞」 searched the
# disk, 「打開上面你給我兩則打房的新聞」 searched the news again, and 「你直接幫我打開」
# searched until it gave up. The route below only knew 「打開」 followed at once by
# 剛剛/上面/第N, and opened one item. A sentence that points back at the list as a
# whole - the news, the links, the ones you gave me, both, all - opens them.
_OPEN_WORD_RE = re.compile(r"打開|開啟|點開|幫我開|開一下|點進去|進去看")
# Pointing back at what was just listed. 新聞 / 連結 / 網址 / 文章 alone are not:
# 「幫我打開聯合新聞網」, 「打開這個網址 https://…」, 「打開我桌面的新聞稿.docx」 each opened
# three articles from an earlier list.
# (上面 / 剛剛 alone point at ONE item - 「打開上面那篇」 - and are the ordinal route's.)
_POINTS_BACK_RE = re.compile(
    r"你給我|你找的|你剛剛|你剛才|那些|這些|那幾|這幾|全部|都打開|都開|"
    r"兩則|兩篇|兩個|三則|三篇|三個|直接幫我打開|直接打開", re.I)
_LIST_NOUNS_RE = re.compile(r"新聞|報導|文章|連結|網址|那則|這則|那篇|這篇")
_NAMES_ELSEWHERE_RE = re.compile(
    r"https?://|www\.|\.(?:com|tw|net|org)\b|"
    r"\.(?:xlsx?|docx?|pptx?|pdf|csv|txt|md|jpe?g|png|gif|zip|mp[34]|mov|wav)\b|"
    r"資料夾|桌面|下載區|本機|電腦裡|記事本|gmail|line|word|excel", re.I)
_LIST_FILLER_RE = re.compile(r"幫我|請|麻煩|打開|開啟|點開|開一下|點進去|進去看|的|新聞|報導|文章|連結|網址|"
                             r"那則|這則|那篇|這篇|一下|看看|看|給我|[\s，。！？,.!?]")
MAX_OPEN_AT_ONCE = 3


def _points_at_the_list(message: str) -> bool:
    text = message or ""
    return bool(_OPEN_WORD_RE.search(text) and _POINTS_BACK_RE.search(text)
                and not _NAMES_ELSEWHERE_RE.search(text))


def _names_a_listed_item(message: str, cands: list) -> bool:
    """「幫我打開打房的新聞」 after a list about 打房: what is left once the open words
    and news nouns are taken out appears in a listed title."""
    text = message or ""
    if not (_OPEN_WORD_RE.search(text) and _LIST_NOUNS_RE.search(text)) or _NAMES_ELSEWHERE_RE.search(text):
        return False
    left = _LIST_FILLER_RE.sub("", text)
    if len(left) < 2:
        return False
    titles = [str(c.get("title") or c.get("name") or "") for c in cands if isinstance(c, dict)]
    return any(left in t or left[:2] in t for t in titles)


def _resolve_open_list_reference(conversation_id: str, message: str) -> dict | None:
    """Open a URL-bearing item from the previous candidate list directly.

    Reading/summarizing a candidate is handled by `_resolve_list_reference`. This
    path is only for low-risk navigation such as "打開第二個" or "點開剛剛那個" so
    the request does not pay a full LLM tool-loop round just to open a known URL.
    """
    if asks_for_more_than_a_list(message):
        # 「幫我打開 youtube 我要看最新房地產新聞」 said 打開 and 新聞 after an earlier news
        # list, and this follow-up opened three of its web articles instead of YouTube
        # (owner, 2026-10-14). A sentence that names somewhere else is a new request.
        return None
    if _NAMES_ELSEWHERE_RE.search(message or ""):
        return None          # 「打開這個網址 https://…」: 這個 is that address, not a listed item
    names_one = bool(_OPEN_LIST_REFERENCE_RE.search(message or ""))
    cands = router_state.LAST_CANDIDATES.get(conversation_id) or []
    if not cands:
        return None
    points_at_all = _points_at_the_list(message) or _names_a_listed_item(message, cands)
    if not (names_one or points_at_all):
        return None
    ref = understanding.resolve_implicit_context(message, {"last_candidates": cands})
    target = ref.get("resolved_target")
    if (ref.get("reference_type") != "ordinal"
            and points_at_all):
        with_url = [c for c in cands if isinstance(c, dict) and c.get("url")]
        if len(with_url) > 1:
            return _open_several(conversation_id, with_url[:MAX_OPEN_AT_ONCE], cands)
        target = with_url[0] if with_url else None
    elif ref.get("reference_type") not in {"ordinal", "demonstrative"}:
        return None
    if not isinstance(target, dict) or not target.get("url"):
        return None

    from app.tools import registry

    url = target.get("url") or ""
    name = target.get("name") or target.get("title") or url
    result = registry.dispatch("browser_navigate", {"url": url})
    keep = {"last_candidates": cands,
            "active_browser_url": (result.data or {}).get("url") or url}
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": f"我有找到「{name}」，但目前沒有成功開啟：{result.error_message or result.error_type}",
            "sources": [{"title": name, "url": url, "kind": "open"}],
            "steps": [{"tool": "browser_navigate", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": keep,
            "metrics": {"llm_rounds": 0, "tool_calls": 1},
            "meta": {"reason": "list_reference_open_failed", "tool_loop": False,
                     "url": url, "error_type": result.error_type},
        }
    opened_url = (result.data or {}).get("url") or url
    return {
        "status": progress.DONE,
        "friendly_message": f"好的，我已經幫您打開「{name}」。",
        "sources": [{"title": name, "url": opened_url, "kind": "open"}],
        "steps": [{"tool": "browser_navigate", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": keep,
        "metrics": {"llm_rounds": 0, "tool_calls": 1},
        "meta": {"reason": "list_reference_open", "tool_loop": False,
                 "url": opened_url, "ordinal_name": name},
    }


def _open_several(conversation_id: str, items: list[dict], cands: list[dict]) -> dict:
    """Open each listed item (at most MAX_OPEN_AT_ONCE) and say which ones opened."""
    from app.tools import registry

    opened, failed, steps = [], [], []
    for item in items:
        url = item.get("url") or ""
        name = item.get("name") or item.get("title") or url
        result = registry.dispatch("browser_navigate", {"url": url})
        steps.append({"tool": "browser_navigate", "success": bool(result.success),
                      "verified": bool(getattr(result, "verified", False)),
                      "error_type": result.error_type})
        (opened if result.success else failed).append({"title": name, "url": url, "kind": "open"})
    keep = {"last_candidates": cands}
    if not opened:
        return {"status": progress.FAILED,
                "friendly_message": "剛剛那幾則我試著打開了，但瀏覽器沒有成功開啟；看一下瀏覽器是不是還開著？",
                "steps": steps, "confirmation": None, "context_update": keep,
                "metrics": {"llm_rounds": 0, "tool_calls": len(items)},
                "meta": {"reason": "list_reference_open_failed", "tool_loop": False}}
    lines = [f"好的，幫你打開了 {len(opened)} 則："] + [f"· {o['title']}" for o in opened]
    if failed:
        lines.append(f"（另外 {len(failed)} 則沒打開成功。）")
    return {"status": progress.DONE, "friendly_message": "\n".join(lines),
            "sources": opened, "steps": steps, "confirmation": None,
            "context_update": keep, "metrics": {"llm_rounds": 0, "tool_calls": len(items)},
            "meta": {"reason": "list_reference_open", "tool_loop": False,
                     "opened": len(opened)}}


def _resolve_news_digest_from_last_list(conversation_id: str, message: str) -> dict | None:
    """Follow-up after a news list: 「我只要標題和內容/摘要」 should use the SAME listed
    candidates, not run a new search that may return fewer items. This fixes the UX bug
    where the UI showed 5 headlines but the next answer said 「只找到 2 則」.
    """
    if asks_for_more_than_a_list(message):
        # 「幫我打開 youtube 我要看最新房地產新聞」 said 打開 and 新聞 after an earlier news
        # list, and this follow-up opened three of its web articles instead of YouTube
        # (owner, 2026-10-14). A sentence that names somewhere else is a new request.
        return None
    if not _wants_last_news_digest(message):
        return None
    candidates = router_state.LAST_CANDIDATES.get(conversation_id) or []
    news = [c for c in candidates if isinstance(c, dict) and c.get("url") and c.get("name")]
    if len(news) < 2:
        return None
    return _news_digest_envelope_from_candidates(
        news, conversation_id=conversation_id,
        intro=f"我沿用上一輪列出的 {len(news)} 則新聞，整理標題與內容摘要：",
        keep_candidates=candidates,
    )


def _news_digest_envelope_from_candidates(candidates: list[dict], *, conversation_id: str,
                                          intro: str,
                                          keep_candidates: list[dict] | None = None) -> dict:
    from app.agent import news_research
    from app.agent.skills import read_webpage
    from app.browser import web_read

    news = [c for c in candidates if isinstance(c, dict) and c.get("url") and c.get("name")]
    lines = [intro]
    sources = []
    llm_rounds = 0
    for item in news[:10]:
        idx = int(item.get("index") or (len(sources) + 1))
        name = news_research.clean_headline(item.get("name", ""), item.get("source", ""))
        read_url = item.get("url") or ""
        if news_research.is_google_news_url(read_url):
            resolved = news_research.resolve_article_url(name, item.get("source", ""))
            if resolved:
                read_url = resolved
        res = web_read.read(read_url)
        body = ""
        if res.get("ok") and not _looks_like_gn_shell(res):
            summary = read_webpage._summarize(res.get("title") or name, res.get("text") or "")
            if summary:
                body = summary.strip()
                llm_rounds += 1
            else:
                body = (res.get("text") or "").strip()[:500]
        if not body:
            body = "目前抓不到這篇原文內容，可能是轉址、需要登入或站方擋讀；我保留標題與連結，避免亂編。"
        lines.append(f"\n{idx}. {name}\n內容摘要：{body}")
        sources.append({"title": name, "url": read_url, "kind": "read",
                        "source": item.get("source", ""), "date": item.get("date", "")})
    keep = {"last_candidates": keep_candidates or candidates,
            "last_summary": f"上一輪 {len(news)} 則新聞的標題與內容摘要"}
    return {"status": progress.DONE,
            "friendly_message": "\n".join(lines),
            "sources": sources,
            "steps": [], "confirmation": None, "context_update": keep,
            "metrics": {"llm_rounds": llm_rounds, "tool_calls": len(sources)},
            "meta": {"reason": "news_digest_from_last_list", "tool_loop": False,
                     "count": len(news)}}


def _list_reference_note(conversation_id: str, message: str) -> str:
    """When 「第N個」 resolves but isn't a url-read we can do deterministically (e.g. a file,
    or a non-read action), tell the loop WHICH item it is so the model acts on it instead
    of mis-searching the ordinal phrase."""
    target = _ordinal_target(conversation_id, message)
    if target is None:
        return ""
    loc = target.get("url") or target.get("path") or ""
    return (f"\n【指代】使用者說的「第 {target.get('index', '')} 個／那個」指的是上一輪清單中的："
            f"{target.get('name', '')}{f'（{loc}）' if loc else ''}。"
            f"請直接針對這一項處理，不要把序數當成搜尋關鍵字。")
