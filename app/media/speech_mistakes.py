"""Mistakes in what was said, found so they can be cut out of a talking video.

Owner, 2026-10-14: 「影片剪輯部分 是否可以把說話講錯的地方、或是太長不說話的地方
自動剪掉?」. Pauses and fillers were already cut (`video_transcript.keep_ranges`); a
false start and the take after it (「像剛剛那對…好，再一次，像剛剛那對情侶一樣」),
a slip of the tongue, a word to the camera operator (「重來」「等一下」) and a last
sentence that trails off were left in. Open tools cut by loudness (auto-editor) or by
hand on a transcript (AutoCut); deciding which words are a MISTAKE needs the meaning,
so the language model reads the timed sentences and names what to cut, quoting it
exactly. The quote is found again in the timed words, so a cut lands on real
boundaries; a quote that is not in the sentence is ignored, never guessed at. With no
key, only plain retakes are cut (a line said again within seconds: the earlier one).

The answer is kept on disk per transcript, so the same footage is cut the same way
every time and a revision (「保留第 2 處」) numbers the cuts as the reply did.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable, Optional

PROMPT_VERSION = "2026-10-14"
_PUNCT = re.compile(r"[\s，。！？、；：,.!?;:…「」『』\"'~～（）()\-—]+")
WHY_ZH = {"retake": "重講", "slip": "口誤", "aside": "NG 話", "unfinished": "沒講完", "repeat": "重複"}

_PROMPT = """下面是一支對著鏡頭講話的影片的逐字稿，一行一句，前面是編號和秒數。
請找出剪輯時應該剪掉的「講錯的地方」，只回 JSON：
{{"cut":[{{"n":句子編號,"text":"要剪掉的原文（一字不改地從那句抄出來，可以是整句或其中一段）","why":"retake|slip|aside|unfinished|repeat"}}]}}
判斷方式：
- retake：同一句話講了兩次（第一次講錯、卡住或講到一半又重講），剪掉「前面那一次」，留後面講好的
- slip：明顯口誤，馬上自己改口的那幾個字（例如「星期三…不是，星期四」剪掉「星期三…不是，」）
- aside：不是講給觀眾聽的話，例如「好，再一次」「重來」「等一下」「剛剛那個不算」「這樣可以嗎」
- unfinished：影片最後一句講到一半就停了、意思不完整
- repeat：同一個詞不小心連講好幾次（「然後然後然後」只留一個）
不要剪：故意的強調或設問（例如「買房子？」重複關鍵字是修辭）、正常的內容、只是講得不流暢但意思完整的句子。
沒有要剪的就回 {{"cut":[]}}。寧可少剪，不要剪到內容。
{hints}
逐字稿：
{lines}"""


def _plain(text: str) -> str:
    return _PUNCT.sub("", str(text or ""))


def _key(segments) -> str:
    raw = json.dumps([PROMPT_VERSION] + [[round(float(s), 2), round(float(e), 2), str(t)] for s, e, t in segments],
                     ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def _disk(key: str):
    from app import paths

    folder = paths.DATA_ROOT / "speech_mistakes"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{key}.json"


def _ask_model(prompt: str) -> Optional[str]:
    from app.agent import model_router
    from app.agent.providers.gemini import generate_once
    from app.security import keystore

    key = keystore.get_api_key("gemini")
    if not key:
        return None
    body = json.dumps({"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                       "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
                      ).encode("utf-8")
    data = generate_once(model_router.select_model("gemini", model_router.REASONING), body, key, timeout=60)
    cand = (data.get("candidates") or [{}])[0]
    return "".join(p.get("text", "") for p in ((cand.get("content") or {}).get("parts") or []))


def locate(text: str, segment, words) -> Optional[tuple[float, float]]:
    """(start, end) of `text` inside the sentence, from the timed words that make it
    up; the whole sentence when `text` is the whole of it; None when it is not there."""
    s0, e0, said = float(segment[0]), float(segment[1]), str(segment[2])
    want = _plain(text)
    if not want:
        return None
    if want == _plain(said):
        return round(s0, 2), round(e0, 2)
    inside = [(float(s), float(e), _plain(w)) for s, e, w in words or []
              if float(s) >= s0 - 0.05 and float(e) <= e0 + 0.05 and _plain(w)]
    joined = "".join(w for _s, _e, w in inside)
    at = joined.find(want)
    if at < 0:
        return None
    end_at = at + len(want)
    pos, first, last = 0, None, None
    for s, e, w in inside:
        a, b = pos, pos + len(w)
        if first is None and b > at:
            first = s
        if a < end_at:
            last = e
        pos = b
    if first is None or last is None or last <= first:
        return None
    return round(first, 2), round(last, 2)


def find(segments, words, *, ask: Optional[Callable[[str], Optional[str]]] = None) -> list[dict[str, Any]]:
    """[{start, end, text, why}] to cut, in time order (see the module note)."""
    from app.media import video_transcript as vt

    segs = [(float(s), float(e), str(t)) for s, e, t in segments or [] if str(t).strip()]
    if not segs:
        return []
    key = _key(segs)
    cached = None
    if ask is None:
        try:
            cached = json.loads(_disk(key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached = None
    answer = cached
    if answer is None:
        hints = vt.retakes(segs)
        hint_text = ("（自動比對發現這些句子後面很快又講了一次，可能是重講，請判斷：" +
                     "、".join(f"「{h['text']}」" for h in hints[:6]) + "）") if hints else ""
        lines = "\n".join(f"{i}. [{s:.1f}-{e:.1f}s] {t}" for i, (s, e, t) in enumerate(segs, start=1))
        try:
            text = (ask or _ask_model)(_PROMPT.format(hints=hint_text, lines=lines))
        except Exception:  # noqa: BLE001 - not reading the meaning is not a reason to stop the edit
            text = None
        if text:
            m = re.search(r"\{.*\}", text, re.DOTALL)
            try:
                answer = json.loads(m.group(0) if m else text).get("cut") or []
            except ValueError:
                answer = None
        if answer is None:
            # No model: a line said again within seconds, the earlier take goes.
            answer = [{"n": next(i for i, s in enumerate(segs, start=1) if s[0] == h["start"]),
                       "text": h["text"], "why": "retake"} for h in hints]
        elif ask is None:
            try:
                _disk(key).write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
    out = []
    for item in answer if isinstance(answer, list) else []:
        try:
            n = int(item.get("n"))
        except (TypeError, ValueError, AttributeError):
            continue
        if not 1 <= n <= len(segs):
            continue
        quote = str(item.get("text") or "").strip()
        span = locate(quote, segs[n - 1], words)
        if span is None:
            continue
        why = str(item.get("why") or "")
        out.append({"start": span[0], "end": span[1], "text": quote,
                    "why": why if why in WHY_ZH else "retake"})
    out.sort(key=lambda c: c["start"])
    spoken = sum(e - s for s, e, _t in segs) or 1.0
    if sum(c["end"] - c["start"] for c in out) > 0.6 * spoken:
        # Cutting most of what was said is not tidying a talk; something was misread.
        return []
    return out


def without(ranges: list, cuts: list) -> list:
    """The kept ranges with the cut stretches taken out (a little margin kept so the
    next word's first sound survives)."""
    out = []
    for a, b in ranges:
        pieces = [(float(a), float(b))]
        for c in cuts:
            cs, ce = float(c["start"]), float(c["end"])
            nxt = []
            for x, y in pieces:
                if ce <= x or cs >= y:
                    nxt.append((x, y))
                    continue
                if cs > x:
                    nxt.append((x, cs))
                if ce < y:
                    nxt.append((ce, y))
            pieces = nxt
        out += [(round(x, 2), round(y, 2)) for x, y in pieces if y - x >= 0.25]
    return out
