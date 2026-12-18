"""make_music - background music made on this computer (app/media/music_gen.py).

Free and offline: no service is called, so nothing is billed and there is no licence
question for a video the owner posts. Lyria (create_music) stays staged - the owner
chose not to pay for generated music.
"""

from __future__ import annotations

from pathlib import Path

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult



def _stem(name) -> str:
    """The name without an extension the model already wrote (「桃園微風.wav」 became
    「桃園微風.wav.wav」, 2026-10-19)."""
    n = str(name or "").strip()
    for ext in (".wav", ".mp3", ".m4a", ".ogg"):
        if n.lower().endswith(ext):
            n = n[: -len(ext)]
    return n[:40] or "配樂"

def _available() -> bool:
    try:
        import numpy  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _number(value, default=None):
    try:
        return float(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def make_track(mood: str, seconds: float, *, bpm=None, target: Path | None = None,
               peak_at: float | None = None) -> tuple[Path, dict]:
    """Write a track and return (path, info); default place Music\\小言作品. `peak_at`
    puts the music's high point at that second."""
    from app.files import protected_folders
    from app.files.service import _versioned
    from app.media import _home, music_gen

    mix, info = music_gen.generate(mood, seconds, bpm=int(bpm) if bpm else None, peak_at=peak_at)
    if target is None:
        target = _home("Music") / f"配樂_{info['label']}_{int(info['seconds'])}秒.wav"
    target = protected_folders.place(_versioned(target) if target.parent.is_dir() else target)
    target.parent.mkdir(parents=True, exist_ok=True)
    music_gen.write_wav(mix, target)
    return target, info


def _make(payload: dict) -> ToolResult:
    from app.files import protected_folders, workspace_policy
    from app.media import music_gen

    seconds = _number(payload.get("seconds"), 30.0) or 30.0
    if not 4 <= seconds <= 600:
        return results.fail("bad_length", "配樂長度要在 4 秒到 10 分鐘之間。")
    target = None
    wanted = str(payload.get("path") or "").strip()
    if wanted:
        target = Path(wanted)
        if target.is_dir() or not target.suffix:
            target = target / f"{_stem(payload.get('name') or '配樂')}.wav"
        if not target.is_absolute() or not workspace_policy.can_create_new(str(target)):
            return results.fail("target_not_allowed", f"「{wanted}」不是小言可以存檔的位置。")
    elif payload.get("name"):
        from app.media import _home

        target = _home("Music") / f"{_stem(payload['name'])}.wav"
    path, info = make_track(str(payload.get("mood") or ""), seconds, bpm=_number(payload.get("bpm")),
                            target=target)
    import wave

    with wave.open(str(path)) as w:
        real = w.getnframes() / w.getframerate()
    summary = (f"配樂做好了：{path.name}（存在 {path.parent}），{info['label']}風格，每分鐘 {info['bpm']} 拍，"
               f"長 {real:.1f} 秒。在這台電腦上合成的，不花錢、沒有版權問題，可以放心用在影片裡。")
    note = protected_folders.note_for(path)
    if note:
        summary += note
    return results.ok(summary, {**info, "local_path": str(path), "mime_type": "audio/wav",
                                "artifact_type": "audio", "filename": path.name, "moods": list(music_gen.MOODS)},
                      executed=True, verified=abs(real - info["seconds"]) < 0.1,
                      verification_evidence=[f"wav_seconds={real:.2f}"])


register(ToolSpec(
    name="make_music",
    description=("在這台電腦上做一段背景音樂（不用網路、不花錢、沒有版權問題）：mood 選氣氛——"
                 "cheerful 歡樂輕快、warm 溫馨、lofi 輕鬆、energetic 動感、emotional 感性抒情、tech 科技感；"
                 "seconds 長度（4 秒–10 分鐘），bpm 可指定速度。存成 WAV（預設「音樂\\小言作品」）。"
                 "要幫影片加配樂時，直接用 video_edit 的 music_mood 更方便（會自動配成影片的長度）。"),
    parameters_schema={"type": "object", "properties": {
        "mood": {"type": "string", "enum": ["cheerful", "warm", "lofi", "energetic", "emotional", "tech"]},
        "seconds": {"type": "number"}, "bpm": {"type": "integer"},
        "name": {"type": "string"}, "path": {"type": "string"}}},
    handler=_make, capability=_available,
    payload_mapper=lambda a: {k: a.get(k) for k in ("mood", "seconds", "bpm", "name", "path")},
    risk_level="low", state=STABLE, has_integration_test=True, domain="files",
    capability_category="file",
))
