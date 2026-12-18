"""Real stock footage in a produced film (MoneyPrinterTurbo's idea, app.media.stock_footage).

No real Pexels / Pixabay key exists on a test machine, so the services' answers are
scripted (their real JSON shape); the key tool, the choice of clip, the download cache and
the film made from the clip are real."""

from __future__ import annotations

import av
import pytest

from app import paths
from app.agent import executor
from app.media import stock_footage
from app.tools import manifest

from tests.integration.test_video_tools import _clip

pytestmark = pytest.mark.skipif("libx264" not in av.codecs_available, reason="no H.264 encoder")

PEXELS_KEY = "A" * 20 + "b1C2d3E4f5" * 3 + "xyz9"


def _pexels_answer(url, headers=None):
    assert headers == {"Authorization": PEXELS_KEY}
    return {"videos": [{"duration": 12, "url": "https://www.pexels.com/video/1/", "user": {"name": "Lin"},
                        "video_files": [
                            {"link": "https://cdn.example/land.mp4", "width": 1920, "height": 1080, "file_type": "video/mp4"},
                            {"link": "https://cdn.example/tall_4k.mp4", "width": 2160, "height": 3840, "file_type": "video/mp4"},
                            {"link": "https://cdn.example/tall.mp4", "width": 1080, "height": 1920, "file_type": "video/mp4"}]}]}


def test_the_key_tool_keeps_the_key_out_of_the_chat(monkeypatch):
    from app.system import clipboard
    from app.tools import stock_key

    monkeypatch.setattr(clipboard, "read_text",
                        lambda: clipboard.ClipResult(ok=True, text=f"Your API key: {PEXELS_KEY}"))
    monkeypatch.setattr(stock_footage, "check_key", lambda provider, key: (key == PEXELS_KEY, ""))
    r = executor.run_tool("stock_footage_key", {"action": "save", "provider": "pexels"}, confirmed=False)
    assert r.success and r.verified and PEXELS_KEY not in r.summary
    assert stock_footage.key_for("pexels") == PEXELS_KEY
    assert "Pexels" in executor.run_tool("stock_footage_key", {"action": "status"}, confirmed=False).summary
    monkeypatch.setattr(clipboard, "read_text", lambda: clipboard.ClipResult(ok=True, text="隨便一段字"))
    assert not executor.run_tool("stock_footage_key", {"action": "save", "provider": "pixabay"},
                                 confirmed=False).success
    assert executor.run_tool("stock_footage_key", {"action": "remove", "provider": "pexels"},
                             confirmed=False).verified
    manifest.record([{"tool_name": "stock_footage_key",
                      "test_name": "test_the_key_tool_keeps_the_key_out_of_the_chat", "passed": True}])


def test_a_film_uses_a_fitting_clip_and_credits_it(monkeypatch):
    from app.agent.providers import audio_gen, image_gen
    from app.tools import video_produce

    folder = paths.UPLOADS_PATH / "stock"
    folder.mkdir(parents=True, exist_ok=True)
    downloaded = []

    def download(url, to):
        downloaded.append(url)
        _clip(to, 6, (40, 160, 90), size=(360, 640))

    def finder():
        return lambda terms, aspect, need: stock_footage.find(
            terms, aspect, need, get=_pexels_answer, download=download, keys={"pexels": PEXELS_KEY})

    drawn = []
    monkeypatch.setattr(video_produce, "_stock_finder", finder)
    monkeypatch.setattr(image_gen, "generate", lambda prompt, *a, **k: drawn.append(prompt) or {"ok": False})
    from app.agent.providers import free_image
    monkeypatch.setattr(free_image, "generate", lambda *a, **k: {"ok": False, "error": "offline"})
    monkeypatch.setattr(audio_gen, "synthesize_speech", lambda *a, **k: (None, "no_key"))
    monkeypatch.setattr(video_produce, "_sapi", lambda text, out: False)

    r = executor.run_tool("video_produce", {"title": "城市夜景", "aspect": "9:16", "music_mood": "none",
                                            "scenes": [{"text": "夜晚的城市", "stock": "city night traffic",
                                                        "seconds": 3},
                                                       {"text": "結語", "seconds": 2}]}, confirmed=False)
    assert r.success, r.error_message
    assert [s["drawn"] for s in r.data["scenes"]] == ["stock", "card"]
    assert downloaded == ["https://cdn.example/tall.mp4"]          # tall, 1080p - not the 4K, not the wide
    assert "實拍免版權影片 1 段" in r.summary and "Pexels：Lin" in r.summary
    manifest.record([{"tool_name": "video_produce",
                      "test_name": "test_a_film_uses_a_fitting_clip_and_credits_it", "passed": True}])
