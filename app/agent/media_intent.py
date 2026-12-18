"""Is the thing being asked for a VIDEO or a PICTURE? One answer, used by every route.

Owner: 「剪影片跟製圖邏輯不要混在一起」. 「剪成短影音，要加重點大字和插圖」 was taken by
the picture route because of 插圖 and answered 「你想做什麼樣的圖？」; 「這支影片變清楚
一點」 reads as a picture fix to a rule that only looks for 變清楚. A video request
belongs to the video tools (they draw their own illustrations inside the film); a
picture request belongs to the picture tools. Where both words appear, what is being
MADE decides: 「影片封面」「影片縮圖」 are pictures; 「影片裡的插圖」 is a video.
"""

from __future__ import annotations

import re

VIDEO = "video"
PICTURE = "picture"

_VIDEO_RE = re.compile(
    r"影片|短片|短影音|影音|錄影|vlog|reels?\b|shorts\b|抖音|tiktok|\.mp4|\.mov|\.avi|\.mkv|"
    r"剪輯|剪片|剪成|剪一支|剪一段|剪掉|剪接|轉場|片頭|片尾|運鏡|配音|旁白|上字幕|加字幕",
    re.I)
# A picture OF or FOR a video: the cover, the thumbnail, a still taken from it.
_PICTURE_FOR_VIDEO_RE = re.compile(
    r"(?:影片|短片|短影音|youtube|yt|頻道)\s*的?\s*(?:封面|縮圖|預覽圖|首圖|橫幅|banner)"
    r"|(?:封面|縮圖)\s*(?:圖|照)|從影片(?:裡|中)?(?:截|抓)(?:一張|圖)",
    re.I)
_PICTURE_RE = re.compile(r"圖|照片|相片|海報|插畫|插圖|logo|貼圖|卡片|頭貼|桌布|png|jpe?g", re.I)


def deliverable(text: str) -> str | None:
    """VIDEO, PICTURE or None (neither is named)."""
    t = text or ""
    if _PICTURE_FOR_VIDEO_RE.search(t):
        return PICTURE
    if _VIDEO_RE.search(t):
        return VIDEO
    if _PICTURE_RE.search(t):
        return PICTURE
    return None


def is_video_request(text: str) -> bool:
    return deliverable(text) == VIDEO


# Making or working on a video, as opposed to watching one: 「幫我做一支…影片」 was typed
# play_media (a wall that forbids composing) because it names 影片 (2026-10-26).
_WORKS_ON_IT_RE = re.compile(
    r"做(?:一|成|個|支|部|段)|製作|產生|生成|剪|合成|配音|旁白|字幕|逐字稿|封面|縮圖|翻(?:成|譯)|轉成|"
    r"去背|調色|變清楚|加(?:上|入)?(?:音樂|配樂|特效|轉場)")


def works_on_a_video(text: str) -> bool:
    """A video is made, cut or changed here - not played."""
    return is_video_request(text) and bool(_WORKS_ON_IT_RE.search(text or ""))
