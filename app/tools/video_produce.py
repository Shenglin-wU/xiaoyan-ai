"""video_produce - make a whole video from one instruction.

「幫我做一支介紹台南小吃的短影音」 needed five tools in a row (pictures, a voice, music,
then the edit) and the model stopped to ask between them. Here the model writes the
script - scenes with what is said, what is seen and the words on screen - and this
one call draws the pictures, speaks the narration, times the subtitles to it, makes
the music and cuts the film (app/media/video_production.py). Nothing is asked on the
way; whatever could not be made (no picture drawn, no voice) is said in the result.

A follow-up (「第三段的圖換成夜市」「旁白換男生」「音樂輕快一點」) uses revise_last: the
scenes that did not change keep their pictures and voices, so only the change is made
again.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
import uuid
from pathlib import Path

from app import paths
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_VOICES = {"Kore": "女聲・沉穩", "Aoede": "女聲・輕快", "Leda": "女聲・年輕", "Zephyr": "女聲・明亮",
           "Puck": "男聲・活潑", "Charon": "男聲・低沉", "Fenrir": "男聲・有力", "Orus": "男聲・穩重"}
_STYLES = {"photo": "photorealistic photograph, natural light, cinematic composition",
           "illustration": "clean modern flat illustration", "watercolor": "soft watercolor painting",
           "anime": "Japanese anime illustration style", "3d": "3D rendered, soft studio lighting",
           "cartoon": "cute cartoon style, bold outlines", "ink": "traditional Chinese ink painting",
           "cinematic": "cinematic film still, dramatic lighting, shallow depth of field"}
_SAPI = r"""
param([string]$TextFile, [string]$Out)
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$v = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq 'zh-TW' } | Select-Object -First 1
if ($null -eq $v) { $v = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'zh*' } | Select-Object -First 1 }
if ($null -eq $v) { exit 3 }
$s.SelectVoice($v.VoiceInfo.Name)
$s.SetOutputToWaveFile($Out)
$s.Speak([IO.File]::ReadAllText($TextFile, [Text.Encoding]::UTF8))
$s.Dispose()
"""



def _cover_count(raw) -> int:
    """Covers to offer, 1-3 (「給我三張封面挑」)."""
    try:
        return max(1, min(3, int(raw or 1)))
    except (TypeError, ValueError):
        return 1

def _available() -> bool:
    from app.tools.video import _available as video_ok

    return video_ok()


def _number(value, default=None):
    try:
        return float(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def _last_file() -> Path:
    return paths.DATA_ROOT / "video_last_production.json"


# ── what each scene is made with (real services; injected into the engine) ──

# Without a paid image model the free service draws one picture every 45 seconds, so a
# film draws at most this many and the other scenes reuse them (each with its own
# camera move): six scenes of cards became a film of real pictures in ~3 minutes.
FREE_PICTURES = 4


def _drawer():
    import threading

    from app.agent.providers import free_image, image_gen
    from app.media import aspects

    lock = threading.Condition()
    state = {"free": False, "slots": 0, "made": []}

    def draw(prompt: str, aspect: str):
        shape = aspects.nearest(aspect, image_gen._ASPECTS)
        if not state["free"]:
            got = image_gen.generate(prompt, aspect=shape, free=False)
            if got.get("ok"):
                return got["png"]
        with lock:
            state["free"] = True
            reuse = state["slots"] >= FREE_PICTURES
            if not reuse:
                state["slots"] += 1
        if reuse:
            with lock:
                lock.wait_for(lambda: state["made"] or state["slots"] == 0, timeout=420)
                made = list(state["made"])
            return made[len(made) and (hash(prompt) % len(made))] if made else None
        got = free_image.generate(prompt, aspect=shape)
        with lock:
            if got.get("ok"):
                state["made"].append(got["png"])
            else:
                state["slots"] -= 1
            lock.notify_all()
        return got.get("png") if got.get("ok") else None

    return draw


def _sapi(text: str, out: Path) -> bool:
    import os
    import tempfile

    if os.name != "nt":
        return False
    with tempfile.TemporaryDirectory(prefix="xiaoyan_sapi_") as tmp:
        script = Path(tmp) / "say.ps1"
        script.write_text(_SAPI, encoding="utf-8-sig")
        words = Path(tmp) / "text.txt"
        words.write_text(text, encoding="utf-8")
        try:
            run = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                                  "-TextFile", str(words), "-Out", str(out)],
                                 capture_output=True, timeout=120,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:  # noqa: BLE001
            return False
    return run.returncode == 0 and out.exists() and out.stat().st_size > 1000


def _speaker(work: Path, used: dict):
    def speak(text: str, voice: str):
        from app.agent.providers import audio_gen

        out = work / f"voice_{uuid.uuid4().hex[:8]}.wav"
        wav, reason = audio_gen.synthesize_speech(text, voice=voice)
        if wav:
            out.write_bytes(wav)
            used["gemini"] = used.get("gemini", 0) + 1
            return out
        used.setdefault("why", reason)
        if _sapi(text, out):
            used["windows"] = used.get("windows", 0) + 1
            return out
        return None
    return speak


def _ai_clip(prompt: str, aspect: str):
    from app.agent.providers import video_gen

    from app.media import aspects

    mp4, _reason = video_gen.generate_mp4(prompt, aspect_ratio=aspects.nearest(aspect, ("9:16", "16:9")),
                                          seconds=8)
    return mp4


_CARD_PALETTES = (((255, 214, 165), (214, 90, 49)), ((191, 219, 254), (30, 64, 175)),
                  ((209, 250, 229), (6, 95, 70)), ((252, 231, 243), (190, 24, 93)),
                  ((55, 65, 81), (17, 24, 39)), ((254, 243, 199), (180, 83, 9)),
                  ((237, 233, 254), (91, 33, 182)))


def _card(text: str, size):
    """A plain card when no picture could be drawn - its colours picked by its words,
    so a film of cards is not one colour throughout."""
    from app.media import design, poster_layout

    top, bottom = _CARD_PALETTES[design.seed(text) % len(_CARD_PALETTES)]
    img = poster_layout.gradient(size, top, bottom)
    return poster_layout.lay_out(img, title=text[:40], position="center", band=False) if text else img


def _music(work: Path):
    def make(mood: str, seconds: float):
        from app.tools import music as music_tool

        try:
            path, _info = music_tool.make_track(mood, min(600.0, max(6.0, seconds)),
                                                target=work / f"music_{mood}.wav")
            return path
        except Exception:  # noqa: BLE001 - a film without music is still a film
            return None
    return make



def _stock_finder():
    """Real stock footage when the owner saved a Pexels / Pixabay key (stock_footage)."""
    from app.media import stock_footage

    return stock_footage.finder()


_ELSEWHERE_RE = __import__("re").compile(
    r"japan|tokyo|korea|seoul|china|hong kong|america|usa|europe|paris|london|"
    r"western|caucasian|african|indian|thai|vietnam", __import__("re").I)
_TAIWAN_RE = __import__("re").compile(r"taiwan|taipei", __import__("re").I)
_CJK = __import__("re").compile(r"[\u4e00-\u9fff]")
_IN_TAIWAN = "In Taiwan, Taiwanese (East Asian) people: "


def _with_place(style: str, scenes) -> str:
    """Pictures of a Chinese-narrated film are set in Taiwan with Taiwanese people unless
    somewhere else is named: the image model drew Western people and houses for 「第一次
    買房最容易踩的三個坑」, which a Taiwanese viewer reads as stock footage (2026-10-26).
    Each picture is judged on its own: one street the model placed 「in Taiwan」 had kept
    every office scene from being told, and those came back Western again."""
    pictures = " ".join(str(getattr(sc, "picture", "") or "") for sc in scenes)
    narration = "".join(str(getattr(sc, "narration", "") or "") for sc in scenes)
    if _ELSEWHERE_RE.search(pictures + " " + style) or len(_CJK.findall(narration)) < 10:
        return style
    # Said once at the end of the prompt, the place was heard for the streets and not for
    # the people. It leads each picture that does not already say it.
    for sc in scenes:
        picture = str(getattr(sc, "picture", "") or "")
        if picture and not _TAIWAN_RE.search(picture):
            sc.picture = _IN_TAIWAN + picture
    if _TAIWAN_RE.search(style):
        return style
    return (style + ", " if style else "") + "set in Taiwan, people are Taiwanese (East Asian), Taiwanese homes and streets"


_CLEARABLE = ("title", "storyboard")
_ASKED_MINUTES_RE = __import__("re").compile(r"(\d+(?:\.\d+)?|[一兩二三四五六])\s*分(?:鐘)?(?:半)?")
_ZH_NUM = {"一": 1, "兩": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6}
_REFUSED_ONCE: dict = {}
# Measured on the films made (2026-10-27): the voices speak ~3.8 characters a second
# (punctuation is not spoken) and every scene adds ~0.7 s of breath and transition. At
# 4.5 a second with no scene time, 649 characters in 24 scenes were judged 144 s and
# came out 199 s for 「大約 2 分鐘」.
CHARS_PER_SECOND = 3.8
# Each scene's breath before and after its narration plus the transition into the next
# (vp.LEAD 0.25 + vp.TAIL 0.35 + 0.5): the film's own layout, not a guess.
SCENE_SECONDS = 1.1


def _spoken_chars(text: str) -> int:
    return len(__import__("re").sub(r"[\W_]", "", str(text or "")))


def _film_seconds(scenes) -> float:
    """About how long the made film runs: its narration spoken, plus each scene's breath."""
    voiced = [sc for sc in scenes if str(sc.narration or "").strip()]
    return sum(_spoken_chars(sc.narration) for sc in voiced) / CHARS_PER_SECOND + SCENE_SECONDS * len(voiced)


_ASKED_SECONDS_RE = __import__("re").compile(r"(\d+)\s*秒")


def _asked_seconds(said: str = "") -> float:
    """The film length the owner's words ask for, in seconds (「約 2 分鐘」 120, 「兩分半」
    150, 「30 秒的影片」 30); 0 when they name none. A length per scene (每段 5 秒) is not one."""
    if not said:
        from app.agent import turn_context

        said = turn_context.owner_text()
    if not said or not any(w in said for w in ("影片", "短片", "片子", "影音", "短影音")):
        return 0.0
    m = _ASKED_MINUTES_RE.search(said)
    if m:
        minutes = float(_ZH_NUM[m.group(1)] if m.group(1) in _ZH_NUM else m.group(1))
        return (minutes + (0.5 if "半" in m.group(0) else 0.0)) * 60
    for m in _ASKED_SECONDS_RE.finditer(said):
        if "每" not in said[max(0, m.start() - 4):m.start()] and 5 <= int(m.group(1)) <= 600:
            return float(m.group(1))
    return 0.0


def _shorter_than_asked(scenes) -> str:
    """The narration written is far from the length the owner asked for: the model is sent
    back once each way to rewrite it. 「大約 2 分鐘」 came out 75 s and then 86 s while the
    description already said how much narration a minute takes (2026-10-26). Within reach
    of the fitting (vp.fit_to_length: voice pace and breaths), the film is fitted instead."""
    from app.agent import turn_context

    said = turn_context.owner_text()
    want = _asked_seconds(said)
    if not want:
        return ""
    minutes = want / 60
    chars = sum(_spoken_chars(sc.narration) for sc in scenes)
    have = _film_seconds(scenes)
    if not chars or want * 0.82 <= have <= want * 1.1:
        return ""
    # Once each way: sent back for being short, the model then wrote twice the length,
    # and a single refusal per request let the 4-minute film through (2026-10-27).
    way = "long" if have > want else "short"
    told = _REFUSED_ONCE.get(said) or set()
    if way in told:
        return ""
    if said not in _REFUSED_ONCE:
        _REFUSED_ONCE.clear()
    _REFUSED_ONCE[said] = told | {way}
    count = max(10, int(want / 5))                        # scenes: a picture every ~5 s
    need = int(max(want * 0.5, want - SCENE_SECONDS * count) * CHARS_PER_SECOND)
    if have > want:
        # Sent back for more, the model wrote 4.5 minutes for 「大約 2 分鐘」 (2026-10-26).
        return (f"使用者要約 {_length_words(want)}，你寫的旁白約 {int(have)} 秒（{chars} 字），太長了。"
                f"請把旁白濃縮到約 {need} 字（{int(need * 0.9)}–{int(need * 1.1)} 字之間），再呼叫一次 video_produce。")
    return (f"使用者要約 {_length_words(want)}，你寫的旁白只有約 {int(have)} 秒（{chars} 字）。"
            f"請把旁白加長到約 {need} 字（{int(need * 0.9)}–{int(need * 1.1)} 字之間，不要超過）、"
            f"分成 {count} 段左右（每段 1–2 句、畫面 3–6 秒換一次），再呼叫一次 video_produce。")


def _editor_draft_line(got) -> str:
    """What the reply says about the CapCut / 剪映 project written beside the film."""
    if not got:
        return ""
    if got.get("error"):
        return "另外存 CapCut 草稿沒有成功（" + str(got["error"])[:80] + "），影片本身不受影響。"
    return (f"另外存了一份 {got['app']} 專案「{got['name']}」：打開 {got['app']} 就在專案列表裡，"
            "畫面、旁白、配樂、字幕都分好軌，轉場、字型、字幕都可以自己改。")


def _short_project_note(got) -> str:
    if not got or got.get("error"):
        return ""
    return f"另外存了一份 {got['app']} 專案「{got['name']}」，打開 {got['app']} 就看得到，轉場、字型、字幕都可以自己改。"


def _length_words(seconds: float) -> str:
    return f"{seconds / 60:g} 分鐘" if seconds >= 60 and seconds % 30 == 0 else f"{seconds:g} 秒"


_SENTENCE_END_RE = __import__("re").compile(r"(?<=[。！？!?；;，,])")
_FRAMINGS = ("", "close-up detail shot of ", "wide establishing shot of ", "over-the-shoulder view of ")


def _even_shots(pieces: list, count: int) -> list:
    """Cut the narration's clauses into `count` shots of about the same length, only
    between clauses: a 13-character shot beside a 33-character one held one picture
    three times as long as the other."""
    total = sum(len(p) for p in pieces)
    if count < 2 or len(pieces) < 2 or not total:
        return ["".join(pieces)]
    ends, at = [], 0
    for p in pieces[:-1]:
        at += len(p)
        ends.append(at)
    cuts, last = [], 0
    for i in range(1, count):
        target = total * i / count
        options = [k for k, e in enumerate(ends) if e > last and k not in cuts]
        if not options:
            break
        k = min(options, key=lambda j: abs(ends[j] - target))
        cuts.append(k)
        last = ends[k]
    out, start = [], 0
    for k in sorted(cuts):
        out.append("".join(pieces[start:k + 1]))
        start = k + 1
    out.append("".join(pieces[start:]))
    return [p for p in out if p]


_NOT_SPOKEN_RE = __import__("re").compile(r"[\s，。！？!?、；;：:,.「」『』（）()…—\-]")


def _lines_for_parts(lines: list, parts: list) -> list:
    """The model's own subtitle lines, shared out to the shots the narration was cut
    into: a line goes with the shot its first word is spoken in. Lines that do not
    follow the narration are dropped (the production breaks those itself) - the model
    writes caption_lines for every scene, and they had kept a scene from being split."""
    if not lines:
        return [[] for _ in parts]
    flat = lambda t: _NOT_SPOKEN_RE.sub("", str(t or ""))  # noqa: E731
    starts, at = [], 0
    for part in parts:
        starts.append(at)
        at += len(flat(part))
    if "".join(flat(x) for x in lines) != "".join(flat(p) for p in parts):
        return [[] for _ in parts]
    out, at = [[] for _ in parts], 0
    for line in lines:
        k = max(i for i, s0 in enumerate(starts) if s0 <= at)
        out[k].append(line)
        at += len(flat(line))
    return out


def _split_long_scenes(scenes, limit: int):
    """A scene spoken for more than ~7 s becomes two to four shots, each its own picture
    framed differently (close-up, wide): one picture held for 10-15 s read as a slideshow,
    while popular short videos change every 2-3 s (2026-10-26). The big words stay on the
    first shot; the voice and subtitles still run straight through."""
    import dataclasses

    out = []
    room = limit - len(scenes)
    for sc in scenes:
        narration = str(sc.narration or "")
        seconds = _spoken_chars(narration) / CHARS_PER_SECOND
        if room <= 0 or seconds < 7 or sc.file is not None or sc.ai_video or not (sc.picture or sc.stock):
            out.append(sc)
            continue
        pieces = [p for p in _SENTENCE_END_RE.split(narration) if p]
        want = min(len(_FRAMINGS), room + 1, max(2, round(seconds / 5)))
        parts = _even_shots(pieces, want)
        if len(parts) < 2:
            out.append(sc)
            continue
        room -= len(parts) - 1
        lines = _lines_for_parts(sc.caption_lines, parts)
        for k, part in enumerate(parts):
            out.append(dataclasses.replace(
                sc, narration=part, picture=(_FRAMINGS[k % len(_FRAMINGS)] + sc.picture) if sc.picture else "",
                caption_lines=lines[k],
                text=sc.text if k == 0 else "", effect=sc.effect if k == 0 else "",
                transition=sc.transition if k == 0 else "none", media=None, voice=None))
    return out

# ── the call ────────────────────────────────────────────────────────────────

_FIELDS = ("narration", "picture", "file", "text", "seconds", "effect", "motion", "ai_video", "start", "stock",
           "caption_lines",
           "transition", "text_position", "text_color")
# What a scene's picture and voice were made from: change one, and that part is made again.
_MADE_FROM = (("picture", "_media"), ("file", "_media"), ("ai_video", "_media"), ("stock", "_media"),
              ("narration", "_voice"))


def _plain_title(raw) -> str:
    from app.media.text_draw import without_emoji

    return without_emoji(str(raw or ""))


# A word of the model's own reasoning left inside Chinese narration: 「三分之 think 一以內」
# was spoken aloud by the voice (2026-10-27). Only between two Chinese characters, so an
# English name or word the narration means (「iPhone」, 「CP 值」) stays.
_LEAKED_RE = __import__("re").compile(
    r"(?<=[\u4e00-\u9fff，、])\s*\b(?:think|thinking|thought|thoughts|reasoning|analysis)\b\s*(?=[\u4e00-\u9fff，。、])",
    __import__("re").I)


def _without_leaked_words(text: str) -> str:
    return _LEAKED_RE.sub("", text or "")


def _scene_from(data: dict, cache: dict):
    from app.media import video_production as vp
    from app.tools.video import _readable

    from app.media.text_draw import without_emoji

    def _plain(text: str) -> str:
        return _without_leaked_words(without_emoji(text))

    # No emoji on screen or in the voice (owner, 2026-10-09).
    sc = vp.Scene(narration=_plain(str(data.get("narration") or "")),
                  picture=str(data.get("picture") or "").strip(),
                  text=_plain(str(data.get("text") or "")),
                  seconds=_number(data.get("seconds")),
                  effect=str(data.get("effect") or ""), motion=str(data.get("motion") or ""),
                  ai_video=bool(data.get("ai_video")), start=_number(data.get("start"), 0.0) or 0.0,
                  stock=" ".join(str(data.get("stock") or "").split())[:60],
                  transition=str(data.get("transition") or ""),
                  caption_lines=[_plain(str(x)) for x in (data.get("caption_lines") or []) if _plain(str(x))],
                  text_position=str(data.get("text_position") or "")
                  if data.get("text_position") in ("top", "center", "bottom") else "",
                  text_color=str(data.get("text_color") or ""))
    if data.get("file"):
        sc.file = _readable(data.get("file"))
        if sc.file is None:
            return None, str(data.get("file"))
    if cache.get("_media") and Path(cache["_media"]).exists():
        sc.media, sc.drawn = Path(cache["_media"]), cache.get("_drawn") or "ai_picture"
    if cache.get("_voice") and Path(cache["_voice"]).exists():
        sc.voice = Path(cache["_voice"])
    return sc, ""


def _scene_items(payload: dict, last: dict | None) -> list[dict]:
    """[{"data": the scene as written, "cache": what was made for it last time}]."""
    def split(row: dict) -> dict:
        return {"data": {k: v for k, v in row.items() if k in _FIELDS},
                "cache": {k: v for k, v in row.items() if k.startswith("_")}}

    old = [split(r) for r in ((last or {}).get("scenes") or []) if isinstance(r, dict)]
    given = [g for g in (payload.get("scenes") or []) if isinstance(g, dict)]
    if not given:
        return old
    if not (last and all(g.get("index") for g in given)):
        return [{"data": {k: v for k, v in g.items() if k in _FIELDS}, "cache": {}} for g in given]
    for g in given:
        i = int(_number(g.get("index"), 0) or 0) - 1
        changes = {k: v for k, v in g.items() if k in _FIELDS}
        if 0 <= i < len(old):
            item = old[i]
            for field_name, cached in _MADE_FROM:
                if field_name in changes and changes[field_name] != item["data"].get(field_name):
                    item["cache"].pop(cached, None)
            item["data"].update(changes)
        elif i == len(old):
            old.append({"data": changes, "cache": {}})
    return old


# The owner's own photos / footage named by a place: 「用桌面 範例房屋\\591\\範例社區 資料夾裡的
# 照片做一支…介紹影片」. The model listed the folder and then wrote every scene as a picture
# to DRAW - a listing's tour made of AI drawings (free-key stability check, 2026-11-03).
_OWN_PICTURES_RE = re.compile(
    r"(?:[A-Za-z]:\\|\\|資料夾|桌面|下載|文件|我的(?:照片|相片|圖片|影片)|這些(?:照片|相片|圖片|影片))"
    r".{0,40}?(?:照片|相片|圖片|影片|素材|圖)"
    r"|(?:照片|相片|圖片|影片|素材)\s*[：:]?\s*[A-Za-z]:\\")
_OWN_PICTURES_NOTE = ("使用者要用他自己的照片／影片做這支片，不是畫新的圖。先用 file_list 讀那個資料夾，"
                      "每段場景的 file 填一張他的照片或影片完整路徑（picture 只當補充描述），再呼叫一次 video_produce。")


def names_own_pictures(text: str) -> bool:
    """Does the owner's sentence point at photos / footage of their own (a folder, a path)?"""
    return bool(_OWN_PICTURES_RE.search(text or ""))


def _produce(payload: dict) -> ToolResult:
    from app.files import protected_folders
    from app.media import video_editor as ve
    from app.media import video_home
    from app.media import video_production as vp
    from app.tools import office

    last = None
    if payload.get("revise_last"):
        try:
            last = json.loads(_last_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return results.fail("no_last_production", "我找不到上一支做的影片，請再說一次要做什麼影片。")
    from app.tools import video as _video_tool

    if last and last.get("film") and _asks_only_for_a_project(payload):
        # 「那支也要剪映專案」: written from the timeline kept with the film, no re-make.
        def keep_choice():
            last.setdefault("settings", {})["editor_draft"] = True
            try:
                _last_file().write_text(json.dumps(last, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass

        done = _video_tool.project_for_made_film(Path(str(last["film"])), remember_choice=keep_choice)
        if done is not None:
            return done
        payload = {**payload, "editor_draft": True}
    from app.agent import editor_project_ask, turn_context

    ask = editor_project_ask.ask_first(payload.get("editor_draft"), turn_context.owner_text(), bool(last))
    if ask:
        return results.fail("ask_about_editor_project", ask)
    from app.media import edit_taste

    habit_note, learned = "", []
    if last:
        # A change to a finished film is a judgement on how films are made.
        learned = edit_taste.learn("produce", {k: v for k, v in payload.items()
                                               if k not in ("scenes", "revise_last")})
    else:
        payload, applied = edit_taste.apply("produce", payload)
        habit_note = edit_taste.describe(applied)
    before = (last or {}).get("settings") or {}
    top = {**before, **{k: v for k, v in payload.items()
                        if k not in ("scenes", "revise_last") and v not in (None, "", [])}}
    # A revision that empties the title or the storyboard takes them away: an empty value
    # had meant 「keep the old one」, and a version 「without words」 kept its title and its
    # stickers, which a vertical short then cut in half (2026-10-27).
    for key in _CLEARABLE:
        if last and key in payload and payload[key] in ("", []):
            top[key] = payload[key]
    # A CapCut project only when the owner said so (小言 asks before a new film,
    # editor_project_ask); a revision keeps the choice made for the film.
    from app.agent import editor_project_ask, turn_context

    choice = editor_project_ask.choice_for_call(payload.get("editor_draft"), turn_context.owner_text())
    if choice is not None:
        top["editor_draft"] = choice
    # The length asked is kept with the film: 「改第 3 段旁白」 later stays the same length.
    asked = _asked_seconds()
    if asked:
        top["target_seconds"] = asked
    items = _scene_items(payload, last)
    if not items:
        return results.fail("no_scenes", "影片要有場景：每段說什麼（narration）、畫面是什麼（picture）。")
    # A new voice re-speaks every scene; a new shape redraws the drawn pictures.
    redo_voice = bool(last) and top.get("voice") != before.get("voice")
    redo_pictures = bool(last) and top.get("aspect") != before.get("aspect")
    scenes, missing = [], []
    for item in items:
        cache = dict(item["cache"])
        if redo_voice:
            cache.pop("_voice", None)
        if redo_pictures and cache.get("_drawn") in ("ai_picture", "card", "ai_video"):
            cache.pop("_media", None)
        sc, bad = _scene_from(item["data"], cache)
        if sc is None:
            missing.append(bad)
            continue
        scenes.append(sc)
    if missing:
        return results.fail("no_readable_video", "這些素材我讀不到：" + "、".join(missing))
    if not last and not any(sc.file for sc in scenes) and names_own_pictures(turn_context.owner_text()):
        return results.fail("owner_photos_not_used", _OWN_PICTURES_NOTE)
    if not last:
        short = _shorter_than_asked(scenes)
        if short:
            return results.fail("narration_too_short", short)
        scenes = _split_long_scenes(scenes, vp.MAX_SCENES)
    scenes = scenes[:vp.MAX_SCENES]
    from app.media import aspects

    aspect = aspects.normalize(top.get("aspect") or "9:16")
    aspect = "9:16" if aspect == "original" else aspect
    voice = str(top.get("voice") or "Kore")
    voice = voice if voice in _VOICES else "Kore"
    transition = top.get("transitions") if isinstance(top.get("transitions"), list) else (
        str(top.get("transition") or "auto"))
    from app.media import video_editor as _ve

    from app.media import design as _design_rules

    prod = vp.Production(colour_marks=_design_rules.owner_asked_for_colour(),
        scenes=scenes, title=_plain_title(top.get("title")), aspect=aspect,
        style=_with_place(_STYLES.get(str(top.get("style") or "photo"), str(top.get("style") or "")),
                          scenes),
        voice=voice, narrate=top.get("narration") is not False, captions=top.get("captions") is not False,
        music_mood=("" if top.get("music_mood") == "none" else str(top.get("music_mood") or "warm")),
        transition=transition, transition_seconds=min(1.2, max(0.2, _number(top.get("transition_seconds"), 0.5))),
        progress_bar=bool(top.get("progress_bar")), look=str(top.get("look") or "none"),
        style_key=str(top.get("style") or "photo"), font=str(top.get("font") or ""),
        # Nothing behind the words unless the owner asked (the model chose a navy block).
        text_style=_design_rules.without_backing(str(top.get("text_style") or ""),
                                                 _design_rules.owner_asked_for_backing()),
        caption_style=_design_rules.without_backing(str(top.get("caption_style") or ""),
                                                    _design_rules.owner_asked_for_backing()),
        accent=str(top.get("accent_color") or ""), title_style=str(top.get("title_style") or ""),
        title_position=str(top.get("title_position") or ""),
        caption_position=str(top.get("caption_position") or "bottom"),
        caption_size=str(top.get("caption_size") or "medium"),
        caption_kind=str(top.get("caption_style_kind") or ""),
        caption_look=str(top.get("caption_look") or ""),
        also_formats=[str(a) for a in (top.get("also_formats") or []) if isinstance(a, str)],
        cover=top.get("cover") is not False,
        cover_options=_cover_count(top.get("cover_options")),
        cover_titles=[str(t) for t in (top.get("cover_titles") or []) if str(t).strip()][:3],
        plain=str(top.get("edit_style") or "") == "clean",
        target_seconds=_number(top.get("target_seconds"), 0.0),
        editor_draft=top.get("editor_draft") is True,
        storyboard=[_ve._beat_without_emoji(b) for b in (top.get("storyboard") or [])
                    if isinstance(b, dict) and b.get("kind") and b.get("kind") != "emoji"])

    stamp = time.strftime("%Y%m%d_%H%M%S")
    work = paths.ARTIFACTS_PATH / "productions" / f"{stamp}_{uuid.uuid4().hex[:6]}"
    _prune(work.parent, keep={Path(str(v)).parent for sc in scenes for v in (sc.media, sc.voice) if v})
    from app.tools.video import file_title

    where, title = office.path_in_name(str(top.get("path") or ""),
                                       file_title(top.get("name") or prod.title or "小言影片"))
    if where:
        target = office._office_target({"path": where}, title, "mp4")
    else:
        # Made from the owner's own photos / videos: saved where they are, as a cut is
        # (owner, 2026-11-03: 「我是希望原檔案在哪就存在哪」); drawn films go to Videos.
        own = [sc.file for sc in scenes if getattr(sc, "file", None)]
        home = video_home()
        if own:
            from app.media import video_editor as _ve_clip
            from app.tools.video import _beside_footage

            home = _beside_footage([_ve_clip.Clip(Path(str(f))) for f in own])
        target = protected_folders.place(office._fresh(home / office._safe_name(title, "mp4")))
    if target is None:
        return results.fail("target_not_allowed", f"「{top.get('path')}」不是小言可以存檔的資料夾。")
    used: dict = {}
    started = time.time()
    try:
        from app.agent import progress_bus

        made = vp.produce(prod, target, work, draw=_drawer(), speak=_speaker(work, used),
                          ai_clip=_ai_clip, card=_card, music=_music(work), progress=progress_bus.report,
                          find=_own_footage(), stock=_stock_finder())
    except ve.VideoEditError as exc:
        return results.fail("video_produce_refused", str(exc))
    except Exception as exc:  # noqa: BLE001 - say it failed; never claim a file
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        return results.fail("video_produce_failed", f"影片沒有做成（{type(exc).__name__}）。")

    _remember(top, scenes, made.get("path"))
    path = Path(made["path"])
    if made.get("spoken"):
        # What this film says, and when, kept as its transcript: a short cut from it reuses
        # the exact narration times instead of hearing the film again over its music.
        from app.media import video_transcript as vt

        vt.remember(path, made["spoken"], made.get("seconds") or 0, "narration",
                    burned_captions=bool(prod.captions))
    kinds = [s["drawn"] for s in made["scenes"]]
    parts = []
    for key, word in (("stock", "實拍免版權影片"), ("ai_picture", "AI 畫的畫面"), ("ai_video", "AI 生成的影片片段"),
                      ("own", "你的素材"), ("card", "文字卡（AI 畫圖這次沒畫出來）")):
        if kinds.count(key):
            parts.append(f"{word} {kinds.count(key)} 段")
    if made["voiced"]:
        engine = ([f"Gemini 的{_VOICES.get(voice, voice)}聲音"] if used.get("gemini") else []) + \
                 (["Windows 內建語音"] if used.get("windows") else [])
        narr = f"旁白 {made['voiced']} 段（{ '、'.join(engine) or '語音' }）" + (
            "，字幕就是旁白的字" if prod.captions else "，畫面上不放字幕")
    elif prod.narrate and any(s.narration for s in scenes):
        narr = f"旁白沒做出來（語音服務：{used.get('why') or '無法使用'}），畫面上仍有字幕"
    else:
        narr = "沒有旁白"
    summary = (f"影片做好了：{office._where(path)}，長 {made['seconds']} 秒，{made['width']}x{made['height']}。"
               f"共 {len(scenes)} 段：" + "、".join(parts) + f"；{narr}"
               + (f"；配樂是本機做的{_MOOD_ZH.get(prod.music_mood, '')}音樂，旁白時會自動降低音量"
                  if prod.music_mood else "")
               + f"。{_design_words(made.get('design') or {}, prod)}花了 {int(time.time() - started)} 秒。")
    from app.tools.video import _checks_line

    credits = list(dict.fromkeys(s.get("credit") for s in made["scenes"] if s.get("credit")))
    if credits:
        summary += "實拍素材來自 " + "、".join(credits) + "（免費可商用，標註作者是好習慣）。"
    elif any(sc.stock for sc in scenes) and _stock_finder() is None:
        summary += ("有幾段適合用實拍素材，但還沒設定 Pexels 或 Pixabay 的免費金鑰，所以先用 AI 畫；"
                    "要用實拍的話，申請金鑰後複製起來，跟我說「把剪貼簿裡的 Pexels 金鑰存起來」。")
    summary += _checks_line(made.get("checks") or {})
    project_line = _editor_draft_line(made.get("editor_draft"))
    summary += project_line
    extra_files = []
    for got in made.get("also") or []:
        extra_files.append({"local_path": got["path"], "mime_type": "video/mp4", "artifact_type": "video"})
    if made.get("also"):
        summary += ("另外輸出了 " + "、".join(f"{g['aspect']}（{Path(g['path']).name}）" for g in made["also"])
                    + "，字幕和插圖依各自的畫面重新排過。")
    missed = [a for a in prod.also_formats if a not in [g["aspect"] for g in made.get("also") or []]
              and a != prod.aspect]
    if missed:
        summary += "、".join(missed) + " 的版本這次沒輸出成功。"
    if made.get("covers") and len(made["covers"]) > 1:
        from app.tools import video as _video_tool

        extra_files += [{"local_path": c["path"], "mime_type": "image/png", "artifact_type": "image"}
                        for c in made["covers"]]
        summary += _video_tool._covers_said(made["covers"], prod.title)
    elif made.get("cover"):
        extra_files.append({"local_path": made["cover"]["path"], "mime_type": "image/png", "artifact_type": "image"})
        summary += f"封面：{Path(made['cover']['path']).name}。"
    if habit_note:
        summary += habit_note
    if learned:
        summary += "我記住了你的習慣（" + "、".join(learned) + "），之後做新片會照這樣，除非你另外說。"
    summary += "想改哪一段，直接說「第幾段換成…」就好，其他段不用重做。"
    return results.ok(summary, {**{k: made[k] for k in ("seconds", "width", "height", "fps", "has_audio",
                                                        "scenes", "voiced", "checks")},
                                "local_path": str(path), "mime_type": "video/mp4", "artifact_type": "video",
                                "filename": path.name, "extra_files": extra_files,
                                # The CapCut project is said even when the reply leaves it out:
                                # it was made unasked, and the owner has to know it is there.
                                "owner_note": "\n".join(n for n in (habit_note, _short_project_note(made.get("editor_draft")),
                                                                     _no_editor_note(top)) if n)},
                      executed=True, verified=True,
                      verification_evidence=[f"mp4_reopened:{made['seconds']}s", f"scenes={len(scenes)}"])


_MOOD_ZH = {"cheerful": "輕快", "warm": "溫暖", "lofi": "慵懶放鬆", "energetic": "熱血動感",
            "emotional": "抒情", "tech": "科技感"}
_TEXT_STYLE_ZH = {"box": "深色底框", "outline": "描邊", "shadow": "柔和陰影", "accent": "主色色塊",
                  "underline": "主色底線", "plain": "純文字"}
_TRANSITION_ZH = {"crossfade": "交叉溶解", "slide_left": "左推", "slide_right": "右推", "slide_up": "上推",
                  "slide_down": "下推", "wipe": "擦除", "zoom": "放大", "circle": "圓形展開", "page_turn": "翻頁",
                  "flash": "白光閃", "glitch": "故障閃爍", "spin": "旋轉甩鏡", "blur": "模糊", "fade_black": "黑場"}
_TITLE_ZH = {"fade": "淡入", "slide_up": "往上滑入", "zoom": "放大彈出", "typewriter": "打字機"}


def _design_words(design: dict, prod=None) -> str:
    """This film's look in plain words - what to tell the person (never the
    parameter names or a voice's code name)."""
    if not design:
        return ""
    cuts = list(dict.fromkeys(_TRANSITION_ZH.get(t, "") for t in design.get("transitions") or []))
    from app.media import design as _design

    colour = bool(getattr(prod, "colour_marks", False))
    kind_zh = {"viral": "字幕一次幾個字、" + (_design.LOOK_ZH.get(design.get("mark_look") or "box", "")
                                          if colour else "同一個顏色"),
               "pop": "字幕一次跳幾個字" + ("、關鍵字上主色" if colour else ""),
               "highlight": "整句字幕" + ("、關鍵字上主色" if colour else ""),
               "plain": "安靜淡入的整句字幕", "typewriter": "打字機字幕"}
    bits = [f"字型用{design['font']}" if design.get("font") else "",
            kind_zh.get(design.get("caption_kind"), "") if getattr(prod, "captions", True) else "",
            f"字是{_TEXT_STYLE_ZH.get(design.get('text_style'), '')}樣式" if design.get("text_style") else "",
            f"標題{_TITLE_ZH.get(design.get('title_style'), '')}" if design.get("title_style") else "",
            ("轉場用" + "、".join(c for c in cuts if c)) if any(cuts) else ""]
    words = "，".join(b for b in bits if b and not b.endswith(("用", "是樣式", "標題")))
    return f"設計：{words}（顏色取自畫面本身，字放在不擋主角的地方）。" if words else ""


def _prune(folder: Path, keep: set, newest: int = 5) -> None:
    """Old productions' pictures and voices: the newest few stay (for revisions), and
    any folder the film being made still uses."""
    import shutil

    try:
        dirs = sorted((d for d in folder.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True)
    except OSError:
        return
    for d in dirs[newest:]:
        if d not in keep:
            shutil.rmtree(d, ignore_errors=True)


def _no_editor_note(top: dict) -> str:
    """Neither CapCut nor 剪映 here: said every time a project was asked for, once otherwise."""
    from app.agent import editor_project_ask
    from app.media import capcut_draft

    if capcut_draft.editors():
        return ""
    if top.get("editor_draft") is True:
        return editor_project_ask.not_installed_answer()
    return editor_project_ask.not_installed_note()


def _asks_only_for_a_project(payload: dict) -> bool:
    from app.agent import editor_project_ask, turn_context

    asked = {k for k, v in payload.items() if v not in (None, "", [], False)}
    wants = (payload.get("editor_draft") is True
             or editor_project_ask.owner_choice(turn_context.owner_text()) is True)
    return bool(wants and asked <= {"revise_last", "editor_draft", "name"})


def _remember(top: dict, scenes, film=None) -> None:
    keep = {k: v for k, v in top.items() if k not in ("path",)}
    rows = []
    for sc in scenes:
        rows.append({"narration": sc.narration, "picture": sc.picture, "text": sc.text,
                     "file": str(sc.file) if sc.file else "", "seconds": sc.seconds, "effect": sc.effect,
                     "motion": sc.motion, "ai_video": sc.ai_video, "start": sc.start, "stock": sc.stock,
                     "transition": sc.transition, "text_position": sc.text_position, "text_color": sc.text_color,
                     "_media": str(sc.media) if sc.media else "", "_drawn": sc.drawn,
                     "_voice": str(sc.voice) if sc.voice else ""})
    try:
        _last_file().write_text(json.dumps({"settings": keep, "scenes": rows, "film": str(film or "")},
                                           ensure_ascii=False),
                                encoding="utf-8")
    except OSError:
        pass


def _own_footage():
    from app.media import video_finder

    return video_finder.finder(("image", "video"))


def _beat_schema():
    from app.tools.video import _BEAT

    return _BEAT


_BEAT_SCHEMA = _beat_schema()
_SCENE = {"type": "object", "properties": {
    "index": {"type": "integer", "description": "revise_last 時要改第幾段（從 1 開始）；新增一段就給最後一段的下一號"},
    "narration": {"type": "string", "description": "這段旁白要說的話（口語、繁體中文，一段 1–3 句）"},
    "caption_lines": {"type": "array", "items": {"type": "string"},
                      "description": "把這段旁白斷成字幕的短句（每句 5–10 字，在自然停頓處斷，不要切開詞，"
                                     "例如「讓你結交」「並肩作戰的好隊友」）；字要跟旁白一樣"},
    "picture": {"type": "string", "description": "這段畫面的詳細描述（主角、場景、構圖、光線，可用英文；不要放要顯示的字）"},
    "file": {"type": "string", "description": "改用使用者自己的照片或影片（完整路徑）"},
    "start": {"type": "number", "description": "使用者的影片從第幾秒開始用"},
    "text": {"type": "string", "description": "這段畫面中央的大字（重點、標語，短）"},
    "seconds": {"type": "number", "description": "沒有旁白時這段停幾秒"},
    "effect": {"type": "string", "enum": ["zoom_punch", "zoom_slow", "shake", "flash", "glitch", "blur"],
               "description": "這段一開始的特效（重點放大、慢推近、震動、白光、故障、模糊）；除非使用者自己要特效，畫面只會用慢推近，其他會讓畫面跳動的不會出現"},
    "motion": {"type": "string", "enum": ["in", "out", "left", "right"],
               "description": "畫面的鏡頭運動：推近、拉遠、往左／右平移"},
    "ai_video": {"type": "boolean", "description": "這段用 AI 生成真的動態影片（每支會計費、要等 1–2 分鐘，最多 2 段）"},
    "stock": {"type": "string", "description": "這段改用真實的免版權影片（Pexels／Pixabay）時的英文搜尋詞，1～3 個字，"
              "例如 \"city traffic night\"、\"coffee pouring\"；適合真實場景（街景、人物動作、食物、自然）時才給，"
              "抽象概念、虛構畫面照舊用 picture。找不到合適的會自動改用 AI 畫"},
    "transition": {"type": "string", "description": "進到這一段用的轉場（不給就依整支的氣氛挑）",
                   "enum": ["crossfade", "slide_left", "slide_right", "slide_up", "slide_down", "wipe", "zoom",
                            "circle", "page_turn", "flash", "glitch", "spin", "blur", "fade_black", "none",
                            "whip_left", "whip_right", "whip_up", "light_leak",
                            "directional_warp", "zoom_through", "cross_zoom", "rgb_glitch", "swirl", "ripple", "dreamy", "burn", "pixelize", "blinds"]},
    "text_position": {"type": "string", "enum": ["top", "center", "bottom"],
                      "description": "通常不要給：小言會看畫面把字放在最空、不擋到主角的地方；只有刻意構圖才指定"},
    "text_color": {"type": "string"}}}


def _produce_job(payload: dict) -> ToolResult:
    """A whole film takes minutes and needs neither the screen nor an answer: it runs as a
    job, so a new request lets it go on behind the conversation (background_jobs)."""
    from app.agent import background_jobs

    busy = background_jobs.revises_a_film_still_being_made("video_produce", payload)
    if busy is not None:
        return busy
    work = {k: v for k, v in payload.items() if k != "background"}
    named = str(payload.get("title") or payload.get("name") or "").replace("／", "").strip()
    title = f"做影片「{named[:20]}」" if named else "做影片"
    return background_jobs.run("video_produce", title, lambda: _produce(work),
                               background=bool(payload.get("background")))


register(ToolSpec(
    name="video_produce",
    description=("一次做出一支完整的影片：使用者只說主題（「做一支介紹台南小吃的短影音」「幫我做公司週年慶影片」"
                 "「用這幾張照片做一支有旁白的回憶影片」）時用這個。你自己寫好腳本放在 scenes：每段的旁白、畫面描述、"
                 "畫面大字、特效；這個工具會自己畫每段的畫面（或用使用者給的照片/影片）、用 AI 聲音念旁白、"
                 "字幕跟旁白同步、在本機做配樂（旁白時自動降低）、加轉場和片頭標題，剪成 MP4。"
                 "不要先問使用者要不要、要幾段、什麼風格——自己做出合理決定直接做。"
                 "要做成高流量短影音那樣：加 storyboard，在旁白提到東西時跳插圖、重點砸大字、數字跳動、條列一項項出現、"
                 "插入畫面，每 3–6 秒一個、種類混用，不要只有畫面加字幕。"
                 "你是設計師，不要套版：每支影片依主題和氣氛自己決定字型（font）、文字樣式（text_style）、"
                 "主色（accent_color）、標題動畫與位置、每段的轉場和鏡頭運動、字幕位置；"
                 "溫馨的和熱血的、美食和科技，看起來就要不一樣。沒指定的部分會從畫面本身取色、"
                 "把字放在畫面最空的地方，也不會每支都一樣。"
                 "短影音預設 9:16、總長 30–60 秒；介紹類用 photo 風格。"
                 "每段旁白 1–2 句、畫面 3–6 秒就換下一段（熱門影片 2–3 秒就有變化，一張圖撐十幾秒很無聊）。"
                 "使用者說幾分鐘就做到那個長度：旁白每秒約 3.8 個字（標點不算），每段另有約 1.1 秒停頓和轉場，"
                 "1 分鐘約 180 字、2 分鐘約 350 字，"
                 "段數跟著加（2 分鐘約 20 段）；"
                 "開頭一段要吸睛，最後一段收尾或號召。"
                 "做完照結果說明（幾段 AI 畫面、旁白、配樂、設計、存在哪），用中文描述效果，"
                 "不要講參數名稱或英文代號（例如聲音代號、zoom_punch 這類）。"
                 "使用者看完要改（「第三段的圖換成夜市」「旁白換男生」「音樂輕快一點」「加一段結尾」）就用 "
                 "revise_last=true，只給要改的：改某段就在 scenes 放 index 和要改的欄位，其他段沿用、不會重做。"
                 "已經有現成影片只是要剪、加字幕或特效，用 video_edit。"),
    parameters_schema={"type": "object", "properties": {
        "title": {"type": "string", "description": "片頭大標題"},
        "scenes": {"type": "array", "items": _SCENE},
        "aspect": {"type": "string", "description": "畫面比例：9:16（抖音／Reels／Shorts）、16:9（YouTube）、"
                                                   "1:1、4:5（IG 貼文）、21:9（電影寬螢幕）或任何 寬:高；也可以直接寫平台名"},
        "style": {"type": "string", "enum": list(_STYLES),
                  "description": "AI 畫面的風格（photo 寫實照片、cinematic 電影感、illustration 插畫…）"},
        "voice": {"type": "string", "enum": list(_VOICES),
                  "description": "旁白聲音：" + "、".join(f"{k} {v}" for k, v in _VOICES.items())},
        "narration": {"type": "boolean", "description": "要不要旁白（預設要）"},
        "captions": {"type": "boolean", "description": "旁白字幕（預設開）"},
        "music_mood": {"type": "string",
                       "enum": ["cheerful", "warm", "lofi", "energetic", "emotional", "tech", "none"],
                       "description": "配樂氣氛（none 不要配樂）"},
        "transition": {"type": "string", "description": "整支都用同一種轉場；不給就依氣氛每個切點自己挑",
                       "enum": ["auto", "mix", "crossfade", "slide_left", "slide_up", "wipe", "zoom", "circle",
                                "page_turn", "flash", "glitch", "spin", "blur", "fade_black", "none"]},
        "transitions": {"type": "array", "items": {"type": "string"}},
        "look": {"type": "string", "enum": ["none", "bw", "vintage", "warm", "cool", "vivid"]},
        "font": {"type": "string", "enum": ["黑體", "細黑", "粗黑", "明體", "楷體"],
                 "description": "字型：黑體 現代、細黑 清爽優雅、粗黑 有力醒目、明體 文藝質感、楷體 傳統手寫感"},
        "text_style": {"type": "string", "enum": ["shadow", "accent", "underline", "outline", "plain", "box"],
                       "description": "大字和標題的樣式，依氣氛挑：shadow 柔和陰影（溫馨、質感）、accent 主色色塊（活潑、促銷）、"
                                      "underline 主色底線（知識、科技）、outline 描邊（熱血、搞笑）、plain 純文字（極簡、畫面很乾淨時）、"
                                      "box 深色底框（畫面很雜時才用）"},
        "caption_style": {"type": "string", "enum": ["box", "outline", "shadow", "accent", "underline", "plain"],
                          "description": "旁白字幕的樣式（不給就跟 text_style 搭配）"},
        "accent_color": {"type": "string", "description": "主色 #RRGGBB（不給就從畫面裡取）"},
        "title_style": {"type": "string", "enum": ["fade", "slide_up", "zoom", "typewriter"]},
        "title_position": {"type": "string", "enum": ["top", "center", "bottom"]},
        "caption_position": {"type": "string", "enum": ["bottom", "top", "center"]},
        "caption_size": {"type": "string", "enum": ["small", "medium", "large"]},
        "storyboard": {"type": "array", "items": _BEAT_SCHEMA,
                       "description": "在旁白講到某件事時跳出的插圖、重點大字、條列、數字動畫、插入畫面"
                                      "（at 填旁白裡的原文幾個字）。每 3–6 秒一個、種類混用，讓畫面一直有新東西"},
        "caption_style_kind": {"type": "string", "enum": ["viral", "pop", "highlight", "plain", "typewriter"],
                               "description": "字幕的樣子（不給就依氣氛挑）：pop 一次跳幾個字（熱血、輕快）、"
                                              "highlight 整句、關鍵字上主色（知識、溫暖）、plain 安靜淡入（感性）、"
                                              "typewriter 打字機"},
        "progress_bar": {"type": "boolean"},
        "caption_look": {"type": "string", "enum": ["auto", "box", "color", "underline", "card"],
                         "description": "viral 字幕正在說的字怎麼標（不給就依片子決定）"},
        "also_formats": {"type": "array", "items": {"type": "string"},
                         "description": "另外輸出的畫面比例（「也要橫的版本」「各平台都要」）"},
        "cover": {"type": "boolean", "description": "另外做封面圖（預設做）"},
        "cover_options": {"type": "integer", "description": "封面做幾張讓使用者挑（1–3）；「給我幾張封面挑」給 3"},
        "background": {"type": "boolean",
                       "description": "使用者說「在背景做」「你慢慢做，我先做別的」才給 true：馬上回覆已開始，"
                                      "做好時小言會通知他。沒說就不要給"},
        "editor_draft": {"type": "boolean",
                         "description": "另外存一份 CapCut／剪映專案讓使用者自己修改：使用者說要（例如回答了「要」，"
                                        "句子裡說要存專案）才給 true，使用者說不用才給 false；使用者還沒選就不要填，絕對不要自己幫他決定"},
        "cover_titles": {"type": "array", "items": {"type": "string"},
                         "description": "每張封面各自的標題（最多 3 個不同角度的鉤子句）"},
        "edit_style": {"type": "string", "enum": ["viral", "clean"],
                       "description": "不給就是 viral：每一支都是高流量、有趣的剪法（字幕彈出、音效、開頭鉤子，畫面穩定不亂跳）；"
                                      "clean 只在使用者明說「簡單就好／不要特效／樸素一點」時用"},
        "revise_last": {"type": "boolean", "description": "修改上一支用這個工具做的影片"},
        "name": {"type": "string", "description": "成品檔名"},
        "path": {"type": "string", "description": "要存的完整路徑（已授權的資料夾）"}}},
    handler=lambda payload: _produce_job(payload), capability=_available,
    payload_mapper=lambda a: {k: a.get(k) for k in (
        "background", "title", "scenes", "aspect", "style", "voice", "narration", "captions", "music_mood", "transition",
        "transitions", "look", "progress_bar", "revise_last", "name", "path", "font", "text_style",
        "caption_style", "accent_color", "title_style", "title_position", "caption_position", "caption_size",
        "caption_style_kind", "storyboard", "caption_look", "also_formats", "cover", "edit_style",
        "cover_options", "cover_titles")},
    risk_level="low", state=STABLE, has_integration_test=True, domain="files",
    capability_category="file",
))
