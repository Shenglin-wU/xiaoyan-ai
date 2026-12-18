"""Pick the moments of a long talk that stand alone as short videos.

The idea comes from AutoClip (zhouxiaoka/autoclip, MIT): the language model reads the timed
transcript and proposes segments with a score and a reason, each cut is held to sentence
boundaries and to a minimum / maximum length, a score threshold (0.7) keeps only the strong
ones and the best of the rest fill in when too few pass. Written here for 小言's own
transcript format; no code was copied.

The model only proposes. Every number it returns is checked against the real sentences:
sentence numbers out of range, overlaps and lengths outside the asked window are fixed or
dropped, never trusted.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable, Optional

PROMPT_VERSION = "2026-10-26"
THRESHOLD = 0.7
LEAD_S = 0.15        # a breath before the first word
TAIL_S = 0.35        # and after the last

_PROMPT = """你是短影音剪輯師。下面是一支長影片的逐字稿（編號、秒數、內容）。
請挑出最多 {count} 段可以「單獨成為一支短影音」的片段：
- 每段從某一句開始、到某一句結束，長度 {min_s}～{max_s} 秒。
- 開頭第一句就要能抓住人（問題、驚人的數字、反差、故事的轉折），不要從「然後」「所以」這種接話開始。
- 這一段自己就講得通，不需要看前後文；結尾要有收尾（結論、笑點或金句），不要講到一半。
- 各段不要重疊，主題盡量不同。
- score 是 0～1 的分數：多吸引人、多完整。0.7 以上才是真的值得剪。
- hook 是這支短影音的大標題，8～14 個字，像觀眾會想點進來的一句話；想分兩行就用「／」隔開。
- posts 幫每個平台各寫一段發文文案（抖音、IG、YouTube Shorts），口語、1～3 句、可以帶 2～4 個 #標籤。
只回 JSON：{{"clips": [{{"from": 句子編號, "to": 句子編號, "score": 0.85, "hook": "…", "why": "為什麼這段好", "posts": {{"抖音": "…", "IG": "…", "YouTube Shorts": "…"}}}}]}}
逐字稿：
{lines}"""


def _key(segments, count: int, min_s: float, max_s: float) -> str:
    raw = json.dumps([PROMPT_VERSION, count, min_s, max_s]
                     + [[round(float(s), 2), round(float(e), 2), str(t)] for s, e, t in segments],
                     ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def _disk(key: str):
    from app import paths

    folder = paths.DATA_ROOT / "shorts_picks"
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
                       "generationConfig": {"responseMimeType": "application/json", "temperature": 0.3}}
                      ).encode("utf-8")
    data = generate_once(model_router.select_model("gemini", model_router.REASONING), body, key, timeout=90)
    cand = (data.get("candidates") or [{}])[0]
    return "".join(p.get("text", "") for p in ((cand.get("content") or {}).get("parts") or []))


def _span(segs, a: int, b: int) -> tuple[float, float]:
    """A breath around the sentences, never reaching into the sentence before or after:
    0.15 s before 「看房時間太單一」 took the last word of 「第三個坑」, and a short opened
    on 「坑看房時間」 (2026-10-26)."""
    start = segs[a][0] - LEAD_S
    if a > 0:
        start = max(start, segs[a - 1][1] + 0.02)
    end = segs[b][1] + TAIL_S
    if b + 1 < len(segs):
        end = min(end, segs[b + 1][0] - 0.02)
    return max(0.0, min(start, segs[a][0])), max(end, segs[b][1])


def _fit(segs, a: int, b: int, min_s: float, max_s: float) -> Optional[tuple[int, int]]:
    """Sentences a..b grown or trimmed (whole sentences only) into the length window."""
    while True:
        start, end = _span(segs, a, b)
        if end - start > max_s and b > a:
            b -= 1
            continue
        if end - start < min_s and b + 1 < len(segs):
            b += 1
            continue
        break
    start, end = _span(segs, a, b)
    if end - start > max_s * 1.15 or end - start < min_s * 0.6:
        return None
    return a, b


def check(answer: Any, segs, *, count: int, min_s: float, max_s: float) -> list[dict]:
    """The model's proposals held to the real sentences (see the module note)."""
    proposals = []
    for item in (answer.get("clips") if isinstance(answer, dict) else answer) or []:
        try:
            a, b = int(item.get("from")) - 1, int(item.get("to")) - 1
            score = max(0.0, min(1.0, float(item.get("score") or 0)))
        except (TypeError, ValueError, AttributeError):
            continue
        if not (0 <= a < len(segs)) or not (0 <= b < len(segs)) or b < a:
            continue
        fitted = _fit(segs, a, b, min_s, max_s)
        if fitted is None:
            continue
        a, b = fitted
        start, end = _span(segs, a, b)
        posts = item.get("posts") if isinstance(item.get("posts"), dict) else {}
        proposals.append({"from": a + 1, "to": b + 1, "start": round(start, 2), "end": round(end, 2),
                          "score": round(score, 2), "hook": str(item.get("hook") or "").strip()[:30],
                          "why": str(item.get("why") or "").strip()[:120],
                          "posts": {str(k): str(v).strip() for k, v in posts.items() if str(v).strip()},
                          "first_line": segs[a][2]})
    # Strongest first; an overlap loses to the stronger proposal. Overlap is judged on the
    # SENTENCES: the breath kept around each cut made neighbours (4-11, 12-23, 24-34)
    # overlap by half a second, and two of three good shorts were dropped (2026-10-26).
    proposals.sort(key=lambda p: -p["score"])
    kept: list[dict] = []
    for p in proposals:
        if any(p["from"] <= k["to"] and k["from"] <= p["to"] for k in kept):
            continue
        kept.append(p)
    strong = [p for p in kept if p["score"] >= THRESHOLD]
    # Too few strong ones: the best of the rest fill in, said as such.
    for p in kept:
        if len(strong) >= count:
            break
        if p not in strong and p["score"] >= 0.4:
            p["backfill"] = True
            strong.append(p)
    return strong[:count]


def pick(segments, *, count: int = 3, min_s: float = 15.0, max_s: float = 60.0,
         ask: Optional[Callable[[str], Optional[str]]] = None) -> dict:
    """{"ok", "clips": [...], "reason"} - never a guessed segment."""
    segs = [(float(s), float(e), str(t).strip()) for s, e, t in segments or [] if str(t).strip()]
    if not segs:
        return {"ok": False, "clips": [], "reason": "no_speech"}
    total = segs[-1][1] - segs[0][0]
    if total < min_s * 1.5:
        return {"ok": False, "clips": [], "reason": "too_short"}
    key = _key(segs, count, min_s, max_s)
    answer = None
    if ask is None:
        try:
            answer = json.loads(_disk(key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            answer = None
    if answer is None:
        lines = "\n".join(f"{i}. [{s:.1f}-{e:.1f}s] {t}" for i, (s, e, t) in enumerate(segs, start=1))
        try:
            text = (ask or _ask_model)(_PROMPT.format(count=count, min_s=int(min_s), max_s=int(max_s),
                                                      lines=lines))
        except Exception:  # noqa: BLE001 - say it could not be read, never invent a cut
            text = None
        if not text:
            return {"ok": False, "clips": [], "reason": "no_model"}
        m = re.search(r"\{.*\}", text, re.DOTALL)
        try:
            answer = json.loads(m.group(0) if m else text)
        except ValueError:
            return {"ok": False, "clips": [], "reason": "unreadable_answer"}
        if ask is None:
            try:
                _disk(key).write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
    clips = check(answer, segs, count=count, min_s=min_s, max_s=max_s)
    return {"ok": bool(clips), "clips": clips, "reason": "" if clips else "nothing_stands_alone"}
