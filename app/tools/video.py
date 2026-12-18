"""video_find / video_info / video_transcript / video_timeline / video_edit — find,
look at, listen to and edit the owner's videos.

The engine is app.media (PyAV with its own FFmpeg): nothing is uploaded and nothing
extra is installed. A video is read wherever any file tool may read (the user's own
folders and drives, never system or secret places) plus 小言's own uploads and
output. The result goes where office files go: the path asked for when it is in an
authorised folder, else the output folder, never over an existing file.
"""

from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    try:
        import av  # noqa: F401
        from PIL import Image  # noqa: F401
        return "libx264" in av.codecs_available or "h264_mf" in av.codecs_available
    except Exception:  # noqa: BLE001
        return False


def _readable(raw) -> Path | None:
    """A video or photo the owner pointed at: anywhere a file tool may read (the
    user's folders and drives), never system or secret places, plus 小言's own."""
    from app.media.video_finder import readable

    text = str(raw or "").strip().strip('"')
    if not text:
        return None
    path = Path(text)
    if not path.is_absolute() or not path.exists() or not path.is_file():
        return None
    return path.resolve() if readable(path) else None


def _number(value, default=None):
    if value in (None, ""):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _length(seconds) -> str:
    if not seconds:
        return ""
    s = int(round(float(seconds)))
    return f"{s // 60}:{s % 60:02d}"


# ── find ────────────────────────────────────────────────────────────────────

def _video_find(payload: dict) -> ToolResult:
    from app.media import video_editor as ve
    from app.media import video_finder as vf
    from app.tools import office

    folders = [str(f) for f in payload.get("folders") or [] if str(f).strip()]
    folders = [f for f in folders if vf.readable(Path(f))]
    within = _number(payload.get("within_days"))
    kind = str(payload.get("kind") or "video")
    kind = kind if kind in vf.KINDS else "video"
    noun = {"video": "影片", "audio": "音樂／聲音檔", "image": "照片"}[kind]
    found = vf.find(query=str(payload.get("query") or ""), on_date=str(payload.get("on_date") or ""),
                    within_days=int(within) if within else None, folders=folders or None,
                    limit=int(_number(payload.get("limit"), 6) or 6), kind=kind)
    if not found["candidates"]:
        where = "、".join(Path(r).name or r for r in found["roots"][:6])
        more = "（找到一半時間到了，有些地方還沒看）" if found["timed_out"] else ""
        return results.fail("no_video_found",
                            f"在{where}等地方沒找到符合的{noun}{more}。可以告訴我大概的檔名、日期或放在哪個資料夾。",
                            data={"scanned": found["scanned"], "roots": found["roots"]})
    rows = []
    for f in found["candidates"]:
        info = {}
        if kind != "audio":
            try:
                info = ve.probe(f.path)
            except ve.VideoEditError:
                info = {}
        rows.append({"path": str(f.path), "name": f.path.name, "is_dir": False,
                     "folder": str(f.path.parent),
                     "when": datetime.fromtimestamp(f.modified).strftime("%m/%d %H:%M"),
                     "modified": datetime.fromtimestamp(f.modified).isoformat(timespec="minutes"),
                     "size_mb": round(f.size / 1_048_576, 1),
                     "seconds": info.get("duration"), "length": _length(info.get("duration")),
                     "width": info.get("width"), "height": info.get("height"),
                     "has_audio": info.get("has_audio")})
    from app.media import edit_history

    ours = edit_history.made_here([r["path"] for r in rows])
    for r in rows:
        r["made_by_xiaoyan"] = r["path"] in ours
    sheet = (vf.contact_sheet(rows, office._out_dir() / f"影片候選_{int(time.time())}.png")
             if kind == "video" else None)
    lines = [f"{i}. {r['name']}（{r['when']}，{r['length'] or '?'}，{r['folder']}）"
             + (edit_history.MADE_NOTE if r["made_by_xiaoyan"] else "")
             for i, r in enumerate(rows, 1)]
    summary = (f"找到 {found['total']} 個符合的{noun}，最符合的 {len(rows)} 個："
               + "；".join(lines) + "。" + ("縮圖已排成一張圖，編號對應上面。" if sheet else ""))
    data = {"matches": rows, "total": found["total"]}
    if sheet:
        data.update(local_path=str(sheet), mime_type="image/png", artifact_type="image",
                    filename=sheet.name)
    return results.ok(summary, data, executed=True, verified=True,
                      verification_evidence=[f"scanned={found['scanned']}", "probed_locally"])


# ── look ────────────────────────────────────────────────────────────────────

def _video_info(payload: dict) -> ToolResult:
    from app.media import video_editor as ve

    rows, missing = [], []
    for raw in payload.get("paths") or []:
        path = _readable(raw)
        if path is None:
            missing.append(str(raw))
            continue
        try:
            rows.append({"path": str(path), "name": path.name, **ve.probe(path)})
        except ve.VideoEditError as exc:
            missing.append(f"{Path(str(raw)).name}（{exc}）")
    if not rows:
        return results.fail("no_readable_video",
                            "這些檔案我讀不到（不存在，或在系統保護的位置）："
                            + "、".join(missing or ["沒有給檔案"]))
    from app.media import edit_history

    ours = edit_history.made_here([r["path"] for r in rows])
    for r in rows:
        r["made_by_xiaoyan"] = r["path"] in ours
    lines = [f"{r['name']}：" + (f"{r['duration']} 秒，" if r.get("duration") else "圖片，")
             + f"{r['width']}x{r['height']}" + ("，有聲音" if r.get("has_audio") else "，沒有聲音")
             + (edit_history.MADE_NOTE if r["made_by_xiaoyan"] else "")
             for r in rows]
    summary = "；".join(lines) + ("。讀不到：" + "、".join(missing) if missing else "。")
    data = {"videos": rows, "unreadable": missing}
    if payload.get("watch"):
        # Look at the pictures before writing a single line: what happens in each clip,
        # where it peaks, the best seconds to open with and lines that match the footage.
        from app.media import footage_watch

        seen = footage_watch.watch([r["path"] for r in rows if r.get("kind") == "video"])
        if seen.get("available"):
            data["watched"] = {k: seen.get(k) for k in ("clips", "hook", "order", "captions", "files")}
            told = []
            for c in seen.get("clips") or []:
                name = Path(seen["files"][c["index"]]).name
                peaks = "；".join(f"{m['t']:g}秒 {m['what']}" for m in c["moments"])
                told.append(f"{name}：{c['summary']}" + (f"（精彩：{peaks}）" if peaks else ""))
            hook = seen.get("hook")
            if hook:
                told.append(f"最適合當開頭鉤子：{Path(seen['files'][hook['index']]).name} 的 {hook['t']:g} 秒起 "
                            f"{hook['seconds']:g} 秒，標題可用「{hook['text']}」")
            if seen.get("order"):
                told.append("由平到嗨的順序：" + "、".join(Path(seen["files"][i]).name for i in seen["order"]))
            if seen.get("captions"):
                told.append("對得上畫面的字幕參考：" + "／".join(
                    f"{Path(seen['files'][c['index']]).name} {c['t']:g}秒「{c['text']}」" for c in seen["captions"][:10]))
            summary += "\n我看過畫面了：" + "\n".join(told) + (
                "\n剪的時候字幕照畫面實際內容寫、照這個順序排；不用自己加鉤子，video_edit 會自動把精彩的秒數放到開頭。"
                "熱門短影音每個畫面平均停約 2.7 秒（多在 2 到 5 秒）：每段只剪精彩時刻前後那幾秒，"
                "一段很長的素材拆成幾小段，不要整段放。")
        else:
            summary += f"\n（這次沒辦法看畫面：{seen.get('reason')}）"
    if payload.get("understand"):
        # 「這支影片適合什麼字幕／特效？」: watch it and say, as video_edit would choose.
        from app.media import footage_read
        from app.media import video_transcript as vt

        hear = _transcriber(words=True)
        for r in rows:
            if r.get("kind") == "video" and hear is not None and vt.cached(Path(r["path"])) is None:
                vt.transcript(Path(r["path"]), hear)
        profile = footage_read.read([Path(r["path"]) for r in rows], vt.known_words)
        rec = footage_read.recommend(profile)
        data.update(profile=profile, recommendation=rec)
        summary += f"內容：{footage_read.describe(profile)}。{rec['reason']}"
    return results.ok(summary, data, executed=True, verified=True, verification_evidence=["probed_locally"])


# ── edit ────────────────────────────────────────────────────────────────────

def _quoted(line: str, limit: int = 18) -> str:
    """A line short enough to quote, cut where a clause ends (「…開架1380萬,每坪」 stopped
    two characters into the next one)."""
    line = str(line or "").strip()
    if len(line) <= limit:
        return line
    cut = max(line[:limit].rfind(mark) for mark in "，,、；;")
    return (line[:cut] if cut >= 4 else line[:limit]) + "…"


def file_title(title) -> str:
    """A film's title as its file's name: without the 「／」 that marks where the title breaks
    on screen. 「新手買房／看屋三步驟_1794290762.mp4」 was saved, mark and all (Windows allows
    the full-width slash), with a cover and a subtitle file named the same."""
    return re.sub(r"\s*／\s*", "", str(title or "")).strip()


def _script_line(report) -> str:
    """What the script did to the subtitles, said in the reply."""
    if not report:
        return ""
    trouble = {"not_found": "講稿檔案找不到（路徑或檔名可能不對）",
               "unsupported": "這種講稿檔案我讀不了（可以給 .txt、.md、.docx、.pdf，或直接把稿子貼給我）",
               "empty": "講稿檔案裡讀不到文字"}.get(str(report.get("problem") or ""))
    if trouble:
        return trouble + "，字幕先照聽到的放。"
    if report.get("not_this_talk"):
        return "講稿跟影片裡說的對不起來（像是別段的稿），字幕先照聽到的放。"
    if report["matched"] < 0.5 <= float(report.get("heard") or 0.0):
        # A cut of a longer talk: most of the script is simply not in this film.
        line = "字幕照講稿的字放（影片只講到講稿的一部分，講到的都對上了）。"
    else:
        line = f"字幕照講稿的字放（講稿 {int(round(report['matched'] * 100))}% 對得上說話）。"
    extra = [u[2] for u in report.get("unscripted") or [] if len(u[2]) >= 4]
    if extra:
        line += "講稿裡沒有、但影片裡說了的：" + "、".join(f"「{t[:16]}」" for t in extra[:4]) + "（可能是口誤或重講，要剪掉就說）。"
    twice = [r[2] for r in report.get("repeated") or [] if len(r[2]) >= 4]
    if twice:
        line += "講了兩次的：" + "、".join(f"「{t[:16]}」" for t in twice[:4]) + "（字幕都照講稿，要剪掉其中一次就說）。"
    return line


def _transcriber(words: bool = False):
    """Hear a sound file with the local Whisper engine (word times when `words`), or
    Gemini when that engine is not installed; None if neither can. Returns
    {"ok", "segments", "words"}."""
    from app.media import video_transcript as vt

    return vt.default_transcriber(words=words)


# ── what is said ────────────────────────────────────────────────────────────

def _video_transcript(payload: dict) -> ToolResult:
    from app.media import video_transcript as vt

    path = _readable(payload.get("path"))
    if path is None:
        return results.fail("no_readable_video", f"這支影片我讀不到：{payload.get('path') or '沒有給檔案'}")
    hear = _transcriber(words=True)
    if hear is None and vt.cached(path) is None:
        return results.fail("whisper_engine_not_installed",
                            "這台電腦沒有語音辨識引擎、也還沒設定 Gemini 金鑰，聽不出影片在說什麼（可以用「安裝語音引擎」補裝，或到設定填 Gemini 金鑰）。")
    try:
        data = vt.transcript(path, hear)
    except Exception as exc:  # noqa: BLE001 - say it failed; never invent a transcript
        return results.fail("transcribe_failed", f"影片的聲音沒聽成（{type(exc).__name__}）。")
    if not data.get("ok"):
        from app.agent.providers.gemini import SPEND_CAP_MESSAGE

        why = {"no_sound": "這支影片沒有聲音。", "spend_cap": "聽不了影片的聲音：" + SPEND_CAP_MESSAGE}.get(
            data.get("error"), "影片的聲音沒聽成（AI 語音辨識這次沒有回應）。")
        return results.fail(str(data.get("error") or "transcribe_failed"), why)
    start = _number(payload.get("start"), 0.0) or 0.0
    end = _number(payload.get("end"))
    segments = [s for s in data["segments"] if s[1] > start and (end is None or s[0] < end)]
    words = [w for w in data["words"] if w[1] > start and (end is None or w[0] < end)]
    if not segments:
        return results.ok("這段影片裡沒聽到有人說話。", {"segments": [], "words": []},
                          executed=True, verified=True, verification_evidence=["heard_locally"])
    gaps = vt.pauses(words, duration=end or data.get("duration"), begin=start)
    fillers = [(w[0], w[1], w[2]) for w in words if vt.is_filler(w[2])]
    again = vt.retakes(segments)
    sub = {"segments": segments, "words": words}
    summary = "逐字稿（時間是原片的分:秒）：\n" + vt.as_text(sub)
    if gaps:
        longest = sorted(gaps, key=lambda g: g[0] - g[1])[:8]
        summary += "\n停頓超過 0.8 秒：" + "、".join(
            f"{vt._clock(a)}–{vt._clock(b)}（{b - a:.1f} 秒）" for a, b in sorted(longest))
    if fillers:
        summary += f"\n語助詞（嗯、呃…）{len(fillers)} 個。"
    if again:
        summary += "\n可能是重講的地方（前一次多半可以剪掉）：" + "；".join(
            f"{vt._clock(r['start'])}「{r['text']}」，{vt._clock(r['again_at'])} 又說了一次" for r in again[:6])
    summary += ("\n要剪掉停頓和語助詞就用 video_edit 的 tighten；要刪掉某幾句就用 cut_sentences（上面的句子編號），"
                "要刪掉一句裡的某幾個字就用 cut_text（照逐字稿原文抄）；要只留某些話，"
                "就把那幾句的開始、結束秒數當成 clips。給使用者看逐字稿時保留句子編號，他才能說「刪第幾句」。")
    # Numbered as shown, so the reply can be held to the same numbers (loop
    # `_with_sentence_numbers`): 「刪第 3 句」 only works when the owner sees a 3.
    numbered = [[n, str(t)] for n, (_s, _e, t) in enumerate(segments, start=1)]
    r = results.ok(summary, {"segments": segments, "words": words, "pauses": gaps,
                             "sentences": numbered,
                             "filler_count": len(fillers), "retakes": again,
                             "duration": data.get("duration"), "cached": bool(data.get("cached"))},
                   executed=True, verified=True,
                   verification_evidence=[f"segments={len(segments)}", f"words={len(words)}"])
    r.private_keys = ["words"]
    return r


# ── a picture of the timeline ───────────────────────────────────────────────

def _video_timeline(payload: dict) -> ToolResult:
    from app.media import video_timeline as vtl
    from app.media import video_transcript as vt
    from app.tools import office

    path = _readable(payload.get("path"))
    if path is None:
        return results.fail("no_readable_video", f"這支影片我讀不到：{payload.get('path') or '沒有給檔案'}")
    known = vt.cached(path)
    words = known.get("words") if known and known.get("ok") else None
    out = office._out_dir() / f"時間軸_{path.stem[:30]}_{int(time.time())}.png"
    try:
        drawn = vtl.draw(path, out, start=_number(payload.get("start"), 0.0) or 0.0,
                         end=_number(payload.get("end")), words=words)
    except ValueError:
        return results.fail("nothing_to_draw", "這段時間太短，或影片讀不出長度。")
    except Exception as exc:  # noqa: BLE001
        return results.fail("timeline_failed", f"時間軸圖沒有做成（{type(exc).__name__}）。")
    made = Path(drawn["path"])
    summary = (f"{path.name} 從 {vt._clock(drawn['start'])} 到 {vt._clock(drawn['end'])} 的時間軸圖："
               f"上排是畫面、中間是聲音波形、下排是說的字（{drawn['words_shown']} 個）。"
               f"要看圖再決定剪哪裡，就用 read_image 看這張圖：{made}")
    return results.ok(summary, {**drawn, "local_path": str(made), "mime_type": "image/png",
                                "artifact_type": "image", "filename": made.name},
                      executed=True, verified=made.exists(),
                      verification_evidence=[f"png_bytes={made.stat().st_size if made.exists() else 0}"])


# ── tightening talk ─────────────────────────────────────────────────────────

def _tighten(clips: list, max_pause: float, drop_fillers: bool, cut_mistakes: bool = True,
             keep_cuts=()):
    """Each talking clip replaced by its spoken stretches, without the mistakes said in
    it (a false start before the retake, a slip, 「好，再一次」, a last sentence that trails
    off - app/media/speech_mistakes.py). Returns (clips, note) or (None, why) when the
    speech cannot be heard. `keep_cuts` are the numbers of mistakes to leave in, as the
    reply numbered them."""
    from app.media import speech_mistakes
    from app.media import video_editor as ve
    from app.media import video_transcript as vt

    hear = _transcriber(words=True)
    out, cut_seconds, fillers, spoken = [], 0.0, 0, 0
    mistakes: list = []                      # every mistake found, numbered in order
    keep = {int(n) for n in keep_cuts or [] if str(n).strip().isdigit()}
    for clip in clips:
        if clip.is_image:
            out.append(clip)
            continue
        if hear is None and vt.cached(clip.path) is None:
            return None, "這台電腦沒有語音辨識引擎、也還沒設定 Gemini 金鑰，沒辦法照說話內容剪掉停頓和語助詞（可以用「安裝語音引擎」補裝，或到設定填 Gemini 金鑰）。"
        data = vt.transcript(clip.path, hear)
        if not data.get("ok") or not data.get("words"):
            out.append(clip)                     # nothing said: the clip stays as it is
            continue
        end = clip.end if clip.end is not None else data.get("duration")
        # Word times shared out by the cloud ear are not exact enough to cut a 「嗯」 out
        # of a sentence; the pauses between sentences still are.
        drop_here = drop_fillers and not data.get("approx_words")
        ranges = vt.keep_ranges(data["words"], start=clip.start, end=end,
                                max_pause=max_pause, drop_fillers=drop_here)
        if not ranges:
            out.append(clip)
            continue
        if cut_mistakes and data.get("segments"):
            here = [m for m in speech_mistakes.find(data["segments"], data["words"])
                    if m["end"] > clip.start and (end is None or m["start"] < end)]
            cut_now = []
            for m in here:
                mistakes.append(m)
                if len(mistakes) not in keep:
                    cut_now.append(m)
                    m["cut"] = True
            ranges = speech_mistakes.without(ranges, cut_now) or ranges
        spoken += 1
        fillers += sum(1 for w in data["words"] if vt.is_filler(w[2])
                       and w[1] > clip.start and (end is None or w[0] < end)) if drop_here else 0
        cut_seconds += ((end or ranges[-1][1]) - clip.start) - sum(b - a for a, b in ranges)
        out += [ve.Clip(clip.path, start=a, end=b, speed=clip.speed) for a, b in ranges]
    if not spoken:
        return out, "沒聽到有人說話，所以沒有剪停頓。"
    note = f"照說話內容剪掉了約 {max(0.0, cut_seconds):.1f} 秒的停頓"
    if fillers:
        note += f"和 {fillers} 個語助詞。"
    else:
        note += "（沒有聽到嗯、呃這類語助詞，所以沒有這部分可剪）。" if drop_fillers else "。"
    if mistakes:
        listed = "；".join(f"{i}.「{m['text'][:20]}」（{speech_mistakes.WHY_ZH.get(m['why'], '講錯')}"
                          + ("" if m.get("cut") else "，照你說的留著") + "）"
                          for i, m in enumerate(mistakes, start=1))
        note += (f"講錯的地方也剪了：{listed}。剪錯了可以說「保留第幾處」放回來"
                 "（keep_cuts 填編號）。回覆時要把這幾處的編號和原文照列給使用者看，"
                 "不要只說剪了幾處，他才知道要不要放回來。")
    elif cut_mistakes:
        note += "沒聽到講錯或重講的地方。"
    return out, note


def _cut_said(clips: list, sentences=(), phrases=()):
    """The clips without the sentences / words the owner struck out of the transcript.

    「刪掉第 3 句」 names a sentence by the number video_transcript showed; 「把『我覺得這段表』
    剪掉」 quotes the words. A quote is found again in the timed words (speech_mistakes.locate)
    and never guessed: a quote that is not in the transcript is reported, not cut. Sentence
    numbers count the sentences of one file, as the transcript listed them, so with several
    different videos only quotes are taken. Returns (clips, note) or (None, why)."""
    from app.media import speech_mistakes
    from app.media import video_editor as ve
    from app.media import video_transcript as vt

    numbers = sorted({int(n) for n in sentences or [] if str(n).strip().isdigit() and int(n) > 0})
    quotes = [str(q).strip() for q in phrases or [] if str(q).strip()]
    if not numbers and not quotes:
        return clips, ""
    files = list(dict.fromkeys(str(c.path) for c in clips if not c.is_image))
    if numbers and len(files) != 1:
        return None, "這次有好幾支影片，句子編號會對不上；請直接說要刪掉的那幾個字（照逐字稿原文）。"
    hear = _transcriber(words=True)
    cuts: dict[str, list] = {}
    found_numbers, found_quotes, missing = [], [], []
    for path in files:
        if hear is None and vt.cached(Path(path)) is None:
            return None, "這台電腦沒有語音辨識引擎、也還沒設定 Gemini 金鑰，聽不出影片說了什麼，沒辦法照逐字稿剪。"
        data = vt.transcript(Path(path), hear)
        segs = [(float(s), float(e), str(t)) for s, e, t in data.get("segments") or []]
        words = data.get("words") or []
        here = cuts.setdefault(path, [])
        for n in numbers:
            if n <= len(segs):
                s, e, t = segs[n - 1]
                here.append({"start": s, "end": e, "text": t})
                found_numbers.append((n, t))
        for q in quotes:
            for seg in segs:
                at = speech_mistakes.locate(q, seg, words)
                if at:
                    here.append({"start": at[0], "end": at[1], "text": q})
                    found_quotes.append(q)
                    break
    missing_numbers = [n for n in numbers if n not in {m for m, _t in found_numbers}]
    missing = [q for q in quotes if q not in found_quotes]
    if not found_numbers and not found_quotes:
        why = []
        if missing_numbers:
            why.append("逐字稿沒有第 " + "、".join(map(str, missing_numbers)) + " 句")
        if missing:
            why.append("逐字稿裡找不到「" + "」「".join(q[:20] for q in missing) + "」")
        return None, "，".join(why) + "；我沒有亂剪。請照逐字稿的編號或原文再說一次。"
    out = []
    for clip in clips:
        mine = cuts.get(str(clip.path)) if not clip.is_image else None
        if not mine:
            out.append(clip)
            continue
        end = clip.end
        if end is None:
            try:
                end = float(ve.probe(clip.path).get("duration") or 0.0) or None
            except ve.VideoEditError:
                end = None
        if end is None:
            out.append(clip)
            continue
        kept = speech_mistakes.without([(clip.start, end)], mine)
        out += [ve.Clip(clip.path, start=a, end=b, speed=clip.speed) for a, b in kept if b - a > 0.05]
    if not out:
        return None, "照你說的刪完就什麼都不剩了，我沒有剪。"
    done = [f"第 {n} 句「{t[:20]}」" for n, t in found_numbers] + [f"「{q[:20]}」" for q in found_quotes]
    note = "照逐字稿剪掉了：" + "、".join(done) + "。"
    if missing_numbers:
        note += "逐字稿沒有第 " + "、".join(map(str, missing_numbers)) + " 句，那部分沒有剪。"
    if missing:
        note += "逐字稿裡找不到「" + "」「".join(q[:20] for q in missing) + "」，沒有亂剪。"
    return out, note


# ── the last edit, for 「字幕再大一點」 ─────────────────────────────────────

def _last_edit_file() -> Path:
    from app import paths

    return paths.DATA_ROOT / "video_last_edit.json"


def _remember_edit(payload: dict) -> None:
    import json

    keep = {k: v for k, v in payload.items() if k != "revise_last" and v not in (None, "", [])}
    try:
        _last_edit_file().write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _with_last_edit(payload: dict):
    """The last edit's choices with this request's changes laid over them."""
    import json

    try:
        last = json.loads(_last_edit_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    changes = {k: v for k, v in payload.items() if k != "revise_last" and v not in (None, "", [])}
    return {**last, **changes}


def _aspect_of(raw) -> str:
    from app.media import aspects

    return aspects.normalize(raw or "original")


def _caption(c: dict):
    from app.media import video_editor as ve

    return ve.Caption(str(c.get("text") or ""), _number(c.get("start"), 0.0) or 0.0,
                      _number(c.get("end")), position=str(c.get("position") or "bottom"),
                      size=str(c.get("size") or "medium"), color=str(c.get("color") or "white"),
                      box=bool(c.get("box")), fade=bool(c.get("fade")), font=str(c.get("font") or ""),
                      style=str(c.get("style") or ""), accent=str(c.get("accent_color") or ""),
                      align=str(c.get("align") or "center"))


def _sticker(item: dict):
    from app.media import video_effects as fx

    image = _readable(item.get("image")) if item.get("image") else None
    return fx.Sticker(emoji=str(item.get("emoji") or ""), image=image,
                      start=_number(item.get("start"), 0.0) or 0.0, end=_number(item.get("end")),
                      position=str(item.get("position") or "top-right"),
                      size=_number(item.get("size"), 0.18) or 0.18,
                      animation=str(item.get("animation") or "pop"))


def _lower_third(item: dict):
    from app.media import motion_graphics as mg

    return mg.LowerThird(name=str(item.get("name") or "").strip(), title=str(item.get("title") or "").strip(),
                         start=_number(item.get("start"), 0.0) or 0.0, end=_number(item.get("end")),
                         color=str(item.get("color") or "blue"))


_EFFECT_TYPES = ("zoom_punch", "zoom_slow", "shake", "flash", "glitch", "blur", "countdown", "confetti", "sparkle",
                 "rgb_split", "film_grain")
_CAPTION_STYLES = ("plain", "karaoke", "pop", "highlight", "typewriter", "viral")
_BEAT_ZH = {"illustration": "插圖", "emoji": "表情貼圖", "broll": "插入畫面", "callout": "重點大字",
            "list": "條列動畫", "counter": "數字動畫",
            # The animated cards were left out: a film with two number cards said nothing of them.
            "steps": "步驟卡", "compare": "對比卡", "quote": "金句卡", "stat": "數據卡", "chapter": "段落標題卡"}


def _draw_picture(prompt: str, aspect: str):
    from app.agent.providers import image_gen

    from app.media import aspects

    shape = aspects.normalize(aspect)
    got = image_gen.generate(prompt, aspect="1:1" if shape == "original" else aspects.nearest(shape, image_gen._ASPECTS))
    return got.get("png") if got.get("ok") else None


def _dressing_line(checks: dict, plan, notes: list) -> str:
    """What was put on the film, in plain words."""
    bits = []
    placed = (checks.get("dressing") or {}).get("placed") or []
    for kind, word in _BEAT_ZH.items():
        if placed.count(kind):
            bits.append(f"{word} {placed.count(kind)} 個")
    if plan.viral and any(e.kind == "zoom_cut" for e in plan.effects):
        bits.append("每句換一次景別（推近／拉遠）")
    if checks.get("sound_effects"):
        bits.append(f"音效 {checks['sound_effects']} 個（轉場、跳出、重點都有對應的聲音）")
    missed = (checks.get("dressing") or {}).get("missed") or []
    line = ("加上的動畫和效果：" + "、".join(bits) + "。") if bits else ""
    if missed:
        line += "這些地方在影片裡沒聽到對應的話，所以沒放：" + "、".join(str(m)[:12] for m in missed[:4]) + "。"
    if notes:
        line += "；".join(notes[:3]) + "。"
    return line
_SPOKEN_STYLES = ("karaoke", "pop", "highlight", "viral")          # these need word times
_STYLE_ZH = {"plain": "整句字幕", "karaoke": "卡拉 OK 字幕", "pop": "跳字字幕", "highlight": "關鍵字上色字幕",
             "typewriter": "打字機字幕", "viral": "短影音字幕（正在說的字有色塊）"}


def _dress_from_footage(plan, payload: dict, clips: list) -> str:
    """Read the footage and dress it where the model left the choice open: the
    subtitle style (「auto」 or not given), automatic effects (auto_effects), the cuts
    between clips, and the whole high-view dressing (edit_style viral, or auto when
    the footage calls for it). Returns the sentence that says what was seen and chosen."""
    from app.agent import progress_bus
    from app.media import footage_read
    from app.media import video_transcript as vt

    # Every film is cut the high-view way unless the owner asked for a plain one
    # (owner, 2026-10-09: 「使用者每一支影片都要高流量，而且要有趣」). It used to be
    # opt-in: a 尾牙 montage the model captioned itself came back with no effect at all.
    edit_style = str(payload.get("edit_style") or "viral")
    if payload.get("sound_effects"):
        plan.sound_effects = True
    if edit_style == "viral" and payload.get("auto_captions") is not False and not payload.get("captions"):
        # 80% of high-view clips carry subtitles - heard ones, when nobody wrote any.
        # Lines the model wrote ARE the subtitles: a 尾牙 montage got both, and the
        # heard half was party noise (「圈塔先看這個／一座漢」).
        plan.auto_captions = True
    style_open = plan.auto_captions and payload.get("caption_style") in (None, "", "auto")
    effects_wanted = bool(payload.get("auto_effects"))
    # Cuts are chosen only when the footage is being dressed anyway: a plain 「接起來」
    # keeps hard cuts and its exact length (overlapping transitions shorten a film).
    cuts_open = ((style_open or effects_wanted or edit_style in ("viral", "auto"))
                 and len({c.path for c in clips}) > 1
                 and not payload.get("transition") and not payload.get("transitions"))
    reading = style_open or effects_wanted or cuts_open or edit_style in ("viral", "auto")
    # A screen recording is recognised whatever else was asked (three frames, no face
    # detector): the camera follows what changes on it.
    screen_note = ""
    if payload.get("follow_action") is None and _is_screen_recording(clips):
        plan.follow_action = True
        if not payload.get("fit"):
            # A screen cut to a tall frame keeps only its middle - where the action
            # often is not. The whole screen is kept (blurred bands) and zoomed into.
            plan.fit = "blur"
        screen_note = "看出這是螢幕錄影，鏡頭會跟著畫面上正在變化的地方放大（打字的欄位、跳出的視窗）。"
    if not reading and not plan.storyboard:
        return screen_note
    if not reading:
        plan.focus = plan.focus or _face_focus(clips)
        plan.face_boxes = plan.face_boxes or _faces_in_source(clips)
        return screen_note
    progress_bus.report("正在看這支影片的內容，決定字幕、特效和剪法")
    videos = list(dict.fromkeys(c.path for c in clips if not c.is_image))
    hear = _transcriber(words=True) if videos else None
    for path in videos:                       # heard once; the edit reuses the words
        if hear is not None and vt.cached(path) is None:
            progress_bus.report("正在聽影片裡說了什麼")
            vt.transcript(path, hear)
    profile = footage_read.read([c.path for c in clips], vt.known_words)
    rec = footage_read.recommend(profile)
    if (plan.auto_captions and payload.get("auto_captions") is not True and not plan.script
            and float(profile.get("speech_coverage") or 0.0) < 0.25):
        # Hardly anyone talks (music, a party, scenery): what is heard is noise, and
        # subtitles of noise are worse than none. Asked for outright, they stay.
        plan.auto_captions = False
        style_open = False
    viral = edit_style == "viral" or (edit_style == "auto" and rec.get("edit_style") == "viral")
    if viral and plan.auto_captions and payload.get("caption_style") not in ("karaoke", "plain", "typewriter"):
        # Asked for the high-view cut: its subtitles, big - a half-chosen 「pop, medium」
        # left small plain lines under a film that was meant to move.
        style_open = True
        payload = {**payload, "caption_size": payload.get("caption_size")
                   if payload.get("caption_size") in ("large", "huge") else None}
    if viral and payload.get("fit") in (None, "", "blur", "pad") and profile.get("face_ratio", 0) >= 0.5:
        # People fill the frame in a short video: crop on the face, not a strip of
        # picture between two blurred bands.
        plan.fit = "crop"
    if not payload.get("fit") and _shape_far_from_footage(plan, clips):
        if viral and plan.fit != "blur" and _wide_made_tall(plan, clips):
            # A wide talk made into a short fills the frame: the rule below had undone the
            # face crop above, and a 2026-10-26 sample came out as a small strip between
            # two blurred bands (owner: 「畫面太爛」). A screen recording kept its blur.
            plan.fit = "crop"
        else:
            # A phone video made 16:9: cropping keeps a third of the picture and cuts the
            # faces off; the whole picture over a blurred copy.
            plan.fit = "blur"
    if viral:
        if rec.get("edit_style") != "viral":
            # Asked for outright on footage that is not someone talking fast: the
            # subtitles of the high-view dressing, and the footage described as it is.
            forced = footage_read.recommend({"kind": "talking_head", "energy": "high"})
            rec = {**rec, **{k: forced[k] for k in ("caption_style", "caption_size", "caption_font",
                                                     "text_style", "caption_position")},
                   "reason": (f"我看了這支片（{footage_read.describe(profile)}），照你要的高流量短影音剪法："
                              + ("字幕一次幾個字、正在說的字有色塊，每句換景別，重點放大，轉場和動作配音效。"
                                 if plan.auto_captions else
                                 "說話的部分不多，所以不從聲音做字幕；字幕逐字掉落或波浪進場、重點句放大換更重的字效並閃過一道光（動的是字、不是畫面），大多用乾淨的硬切、換場景才偶爾轉場，最精彩的時刻畫面輕輕推近，"
                                 "轉場和動作配音效，精彩處跟著配樂節拍輕輕律動（不會整支一直跳，看起來不累眼睛）。"))}
        plan.viral = True
        plan.sound_effects = payload.get("sound_effects") is not False
        plan.beat_pulse = payload.get("beat_pulse") is not False
        plan.caption_look = _caption_look_for(payload, profile, clips)
        if not payload.get("text_style"):
            # Effects on the letters, chosen from this footage (text_fx.choose).
            plan.glyph_title, plan.glyph_lines = _glyph_looks_for(profile, clips, mood_of(payload))
            plan.caption_text_style = plan.glyph_lines
        # Say the look this film got, not the one the description was written with.
        from app.media import design as _design

        # Words keep one colour unless the owner asked (Plan.colour_marks), and the
        # reply said 「正在說的字變色」 over a film whose words did not change (2026-10-26).
        rec = {**rec, "reason": str(rec.get("reason") or "").replace(
            "正在說的字有色塊", _design.LOOK_ZH.get(plan.caption_look, "正在說的字有色塊")
            if plan.colour_marks else "整句同一個顏色")}
        if plan.glyph_lines:
            from app.media import text_fx as _tfx

            rec["reason"] = str(rec.get("reason") or "") + (
                f"字效照這支片的畫面挑：標題用{_tfx.ZH.get(plan.glyph_title, plan.glyph_title)}，"
                f"字幕用{_tfx.ZH.get(plan.glyph_lines, plan.glyph_lines)}，字後面不加底色。")
        plan.auto_effects = list(dict.fromkeys(list(plan.auto_effects) + ["zoom_punch"]))
    if style_open:
        plan.caption_style = rec["caption_style"]
        if not payload.get("caption_size"):
            plan.caption_size = rec["caption_size"]
        if not payload.get("text_style"):
            plan.caption_text_style = plan.glyph_lines or rec["text_style"]
        if not payload.get("caption_position"):
            plan.caption_position = rec["caption_position"]
        if not payload.get("font") and rec.get("caption_font"):
            plan.caption_font = rec["caption_font"]
    if effects_wanted and not viral:
        plan.auto_effects = [e for e in rec["auto_effects"] if e != "follow"]
    if "follow" in rec.get("auto_effects", []) and payload.get("follow_action") is not False:
        plan.follow_action = True
    if cuts_open and rec["transitions"]:
        # High-view edits cut like the videos they imitate: hard cuts, a simple
        # transition only at some changes of scene (fx.scene_cuts via "mix").
        plan.transition = "auto" if viral else list(rec["transitions"])
    if plan.viral or plan.storyboard:
        plan.focus = plan.focus or _face_focus(clips)
        plan.face_boxes = plan.face_boxes or _faces_in_source(clips)
        if not plan.face_boxes:
            plan.subject_boxes = _subjects_in_source(clips)
    if plan.viral and plan.title:
        _as_hook_title(plan, payload)
    return rec["reason"] if rec.get("kind") == "screen" or not screen_note else screen_note + rec["reason"]


def _as_hook_title(plan, payload: dict) -> None:
    """The hook: the first three seconds decide whether anyone stays. Big, heavy,
    landing on an impact, in the film's letter look - not a small line at the top. Also
    for a title written later from the watched footage: that one kept the plain design
    style and came out on an orange block (owner: no background behind words)."""
    plan.title_size = "hook"
    plan.title_style = str(payload.get("title_style") or "zoom")
    if not payload.get("font"):
        plan.font = "粗黑"
    if not payload.get("text_style"):
        plan.text_style = plan.glyph_title or "variety"
    if not payload.get("title_position"):
        plan.title_avoid_faces = True


def _own_footage_finder():
    from app.media import video_finder

    return video_finder.finder(("image", "video"))


def _shapes_and_cover(shapes: list, path: Path, payload: dict, plan, *, render, sources: list,
                      title: str, option_sources: list | None = None) -> tuple[list, str]:
    """The other screen shapes asked for and the cover, each read back from disk.
    Returns (extra files for the reply's artifacts, the sentence saying what was made)."""
    from app.agent import progress_bus
    from app.media import cover as cv
    from app.media import video_editor as ve

    extra, made_shapes, said = [], [], ""
    for k, (aspect, p_) in enumerate(shapes):
        progress_bus.report(f"另外輸出 {aspect} 的版本（{k + 1}/{len(shapes)}）")
        out = ve.variant_path(path, aspect)
        try:
            got = render(p_, out)
        except Exception:  # noqa: BLE001 - one shape failing leaves the main film and the others
            import logging

            logging.getLogger(__name__).exception("rendering the %s version failed", aspect)
            continue
        extra.append({"local_path": got["path"], "mime_type": "video/mp4", "artifact_type": "video"})
        made_shapes.append(f"{aspect}（{Path(got['path']).name}，{got['width']}x{got['height']}）")
    if made_shapes:
        said += "另外輸出了 " + "、".join(made_shapes) + "，字幕和插圖依各自的畫面重新排過。"
    missed = [a for a, _p in shapes if not any(a in m for m in made_shapes)]
    if missed:
        said += "、".join(missed) + " 的版本這次沒輸出成功。"
    # A finished piece gets a cover unless told otherwise: a titled film, several clips
    # made into one, or a high-view edit. 「把 001、002 剪成一部影片並介紹這間房子」 came
    # back titled 「質感好房開箱導覽」 with no cover - the owner had to ask. A trim or a
    # format change of one clip is not a piece to post, and gets none.
    wants_cover = (payload.get("cover") if payload.get("cover") is not None
                   else bool(plan.viral or title or len(sources) > 1 or _cover_count(payload) > 1))
    if wants_cover and _cover_count(payload) > 1:
        progress_bus.report("正在挑封面")
        try:
            # Choices are worth more from the whole film than from its first clip.
            made = cv.make_options(option_sources or sources, path.with_name(f"{path.stem}_封面.png"),
                                   count=_cover_count(payload),
                                   titles=payload.get("cover_titles") or [], title=title or "",
                                   aspect=plan.aspect, accent=plan.accent, font=plan.font or "粗黑",
                                   look=plan.glyph_title or plan.text_style or "",
                                   title_break=plan.title_break if (title or "") == plan.title else 0)
        except Exception:  # noqa: BLE001 - covers are extra; the film stands
            import logging

            logging.getLogger(__name__).exception("making the covers failed")
            made = []
        extra += [{"local_path": m["path"], "mime_type": "image/png", "artifact_type": "image"} for m in made]
        said += _covers_said(made, title or "") if made else "封面這次沒做成。"
    elif wants_cover:
        progress_bus.report("正在挑封面")
        try:
            got = cv.make(sources, path.with_name(f"{path.stem}_封面.png"), title=title or "",
                          aspect=plan.aspect,
                          accent=plan.accent, font=plan.font or "粗黑",
                          look=plan.glyph_title or plan.text_style or "",
                          title_break=plan.title_break if (title or "") == plan.title else 0)
        except Exception:  # noqa: BLE001 - a cover is extra; the film stands
            import logging

            logging.getLogger(__name__).exception("making the cover failed")
            got = None
        if got:
            extra.append({"local_path": got["path"], "mime_type": "image/png", "artifact_type": "image"})
            said += (f"封面：{Path(got['path']).name}（挑了最清楚" + ("、有臉" if got["face"] else "")
                     + "的一格" + (f"，標題「{title[:16]}」放在畫面空的地方" if title else "") + "）。")
        else:
            said += "封面這次沒做成。"
    return extra, said


def _is_screen_recording(clips: list) -> bool:
    from app.media import footage_read

    first = next((c for c in clips if not c.is_image), None)
    if first is None:
        return False
    # A film 小言 narrated over AI pictures is clean and still, as a screen is - shorts cut
    # from one were shown small over a blurred fill and zoomed 「where the screen changes」
    # (2026-10-27). Its transcript says what it is.
    from app.media import video_transcript as vt

    try:
        heard = vt.cached(Path(first.path))
    except Exception:  # noqa: BLE001 - unknown footage is judged by its look
        heard = None
    if heard and heard.get("engine") == "narration":
        return False
    return footage_read.is_screen_recording(first.path)


def _caption_look_for(payload: dict, profile: dict, clips: list) -> str:
    """The subtitles' look, asked for or read from the footage: a light card over a busy
    picture, a block for lively talk, an underline for a calm one."""
    from app.media import design
    from app.media import footage_read

    asked = str(payload.get("caption_look") or "")
    if asked in design.CAPTION_LOOKS:
        return asked
    first = next((c for c in clips if not c.is_image), None)
    behind = None
    if first is not None:
        stills, _found = footage_read.face_samples(first.path, 4 if len(clips) > 2 else 6)
        behind = stills[len(stills) // 2] if stills else None
    return design.caption_look(profile.get("energy", "medium"), behind,
                               first.path.name if first is not None else "")


def mood_of(payload: dict) -> str:
    return str(payload.get("music_mood") or payload.get("mood") or "")


def _glyph_looks_for(profile: dict, clips: list, mood: str) -> tuple[str, str]:
    """(title look, subtitle look) from what this footage shows: how dark it is where
    the words go, what kind of film it is, how lively, and the film's own seed."""
    from app.media import design, footage_read, text_fx

    first = next((c for c in clips if not c.is_image), None)
    luma = 128.0
    if first is not None:
        stills, _found = footage_read.face_samples(first.path, 4 if len(clips) > 2 else 6)
        if stills:
            luma = sum(design.band_luma(s) for s in stills) / len(stills)
    key = design.seed("|".join(c.path.name for c in clips), "glyph")
    return text_fx.choose(str(profile.get("kind") or ""), str(profile.get("energy") or ""), mood, luma, key)


def _subjects_in_source(clips: list) -> list:
    """What footage without people is about (a product, a dish), as boxes of the source
    picture - storyboard text and pictures stay off it."""
    from app.media import design
    from app.media import footage_read

    for c in clips:
        if c.is_image:
            continue
        stills, _found = footage_read.face_samples(c.path, 4 if len(clips) > 2 else 6)
        return [b for b in (design.subject_box(im) for im in stills[:3]) if b]
    return []


def _faces_in_source(clips: list) -> list:
    """Face boxes (fractions of the source picture) - the editor maps them into the
    film's frame after its crop, and places pictures off them."""
    from app.media import footage_read

    for c in clips:
        if c.is_image:
            continue
        _stills, found = footage_read.face_samples(c.path, 4 if len(clips) > 2 else 6)
        return [b for f in found for b in f]
    return []


def _watched(plan) -> dict | None:
    """The footage seen by the vision model (cached), its strong moments and lines kept
    on the plan for the editor. None when it cannot be seen."""
    from app.media import footage_watch

    videos = list(dict.fromkeys(str(c.path) for c in plan.clips if not c.is_image))
    if not videos:
        return None
    try:
        from app.agent import progress_bus

        progress_bus.report("先看過每段畫面，找精彩的時刻和開頭鉤子")
    except Exception:  # noqa: BLE001
        pass
    seen = footage_watch.watch(videos)
    if not seen.get("available"):
        return None
    plan.moments = footage_watch.moments_for_edit(seen)
    plan.seen_lines = [{"path": seen["files"][c["index"]], "t": c["t"], "text": c["text"]}
                       for c in seen.get("captions") or []]
    plan.ending_line = str(seen.get("ending") or "")
    return seen


_MUSIC_SUFFIXES = (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac")
_MOOD_WORDS = {"energetic": ("動感", "熱血", "energetic", "upbeat", "party", "dance"),
               "cheerful": ("歡樂", "輕快", "happy", "cheer", "fun", "bright"),
               "warm": ("溫暖", "溫馨", "warm", "acoustic", "soft"),
               "emotional": ("感人", "抒情", "emotional", "piano", "sad"),
               "calm": ("放鬆", "安靜", "calm", "chill", "ambient"),
               "tech": ("科技", "電子", "tech", "electronic", "synth")}
_LYRIA_PROMPTS = {
    "energetic": "Energetic, punchy party pop instrumental, bright synths, claps, driving drums, builds to a big chorus, no vocals",
    "cheerful": "Cheerful, bouncy feel-good pop instrumental, ukulele and claps, light drums, catchy hook, no vocals",
    "warm": "Warm, heartfelt acoustic instrumental, guitar and soft piano, gentle percussion, rising to a hopeful peak, no vocals",
    "emotional": "Emotional cinematic piano instrumental with strings, slow build to a moving climax, no vocals",
    "calm": "Calm, relaxing lo-fi instrumental, soft keys, mellow beat, no vocals",
    "tech": "Modern electronic tech instrumental, pulsing synth bass, crisp beat, sleek build, no vocals",
}


def _music_for(mood: str, seconds: float, clips, out_dir: Path):
    """(music file, info) chosen for a film, or (None, None) to make our own.

    Owner, 2026-10-10: the music sounded canned. First choice is music the owner put
    in 「音樂\\小言配樂」 themselves (taken as music they may use; the folder is
    created empty with a note) - the one whose name suits the mood, else the film's own
    pick. Then, when the key can (a paid key), Google's Lyria writes a track for the
    mood (~11 s, 30 s of music). The free key falls through to our own synthesised track."""
    from app.media import _home, design

    made = _home("Music")
    folder = (made.parent if made.name == "小言作品" else made) / "小言配樂"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        readme = folder / "放在這裡的音樂小言剪片時會優先使用.txt"
        if not readme.exists():
            readme.write_text("把你有權使用的配樂（免版權音樂、自己買授權的音樂）放進這個資料夾，"
                              "小言剪影片時會依影片氣氛優先挑這裡的曲子。\n", encoding="utf-8")
        songs = sorted(p for p in folder.iterdir() if p.suffix.lower() in _MUSIC_SUFFIXES)
    except OSError:
        songs = []
    if songs:
        words = _MOOD_WORDS.get(mood, (mood,))
        suited = [p for p in songs if any(w.lower() in p.stem.lower() for w in words)] or songs
        pick = suited[design.seed("|".join(str(c.path) for c in clips), mood) % len(suited)]
        return pick, {"source": "folder", "label": pick.stem, "bpm": 0}
    try:
        from app.agent.providers import audio_gen

        prompt = _LYRIA_PROMPTS.get(mood) or f"{mood} instrumental background music for a short video, no vocals"
        audio, _reason = audio_gen.generate_music(prompt)
    except Exception:  # noqa: BLE001 - our own track instead
        audio = None
    if audio:
        suffix = "mp3" if audio[:3] == b"ID3" or audio[:2] == b"\xff\xfb" else "wav"
        target = Path(out_dir) / f"配樂_AI_{int(time.time())}.{suffix}"
        try:
            target.write_bytes(audio)
            from app.media import video_editor as ve

            if next(ve._audio_chunks(target), None) is None:
                raise ValueError("no sound")
            label = {"energetic": "動感", "cheerful": "歡樂", "warm": "溫暖", "emotional": "感人",
                     "calm": "放鬆", "tech": "科技"}.get(mood, mood)
            return target, {"source": "lyria", "label": label, "bpm": 0}
        except Exception:  # noqa: BLE001
            pass
    return None, None


def _shape_far_from_footage(plan, clips) -> bool:
    """Is the film's shape the other way round from the footage's, by a lot (a tall
    phone video made wide, a wide one made tall)?"""
    from app.media import aspects
    from app.media import video_editor as ve

    first = next((c for c in clips if not c.is_image), None)
    if first is None or not plan.aspect or plan.aspect == "original":
        return False
    try:
        info = ve.probe(first.path)
        src = float(info["width"]) / float(info["height"])
        w, h = aspects.ratio(plan.aspect)
        want = float(w) / float(h)
    except Exception:  # noqa: BLE001
        return False
    return max(src / want, want / src) >= 1.6 and (src < 1) != (want < 1)


def _respect_burned_subtitles(plan, payload: dict, clips) -> str:
    """Footage that already has subtitles in its pictures gets no second layer, and keeps
    its whole frame so its own words are not cropped (app.media.burned_text). Asked for
    outright (auto_captions=true), our subtitles stay."""
    if payload.get("auto_captions") is True or payload.get("no_text"):
        return ""
    from app.media import burned_text

    videos = [c for c in clips if not c.is_image]
    if not videos or not any(burned_text.has_burned_subtitles(c.path, start=c.start or 0.0, end=c.end)
                             for c in videos[:2]):
        return ""
    plan.auto_captions, plan.no_seen_lines = False, True
    if not payload.get("fit") and plan.fit == "crop" and _wide_made_tall(plan, clips):
        plan.fit = "blur"
    return "原片畫面上已經有字幕，所以不再疊一層字幕，畫面也保留完整，原本的字不會被裁掉。"


def _wide_made_tall(plan, clips) -> bool:
    from app.media import aspects
    from app.media import video_editor as ve

    first = next((c for c in clips if not c.is_image), None)
    if first is None:
        return False
    try:
        info = ve.probe(first.path)
        w, h = aspects.ratio(plan.aspect)
        return float(info["width"]) > float(info["height"]) and float(h) > float(w)
    except Exception:  # noqa: BLE001
        return False


_WORD_BEATS = ("callout", "list", "counter")


def _without_words(plan) -> str:
    """No words on the film (owner, 2026-10-11: 「影片內有些文字辨識有問題…使用者跟小言說
    不要打文字，就不打文字」): no heard subtitles, no lines from the pictures, no title,
    no closing line, no word cards. The hook's picture still opens the film; the title
    is kept for the cover only."""
    plan.hook_text = plan.hook_text or plan.title
    plan.captions, plan.title, plan.auto_captions = [], "", False
    plan.seen_lines, plan.ending_line = [], ""
    plan.storyboard = [b for b in plan.storyboard or [] if str(b.get("kind") or "") not in _WORD_BEATS]
    plan.lower_thirds = []
    return "照你說的，影片裡不放任何文字（字幕、標題、字卡都沒有）；封面標題照放。"


def _fit_length(plan, asked: float) -> None:
    """A highlight film as long as was asked (「剪成 30 秒」 came back 35 s: the cold
    open and the slowed second were added on top). Longest pieces give up seconds first,
    from both ends, never below 1.5 s; the hook and a slowed piece are left alone."""
    def seconds(c) -> float:
        if c.is_image:
            return float(c.seconds or 3.0)
        return max(0.0, float(c.end or 0.0) - float(c.start or 0.0)) / float(c.speed or plan.speed or 1.0)

    if any(c.end is None and not c.is_image for c in plan.clips):
        return
    over = sum(seconds(c) for c in plan.clips) - float(asked) - 0.5
    first = 1 if plan.skip_until else 0
    while over > 0.05:
        able = [c for c in plan.clips[first:] if not c.is_image and float(c.speed or 1.0) >= 1.0
                and seconds(c) > 1.6]
        if not able:
            return
        c = max(able, key=seconds)
        cut = min(over, seconds(c) - 1.5, 1.0)
        step = cut * float(c.speed or plan.speed or 1.0) / 2
        c.start, c.end = round(float(c.start) + step, 2), round(float(c.end) - step, 2)
        over -= cut


def _end_on_the_peak(plan) -> str:
    """A montage ends on its strongest clip (「由平到嗨、收在高點」): when the last clip
    holds nothing strong and another does, that one moves to the end. Talks keep their
    order (a story is told in order)."""
    if not plan.viral or not plan.moments or _talked_through(plan) or len(plan.clips) < 3:
        return ""
    first = 1 if plan.skip_until else 0

    def strength(clip) -> float:
        if clip.is_image:
            return 0.0
        key = str(Path(str(clip.path)).resolve())
        a = float(clip.start or 0.0)
        b = float(clip.end) if clip.end is not None else 1e9
        return max([float(m.get("energy", 0)) for m in plan.moments
                    if str(Path(str(m["path"])).resolve()) == key and a <= float(m["t"]) < b] or [0.0])

    body = plan.clips[first:]
    if strength(body[-1]) >= 7.0:
        return ""
    best = max(range(len(body)), key=lambda i: strength(body[i]))
    if strength(body[best]) < 7.0:
        return ""
    body.append(body.pop(best))
    plan.clips[first:] = body
    return "最精彩的一段放到最後收尾。"


def _talked_through(plan) -> bool:
    """Is a third or more of the used footage somebody talking (words heard in it)?"""
    from app.media import video_transcript as vt

    used = spoken = 0.0
    for clip in plan.clips:
        if clip.is_image:
            continue
        a = float(clip.start or 0.0)
        b = float(clip.end) if clip.end is not None else a + 30.0
        used += max(0.0, b - a)
        for s, e, _w in vt.known_words(clip.path) or []:
            spoken += max(0.0, min(e, b) - max(s, a))
    return used > 0 and spoken >= 0.33 * used


def _slow_peak(plan) -> str:
    """The strongest seen moment plays at half speed for a second (about one high-view
    Short in ten slows its best moment). Once per film, never in the cold-open hook,
    never where someone talks."""
    from app.media import video_editor as ve

    best = None
    for m in plan.moments or []:
        if float(m.get("energy", 0)) >= 8.5 and m.get("kind") in ("reveal", "laugh", "cheer", "dance", "action",
                                                                  "prize", "cute", "toast"):
            if best is None or float(m["energy"]) > float(best["energy"]):
                best = m
    if best is None:
        return ""
    key = str(Path(str(best["path"])).resolve())
    t = float(best["t"])
    for k, clip in enumerate(plan.clips):
        if clip.is_image or (k == 0 and plan.skip_until) or str(Path(str(clip.path)).resolve()) != key:
            continue
        a = float(clip.start or 0.0)
        b = float(clip.end) if clip.end is not None else None
        if not (a <= t and (b is None or t < b)):
            continue
        from app.media import video_transcript as vt

        if any(s < t + 0.8 and e > t - 0.4 for s, e, _w in vt.known_words(clip.path) or []):
            return ""                                  # slowing a voice is not a highlight
        lo, hi = max(a, t - 0.3), t + 0.7 if b is None else min(b, t + 0.7)
        if hi - lo < 0.6:
            return ""
        pieces = []
        if lo - a >= 0.5:
            pieces.append(ve.Clip(clip.path, start=a, end=lo, speed=clip.speed))
        pieces.append(ve.Clip(clip.path, start=lo, end=hi, speed=0.5))
        if b is None or b - hi >= 0.5:
            pieces.append(ve.Clip(clip.path, start=hi, end=b, speed=clip.speed))
        plan.clips[k:k + 1] = pieces
        return "最精彩的那一秒放慢動作。"
    return ""


def _pace_montage(plan) -> str:
    """A long take in a high-view montage keeps only its lively seconds: from a little
    before the first strong moment seen in it to a little after the last. Clips where
    someone talks are left whole (a sentence is not cut for pace)."""
    from app.media import video_editor as ve
    from app.media import video_transcript as vt

    if not plan.viral:
        return ""
    if not plan.moments and sum(1 for c in plan.clips if not c.is_image) >= 2:
        _watched(plan)
    trimmed = 0
    for k, clip in enumerate(plan.clips):
        if clip.is_image or (k == 0 and plan.skip_until):
            continue
        a = float(clip.start or 0.0)
        if clip.end is not None:
            b = float(clip.end)
        else:
            try:
                b = float(ve.probe(clip.path).get("duration") or 0.0)
            except ve.VideoEditError:
                continue
        if b - a <= 5.0:
            continue
        words = vt.known_words(clip.path) or []
        if sum(max(0.0, min(e, b) - max(s, a)) for s, e, _w in words) > 0.3 * (b - a):
            continue
        key = str(Path(str(clip.path)).resolve())
        inside = sorted(float(m["t"]) for m in plan.moments
                        if str(Path(str(m["path"])).resolve()) == key and a <= float(m["t"]) < b)
        if not inside:
            # Nothing strong seen in it while other clips had their moments: its middle
            # 3.5 s (an 8 s stretch of people milling about held the end of the 尾牙
            # film). Not when nothing was seen at all, and never a screen recording -
            # every second of a demo is the point.
            if not plan.moments or _is_screen_recording([clip]):
                continue
            mid = a + (b - a) * 0.45
            clip.start, clip.end = round(max(a, mid - 1.75), 2), round(min(b, mid + 1.75), 2)
            trimmed += 1
            continue
        lo, hi = max(a, inside[0] - 1.2), min(b, inside[-1] + 1.8)
        if hi - lo < 3.0:
            hi = min(b, lo + 3.0)
        if hi - lo < (b - a) - 0.5:
            clip.start, clip.end = round(lo, 2), round(hi, 2)
            trimmed += 1
    # Lines for exactly what will be on screen, a line every 2-3 s (the first look saw
    # each whole file sparsely). Only when nobody wrote lines and nothing is heard, and
    # words are wanted at all.
    if not plan.captions and not plan.no_text and not plan.no_seen_lines:
        from app.media import footage_watch

        spans = []
        for k, clip in enumerate(plan.clips):
            if k == 0 and plan.skip_until:
                continue
            if clip.is_image:
                spans.append((clip.path, 0.0, float(clip.seconds or ve.IMAGE_SECONDS)))
                continue
            end = clip.end
            if end is None:
                try:
                    end = float(ve.probe(clip.path).get("duration") or 0.0)
                except ve.VideoEditError:
                    continue
            spans.append((clip.path, float(clip.start or 0.0), float(end)))
        dense = footage_watch.lines_for(spans)
        if dense:
            plan.seen_lines = dense
    return f"長鏡頭只留精彩那幾秒（{trimmed} 段剪短）。" if trimmed else ""


def _owner_titled(payload: dict) -> bool:
    """Whether the film's title is the owner's: said in their own words this turn, or
    kept from an earlier edit being revised. With no owner words known (a tool called
    directly) a given title counts as theirs."""
    import re

    from app.agent import turn_context

    title = str(payload.get("title") or "")
    if not title:
        return False
    said = turn_context.owner_text()
    if payload.get("revise_last") or not said:
        return True

    def bare(text: str) -> str:
        return re.sub(r"[\s／/「」『』\"'，,。.!！?？、:：~～-]+", "", text).lower()

    return bool(bare(title)) and bare(title) in bare(said)


def _hook_and_loop(plan, payload: dict) -> str:
    """The high-view opening and ending: the strongest line of the video shown first
    (a cold open, then a hard cut into the story); on in the viral style unless turned
    off. The loop (the last frame dissolving back into the first) only when asked: of
    100 high-view Shorts, two thirds simply end (docs/short_video_reference.md)."""
    from app.media import footage_read
    from app.media import video_editor as ve
    from app.media import video_transcript as vt

    wants_hook = payload.get("hook") if payload.get("hook") is not None else plan.viral
    wants_loop = bool(payload.get("loop"))
    note = ""
    first = next((c for c in plan.clips if not c.is_image), None)
    if wants_hook and first is not None:
        words = vt.known_words(first.path) or []
        # Every part of this video the edit keeps (trimming pauses splits it into one
        # piece per sentence): the hook is looked for across all of them.
        kept = [(c.start, c.end if c.end is not None else 1e9) for c in plan.clips if c.path == first.path]
        inside = [w for w in words if any(a <= float(w[0]) and float(w[1]) <= b + 0.05 for a, b in kept)]
        hook = footage_read.best_hook(inside)
        if hook is None and plan.viral and not _talked_through(plan):
            # Nothing said strongly enough to open with (music, a party, scenery): the
            # footage is WATCHED and the most gripping seconds open the film instead,
            # under a title written for them. Not on footage someone talks through: two
            # seconds out of a talk are half a sentence, heard again a moment later.
            seen = _watched(plan)
            look = (seen or {}).get("hook") or None
            if look:
                path = seen["files"][look["index"]]
                cold = ve.Clip(Path(path), start=look["t"], end=look["t"] + look["seconds"])
                plan.clips = [cold] + list(plan.clips)
                plan.first_transition = "none"
                if look.get("text") and not _owner_titled(payload):
                    # A title the owner gave is kept. One the model made up without
                    # looking gives way to the hook written from these very seconds: it
                    # opened the 尾牙 film with 「年度尾牙盛會／精彩精華」 over a maid
                    # costume the vision model had titled for.
                    if payload.get("title"):
                        note += f"（標題你沒指定，「{payload['title']}」改用看畫面寫的鉤子。）"
                    plan.title, plan.title_break = ve.title_lines(look["text"])
                    plan.hook_text = plan.title
                    _as_hook_title(plan, payload)
                plan.skip_until = look["seconds"] + 0.3
                note += (f"我先看過每段畫面：開頭先放全片最抓人的 {look['seconds']:g} 秒"
                         + (f"，標題「{plan.title}」" if look.get("text") else "") + "，再接回正片。")
        if hook:
            cold = ve.Clip(first.path, start=max(0.0, hook["start"] - 0.08), end=hook["end"] + 0.15,
                           speed=first.speed)
            plan.clips = [cold] + list(plan.clips)
            plan.first_transition = "none"
            said = hook["text"]
            if getattr(plan, "script", ""):
                from app.media import script_align

                said = script_align.as_written(said, plan.script)   # the script's words, not the misheard ones
            plan.hook_text = said
            plan.skip_until = hook["end"] - hook["start"] + 0.3
            note += f"開頭先放整支最有力的一句「{_quoted(said)}」當鉤子，再接回正片。"
    if wants_loop and plan.clips:
        opening = plan.clips[0]
        if not opening.is_image:
            plan.clips = list(plan.clips) + [ve.Clip(opening.path, start=opening.start, end=opening.start + 0.04,
                                                     freeze=0.5, speed=opening.speed)]
        else:
            plan.clips = list(plan.clips) + [ve.Clip(opening.path, seconds=0.6, motion="none")]
        plan.last_transition = "crossfade"
        note += "結尾溶回開頭的畫面，可以無縫循環播放。"
    return note


def _face_focus(clips: list):
    """(x, y) of the speaker's face in the first video, for zooms and for keeping
    pictures off it; None when no face is found."""
    from app.media import footage_read

    for c in clips:
        if c.is_image:
            continue
        _stills, found = footage_read.face_samples(c.path, 4 if len(clips) > 2 else 6)
        boxes = [f for f in found if f]
        if boxes:
            biggest = [max(f, key=lambda b: b[2] * b[3]) for f in boxes]
            x = sum(b[0] + b[2] / 2 for b in biggest) / len(biggest)
            y = sum(b[1] + b[3] / 2 for b in biggest) / len(biggest)
            return (round(x, 3), round(y, 3))
        return None
    return None


def _edit_design(payload: dict, clips: list) -> dict:
    """The look of an edit of the owner's own footage: what the model chose, the rest
    read from the footage (its colour, where its first frame is calm) and the mood -
    never the same white words in a dark box on every video."""
    from app.media import design
    from app.media import video_production as vp

    still = vp._still(clips[0].path) if clips else None
    if still is not None:
        still = design.as_framed(still, str(payload.get("aspect") or ""))   # what the viewer sees
    faces = design.faces_in(still) if still is not None else []
    mood = str(payload.get("music_mood") or "")
    key = "|".join(c.path.name for c in clips)
    s = design.seed(key)
    font = str(payload.get("font") or "") or (design.font_for("", mood) if mood else
                                             ("黑體", "細黑", "粗黑", "明體")[s % 4])
    text_style = str(payload.get("text_style") or "") or (design.text_style_for(mood) if mood else
                                                         ("shadow", "outline", "accent", "underline")[s % 4])
    # Subtitles run over moving footage: a light style is kept for titles, the
    # subtitles get one that reads on anything.
    # Nothing behind the words unless the owner asked (owner: 「文字為什麼一直會有背景色」).
    text_style = design.without_backing(text_style, design.owner_asked_for_backing())
    caption_style = text_style if text_style in ("box", "outline", "accent") else "outline"
    caption_band = str(payload.get("caption_position") or "bottom")
    title_position = str(payload.get("title_position") or "")
    calm = (design.calm_position(still, avoid=(caption_band,), faces=faces) if still is not None else "top")
    title_position = (design.keep_or_move(still, title_position, calm, faces)
                      if title_position in ("top", "center", "bottom") else calm)
    return {"font": design.font_role(font), "text_style": text_style, "caption_text_style": caption_style,
            "accent": str(payload.get("accent_color") or "") or (design.accent_color(still) if still else ""),
            "title_position": title_position,
            "title_style": str(payload.get("title_style") or "") or (design.title_style_for(mood) if mood else
                                                                   ("fade", "slide_up", "zoom", "typewriter")[s % 4])}


def _effect(item: dict):
    from app.media import video_effects as fx

    return fx.Effect(kind=str(item.get("type")), start=_number(item.get("start"), 0.0) or 0.0,
                     end=_number(item.get("end")),
                     strength=min(3.0, max(0.2, _number(item.get("strength"), 1.0) or 1.0)), asked=True)


def _overlay(item: dict):
    from app.media import video_effects as fx

    path = _readable(item.get("path"))
    if path is None:
        return None
    layout = str(item.get("layout") or "bottom-right")
    return fx.Overlay(path=path, start=_number(item.get("start"), 0.0) or 0.0, end=_number(item.get("end")),
                      layout=layout if layout in fx.LAYOUTS else "bottom-right",
                      source_start=_number(item.get("source_start"), 0.0) or 0.0,
                      chroma_key=bool(item.get("green_screen")),
                      size=min(0.6, max(0.15, _number(item.get("size"), 0.34) or 0.34)))


def _denoise_level(value) -> str:
    """The tool's `denoise` (true / "strong" / nothing) as the plan's level."""
    if not value:
        return ""
    return "strong" if str(value).strip().lower() in ("strong", "強", "強力") else "normal"


def _steady_line(found) -> str:
    """What the steadying measured, in words for the reply."""
    if not found:
        return ""
    files = found.get("files") or []
    if not found.get("ok") or not files:
        return "防手震沒有做成：讀不到這支影片的畫面晃動，成品是沒有修正的版本。"
    steadied = sum(1 for f in files if f.get("steadied"))
    no_gain = sum(1 for f in files if f.get("no_gain") and not f.get("steadied"))
    already = len(files) - steadied - no_gain
    if not steadied:
        if no_gain:
            return ("防手震：量過、也先試修過了。這些畫面的晃動主要來自運鏡和畫面裡的人在動，"
                    "試修後改善有限（不到四分之一），所以保留原畫面、沒有裁切。")
        return "防手震：量過了，這些畫面本來就很穩，所以沒有動它（硬修反而要裁掉邊緣）。"
    crop = round((float(found.get("zoom") or 1.0) - 1.0) * 100)
    before, after = found.get("before"), found.get("after")
    line = "防手震："
    if before and after is not None and after < before:
        line += f"試修前後實際量過，晃動比原本少了約 {round((1 - after / before) * 100)}%"
    else:
        line += "已照量到的晃動把每一格修回平順的路徑"
    line += f"；為了不露出邊緣，畫面放大了約 {crop}%（四邊各裁掉一點）。"
    if no_gain:
        line += f"另外 {no_gain} 支修了也不會比較穩（晃動來自運鏡或畫面裡的人在動），保留原畫面。"
    if already:
        line += f"另外 {already} 支本來就穩，沒有動。"
    return line


def _denoise_line(found) -> str:
    """What the noise reduction measured, in words for the reply."""
    if not found:
        return ""
    from app.media import denoise

    skipped = found.get("skipped") or {}
    why = "；".join(sorted({denoise.REASONS.get(r, "") for r in skipped.values()} - {""}))
    if "no_own_sound" in skipped.values():
        return "降噪沒有做：這支成品沒有用到影片原本的聲音。"
    if not found.get("ok"):
        return f"降噪沒有做：{why or '這段錄音太短，聽不出底噪'}。"
    line = (f"降噪：安靜處的底噪從 {found['floor_before_db']:.0f} dB 降到 {found['floor_after_db']:.0f} dB"
            f"（少了約 {found['reduced_db']:.0f} dB），說話的音量變化 {found['voice_change_db']:+.1f} dB。")
    if skipped:
        line += f"其中 {len(skipped)} 支沒有降：{why}。"
    return line


def _faces_line(found) -> str:
    if not found:
        return ""
    if not found.get("ok"):
        return "人臉馬賽克沒有做成：這台電腦的人臉偵測沒辦法執行，影片是沒打馬賽克的版本。"
    if not found.get("with_faces"):
        return "人臉馬賽克：整支片沒有偵測到正臉，所以沒有打馬賽克。"
    return (f"人臉馬賽克：在 {found['with_faces']}／{found['samples']} 個取樣畫面找到臉並打上馬賽克"
            "（側臉、很小或被遮住的臉可能偵測不到，發出去前請自己看一遍）。")


def _review_line(checks: dict) -> str:
    """What the editor's own check found and did, and what the finished film measured."""
    review, measured = checks.get("review") or {}, checks.get("measured") or {}
    bits = []
    for a, b in review.get("filled") or []:
        bits.append(f"{a:g}–{b:g} 秒原本太靜，加了慢推近")
    if review.get("moved"):
        bits.append(f"{len(review['moved'])} 張插圖原本會疊到字，已移開")
    if review.get("overlaps"):
        bits.append(f"{len(review['overlaps'])} 張插圖找不到不疊字的位置，請看一下")
    if checks.get("beat_pulses"):
        bits.append(f"畫面跟著配樂的節拍動了 {checks['beat_pulses']} 下")
    if checks.get("follow_zooms"):
        bits.append(f"螢幕上有 {checks['follow_zooms']} 處操作，鏡頭放大跟過去")
    if measured.get("seconds"):
        longest = measured.get("longest_still_s", 0)
        bits.append("成品實測每 3 秒內都有畫面變化" if longest <= 3 else f"成品實測最長有 {longest} 秒畫面幾乎沒變")
    return ("自己檢查剪好的片：" + "；".join(bits) + "。") if bits else ""


_PROJECT_ONLY_KEYS = {"revise_last", "video", "editor_draft", "name"}


def asks_only_for_a_project(payload: dict) -> bool:
    """「我要剪映專案」 after the film: nothing about the film changes, only the project is
    wanted. Live this re-cut the whole 2-minute film and the turn ran out of time
    (2026-10-27)."""
    from app.agent import editor_project_ask, turn_context

    asked = {k for k, v in payload.items() if v not in (None, "", [], False)}
    wants = (payload.get("editor_draft") is True
             or editor_project_ask.owner_choice(turn_context.owner_text()) is True)
    return bool(wants and (payload.get("revise_last") or payload.get("video")) and asked <= _PROJECT_ONLY_KEYS)


def project_for_made_film(film: Path, *, remember_choice=None) -> ToolResult | None:
    """The CapCut / 剪映 project of a film already made, written from the timeline kept when
    it was made. None when no timeline was kept (an older film): the caller makes it again."""
    from app.agent import editor_project_ask
    from app.media import capcut_draft
    from app.tools.video_produce import _editor_draft_line, _short_project_note

    if not capcut_draft.editors():
        return results.fail("no_video_editor_installed", editor_project_ask.not_installed_answer())
    tl = capcut_draft.remembered(film)
    if tl is None:
        return None
    gone = capcut_draft.missing_media(tl)
    if gone:
        return results.fail("project_media_gone",
                            "這支片用到的素材已經不在原來的地方（" + "、".join(gone[:4]) + "），"
                            "專案沒辦法照原樣存；要的話我重剪一次並一起存專案。")
    try:
        got = capcut_draft.write(capcut_draft.without_missing_sounds(tl))
    except Exception as exc:  # noqa: BLE001 - say it, never claim a project
        return results.fail("project_write_failed", f"存 CapCut 專案沒有成功（{type(exc).__name__}）。")
    if remember_choice is not None:
        remember_choice()
    line = _editor_draft_line(got) + f"這是用剪好的「{film.name}」直接存的，沒有重剪。"
    return results.ok(line, {"owner_note": _short_project_note(got), "editor_draft": got},
                      executed=True, verified=True,
                      verification_evidence=[f"project_folder:{got.get('folder')}"])


def _project_only(payload: dict) -> ToolResult | None:
    from app.media import edit_history

    entry = edit_history.find(str(payload.get("video") or ""))
    if entry is None or not entry.get("output"):
        return None
    film = Path(str(entry["output"]))

    def keep_choice():
        edit_history.record({**(entry.get("payload") or {}), "editor_draft": True}, film, entry.get("sheet") or {})

    return project_for_made_film(film, remember_choice=keep_choice)


def _editor_project(payload: dict, layout, film: Path, made: dict) -> tuple[str, str]:
    """The cut also written as a CapCut / 剪映 project the owner can change by hand (owner,
    2026-10-27: 「之前叫小言剪 01-06 那種是否也可以導入？」)."""
    from app.agent import editor_project_ask, turn_context
    from app.media import capcut_draft

    choice = editor_project_ask.choice_for_call(payload.get("editor_draft"), turn_context.owner_text())
    if choice is None:
        choice = editor_project_ask.answered()   # said earlier in this conversation
    if choice is not None:
        payload["editor_draft"] = choice          # remembered with the edit: a revision keeps it
    tl = None
    if layout:
        cover = film.with_name(f"{film.stem}_封面.png")
        try:
            tl = capcut_draft.from_layout(f"小言_{film.stem}", layout, int(made.get("width") or 1080),
                                          int(made.get("height") or 1920), cover if cover.exists() else None)
            capcut_draft.remember(film, tl)       # a project asked for later needs no re-cut
        except Exception:  # noqa: BLE001 - the film stands without a kept timeline
            tl = None
    if not capcut_draft.editors():
        if choice is True:
            return "", editor_project_ask.not_installed_answer()
        return "", editor_project_ask.not_installed_note()
    if choice is not True or tl is None:
        return "", ""
    try:
        got = capcut_draft.write(tl)
    except Exception as exc:  # noqa: BLE001 - the film stands; say the project was not made
        return f"另外存 CapCut 專案沒有成功（{type(exc).__name__}），影片本身不受影響。", ""
    from app.tools.video_produce import _editor_draft_line, _short_project_note

    return (_editor_draft_line(got) + "（小言畫上去的特效和文字效果要在 CapCut 裡自己加，剪好的片段、字幕、配樂都在。）",
            _short_project_note(got))


def _checks_line(checks: dict) -> str:
    """What the self-check after rendering found, said plainly - problems first."""
    if not checks:
        return ""
    bad = []
    if not checks.get("duration_ok", True):
        bad.append(f"成品長度和預計的 {checks.get('planned_seconds')} 秒對不上")
    if checks.get("black_cuts"):
        bad.append("這些切點有黑畫面：" + "、".join(f"{t:g} 秒" for t in checks["black_cuts"][:6]))
    if checks.get("silent_clips"):
        bad.append("這些段落的聲音沒有接上：" + "、".join(f"{t:g} 秒起" for t in checks["silent_clips"][:6]))
    if checks.get("pops"):
        bad.append("這些切點可能有爆音：" + "、".join(f"{t:g} 秒" for t in checks["pops"][:6]))
    if bad:
        return "剪完自己檢查發現：" + "；".join(bad) + "。"
    n = checks.get("cuts_checked") or 0
    return (f"剪完自己檢查過：長度符合，{n} 個切點沒有黑畫面也沒有爆音。" if n
            else "剪完自己檢查過：長度符合。")


# What a 「cover only」 call may carry besides the cover itself.
_COVER_ONLY_KEYS = {"cover", "title", "aspect", "video", "revise_last", "clips", "name",
                    "cover_options", "cover_titles"}


def _asks_only_for_a_cover(payload: dict) -> bool:
    asked = {k for k, v in payload.items() if v not in (None, "", [], False)}
    wants = payload.get("cover") or _cover_count(payload) > 1
    return bool(wants) and asked <= _COVER_ONLY_KEYS


def _cover_count(payload: dict) -> int:
    """How many covers to offer: 「給我三張封面挑」 is 3; one otherwise."""
    n = _number(payload.get("cover_options"), 1) or 1
    titles = [t for t in payload.get("cover_titles") or [] if str(t).strip()]
    return int(max(1, min(3, max(n, len(titles)))))


def _covers_said(made: list, title: str) -> str:
    listed = "；".join(f"{i}. {Path(m['path']).name}" + (f"（標題「{m['title'][:16]}」）" if m.get("title") else "")
                      for i, m in enumerate(made, start=1))
    return (f"做了 {len(made)} 張封面讓你挑，每張是不同的畫面和字型：{listed}。"
            "回覆時把這幾張的編號列給使用者看，請他說要用第幾張。")


def _cover_only(payload: dict) -> ToolResult:
    """「幫我補一張封面」 / 「幫這支影片做封面」: the cover alone, not the film again.

    A film 小言 made is covered from its SOURCE footage (the film's own frames carry
    subtitles), with the title it was given; any other video is covered from itself."""
    from app.media import cover as cv
    from app.media import edit_history, video_editor as ve

    entry = None
    film: Path | None = None
    clips = payload.get("clips") or []
    first = clips[0] if clips else None
    first = (first.get("path") if isinstance(first, dict) else first) if first else None
    if first:
        film = _readable(first)
        if film is None:
            return results.fail("no_readable_video", f"這支影片我讀不到：{first}")
        entry = next((e for e in reversed(edit_history.load())
                      if Path(str(e.get("output") or "")).resolve() == film.resolve()), None)
    else:
        entry = edit_history.find(str(payload.get("video") or ""))
        if entry is None:
            return results.fail("no_last_edit", "我找不到要做封面的那支影片，請告訴我是哪一支。")
        film = _readable(entry.get("output"))
        if film is None:
            return results.fail("no_readable_video", f"那支影片已經不在原來的位置：{entry.get('output')}")
    before = (entry or {}).get("payload") or {}
    sources = [s for s in (_readable((c.get("path") if isinstance(c, dict) else c))
                           for c in (before.get("clips") or [])) if s is not None] or [film]
    title = str(payload.get("title") or before.get("title") or "")
    aspect = str(payload.get("aspect") or before.get("aspect") or "")
    if not aspect:
        try:
            info = ve.probe(film)
            aspect = f"{int(info.get('width') or 9)}:{int(info.get('height') or 16)}"
        except ve.VideoEditError:
            aspect = "9:16"
    from app.agent import progress_bus

    progress_bus.report("正在挑封面")
    if _cover_count(payload) > 1:
        made = cv.make_options(sources, film.with_name(f"{film.stem}_封面.png"), count=_cover_count(payload),
                               titles=payload.get("cover_titles") or [], title=title, aspect=aspect,
                               font=str(before.get("font") or "粗黑"))
        if not made:
            return results.fail("cover_failed", "這支影片挑不出可以當封面的畫面。")
        return results.ok(_covers_said(made, title) + "影片本身沒有重剪。",
                          {"local_path": made[0]["path"], "mime_type": "image/png", "artifact_type": "image",
                           "filename": Path(made[0]["path"]).name, "film": str(film),
                           "extra_files": [{"local_path": m["path"], "mime_type": "image/png",
                                            "artifact_type": "image"} for m in made[1:]],
                           "covers": [m["path"] for m in made]},
                          executed=True, verified=True, verification_evidence=[f"covers_read_back={len(made)}"])
    got = cv.make(sources, film.with_name(f"{film.stem}_封面.png"), title=title, aspect=aspect,
                  font=str(before.get("font") or "粗黑"))
    if not got:
        return results.fail("cover_failed", "這支影片挑不出可以當封面的畫面。")
    said = (f"封面做好了：{Path(got['path']).name}（{got['width']}x{got['height']}，挑了最清楚"
            + ("、有臉" if got["face"] else "") + "的一格"
            + (f"，標題「{title[:16]}」放在畫面空的地方" if title else "") + "），存在影片旁邊。影片本身沒有重剪。")
    return results.ok(said, {"local_path": got["path"], "mime_type": "image/png", "artifact_type": "image",
                             "filename": Path(got["path"]).name, "film": str(film)},
                      executed=True, verified=True, verification_evidence=["cover_read_back"])


def _steady_film(clips: list) -> bool:
    """Every film is steady - no reframing jumps, punch-ins, beat pulses, push-ins or
    flung transitions - unless the owner's words ask for moves. First for still
    pictures (owner, 2026-10-27: 「畫面怎會亂跳？」), then for ordinary footage too
    (2026-11-02: 「不管是轉場還是正常畫面，她會一直畫面放大放小」)."""
    from app.media import design

    return bool(clips) and not design.owner_asked_for_motion()


def _footage_seconds(clips, speed: float = 1.0) -> float:
    """How long the footage given runs, every clip whole (as far as it is used)."""
    from app.media import video_editor as ve

    total = 0.0
    for c in clips:
        if c.is_image:
            total += float(c.seconds or ve.IMAGE_SECONDS)
            continue
        try:
            dur = float(ve.probe(c.path).get("duration") or 0)
        except ve.VideoEditError:
            continue
        end = min(float(c.end), dur) if c.end is not None else dur
        total += max(0.0, end - float(c.start or 0.0)) / float(c.speed or speed or 1.0)
    return total


def _minutes(seconds: float) -> str:
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} 秒"
    return f"{seconds // 60} 分" + (f" {seconds % 60} 秒" if seconds % 60 else "鐘")


def _owner_asked_a_length() -> bool:
    try:
        from app.tools.video_produce import _asked_seconds

        return bool(_asked_seconds())
    except Exception:  # noqa: BLE001
        return False


def _length_note(wanted: float, footage: float, made: float, asked: bool = True) -> str:
    """Said whenever the film is clearly shorter than the owner asked, and why. A length
    the model chose itself is not 「你要的」: 「成品是 24 秒，比你要的 30 秒短」 was said to
    someone who had named no length (installed log, 2026-11-15)."""
    if not asked or not wanted or not made or made >= wanted - max(3.0, wanted * 0.05):
        return ""
    if footage and footage < wanted - 1.0:
        return (f"素材全部加起來只有 {_minutes(footage)}，所以成品是 {_minutes(made)}，"
                f"沒辦法剪到你要的 {_minutes(wanted)}；要更長的話可以再給我其他影片。")
    return f"成品是 {_minutes(made)}，比你要的 {_minutes(wanted)}短。"


def _beside_footage(clips) -> Path:
    """Where a cut is saved when no place was named: the folder its footage came from (owner,
    2026-10-28: a film cut from a folder on the Desktop went to Videos/小言作品 and the
    person looked for it a long time), when that is a folder of the owner's where 小言 may
    add a file; else Videos/小言作品. Footage spread over several folders goes to the folder
    they share, if that is still one of the owner's."""
    import os

    from app.files import workspace_policy
    from app.media import capcut_draft, video_home

    sources = [Path(str(c.path)) for c in clips if not c.is_image] or [Path(str(c.path)) for c in clips]
    try:
        folders = list(dict.fromkeys(str(p.resolve().parent) for p in sources))
        shared = Path(folders[0] if len(folders) == 1 else os.path.commonpath(folders))
    except (OSError, ValueError, IndexError):
        return video_home()
    # 小言's own working files (downloads, drawn pictures) are not a place to look for a film.
    if not capcut_draft._stays_where_it_is(shared) or not shared.is_dir():
        return video_home()
    from app import paths

    try:
        if shared.is_relative_to(Path(paths.PROJECT_ROOT).resolve()):
            return video_home()                   # 小言's own tree (test footage) is never written into
    except (OSError, ValueError):
        return video_home()
    if not workspace_policy.can_create_new(str(shared / "小言剪輯.mp4")):
        return video_home()
    return shared


def _without_our_films(clips: list) -> tuple[list, str]:
    """A folder of footage is also where finished films are saved now, so 「剪這個資料夾的影片」
    can list one of 小言's own films (and its cover) beside the footage: those carry burned-in
    words and are left out. A film of ours given alone is a revision (_made_by_us)."""
    from app.media import edit_history

    if len(clips) < 2:
        return clips, ""
    ours = {str(p) for p in edit_history.made_here([str(c.path) for c in clips])}
    kept = [c for c in clips if str(c.path) not in ours]
    if not ours or not kept:
        return clips, ""
    names = list(dict.fromkeys(Path(p).name for p in ours))
    return kept, ("資料夾裡我之前剪好的成品（" + "、".join(names[:3]) + "）沒有拿來當素材。")


def _made_by_us(payload: dict) -> dict | None:
    """The edit-history entry whose finished film is the one clip given, else None."""
    from app.media import edit_history

    clips = payload.get("clips") or []
    if len(clips) != 1:
        return None
    first = clips[0].get("path") if isinstance(clips[0], dict) else clips[0]
    film = _readable(first) if first else None
    if film is None:
        return None
    for e in reversed(edit_history.load()):
        try:
            if e.get("output") and Path(str(e["output"])).resolve() == film.resolve():
                return e
        except OSError:
            continue
    return None


def _write_srt(video_path: Path, lines: list) -> Path | None:
    """The heard subtitles as an .srt beside the film (FilmCraft exports captions the same
    way): YouTube takes it as real captions, and any editor can open it. None when nothing
    was heard."""
    from app.media import video_translate

    rows = [(float(x["start"]), float(x["end"]), str(x["text"]).strip()) for x in lines
            if isinstance(x, dict) and str(x.get("text") or "").strip()]
    if not rows:
        return None
    target = video_path.with_suffix(".srt")
    try:
        target.write_text(video_translate.srt(rows, [t for _s, _e, t in rows]), encoding="utf-8")
    except OSError:
        return None
    return target


def _video_edit(payload: dict) -> ToolResult:
    from app.media import video_editor as ve
    from app.tools import office

    from app.media import edit_history, edit_taste

    if _asks_only_for_a_cover(payload):
        return _cover_only(payload)
    if asks_only_for_a_project(payload):
        done = _project_only(payload)
        if done is not None:
            return done
        payload = {**payload, "editor_draft": True}   # no timeline kept: made again, with it

    revision_notes: list[str] = []
    habit_note = ""
    ours = None if (payload.get("revise_last") or payload.get("video")) else _made_by_us(payload)
    from app.agent import editor_project_ask, turn_context

    ask = editor_project_ask.ask_first(payload.get("editor_draft"), turn_context.owner_text(),
                                       bool(payload.get("revise_last") or payload.get("video") or ours))
    if ask:
        return results.fail("ask_about_editor_project", ask)
    if ours is not None:
        # A film 小言 made, handed back to be cut again: its subtitles, title and cards
        # are in its pictures, so 「重剪，不要打字」 on the finished film kept every word.
        # It is re-made from its own footage instead, as a revision.
        payload = {k: v for k, v in payload.items() if k != "clips"}
        revision_notes.append("這支是我剪好的成品（畫面上已經有字），所以回到原始素材重剪")
    if ours is not None or payload.get("revise_last") or payload.get("video"):
        entry = ours or edit_history.find(str(payload.get("video") or ""))
        if entry is None and not payload.get("video"):
            legacy = _with_last_edit(payload)
            entry = {"payload": legacy, "sheet": {}} if legacy is not None else None
        if entry is None:
            return results.fail("no_last_edit",
                                f"我找不到{('「' + str(payload.get('video')) + '」這支') if payload.get('video') else '上一次'}"
                                "剪的影片設定，請告訴我要剪哪支影片。")
        changes = {k: v for k, v in payload.items() if k != "clips"}
        payload, problems = edit_history.apply(entry, changes)
        revision_notes += problems
        learned = edit_taste.learn("edit", changes)
        if learned:
            revision_notes.append("我記住了你的剪片習慣（" + "、".join(learned) + "），之後剪新片會照這樣，除非你另外說")
    else:
        payload, applied = edit_taste.apply("edit", payload)
        habit_note = edit_taste.describe(applied)
    clips, unreadable = [], []
    for item in payload.get("clips") or []:
        item = item if isinstance(item, dict) else {"path": item}
        if str(item.get("path") or "").strip().lower().startswith(("http://", "https://")):
            # A pasted link: fetched first, then cut like any file.
            fetched, why, _got = _fetch_link(str(item["path"]))
            if fetched is None:
                return results.fail("download_failed", why)
            item = {**item, "path": str(fetched)}
        path = _readable(item.get("path"))
        if path is None:
            unreadable.append(str(item.get("path") or ""))
            continue
        clips.append(ve.Clip(path, start=_number(item.get("start"), 0.0) or 0.0,
                             end=_number(item.get("end")),
                             seconds=_number(item.get("seconds"), ve.IMAGE_SECONDS),
                             speed=_number(item.get("speed")),
                             reverse=bool(item.get("reverse")),
                             freeze=min(10.0, max(0.0, _number(item.get("freeze"), 0.0) or 0.0)),
                             motion=str(item.get("motion") or "")))
    if unreadable:
        return results.fail("no_readable_video",
                            "這些檔案我讀不到（不存在，或在系統保護的位置）：" + "、".join(unreadable))
    if not clips:
        return results.fail("no_clips", "沒有要剪的影片或照片（clips 放檔案路徑）。")
    clips, left_out = _without_our_films(clips)
    if left_out:
        revision_notes.append(left_out.rstrip("。"))
    # The length asked: the model's highlight_seconds, else the owner's own words (「剪 2
    # 分鐘的影片」 came out 1 min 29 s on another computer, 2026-10-27, nothing picked to it).
    talk_cut = bool(payload.get("tighten") or payload.get("remove_fillers") or payload.get("cut_mistakes"))
    wanted_seconds = _number(payload.get("highlight_seconds")) or 0.0
    if not wanted_seconds and not talk_cut:
        from app.tools.video_produce import _asked_seconds

        wanted_seconds = _asked_seconds()
    footage_seconds = _footage_seconds(clips, _number(payload.get("speed"), 1.0) or 1.0) if wanted_seconds else 0.0
    if (wanted_seconds and not payload.get("highlight_seconds") and not talk_cut
            and footage_seconds > wanted_seconds + 1.0):
        payload = {**payload, "highlight_seconds": wanted_seconds}
    tightened = ""
    if payload.get("tighten") or payload.get("remove_fillers") or payload.get("cut_mistakes"):
        max_pause = min(2.0, max(0.15, _number(payload.get("max_pause"), 0.5) or 0.5))
        clips, tightened = _tighten(clips, max_pause, payload.get("remove_fillers") is not False,
                                    cut_mistakes=payload.get("cut_mistakes") is not False,
                                    keep_cuts=payload.get("keep_cuts") or ())
        if clips is None:
            return results.fail("whisper_engine_not_installed", tightened)
    if payload.get("cut_sentences") or payload.get("cut_text"):
        clips, struck = _cut_said(clips, payload.get("cut_sentences") or (),
                                  payload.get("cut_text") or ())
        if clips is None:
            return results.fail("cut_text_not_found", struck)
        tightened = (tightened + struck) if tightened else struck
    music = logo = None
    if payload.get("music"):
        music = _readable(payload.get("music"))
        if music is None:
            return results.fail("no_readable_music", f"配樂檔讀不到：{payload.get('music')}")
    # Everything that can turn the edit down is checked BEFORE the music is made in
    # the background: a refused watermark used to leave a paid Lyria track behind.
    if payload.get("watermark"):
        logo = _readable(payload.get("watermark"))
        if logo is None:
            return results.fail("no_readable_logo", f"浮水印圖片讀不到：{payload.get('watermark')}")
    captions = [_caption(c) for c in (payload.get("captions") or [])
                if isinstance(c, dict) and c.get("text")]
    overlays, missing = [], []
    for item in payload.get("overlays") or []:
        if not isinstance(item, dict):
            continue
        ov = _overlay(item)
        if ov is None:
            missing.append(str(item.get("path") or ""))
        else:
            overlays.append(ov)
    if missing:
        return results.fail("no_readable_overlay", "疊在畫面上的這些檔案我讀不到：" + "、".join(missing))
    made_music = None
    music_job = None
    videos_ = list(dict.fromkeys(str(c.path) for c in clips if not c.is_image))
    if str(payload.get("edit_style") or "viral") != "clean" and (len(videos_) >= 2
                                                              or payload.get("highlight_seconds")):
        # A montage is always looked at (pacing needs its moments): the look starts now
        # and runs beside the rest of the preparation. One clip is looked at only when
        # nothing said opens it, so it is not looked at in advance (a free key has 20
        # looks a day).
        from app.media import footage_watch

        footage_watch.prefetch(videos_)
    if music is None and payload.get("music_mood"):
        # 「做成一支有配樂感的短片」 came back silent: there was no music file. A track
        # of the film's length is made here (free, offline, no licence question).
        from app.tools import music as music_tool
        from app.tools import office as _office

        est = 0.0
        for c in clips:
            if c.is_image:
                est += c.seconds or ve.IMAGE_SECONDS
            else:
                try:
                    dur = ve.probe(c.path).get("duration") or 0
                except ve.VideoEditError:
                    dur = 0
                est += max(0.0, (c.end or dur) - c.start) / float(c.speed or _number(payload.get("speed"), 1.0) or 1.0)
        if _number(payload.get("highlight_seconds")):
            est = _number(payload.get("highlight_seconds"))
        est = min(600.0, max(6.0, est + 2.0))
        mood_word = str(payload.get("music_mood"))
        out_dir = _office._out_dir()

        def make_music_now():
            got, info = _music_for(mood_word, est, clips, out_dir)
            if got is None:
                got, info = music_tool.make_track(mood_word, est, target=out_dir / f"配樂_{int(time.time())}.wav")
                info["source"] = "made"
            return got, info

        # Made in the background (Lyria ~15 s) while the footage is read and looked at.
        from concurrent.futures import ThreadPoolExecutor

        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="video-music")
        music_job = pool.submit(make_music_now)
        pool.shutdown(wait=False)
    fit = str(payload.get("fit") or "crop")
    from app.media import design as _design_rules

    plan = ve.Plan(
        clips=clips, aspect=_aspect_of(payload.get("aspect")),
        colour_marks=_design_rules.owner_asked_for_colour(),
        no_text=bool(payload.get("no_text")), no_seen_lines=payload.get("auto_captions") is False,
        fit=fit if fit in ("crop", "pad", "blur") else "crop",
        speed=_number(payload.get("speed"), 1.0) or 1.0, captions=captions,
        title=ve.title_lines(str(payload.get("title") or ""))[0],
        title_break=ve.title_lines(str(payload.get("title") or ""))[1], music=music,
        music_volume=_number(payload.get("music_volume"), 0.6),
        original_volume=_number(payload.get("original_volume"), 1.0),
        max_seconds=_number(payload.get("max_seconds")),
        transition=(list(payload["transitions"]) if isinstance(payload.get("transitions"), list)
                    and payload["transitions"] else str(payload.get("transition") or "none")),
        transition_seconds=_number(payload.get("transition_seconds"), 0.6) or 0.6,
        mood=str(payload.get("music_mood") or payload.get("mood") or ""),
        fade_in=_number(payload.get("fade_in"), 0.0) or 0.0,
        fade_out=_number(payload.get("fade_out"), 0.0) or 0.0,
        look=str(payload.get("look") or "none"),
        brightness=_number(payload.get("brightness"), 1.0) or 1.0,
        contrast=_number(payload.get("contrast"), 1.0) or 1.0,
        saturation=_number(payload.get("saturation"), 1.0),
        photo_motion=payload.get("photo_motion") is not False,
        watermark=logo, watermark_position=str(payload.get("watermark_position") or "top-right"),
        # Karaoke captions are captions from speech by definition: asked for 「卡拉OK字幕」
        # the model set the style and not the switch, no caption was made, and the reply
        # still described them.
        # A script given is a request for subtitles in its words (unless no words at all).
        auto_captions=(bool(payload.get("auto_captions")) or payload.get("caption_style") in _SPOKEN_STYLES
                       or (bool(str(payload.get("script") or "").strip()) and not payload.get("no_text")
                           and payload.get("auto_captions") is not False)),
        caption_style=(str(payload.get("caption_style"))
                       if payload.get("caption_style") in _CAPTION_STYLES else "plain"),
        caption_size=str(payload.get("caption_size") or "medium"),
        caption_color=str(payload.get("caption_color") or "white"),
        caption_position=str(payload.get("caption_position") or "bottom"),
        title_color=str(payload.get("title_color") or "white"),
        **_edit_design(payload, clips),
        lower_thirds=[_lower_third(lt) for lt in (payload.get("lower_thirds") or [])
                      if isinstance(lt, dict) and str(lt.get("name") or "").strip()],
        # Picture stickers only: no emoji on screen (owner, 2026-10-09).
        stickers=[_sticker({**st, "emoji": ""}) for st in (payload.get("stickers") or [])
                  if isinstance(st, dict) and st.get("image")],
        highlight_seconds=_number(payload.get("highlight_seconds")),
        beat_sync=bool(payload.get("beat_sync")),
        effects=[_effect(e) for e in (payload.get("effects") or [])
                 if isinstance(e, dict) and str(e.get("type") or "") in _EFFECT_TYPES],
        overlays=overlays,
        blur_faces=bool(payload.get("blur_faces")),
        stabilize=bool(payload.get("stabilize")),
        denoise=_denoise_level(payload.get("denoise")),
        subtitle_fixes=[f for f in payload.get("subtitle_fixes") or [] if isinstance(f, dict)],
        script=str(payload.get("script") or "").strip(),
        auto_emoji=payload.get("auto_emoji") is not False,
        steady=_steady_film(clips),
        photos_hold_their_seconds=True,
        follow_action=bool(payload.get("follow_action")),
        auto_emoji_skip=[float(t) for t in payload.get("auto_emoji_skip") or []
                         if isinstance(t, (int, float))],
        progress_bar=(str(payload.get("progress_bar_color") or "yellow")
                      if payload.get("progress_bar") else ""))
    if plan.saturation is None:
        plan.saturation = 1.0
    for cap in plan.captions:                 # the video's own type and colour, unless one says otherwise
        cap.font = cap.font or plan.font
        cap.accent = cap.accent or plan.accent
    beats = [b for b in (payload.get("storyboard") or []) if isinstance(b, dict) and b.get("kind")]
    for k, b in enumerate(beats):
        b["src"] = k                          # its place in the request, for 「拿掉第 2 個」
    story_notes: list = []
    if beats:
        from app.agent import progress_bus
        from app.media import storyboard as sb
        from app.paths import ARTIFACTS_PATH

        plan.storyboard, story_notes = sb.prepare(
            beats, ARTIFACTS_PATH / "storyboard", str(payload.get("aspect") or "9:16"),
            draw=_draw_picture, progress=progress_bus.report, find=_own_footage_finder())
    try:
        reading_note = _dress_from_footage(plan, payload, clips)
    except Exception:  # noqa: BLE001 - reading the footage advises; it never stops the edit
        import logging

        logging.getLogger(__name__).exception("reading the footage failed")
        reading_note = ""
    reading_note += _respect_burned_subtitles(plan, payload, clips)
    picked = 0
    if plan.highlight_seconds:
        # The best stretches of a long recording first (the vision model's moments
        # count), so the hook, the pace and the slow peak work on what is kept.
        if plan.viral and not plan.moments:
            _watched(plan)
        picked = ve.pick_highlights(plan)
    asked_length = _number(payload.get("highlight_seconds"))
    reading_note += _hook_and_loop(plan, payload)
    if not picked:
        # Picked highlights are already the lively seconds; trimming them again for pace
        # turned 「30 秒精華」 into 16 s.
        reading_note += _pace_montage(plan)
    reading_note += _end_on_the_peak(plan)
    if plan.viral and plan.look in ("", "none") and payload.get("saturation") is None \
            and payload.get("contrast") is None:
        # The light grade high-view Shorts carry: a little more colour and contrast
        # (vivid's 1.35 is too strong for faces). Party light read yellow-grey.
        plan.saturation, plan.contrast = 1.12, 1.05
    if plan.seen_lines and _talked_through(plan):
        # Somebody talks through it: the subtitles are what they say; lines written
        # from the pictures were drawn on top of them.
        plan.seen_lines = []
    if plan.viral:
        reading_note += _slow_peak(plan)
    if plan.no_seen_lines or plan.no_text:
        # 「不要字幕」 means none: lines written from the pictures are subtitles too.
        plan.seen_lines, plan.ending_line = [], ""
    if plan.no_text:
        reading_note += _without_words(plan)
    if payload.get("translated_captions"):
        # A translation laid on the film's own look: its words in the old language are
        # gone (no_text), the translated lines are shown as written, big enough to read
        # on a phone and above the strip a platform covers.
        from app.media import aspects

        shape = aspects.value(plan.aspect) if plan.aspect and plan.aspect != "original" else None
        if shape is None:
            try:
                first = ve.probe(next(c.path for c in plan.clips if not c.is_image))
                shape = float(first.get("width") or 16) / float(first.get("height") or 9)
            except (StopIteration, ve.VideoEditError):
                shape = 16 / 9
        tall = shape < 1.0
        plan.captions = [ve.Caption(str(c.get("text") or ""), float(c.get("start") or 0.0),
                                    _number(c.get("end")), position="lower" if tall else "bottom",
                                    size="large", style="outline", kept=True)
                         for c in payload["translated_captions"] if str(c.get("text") or "").strip()]
        plan.auto_captions = False
        reading_note = reading_note.replace(
            "照你說的，影片裡不放任何文字（字幕、標題、字卡都沒有）；封面標題照放。", "")
    if asked_length:
        _fit_length(plan, asked_length)
    if music_job is not None:
        plan.music, made_music = music_job.result()
    if made_music and made_music.get("source") == "made":
        # Our own track is made again inside the edit once the film's clock is known,
        # with its high point on the liveliest shot.
        plan.music_made = {"mood": str(payload.get("music_mood") or ""), "bpm": made_music.get("bpm")}
    where, title = office.path_in_name(str(payload.get("path") or ""), file_title(
        payload.get("name") or payload.get("title") or clips[0].path.stem + "_剪輯"))
    if where:
        target = office._office_target({**payload, "path": where}, title, "mp4")
    else:
        from app.files import protected_folders

        target = protected_folders.place(office._fresh(_beside_footage(clips) / office._safe_name(title, "mp4")))
    if target is None:
        return results.fail("target_not_allowed",
                            f"「{payload.get('path')}」不是小言可以存檔的資料夾，請換一個已授權的位置。")
    shapes = ve.plans_for_shapes(plan, payload.get("also_formats") or [])
    try:
        from app.media import video_transcript as vt

        from app.agent import progress_bus

        made = ve.edit(plan, target, transcribe=_transcriber(words=plan.caption_style in _SPOKEN_STYLES
                                                             or bool(plan.script))
                       if plan.auto_captions else None, known_words=vt.known_words,
                       progress=lambda f: progress_bus.report(f"剪接輸出中 {int(f * 100)}%", fraction=f))
    except ve.VideoEditError as exc:
        return results.fail("video_edit_refused", str(exc))
    except Exception as exc:  # noqa: BLE001 - say it failed; never claim a file
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        return results.fail("video_edit_failed", f"剪輯沒有完成（{type(exc).__name__}）。")
    layout = made.pop("layout", None)      # for the CapCut project only; never sent to the model
    path = Path(made["path"])
    sound = "有聲音" if made["has_audio"] else "沒有聲音"
    summary = (f"影片剪好了：{office._where(path)}，長 {made['seconds']} 秒，"
               f"{made['width']}x{made['height']}，{sound}。")
    if made_music and made_music.get("source") == "folder":
        summary += f"配樂用了你「小言配樂」資料夾裡的「{made_music['label']}」，最熱鬧的段落對在最精彩的畫面。"
    elif made_music and made_music.get("source") == "lyria":
        summary += f"配樂是 Google AI（Lyria）為這支片作的{made_music['label']}風格曲子，最熱鬧的段落對在最精彩的畫面。"
    elif made_music:
        summary += (f"配樂是在這台電腦上做的{made_music['label']}風格音樂（每分鐘 {made_music['bpm']} 拍），"
                    "不花錢、沒有版權問題。")
    if picked or plan.beat_sync:
        summary += f"實際用了 {made.get('clips_used')} 段畫面。"
    summary += tightened
    summary += reading_note
    summary += _dressing_line(made.get("checks") or {}, plan, story_notes)
    summary += _review_line(made.get("checks") or {})
    moments = (made.get("checks") or {}).get("auto_moments") or []
    if moments and plan.auto_effects:
        what = "重點放大" if "zoom_punch" in plan.auto_effects else "閃光"
        summary += f"在 {len(moments)} 個重點時刻（" + "、".join(f"{t:g} 秒" for t in moments[:6]) + f"）加了{what}。"
    elif plan.auto_effects:
        summary += "沒有找到明顯的重點時刻，所以沒加特效（硬加反而會亂）。"
    heard = made.get("captions_heard")
    if plan.auto_captions:
        summary += {"unavailable": "自動字幕沒做：這台電腦沒有語音辨識引擎、也還沒設定 Gemini 金鑰（可以用「安裝語音引擎」補裝，或到設定填 Gemini 金鑰）。",
                    "no_speech": "自動字幕沒做：影片裡沒有聲音。"}.get(
            heard, f"自動字幕：聽出 {heard} 句。" if heard else "自動字幕：沒聽到有人說話。")
        lines = made.get("heard_lines") or []
        if lines:
            summary += ("字幕內容：" + "／".join(f"{i}.{ln['text']}" for i, ln in enumerate(lines[:12], start=1))
                        + "。有聽錯的字，用 subtitle_fixes 改（例如把「燒錄」改成「備份」），其他不用重講。")
    sheet = edit_history.sheet(made.get("beats") or [], made.get("heard_lines") or [], plan)
    summary += edit_history.describe(sheet)
    if habit_note:
        summary += habit_note
    if revision_notes:
        summary += "；".join(revision_notes) + "。"
    summary += _faces_line((made.get("checks") or {}).get("faces"))
    summary += _steady_line((made.get("checks") or {}).get("stabilized"))
    summary += _denoise_line((made.get("checks") or {}).get("denoise"))
    summary += _script_line((made.get("checks") or {}).get("script"))
    summary += _checks_line(made.get("checks") or {})
    srt_file = _write_srt(path, made.get("heard_lines") or [])
    extra_files, more = _shapes_and_cover(
        shapes, path, payload, plan,
        render=lambda p_, out: ve.edit(p_, out, transcribe=_transcriber(words=p_.caption_style in _SPOKEN_STYLES)
                                       if p_.auto_captions else None, known_words=vt.known_words),
        sources=[c.path for c in plan.clips if not c.is_image][:1] or [c.path for c in plan.clips[:3]],
        title=plan.title or plan.hook_text,
        option_sources=list(dict.fromkeys(c.path for c in plan.clips))[:6])
    summary += more
    project_line, project_note = _editor_project(payload, layout, path, made)
    summary += project_line
    length_note = _length_note(wanted_seconds, footage_seconds, float(made.get("seconds") or 0),
                               asked=_owner_asked_a_length())
    summary += length_note
    if srt_file is not None:
        extra_files.append({"local_path": str(srt_file), "mime_type": "application/x-subrip",
                            "artifact_type": "file"})
        summary += f"字幕檔另存成「{srt_file.name}」，上傳 YouTube 或用其他剪輯軟體時可以直接用。"
    # Remembered with the clips as given (before tightening), so a revision re-plans.
    remembered = {**payload, "clips": [c if isinstance(c, dict) else {"path": c}
                                       for c in payload.get("clips") or []]}
    remembered["storyboard"] = [{k: v for k, v in b.items() if k not in ("src", "image")}
                                for b in remembered.get("storyboard") or [] if isinstance(b, dict)]
    _remember_edit(remembered)
    edit_history.record(remembered, path, sheet)
    return results.ok(summary, {**made, "local_path": str(path), "mime_type": "video/mp4",
                                "artifact_type": "video", "filename": path.name, "extra_files": extra_files,
                                "owner_note": "\n".join(n for n in (habit_note, length_note, project_note) if n)},
                      executed=True, verified=True,
                      verification_evidence=[f"mp4_reopened:{made['seconds']}s",
                                             f"bytes={made['bytes']}"]
                      + [f"also:{Path(f['local_path']).name}" for f in extra_files])


def _map_find(args: dict) -> dict:
    folders = args.get("folders") or args.get("folder") or []
    return {"query": args.get("query") or "", "on_date": args.get("on_date") or "",
            "kind": args.get("kind") or "video",
            "within_days": args.get("within_days"), "limit": args.get("limit"),
            "folders": [folders] if isinstance(folders, str) else list(folders)}


def _map_info(args: dict) -> dict:
    paths = args.get("paths") or args.get("path") or []
    return {"paths": [paths] if isinstance(paths, str) else list(paths), "understand": bool(args.get("understand")),
            "watch": bool(args.get("watch"))}


_EDIT_KEYS = ("aspect", "fit", "speed", "captions", "title", "music", "music_volume",
              "original_volume", "max_seconds", "path", "name", "transition", "transition_seconds",
              "fade_in", "fade_out", "look", "brightness", "contrast", "saturation",
              "photo_motion", "watermark", "watermark_position", "auto_captions",
              "stickers", "highlight_seconds", "beat_sync", "transitions",
              "tighten", "remove_fillers", "max_pause", "caption_style", "caption_size", "music_mood",
              "caption_color", "caption_position", "title_style", "lower_thirds", "revise_last",
              "effects", "overlays", "blur_faces", "stabilize", "denoise", "progress_bar", "progress_bar_color",
              "font", "text_style", "accent_color", "title_position", "title_color", "auto_effects",
              "edit_style", "storyboard", "sound_effects", "hook", "loop", "beat_pulse", "caption_look",
              "also_formats", "cover", "video", "remove_items", "change_items", "subtitle_fixes", "script",
              "auto_emoji", "follow_action", "no_text", "cut_mistakes", "keep_cuts",
              "cut_sentences", "cut_text", "cover_options", "cover_titles", "editor_draft", "background")


def _job_title(payload: dict) -> str:
    """What a cut is called while it runs behind the conversation."""
    from pathlib import PureWindowsPath

    named = str(payload.get("title") or payload.get("name") or "").replace("／", "").strip()
    if not named:
        clips = payload.get("clips") or []
        first = clips[0] if clips else {}
        path = str(first.get("path") if isinstance(first, dict) else first or "")
        named = PureWindowsPath(path).stem if path else ""
    return f"剪影片「{named[:20]}」" if named else "剪影片"


def _video_edit_job(payload: dict) -> ToolResult:
    """A cut takes minutes and needs neither the screen nor an answer: it runs as a job, so
    a new request from the owner lets it go on behind instead of throwing it away."""
    from app.agent import background_jobs

    busy = background_jobs.revises_a_film_still_being_made("video_edit", payload)
    if busy is not None:
        return busy
    work = {k: v for k, v in payload.items() if k != "background"}
    return background_jobs.run("video_edit", _job_title(payload), lambda: _video_edit(work),
                               background=bool(payload.get("background")))


def _map_transcript(args: dict) -> dict:
    return {"path": args.get("path") or "", "start": args.get("start"), "end": args.get("end")}


def _map_edit(args: dict) -> dict:
    clips = args.get("clips") or []
    if isinstance(clips, (str, dict)):
        clips = [clips]
    return {"clips": list(clips), **{k: args.get(k) for k in _EDIT_KEYS}}


_CLIP = {"type": "object", "required": ["path"], "properties": {
    "path": {"type": "string", "description": "影片或照片的完整路徑"},
    "start": {"type": "number", "description": "從第幾秒開始（影片）"},
    "end": {"type": "number", "description": "到第幾秒結束（影片）"},
    "seconds": {"type": "number", "description": "照片要停留幾秒（預設 3）"},
    "speed": {"type": "number", "description": "只有這一段的速度（慢動作 0.5、快轉 2）；"
              "速度曲線就把同一段拆成幾段、各給不同 speed"},
    "reverse": {"type": "boolean", "description": "這一段倒著播（倒放）"},
    "freeze": {"type": "number", "description": "這一段播完停格幾秒（定格）"},
    "motion": {"type": "string", "enum": ["in", "out", "left", "right", "none"],
               "description": "照片的鏡頭運動：推近、拉遠、往左／右平移"}}}
_TEXT = {"type": "object", "required": ["text"], "properties": {
    "text": {"type": "string", "description": "一句 6～10 字、點出畫面裡具體的人事物（誰、穿什麼、在做什麼），"
             "像觀眾在吐槽或驚呼；不要「精彩回顧」「歡樂時光」這種每支片都能用的空話。超過 7 字用「／」標出前後兩拍的分界，"
             "斷在兩個完整的詞中間（例如「綠衣參賽者／全部看傻」）"},
    "start": {"type": "number"}, "end": {"type": "number"},
    "position": {"type": "string", "enum": ["bottom", "top", "center"]},
    "size": {"type": "string", "enum": ["small", "medium", "large", "huge"]},
    "color": {"type": "string", "description": "white/yellow/red/pink/blue/green/orange/black 或 #RRGGBB"},
    "box": {"type": "boolean", "description": "文字後面加半透明底"},
    "fade": {"type": "boolean", "description": "淡入淡出"},
    "font": {"type": "string", "enum": ["黑體", "細黑", "粗黑", "明體", "楷體"]},
    "style": {"type": "string", "enum": ["box", "outline", "shadow", "accent", "underline", "plain"]},
    "accent_color": {"type": "string", "description": "accent／underline 樣式的顏色 #RRGGBB"},
    "align": {"type": "string", "enum": ["left", "center", "right"]}}}
_STICKER = {"type": "object", "properties": {
    "image": {"type": "string", "description": "貼圖用的 PNG 圖片路徑（不用 emoji：影片上不放 emoji）"},
    "start": {"type": "number"}, "end": {"type": "number"},
    "position": {"type": "string", "enum": ["top-left", "top", "top-right", "left", "center", "right",
                                            "bottom-left", "bottom", "bottom-right"]},
    "size": {"type": "number", "description": "佔畫面寬度的比例，預設 0.18"},
    "animation": {"type": "string", "enum": ["pop", "bounce", "float", "spin", "pulse", "shake", "none"]}}}
_EFFECT = {"type": "object", "required": ["type", "start"], "properties": {
    "type": {"type": "string", "enum": list(_EFFECT_TYPES),
             "description": "zoom_punch 重點放大、zoom_slow 慢慢推近、shake 畫面震動、flash 白光閃、"
                            "glitch 故障閃爍、blur 模糊、countdown 倒數大數字、confetti 彩帶從兩側噴發（慶祝、抽獎、乾杯）、"
                            "sparkle 亮片閃光（重點、驚喜）、rgb_split 色彩分離一下（節奏點、轉折）、"
                            "film_grain 膠片顆粒加暗角（復古、電影感，給 start 和 end 涵蓋整段）"},
    "start": {"type": "number", "description": "成品第幾秒開始"},
    "end": {"type": "number", "description": "到第幾秒（不給就用合適的短長度）"},
    "strength": {"type": "number", "description": "強度 0.2–3（預設 1）"}}}
_OVERLAY = {"type": "object", "required": ["path"], "properties": {
    "path": {"type": "string", "description": "要疊上去的影片或照片（PNG 可透明）"},
    "start": {"type": "number", "description": "成品第幾秒出現"},
    "end": {"type": "number", "description": "到第幾秒（影片不給就播到它結束）"},
    "layout": {"type": "string", "enum": ["top-right", "top-left", "bottom-right", "bottom-left",
                                          "left", "right", "top", "bottom", "full"],
               "description": "四個角＝子母畫面；left/right/top/bottom＝分割畫面的那一半；full＝整個畫面（配綠幕）"},
    "size": {"type": "number", "description": "子母畫面小框佔畫面寬度比例（預設 0.34）"},
    "source_start": {"type": "number", "description": "從這支影片的第幾秒開始放"},
    "green_screen": {"type": "boolean", "description": "去掉綠幕（或藍幕）背景，只留人或物"}}}
_BEAT = {"type": "object", "required": ["kind"], "properties": {
    "kind": {"type": "string", "enum": ["illustration", "broll", "callout", "list", "counter",
                                        "steps", "compare", "quote", "stat", "chapter"],
             "description": "illustration 跳出一張 AI 畫的插圖貼紙；broll 全畫面插入畫面（AI 畫或使用者的照片影片）；"
                            "callout 一句重點大字砸進來；list 條列一項一項出現；counter 數字跳動到某個值。"
                            "動態資訊卡（設計感動畫，講到流程、比較、金句、數據、段落時用）："
                            "steps 步驟卡（items 每一步、可加 title）；compare 前後對比卡（before／after，可加 before_label／after_label）；"
                            "quote 金句卡（text，可用「／」分行，by 是誰說的）；stat 數據卡（value 數字、unit 單位、label 說明）；"
                            "chapter 段落標題卡（text，可加 number 例如 PART 2）"},
    "at": {"type": "string", "description": "這個效果出現時正在說的話（逐字稿原文的幾個字，例如「三倍」）"},
    "start": {"type": "number", "description": "或直接給成品第幾秒"},
    "seconds": {"type": "number", "description": "顯示幾秒（不給用合適長度）"},
    "prompt": {"type": "string", "description": "illustration／broll 要畫的東西（英文描述較準，不含文字）"},
    "path": {"type": "string", "description": "broll 用使用者自己的照片或影片"},
    "find": {"type": "string", "description": "broll 先在使用者自己的照片影片裡找（檔名或資料夾含這些字，"
                                              "例如「台南 牛肉湯」），找不到才照 prompt 畫"},
    "emoji": {"type": "string"},
    "text": {"type": "string", "description": "callout 的大字（短，6 字內最好）"},
    "items": {"type": "array", "items": {"type": "string"}, "description": "list 的每一項"},
    "item_at": {"type": "array", "items": {"type": "string"}, "description": "list 每一項出現時說的話"},
    "to": {"type": "number", "description": "counter 跳到的數字"},
    "from": {"type": "number"},
    "suffix": {"type": "string", "description": "counter 的單位，例如 % 倍 萬"},
    "title": {"type": "string", "description": "steps 卡的標題"},
    "before": {"type": "string"}, "after": {"type": "string"},
    "before_label": {"type": "string"}, "after_label": {"type": "string"},
    "by": {"type": "string", "description": "quote 是誰說的"},
    "value": {"type": "number", "description": "stat 的數字"},
    "unit": {"type": "string", "description": "stat 的單位"},
    "label": {"type": "string", "description": "stat 數字下面的說明"},
    "number": {"type": "string", "description": "chapter 的段落編號，例如 PART 2"}}}
_LOWER_THIRD = {"type": "object", "required": ["name"], "properties": {
    "name": {"type": "string", "description": "人名或大字"},
    "title": {"type": "string", "description": "職稱或小字說明"},
    "start": {"type": "number"}, "end": {"type": "number", "description": "不給就顯示 4 秒"},
    "color": {"type": "string", "description": "左邊色條的顏色"}}}

def _video_habits(payload: dict) -> ToolResult:
    """What 小言 has learned about how the owner likes videos made, and forgetting it."""
    from app.media import edit_taste

    if payload.get("action") == "forget":
        n = edit_taste.forget(str(payload.get("tool") or ""), str(payload.get("key") or ""))
        left = {**edit_taste.habits("edit"), **edit_taste.habits("produce")}
        return results.ok(f"已經忘掉（清掉 {n} 筆修改紀錄）。" + ("" if not left else
                          "還記得的：" + "、".join(edit_taste.label(k, v) for k, v in left.items()) + "。"),
                          {"forgotten": n, "habits": left}, executed=True, verified=True,
                          verification_evidence=[f"forgotten:{n}"])
    found = {"edit": edit_taste.habits("edit"), "produce": edit_taste.habits("produce")}
    bits = [f"剪片：{edit_taste.label(k, v)}" for k, v in found["edit"].items()] + \
           [f"做影片：{edit_taste.label(k, v)}" for k, v in found["produce"].items()]
    summary = ("我從你改過的影片學到的習慣：" + "；".join(bits) + "。剪新片時，你沒指定的地方會照這樣。"
               if bits else "還沒有學到固定的習慣（同一個設定要改過兩次一樣的才算）。")
    return results.ok(summary, {"habits": found}, executed=True, verified=True,
                      verification_evidence=["habits_read"])


def _video_translate(payload: dict) -> ToolResult:
    """「把這支翻成英文字幕」「配成日文」: the video in another language - translated
    subtitles burned in, a dubbed voice over the original sound kept low, and an .srt
    beside it (app/media/video_translate.py)."""
    from app.agent import progress_bus
    from app.media import video_editor as ve
    from app.media import video_transcript as vt
    from app.media import video_translate as vtr
    from app.tools import office

    path = _readable(payload.get("path"))
    if path is None:
        return results.fail("no_readable_video", f"這支影片我讀不到：{payload.get('path') or '沒有給檔案'}")
    lang = vtr.language(payload.get("language"))
    if lang is None:
        return results.fail("language_not_supported",
                            f"「{payload.get('language') or ''}」我還不會翻配，可以選：{vtr.supported()}。")
    want_subs = payload.get("subtitles") is not False
    want_dub = bool(payload.get("dub"))
    if not want_subs and not want_dub:
        want_subs = True
    hear = _transcriber(words=True)
    if hear is None and vt.cached(path) is None:
        return results.fail("whisper_engine_not_installed",
                            "這台電腦沒有語音辨識引擎、也還沒設定 Gemini 金鑰，聽不出影片在說什麼，沒辦法翻譯。")
    data = vt.transcript(path, hear)
    segs = [(float(s), float(e), str(t)) for s, e, t in data.get("segments") or [] if str(t).strip()]
    if not data.get("ok") or not segs:
        return results.fail("nothing_said", "這支影片沒聽到有人說話，沒有東西可以翻譯。")
    progress_bus.report(f"正在翻成{lang}（{len(segs)} 句）")
    lines = vtr.translate(segs, lang)
    if lines is None:
        return results.fail("translate_failed",
                            "這次沒翻譯成功（需要 Gemini 金鑰，或 AI 暫時沒回應），我沒有自己亂翻。")
    stem = path.stem[:30]
    male = str(payload.get("voice") or "") == "male"
    voice = vtr.LANGUAGES[lang][2 if male else 1]
    spoken = None
    if want_dub:
        # Spoken first: a line too long for its sentence's time is said shorter, and
        # the subtitles and the .srt then show the line that is actually heard.
        try:
            length_src = float(ve.probe(path).get("duration") or 0.0) or None
        except ve.VideoEditError:
            length_src = None
        spoken = vtr.voice_lines(segs, lines, voice, lang, duration=length_src, progress=progress_bus.report)
        lines = spoken["lines"]
    base = path
    if want_subs:
        progress_bus.report(f"正在把{lang}字幕放上影片")
        lines_on_film = [{"text": line, "start": s, "end": e} for (s, e, _t), line in zip(segs, lines)]
        if _made_by_us({"clips": [{"path": str(path)}]}) is not None:
            # A film 小言 cut: re-made from its footage with the same look, its words
            # in the old language replaced by the translation (they were burned in).
            request = {"clips": [{"path": str(path)}], "no_text": True, "cover": False,
                       "translated_captions": lines_on_film}
        else:
            request = {"clips": [{"path": str(path)}], "edit_style": "clean", "auto_captions": False,
                       "no_text": True, "cover": False, "hook": False, "loop": False,
                       "translated_captions": lines_on_film}
        sub_result = _video_edit({**request, "name": str(payload.get("name") or f"{stem}_{lang}字幕")})
        if not sub_result.success:
            return results.fail(sub_result.error_type or "subtitles_failed",
                                "翻譯好了，但字幕放上影片時失敗：" + (sub_result.error_message or ""))
        base = Path(sub_result.data["local_path"])
    final, said_dub = base, ""
    if want_dub:
        try:
            length = float(ve.probe(base).get("duration") or 0.0) or None
        except ve.VideoEditError:
            length = None
        track = vtr.dub_track(path, segs, lines, voice, duration=length, voices=spoken["voices"],
                              progress=progress_bus.report)
        if not track["spoken"]:
            return results.fail("dub_failed", "配音的語音服務這次沒有回應，影片沒有配成"
                                + ("（字幕版已經做好：" + base.name + "）" if want_subs else "") + "。")
        name = str(payload.get("name") or f"{stem}_{lang}" + ("字幕配音" if want_subs else "配音"))
        target = office._fresh(_download_folder() / f"{name}.mp4")
        try:
            progress_bus.report("正在把配音合進影片")
            final = vtr.with_sound(base, track["audio"], target)
        except progress_bus.Stopped:
            # Told to stop between the two steps: the subtitled film was only on the way.
            if want_subs and base != path:
                try:
                    base.unlink()
                except OSError:
                    pass
            raise
        if want_subs:
            try:
                base.unlink()                     # the subtitled step was only on the way
            except OSError:
                pass
        said_dub = (f"配音用{'男' if male else '女'}聲的{lang}，{track['spoken']}/{len(segs)} 句都配上了，"
                    "原本的聲音在配音時降低保留")
        if spoken["shortened"]:
            said_dub += f"；{spoken['shortened']} 句翻譯太長講不完，請 AI 改短了（字幕也是改短後的那句）"
        if track["faster"]:
            said_dub += f"；{track['faster']} 句比原本講得長，稍微講快一點塞進原來的時間"
        if track["ran_over"]:
            said_dub += f"（其中 {track['ran_over']} 句還是超出一點，會壓到下一句的開頭）"
        if track["missing"]:
            said_dub += f"；{track['missing']} 句語音服務沒回應、沒配到"
        said_dub += "。"
    srt_path = final.with_name(f"{final.stem}.srt")
    srt_path.write_text(vtr.srt(segs, lines), encoding="utf-8")
    try:
        before = float(ve.probe(path).get("duration") or 0.0)
        info = ve.probe(final)
    except ve.VideoEditError as exc:
        return results.fail("translate_failed", f"做好的影片讀不回來（{exc}）。")
    same_length = abs(float(info.get("duration") or 0.0) - before) < 0.6
    sample = "；".join(f"「{t[:18]}」→「{line[:30]}」" for (_s, _e, t), line in list(zip(segs, lines))[:3])
    summary = (f"翻成{lang}了（{len(segs)} 句）：{final.name}"
               + ("，字幕已經放上影片" if want_subs else "") + "。" + said_dub
               + f"翻譯對照（前幾句）：{sample}。另外存了一份{lang}字幕檔 {srt_path.name}，上傳 YouTube 可以直接用。")
    return results.ok(summary, {"local_path": str(final), "mime_type": "video/mp4", "artifact_type": "video",
                                "filename": final.name, "language": lang, "lines": len(segs),
                                "extra_files": [{"local_path": str(srt_path), "mime_type": "text/plain",
                                                 "artifact_type": "file"}],
                                "dubbed": want_dub, "subtitled": want_subs},
                      executed=True, verified=bool(same_length and (info.get("has_audio") or not want_dub)),
                      verification_evidence=[f"duration={info.get('duration')}", f"source={before}",
                                             f"has_audio={info.get('has_audio')}"])


def _download_folder() -> Path:
    """Videos\\小言作品, or Downloads\\小言作品 where Windows guards the Videos folder."""
    from app.files import protected_folders
    from app.media import video_home

    # The editor's own rule (video_home), so a test's XIAOYAN_MEDIA_OUTPUT is honoured
    # and nothing lands in the owner's Videos folder from a test run.
    return protected_folders.place(video_home() / "probe.mp4").parent


# A video only a signed-in viewer can see. 小言 never reads the browser's sign-in
# data (cookies are the owner's secrets, and Chrome encrypts them anyway); what the
# owner can do in their own browser, 小言 can do there: a platform offers 「下載影片」
# on the owner's own posts. The second half tells the model how, with the generic
# browser tools; nothing here knows any one site.
_SIGNED_IN_ONLY = (
    "這支影片要登入才看得到（或是私人影片）。我不會讀你瀏覽器裡的登入資料，所以不能直接下載。"
    "如果是你自己發的影片，平台通常有「下載影片」：我可以在你已登入的 Chrome 打開這篇、幫你按下載，"
    "下載好再剪。"
    "【給小言的做法】使用者要剪這支，就用 browser_open_new_tab 在他的 Chrome 打開 {url}，"
    "browser_snapshot 找貼文的「更多／⋯／選項」按鈕點開，再找「下載影片」「下載」「Download」並點它，"
    "接著用 file_wait_for_download 等檔案下載完，最後用那個檔案 video_edit。"
    "選單裡沒有下載選項，就照實說：這支不是使用者自己的影片，平台不提供下載，小言不能抓別人的私人影片。")


def _fetch_link(url: str) -> tuple[Path | None, str, dict]:
    """(the downloaded file, '' or why not, what was downloaded)."""
    from app.agent import progress_bus
    from app.media import video_download as vd

    try:
        got = vd.fetch(url, _download_folder(), progress=progress_bus.report)
    except vd.DownloadError as exc:
        if getattr(exc, "login", False):
            return None, _SIGNED_IN_ONLY.format(url=url), {"login": True}
        return None, str(exc), {}
    except Exception as exc:  # noqa: BLE001 - a failed download is said, never faked
        return None, f"影片沒有下載成功（{type(exc).__name__}）。", {}
    return Path(got["path"]), "", got


def _video_download(payload: dict) -> ToolResult:
    """「把這支 YouTube 剪成短影音」 starts with the video on this computer."""
    from app.media import video_editor as ve

    url = str(payload.get("url") or "")
    path, why, got = _fetch_link(url)
    if path is None:
        return results.fail("login_required" if got.get("login") else "download_failed", why)
    try:
        info = ve.probe(path)
    except ve.VideoEditError as exc:
        return results.fail("download_failed", f"下載的檔案打不開（{exc}）。")
    minutes = float(info.get("duration") or 0.0)
    summary = (f"影片下載好了：{path.name}（{got.get('site') or '網站'}，{_length(minutes)}，"
               f"{got.get('height') or info.get('height')}p），存在「{path.parent}」。")
    return results.ok(summary, {"path": str(path), "local_path": str(path), "mime_type": "video/mp4",
                                # For the model, not for the owner: a download that ended
                                # behind the conversation is told in the summary's words.
                                "next": "接著直接用 video_info／video_edit 剪它（clips 放這個路徑）。"
                                        "回覆時提醒一句：只剪自己有權使用的影片。",
                                "artifact_type": "video", "filename": path.name, "title": got.get("title"),
                                "seconds": info.get("duration"), "site": got.get("site")},
                      executed=True, verified=bool(info.get("duration")),
                      verification_evidence=[f"duration={info.get('duration')}", f"height={info.get('height')}"])


def _stem_of(payload: dict, key: str) -> str:
    from pathlib import PureWindowsPath

    value = str(payload.get(key) or "")
    return PureWindowsPath(value).stem[:20] if value and "://" not in value else ""


def _video_translate_job(payload: dict) -> ToolResult:
    """Translating and dubbing a film takes minutes and needs neither the screen nor an
    answer: like a cut, it goes on behind the conversation when the owner says something
    else, and is told when it is done (background_jobs)."""
    from app.agent import background_jobs

    work = {k: v for k, v in payload.items() if k != "background"}
    named = _stem_of(payload, "path")
    return background_jobs.run("video_translate", f"翻譯影片「{named}」" if named else "翻譯影片",
                               lambda: _video_translate(work), background=bool(payload.get("background")))


def _video_download_job(payload: dict) -> ToolResult:
    """A long video takes a while to arrive: the same."""
    from app.agent import background_jobs

    work = {k: v for k, v in payload.items() if k != "background"}
    return background_jobs.run("video_download", "下載影片", lambda: _video_download(work),
                               background=bool(payload.get("background")))


_SPECS = [
    ToolSpec(
        name="video_habits",
        description=("小言從使用者改片的動作學到的剪片／做影片習慣（例如字幕都改成底線、都不要開頭鉤子）："
                     "action=list 列出來；action=forget 忘掉（可只忘某個 key，例如 caption_look）。"
                     "使用者問「你學到我什麼習慣」「以後不要照之前那樣剪」時用。"),
        parameters_schema={"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "forget"]},
            "key": {"type": "string", "description": "只忘這一項（例如 caption_look、hook）"},
            "tool": {"type": "string", "enum": ["edit", "produce"]}}},
        handler=_video_habits, capability=lambda: True,
        payload_mapper=lambda a: {k: a.get(k) for k in ("action", "key", "tool")},
        risk_level="low", state=STABLE, has_integration_test=True, domain="files",
        capability_category="file",
    ),
    ToolSpec(
        name="video_find",
        description=("找使用者說的影片、配樂或照片（kind：video／audio／image；要找好幾個就把關鍵字一次放進 query，"
                     "一次找完；使用者傳給小言的檔案也找得到）：依檔名關鍵字、日期（on_date 某一天、within_days 最近幾天）"
                     "或資料夾，在影片／桌面／下載／圖片／文件、OneDrive、小言的上傳與輸出、其他磁碟裡找，"
                     "最新的排前面，附長度和一張編號縮圖。使用者說「昨天拍的那支」「剛下載的影片」"
                     "「檔名有台南的」時先用這個；只有一支就直接用，好幾支又分不出來就請他挑編號。"),
        parameters_schema={"type": "object", "properties": {
            "query": {"type": "string", "description": "檔名或資料夾裡的字，空白分開"},
            "kind": {"type": "string", "enum": ["video", "audio", "image"],
                     "description": "找影片（預設）、音樂聲音檔或照片"},
            "on_date": {"type": "string", "description": "某一天 YYYY-MM-DD（例如昨天的日期）"},
            "within_days": {"type": "integer", "description": "最近幾天內"},
            "folders": {"type": "array", "items": {"type": "string"},
                        "description": "只在這些資料夾找（完整路徑）"},
            "limit": {"type": "integer", "description": "列幾支（預設 6）"}}},
        handler=_video_find, capability=_available, payload_mapper=_map_find,
        risk_level="low", state=STABLE, has_integration_test=True, domain="files",
        capability_category="file",
    ),
    ToolSpec(
        name="video_info",
        description=("看影片的長度、畫面大小、有沒有聲音。剪之前先用這個知道要剪哪幾秒。"
                     "watch=true 會把每段畫面的縮圖給 AI 看，說出每段在演什麼、精彩時刻、鉤子和排序"
                     "（剪多段素材、派對、旅遊這類沒有對白的影片前一定先用，字幕才對得上畫面）。"
                     "understand=true 時會真的看片和聽內容：是對著鏡頭講話、旁白、配樂畫面還是風景，節奏快慢，"
                     "並建議適合的字幕和特效（使用者問「這支適合什麼字幕／特效」時用）。"),
        parameters_schema={"type": "object", "required": ["paths"], "properties": {
            "paths": {"type": "array", "items": {"type": "string"}},
            "understand": {"type": "boolean", "description": "看懂內容並建議字幕、特效（要多花幾秒）"},
            "watch": {"type": "boolean",
                      "description": "真的看每段畫面：每段在演什麼、最精彩的時刻、最適合當開頭鉤子的秒數、"
                                     "由平到嗨的排序和對得上畫面的字幕（約 20 秒）。剪多段素材或沒有對白的影片前先用"}}},
        handler=_video_info, capability=_available, payload_mapper=_map_info,
        risk_level="low", state=STABLE, has_integration_test=True, domain="files",
        capability_category="file",
    ),
    ToolSpec(
        name="video_edit",
        description=("像剪輯師一樣在本機剪影片，存成新的 MP4（原檔不動，預設存回素材所在的資料夾"
                     "（素材在小言自己的資料夾時存到「影片\\小言作品」），也可以用 path 存到別處；回覆要說存在哪個資料夾）。"
                     "使用者剪好之後才說要剪映／CapCut 專案：只給 revise_last + editor_draft=true，"
                     "會直接用剪好的那支存專案，不會重剪。可以："
                     "剪頭尾與多段接成一支、照片做成影片（照片會慢慢推近）、改比例（9:16 短影音、16:9、1:1、4:5；"
                     "fit=blur 用模糊背景填滿不留黑邊）、整支或單段變速、"
                     "轉場（crossfade 交叉溶解、slide_left/right/up/down 推移、wipe 擦除、zoom 縮放、"
                     "circle 圓形展開、page_turn 翻頁、flash 白光閃、glitch 故障閃爍、spin 旋轉甩鏡、"
                     "blur 模糊、fade_black 黑場、mix 每個切點換一種、auto 像熱門短影音：大多硬切，換場景才偶爾轉場）、"
                     "特效（effects：重點放大、慢推近、震動、白光閃、故障、模糊、倒數）、"
                     "倒放、定格、照片推近／拉遠／平移、"
                     "子母畫面、分割畫面、綠幕去背（overlays）、人臉自動馬賽克（blur_faces）、"
                     "防手震（stabilize：手持拍的畫面晃，修回平順）、降噪（denoise：風扇、冷氣、車聲這類底噪壓下去）、進度條、"
                     "片頭淡入片尾淡出、調色（look：bw 黑白、vintage 復古、warm 暖、cool 冷、vivid 鮮豔；"
                     "亮度、對比、飽和度）、標題、字幕（位置、大小、顏色、底框、淡入淡出）、"
                     "動態貼圖（stickers：表情符號或圖片，彈出、彈跳、漂浮、旋轉、脈動、搖晃）、"
                     "自動字幕（auto_captions：把影片裡說的話聽成字幕）、"
                     "自動挑精華（highlight_seconds：從長影片挑出畫面有動作、聲音熱鬧、清楚的片段，剪成這麼長）、"
                     "照音樂節拍剪（beat_sync：需要 music 或 music_mood，每個切點落在拍子上）、Logo 浮水印、"
                     "配樂（music 給檔案；沒有配樂檔就用 music_mood 在本機做一段，免費、無版權問題，"
                     "使用者說「加點音樂」「要有配樂感」時用；可拿掉原聲）、"
                     "照說話內容剪（tighten：剪掉停頓、嗯呃等語助詞，切點落在字與字之間）、"
                     "卡拉 OK 字幕（caption_style=karaoke：一次幾個字，正在說的字變色）、"
                     "人名條（lower_thirds：左下角滑進來的名字和職稱）、標題動畫（title_style：淡入、上升、放大、打字）。"
                     "每個切點的聲音都會做極短的淡入淡出避免爆音；剪完會自己檢查長度、切點黑畫面和爆音，"
                     "檢查結果照實告訴使用者。"
                     "使用者看完說「字幕大一點」「標題換成…」「再短一點」這種修改時，用 revise_last=true，"
                     "只給要改的設定，其他沿用上一次；改的是更早剪的片就用 video 給檔名裡的字。"
                     "回覆會列出畫面上加的東西的號碼和字幕的號碼：「第 2 個拿掉」用 remove_items，"
                     "「第 3 個大字換成…」用 change_items，「字幕的燒錄改成備份」用 subtitle_fixes，"
                     "「不要開頭鉤子」hook=false、「重點不要放大」auto_emoji=false。"
                     "使用者改過兩次同樣的設定，之後的新片會自動照那樣剪（回覆會說），他另外指定的優先。"
                     "成品最長 60 分鐘。"
                     "不知道是哪支影片先用 video_find，不知道多長先用 video_info；"
                     "要照內容剪（「只留講到價錢的部分」）先用 video_transcript 看逐字稿再決定 clips。"
                     "字幕時間是成品的秒數。"
                     "使用者只說「剪成短影音」這類大方向時，自己做出合理的剪輯決定。"
                     "不要套版：依影片內容和氣氛自己挑字型、文字樣式、主色、轉場和特效，不要每支都用同一套。"
                     "每一支影片預設都是高流量、要有趣的剪法（edit_style 不給就是 viral）：有人說話先 video_transcript"
                     "看說了什麼再加 storyboard（提到的東西跳插圖或插入畫面、重點砸大字、條列、數字動畫，每 3–6 秒一個、"
                     "種類混用）；沒有對白的畫面（聚會、旅遊、美食）就自己寫有梗的短字幕。"
                     "標題、字幕、貼圖都不要放 emoji（影片上不放 emoji），熱鬧感交給特效，"
                     "小言會讓字幕彈出、跳出表情貼圖、轉場配音效、配樂節拍上有律動。"
                     "字幕樣式和特效不確定就交給小言看片決定（caption_style=auto、auto_effects=true），"
                     "它會先看出影片類型和節奏再挑，並說明為什麼。"
                     "做完用白話說明做了什麼（例如「中間用淡入淡出轉場」），不要講參數名稱。"),
        parameters_schema={"type": "object", "properties": {
            "clips": {"type": "array", "items": _CLIP},
            "aspect": {"type": "string", "description": "成品畫面比例：original（照原片）、9:16（抖音／Reels／Shorts）、"
                                                       "16:9（YouTube）、1:1、4:5（IG 貼文）、4:3、21:9（電影寬螢幕），"
                                                       "或任何 寬:高（例如 2.35:1）；也可以直接寫平台名"},
            "fit": {"type": "string", "enum": ["crop", "pad", "blur"]},
            "speed": {"type": "number", "description": "整支的速度 0.25–4"},
            "transition": {"type": "string",
                           "enum": ["none", "crossfade", "slide_left", "slide_right", "slide_up",
                                    "slide_down", "wipe", "zoom", "circle", "page_turn",
                                    "flash", "glitch", "spin", "blur", "fade_black", "mix", "auto",
                                    "whip_left", "whip_right", "whip_up", "light_leak",
                                    "directional_warp", "zoom_through", "cross_zoom", "rgb_glitch", "swirl", "ripple", "dreamy", "burn", "pixelize", "blinds"],
                           "description": "directional_warp 斜向推移穿越、zoom_through 放大穿越、cross_zoom 放射狀放大模糊、"
                                          "rgb_glitch 色彩分離故障、swirl 漩渦、ripple 水波、dreamy 夢幻波浪、burn 暖光燃燒、"
                                          "pixelize 馬賽克、blinds 百葉窗；mix 每個切點換一種；"
                                          "auto（不指定時用這個）像熱門短影音：大多硬切，換場景才偶爾用簡單轉場"},
            "transitions": {"type": "array", "items": {"type": "string"},
                            "description": "要輪流用的幾種轉場，例如 [\"page_turn\", \"zoom\"]"},
            "transition_seconds": {"type": "number"},
            "fade_in": {"type": "number", "description": "片頭從黑淡入的秒數"},
            "fade_out": {"type": "number", "description": "片尾淡出成黑的秒數"},
            "look": {"type": "string", "enum": ["none", "bw", "vintage", "warm", "cool", "vivid"]},
            "brightness": {"type": "number", "description": "亮度 0.5–1.5（1 不變）"},
            "contrast": {"type": "number", "description": "對比 0.5–1.5"},
            "saturation": {"type": "number", "description": "飽和度 0–2"},
            "title": {"type": "string", "description": "開頭 3 秒的大標題。使用者沒指定就不要給：小言會看過畫面，用最抓人的那幾秒和為它寫的鉤子開場。"
                      "要給就寫成鉤子：點出畫面裡最意外的具體人事物，製造好奇（例如「猛男穿上女僕裝／全場笑翻」），"
                      "不要「年度盛會／精彩精華」這種名稱；超過 7 字用「／」標出分成兩行的地方，斷在詞和詞之間"},
            "captions": {"type": "array", "items": _TEXT},
            "auto_captions": {"type": "boolean", "description": "把影片裡說的話自動做成字幕；使用者說「不要字幕」就給 false（看畫面寫的字幕也一起不放）"},
            "no_text": {"type": "boolean",
                        "description": "使用者說「不要打字／不要放文字／字不要／畫面乾淨不要字」時給 true：影片裡完全不放字"
                                       "（字幕、開頭標題、結尾句、重點字卡、清單、數字都不放），封面標題照放。"
                                       "只拿掉字，其他照舊：不要因此把 edit_style 改成 clean（鉤子、節奏、音效、封面都保留）。"
                                       "字幕有聽錯只要改幾個字，用 subtitle_fixes，不要整個拿掉"},
            "caption_style": {"type": "string",
                              "enum": ["auto", "plain", "karaoke", "pop", "highlight", "typewriter"],
                              "description": "自動字幕的樣式。通常給 auto 或不給：小言會先看影片（對著鏡頭講話？旁白？"
                                             "配樂畫面？風景？節奏快慢？）再挑。pop 一次跳幾個字（短影音口播）、"
                                             "highlight 整句但關鍵字上主色、karaoke 正在說的字變色、"
                                             "typewriter 打字機、plain 整句"},
            "edit_style": {"type": "string", "enum": ["viral", "clean", "auto"],
                           "description": "不給就是 viral＝高流量短影音剪法（每一支都這樣剪，要有趣）：字幕一次幾個字、"
                                          "正在說的字有色塊，每句換景別，重點放大，提到的東西跳出插圖或表情貼圖，"
                                          "轉場和動作配音效，配樂節拍上有律動。clean＝乾淨簡單，只在使用者明說「簡單就好／"
                                          "不要特效／樸素一點」或只是技術處理（轉檔、只剪掉一段、靜音、壓縮）時用。"
                                          "「不要字幕／不要打字」不是 clean：照樣 viral，加 no_text=true 只拿掉字"},
            "storyboard": {"type": "array", "items": _BEAT,
                           "description": "高流量剪法的分鏡：先用 video_transcript 看逐字稿，再在講到某件事的地方放東西"
                                          "（at 填那句話裡的原文幾個字）。每 3–6 秒一個，種類要混著用，不要只放一種"},
            "sound_effects": {"type": "boolean", "description": "轉場、跳出的插圖、重點字卡配音效（viral 預設開）"},
            "hook": {"type": "boolean", "description": "開頭先放整支最有力的一句當鉤子再接正片（viral 預設開）"},
            "loop": {"type": "boolean", "description": "結尾溶回開頭畫面，讓影片可以無縫循環（viral 預設開）"},
            "beat_pulse": {"type": "boolean", "description": "畫面跟著配樂的節拍輕輕放大（viral 有配樂時預設開）"},
            "also_formats": {"type": "array", "items": {"type": "string"},
                             "description": "同一支片另外輸出的畫面比例（使用者說「也要橫的」「各平台都要」"
                                            "「IG 方形也來一份」）；字幕插圖會依每個比例重新排"},
            "cover": {"type": "boolean", "description": "封面圖（挑最清楚的一格＋標題）。有標題、多段剪成一支或 viral 時預設會做；"
                      "只要封面（「幫我補封面」「幫這支影片做封面」）就只給 cover=true 加 revise_last 或 clips（可加 title），"
                      "不要給其他剪輯設定，影片就不會重剪"},
            "background": {"type": "boolean",
                           "description": "使用者說「在背景剪」「你慢慢剪，我先做別的」才給 true：馬上回覆已開始，"
                                          "剪好時小言會通知他。沒說就不要給"},
            "editor_draft": {"type": "boolean",
                             "description": "另外存一份 CapCut／剪映專案讓使用者自己修改：使用者說要（例如回答了「要」，"
                                            "句子裡說要存專案）才給 true，使用者說不用才給 false；使用者還沒選就不要填，絕對不要自己幫他決定"},
            "cover_options": {"type": "integer", "description": "封面做幾張讓使用者挑（1–3）。「給我幾張封面挑」「多做幾個縮圖」給 3；"
                              "每張是不同畫面、不同字型"},
            "cover_titles": {"type": "array", "items": {"type": "string"},
                             "description": "每張封面各自的標題（最多 3 個，不同角度的鉤子句，超過 6 字用「／」標斷句）；"
                                            "不給就共用 title"},
            "video": {"type": "string", "description": "要修改的是之前剪的哪一支（檔名裡的字）；不給就是最近一支"},
            "remove_items": {"type": "array", "items": {"type": "integer"},
                             "description": "修改時拿掉畫面上加的第幾個東西（上次回覆列的號碼）"},
            "change_items": {"type": "array", "items": {"type": "object", "properties": {
                "n": {"type": "integer"}, "text": {"type": "string"}, "emoji": {"type": "string"},
                "prompt": {"type": "string"}, "find": {"type": "string"}}},
                             "description": "修改時換掉第幾個東西的內容（例如大字換成別的話、表情換一個）"},
            "subtitle_fixes": {"type": "array", "items": {"type": "object", "properties": {
                "from": {"type": "string"}, "to": {"type": "string"}}},
                               "description": "字幕聽錯的字：from 改成 to（影片時間不變）"},
            "script": {"type": "string",
                       "description": "講稿：使用者照著唸的稿子（貼上的全文，或 .txt / .md / .docx 檔案路徑）。"
                                      "有講稿時字幕用講稿的字、照說話的時間出現，聽錯的字自動以講稿為準；"
                                      "使用者給了講稿、稿子、腳本文字就帶上"},
            "auto_emoji": {"type": "boolean", "description": "要不要在提到重點的時刻自動放大畫面加音效（預設要；不放 emoji）"},
            "follow_action": {"type": "boolean", "description": "螢幕錄影／教學：鏡頭跟著畫面上正在變化的地方放大（看出是螢幕錄影時自動開）"},
            "caption_look": {"type": "string", "enum": ["auto", "box", "color", "underline", "card"],
                             "description": "短影音字幕正在說的字怎麼標：box 色塊、color 變色、underline 底線、"
                                            "card 整句白底卡片；不指定就看片決定（畫面雜就用卡片）"},
            "auto_effects": {"type": "boolean",
                             "description": "依影片內容自動加適合的特效：口播在講到重點的地方放大、配樂畫面在高潮處閃光；"
                                            "使用者說「加點特效」「剪得精彩一點」而沒指定哪種時用"},
            "caption_size": {"type": "string", "enum": ["small", "medium", "large", "huge"]},
            "caption_color": {"type": "string"},
            "caption_position": {"type": "string", "enum": ["bottom", "top", "center"]},
            "tighten": {"type": "boolean",
                        "description": "照說話內容剪：剪掉太長的停頓、語助詞和講錯的地方（重講、口誤、NG 話）。"
                                       "有人對鏡頭講話的影片（口播、教學、介紹、訪談）預設給 true"},
            "remove_fillers": {"type": "boolean", "description": "剪掉嗯、呃、啊（tighten 時預設開）"},
            "max_pause": {"type": "number", "description": "留下的停頓最長幾秒（預設 0.5）"},
            "cut_mistakes": {"type": "boolean",
                             "description": "剪掉講錯的地方：重講前的那一次、口誤、「好再一次／重來」這類 NG 話、"
                                            "最後沒講完的半句（tighten 時預設開；使用者說「講錯的不要剪」才給 false）"},
            "keep_cuts": {"type": "array", "items": {"type": "integer"},
                          "description": "上次回覆列出的講錯編號裡要留回來的，例如「保留第 2 處」給 [2]（配 revise_last）"},
            "cut_sentences": {"type": "array", "items": {"type": "integer"},
                              "description": "照逐字稿刪掉整句：video_transcript 列出的句子編號，例如「刪掉第 3、5 句」給 [3, 5]"
                                             "（只有一支影片時用；改上次剪的片配 revise_last）"},
            "cut_text": {"type": "array", "items": {"type": "string"},
                         "description": "照逐字稿刪掉的話，照原文一字不差抄下來，例如「把『我覺得這段表』剪掉」給"
                                        "「我覺得這段表」這幾個字；可以是一句裡的幾個字。找不到的不會亂剪"},
            "title_style": {"type": "string", "enum": ["fade", "slide_up", "zoom", "typewriter"],
                            "description": "標題怎麼出現：淡入、往上滑、放大彈出、打字機"},
            "title_position": {"type": "string", "enum": ["top", "center", "bottom"]},
            "title_color": {"type": "string"},
            "font": {"type": "string", "enum": ["黑體", "細黑", "粗黑", "明體", "楷體"],
                     "description": "整支的字型（標題、自動字幕）：黑體 現代、細黑 優雅、粗黑 醒目、明體 文藝、楷體 傳統"},
            "text_style": {"type": "string", "enum": ["box", "outline", "shadow", "accent", "underline", "plain"],
                           "description": "標題和自動字幕的樣式：底框、描邊、陰影、主色色塊、主色底線、純文字"},
            "accent_color": {"type": "string", "description": "整支的主色 #RRGGBB"},
            "lower_thirds": {"type": "array", "items": _LOWER_THIRD,
                             "description": "人名條：左下角滑入的名字＋職稱"},
            "revise_last": {"type": "boolean",
                            "description": "修改上一支剪好的影片：沿用上次所有設定，只換這次給的"},
            "effects": {"type": "array", "items": _EFFECT,
                        "description": "成品時間軸上的特效，例如講到重點時 zoom_punch、轉折處 flash"},
            "overlays": {"type": "array", "items": _OVERLAY,
                         "description": "疊上去的畫面：子母畫面、分割畫面、綠幕合成"},
            "blur_faces": {"type": "boolean", "description": "自動找出畫面裡的人臉打馬賽克"},
            "stabilize": {"type": "boolean",
                          "description": "防手震：使用者說「防手震／畫面很晃／幫我穩定畫面／手抖」才開。會量每支影片的晃動，"
                                         "修回平順的路徑（運鏡和走路的移動會保留），畫面會放大幾個百分比來藏邊緣；"
                                         "本來就穩的不會動。只要防手震、不要其他包裝時，edit_style 用 clean。"},
            "denoise": {"description": "降噪：使用者說「降噪／去雜音／背景很吵／有風扇聲、冷氣聲、嘶嘶聲」才開。"
                                       "true 是一般強度，\"strong\" 是雜音很大時用。只處理影片原本的聲音（配樂和旁白不受影響）；"
                                       "從頭到尾都是音樂或人群聲的片子降不了，會照實說。只要降噪、不要其他包裝時，edit_style 用 clean。",
                        "anyOf": [{"type": "boolean"}, {"type": "string", "enum": ["strong"]}]},
            "progress_bar": {"type": "boolean", "description": "底部加一條隨時間前進的進度條"},
            "progress_bar_color": {"type": "string"},
            "stickers": {"type": "array", "items": _STICKER},
            "highlight_seconds": {"type": "number", "description": "成品要幾秒：使用者說「剪成 2 分鐘」「30 秒精華」"
                                  "就一定要給（120、30），小言會從素材挑精華剛好湊到這個長度"},
            "beat_sync": {"type": "boolean", "description": "照配樂的節拍剪（要有 music）"},
            "photo_motion": {"type": "boolean", "description": "照片慢慢推近（預設開）"},
            "watermark": {"type": "string", "description": "Logo 圖片路徑"},
            "watermark_position": {"type": "string",
                                   "enum": ["top-right", "top-left", "bottom-right", "bottom-left"]},
            "music": {"type": "string", "description": "配樂檔路徑（mp3/wav/m4a 或有聲音的影片）"},
            "music_mood": {"type": "string",
                           "enum": ["cheerful", "warm", "lofi", "energetic", "emotional", "tech"],
                           "description": "沒有配樂檔時，在本機做一段這種氣氛的配樂（免費、無版權問題），長度自動配合影片"},
            "music_volume": {"type": "number", "description": "配樂音量 0–1（預設 0.6）"},
            "original_volume": {"type": "number", "description": "原聲音量 0–1，0 是靜音（預設 1）"},
            "max_seconds": {"type": "number", "description": "成品最長幾秒"},
            "name": {"type": "string", "description": "成品檔名"},
            "path": {"type": "string", "description": "要存的完整路徑（已授權的資料夾），不給就存輸出資料夾"}}},
        handler=_video_edit_job, capability=_available, payload_mapper=_map_edit,
        risk_level="low", state=STABLE, has_integration_test=True, domain="files",
        capability_category="file",
    ),
    ToolSpec(
        name="video_transcript",
        description=("聽一支影片或一段錄音（會議錄音、訪談、語音備忘錄，mp3/wav/m4a 都可以）在說什麼，"
                     "給逐字稿（每句的開始、結束時間）、長停頓、語助詞數量、"
                     "可能重講的地方（在本機用語音辨識，不上傳；同一個檔聽過就記住）。"
                     "要做會議記錄就先用這個拿逐字稿，再整理成決議、待辦，用 create_document 做成 Word。"
                     "使用者要「剪掉廢話／只留講到某件事的部分／把口誤剪掉」時先用這個看內容，"
                     "再用 video_edit 的 clips（原片秒數）或 tighten 剪。長影片要聽一段時間。"),
        parameters_schema={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "影片完整路徑"},
            "start": {"type": "number", "description": "只看這一秒之後"},
            "end": {"type": "number", "description": "只看到這一秒"}}},
        handler=_video_transcript, capability=_available, payload_mapper=_map_transcript,
        risk_level="low", state=STABLE, has_integration_test=True, domain="files",
        capability_category="file",
    ),
    ToolSpec(
        name="video_translate",
        description=("把一支有人說話的影片翻成別的語言：翻譯字幕直接放上影片、配音（dub=true，用當地口音的"
                     "免費 AI 語音，原本的聲音降低保留，每句塞進原本那句的時間），另外附一份 .srt 字幕檔。"
                     "「翻成英文字幕」→ language=英文；「配成日文」→ dub=true（不要字幕就 subtitles=false）；"
                     "外語影片「加中文字幕」→ language=繁體中文。可翻：英文、日文、韓文、越南文、泰文、印尼文、"
                     "馬來文、菲律賓文、西班牙文、法文、德文、繁體中文、簡體中文、粵語。"),
        parameters_schema={"type": "object", "required": ["path", "language"], "properties": {
            "path": {"type": "string", "description": "影片完整路徑"},
            "language": {"type": "string", "description": "要翻成的語言，例如 英文、日文、繁體中文"},
            "subtitles": {"type": "boolean", "description": "把翻譯字幕放上影片（預設是）"},
            "dub": {"type": "boolean", "description": "配成那個語言的語音（「配音」「配成…」才給 true）"},
            "voice": {"type": "string", "enum": ["female", "male"], "description": "配音用女聲或男聲（預設女聲）"},
            "name": {"type": "string", "description": "成品檔名（不給就自動取）"},
            "background": {"type": "boolean",
                           "description": "使用者說「在背景翻」「你慢慢翻，我先做別的」時給 true：馬上回覆，做好再通知"}}},
        handler=_video_translate_job, capability=_available,
        payload_mapper=lambda a: {k: a.get(k) for k in ("path", "language", "subtitles", "dub", "voice", "name",
                                                         "background")},
        risk_level="low", state=STABLE, has_integration_test=True, domain="files",
        capability_category="file",
    ),
    ToolSpec(
        name="video_download",
        description=("把網路上的影片（YouTube、Facebook、Instagram、TikTok 等公開影片的網址）下載到這台電腦，"
                     "存在「影片\\小言作品」，之後就能用 video_info／video_edit 剪。使用者貼一個影片網址要剪成短影音、"
                     "抓精華、翻譯字幕時，先用這個下載（網址後面的追蹤參數不用刪）。直播、播放清單、要登入的影片不行；"
                     "最長 2 小時。只剪使用者有權使用的影片。"),
        parameters_schema={"type": "object", "required": ["url"], "properties": {
            "url": {"type": "string", "description": "影片網址"},
            "background": {"type": "boolean",
                           "description": "使用者說「在背景下載」「你慢慢載」時給 true：馬上回覆，載好再通知"}}},
        handler=_video_download_job, capability=_available,
        payload_mapper=lambda a: {"url": a.get("url") or "", "background": a.get("background")},
        risk_level="low", state=STABLE, has_integration_test=True, domain="files",
        capability_category="file",
    ),
    ToolSpec(
        name="video_timeline",
        description=("把影片的一段畫成一張時間軸圖：上排畫面、中間聲音波形（看得出停頓和爆音）、"
                     "下排說的字（聽過逐字稿才有）。要確認切點、檢查剪好的成品時用，"
                     "再用 read_image 看這張圖。預設畫 60 秒，最長 10 分鐘。"),
        parameters_schema={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "影片完整路徑（原片或剪好的成品）"},
            "start": {"type": "number"}, "end": {"type": "number"}}},
        handler=_video_timeline, capability=_available, payload_mapper=_map_transcript,
        risk_level="low", state=STABLE, has_integration_test=True, domain="files",
        capability_category="file",
    ),
]

for _spec in _SPECS:
    register(_spec)
