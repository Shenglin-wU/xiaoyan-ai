"""From the installed app's log (owner, 2026-10-21: 「檢查LOG」), turns of 2026-10-19.

「幫我打開YOUTUBE 我想聽歌 流行的」 was asked 「你好像還沒打完？」; the answer 「流行的歌」
was read alone (no verb, not a play), YouTube's results were opened and the reply said
「點擊即可直接播放收聽！」 - the press left to the owner, and accepted.
"""

from __future__ import annotations

from app.agent import completion_claim, vague_request
from app.agent.skills import youtube_play


def test_a_short_describing_tail_is_not_an_unfinished_sentence():
    assert not vague_request.unfinished("幫我打開YOUTUBE 我想聽歌 流行的")
    assert vague_request.unfinished("幫我把桌面的")


def test_the_answer_to_have_you_finished_finishes_that_sentence():
    asked = [{"role": "user", "content": "幫我打開YOUTUBE 我想聽歌 流行的"},
             {"role": "assistant",
              "content": "你好像還沒打完？「幫我打開YOUTUBE 我想聽歌 流行的」後面要接什麼，跟我說完我再開始。"}]
    merged = vague_request.continue_unfinished(asked, "流行的歌")
    assert merged == "幫我打開YOUTUBE 我想聽歌 流行的 流行的歌"
    assert youtube_play.build_target(merged) is not None
    # Typed again in full: taken as it is.
    assert vague_request.continue_unfinished(asked, "幫我打開YOUTUBE 我想聽歌 流行的 周杰倫") == ""
    # 「今天要我幫你做什麼？」 → 「天氣」 is today's weather.
    when = [{"role": "assistant", "content": vague_request.clarify_reply("今天")}]
    assert vague_request.continue_unfinished(when, "天氣") == "今天 天氣"
    # Any other last reply: nothing to finish.
    assert vague_request.continue_unfinished([{"role": "assistant", "content": "好的。"}], "天氣") == ""


def test_the_search_is_for_the_kind_of_song_not_the_wish():
    assert youtube_play.build_target("幫我打開YOUTUBE 我想聽歌 流行的")["query"] == "流行歌"
    assert youtube_play.build_target("幫我播一首輕快的")["query"] == "輕快歌"
    assert youtube_play.build_target("播周杰倫的稻香")["query"] == "周杰倫的稻香"


def test_leaving_the_press_to_the_owner_is_handing_work_back():
    assert completion_claim.hands_work_back("已為你在 YouTube 打開「流行歌曲」的搜尋結果，點擊即可直接播放收聽！")
    assert not completion_claim.hands_work_back("已經開始播放周杰倫的稻香。")
    assert not completion_claim.hands_work_back("影片做好了，點擊下方連結即可下載。")


def test_a_quoted_short_folder_name_is_that_folder(tmp_path, monkeypatch):
    """「列出我桌面「剪影片」資料夾裡有哪些影片」 listed the whole Desktop (installed app,
    2026-10-21): the quote stood between the three-character name and 資料夾."""
    from pathlib import Path

    from app.files import browse

    (tmp_path / "Desktop" / "剪影片").mkdir(parents=True)
    (tmp_path / "Desktop" / "照片").mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    want = str(tmp_path / "Desktop" / "剪影片")
    assert browse.resolve_location("列出我桌面「剪影片」資料夾裡有哪些影片") == want
    assert browse.resolve_location("桌面「剪影片」有什麼") == want
    assert browse.resolve_location("列出桌面的檔案") == str(tmp_path / "Desktop")


def test_the_owner_s_own_requests_replayed_go_where_they_mean():
    """All 447 of the owner's past requests replayed through the current routes
    (2026-10-21); these three went somewhere else."""
    from app.agent import image_assets

    # 「那一首」 points back at a song, like 「那則」 at a listed item.
    assert not vague_request.unfinished("幫我播放適合工作的音樂，不要上次那一首")
    assert vague_request.unfinished("幫我寫一封")
    # 解壓縮 is not a picture edit; generic edits need a picture in the sentence.
    assert not image_assets.wants_image_edit("我想用 7-Zip 解壓縮檔案")
    assert not image_assets.wants_image_edit("把資料夾壓縮成 zip")
    assert image_assets.wants_image_edit("把這張照片壓縮一下")
    assert image_assets.wants_image_edit("幫我把這張圖去背")
    # A cover for a film already cut is made from its footage, not drawn.
    assert not image_assets.wants_image("剛剛剪好的精選房屋導覽沒有封面，幫我補一張")
    assert image_assets.wants_image("幫我做一張 YouTube 影片封面，標題寫「三步讓電腦變快」")
