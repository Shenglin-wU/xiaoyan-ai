"""Free-key AI media: pictures from the free service, songs from the owner's Gemini app."""

from __future__ import annotations

import io


def _jpeg() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (64, 64), "orange").save(out, "JPEG")
    return out.getvalue() + b"0" * 3000


def test_a_refusal_waits_what_the_service_says_then_draws():
    from app.agent.providers import free_image

    free_image._LAST["ok_at"] = 0.0
    answers = iter([(402, b'{"message":"Free limit reached: 1 image every 45 seconds per IP. Retry after 28s"}',
                     "application/json"), (200, _jpeg(), "image/jpeg")])
    waited = []
    got = free_image.generate("a cat", get=lambda url: next(answers), sleep=waited.append, clock=lambda: 100.0)
    assert got["ok"] and got["png"][:4] == b"\x89PNG" and waited == [29.0]


def test_pictures_keep_the_services_gap():
    from app.agent.providers import free_image

    free_image._LAST["ok_at"] = 90.0
    waited = []
    free_image.generate("a dog", get=lambda url: (200, _jpeg(), "image/jpeg"), sleep=waited.append,
                        clock=lambda: 100.0)
    assert waited and abs(waited[0] - 36.0) < 0.01


def test_gemini_first_then_the_free_service_but_never_for_an_edit(monkeypatch):
    from app.agent.providers import free_image, image_gen

    monkeypatch.setattr(image_gen, "_generate_gemini", lambda *a, **k: {"ok": False, "error": "http_429"})
    monkeypatch.setattr(free_image, "generate", lambda *a, **k: {"ok": True, "png": b"png", "source": "pollinations"})
    assert image_gen.generate("a cat")["source"] == "pollinations"
    assert not image_gen.generate("a cat", references=[{"bytes": b"x", "mime": "image/png"}])["ok"]
    assert not image_gen.generate("a cat", free=False)["ok"]


def test_mp3_is_preferred_over_the_video_that_also_says_audio():
    from app.browser import web_create

    menu = [{"name": "影片 附封面圖片的音訊"}, {"name": "僅音訊 MP3 音軌"}]
    pick = next(m for p in web_create._FORMAT["song"] for m in menu if p.search(m["name"]))
    assert pick["name"] == "僅音訊 MP3 音軌"


def test_songs_go_to_make_song_and_background_music_stays_local():
    from app.agent import ai_tool_router as R

    assert R.route("幫我做一首中秋節的歌")["native_tool"] == "make_song"
    assert R.route("幫我做一段 30 秒的背景音樂")["native_tool"] == "make_music"
