"""Recording the screen, and the air outside.

screen_record: 「幫我錄螢幕 10 秒」 was answered with the Xbox Game Bar shortcut - work
handed back. The whole desktop is captured through Windows' own GDI grab (PyAV's
gdigrab, the FFmpeg in the media stack) and written as an MP4; no sound. It runs for
the asked seconds (at most 10 minutes) and stops early on 停.

air_quality: Taiwan's official station data needs a registered key, so this reads
Open-Meteo's air-quality model for the place (no key) and SAYS it is a model
estimate, pointing to the Ministry of Environment for station readings.
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_MAX_SECONDS = 600


def _available() -> bool:
    try:
        import av

        return "gdigrab" in av.formats_available
    except Exception:  # noqa: BLE001
        return False


# A recording longer than this runs on its own and says when it is done. 「幫我錄製30秒，
# 但是我需要語音控制你」: the turn sat inside the recording, so the owner's next words
# interrupted it and the recording stopped (owner's log, 2026-11-05).
SHORT_IN_TURN_S = 5
_REC: dict = {}


# The microphone is recorded with the screen (owner, 2026-11-05: 「我要他會錄影錄桌面，
# 然後也可以錄到使用者下的指令」): what the owner says to 小言 is in the film.
_MIC_RATE = 48000


class _Mic:
    """The default microphone, collected while the screen records; nothing when there is
    no microphone or no sound library (the film is then said to have no sound)."""

    def __init__(self) -> None:
        self.chunks: list = []
        self.stream = None
        try:
            import sounddevice as sd

            self.stream = sd.InputStream(samplerate=_MIC_RATE, channels=1, dtype="float32",
                                         callback=lambda data, frames, t, status: self.chunks.append(data.copy()))
            self.stream.start()
        except Exception:  # noqa: BLE001 - no microphone: a silent film, said so
            self.stream = None

    def stop(self):
        import numpy as np

        if self.stream is None:
            return None
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:  # noqa: BLE001
            pass
        if not self.chunks:
            return None
        return np.concatenate(self.chunks).reshape(-1)


def _join_sound(video_only: Path, sound, target: Path) -> bool:
    """The silent film and the microphone's sound, into one MP4 (picture copied as is)."""
    import av
    import numpy as np

    try:
        with av.open(str(video_only)) as src, av.open(str(target), "w") as out:
            vin = src.streams.video[0]
            vout = out.add_stream_from_template(vin)
            aout = out.add_stream("aac", rate=_MIC_RATE)
            aout.layout = "mono"
            for packet in src.demux(vin):
                if packet.dts is None:
                    continue
                packet.stream = vout
                out.mux(packet)
            pcm = np.clip(sound, -1.0, 1.0).astype(np.float32)
            step = 1024
            for i in range(0, len(pcm), step):
                frame = av.AudioFrame.from_ndarray(pcm[i:i + step].reshape(1, -1), format="flt", layout="mono")
                frame.sample_rate = _MIC_RATE
                frame.pts = i
                for packet in aout.encode(frame):
                    out.mux(packet)
            for packet in aout.encode(None):
                out.mux(packet)
        return True
    except Exception:  # noqa: BLE001 - the silent film is kept instead
        return False


def _capture(seconds: int, target: Path, stop, state: dict) -> None:
    import av

    fps = 12
    try:
        grab = av.open("desktop", format="gdigrab", options={"framerate": str(fps), "draw_mouse": "1"})
    except Exception as e:  # noqa: BLE001
        state["error"] = f"沒辦法擷取螢幕畫面（{type(e).__name__}）。"
        return
    src = grab.streams.video[0]
    w, h = src.codec_context.width, src.codec_context.height
    scale = min(1.0, 1920 / max(1, w))
    ow, oh = int(w * scale) // 2 * 2, int(h * scale) // 2 * 2
    video_only = target.with_name(target.stem + ".video.mp4")
    out = av.open(str(video_only), "w")
    mic = _Mic() if state.get("with_sound", True) else None
    stream = out.add_stream("libx264", rate=fps)
    stream.width, stream.height, stream.pix_fmt = ow, oh, "yuv420p"
    stream.options = {"crf": "28", "preset": "veryfast"}
    started = time.monotonic()
    try:
        for frame in grab.decode(video=0):
            if time.monotonic() - started >= seconds:
                break
            if stop.is_set():
                state["stopped"] = True
                break
            image = frame.reformat(width=ow, height=oh, format="yuv420p")
            image.pts = state["frames"]
            for packet in stream.encode(image):
                out.mux(packet)
            state["frames"] += 1
        for packet in stream.encode():
            out.mux(packet)
    finally:
        out.close()
        grab.close()
        state["fps"] = fps
        sound = mic.stop() if mic is not None else None
        state["sound"] = False
        if sound is not None and len(sound) > _MIC_RATE // 2 and _join_sound(video_only, sound, target):
            state["sound"] = True
            video_only.unlink(missing_ok=True)
        else:
            try:
                video_only.replace(target)
            except OSError:
                pass


def _result(state: dict) -> ToolResult:
    target, frames = state["target"], state["frames"]
    if state.get("error"):
        return results.fail("capture_unavailable", state["error"])
    length = frames / state.get("fps", 12)
    ok = target.exists() and target.stat().st_size > 0 and frames > 0
    from app.files import protected_folders as _pf

    note = _pf.note_for(target)
    head = "已停止錄影" if state.get("stopped") else "錄好了"
    return ToolResult(success=ok, executed=True, verified=ok,
                      summary=(f"{head}：{target.name}（約 {length:.0f} 秒，"
                               + ("有錄到麥克風的聲音" if state.get("sound") else "沒有聲音") + f"），存在 {target.parent}"
                               + (f"。{note}" if note else "")) if ok else "錄影沒有成功。",
                      data={"local_path": str(target), "mime_type": "video/mp4", "seconds": round(length, 1),
                            "frames": frames, "with_sound": bool(state.get("sound"))},
                      verification_evidence=[f"frames:{frames}"] if ok else [])


def _tell_when_done(state: dict, conversation_id: str) -> None:
    res = _result(state)
    title = "螢幕錄影完成" if res.success else "螢幕錄影沒有成功"
    try:
        from app.runtime import notifications

        notifications.add("app", title, res.summary, conversation_id=conversation_id)
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.orb import voice_out
        from app.voice import runtime as voice_runtime

        if voice_runtime.server_may_speak():
            voice_runtime.wait_until_owner_is_quiet()
            voice_out.speak(("錄好了，影片存在影片資料夾的小言作品裡。" if res.success
                             else "螢幕錄影沒有成功。"), after_current=True)
    except Exception:  # noqa: BLE001 - the notice stands even when nothing speaks
        pass


def recording() -> bool:
    t = _REC.get("thread")
    return bool(t and t.is_alive())


def _record(payload: dict) -> ToolResult:
    import threading

    from app.agent import progress_bus
    from app.files import known_folders, protected_folders

    if str(payload.get("action") or "") == "stop":
        if not recording():
            return results.fail("not_recording", "現在沒有在錄影。")
        _REC["stop"].set()
        _REC["thread"].join(timeout=8)
        _REC["state"]["told"] = True
        return _result(_REC["state"])
    if recording():
        state = _REC["state"]
        return results.fail("already_recording",
                            f"已經在錄了（{state['target'].name}）；要停的話說「停止錄影」。")
    seconds = max(2, min(_MAX_SECONDS, int(payload.get("seconds") or 30)))
    folder = known_folders.real("Videos") / "小言作品"
    target = protected_folders.place(folder / f"螢幕錄影_{datetime.now():%Y%m%d_%H%M%S}.mp4")
    target.parent.mkdir(parents=True, exist_ok=True)
    stop = threading.Event()
    state = {"target": target, "frames": 0, "told": False}
    from app.agent import cancellation

    conversation_id = str(payload.get("conversation_id") or cancellation.active() or "")

    def run() -> None:
        _capture(seconds, target, stop, state)
        if not state.get("told"):
            state["told"] = True
            if state.get("background"):
                _tell_when_done(state, conversation_id)

    short = seconds <= SHORT_IN_TURN_S
    state["background"] = not short
    thread = threading.Thread(target=run, name="xiaoyan-screen-record", daemon=True)
    _REC.update(thread=thread, stop=stop, state=state)
    thread.start()
    if short:
        thread.join(timeout=seconds + 6)
        state["told"] = True
        return _result(state)
    # A longer one answers as soon as the first frames are in: the owner can talk while
    # it records, and a word said now no longer cuts it short.
    waited = 0.0
    while state["frames"] == 0 and not state.get("error") and thread.is_alive() and waited < 4.0:
        time.sleep(0.2)
        waited += 0.2
    if state["frames"] == 0:
        stop.set()
        state["told"] = True
        return results.fail("capture_unavailable", state.get("error") or "沒辦法擷取螢幕畫面。")
    progress_bus.report("錄影中…")
    return ToolResult(success=True, executed=True, verified=True,
                      summary=(f"開始錄影了，會錄 {seconds} 秒（連你說的話一起錄），錄的時候你可以照常跟我說話、下指令；"
                               "錄完我會通知你檔案在哪。要提早停就說「停止錄影」。"),
                      data={"recording": True, "seconds": seconds, "file_name": target.name},
                      verification_evidence=[f"frames:{state['frames']}"])


_LEVELS = ((50, "良好"), (100, "普通"), (150, "對敏感族群不健康"), (200, "對所有族群不健康"),
           (300, "非常不健康"), (10 ** 6, "危害"))


def _air(payload: dict) -> ToolResult:
    import httpx

    from app.research import weather

    place = str(payload.get("place") or "").strip()
    if not place:
        from app.db import database

        place = str(database.get_setting("user_default_region", "") or "").strip()
    if not place:
        return results.fail("missing_place", "要看哪裡的空氣品質？")
    loc = weather.resolve_location(place)
    if not loc:
        return results.fail("location_not_found", f"找不到「{place}」這個地方。")
    try:
        data = httpx.get("https://air-quality-api.open-meteo.com/v1/air-quality",
                         params={"latitude": loc["latitude"], "longitude": loc["longitude"],
                                 "current": "us_aqi,pm2_5,pm10,ozone", "timezone": "Asia/Taipei"},
                         timeout=20).json()
    except Exception as e:  # noqa: BLE001
        return results.fail("air_unavailable", f"現在讀不到空氣品質資料（{type(e).__name__}）。")
    cur = data.get("current") or {}
    aqi = cur.get("us_aqi")
    if aqi is None:
        return results.fail("air_unavailable", "空氣品質資料暫時拿不到。")
    level = next(word for top, word in _LEVELS if aqi <= top)
    name = loc.get("name") or place
    return results.ok(
        f"{name} 目前空氣品質指數約 {aqi:.0f}（{level}），PM2.5 約 {cur.get('pm2_5', 0):.0f} μg/m³。"
        "這是 Open-Meteo 的模型估計值；環境部測站的實測數值以「環境即時通」或 airtw.moenv.gov.tw 為準。",
        {"place": name, "aqi": aqi, "level": level, "pm2_5": cur.get("pm2_5"), "pm10": cur.get("pm10"),
         "time": cur.get("time"), "source": "open-meteo air-quality model"},
        executed=True, verified=True, verification_evidence=["air_quality_read"])


for _spec in (
    ToolSpec(
        name="screen_record", capability_category="system",
        description="錄下整個螢幕畫面存成 MP4，連麥克風的聲音（使用者說的話）一起錄：seconds 錄幾秒（預設 30，最多 600）。"
                    "超過幾秒的錄影在背景錄，錄的時候使用者可以照常下指令，錄完會通知；"
                    "使用者說「停止錄影／結束錄製」時用 action=stop。"
                    "存到「影片\\小言作品」。",
        parameters_schema={"type": "object", "properties": {
            "action": {"type": "string", "enum": ["start", "stop"], "description": "start 開始錄（預設）；stop 停止正在錄的"},
            "seconds": {"type": "integer", "description": "要錄幾秒"}}},
        handler=_record, capability=_available,
        payload_mapper=lambda a: {"seconds": a.get("seconds"), "action": a.get("action") or "start"},
        risk_level="low", state=STABLE, has_integration_test=True, domain="system",
    ),
    ToolSpec(
        name="air_quality", capability_category="research",
        description="查某地現在的空氣品質（AQI、PM2.5）。是模型估計值，回覆要說明官方測站數值以環境部為準。",
        parameters_schema={"type": "object", "properties": {
            "place": {"type": "string", "description": "地點，例如 桃園、台中北屯（不給就用使用者住的地方）"}}},
        handler=_air, capability=lambda: True, payload_mapper=lambda a: {"place": a.get("place")},
        risk_level="low", state=STABLE, has_integration_test=True, domain="research",
    ),
):
    register(_spec)
