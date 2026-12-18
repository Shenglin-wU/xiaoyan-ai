"""The owner's editing taste, learned from what they change - and only that.

When a finished video is revised (「字幕改成底線」「開頭鉤子拿掉」「表情符號不要」),
the change is a judgement about how 小言 edits. The same choice made twice in a
row becomes a habit: the next video is made that way where the request leaves it
open, and the reply says so (「照你之前的修改習慣：…」). A choice made in the request
itself is never overridden, a different later choice ends the habit, and the owner
can see and clear what was learned. Nothing is inferred from a video merely being
kept - silence is not approval.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

LEARN_AFTER = 2
MAX_EVENTS = 400

# What can be learned, per tool, with how to say it.
KEYS = {
    "edit": ("caption_look", "caption_size", "caption_position", "caption_style", "caption_color",
             "title_style", "title_position", "font", "text_style", "accent_color", "music_mood",
             "music_volume", "transition", "edit_style", "hook", "loop", "beat_pulse", "sound_effects",
             "tighten", "aspect", "also_formats", "cover", "progress_bar", "auto_emoji", "speed", "no_text"),
    "produce": ("caption_look", "caption_style_kind", "caption_position", "caption_size", "music_mood",
                "voice", "transition", "font", "text_style", "accent_color", "title_style", "aspect",
                "also_formats", "cover", "progress_bar", "style"),
}
_KEY_ZH = {"caption_look": "字幕標示", "caption_size": "字幕大小", "caption_position": "字幕位置",
           "caption_style": "字幕樣式", "caption_style_kind": "字幕樣式", "caption_color": "字幕顏色",
           "title_style": "標題動畫", "title_position": "標題位置", "font": "字型", "text_style": "文字樣式",
           "accent_color": "主色", "music_mood": "配樂", "music_volume": "配樂音量", "transition": "轉場",
           "edit_style": "剪法", "hook": "開頭鉤子", "loop": "結尾循環", "beat_pulse": "跟節拍動",
           "sound_effects": "音效", "tighten": "剪掉停頓", "aspect": "畫面比例", "also_formats": "另外輸出",
           "cover": "封面", "progress_bar": "進度條", "auto_emoji": "自動表情符號", "speed": "速度",
           "voice": "旁白聲音", "style": "畫面風格", "no_text": "影片不放文字"}


def _file() -> Path:
    from app import paths

    return paths.DATA_ROOT / "video_taste.json"


def _load() -> list[dict]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def _save(events: list[dict]) -> None:
    from app.files import atomic

    try:
        atomic.write_text(_file(), json.dumps(events[-MAX_EVENTS:], ensure_ascii=False))
    except OSError:
        pass


def _canon(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def habits(tool: str = "edit") -> dict[str, Any]:
    """key -> value chosen the last LEARN_AFTER times in a row (and not changed since)."""
    by_key: dict[str, list] = {}
    for e in _load():
        if e.get("tool") == tool and e.get("key") in KEYS.get(tool, ()):
            by_key.setdefault(e["key"], []).append(e)
    out = {}
    for key, events in by_key.items():
        last = events[-LEARN_AFTER:]
        if len(last) == LEARN_AFTER and len({_canon(e.get("value")) for e in last}) == 1 \
                and last[-1].get("value") is not None:
            out[key] = last[-1]["value"]
    return out


def learn(tool: str, changes: dict) -> list[str]:
    """Record a revision's choices; returns the habits it just completed, in words."""
    keys = KEYS.get(tool, ())
    picked = {k: v for k, v in (changes or {}).items() if k in keys and v not in (None, "", [])}
    if not picked:
        return []
    before = habits(tool)
    events = _load()
    now = time.time()
    events += [{"tool": tool, "key": k, "value": v, "at": now} for k, v in picked.items()]
    _save(events)
    after = habits(tool)
    return [label(k, v) for k, v in after.items() if _canon(before.get(k)) != _canon(v)]


def apply(tool: str, payload: dict) -> tuple[dict, dict]:
    """The request with learned habits filled in where it said nothing."""
    applied = {k: v for k, v in habits(tool).items() if payload.get(k) in (None, "", [])}
    return ({**payload, **applied} if applied else payload), applied


def forget(tool: str = "", key: str = "") -> int:
    events = _load()
    keep = [e for e in events if not ((not tool or e.get("tool") == tool) and (not key or e.get("key") == key))]
    _save(keep)
    return len(events) - len(keep)


def _value_zh(key: str, value: Any) -> str:
    if isinstance(value, bool):
        return "要" if value else "不要"
    if key == "caption_look":
        from app.media import design

        return design.LOOK_ZH.get(str(value), str(value))
    if isinstance(value, list):
        return "、".join(str(v) for v in value)
    return str(value)


def label(key: str, value: Any) -> str:
    return f"{_KEY_ZH.get(key, key)}：{_value_zh(key, value)}"


def describe(applied: dict) -> str:
    if not applied:
        return ""
    return "照你之前改片的習慣：" + "、".join(label(k, v) for k, v in applied.items()) + "（要改回來直接說）。"
