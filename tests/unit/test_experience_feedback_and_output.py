"""Human feedback flips a finished task's experience from success to failure (so the
same wrong approach is avoided next time); plus output-layer guards: user-facing text
is forced to Traditional Chinese, and voice speaks a short action summary, not the
whole content. All independent + safe-degrading."""

from __future__ import annotations

import pytest

from app.agent import experience_feedback as ef
from app.agent import experience_memory as exp
from app.agent import language as lg
from app.agent import voice_response_planner as vrp
from app.browser import visual_element_locator as vel


@pytest.fixture(autouse=True)
def _clean():
    exp.clear()
    yield
    exp.clear()


# ── (a) a self-judged success is flipped to failure by human correction ─────
def test_a_human_reject_flips_success_to_failure():
    tok = exp.start_task()
    sit = {"page_type": "profile", "stage": "read_posts"}
    act = {"role": "avatar", "position": "tr"}
    exp.record(sit, act, "entered_profile")          # 小言 THOUGHT it succeeded
    exp.end_task(tok)
    assert exp.prior(sit, act) > 0                    # recorded positive

    n = exp.flip_task(tok, positive=False)            # user said it was wrong
    assert n == 1
    assert exp.prior(sit, act) < 0                    # now negative
    assert exp.stats(sit, act)["last_outcome"] == "user_rejected"


# ── (b) after the flip, the same approach is deprioritized next time ─────────
def test_b_flipped_approach_is_deprioritized():
    tok = exp.start_task()
    sit = {"page_type": "profile", "stage": "read_posts"}
    exp.record(sit, {"role": "avatar", "position": "tr"}, "entered_profile")
    exp.end_task(tok)
    exp.flip_task(tok, positive=False)               # avatar approach was wrong

    targets = [{"id": "a", "role": "avatar", "confidence": 0.9, "bounds": [900, 10, 950, 40]},
               {"id": "e", "role": "expand_control", "confidence": 0.9, "bounds": [400, 300, 450, 330]}]

    def prior(t):
        return exp.prior(sit, {"role": t["role"],
                               "position": exp.position_bucket(bounds=t["bounds"],
                                                               frame_size=(1000, 600))})

    assert vel.select_target(targets)["id"] == "a"                       # baseline: avatar
    assert vel.select_target(targets, experience=prior)["id"] == "e"     # learned: avoid avatar


# ── feedback classifier (generic correctness semantics) ─────────────────────
def test_feedback_classify():
    assert ef.classify("你抓錯頁了，那不是我的頁") == ef.REJECT
    assert ef.classify("不對，這是別人的") == ef.REJECT
    assert ef.classify("對，就是這個") == ef.CONFIRM
    assert ef.classify("正確") == ef.CONFIRM
    assert ef.classify("幫我發一篇貼文到 FB") == ef.NONE   # a new instruction, not feedback
    assert ef.classify("") == ef.NONE


# ── the router hook flips the PENDING task on reject, and closes the window ──
def test_router_hook_flips_pending_on_reject():
    from app.agent import router

    tok = exp.start_task()
    sit = {"page_type": "profile", "stage": "open_profile"}
    act = {"role": "avatar", "position": "tr"}
    exp.record(sit, act, "entered_profile")
    exp.end_task(tok)
    exp.set_pending("conv1", tok)

    env = router._apply_experience_feedback("你抓錯頁了", "conv1")
    assert env is not None and env["meta"]["feedback"] == "reject"
    assert exp.prior(sit, act) < 0                    # flipped
    assert exp.get_pending("conv1") is None           # window closed


def test_router_hook_ignores_non_feedback_and_closes_window():
    from app.agent import router

    tok = exp.start_task()
    exp.record({"page_type": "profile", "stage": "x"}, {"role": "avatar"}, "entered_profile")
    exp.end_task(tok)
    exp.set_pending("conv2", tok)
    assert router._apply_experience_feedback("幫我查一下房價", "conv2") is None  # not feedback
    assert exp.get_pending("conv2") is None            # one-turn window closed


# ── (A) force Traditional Chinese on user-facing text ───────────────────────
def test_a_force_zh_hant():
    assert lg.is_english_dominant("Is this your Facebook page?") is True
    assert lg.is_english_dominant("這是你的臉書頁面嗎？") is False
    # Chinese passes through untouched
    assert lg.ensure_zh_hant("這是你的頁面") == "這是你的頁面"
    # English gets translated when a translator is available
    assert lg.ensure_zh_hant("Is this your page?",
                             translate=lambda t: "這是你的頁面嗎？") == "這是你的頁面嗎？"
    # safe-degrade: no translator -> unchanged (never blocks)
    assert lg.ensure_zh_hant("Is this your page?", translate=None) == "Is this your page?"

    def boom(_t):
        raise RuntimeError("x")
    assert lg.ensure_zh_hant("Is this your page?", translate=boom) == "Is this your page?"


def test_a_simplified_chinese_is_converted_locally_to_taiwan_traditional():
    out = lg.ensure_zh_hant("文件不显示图片，请点击下载。")
    assert "文件" in out
    assert "顯示" in out
    assert "請點擊下載" in out
    assert "显示" not in out


def test_a_script_conversion_does_not_rewrite_existing_taiwan_product_terms():
    out = lg.ensure_zh_hant("功能已綁定，驗收已通過，台灣使用者可以操作。")
    assert "綁定" in out
    assert "已通過" in out
    assert "台灣" in out


def test_a_nested_source_titles_are_traditional_but_urls_are_unchanged():
    from app.agent import router

    url = "https://example.com/%E6%98%BE%E7%A4%BA?q=%E7%82%B9%E5%87%BB"
    envelope = {
        "display_text": "文件不显示图片。",
        "content_blocks": [{"type": "source_list", "items": [
            {"label": "点击查看这个网页", "url": url},
        ]}],
    }
    router._force_zh_hant(envelope)

    item = envelope["content_blocks"][0]["items"][0]
    assert item["label"] == "點擊查看這個網頁"
    assert item["url"] == url


# ── (B) voice speaks a short action summary, not the full content ────────────
def test_b_voice_is_short_summary_with_card():
    full = "我已經讀完你的貼文，整理出你的發文風格。" + "這是很長的分析內容。" * 40
    spoken = vrp.for_voice(full, has_card=True)
    assert len(spoken) < len(full) and "畫面" in spoken         # points to screen, not full text
    assert spoken.count("這是很長的分析內容") <= 1               # not the whole article


def test_b_voice_without_card_compresses():
    spoken = vrp.for_voice("第一句。第二句。第三句。第四句。第五句。", has_card=False)
    assert spoken and "第五句" not in spoken                    # capped, not verbatim
