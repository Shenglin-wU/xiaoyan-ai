"""Watch the footage before cutting it: what happens, where it peaks, what opens it.

Owner, 2026-10-09: 「我要小言知道怎麼剪影片是熱門影片，要有鉤子」. The hook was taken
only from the strongest SPOKEN line, so a party montage with music had none; and the
lines and effects were placed without anyone having looked at the pictures (the model
captioned clips it had not seen, and every film got the same moves at the same kind
of moment). Here the vision model is shown each clip - a contact sheet of frames
stamped with their second, and where the sound peaks (laughter, cheering) - and says
what happens, which moments are the strongest and of what kind, which second makes
the best cold open, and a hook title for it.

The model chooses; the times it gives are checked against the clips' real lengths and
nothing outside them is used. Results are cached per file version. No vision model or
no key: `available` False and the edit goes on as before.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

KINDS = ("laugh", "cheer", "toast", "prize", "reveal", "dance", "action", "cute", "talk", "calm")
_CACHE: dict = {}
_INFLIGHT: dict = {}                      # key -> Future of a look already under way
MAX_CLIPS = 8
FRAMES = 12
LONG_FRAMES = 24                          # a long take is looked at more closely
# Bumped whenever a prompt changes, so a look saved on disk under an older prompt is
# not reused.
PROMPT_VERSION = "2026-10-19"

_PROMPT = """你是很會剪熱門短影音的剪輯師。下面是要剪成一支短影音的 {n} 段素材，每段一張縮圖表，
每格左上角標了那一格在該段的秒數。聲音明顯變大的時間（可能是笑聲、歡呼、尖叫）：
{loud}

請看完每段，回傳 JSON（只回 JSON，不要其他文字）：
{{
 "clips": [{{"index": 段號, "summary": "這段在演什麼（一句）",
   "moments": [{{"t": 秒, "what": "發生什麼", "energy": 0到10, "kind": "laugh|cheer|toast|prize|reveal|dance|action|cute|talk|calm"}}]}}],
 "hook": {{"index": 段號, "t": 開始秒數, "seconds": 1.5到3, "text": "開頭吸睛標題，製造好奇心，14字內，不要 emoji；超過 7 字就用「／」標出分成兩行的地方，斷在詞和詞之間（例如「猛男穿上女僕裝／全場笑翻」）"}},
 "order": [由平到嗨、最後收在高點的段號順序],
 "captions": [{{"index": 段號, "t": 秒, "text": "看得到畫面內容的有梗短字幕，一句完整的話，6到10字，不要 emoji"}}],
 "_字幕寫法": "像熱門短影音：用觀眾的口吻吐槽、驚呼、設問或誇飾，點出畫面裡具體的人事物（誰、穿什麼、在做什麼）；好例子「阿嬤戴墨鏡走出巨星感」「這腰扭得比DJ還快」「誰准你穿女僕裝的」；不要空話「大家都很開心」「氣氛非常熱烈」「現場超熱鬧」",
 "ending": "整支片最後收尾的一句（笑點或號召，例如「明年尾牙見」），6到10字，不要 emoji"
}}
規則：moments 只挑真的精彩的（每段最多 3 個）；hook 選整支最讓人想看下去的 1.5～3 秒（大笑、驚喜、最誇張的畫面），
不是第一段的開頭；字幕每段素材每 2～3 秒就要有一句（整支片不能有一段沒字幕），
對得上畫面實際發生的事，不要猜；每句字幕都要是講完的一句話，不能停在「得、把、被、讓」這種講到一半的字。"""


def _duration(path: Path) -> float:
    import av

    try:
        with av.open(str(path)) as box:
            return float(box.duration or 0) / 1_000_000
    except Exception:  # noqa: BLE001
        return 0.0


def frame_count(seconds: float) -> int:
    """Frames on a clip's sheet: about one a second up to 12; a long take (a 10-minute
    event recording) is seen more closely, about one every 5 s up to 24, so its best
    moments do not fall between two frames."""
    if seconds > 60:
        return max(2, min(LONG_FRAMES, int(seconds / 5) + 1))
    return max(2, min(FRAMES, int(seconds) + 1))


def _sheet(path: Path, seconds: float, start: float = 0.0, every: float = 0.0) -> tuple[str, list[float]]:
    """A grid of frames (JPEG, base64) and the second of each frame: across the whole
    clip, or from `start` for `seconds` with one frame every `every` seconds."""
    import av
    from PIL import Image, ImageDraw

    if every > 0:
        n = max(2, min(16, int(seconds / every) + 1))
    else:
        n = frame_count(seconds)
    times = [start + seconds * (i + 0.5) / n for i in range(n)]
    tiles = []
    with av.open(str(path)) as box:
        stream = next(s for s in box.streams if s.type == "video")
        for t in times:
            box.seek(int(t * 1_000_000))
            for frame in box.decode(stream):
                img = frame.to_image()
                img.thumbnail((240, 240))
                tiles.append(img.convert("RGB"))
                break
    if not tiles:
        return "", []
    w, h = tiles[0].size
    cols = 4 if len(tiles) <= 16 else 6
    rows = -(-len(tiles) // cols)
    sheet = Image.new("RGB", (cols * w, rows * h), "black")
    pen = ImageDraw.Draw(sheet)
    for i, (tile, t) in enumerate(zip(tiles, times)):
        x, y = (i % cols) * w, (i // cols) * h
        sheet.paste(tile.resize((w, h)), (x, y))
        pen.rectangle((x, y, x + 46, y + 18), fill=(0, 0, 0))
        pen.text((x + 3, y + 3), f"{t:.1f}s", fill=(255, 255, 0))
    buf = io.BytesIO()
    sheet.save(buf, "JPEG", quality=78)
    return base64.b64encode(buf.getvalue()).decode("ascii"), times


def loud_moments(path: Path, step: float = 0.5, top: int = 4) -> list[float]:
    """Seconds where the sound rises well above the clip's own level (6 dB+)."""
    import math

    import av
    import numpy as np

    levels, times = [], []
    try:
        with av.open(str(path)) as box:
            stream = next((s for s in box.streams if s.type == "audio"), None)
            if stream is None:
                return []
            acc, acc_t, bucket = [], 0.0, None
            for frame in box.decode(stream):
                arr = frame.to_ndarray().astype(np.float32)
                if arr.ndim > 1:
                    arr = arr.mean(axis=0)
                t = float(frame.time or 0.0)
                b = int(t / step)
                if bucket is None:
                    bucket = b
                if b != bucket and acc:
                    v = np.concatenate(acc)
                    levels.append(float(np.sqrt(np.mean(v * v)) + 1e-9))
                    times.append(bucket * step)
                    acc, bucket = [], b
                acc.append(arr)
    except Exception:  # noqa: BLE001 - no sound is no peaks
        return []
    if len(levels) < 4:
        return []
    median = sorted(levels)[len(levels) // 2]
    loud = [(20 * math.log10(v / median), t) for v, t in zip(levels, times) if v > median * 2.0]
    loud.sort(reverse=True)
    picked: list[float] = []
    for _db, t in loud:
        if all(abs(t - p) > 1.0 for p in picked):
            picked.append(round(t, 1))
        if len(picked) >= top:
            break
    return sorted(picked)


def _ask(images: list[str], prompt: str) -> Optional[str]:
    """One vision call with several pictures (Gemini, the model a free key can call)."""
    from app.agent import model_router
    from app.agent.providers.gemini import generate_once
    from app.security import keystore

    key = keystore.get_api_key("gemini")
    if not key:
        return None
    model = model_router.select_model("gemini", model_router.VISION)
    parts = [{"text": prompt}] + [{"inline_data": {"mime_type": "image/jpeg", "data": b}} for b in images]
    body = json.dumps({"contents": [{"role": "user", "parts": parts}],
                       "generationConfig": {"responseMimeType": "application/json"}}).encode("utf-8")
    # A free key's day on one model can run out: the next free model is asked.
    data = generate_once(model, body, key, timeout=90)
    cand = (data.get("candidates") or [{}])[0]
    return "".join(p.get("text", "") for p in ((cand.get("content") or {}).get("parts") or []))


# Characters a Chinese sentence cannot stop on: it is still going (逗得…, 把…, 被…).
_UNFINISHED_END = set("得把被讓將對給從向往跟和與及或很超太最更在是就都也還又才而但並且")


def finished(text: str, longest: int) -> bool:
    """A line that can go on screen as it is: not empty, not too long to read in one
    beat, and not stopping mid-sentence (a trailing ellipsis or a word that leads on)."""
    raw = str(text or "").rstrip()
    body = re.sub(r"[\s，,、。.!！?？~～]+$", "", raw)
    if not body or len(body) > longest or raw.endswith(("…", "...", "⋯")):
        return False
    return body[-1] not in _UNFINISHED_END


def _clean(answer: dict, lengths: list[float]) -> dict:
    """Keep only what fits the real clips: indexes that exist, times inside them."""
    def ok(i, t=0.0):
        return isinstance(i, int) and 0 <= i < len(lengths) and 0.0 <= float(t) <= lengths[i]

    clips = []
    for c in answer.get("clips") or []:
        try:
            i = int(c.get("index"))
        except (TypeError, ValueError):
            continue
        moments = []
        for m in c.get("moments") or []:
            try:
                t, energy = float(m.get("t")), float(m.get("energy") or 0)
            except (TypeError, ValueError):
                continue
            if ok(i, t):
                kind = str(m.get("kind") or "action")
                moments.append({"t": round(t, 2), "what": str(m.get("what") or "")[:40],
                                "energy": max(0.0, min(10.0, energy)),
                                "kind": kind if kind in KINDS else "action"})
        if ok(i):
            clips.append({"index": i, "summary": str(c.get("summary") or "")[:60], "moments": moments[:3]})
    hook = answer.get("hook") or {}
    try:
        hi, ht = int(hook.get("index")), float(hook.get("t"))
        hs = max(1.2, min(3.0, float(hook.get("seconds") or 2.0)))
    except (TypeError, ValueError):
        hi, ht, hs = -1, 0.0, 0.0
    hook_text = re.sub(r"[\U0001F000-\U0001FAFF☀-➿]", "", str(hook.get("text") or "")).strip()
    if not finished(hook_text.replace("／", "").replace("/", ""), 18):
        hook_text = ""
    good_hook = ok(hi, ht) if hi >= 0 else False
    order = [i for i in (answer.get("order") or []) if isinstance(i, int) and 0 <= i < len(lengths)]
    captions = []
    for c in answer.get("captions") or []:
        try:
            i, t = int(c.get("index")), float(c.get("t"))
        except (TypeError, ValueError):
            continue
        text = re.sub(r"[\U0001F000-\U0001FAFF☀-➿]", "", str(c.get("text") or "")).strip()
        # A line is used whole or not at all: cutting it at a length put 「看把大家逗得」
        # on screen, half a sentence.
        if ok(i, t) and finished(text, 12):
            captions.append({"index": i, "t": round(t, 2), "text": text})
    return {"clips": clips,
            "hook": ({"index": hi, "t": round(ht, 2), "seconds": round(min(hs, lengths[hi] - ht), 2),
                      "text": hook_text} if good_hook and lengths[hi] - ht >= 1.0 else None),
            "order": order if sorted(set(order)) == list(range(len(lengths))) else [],
            "captions": captions,
            "ending": (lambda e: e if finished(e, 12) else "")(
                re.sub(r"[\U0001F000-\U0001FAFF☀-➿]", "", str(answer.get("ending") or "")).strip())}


def _disk(kind: str, key) -> Path:
    import hashlib

    from app import paths as _paths

    digest = hashlib.sha1(repr((PROMPT_VERSION, kind, key)).encode("utf-8")).hexdigest()[:24]
    folder = _paths.DATA_ROOT / "footage_watch"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{kind}_{digest}.json"


def _disk_get(kind: str, key):
    """A look saved earlier for exactly these files (same paths, same versions, same
    prompt). Owner, 2026-10-11: the same footage cut twice came out different, because
    every edit looked again; a change to one line re-looked at everything."""
    try:
        return json.loads(_disk(kind, key).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _disk_put(kind: str, key, value) -> None:
    try:
        _disk(kind, key).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def prefetch(paths: list) -> None:
    """Start looking at the footage now, in the background; watch() on the same files
    waits for it instead of looking twice. The look and the rest of the preparation
    (faces, speech, music) then run side by side."""
    import threading
    from concurrent.futures import Future

    files = [Path(str(p)) for p in paths][:MAX_CLIPS]
    try:
        key = tuple((str(f.resolve()), f.stat().st_mtime_ns) for f in files)
    except OSError:
        return
    if key in _CACHE or key in _INFLIGHT or _disk_get("watch", key) is not None:
        return
    fut: Future = Future()
    _INFLIGHT[key] = fut

    def run():
        try:
            fut.set_result(_look(files, key, None))
        except Exception as exc:  # noqa: BLE001
            fut.set_exception(exc)
        finally:
            _INFLIGHT.pop(key, None)

    threading.Thread(target=run, name="footage-watch", daemon=True).start()


def watch(paths: list, *, ask=None) -> dict[str, Any]:
    """What the vision model saw in these clips (see the module note)."""
    files = [Path(str(p)) for p in paths][:MAX_CLIPS]
    try:
        key = tuple((str(f.resolve()), f.stat().st_mtime_ns) for f in files)
    except OSError:
        return {"available": False, "reason": "file_missing"}
    if key in _CACHE:
        return _CACHE[key]
    if ask is None:
        saved = _disk_get("watch", key)
        if saved is not None:
            _CACHE[key] = saved
            return saved
        running = _INFLIGHT.get(key)
        if running is not None:
            try:
                return running.result(timeout=180)
            except Exception:  # noqa: BLE001 - look again below
                pass
    return _look(files, key, ask)


def _look(files: list, key, ask) -> dict[str, Any]:
    lengths = [_duration(f) for f in files]
    images, loud_lines = [], []
    for i, (f, length) in enumerate(zip(files, lengths)):
        b64, _times = _sheet(f, length) if length > 0 else ("", [])
        if not b64:
            return {"available": False, "reason": "unreadable_clip", "clip": f.name}
        images.append(b64)
        peaks = loud_moments(f)
        loud_lines.append(f"第 {i} 段（{f.name}，{length:.1f} 秒）：" + ("、".join(f"{t}s" for t in peaks) or "沒有"))
    prompt = _PROMPT.format(n=len(files), loud="\n".join(loud_lines))
    try:
        text = (ask or _ask)(images, prompt)
    except Exception as exc:  # noqa: BLE001 - not seeing is not editing worse than before
        logger.info("footage watch failed: %s", type(exc).__name__)
        return {"available": False, "reason": f"vision_failed:{type(exc).__name__}"}
    if not text:
        return {"available": False, "reason": "vision_unavailable"}
    m = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        answer = json.loads(m.group(0) if m else text)
    except ValueError:
        return {"available": False, "reason": "unreadable_answer"}
    out = {"available": True, "files": [str(f) for f in files], "lengths": [round(x, 2) for x in lengths],
           **_clean(answer, lengths)}
    _CACHE.clear() if len(_CACHE) > 16 else None
    _CACHE[key] = out
    if ask is None:
        _disk_put("watch", key, out)
    return out


_LINES_PROMPT = """下面是一支短影音實際會用到的 {n} 段畫面，依序是：
{listing}
每段一張縮圖表（照上面的順序），每格左上角是那一格在原檔的秒數。
請幫每段寫字幕：每 2～3 秒一句，整段都要有，對得上那幾秒畫面實際發生的事（看不清楚就寫看得到的），
有梗、口語、6到10字、一句完整的話、不要 emoji、不能停在「得、把、被、讓」這種講到一半的字。
超過 7 個字的句子，用「／」標出它分成前後兩拍出現的地方，斷在兩個詞中間、兩邊都要是完整的詞
（例如「綠衣參賽者／全部看傻」「站在桌前／猶豫好久」，不要「綠衣參賽／者全部看傻」）。
寫法像熱門短影音：用觀眾的口吻吐槽、驚呼、設問或誇飾，點出畫面裡具體的人事物（誰、穿什麼、在做什麼），
例如「阿嬤戴墨鏡走出巨星感」「這腰扭得比DJ還快」「誰准你穿女僕裝的」；
不要空話，像「大家都很開心」「氣氛非常熱烈」「現場超熱鬧」這種每支片都能用的句子不要寫。
只回 JSON：{{"lines": [{{"index": 段號（照上面寫的，從 0 開始）, "t": 原檔秒數, "text": "字幕"}}]}}"""


def _photo(path: Path) -> str:
    """A photo as base64 JPEG, shrunk, stamped 0.0s like a contact-sheet tile."""
    from PIL import Image, ImageDraw

    try:
        with Image.open(path) as im:
            pic = im.convert("RGB")
    except OSError:
        return ""
    pic.thumbnail((480, 480))
    ImageDraw.Draw(pic).text((4, 4), "0.0s", fill=(255, 255, 0))
    buf = io.BytesIO()
    pic.save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def lines_for(spans: list, *, ask=None) -> list[dict]:
    """Lines for exactly the parts of the footage the film uses - [{path, t, text}].

    The first look samples twelve frames across each WHOLE file; on an 82 s clip that is
    one frame every 7 s, so the lines came out sparse and a 10 s stretch of the 尾牙 film
    had one. Here each used span is shown a frame every 1.5 s and given a line every
    2-3 s. Times are kept only inside their span; a line is used whole or not at all."""
    spans = [(Path(str(p)), float(a), float(b)) for p, a, b in spans if float(b) - float(a) >= 1.0][:MAX_CLIPS]
    if not spans:
        return []
    key = ("lines",) + tuple((str(p.resolve()), p.stat().st_mtime_ns, round(a, 2), round(b, 2))
                             for p, a, b in spans if p.exists())
    if key in _CACHE:
        return _CACHE[key]
    if ask is None:
        saved = _disk_get("lines", key)
        if saved is not None:
            _CACHE[key] = saved
            return saved
    images = []
    for p, a, b in spans:
        if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".bmp"):
            b64 = _photo(p)                   # a photo: itself, one line for it at 0 s
        else:
            b64, _times = _sheet(p, b - a, start=a, every=1.5)
        if not b64:
            return []
        images.append(b64)
    try:
        listing = "\n".join(f"第 {i} 段：{p.name} 的 {a:.1f}～{b:.1f} 秒" for i, (p, a, b) in enumerate(spans))
        text = (ask or _ask)(images, _LINES_PROMPT.format(n=len(spans), listing=listing))
    except Exception as exc:  # noqa: BLE001 - no lines is not a failed edit
        logger.info("lines watch failed: %s", type(exc).__name__)
        return []
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    try:
        answer = json.loads(m.group(0) if m else (text or ""))
    except ValueError:
        return []
    out = []
    items = [x for x in (answer.get("lines") or []) if isinstance(x, dict)]
    # Counted from 1 although asked from 0 (it happened: every line shifted onto the
    # next clip and most fell outside it): a numbering with no 0 and n is read so.
    numbers = {x.get("index") for x in items if isinstance(x.get("index"), int)}
    shift = 1 if numbers and 0 not in numbers and max(numbers) == len(spans) else 0
    for item in items:
        try:
            i, t = int(item.get("index")) - shift, float(item.get("t"))
        except (TypeError, ValueError, AttributeError):
            continue
        words = re.sub(r"[\U0001F000-\U0001FAFF☀-➿]", "", str(item.get("text") or "")).strip()
        words = re.sub(r"\s*／\s*", "／", words).strip("／")    # the writer's beat break, kept
        if 0 <= i < len(spans) and spans[i][1] <= t < spans[i][2] and finished(words.replace("／", ""), 12):
            out.append({"path": str(spans[i][0]), "t": round(t, 2), "text": words})
    _CACHE[key] = out
    if ask is None:
        _disk_put("lines", key, out)
    return out


def moments_for_edit(seen: dict, min_energy: float = 7.5) -> list[dict]:
    """The strong moments as (file, second, kind, energy) - where the edit's effects go."""
    out = []
    if not seen.get("available"):
        return out
    for c in seen.get("clips") or []:
        path = seen["files"][c["index"]]
        for m in c.get("moments") or []:
            if m["energy"] >= min_energy:
                out.append({"path": path, "t": m["t"], "kind": m["kind"], "energy": m["energy"]})
    return out
