"""Step 3 of the coupling root-fix: _split_pasted_posts' two responsibilities are
split into independent pure functions so cleaning rules and structural splitting no
longer move together (docs/skill_architecture_plan.md §六之一, coupling ②).

  _segment_pasted_text(message)   -> structural split ONLY (raw chunks, no cleaning)
  _clean_pasted_posts(chunks)     -> cleaning ONLY (chrome + boundary commands)
  _split_pasted_posts(message)    -> compose the two (analysis-ready posts)

These tests lock each concern separately, so a change to one can never silently
change the other.
"""

from __future__ import annotations

from app.agent import router

_P1 = "今天看了一場很棒的電影，真心推薦給大家去看看"
_P2 = "週末去爬山，天氣超好，心情也跟著好起來了"
_P3 = "分享一個我最近超愛用的小工具，省了我好多時間"


# ── concern #1: pure structural split keeps chrome + command (no cleaning) ───
def test_segment_is_pure_split_no_cleaning():
    msg = f"首頁 設定\n\n{_P1}\n\n{_P2}\n\n{_P3}\n\n學習我的風格"
    raw = router._segment_pasted_text(msg)
    # raw segmentation keeps the chrome line and the trailing command as chunks
    assert "首頁 設定" in raw
    assert "學習我的風格" in raw
    assert _P1 in raw and _P2 in raw and _P3 in raw
    assert len(raw) == 5


def test_segment_strips_leading_command_clause_only():
    # the leading-command-up-to-colon strip is structural, not cleaning
    raw = router._segment_pasted_text(f"學我這些貼文的風格：\n\n{_P1}\n\n{_P2}")
    assert raw == [_P1, _P2]


# ── concern #2: pure cleaning operates on already-segmented chunks ───────────
def test_clean_drops_chrome_and_boundary_commands_only():
    chunks = ["首頁 設定", _P1, _P2, _P3, "學習我的風格"]
    cleaned = router._clean_pasted_posts(chunks)
    assert cleaned == [_P1, _P2, _P3]


def test_clean_keeps_mid_paste_post_mentioning_style_word():
    # a real post mentioning 風格 in the MIDDLE is not a boundary command -> kept
    chunks = [_P1, "我最近愛上這種穿搭風格", _P3, "學習我的風格"]
    cleaned = router._clean_pasted_posts(chunks)
    assert "我最近愛上這種穿搭風格" in cleaned
    assert "學習我的風格" not in cleaned


def test_clean_is_idempotent():
    chunks = ["首頁 設定", _P1, _P2, "學習我的風格"]
    once = router._clean_pasted_posts(chunks)
    assert router._clean_pasted_posts(once) == once


# ── composition equals the public function (pure refactor, no behaviour change) ─
def test_split_equals_clean_of_segment():
    for msg in (
        f"首頁 設定\n\n{_P1}\n\n{_P2}\n\n{_P3}\n\n學習我的風格",
        f"學習我的風格：\n\n{_P1}\n\n{_P2}",
        f"{_P1}\n\n{_P2}\n\n{_P3}",
        "",
        "首頁 設定",
    ):
        assert router._split_pasted_posts(msg) == \
            router._clean_pasted_posts(router._segment_pasted_text(msg))
