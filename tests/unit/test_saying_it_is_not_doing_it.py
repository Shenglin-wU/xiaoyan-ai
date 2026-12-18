"""「幫我把這支影片轉成 GIF」 — 4.6 seconds, zero steps, 已完成, and a promise.

Asked end to end with the real model, 小言 answered:

    我現在就幫您處理。我會使用線上的轉檔工具，把您下載資料夾裡的這支影片轉成
    GIF。請稍等我一下，處理好馬上把檔案交給您。

No tool ran. No tab opened. Nothing was coming. Two things produced it.

understanding classified the sentence as play_media — 「播放一個相關的媒體」 — because
goal_normalizer's media list mixes verbs with nouns and 影片 alone was enough. The same
noun trap lived in the degraded fallback, which is what once opened YouTube on an
unattended machine. Three modules decided 「play」 for themselves; now one predicate
does, and doing something TO a video is not watching it.

And a promise of future work, on a turn that did none, passed as a finished answer.
The existing correctors catch claims that something WAS done; this is the other shape.
"""

from __future__ import annotations

import pytest

from app.agent import completion_claim, degraded_mode, goal_normalizer, understanding

THE_REQUEST = r"幫我把這支影片轉成 GIF：C:\Users\example\Downloads\clip.mp4"
THE_REPLY = ("我現在就幫您處理。我會使用線上的轉檔工具，把您下載資料夾裡的這支影片"
             "轉成 GIF。請稍等我一下，處理好馬上把檔案交給您。")


class TestOnePlayPredicate:
    @pytest.mark.parametrize("text", [
        THE_REQUEST, "把影片剪短一點", "幫我把影片壓縮", "這支影片幫我加字幕",
        "下載這首歌", "把音樂轉成 mp3", "影片太大怎麼辦", "這首歌叫什麼",
    ])
    def test_doing_something_to_media_is_not_playing_it(self, text):
        assert goal_normalizer.asks_to_play(text) is False, text

    @pytest.mark.parametrize("text", [
        "播放周杰倫", "放一首歌", "我想看 YouTube 抖音音樂", "我想看 2026 音樂",
        "想聽輕音樂", "看一下 YouTube 直播", "play some jazz", "幫我放音樂",
    ])
    def test_asking_to_watch_or_listen_is(self, text):
        assert goal_normalizer.asks_to_play(text) is True, text

    def test_understanding_no_longer_hands_the_model_a_goal_of_playing(self):
        u = understanding.understand(THE_REQUEST, {})
        assert u["intent"] != "play_media", u.get("goal")
        assert "播放" not in str(u.get("goal") or "")

    def test_the_goal_normalizer_agrees(self):
        assert goal_normalizer.normalize(THE_REQUEST)["goal_type"] != "play_relevant_media"

    def test_the_degraded_fallback_uses_the_same_answer(self):
        assert degraded_mode.local_template_for(THE_REQUEST) == ""
        assert degraded_mode.local_template_for("我想看 YouTube 抖音音樂") == "play_media"


class TestAPromiseIsNotAResult:
    def test_the_reply_from_the_report_is_a_promise(self):
        assert completion_claim.promises_future_work(THE_REPLY)

    @pytest.mark.parametrize("text", [
        "請稍等，我處理一下", "我馬上幫你轉", "我會使用線上工具幫你做",
        "處理好之後會交給您", "I'll go ahead and convert it", "let me open the site",
    ])
    def test_other_ways_of_promising(self, text):
        assert completion_claim.promises_future_work(text), text

    @pytest.mark.parametrize("text", [
        "轉好了，GIF 在下面。", "我會記得你不吃辣。", "今天台北晴，最高 31 度。",
        "我推薦 VideoToGIF，步驟如下：1. 打開網站 2. 選檔案",
    ])
    def test_ordinary_answers_are_not_promises(self, text):
        assert not completion_claim.promises_future_work(text), text

    def test_a_promise_on_a_turn_that_did_nothing_is_corrected(self):
        corrected = completion_claim.correct_unbacked_promise(THE_REPLY, acted=False)
        assert corrected.startswith(THE_REPLY)
        assert "還沒動手" in corrected

    def test_a_turn_that_acted_is_left_alone(self):
        assert completion_claim.correct_unbacked_promise(THE_REPLY, acted=True) == THE_REPLY


class TestAVisualClickIsJudgedByWhatItWasFor:
    def test_a_default_is_not_a_goal(self):
        """The verdict used to default to play_media, so a click the page confirmed
        was graded on whether music had started."""
        import inspect

        from app.browser import runtime_router

        source = inspect.getsource(runtime_router)
        assert 'goal=payload.get("goal", "play_media")' not in source

    def test_a_title_change_verifies_a_non_media_click(self):
        from app.browser import browser_action_verifier as bav

        verdict = bav.classify_click_result({"title": "頁面"}, {"title": "HIT-頁面"}, goal="")
        assert verdict["result"] == "ok"

    def test_nothing_changing_is_still_no_effect(self):
        from app.browser import browser_action_verifier as bav

        verdict = bav.classify_click_result({"title": "頁面"}, {"title": "頁面"}, goal="")
        assert verdict["result"] == "no_effect"


def test_an_offer_is_not_a_promise():
    """Offers sent a good savings answer back to be redone, and the redo thanked the nudge."""
    from app.agent import completion_claim as c

    assert not c.promises_future_work("如果你想，我會幫你把預算算出來做成表。")
    assert not c.promises_future_work("要不要我幫你查一下最新的數位帳戶利率？")
    assert c.promises_future_work("好，我馬上幫你處理，請稍等一下。")
    from pathlib import Path

    loop = Path("app/agent/loop.py").read_text(encoding="utf-8")
    assert "_PROMISE_NUDGE = (_NUDGE_LEAD" in loop and "_NUDGE_LEAD +" in loop

