"""A film 小言 made, also written as a CapCut (or 剪映) project the owner can open and change
by hand (owner, 2026-10-27: 「小言做好成品，另外存一份剪映草稿」).

The finished mp4 stays the deliverable; the draft is the same film laid out on CapCut's own
timeline - each scene's picture or clip on the main track, the narration and the music on
their own tracks, every subtitle and the title as text - so a transition, a font or a line
can be changed in a familiar editor instead of asking again.

The draft format follows pyJianYingDraft (Apache-2.0, github.com/GuanYixuan/pyJianYingDraft,
whose 剪映 5.9 template this structure is taken from) and was checked against a draft that
CapCut 7.1 wrote on this machine: the same keys, CapCut adds a few it fills in itself.
Nothing of the owner's other projects is read or changed, nor the editor's project list.
"""

from __future__ import annotations

import json
import os
import shutil
import time
import uuid
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

US = 1_000_000                          # the draft counts time in microseconds
PHOTO_DURATION = 10_800_000_000         # a still picture is 3 hours long to CapCut


@dataclass
class Piece:
    """One picture or clip on the main track, from `start` for `seconds` on the film."""
    path: Path
    start: float
    seconds: float
    source_start: float = 0.0           # where in a clip to begin
    push_in: bool = False               # a slow push-in on a still picture (as the film had)
    volume: float = 1.0                 # a clip's own sound
    speed: float = 1.0                  # source seconds played per film second


@dataclass
class Sound:
    path: Path
    start: float
    seconds: float
    volume: float = 1.0
    name: str = ""
    fade_out: float = 0.0
    source_start: float = 0.0


@dataclass
class Words:
    text: str
    start: float
    end: float
    kind: str = "subtitle"              # subtitle / title


@dataclass
class Timeline:
    name: str
    width: int
    height: int
    seconds: float
    fps: int = 30
    pieces: list = field(default_factory=list)
    sounds: list = field(default_factory=list)
    words: list = field(default_factory=list)
    cover: Optional[Path] = None


def _id() -> str:
    return str(uuid.uuid4()).upper()


def _us(seconds: float) -> int:
    return int(round(seconds * US))


# ── where the editor keeps its projects ──

def _local() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))


def editors() -> list[dict]:
    """The installed editors whose project folder exists: CapCut first (Taiwan), then 剪映.
    (Tests replace this one, so no test film lands in the owner's project list.)"""
    return _find_editors()


def _find_editors() -> list[dict]:
    out = []
    for app, sub, exe in (("CapCut", "CapCut", "CapCut.exe"), ("剪映", "JianyingPro", "JianyingPro.exe")):
        root = _local() / sub / "User Data" / "Projects" / "com.lveditor.draft"
        if root.is_dir():
            out.append({"app": app, "root": root, "exe": exe, "version": _version(_local() / sub / "Apps")})
    return out


def _version(apps: Path) -> str:
    try:
        names = [p.name for p in apps.iterdir() if p.is_dir() and p.name[:1].isdigit()]
    except OSError:
        return ""
    return max(names, key=lambda v: [int(x) if x.isdigit() else 0 for x in v.split(".")], default="")


def _running(exe: str) -> bool:
    try:
        import subprocess

        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/NH"], capture_output=True,
                             text=True, timeout=10, creationflags=0x08000000).stdout
        return exe.lower() in out.lower()
    except Exception:  # noqa: BLE001 - unknown is treated as not running
        return False


def _free_name(root: Path, name: str) -> str:
    safe = "".join(ch for ch in name if ch not in '\\/:*?"<>|').strip() or "小言影片"
    if not (root / safe).exists():
        return safe
    k = 2
    while (root / f"{safe} ({k})").exists():
        k += 1
    return f"{safe} ({k})"


# ── the draft's parts ──

def _segment(material_id: str, start: float, seconds: float, *, refs: list, source: Optional[tuple],
             clip: Optional[dict], volume: float = 1.0, keyframes: Optional[list] = None,
             speed: float = 1.0) -> dict:
    return {
        "enable_adjust": True, "enable_color_correct_adjust": False, "enable_color_curves": True,
        "enable_color_match_adjust": False, "enable_color_wheels": True, "enable_lut": True,
        "enable_smart_color_adjust": False, "last_nonzero_volume": 1.0, "reverse": False,
        "track_attribute": 0, "track_render_index": 0, "visible": True,
        "id": _id(), "material_id": material_id,
        "target_timerange": {"start": _us(start), "duration": _us(seconds)},
        "source_timerange": {"start": _us(source[0]), "duration": _us(source[1])} if source else None,
        "common_keyframes": keyframes or [], "keyframe_refs": [],
        "speed": speed, "volume": volume, "extra_material_refs": refs, "is_tone_modify": False,
        "clip": clip, "uniform_scale": {"on": True, "value": 1.0} if clip else None,
        "hdr_settings": {"intensity": 1.0, "mode": 1, "nits": 1000} if clip else None,
    }


def _clip(y: float = 0.0, scale: float = 1.0) -> dict:
    return {"alpha": 1.0, "flip": {"horizontal": False, "vertical": False}, "rotation": 0.0,
            "scale": {"x": scale, "y": scale}, "transform": {"x": 0.0, "y": y}}


def _speed(speed: float = 1.0) -> dict:
    return {"curve_speed": None, "id": _id(), "mode": 0, "speed": speed, "type": "speed"}


def _push_in(seconds: float) -> list:
    """The same slow push-in the film's still pictures had (1.0 -> 1.06 over the scene)."""
    def key(at, value):
        return {"curveType": "Line", "graphID": "", "left_control": {"x": 0.0, "y": 0.0},
                "right_control": {"x": 0.0, "y": 0.0}, "id": _id(), "time_offset": at, "values": [value]}

    return [{"id": _id(), "keyframe_list": [key(0, 1.0), key(_us(seconds), 1.06)], "material_id": "",
             "property_type": "KFTypeScaleX"}]


def _media_size(path: Path) -> tuple[int, int, float, bool]:
    """(width, height, seconds, is_picture)."""
    if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        from PIL import Image

        with Image.open(path) as im:
            return im.width, im.height, 0.0, True
    from app.media import video_editor as ve

    info = ve.probe(path)
    return int(info.get("width") or 0), int(info.get("height") or 0), float(info.get("duration") or 0), False


def _sound_seconds(path: Path) -> float:
    try:
        with wave.open(str(path)) as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:  # noqa: BLE001 - not a wav (Lyria's music is mp3): ask the decoder.
        import av   # not ve.probe: it wants pictures and refuses a sound-only file

        with av.open(str(path)) as box:
            if box.duration:
                return box.duration / 1_000_000
            stream = next((s for s in box.streams if s.type == "audio"), None)
            return float(stream.duration * stream.time_base) if stream is not None and stream.duration else 0.0


def _text_material(words: Words, height: int) -> dict:
    title = words.kind == "title"
    size = 13.0 if title else 8.0
    content = {"styles": [{"fill": {"alpha": 1.0, "content": {"render_type": "solid",
                                                              "solid": {"alpha": 1.0, "color": [1.0, 1.0, 1.0]}}},
                           "range": [0, len(words.text)], "size": size, "bold": title, "italic": False,
                           "underline": False,
                           "strokes": [{"content": {"solid": {"alpha": 1.0, "color": [0.0, 0.0, 0.0]}},
                                        "width": 0.08}]}],
               "text": words.text}
    return {"id": _id(), "content": json.dumps(content, ensure_ascii=False), "typesetting": 0,
            "alignment": 1, "letter_spacing": 0.0, "line_spacing": 0.02, "line_feed": 1,
            "line_max_width": 0.82, "force_apply_line_max_width": False, "check_flag": 15,
            "type": "subtitle" if not title else "text", "global_alpha": 1.0}


def _template() -> dict:
    return {
        "canvas_config": {"height": 1080, "ratio": "original", "width": 1920},
        "color_space": 0,
        "config": {"adjust_max_index": 1, "attachment_info": [], "combination_max_index": 1,
                   "export_range": None, "extract_audio_last_index": 1, "lyrics_recognition_id": "",
                   "lyrics_sync": True, "lyrics_taskinfo": [], "maintrack_adsorb": True,
                   "material_save_mode": 0, "multi_language_current": "none", "multi_language_list": [],
                   "multi_language_main": "none", "multi_language_mode": "none",
                   "original_sound_last_index": 1, "record_audio_last_index": 1, "sticker_max_index": 1,
                   "subtitle_keywords_config": None, "subtitle_recognition_id": "", "subtitle_sync": True,
                   "subtitle_taskinfo": [], "system_font_list": [], "video_mute": False,
                   "zoom_info_params": None},
        "cover": None, "create_time": 0, "duration": 0, "extra_info": None, "fps": 30.0,
        "free_render_index_mode_on": False, "group_container": None, "id": _id(),
        "keyframe_graph_list": [],
        "keyframes": {k: [] for k in ("adjusts", "audios", "effects", "filters", "handwrites", "stickers",
                                      "texts", "videos")},
        "last_modified_platform": {"app_id": 3704, "app_source": "lv", "app_version": "5.9.0", "os": "windows"},
        "platform": {"app_id": 3704, "app_source": "lv", "app_version": "5.9.0", "os": "windows"},
        "materials": {k: [] for k in (
            "ai_translates", "audio_balances", "audio_effects", "audio_fades", "audio_track_indexes", "audios",
            "beats", "canvases", "chromas", "color_curves", "digital_humans", "drafts", "effects", "flowers",
            "green_screens", "handwrites", "hsl", "images", "log_color_wheels", "loudnesses",
            "manual_deformations", "masks", "material_animations", "material_colors", "multi_language_refs",
            "placeholders", "plugin_effects", "primary_color_wheels", "realtime_denoises", "shapes",
            "smart_crops", "smart_relights", "sound_channel_mappings", "speeds", "stickers", "tail_leaders",
            "text_templates", "texts", "time_marks", "transitions", "video_effects", "video_trackings",
            "videos", "vocal_beautifys", "vocal_separations")},
        "mutable_config": None, "name": "", "new_version": "110.0.0", "relationships": [],
        "render_index_track_mode_on": False, "retouch_cover": None, "source": "default",
        "static_cover_image_path": "", "time_marks": None, "tracks": [], "update_time": 0, "version": 360000,
    }


# Which app a draft says made it. A CapCut draft that says 剪映 (app_source "lv") was refused
# by CapCut 7.1 as 「目前的專案來自異常路徑」 (2026-10-27).
_PLATFORMS = {"CapCut": ({"app_id": 359289, "app_source": "cc", "app_version": "6.7.0", "os": "windows"},
                         "140.0.0"),
              "剪映": ({"app_id": 3704, "app_source": "lv", "app_version": "5.9.0", "os": "windows"}, "110.0.0")}


def content(tl: Timeline, media: dict, app: str = "CapCut") -> dict:
    """The draft_content.json for the timeline; `media` maps each source path to its copy."""
    doc = _template()
    platform, new_version = _PLATFORMS.get(app, _PLATFORMS["CapCut"])
    doc["platform"] = dict(platform)
    doc["last_modified_platform"] = dict(platform)
    doc["new_version"] = new_version
    doc["path"] = ""
    doc["draft_type"] = "video"
    doc["canvas_config"] = {"width": tl.width, "height": tl.height, "ratio": "original"}
    doc["fps"] = float(tl.fps)
    doc["duration"] = _us(tl.seconds)
    mats = doc["materials"]
    tracks = []

    main = []
    for p in tl.pieces:
        w, h, length, still = _media_size(p.path)
        mat_id = _id()
        mats["videos"].append({
            "audio_fade": None, "category_id": "", "category_name": "local", "check_flag": 63487,
            "crop": {"upper_left_x": 0.0, "upper_left_y": 0.0, "upper_right_x": 1.0, "upper_right_y": 0.0,
                     "lower_left_x": 0.0, "lower_left_y": 1.0, "lower_right_x": 1.0, "lower_right_y": 1.0},
            "crop_ratio": "free", "crop_scale": 1.0,
            "duration": PHOTO_DURATION if still else _us(length), "height": h, "id": mat_id,
            "local_material_id": "", "material_id": mat_id, "material_name": p.path.name, "media_path": "",
            "path": str(media[p.path]).replace("\\", "/"), "type": "photo" if still else "video", "width": w})
        rate = 1.0 if still else max(0.1, float(p.speed or 1.0))
        speed = _speed(rate)
        mats["speeds"].append(speed)
        main.append(_segment(mat_id, p.start, p.seconds, refs=[speed["id"]],
                             source=(p.source_start, p.seconds * rate), clip=_clip(), volume=p.volume,
                             keyframes=_push_in(p.seconds) if (still and p.push_in) else None, speed=rate))
    tracks.append({"type": "video", "name": "", "segments": main})

    for s in tl.sounds:
        mat_id = _id()
        mats["audios"].append({
            "app_id": 0, "category_id": "", "category_name": "local", "check_flag": 3,
            "copyright_limit_type": "none", "duration": _us(_sound_seconds(s.path)), "effect_id": "",
            "formula_id": "", "id": mat_id, "local_material_id": mat_id, "music_id": mat_id,
            "name": s.name or s.path.name, "path": str(media[s.path]).replace("\\", "/"), "source_platform": 0,
            "type": "extract_music", "wave_points": []})
        speed = _speed()
        mats["speeds"].append(speed)
        refs = [speed["id"]]
        if s.fade_out > 0:
            fade = {"id": _id(), "fade_in_duration": 0, "fade_out_duration": _us(s.fade_out), "fade_type": 0,
                    "type": "audio_fade"}
            mats["audio_fades"].append(fade)
            refs.append(fade["id"])
        seg = _segment(mat_id, s.start, s.seconds, refs=refs, source=(s.source_start, s.seconds), clip=None,
                       volume=s.volume)
        tracks.append({"type": "audio", "name": s.name, "segments": [seg]})

    for kind, y in (("subtitle", -0.8), ("title", 0.62)):
        segs = []
        last_end = 0.0
        for w in sorted((w for w in tl.words if w.kind == kind), key=lambda w: w.start):
            start = max(w.start, last_end)           # a text track's pieces never overlap
            if w.end - start < 0.2:
                continue
            mat = _text_material(w, tl.height)
            mats["texts"].append(mat)
            segs.append(_segment(mat["id"], start, w.end - start, refs=[], source=None, clip=_clip(y)))
            last_end = w.end
        if segs:
            tracks.append({"type": "text", "name": "字幕" if kind == "subtitle" else "標題", "segments": segs})

    out = []
    for order, t in enumerate(tracks):
        for seg in t["segments"]:
            seg["render_index"] = order
            seg["track_render_index"] = 0
        out.append({"attribute": 0, "flag": 0, "id": _id(), "is_default_name": not t["name"],
                    "name": t["name"], "segments": t["segments"], "type": t["type"]})
    doc["tracks"] = out
    return doc


def _meta(seconds: float, draft_id: str, has_cover: bool) -> dict:
    """The project's own card. Its folder, root and name are left for the editor to fill in:
    a draft that named them itself - and said 剪映 made it - was refused by CapCut 7.1 / 9.6
    as 「目前的專案來自異常路徑」 (2026-10-27); with them empty it opened and saved."""
    now = int(time.time() * US)
    return {
        "cloud_package_completed_time": "", "draft_cloud_capcut_purchase_info": "",
        "draft_cloud_last_action_download": False, "draft_cloud_materials": [], "draft_cloud_purchase_info": "",
        "draft_cloud_template_id": "", "draft_cloud_tutorial_info": "", "draft_cloud_videocut_purchase_info": "",
        "draft_cover": "draft_cover.jpg" if has_cover else "",
        "draft_deeplink_url": "",
        "draft_enterprise_info": {"draft_enterprise_extra": "", "draft_enterprise_id": "",
                                  "draft_enterprise_name": "", "enterprise_material": []},
        "draft_fold_path": "", "draft_id": draft_id,
        "draft_is_ai_packaging_used": False, "draft_is_ai_shorts": False, "draft_is_ai_translate": False,
        "draft_is_article_video_draft": False, "draft_is_from_deeplink": "false", "draft_is_invisible": False,
        "draft_materials": [{"type": t, "value": []} for t in (0, 1, 2, 3, 6, 7, 8)],
        "draft_materials_copied_info": [], "draft_name": "", "draft_new_version": "",
        "draft_removable_storage_device": "", "draft_root_path": "", "draft_segment_extra_info": [],
        "draft_type": "", "tm_draft_cloud_completed": "", "tm_draft_cloud_modified": 0,
        "tm_draft_create": now, "tm_draft_modified": now, "tm_draft_removed": 0, "tm_duration": _us(seconds),
    }


def _stays_where_it_is(src: Path) -> bool:
    """The owner's own footage is used where it is (a party's recordings are gigabytes); what
    小言 made - pictures, narration, music under its data folder or the temp folder, which is
    cleaned up later - is copied into the project."""
    import tempfile

    from app import paths

    try:
        here = Path(src).resolve()
        for made in (Path(paths.DATA_ROOT), Path(tempfile.gettempdir())):
            if here.is_relative_to(made.resolve()):
                return False
    except (OSError, ValueError):
        return False
    return True


def from_layout(name: str, layout: dict, width: int, height: int, cover: Optional[Path] = None) -> Timeline:
    """An edit's cut (video_editor.edit's `layout`) as a timeline: each piece back to back on
    the main track at its speed, the narration and music on their own tracks, every subtitle
    and the title as text. Effects drawn by 小言 (punch-ins, letter effects, stickers) are
    not the editor's and stay out."""
    total = float(layout.get("total") or 0)
    rows = layout.get("clips") or []
    pieces = []
    for k, c in enumerate(rows):
        begin = float(c["film_start"])
        end = float(rows[k + 1]["film_start"]) if k + 1 < len(rows) else total
        seconds = max(0.0, min(end, begin + float(c["film_seconds"])) - begin)
        if not c.get("image"):
            seconds = min(seconds, max(0.0, (float(c["end"]) - float(c["start"])) / float(c["speed"] or 1.0)))
        if seconds < 0.05:
            continue
        pieces.append(Piece(Path(c["path"]), begin, seconds, source_start=float(c["start"]),
                            push_in=bool(c.get("image")), speed=float(c["speed"] or 1.0),
                            volume=float(layout.get("original_volume", 1.0))))
    words = [Words(w["text"].replace("／", "\n"), float(w["start"]), min(total, float(w["end"])))
             for w in layout.get("captions") or [] if w.get("text")]
    if layout.get("title"):
        words.append(Words(str(layout["title"]).replace("／", "\n"), 0.2,
                           min(total, float(layout.get("title_seconds") or 3.0)), "title"))
    sounds = []
    if layout.get("voiceover") and Path(layout["voiceover"]).exists():
        sounds.append(Sound(Path(layout["voiceover"]), 0.0, min(total, _sound_seconds(Path(layout["voiceover"]))),
                            1.0, "旁白"))
    if layout.get("music") and Path(layout["music"]).exists():
        music = Path(layout["music"])
        start = float(layout.get("music_start") or 0.0)
        sounds.append(Sound(music, 0.0, min(total, max(0.0, _sound_seconds(music) - start)),
                            float(layout.get("music_volume") or 0.5), "配樂", fade_out=1.0, source_start=start))
    return Timeline(name=name, width=width, height=height, seconds=total, fps=int(layout.get("fps") or 30),
                    pieces=pieces, sounds=sounds, words=words, cover=cover)


def write(tl: Timeline, editor: Optional[dict] = None) -> dict:
    """Write the timeline as a new project of the editor. Returns {app, name, folder, running}
    or raises OSError. Never replaces an existing project, never touches the editor's own
    project list: CapCut finds a new project folder by itself, even while it is open."""
    editor = editor or (editors() or [None])[0]
    if editor is None:
        raise FileNotFoundError("沒有找到 CapCut 或剪映。")
    root = Path(editor["root"])
    name = _free_name(root, tl.name)
    folder = root / name
    store = folder / "小言素材"
    store.mkdir(parents=True)
    try:
        media = {}
        used = set()
        for src in [p.path for p in tl.pieces] + [s.path for s in tl.sounds]:
            if src in media:
                continue
            if _stays_where_it_is(src):
                media[src] = src
                continue
            dest = store / src.name
            k = 2
            while dest.name in used:
                dest = store / f"{src.stem}_{k}{src.suffix}"
                k += 1
            used.add(dest.name)
            shutil.copy2(src, dest)
            media[src] = dest
        if tl.cover is not None and Path(tl.cover).exists():
            try:
                from PIL import Image

                with Image.open(tl.cover) as im:
                    im.convert("RGB").save(folder / "draft_cover.jpg", quality=88)
            except Exception:  # noqa: BLE001 - a project without its cover still opens
                pass
        doc = content(tl, media, editor["app"])
        (folder / "draft_content.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        meta = _meta(tl.seconds, _id(), has_cover=(folder / "draft_cover.jpg").exists())
        (folder / "draft_meta_info.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return {"app": editor["app"], "name": name, "folder": str(folder), "running": _running(editor["exe"]),
            "pieces": len(tl.pieces), "sounds": len(tl.sounds), "words": len(tl.words)}


# ── the cut kept, for a project asked for after the film ──

TIMELINES_KEPT = 30


def _timelines() -> Path:
    from app import paths

    return Path(paths.DATA_ROOT) / "editor_timelines"


def _timeline_file(film: Path) -> Path:
    import hashlib

    key = os.path.normcase(str(Path(film).resolve()))
    return _timelines() / (hashlib.sha1(key.encode("utf-8")).hexdigest()[:20] + ".json")


def remember(film: Path, tl: Timeline) -> None:
    """Keep the film's timeline, so 「我要剪映專案」 said AFTER the film is written from it in a
    second - live it was answered by cutting the whole film again, and the turn ran out of
    time (2026-10-27). Only the newest few are kept."""
    from dataclasses import asdict

    from app.files import atomic

    try:
        _timelines().mkdir(parents=True, exist_ok=True)
        atomic.write_text(_timeline_file(film), json.dumps(asdict(tl), ensure_ascii=False, default=str))
        kept = sorted(_timelines().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in kept[TIMELINES_KEPT:]:
            old.unlink(missing_ok=True)
    except (OSError, TypeError, ValueError):
        pass


def remembered(film: Path) -> Optional[Timeline]:
    """The timeline kept for this film, or None (an older film, or none kept)."""
    try:
        raw = json.loads(_timeline_file(film).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        return Timeline(
            name=str(raw["name"]), width=int(raw["width"]), height=int(raw["height"]),
            seconds=float(raw["seconds"]), fps=int(raw.get("fps") or 30),
            pieces=[Piece(**{**p, "path": Path(p["path"])}) for p in raw.get("pieces") or []],
            sounds=[Sound(**{**s, "path": Path(s["path"])}) for s in raw.get("sounds") or []],
            words=[Words(**w) for w in raw.get("words") or []],
            cover=Path(raw["cover"]) if raw.get("cover") else None)
    except (KeyError, TypeError, ValueError):
        return None


def missing_media(tl: Timeline) -> list[str]:
    """Pictures or clips of the timeline no longer on disk (the narration and music missing
    only leave their track out)."""
    return [p.path.name for p in tl.pieces if not Path(p.path).exists()]


def without_missing_sounds(tl: Timeline) -> Timeline:
    tl.sounds = [s for s in tl.sounds if Path(s.path).exists()]
    if tl.cover is not None and not Path(tl.cover).exists():
        tl.cover = None
    return tl
