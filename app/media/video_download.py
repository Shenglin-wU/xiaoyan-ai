"""A video from a link, so it can be cut like any file on the computer.

Owner, 2026-10-20 (comparing 小言 with Fika Clip, which turns a pasted YouTube link
into shorts): 「四項都做」. yt-dlp (public-domain licence) reads the page and fetches
the file; nothing is downloaded before the link has been read and its length known.
Sites such as YouTube keep the picture and the sound in two files - an H.264 picture
and an AAC sound are fetched and put into one MP4 with PyAV, stream copy, no ffmpeg
(小言 ships none). A live stream is refused, and so is anything longer than
MAX_SECONDS: a three-hour download is not what 「剪成短影音」 means.

The owner is told that only videos they may use should be cut; 小言 cannot tell who
owns a video.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

MAX_SECONDS = 2 * 3600
MAX_HEIGHT = 1080
_URL_RE = re.compile(r"https?://[^\s「」『』<>\"']+", re.I)


class DownloadError(Exception):
    """A link that could not become a file, said in plain Chinese. `login` marks a
    video that only a signed-in viewer can see."""

    def __init__(self, message: str, *, login: bool = False):
        super().__init__(message)
        self.login = login


# The site's own words for 「only for signed-in viewers」 (yt-dlp passes them on).
_LOGIN_WORDS = ("sign in", "log in", "login", "logged in", "private", "cookies",
                "registered users", "account", "authentication")


def link_in(text: str) -> Optional[str]:
    """The first web link in `text` (tracking parameters and all), or None."""
    m = _URL_RE.search(str(text or ""))
    return m.group(0).rstrip("，。、)）]") if m else None


def _checked(url: str) -> str:
    url = str(url or "").strip()
    found = link_in(url) or url
    parts = urlparse(found)
    if parts.scheme not in ("http", "https") or "." not in (parts.hostname or ""):
        raise DownloadError("這不是一個影片網址（要以 http 或 https 開頭）。")
    from app.agent import safety

    if safety._is_loopback_literal(parts.hostname or ""):
        raise DownloadError("這個網址指向這台電腦本身，不是網路上的影片。")
    return found


def _safe_name(title: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", str(title or "")).strip(" .")
    return (name[:60] or "下載的影片")


def _pick(formats: list) -> tuple[Optional[dict], Optional[dict]]:
    """(picture, sound) to fetch: the best H.264 MP4 picture up to 1080p and the best AAC
    sound; or (one file with both, None) when the site offers no separate pair."""
    def h(f):
        return int(f.get("height") or 0)

    pictures = [f for f in formats if f.get("ext") == "mp4" and str(f.get("vcodec") or "").startswith("avc1")
                and str(f.get("acodec") or "none") == "none" and 0 < h(f) <= MAX_HEIGHT
                and str(f.get("protocol") or "").startswith("http") and "drc" not in str(f.get("format_id"))]
    sounds = [f for f in formats if f.get("ext") == "m4a" and str(f.get("vcodec") or "none") == "none"
              and str(f.get("acodec") or "").startswith("mp4a")
              and str(f.get("protocol") or "").startswith("http") and "drc" not in str(f.get("format_id"))]
    # A direct file link reports no codecs at all (None): unknown counts as present.
    whole = [f for f in formats if f.get("ext") == "mp4" and f.get("vcodec") != "none"
             and f.get("acodec") != "none" and h(f) <= MAX_HEIGHT
             and str(f.get("protocol") or "http").startswith("http")]
    best_pic = max(pictures, key=lambda f: (h(f), f.get("tbr") or 0), default=None)
    best_sound = max(sounds, key=lambda f: f.get("abr") or f.get("tbr") or 0, default=None)
    best_whole = max(whole, key=lambda f: (h(f), f.get("tbr") or 0), default=None)
    if best_pic and best_sound and (best_whole is None or h(best_pic) > h(best_whole)):
        return best_pic, best_sound
    if best_whole:
        return best_whole, None
    return None, None


def _mux(picture: Path, sound: Path, out: Path) -> None:
    """One MP4 from a picture-only and a sound-only file, streams copied."""
    import av

    with av.open(str(picture)) as vin, av.open(str(sound)) as ain, av.open(str(out), "w") as dst:
        vs = next(s for s in vin.streams if s.type == "video")
        as_ = next(s for s in ain.streams if s.type == "audio")
        vo = dst.add_stream_from_template(vs)
        ao = dst.add_stream_from_template(as_)
        for src, stream, target in ((vin, vs, vo), (ain, as_, ao)):
            for packet in src.demux(stream):
                if packet.dts is None:
                    continue
                packet.stream = target
                dst.mux(packet)


def _remove_folder(work: Path) -> None:
    import time

    for _ in range(5):
        shutil.rmtree(work, ignore_errors=True)
        if not work.exists():
            return
        time.sleep(0.2)


def fetch(url: str, folder: Path, *, progress: Optional[Callable[[str], None]] = None,
          max_seconds: float = MAX_SECONDS, ydl_factory=None) -> dict:
    """Download the video at `url` into `folder` as one MP4. Returns {"path", "title",
    "seconds", "site", "height", "url"}; raises DownloadError with the reason."""
    url = _checked(url)
    if ydl_factory is None:
        try:
            import yt_dlp
        except ImportError as exc:
            raise DownloadError("下載影片的元件還沒裝好（yt-dlp），請重新開啟小言讓它補裝。") from exc
        ydl_factory = yt_dlp.YoutubeDL
    base = {"quiet": True, "no_warnings": True, "noplaylist": True, "fixup": "never",
            "socket_timeout": 30, "retries": 3}
    try:
        with ydl_factory({**base, "skip_download": True}) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001 - the site's own refusal, said plainly
        text = str(exc).lower()
        if any(w in text for w in _LOGIN_WORDS):
            raise DownloadError("這支影片要登入才看得到（或是私人影片）。", login=True) from exc
        raise DownloadError("這個網址讀不到影片（網址不對、影片被刪掉，或這個網站不支援）。") from exc
    if info.get("_type") == "playlist" or info.get("entries"):
        raise DownloadError("這是一個播放清單，請給我其中一支影片的網址。")
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise DownloadError("這是直播（或還沒開始的直播），等直播結束有錄影再給我。")
    seconds = float(info.get("duration") or 0.0)
    if seconds and seconds > max_seconds:
        raise DownloadError(f"這支影片有 {seconds / 60:.0f} 分鐘，太長了（最多 {max_seconds / 3600:.0f} 小時）。"
                            "可以先告訴我要哪一段。")
    picture, sound = _pick(info.get("formats") or [info])
    if picture is None:
        raise DownloadError("這支影片沒有我能直接用的 MP4 格式。")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="xiaoyan_dl_", dir=str(folder)))

    def hook(d):
        if progress and d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            if total:
                progress(f"下載影片 {min(100, int(done * 100 / total))}%")
            else:
                # No size announced: still reported, or such a download could not be
                # stopped at all (a stop reaches it through this report).
                progress(f"下載影片 {done // (1024 * 1024)} MB")

    failure = None
    try:
        got = []
        for fmt, stem in ((picture, "picture"), (sound, "sound")):
            if fmt is None:
                continue
            opts = {**base, "format": str(fmt.get("format_id") or "best"),
                    "outtmpl": str(work / f"{stem}.%(ext)s"),
                    "progress_hooks": [hook]}
            with ydl_factory(opts) as ydl:
                ydl.download([url])
            files = [p for p in work.iterdir() if p.stem == stem and p.suffix not in (".part", ".ytdl")]
            if not files:
                raise DownloadError("影片沒有下載完成（網路中斷或網站拒絕）。")
            got.append(files[0])
        from app.files.service import _versioned

        out = _versioned(folder / f"{_safe_name(info.get('title') or '')}.mp4")
        if len(got) == 2:
            if progress:
                progress("把畫面和聲音合成一個檔")
            _mux(got[0], got[1], out)
        else:
            shutil.move(str(got[0]), str(out))
    except BaseException as exc:  # noqa: BLE001 - raised again below, once the folder is gone
        failure = exc
    if failure is not None:
        # A stop arrives as an exception raised inside the downloader's progress report,
        # with its half-written file still open. The traceback keeps that file open, and
        # Windows does not remove an open file: 「picture.mp4.part」 stayed in the owner's
        # video folder. The frames are let go first.
        link = failure
        while link is not None:
            link.__traceback__ = None
            link = link.__context__
        import gc

        gc.collect()
    _remove_folder(work)
    if failure is not None:
        raise failure
    return {"path": str(out), "title": str(info.get("title") or ""), "seconds": seconds,
            "site": str(info.get("extractor_key") or info.get("extractor") or ""),
            "height": int(picture.get("height") or 0), "url": url}
