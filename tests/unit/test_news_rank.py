"""Headline-level re-rank/filter (分層聰明): drop clearly off-topic, main-thread first;
conservative (寧可漏判不錯殺); graceful literal fallback without an AI key.
"""

from __future__ import annotations

from app.agent import news_rank


def _items(*headlines):
    return [{"headline": h, "url": f"https://n/{i}", "source": "A", "date": "2026-06-26"}
            for i, h in enumerate(headlines)]


def test_reorders_main_thread_first_and_drops_offtopic():
    items = _items("房地合一稅申報教學",          # 0 off-topic (pure tax)
                   "全台房市買氣回升 交易量年增二成",  # 1 main thread
                   "某社區停車位糾紛個案",          # 2 off-topic (single case)
                   "央行政策對房市影響分析")        # 3 main thread
    # model keeps main-thread items, best first; drops the two off-topic
    out = news_rank.rank_headlines("房地產", items, llm_call=lambda t, titles: [1, 3])
    assert [i["headline"] for i in out] == ["全台房市買氣回升 交易量年增二成", "央行政策對房市影響分析"]


def test_graceful_without_llm_keeps_order():
    items = _items("甲", "乙", "丙")
    assert news_rank.rank_headlines("科技", items, llm_call=lambda t, titles: None) == items


def test_conservative_over_drop_keeps_items_ranked_last():
    # model drops 5 of 6 (>half) → distrust the cull: keep them, just ranked after the 1 kept.
    items = _items("甲", "乙", "丙", "丁", "戊", "己")
    out = news_rank.rank_headlines("財經", items, llm_call=lambda t, titles: [2])
    assert len(out) == 6 and out[0]["headline"] == "丙"          # nothing lost (不錯殺)
    assert {i["headline"] for i in out} == {"甲", "乙", "丙", "丁", "戊", "己"}


def test_small_confident_drop_is_honoured():
    # dropping ≤ half is trusted (drop 2 of 6 → 4 remain)
    items = _items("甲", "乙", "丙", "丁", "戊", "己")
    out = news_rank.rank_headlines("財經", items, llm_call=lambda t, titles: [0, 1, 2, 3])
    assert [i["headline"] for i in out] == ["甲", "乙", "丙", "丁"]


def test_empty_or_no_topic_unchanged():
    assert news_rank.rank_headlines("", _items("甲")) == _items("甲")
    assert news_rank.rank_headlines("科技", []) == []


def test_ignores_out_of_range_indices():
    items = _items("甲", "乙", "丙", "丁")
    # only valid in-range indices count; 9/99 ignored. kept=2 of 4 = half → trusted.
    out = news_rank.rank_headlines("科技", items, llm_call=lambda t, titles: [9, 1, 99, 3])
    assert [i["headline"] for i in out] == ["乙", "丁"]


def test_what_matters_shows_each_event_once():
    """「最近台灣有什麼重大新聞」 came back as headline stacks: one event, several outlets."""
    from app.agent import news_rank

    items = [{"headline": h} for h in (
        "同志酒吧警爆言語歧視惹議 蔣萬安下令檢討：我非常抱歉 - udn",
        "同志酒吧警察言語歧視惹議 蔣萬安道歉下令檢討 - Yahoo新聞",
        "醫界連署譴責蔣萬安汙名化毒品防治 - udn",
        "入秋最強東北季風發威「今天雨最大」！國慶連假降雨熱區曝光 - Yahoo新聞",
    )]
    # A shared name is not a shared story; the same wording from two outlets is.
    assert news_rank.same_story(items[0]["headline"], items[1]["headline"])
    assert not news_rank.same_story(items[0]["headline"], items[2]["headline"])

    seen = {}

    def fake(topic, titles):
        seen["titles"] = titles
        return [3, 0, 1, 2]

    out = news_rank.rank_headlines("台灣", items, llm_call=fake, importance=True)
    assert [o["headline"][:4] for o in out] == ["入秋最強", "同志酒吧", "醫界連署"]
    # No model: still one item per event, original order.
    bare = news_rank.rank_headlines("台灣", items, llm_call=lambda t, ti: None, importance=True)
    assert len(bare) == 3
    # Relevance mode is unchanged: nothing is merged.
    assert len(news_rank.rank_headlines("台灣", items, llm_call=lambda t, ti: None)) == 4
