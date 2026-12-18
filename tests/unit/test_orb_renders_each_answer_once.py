"""The orb printed the whole answer twice.

A `content` block carries its structured children AND the same text flattened for
clients that cannot render nesting. The orb rendered both, so a style analysis
came back on screen in full, twice. The web UI already picks one; this pins the
same rule for the orb, and keeps the flattened text working as the fallback it
was meant to be.
"""

from __future__ import annotations

from app.orb.app import blocks_to_lines


def _content(**kw):
    base = {"type": "content", "content_type": "article", "editable": True}
    base.update(kw)
    return base


def test_a_content_card_is_rendered_once_not_twice():
    body = [{"type": "paragraph", "text": "句子長度：平均 17.4 字"},
            {"type": "list", "items": ["很少用 hashtag"]}]
    lines, _ = blocks_to_lines([_content(title="發文風格", blocks=body,
                                         text="句子長度：平均 17.4 字\n很少用 hashtag")])
    assert [k for k, _ in lines] == ["title", "text", "check"]
    assert sum(1 for _k, v in lines if "17.4" in v) == 1


def test_the_flattened_text_is_still_used_when_there_are_no_children():
    lines, _ = blocks_to_lines([_content(text="只有攤平版本")])
    assert lines == [("text", "只有攤平版本")]


def test_display_text_is_used_only_when_there_are_no_blocks():
    assert blocks_to_lines([], "純文字回覆")[0] == [("text", "純文字回覆")]
    lines, _ = blocks_to_lines([{"type": "paragraph", "text": "區塊版"}], "純文字回覆")
    assert lines == [("text", "區塊版")], "never both surfaces at once"


def test_sources_become_chips_not_body_lines():
    lines, chips = blocks_to_lines([{"type": "source_list",
                                     "items": [{"label": "內政部", "url": "https://example.test"}]}])
    assert lines == []
    assert chips and chips[0][1] == "https://example.test"
