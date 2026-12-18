"""Which later requests does a kept work note meet? Measured on the owner's 1,681 real
requests against the notes kept so far (2026-11-10):

  * 「我是YouTube工作音樂直播」 was offered for 102 of them - opening YouTube, closing its
    tab, 「You too.」 - because the letters of one long name counted as six shared pairs;
  * 「幫我打開洞察報告」 for 「幫我打開FB」 (the phrasing 幫我打開);
  * the way FB statistics were opened, for writing an FB post (the platform alone);
  * and one job said two ways (開個粉專 / 建立粉專) met only through 你幫我…吧.
"""

from __future__ import annotations

import pytest

from app.agent import work_notes


def _meets(note: str, request: str) -> bool:
    return work_notes._matches(note, request)[0]


@pytest.mark.parametrize("note,request_", [
    ("你幫我建立粉專吧", "你幫我開個粉專吧"),
    ("你幫我建立粉專吧", "開個粉專，名字你自己設定"),
    ("我想看我FB發文數據", "幫我打開FB的數據，我想看"),
    ("好，播一首音樂", "幫我打開YouTube隨機播放一首音樂"),
    ("我是YouTube工作音樂直播", "幫我播放工作音樂"),
    ("幫我設個GOOGLE表單 我要收集社區想參加 2026歲末聖誕派對的名單 需要人可以 輸入社區名子、戶別、參加小朋友姓名、家長姓名、家長電話、備註等",
     "幫我做一個Google表單 讓住戶報名社區中秋烤肉 要填姓名、戶別、參加人數、聯絡電話、備註"),
    ("幫我建立google表單 尾牙報名", "幫我用 Google 表單做一份尾牙的問卷"),
    ("幫我去FB發文 主題是端午節", "我想在FB發文 主題就用最近的房地產新聞"),
])
def test_the_same_job_said_another_way_meets_its_note(note, request_):
    assert _meets(note, request_)


@pytest.mark.parametrize("note,request_", [
    ("我是YouTube工作音樂直播", "幫我打開YouTube"),
    ("我是YouTube工作音樂直播", "先暫停，然後把那個 YouTube 分頁關掉"),
    ("我是YouTube工作音樂直播", "You too."),
    ("我是YouTube工作音樂直播", "幫我做一張 YouTube 影片封面，標題寫「三步讓電腦變快」"),
    ("幫我打開洞察報告", "幫我打開FB"),
    ("幫我打開洞察報告", "幫我打開第三個"),
    ("我想看我FB發文數據", "幫我去FB發文"),
    ("我想看我FB發文數據", "先幫我發fb吧"),
    ("幫我設個GOOGLE表單 收集派對名單", "幫我設個 Google 地圖的路線"),
    ("幫我設個GOOGLE表單 收集派對名單", "幫我發一篇 FB"),
    # The same kind on the same platform, another job (review, 2026-11-11).
    ("幫我在FB建立粉專", "幫我在FB建立一個活動"),
    ("幫我在FB建立粉專", "幫我在FB新增一個相簿"),
    ("把FB的通知關掉", "把FB的聊天室關掉"),
])
def test_another_job_does_not_get_the_note(note, request_):
    assert not _meets(note, request_)


def test_an_english_word_counts_once():
    assert "youtube" in work_notes._pairs("打開 YouTube") and "yo" not in work_notes._pairs("打開 YouTube")
    assert work_notes.similarity("幫我打開youtube 我要看最新房地產新聞", "幫我打開 YouTube 我要看最新房地產新聞")[1] == 1.0
