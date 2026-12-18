"""Content-source identification + expand-before-count for style learning:
  a) mixed feed (own original + reshare) -> only own originals counted & in stats,
  b) a truncated OWN-ORIGINAL post -> kept with its expand ref (gets expanded),
  c) only reshares, no own original -> honest 'not enough of your own posts'.

All generic / injected (no FB-specific markers, no keyword rules — the model emits
authored_by_user; the style consumer filters on it)."""

from __future__ import annotations

from app.agent import style_profile
from app.browser import vision_text_reader
from app.tools import style


# ── a) only the user's own originals are counted / in the stats ──────────────
def test_a_reshares_excluded_from_corpus_and_stats(monkeypatch):
    monkeypatch.setattr(style, "_capture_screen", lambda: "shot.png")
    monkeypatch.setattr(vision_text_reader, "read_posts", lambda *a, **k: {"available": True, "posts": [
        {"text": "我自己原創A 採光很好 #房市", "authored_by_user": True, "truncated": False, "expand": None},
        {"text": "轉貼的爭議新聞 抗議 政府", "authored_by_user": False, "truncated": False, "expand": None},
        {"text": "我自己原創B 帶看新案 #賞屋", "authored_by_user": True, "truncated": False, "expand": None},
    ]})
    items = style._screen_post_reader(10)()
    texts = [i["text"] for i in items]
    assert len(items) == 2                          # only the two own-originals
    assert all("爭議" not in t and "抗議" not in t for t in texts)   # reshare excluded

    prof = style_profile.extract_style(texts)
    fw = prof.get("frequent_words") or []
    assert "爭議" not in fw and "抗議" not in fw and "政府" not in fw  # not in stats


# ── b) a truncated own-original is kept (with expand ref) -> will be expanded ──
def test_b_truncated_own_original_kept_with_ref(monkeypatch):
    monkeypatch.setattr(style, "_capture_screen", lambda: "shot.png")
    monkeypatch.setattr(vision_text_reader, "read_posts", lambda *a, **k: {"available": True, "posts": [
        {"text": "我的長文開頭", "authored_by_user": True, "truncated": True, "expand": [800, 600]},
        {"text": "轉貼別人也被截斷", "authored_by_user": False, "truncated": True, "expand": [800, 700]},
    ]})
    items = style._screen_post_reader(10)()
    assert len(items) == 1                                   # the reshare is dropped
    assert items[0]["truncated"] is True and items[0]["item_ref"]["point"] == [800, 600]


def test_b_explorer_expands_the_own_original(monkeypatch):
    from app.browser import content_explorer

    expanded = []
    res = content_explorer.gather(
        read=lambda: [{"text": "我的長文開頭", "truncated": True, "item_ref": [800, 600]}],
        scroll=lambda: False,
        expand_item=lambda ref: (expanded.append(ref) or "我的長文開頭，後面還有很多完整內容！"),
        target_count=1)
    assert expanded == [[800, 600]]
    assert res["items"] == ["我的長文開頭，後面還有很多完整內容！"]   # full, not half


# ── c) the three read failures are three different facts ───────────────────────
def test_c_all_reshares_says_so_rather_than_claiming_the_page_was_unreadable(monkeypatch):
    """These used to collapse into one 「讀不到你的貼文」. Vision judging every post a
    reshare is a fact about our own judgment; an empty page is a fact about the
    user's page. Reporting the second when the first is true sends the user looking
    for a problem that is not there."""
    monkeypatch.setattr(style, "_capture_screen", lambda: "shot.png")
    monkeypatch.setattr(vision_text_reader, "read_posts", lambda *a, **k: {"available": True, "posts": [
        {"text": "轉貼1 別人的文", "authored_by_user": False},
        {"text": "轉貼2 別人的文", "authored_by_user": False},
    ]})
    monkeypatch.setattr(style, "_page_scroller", lambda: (lambda: False))

    r = style._learn_from_screen({"max_posts": 5})
    assert not r.success and r.error_type == "posts_all_judged_reshares"
    assert "2 則貼文" in r.error_message, "say how many were seen"
    assert "轉貼別人的" in r.error_message


def test_c_nothing_on_screen_stays_the_plain_unreadable_case(monkeypatch):
    monkeypatch.setattr(style, "_capture_screen", lambda: "shot.png")
    monkeypatch.setattr(vision_text_reader, "read_posts",
                        lambda *a, **k: {"available": True, "posts": []})
    monkeypatch.setattr(style, "_page_scroller", lambda: (lambda: False))

    r = style._learn_from_screen({"max_posts": 5})
    assert not r.success and r.error_type == "no_posts_read"


def test_c_posts_seen_but_text_empty_is_reported_as_loading_not_as_absent(monkeypatch):
    monkeypatch.setattr(style, "_capture_screen", lambda: "shot.png")
    monkeypatch.setattr(vision_text_reader, "read_posts", lambda *a, **k: {"available": True, "posts": [
        {"text": "", "authored_by_user": True},
        {"text": "   ", "authored_by_user": True},
    ]})
    monkeypatch.setattr(style, "_page_scroller", lambda: (lambda: False))

    r = style._learn_from_screen({"max_posts": 5})
    assert not r.success and r.error_type == "posts_read_empty"
    assert "沒有編" in r.error_message, "still never fabricates"


def test_uncertainty_alone_no_longer_excludes_a_post(monkeypatch):
    """The prompt told vision to mark anything it could not be sure about as someone
    else's, and on a profile page it can rarely be sure - so every post was dropped
    and the feature never worked. Exclusion needs visible reshare evidence now."""
    from app.browser.vision.prompts import POST_PROMPT

    assert "只要不確定" not in POST_PROMPT
    assert "看得到的轉貼跡象" in POST_PROMPT
    assert "轉貼的也要回傳 text" in POST_PROMPT, "others' posts are still never learned"

