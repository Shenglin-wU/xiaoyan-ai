"""對話球語音輸出 — 順的微軟神經語音(edge-tts,跟網頁同款,需網路)優先,離線退回 Windows SAPI。

播放時設 is_speaking()=True,語音輸入(voice_native)會跳過 → 避免麥克風聽到小言自己講話
而自我觸發/回授。barge-in:新的一句會打斷上一句。
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import re
import hashlib
import shutil
from collections import deque
from difflib import SequenceMatcher
from concurrent.futures import ThreadPoolExecutor, Future

from app.voice import speech_chunker

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA = os.environ.get("XIAOYAN_DATA_ROOT") or os.path.join(os.path.dirname(os.path.dirname(_HERE)), "runtime")
_CERT = os.path.join(_DATA, "win-ca-bundle.pem")
_VOICE = "zh-TW-HsiaoChenNeural"          # 台灣女聲神經語音(順);男聲可用 zh-TW-YunJheNeural
_RATE = "+15%"                             # 口語回覆更即時,仍維持自然度
_CACHE_MAX_CHARS = 42                       # 短回覆才快取；長內容仍即時合成
# Keep the neural voice first. If its network synthesis or playback fails,
# use the OS voice instead of leaving the user with a completely silent reply.
_ALLOW_SAPI_FALLBACK = os.environ.get("XIAOYAN_ALLOW_SAPI_FALLBACK", "1").lower() in {
    "1", "true", "yes", "on"}

_speaking = threading.Event()
_enabled = threading.Event()
_enabled.set()
_gen = {"n": 0}                            # 代數:新的一句讓舊的失效(barge-in)
_say_proc = {"p": None}                    # current OS playback process (for barge-in stop)
_start_callbacks: dict[int, object] = {}
_completion_callbacks: dict[int, tuple[object | None, object | None]] = {}
_speech_history = deque(maxlen=8)
_speech_history_lock = threading.Lock()
_ECHO_HISTORY_S = float(os.environ.get("XIAOYAN_TTS_ECHO_HISTORY_S", "20.0"))
_echo_tail_until = 0.0
_speech_started_monotonic = 0.0
_echo_state_lock = threading.Lock()


def set_enabled(enabled: bool) -> None:
    """Global output gate for all orb speech.

    The UI can keep microphone listening on while disabling Xiaoyan's spoken
    replies. This gate also covers direct calls from voice_native.py.
    """
    if enabled:
        _enabled.set()
    else:
        _enabled.clear()
        stop()


def is_enabled() -> bool:
    return _enabled.is_set()


def is_speaking() -> bool:
    return _speaking.is_set() or bool(_chain)


# ── speaking after what is already being said ──────────────────────────────
# A reply now starts with its first sentence while the rest is still being written,
# and the rest follows. speak() cuts off whatever is playing (that is what barge-in
# and a new reply need), so the rest would have cut the first sentence short. Chained
# speech waits its turn in order; a stop() (the owner talking over it) or an ordinary
# speak() for something new drops whatever is still waiting.
_chain: deque = deque()
_chain_lock = threading.Lock()
_chain_state = {"running": False, "era": 0}


def speak_after(text: str, on_started=None, on_completed=None, on_failed=None) -> bool:
    """Say `text` once what is being said now (and anything queued before it) is done."""
    text = _prepare_speech_text(text)
    if not text or not _enabled.is_set():
        return False
    with _chain_lock:
        _chain.append((text, on_started, on_completed, on_failed, _chain_state["era"]))
        if not _chain_state["running"]:
            _chain_state["running"] = True
            threading.Thread(target=_chain_worker, daemon=True).start()
    return True


def _drop_chain() -> None:
    with _chain_lock:
        _chain_state["era"] += 1
        dropped = list(_chain)
        _chain.clear()
    for _text, _started, _completed, failed, _era in dropped:
        if failed is not None:
            try:
                failed()
            except Exception:  # noqa: BLE001
                pass


def _chain_worker() -> None:
    while True:
        with _chain_lock:
            if not _chain:
                _chain_state["running"] = False
                return
            text, on_started, on_completed, on_failed, era = _chain.popleft()
        while _speaking.is_set() and era == _chain_state["era"]:
            time.sleep(0.03)
        if era != _chain_state["era"]:
            if on_failed is not None:
                try:
                    on_failed()
                except Exception:  # noqa: BLE001
                    pass
            continue
        finished = threading.Event()

        def done(callback=on_completed):
            finished.set()
            if callback is not None:
                callback()

        def broke(callback=on_failed):
            finished.set()
            if callback is not None:
                callback()

        if not _speak_now(text, on_started, done, broke):
            finished.set()
        # Hold the queue until this one has been said (or was cut off).
        finished.wait(timeout=180.0)


_activity_listeners: list = []
_remote_echo = {"fn": None}


def add_activity_listener(fn) -> None:
    """fn(speaking: bool) on every start and end of playback."""
    _activity_listeners.append(fn)


def set_remote_echo_check(fn) -> None:
    """fn(text) -> bool: whether another process (the server) just said `text`."""
    _remote_echo["fn"] = fn


def _tell_listeners(speaking: bool) -> None:
    for fn in list(_activity_listeners):
        try:
            fn(speaking)
        except Exception:  # noqa: BLE001 - a listener never breaks playback
            pass


def _mark_playback_started() -> None:
    global _speech_started_monotonic, _echo_tail_until
    with _echo_state_lock:
        _speech_started_monotonic = time.monotonic()
        _echo_tail_until = 0.0
    _tell_listeners(True)


def _mark_playback_ended(*, suppress_echo_tail: bool = True) -> None:
    global _speech_started_monotonic, _echo_tail_until
    now = time.monotonic()
    with _echo_state_lock:
        had_playback = bool(_speech_started_monotonic)
        duration = max(0.0, now - _speech_started_monotonic) if had_playback else 0.0
        tail = (
            min(1.4, max(0.35, duration * 0.08))
            if suppress_echo_tail and had_playback else 0.0
        )
        _echo_tail_until = now + tail
        _speech_started_monotonic = 0.0
    if had_playback:
        _tell_listeners(False)


def echo_guard_remaining(now: float | None = None) -> float:
    current = time.monotonic() if now is None else float(now)
    with _echo_state_lock:
        remaining = _echo_tail_until - current
    return round(max(0.0, remaining), 3)


def echo_guard_active() -> bool:
    return is_speaking() or echo_guard_remaining() > 0.0


def _echo_key(text: str) -> str:
    return re.sub(r"[\W_]+", "", (text or "").casefold(), flags=re.UNICODE)


def _remember_speech(text: str) -> None:
    key = _echo_key(text)
    if not key:
        return
    now = time.monotonic()
    with _speech_history_lock:
        _speech_history.append((now, key))


def is_recent_echo(transcript: str, *, now: float | None = None,
                   window_s: float = _ECHO_HISTORY_S) -> bool:
    """Return True when a transcript closely matches Xiaoyan's recent TTS.

    Laptop speakers can re-enter the built-in microphone after playback has
    technically stopped.  This text-level guard is the final safety boundary:
    acoustic barge-in can still work, but a recognizer may not turn Xiaoyan's
    own acknowledgement or reply into another user command.
    """
    heard = _echo_key(transcript)
    if len(heard) < 3:
        return False
    remote = _remote_echo["fn"]
    if remote is not None:
        try:
            if remote(transcript):
                return True
        except Exception:  # noqa: BLE001 - the server unreachable: judge on our own speech
            pass
    current = time.monotonic() if now is None else float(now)
    with _speech_history_lock:
        recent = [
            key for stamp, key in _speech_history
            if 0.0 <= current - stamp <= max(0.0, float(window_s))
        ]
    for spoken in recent:
        if len(heard) >= 4 and (heard in spoken or spoken in heard):
            return True
        if min(len(heard), len(spoken)) >= 5:
            ratio = SequenceMatcher(None, heard, spoken, autojunk=False).ratio()
            if ratio >= 0.72:
                return True
    return False


def speak(text: str, on_started=None, on_completed=None, on_failed=None, *,
          after_current: bool = False) -> bool:
    if after_current:
        return speak_after(text, on_started, on_completed, on_failed)
    # Something new to say: anything still waiting from before is no longer wanted.
    if _chain:
        _drop_chain()
    return _speak_now(_prepare_speech_text(text), on_started, on_completed, on_failed)


def _speak_now(text: str, on_started=None, on_completed=None, on_failed=None) -> bool:
    if not text or not _enabled.is_set():
        return False
    _gen["n"] += 1
    g = _gen["n"]
    _remember_speech(text)
    # Mark the output path busy before the synthesis thread starts.  Without
    # this, the microphone has a race window where queued TTS is already being
    # generated but capture still believes Xiaoyan is silent.
    _speaking.set()
    _mark_playback_started()
    if on_started is not None:
        _start_callbacks[g] = on_started
    if on_completed is not None or on_failed is not None:
        _completion_callbacks[g] = (on_completed, on_failed)
    threading.Thread(target=_thread_worker, args=(text, g), daemon=True).start()
    return True


_stops = {"n": 0}


def stops_so_far() -> int:
    """How many times speech has been stopped. A reply that was queued and never began
    because someone stopped it has not failed to speak: whoever times the start asks."""
    return _stops["n"]


def stop(*, suppress_echo_tail: bool = True):
    """立刻停止講話(被插話打斷時用)。"""
    _drop_chain()                          # 排隊中的下一句也不要了
    _gen["n"] += 1                         # 讓進行中的播放失效
    _stops["n"] += 1
    try:
        import sounddevice as sd
        sd.stop()
    except Exception:  # noqa: BLE001
        pass
    p = _say_proc.get("p")                 # macOS:中止進行中的 say 行程
    if p is not None:
        try:
            p.terminate()
        except Exception:  # noqa: BLE001
            pass
    _mark_playback_ended(suppress_echo_tail=suppress_echo_tail)
    _speaking.clear()


def _thread_worker(text, g):
    """Own the queue-time speaking flag even when the worker is replaced in tests."""
    ok = False
    try:
        ok = bool(_worker(text, g))
    finally:
        # A superseded worker can return before _worker reaches its inner
        # cleanup block. Remove its callback at the outer ownership boundary.
        _start_callbacks.pop(g, None)
        callbacks = _completion_callbacks.pop(g, (None, None))
        callback = callbacks[0] if ok and g == _gen["n"] else callbacks[1]
        if callback is not None:
            try:
                callback()
            except Exception:  # noqa: BLE001
                pass
        if g == _gen["n"]:
            _mark_playback_ended(suppress_echo_tail=True)
            _speaking.clear()


def _worker(text, g):
    try:
        import sounddevice as sd
        sd.stop()                          # 打斷上一句
    except Exception:  # noqa: BLE001
        pass
    if g != _gen["n"]:
        return False
    chunks = _chunks(text)
    ok_any = False
    _speaking.set()
    try:
        ok_any = _speak_chunks(chunks, g)
    finally:
        _start_callbacks.pop(g, None)
        # An older superseded worker must not clear the flag owned by the
        # newest speech generation.
        if g == _gen["n"]:
            _speaking.clear()
    return ok_any


def _notify_started(g: int) -> None:
    callback = _start_callbacks.pop(g, None)
    if callback is None:
        return
    try:
        callback()
    except Exception:  # noqa: BLE001
        pass


def _speak_chunks(chunks: list[str], g: int) -> bool:
    if _using_default_edge() and len(chunks) > 1:
        return _speak_chunks_prefetched(chunks, g)

    ok_any = False
    for chunk in chunks:
        ok = _speak_one_chunk(chunk, g)
        ok_any = ok_any or ok
    return ok_any


def _using_default_edge() -> bool:
    return getattr(_edge, "__module__", "") == __name__ and getattr(_edge, "__name__", "") == "_edge"


def _speak_one_chunk(chunk: str, g: int) -> bool:
    if g != _gen["n"]:
        return False
    ok = _edge(chunk, g)
    if not ok and g == _gen["n"] and not _edge_resting():
        ok = _edge(chunk, g)        # transient network/player failure
    if not ok and g == _gen["n"]:
        # No network voice: the offline neural one when its model is installed, before
        # the robotic Windows voice (app/voice/tts/sherpa_melo.py).
        ok = _offline_neural(chunk, g)
    if not ok and _ALLOW_SAPI_FALLBACK and g == _gen["n"]:
        if sys.platform == "darwin":
            _say(chunk, g)
        else:
            _sapi(chunk, g)
        ok = True
    # Do not break on a single failed chunk: keep reading the rest of the
    # response instead of stopping after the first short segment.
    return ok


def _speak_chunks_prefetched(chunks: list[str], g: int) -> bool:
    """Synthesize the next segment while the current segment is playing.

    This keeps the high-quality edge voice but removes the most noticeable gap in
    long replies: synth(chunk N+1) no longer waits for playback(chunk N) to end.
    """
    pending: dict[int, Future] = {}
    ok_any = False

    def submit(pool: ThreadPoolExecutor, idx: int) -> None:
        pending[idx] = pool.submit(_synth_edge_file, chunks[idx])

    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="xiaoyan-tts") as pool:
        submit(pool, 0)
        if len(chunks) > 1:
            submit(pool, 1)

        try:
            for idx, chunk in enumerate(chunks):
                if g != _gen["n"]:
                    return ok_any
                fut = pending.pop(idx)
                path = fut.result()
                next_idx = idx + 2
                if next_idx < len(chunks):
                    submit(pool, next_idx)
                ok = False
                if path:
                    ok = _play_audio_file(path, g)
                if not ok and g == _gen["n"]:
                    ok = _speak_one_chunk(chunk, g)
                ok_any = ok_any or ok
        finally:
            _cleanup_pending_audio(pending)
    return ok_any


def _cleanup_pending_audio(pending: dict[int, Future]) -> None:
    for fut in pending.values():
        if not fut.done():
            fut.cancel()
            continue
        try:
            path = fut.result()
        except Exception:  # noqa: BLE001
            continue
        _remove_file(path)


def _chunks(text: str) -> list[str]:
    chunks = speech_chunker.chunk(text)
    return chunks or ([text.strip()] if (text or "").strip() else [])


_MD_LINK = re.compile(r"\[([^\]]{1,80})\]\(https?://[^)]+\)")
_URL = re.compile(r"https?://\S+")


_PRUNED = False


def _cache_dir() -> str:
    global _PRUNED
    path = os.path.join(_DATA, "tts_cache")
    os.makedirs(path, exist_ok=True)
    if not _PRUNED:
        _PRUNED = True
        _prune_cache(path)
    return path


def _prune_cache(path: str, keep: int = 500, max_age_days: int = 30) -> None:
    """Short replies are cached and replies with times or numbers are nearly always
    unique, so the folder only grew. Once per run: anything older than a month goes,
    then all but the newest `keep`."""
    import time as _time

    try:
        files = [os.path.join(path, n) for n in os.listdir(path) if n.endswith(".mp3")]
        files.sort(key=lambda f: os.path.getmtime(f), reverse=True)
        cutoff = _time.time() - max_age_days * 86400
        for i, f in enumerate(files):
            if i >= keep or os.path.getmtime(f) < cutoff:
                _remove_file(f)
    except Exception:  # noqa: BLE001 - tidying never stops a reply from being spoken
        pass


def _cache_key(text: str) -> str:
    raw = f"{_VOICE}|{_RATE}|{text}".encode("utf-8", errors="ignore")
    return hashlib.sha256(raw).hexdigest()[:24]


def _cache_path(text: str) -> str:
    return os.path.join(_cache_dir(), _cache_key(text) + ".mp3")


def _cacheable(text: str) -> bool:
    return 0 < len((text or "").strip()) <= _CACHE_MAX_CHARS


# Emoji stay on screen but are not read: the neural voice said 「微笑的臉」 aloud.
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U0001F1E6-\U0001F1FF\u2600-\u27BF\u2B00-\u2BFF"
    "\uFE0E\uFE0F\u200D\u20E3]+")


def _prepare_speech_text(text: str) -> str:
    """Final guard before TTS: never read raw URLs or emoji aloud.

    The response layer should already provide speakable text, but direct calls and
    future features may pass display text here. Keep this as a last safety net.
    """
    out = (text or "").strip()
    if not out:
        return ""
    out = _MD_LINK.sub(r"\1", out)
    out = _URL.sub("連結已放在畫面上", out)
    out = _EMOJI.sub("", out)
    out = re.sub(r"\s+", " ", out).strip()
    return out


# When the neural voice keeps failing, stop asking it for a while. On 2026-10-14 the
# service began refusing edge-tts 7.2.8 (HTTP 403): every sentence of a reply tried it
# up to four times before the Windows voice spoke, so a long reply came out late and
# patchy - the owner heard 「沒有唸給我聽」. Two failures in a row -> the Windows voice
# for 10 minutes; one success clears it. Cached phrases still play.
_EDGE_BREAK = {"fails": 0, "until": 0.0}
_EDGE_BREAK_AFTER = 2
_EDGE_BREAK_SECONDS = 600.0


def _edge_resting(now: float | None = None) -> bool:
    return (now if now is not None else time.time()) < _EDGE_BREAK["until"]


def _edge_result(ok: bool, now: float | None = None) -> None:
    if ok:
        _EDGE_BREAK.update(fails=0, until=0.0)
        return
    _EDGE_BREAK["fails"] += 1
    if _EDGE_BREAK["fails"] >= _EDGE_BREAK_AFTER:
        _EDGE_BREAK.update(fails=0, until=(now if now is not None else time.time())
                           + _EDGE_BREAK_SECONDS)


def _synth_edge_file(text: str) -> str | None:
    """Use Microsoft neural TTS and return a temp MP3 path."""
    try:
        import asyncio
        import edge_tts

        if _CERT and os.path.exists(_CERT):
            for k in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
                os.environ.setdefault(k, _CERT)
        cache_path = _cache_path(text) if _cacheable(text) else ""
        if cache_path and os.path.exists(cache_path) and os.path.getsize(cache_path) > 0:
            return cache_path
        if _edge_resting():
            return None

        async def synth():
            fd, path = tempfile.mkstemp(prefix="xiaoyan-tts-", suffix=".mp3",
                                        dir=_cache_dir())
            os.close(fd)
            try:
                await edge_tts.Communicate(text, _VOICE, rate=_RATE).save(path)
            except BaseException:
                # Offline / TLS blocked: the empty temp file stayed in tts_cache for
                # every reply that could not be spoken.
                _remove_file(path)
                raise
            return path

        try:
            mp3_path = asyncio.run(synth())
        except Exception:  # noqa: BLE001
            _edge_result(False)
            raise
        if not os.path.exists(mp3_path) or os.path.getsize(mp3_path) <= 0:
            _remove_file(mp3_path)
            _edge_result(False)
            return None
        _edge_result(True)
        if cache_path:
            try:
                os.replace(mp3_path, cache_path)
                return cache_path
            except Exception:  # noqa: BLE001
                try:
                    shutil.copyfile(mp3_path, cache_path)
                except Exception:  # noqa: BLE001
                    pass
        return mp3_path
    except Exception:  # noqa: BLE001
        return None


def _is_cached_audio(path: str | None) -> bool:
    if not path:
        return False
    try:
        base = os.path.abspath(_cache_dir())
        p = os.path.abspath(path)
        key = _cache_key_from_path(p)
        return os.path.dirname(p) == base and bool(re.fullmatch(r"[0-9a-f]{24}", key))
    except Exception:  # noqa: BLE001
        return False


def _cache_key_from_path(path: str) -> str:
    name = os.path.basename(path or "")
    return name[:-4] if name.lower().endswith(".mp3") else name


def _mci(command: str) -> tuple[int, str]:
    import ctypes

    out = ctypes.create_unicode_buffer(128)
    err = ctypes.windll.winmm.mciSendStringW(command, out, len(out) - 1, 0)
    return int(err), out.value


def _play_mci(mp3_path: str, g: int) -> bool | None:
    """Play an MP3 inside this process through Windows MCI.

    Every reply used to start a new PowerShell that loaded PresentationCore before
    making a sound - about a second per chunk on the owner's machine, and the
    「started」 time was taken at process launch, so even that second was not
    measured. MCI ships with Windows: no process, no extra package, and 「started」 is
    taken after play is accepted. None means MCI is unavailable here; the caller then
    uses the old player.
    """
    alias = f"xiaoyan_tts_{g}_{threading.get_ident()}"
    try:
        err, _ = _mci(f'open "{mp3_path}" type mpegvideo alias {alias}')
    except Exception:  # noqa: BLE001 - no winmm (not Windows): use the other player
        return None
    if err:
        return None
    try:
        err, _ = _mci(f"play {alias}")
        if err:
            return None
        _notify_started(g)
        _mci(f"set {alias} time format milliseconds")
        err, length = _mci(f"status {alias} length")
        length_s = int(length) / 1000 if not err and length.isdigit() else 120.0
        deadline = time.monotonic() + length_s + 2.0
        while g == _gen["n"] and time.monotonic() < deadline:
            err, mode = _mci(f"status {alias} mode")
            if err or mode == "stopped":
                break
            time.sleep(0.05)
        return True
    finally:
        _mci(f"close {alias}")


def _play_audio_file(mp3_path: str | None, g: int) -> bool:
    if not mp3_path:
        return False
    if g != _gen["n"]:
        _remove_file(mp3_path)
        return True
    if sys.platform == "win32":
        try:
            played = _play_mci(mp3_path, g)
        except Exception:  # noqa: BLE001
            played = None
        if played is not None:
            if not _is_cached_audio(mp3_path):
                _remove_file(mp3_path)
            return played
    try:
        import subprocess
        if sys.platform == "darwin":
            args = ["afplay", mp3_path]
        else:
            safe_mp3_path = mp3_path.replace("'", "''")
            ps = (
                "Add-Type -AssemblyName PresentationCore;"
                f"$p='{safe_mp3_path}';"
                "$m=New-Object System.Windows.Media.MediaPlayer;"
                "$m.Open([System.Uri]::new($p));"
                "$m.Play();"
                "while(-not $m.NaturalDuration.HasTimeSpan){Start-Sleep -Milliseconds 50};"
                "$ms=[Math]::Max(200,[int]$m.NaturalDuration.TimeSpan.TotalMilliseconds+150);"
                "Start-Sleep -Milliseconds $ms;"
                "$m.Stop();$m.Close()"
            )
            args = ["powershell", "-NoProfile", "-Command", ps]

        try:
            flags = 0x08000000 if sys.platform == "win32" else 0
            p = subprocess.Popen(args, creationflags=flags)
            _say_proc["p"] = p
            _notify_started(g)
            while p.poll() is None:
                if g != _gen["n"]:
                    p.terminate()
                    break
                time.sleep(0.1)
        finally:
            _say_proc["p"] = None
            if not _is_cached_audio(mp3_path):
                _remove_file(mp3_path)
        return True
    except Exception:  # noqa: BLE001
        if not _is_cached_audio(mp3_path):
            _remove_file(mp3_path)
        return False


def _remove_file(path: str | None) -> None:
    if not path:
        return
    try:
        os.remove(path)
    except Exception:  # noqa: BLE001
        pass


def _edge(text, g) -> bool:
    """Use Microsoft neural TTS and play the MP3 with Windows/macOS built-ins.

    The previous path decoded MP3 through av+sounddevice, so a fresh laptop without
    the optional voice engine fell back to Windows SAPI and sounded robotic. This
    keeps the high-quality voice independent from microphone/STT packages.
    """
    return _play_audio_file(_synth_edge_file(text), g)


_COMMON_PHRASES = (
    "收到，我來處理。",
    "收到，我現在查資料，結果會放在畫面上。",
    "收到，我現在查天氣，結果會放在畫面上。",
    "收到，我現在幫您截圖。",
    "收到，我先停止目前動作。",
    "收到，我現在整理檔案，完成後放在對話裡。",
    "收到，我現在操作電腦，需要確認會先問你。",
    "好的，我現在幫您打開YouTube。",
    "好的，我現在幫您播放音樂。",
    "我在，請說。",
    "好的，待機。叫我名字我才會醒。",
    "沒聽清楚，請再說一次。",
)


def prewarm_common_phrases(extra_phrases: tuple[str, ...] | list[str] | None = None) -> None:
    """Best-effort background warmup for the most common first spoken replies."""
    if not _enabled.is_set():
        return
    phrases = list(_COMMON_PHRASES)
    for phrase in extra_phrases or ():
        p = (phrase or "").strip()
        if p and p not in phrases:
            phrases.append(p)
    for phrase in phrases:
        if not _enabled.is_set():
            return
        try:
            _synth_edge_file(phrase)
        except Exception:  # noqa: BLE001
            return


def _say(text, g):
    """macOS 離線語音:系統內建 `say`,直接播放。barge-in 時由 stop() terminate。"""
    import subprocess
    if g != _gen["n"]:
        return
    try:
        p = subprocess.Popen(["say", text])
        _say_proc["p"] = p
        _notify_started(g)
        p.wait()
    except Exception:  # noqa: BLE001
        pass
    finally:
        _say_proc["p"] = None


def _offline_neural(text, g) -> bool:
    try:
        from app.voice.tts import sherpa_melo

        if not sherpa_melo.available():
            return False
        return _play_audio_file(sherpa_melo.synthesize(text), g)
    except Exception:  # noqa: BLE001 - the Windows voice is next
        return False


def _sapi(text, g):
    import base64
    import subprocess
    if g != _gen["n"]:
        return
    b64 = base64.b64encode(text.encode("utf-8")).decode()
    ps = ("Add-Type -AssemblyName System.Speech;"
          "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
          "$v=$s.GetInstalledVoices()|?{$_.VoiceInfo.Culture.Name -like 'zh*'}|select -First 1;"
          "if($v){$s.SelectVoice($v.VoiceInfo.Name)};"
          f"$t=[System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}'));$s.Speak($t)")
    try:
        _notify_started(g)
        subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       creationflags=0x08000000, timeout=60)
    except Exception:  # noqa: BLE001
        pass
