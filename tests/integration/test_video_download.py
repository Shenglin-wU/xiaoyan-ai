"""A video from a link (owner, 2026-10-20: 貼 YouTube 連結就剪成短影音).

A local web server stands in for the video site, so the real yt-dlp download runs
(its generic extractor reads a plain MP4 link), then the editor cuts the file it
fetched. The site-side split of picture and sound (YouTube's way) is joined by the
real PyAV stream copy. Refusals - not a link, this computer itself - are said.
"""

from __future__ import annotations

import http.server
import threading
from functools import partial
from pathlib import Path

import av
import pytest

from app import paths
from app.agent import executor
from app.tools import manifest

from tests.integration.test_video_tools import _clip

pytestmark = pytest.mark.skipif("libx264" not in av.codecs_available, reason="no H.264 encoder")
yt_dlp = pytest.importorskip("yt_dlp")


@pytest.fixture()
def site(monkeypatch):
    from app.media import video_download as vd
    from app.tools import video as video_tool

    folder = paths.UPLOADS_PATH / "video_site"
    folder.mkdir(parents=True, exist_ok=True)
    _clip(folder / "trip.mp4", 4, (200, 120, 40))
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(http.server.SimpleHTTPRequestHandler, directory=str(folder)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    # The test site is this computer; real links never are (tested below).
    monkeypatch.setattr(vd, "_checked", lambda url: url)
    out = paths.UPLOADS_PATH / "downloaded"
    monkeypatch.setattr(video_tool, "_download_folder", lambda: out)
    yield f"http://127.0.0.1:{server.server_address[1]}/trip.mp4"
    server.shutdown()


def test_a_link_is_downloaded_and_then_cut(site):
    r = executor.run_tool("video_download", {"url": site}, confirmed=False)
    assert r.success and r.verified, r.error_message
    got = Path(r.data["path"])
    assert got.exists() and abs(float(r.data["seconds"]) - 4.0) < 0.3
    # What the model does next rides beside the summary: the summary is what the owner
    # is told when the download ends behind the conversation.
    assert "只剪自己有權使用的影片" in r.data["next"] and "video_edit" not in r.summary
    cut = executor.run_tool("video_edit", {"clips": [{"path": site, "start": 1, "end": 3}],
                                           "edit_style": "clean", "name": "from_link"}, confirmed=False)
    assert cut.success, cut.error_message
    assert abs(cut.data["seconds"] - 2.0) < 0.3
    manifest.record([{"tool_name": "video_download",
                      "test_name": "test_a_link_is_downloaded_and_then_cut", "passed": True}])


def test_picture_and_sound_from_two_files_become_one(tmp_path):
    """YouTube serves an H.264 picture and an AAC sound separately."""
    from app.media import video_download as vd
    from app.media import video_editor as ve

    both = _clip(tmp_path / "both.mp4", 3, (40, 160, 220))
    pic, snd = tmp_path / "pic.mp4", tmp_path / "snd.m4a"
    for keep, out in (("video", pic), ("audio", snd)):
        with av.open(str(both)) as src, av.open(str(out), "w") as dst:
            s = next(x for x in src.streams if x.type == keep)
            o = dst.add_stream_from_template(s)
            for p in src.demux(s):
                if p.dts is not None:
                    p.stream = o
                    dst.mux(p)
    joined = tmp_path / "joined.mp4"
    vd._mux(pic, snd, joined)
    info = ve.probe(joined)
    assert info["has_audio"] and abs(float(info["duration"]) - 3.0) < 0.3


def test_what_is_not_a_video_link_is_refused():
    r = executor.run_tool("video_download", {"url": "台南牛肉湯"}, confirmed=False)
    assert not r.success and "不是一個影片網址" in r.error_message
    r = executor.run_tool("video_download", {"url": "http://127.0.0.1:8800/x.mp4"}, confirmed=False)
    assert not r.success and "這台電腦本身" in r.error_message


class _Refusing:
    """yt-dlp as a site answers a viewer who is not signed in."""

    def __init__(self, opts):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=False):
        raise Exception("ERROR: [facebook] 123: This video is only available for registered users. "
                        "Use --cookies-from-browser for the authentication")


def test_a_signed_in_only_video_is_recognised_and_never_read_from_cookies(tmp_path):
    from app.media import video_download as vd

    with pytest.raises(vd.DownloadError) as caught:
        vd.fetch("https://www.facebook.com/reel/123", tmp_path, ydl_factory=_Refusing)
    assert caught.value.login


def test_the_owner_is_offered_their_own_browser_s_download(monkeypatch):
    from app.media import video_download as vd

    def refuse(url, folder, progress=None):
        raise vd.DownloadError("這支影片要登入才看得到（或是私人影片）。", login=True)

    monkeypatch.setattr(vd, "fetch", refuse)
    r = executor.run_tool("video_download", {"url": "https://www.facebook.com/reel/123"}, confirmed=False)
    assert not r.success and r.error_type == "login_required"
    said = r.error_message
    assert "不會讀你瀏覽器裡的登入資料" in said and "下載影片" in said
    assert "browser_open_new_tab" in said and "https://www.facebook.com/reel/123" in said
    assert "file_wait_for_download" in said and "video_edit" in said
