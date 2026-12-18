"""A video edit is recognised as one; its subtitles read like subtitles; the video meant is found."""

from __future__ import annotations

import os
import time

from app.agent import understanding
from app.media import video_editor, video_finder


def test_an_edit_request_is_edit_video_not_a_place_lookup():
    """「…跟安平老街那支接起來…」 was open_result and asked which city 安平老街 is in."""
    ask = "幫我把台南旅遊的 vlog 跟安平老街那支接起來，剪成直式短影音，中間加轉場"
    u = understanding.understand(ask, {})
    assert u["intent"] == "edit_video" and not u.get("clarification_required")
    for ask in ("把昨天拍的影片剪成 30 秒", "幫我把這支影片加上字幕", "把 a.mp4 調成黑白"):
        assert understanding.understand(ask, {})["intent"] == "edit_video", ask
    # Watching, generating and haircuts are not edits.
    assert understanding.understand("播放剪刀石頭布的影片", {})["intent"] != "edit_video"
    assert understanding.understand("幫我生成一支貓咪跳舞的影片", {})["intent"] != "edit_video"
    assert understanding.understand("幫我剪頭髮", {})["intent"] != "edit_video"


def test_heard_speech_becomes_short_lines_without_a_full_stop():
    lines = video_editor.subtitle_lines([(0.5, 4.2, "大家好,今天我們要去台南吃美食。"),
                                         (4.3, 8.8, "第一站是牛肉湯,第二站是虱目魚粥。")])
    assert [t for _s, _e, t in lines] == ["大家好，今天我們要去台南吃美食", "第一站是牛肉湯",
                                          "第二站是虱目魚粥"]
    assert lines[1][0] == 4.3 and lines[2][1] == 8.8 and lines[1][1] == lines[2][0]


def test_the_video_with_more_of_the_words_comes_first(tmp_path):
    """「台南 安平老街」 required both words in one name and found neither video."""
    for name, age in (("台南旅遊_vlog.mp4", 50), ("安平老街.mp4", 10), ("家裡貓咪.mp4", 1),
                      ("台南_安平老街_合輯.mp4", 100)):
        f = tmp_path / name
        f.write_bytes(b"\0" * 60_000)
        stamp = time.time() - age
        os.utime(f, (stamp, stamp))
    found = video_finder.find(query="台南 安平老街", folders=[str(tmp_path)])
    names = [c.path.name for c in found["candidates"]]
    assert names[0] == "台南_安平老街_合輯.mp4"              # both words, though oldest
    assert set(names[1:]) == {"台南旅遊_vlog.mp4", "安平老街.mp4"} and "家裡貓咪.mp4" not in names
    assert names[1] == "安平老街.mp4"                        # one word each: the newer first


def test_finding_then_editing_is_not_a_bare_file_search():
    """The fast file search took 「幫我找台南口說測試那支影片，剪成直式短影音…」 and searched
    Videos for a file named after the whole editing brief."""
    from app.agent import local_file_intent

    assert not local_file_intent.parse("幫我找台南口說測試那支影片，剪成直式短影音，把我講的話做成字幕").matched
    assert local_file_intent.parse("幫我找桌面上的報價單").matched


def test_what_the_owner_handed_over_can_be_read_and_secrets_cannot():
    """A music file dropped into the chat lives in uploads under AppData; no file tool
    could read it, and 小言 asked the owner to copy it to the Desktop."""
    from app import paths
    from app.agent import safety

    assert not safety.is_read_blocked(str(paths.UPLOADS_PATH / "節奏配樂.wav"))
    assert not safety.is_read_blocked(str(paths.ARTIFACTS_PATH / "generated" / "a.mp4"))
    assert safety.is_read_blocked(str(paths.DATABASE_PATH))
    assert safety.is_read_blocked(str(paths.SECRETS_ROOT / "key.bin"))
    assert safety.is_read_blocked(str(paths.UPLOADS_PATH / "server.key"))   # a key file stays a key


def test_music_and_photos_are_found_too(tmp_path):
    for name in ("節奏配樂.wav", "海邊.jpg", "海邊.mp4"):
        (tmp_path / name).write_bytes(b"\0" * 60_000)
    kinds = {k: [c.path.name for c in video_finder.find(folders=[str(tmp_path)], kind=k)["candidates"]]
             for k in ("video", "audio", "image")}
    assert kinds == {"video": ["海邊.mp4"], "audio": ["節奏配樂.wav"], "image": ["海邊.jpg"]}
