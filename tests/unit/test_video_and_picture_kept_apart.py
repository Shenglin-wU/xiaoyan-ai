"""Owner: 「剪影片跟製圖邏輯不要混在一起」. One decision (media_intent) tells a video
request from a picture request, and every route follows it."""

from __future__ import annotations

import pytest

from app.agent import ai_tool_router, image_assets, media_intent

VIDEO_REQUESTS = [
    "把上傳資料夾裡的 talk_test.mp4 剪成短影音，要加重點大字和插圖，不用橫的版本",
    "做一支介紹台南的短影音，配插圖和音樂",
    "這支影片變清楚一點",
    "影片裡的插圖換成貓",
    "剪片的時候第二張插圖拿掉",
    "幫我把這段錄影加上字幕和轉場",
    "做一個 reels，要有動畫插圖",
]
PICTURE_REQUESTS = [
    "幫我畫一張貓的插畫",
    "幫我做一張 YouTube 影片封面",
    "影片縮圖幫我設計一下，標題寫三步變快",
    "幫我做中秋節海報：10月6日 社區活動",
    "把這張照片變清楚",
]


@pytest.mark.parametrize("text", VIDEO_REQUESTS)
def test_a_video_request_never_goes_to_the_picture_routes(text):
    assert media_intent.deliverable(text) == media_intent.VIDEO
    assert not image_assets.wants_image(text)
    assert not image_assets.wants_image_edit(text)
    assert not image_assets.wants_a_designed_picture(text)
    assert ai_tool_router.classify_capability(text) != ai_tool_router.IMAGE


@pytest.mark.parametrize("text", PICTURE_REQUESTS)
def test_a_picture_request_never_goes_to_the_video_routes(text):
    assert media_intent.deliverable(text) == media_intent.PICTURE
    assert ai_tool_router.classify_capability(text) != ai_tool_router.VIDEO
