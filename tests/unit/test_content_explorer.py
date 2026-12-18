"""Generic page-content exploration (any site, no per-site logic):
  b) not enough on screen -> proactively scroll + re-read, don't give up early,
  c) list items are summaries -> expand to read the full text,
  d) explored to the bottom with nothing -> honest (enough=False), no fabrication."""

from __future__ import annotations

from app.browser import content_explorer as ce


# ── b) scroll-to-explore ─────────────────────────────────────────────────────
def test_b_scrolls_and_rereads_until_enough():
    # each viewport has only 2 items; need 5 -> must scroll, not give up after screen 1.
    views = [
        [{"text": "item 1"}, {"text": "item 2"}],
        [{"text": "item 3"}, {"text": "item 4"}],
        [{"text": "item 5"}, {"text": "item 6"}],
    ]
    state = {"i": 0}
    scrolls = {"n": 0}

    def read():
        return views[min(state["i"], len(views) - 1)]

    def scroll():
        state["i"] += 1
        scrolls["n"] += 1
        return state["i"] < len(views)

    res = ce.gather(read=read, scroll=scroll, target_count=5, max_scrolls=8)
    assert res["enough"] is True
    assert res["count"] >= 5
    assert scrolls["n"] >= 2          # actually scrolled to gather more, not a single screen


def test_b_dedups_overlapping_views():
    # overlapping content across scrolls must not be double-counted.
    def read():
        return [{"text": "同一篇貼文 A"}, {"text": "同一篇貼文 B"}]

    res = ce.gather(read=read, scroll=lambda: True, target_count=5, max_scrolls=3)
    assert res["count"] == 2 and res["enough"] is False  # only 2 distinct -> not enough


# ── c) expand-item-to-read-detail ────────────────────────────────────────────
def test_c_expands_truncated_items():
    expanded = []

    def read():
        return [{"text": "今天看房…", "truncated": True, "item_ref": "p1"},
                {"text": "完整短文，不需展開", "truncated": False}]

    def expand_item(ref):
        expanded.append(ref)
        return "今天看房，採光超好，屋主很佛心，推薦給大家！"  # full text

    res = ce.gather(read=read, scroll=lambda: False, expand_item=expand_item,
                    target_count=5, max_scrolls=2)
    assert "p1" in expanded                                   # the item was opened/expanded
    assert any("採光超好" in t for t in res["items"])           # full text was read, not the summary
    assert all("今天看房…" != t for t in res["items"])          # the truncated summary was replaced


# ── d) explored to the bottom, still nothing -> honest ───────────────────────
def test_d_reaches_bottom_honest_no_content():
    res = ce.gather(read=lambda: [], scroll=lambda: False, target_count=5, max_scrolls=8)
    assert res["enough"] is False
    assert res["reached_bottom"] is True
    assert res["items"] == []


def test_d_bounded_scrolls_never_infinite():
    n = {"i": 0}

    def read():  # unique item each round -> keeps gaining, only the bound stops it
        n["i"] += 1
        return [{"text": f"u{n['i']}"}]

    res = ce.gather(read=read, scroll=lambda: True, target_count=999, max_scrolls=5)
    assert res["scrolls"] <= 5 and res["enough"] is False  # stops at the bound, not forever


def test_cancel_stops_before_another_read_or_scroll():
    calls = {"read": 0, "scroll": 0, "cancel": False}

    def read():
        calls["read"] += 1
        calls["cancel"] = True
        return [{"text": "first"}]

    def scroll():
        calls["scroll"] += 1
        return True

    res = ce.gather(
        read=read,
        scroll=scroll,
        target_count=5,
        is_cancelled=lambda: calls["cancel"],
    )
    assert res["cancelled"] is True
    assert calls["read"] == 1
    assert calls["scroll"] == 0


# ── dynamic depth: max scales with the requested N ───────────────────────────
def test_budget_scales_with_n():
    # the budget follows N (not a fixed 8), with an absolute ceiling
    assert ce.scroll_budget(3) == 8           # small N -> floor 8
    assert ce.scroll_budget(30) == 60         # 30 -> 60 (>> 8): not cut at 8
    assert ce.scroll_budget(50) == 100
    assert ce.scroll_budget(99999) == ce.HARD_CAP   # ceiling guards infinite loops
    assert ce.scroll_budget(30, override=5) == 5     # explicit override respected


def test_large_n_collects_near_target_not_cut_at_8():
    # N=30, each scroll loads only 2 -> needs ~15 scrolls; must NOT stop at 8.
    n = {"i": 0}

    def read():
        base = n["i"] * 2
        return [{"text": f"post{base}"}, {"text": f"post{base+1}"}]

    def scroll():
        n["i"] += 1
        return True  # endless content available

    res = ce.gather(read=read, scroll=scroll, target_count=30)
    assert res["enough"] is True and res["count"] >= 30
    assert res["scrolls"] > 8          # actually scrolled deep, was not capped at 8


def test_large_n_honest_M_when_truly_bottom():
    # only 9 posts exist then the page bottom -> honest M=9 (not cut by the old 8).
    pages = [[{"text": f"p{i}"}, {"text": f"p{i+1}"}, {"text": f"p{i+2}"}] for i in (0, 3, 6)]
    st = {"i": 0}
    res = ce.gather(read=lambda: pages[min(st["i"], len(pages) - 1)],
                    scroll=lambda: (st.__setitem__("i", st["i"] + 1) or st["i"] < len(pages)),
                    target_count=30)
    assert res["enough"] is False and res["count"] == 9     # honest M
    assert res["reached_bottom"] is True


def test_small_n_does_not_over_scroll():
    # N=3 with plenty on screen 1 -> exit immediately, no needless scrolling.
    scrolls = {"n": 0}
    res = ce.gather(read=lambda: [{"text": "a"}, {"text": "b"}, {"text": "c"}, {"text": "d"}],
                    scroll=lambda: scrolls.__setitem__("n", scrolls["n"] + 1) or True,
                    target_count=3)
    assert res["enough"] is True and scrolls["n"] == 0      # no scroll needed for small N


# ── stagnation detection: no new content for N rounds -> honest stop ──────────
def test_stagnation_stops_and_is_honest():
    scrolls = {"n": 0}

    def scroll():
        scrolls["n"] += 1
        return True  # CAN scroll, but content never changes (effectively the bottom)

    res = ce.gather(read=lambda: [{"text": "same A"}, {"text": "same B"}],
                    scroll=scroll, target_count=30, stagnation_rounds=3)
    assert res["stagnated"] is True
    assert res["count"] == 2 and res["enough"] is False     # honest M, not fabricated
    assert scrolls["n"] < ce.scroll_budget(30)              # stopped early via stagnation, not the bound
