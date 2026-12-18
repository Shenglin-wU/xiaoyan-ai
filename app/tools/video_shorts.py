"""video_shorts - one long talk, interview, live stream or class cut into several short videos.

AutoClip's idea (MIT, see app.media.shorts_picker): hear the long video once, let the model
propose stand-alone moments with a score, hold every cut to real sentences, then make each
moment a finished short through the same video_edit everyone else uses (high-view dressing,
subtitles, hook title, cover) and write a post for each platform. The posts are saved
beside the videos as a text file, so they can be pasted when uploading.
"""

from __future__ import annotations

from pathlib import Path

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _clock(seconds: float) -> str:
    m, s = divmod(int(round(seconds)), 60)
    return f"{m}:{s:02d}"


def _shorts(payload: dict, *, edit=None, hear=None, ask=None) -> ToolResult:
    from app.agent import progress_bus
    from app.media import shorts_picker
    from app.media import video_transcript as vt
    from app.tools import video

    raw = str(payload.get("path") or "").strip()
    if raw.lower().startswith(("http://", "https://")):
        fetched, why, _got = video._fetch_link(raw)
        if fetched is None:
            return results.fail("download_failed", why)
        raw = str(fetched)
    path = video._readable(raw)
    if path is None:
        return results.fail("no_readable_video", f"這支影片我讀不到：{raw or '沒有給檔案'}")
    count = max(1, min(6, int(payload.get("count") or 3)))
    min_s = max(8.0, float(payload.get("min_seconds") or 15))
    max_s = min(180.0, max(min_s + 5, float(payload.get("max_seconds") or 60)))

    progress_bus.report("聽影片在說什麼…")
    hearer = hear if hear is not None else video._transcriber(words=True)
    if hearer is None and vt.cached(path) is None:
        return results.fail("whisper_engine_not_installed",
                            "這台電腦沒有語音辨識引擎、也還沒設定 Gemini 金鑰，聽不出影片在說什麼。")
    try:
        heard = vt.transcript(path, hearer)
    except Exception as exc:  # noqa: BLE001 - never invent what was said
        return results.fail("transcribe_failed", f"影片的聲音沒聽成（{type(exc).__name__}）。")
    if not heard.get("ok"):
        # Not hearing is not 「nobody talks」: a paused key was reported as a silent film.
        from app.agent.providers.gemini import SPEND_CAP_MESSAGE

        if heard.get("error") == "no_sound":
            return results.fail("no_sound", "這支影片沒有聲音，沒辦法照內容挑段落。")
        return results.fail(str(heard.get("error") or "transcribe_failed"),
                            "聽不了影片的聲音：" + SPEND_CAP_MESSAGE if heard.get("error") == "spend_cap"
                            else "影片的聲音這次沒聽成（AI 語音辨識沒有回應），稍後再試一次。")
    if not heard.get("segments"):
        return results.fail("no_speech", "這支影片裡沒聽到有人說話，沒辦法照內容挑段落；"
                                         "要剪精華的話可以改用 video_edit 的 highlight_seconds。")

    progress_bus.report("挑出能單獨成片的段落…")
    picked = shorts_picker.pick(heard["segments"], count=count, min_s=min_s, max_s=max_s, ask=ask)
    if not picked["ok"]:
        why = {"no_model": "要用 AI 讀逐字稿挑段落，但目前連不上 Gemini（或還沒設定金鑰）。",
               "too_short": f"這支影片講話的部分不到 {int(min_s * 1.5)} 秒，切不出好幾支短影音。",
               "nothing_stands_alone": "讀完逐字稿，沒有找到能單獨講得通的段落。",
               }.get(picked["reason"], "沒挑出能用的段落。")
        return results.fail(picked["reason"] or "nothing_picked", why)

    make = edit or video._video_edit
    stem = path.stem
    made, extra, lines, failed = [], [], [], []
    for i, clip in enumerate(picked["clips"], start=1):
        progress_bus.report(f"剪第 {i}/{len(picked['clips'])} 支…")
        request = {"clips": [{"path": str(path), "start": clip["start"], "end": clip["end"]}],
                   "edit_style": "viral", "tighten": True, "cover": True,
                   # The picked piece already opens on a strong sentence; a cold open replayed
                   # one later line first and it was heard (and read) twice (2026-10-27).
                   "hook": False,
                   "aspect": str(payload.get("aspect") or "9:16"),
                   "name": f"{stem}_短影音{i}"}
        if clip["hook"]:
            request["title"] = clip["hook"]
        for key in ("path_out", "music_mood", "no_text", "caption_style"):
            if payload.get(key):
                request["path" if key == "path_out" else key] = payload[key]
        try:
            r = make(request)
        except Exception as exc:  # noqa: BLE001 - one clip failing leaves the others
            r = results.fail("video_edit_failed", type(exc).__name__)
        if not getattr(r, "success", False):
            failed.append(f"第 {i} 支（{_clock(clip['start'])}–{_clock(clip['end'])}）："
                          f"{getattr(r, 'summary', '') or getattr(r, 'error_message', '')}"[:120])
            continue
        data = r.data or {}
        out = Path(data["local_path"])
        # Whether this short really has subtitles: its .srt rides along when it does.
        subbed = any(str(f.get("local_path") or "").lower().endswith(".srt") for f in data.get("extra_files") or [])
        made.append({**clip, "file": str(out), "seconds": data.get("seconds"), "subtitled": subbed})
        extra.append({"local_path": str(out), "mime_type": "video/mp4", "artifact_type": "video"})
        extra += [f for f in data.get("extra_files") or [] if f.get("local_path")]
        posts = "\n".join(f"【{k}】{v}" for k, v in clip["posts"].items())
        lines.append(f"短影音 {i}：{out.name}（原片 {_clock(clip['start'])}–{_clock(clip['end'])}，"
                     f"分數 {clip['score']}{'，補位' if clip.get('backfill') else ''}）\n"
                     f"標題：{clip['hook']}\n為什麼挑這段：{clip['why']}\n{posts}")
    if not made:
        return results.fail("video_edit_failed", "段落挑好了，但剪輯沒有成功：" + "；".join(failed))

    copy_file = Path(made[0]["file"]).with_name(f"{stem}_短影音發文文案.txt")
    try:
        copy_file.write_text("\n\n".join(lines) + "\n", encoding="utf-8")
        extra.append({"local_path": str(copy_file), "mime_type": "text/plain", "artifact_type": "file"})
    except OSError:
        copy_file = None
    # Said per short, from what each one really got: 「都有字幕」 was claimed for a short
    # whose subtitles had been left out (2026-10-27).
    every = all(m.get("subtitled") for m in made)
    summary = (f"從「{path.name}」剪出 {len(made)} 支短影音（{payload.get('aspect') or '9:16'}，"
               + ("都有字幕、標題和封面" if every else "都有標題和封面") + "）：\n" + "\n".join(
                   f"{i}. {Path(m['file']).name}：「{m['hook']}」，原片 {_clock(m['start'])}–{_clock(m['end'])}，"
                   f"約 {m.get('seconds') or round(m['end'] - m['start'])} 秒"
                   + ("" if m.get("subtitled") or every else "（這支沒有加字幕）")
                   for i, m in enumerate(made, start=1)))
    if any(m.get("backfill") for m in made):
        summary += "\n（分數沒到 0.7 的是補位的，吸引力可能弱一點。）"
    if copy_file:
        summary += f"\n每支的抖音、IG、YouTube Shorts 發文文案存在「{copy_file.name}」，上傳時直接複製。"
    if failed:
        summary += "\n沒剪成的：" + "；".join(failed)
    first = made[0]["file"]
    return results.ok(summary, {"local_path": first, "mime_type": "video/mp4", "artifact_type": "video",
                                "shorts": made, "extra_files": [e for e in extra if e["local_path"] != first],
                                "posts_file": str(copy_file) if copy_file else ""},
                      executed=True, verified=True,
                      verification_evidence=[f"shorts_made:{len(made)}"] + [f"mp4:{Path(m['file']).name}"
                                                                             for m in made])


def _map(args: dict) -> dict:
    return {k: args.get(k) for k in ("path", "count", "min_seconds", "max_seconds", "aspect",
                                     "path_out", "music_mood", "no_text", "caption_style")}


register(ToolSpec(
    name="video_shorts",
    description=("把一支長影片（訪談、直播、Podcast、課程、說明會，或貼影片網址）自動切成好幾支短影音："
                 "先聽逐字稿，挑出能單獨講得通、開頭就抓人的段落（切點對齊整句），每段剪成直式短影音"
                 "（高流量字幕、大標題、封面），再幫每支寫抖音、IG、YouTube Shorts 的發文文案，存成文字檔。"
                 "使用者說「剪成幾支短影音」「切成短片」「把這集剪精華」就用這個；只要一支就用 video_edit。"),
    parameters_schema={"type": "object", "required": ["path"], "properties": {
        "path": {"type": "string", "description": "長影片的完整路徑，或影片網址"},
        "count": {"type": "integer", "description": "要幾支（預設 3，最多 6）"},
        "min_seconds": {"type": "number", "description": "每支最短幾秒（預設 15）"},
        "max_seconds": {"type": "number", "description": "每支最長幾秒（預設 60）"},
        "aspect": {"type": "string", "description": "畫面比例（預設 9:16 直式）"},
        "path_out": {"type": "string", "description": "要存在哪個資料夾（選填）"},
        "music_mood": {"type": "string", "description": "配樂情緒（選填）"},
        "no_text": {"type": "boolean", "description": "不要在影片上打字"},
        "caption_style": {"type": "string", "description": "字幕樣式（選填，同 video_edit）"}}},
    handler=_shorts, capability=lambda: __import__("app.tools.video", fromlist=["x"])._available(),
    payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="media",
    capability_category="create",
))
