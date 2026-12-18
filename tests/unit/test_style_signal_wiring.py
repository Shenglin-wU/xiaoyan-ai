"""The two signals between learn_style_from_screen and content_explorer:
  a) requested post count -> target_count (not the default / capped 5),
  b) a truncated item with an expandable control -> truncated=True + item_ref,
  c) UI element text (see-more / 讚 / 留言) never enters the post corpus or stats."""

from __future__ import annotations

from app.agent import router, style_profile
from app.browser import content_explorer, vision_text_reader
from app.tools import style


# ── a) requested count flows through ─────────────────────────────────────────
def test_a_parse_requested_count():
    assert router._parse_requested_post_count("幫我讀10篇我的貼文學風格") == 10
    assert router._parse_requested_post_count("分析我最近 20 則貼文") == 20
    assert router._parse_requested_post_count("學我的風格") == 8            # default, no number
    assert router._parse_requested_post_count("讀 1 篇") == 2               # clamped min


def test_a_target_count_passed_to_gather(monkeypatch):
    captured = {}
    monkeypatch.setattr(style, "_capture_screen", lambda: "shot.png")
    monkeypatch.setattr(vision_text_reader, "read_posts",
                        lambda *a, **k: {"available": True,
                                         "posts": [{"text": "p", "truncated": False, "expand": None}]})

    def fake_gather(*, read, scroll, expand_item, target_count, **kw):
        captured["target_count"] = target_count
        return {"items": [f"貼文{i}" for i in range(target_count)], "scrolls": 1,
                "reached_bottom": False, "enough": True}

    monkeypatch.setattr(content_explorer, "gather", fake_gather)
    r = style._learn_from_screen({"max_posts": 10})           # requested 10
    assert captured["target_count"] == 10                     # not 5, not default
    assert r.success and r.data["read_post_count"] == 10


# ── b) truncated + expand item_ref signal ────────────────────────────────────
def test_b_reader_emits_truncated_and_item_ref(monkeypatch):
    monkeypatch.setattr(style, "_capture_screen", lambda: "shot.png")
    monkeypatch.setattr(vision_text_reader, "read_posts",
                        lambda *a, **k: {"available": True, "posts": [
                            {"text": "今天看房", "truncated": True, "expand": [810, 640]},
                            {"text": "完整短文", "truncated": False, "expand": None}]})
    items = style._screen_post_reader(10)()
    # item_ref now carries the point + the frame's capture geometry (point-only asserted)
    assert items[0]["truncated"] is True and items[0]["item_ref"]["point"] == [810, 640]
    assert items[1]["truncated"] is False and items[1]["item_ref"]["point"] is None


def test_b_explorer_expands_using_reader_signal():
    # the reader's truncated+item_ref drives content_explorer to expand -> full text
    expanded = []
    res = content_explorer.gather(
        read=lambda: [{"text": "今天看房", "truncated": True, "item_ref": [810, 640]}],
        scroll=lambda: False,
        expand_item=lambda ref: (expanded.append(ref) or "今天看房，採光超好，屋主很佛心！"),
        target_count=1, max_scrolls=1)
    assert expanded == [[810, 640]]
    assert res["items"] == ["今天看房，採光超好，屋主很佛心！"]   # full text, not the summary


# ── c) UI noise filtered out of the corpus + stats ───────────────────────────
def test_c_ui_text_not_in_corpus_or_frequent_words():
    raw = ('{"posts":["查看更多","讚","留言","分享",'
           '"今天成交一間三房 😆 #房市 查看更多","週末帶看新案 🏙️ #賞屋"]}')
    texts = [p["text"] for p in vision_text_reader.parse_posts_response(raw)]
    assert texts == ["今天成交一間三房 😆 #房市", "週末帶看新案 🏙️ #賞屋"]  # UI dropped, affordance stripped

    prof = style_profile.extract_style(texts)
    assert "查看更多" not in (prof.get("frequent_words") or [])
    assert "查看" not in (prof.get("frequent_words") or [])
