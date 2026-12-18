"""Subtitles in the words of the script the speaker read from, timed to the voice.

From the auto-edit-workspace review (2026-11-10, the owner chose it): a talking-head video
is usually read from a script (講稿), and speech recognition mishears names, numbers and
terms - the owner had asked 「字幕有些聽錯了」 and fixed them a word at a time. Given the
script, the subtitles use its exact words: the script and what was heard are matched
character by character (English words as one token), and each script character takes the
time of the character heard there.

- matched: the heard time;
- misheard (a stretch of the script against a different stretch heard): the script's words
  over the time of what was heard - this is the correction;
- a few script characters not heard (the recogniser dropped them): timed between their
  neighbours;
- a whole passage the speaker skipped: left off - a subtitle for something never said is
  wrong;
- said but not in the script (an aside, a retake): kept as heard, so nothing spoken goes
  without a subtitle. These spans are also reported (`unscripted`) - often the retakes.

Punctuation in the script rides on the character before it, as cloud_speech does, so the
subtitle breaker ends lines where the script's sentences end.
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Any

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:['.][A-Za-z0-9]+)*|[㐀-鿿豈-﫿]")
_MARKS = "，。！？；：、,.!?;:…"
_SENTENCE_END = "。！？!?；;\n"
MAX_GAP_TOKENS = 3                      # a skip this short is the recogniser's, not the speaker's


_READABLE = (".txt", ".md", ".docx", ".pdf")
# One line that ends in a document's extension names a file, it is not the script's words.
_NAMES_A_FILE_RE = re.compile(r"^[^\n]{1,400}\.(txt|md|docx|doc|pdf|rtf|odt|pages|gdoc)$", re.I)


def _named_file(script: str) -> Path | None:
    raw = (script or "").strip().strip('"').strip("「」").strip()
    return Path(raw) if _NAMES_A_FILE_RE.match(raw) else None


def problem(script: str) -> str:
    """Why a script that names a file cannot be used: "not_found" (no such file),
    "unsupported" (a kind 小言 does not read here), "empty" (nothing in it) - or "".
    A path that was not there used to be taken as the script's own words, matched nothing,
    and the reply said the script 「跟影片對不起來」."""
    named = _named_file(script)
    if named is None:
        return "" if (script or "").strip() else "empty"
    if not named.is_file():
        return "not_found"
    if named.suffix.lower() not in _READABLE:
        return "unsupported"
    return "" if read_script(script).strip() else "empty"


def read_script(script: str) -> str:
    """The script itself: pasted text, or the text of a .txt / .md / .docx / .pdf file named
    ("" when the file named is not there or cannot be read - see `problem`)."""
    raw = (script or "").strip()
    if not raw:
        return ""
    named = _named_file(raw)
    if named is None:
        return raw
    kind = named.suffix.lower()
    if kind not in _READABLE or not named.is_file():
        return ""
    try:
        if kind == ".docx":
            from docx import Document

            return "\n".join(p.text for p in Document(str(named)).paragraphs if p.text.strip())
        if kind == ".pdf":
            from pypdf import PdfReader

            return "\n".join((page.extract_text() or "") for page in PdfReader(str(named)).pages)
    except Exception:  # noqa: BLE001 - a damaged file: said as unreadable, never guessed
        return ""
    for enc in ("utf-8-sig", "cp950", "utf-16"):
        try:
            return named.read_text(encoding=enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError:
            return ""
    return ""


def _norm(token: str) -> str:
    try:
        from app.agent import language

        token = language.to_zh_hant(token)
    except Exception:  # noqa: BLE001 - compare as written
        pass
    return token.lower()


def _script_tokens(text: str) -> list[dict]:
    """Script tokens in order, each with the punctuation that follows it."""
    out: list[dict] = []
    pos = 0
    for m in _TOKEN_RE.finditer(text):
        if out:
            between = text[pos:m.start()]
            marks = "".join(ch for ch in between if ch in _MARKS or ch == "\n")
            out[-1]["after"] += marks
        out.append({"text": m.group(0), "key": _norm(m.group(0)), "after": ""})
        pos = m.end()
    if out:
        out[-1]["after"] += "".join(ch for ch in text[pos:] if ch in _MARKS)
    return out


def _heard_tokens(words) -> list[dict]:
    """Heard words as tokens, each word's time shared out over its characters."""
    out: list[dict] = []
    for w in words or []:
        try:
            start, end, text = float(w[0]), float(w[1]), str(w[2])
        except (TypeError, ValueError, IndexError):
            continue
        parts = _TOKEN_RE.findall(text)
        if not parts:
            continue
        step = max(0.0, end - start) / len(parts)
        for i, part in enumerate(parts):
            out.append({"text": part, "key": _norm(part), "start": start + i * step, "end": start + (i + 1) * step})
    return out


SOLID_RUN = 3                           # tokens in a row: fewer agree by chance (的, 我, 是)
SCRIPT_SHARE = 0.3                      # of the script heard: this is the talk
HEARD_SHARE = 0.5                       # of what was heard found in the script: part of it


def _walk(said: list[dict], heard: list[dict]) -> tuple[list[dict], list[tuple[int, int]], int]:
    """Script tokens timed by the heard ones: (timed tokens, heard index ranges that are not
    in this script, script tokens matched in runs of SOLID_RUN or more)."""
    sm = difflib.SequenceMatcher(None, [t["key"] for t in said], [t["key"] for t in heard], autojunk=False)
    timed: list[dict] = []
    unscripted: list[tuple[int, int]] = []
    matched = 0
    pending_gap: list[dict] = []

    def place_gap(after_time: float | None, before_time: float | None) -> None:
        if not pending_gap:
            return
        if len(pending_gap) <= MAX_GAP_TOKENS and after_time is not None:
            stop = before_time if before_time is not None else after_time + 0.25 * len(pending_gap)
            step = max(0.0, stop - after_time) / (len(pending_gap) + 1)
            for i, tok in enumerate(pending_gap):
                at = after_time + (i + 1) * step
                timed.append({**tok, "start": at, "end": at + step})
        pending_gap.clear()

    def as_heard(j1: int, j2: int) -> None:
        unscripted.append((j1, j2))
        timed.extend({**t, "after": "", "_heard": j1 + k} for k, t in enumerate(heard[j1:j2]))

    last_end: float | None = None
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            place_gap(last_end, heard[j1]["start"])
            for k in range(i2 - i1):
                timed.append({**said[i1 + k], "start": heard[j1 + k]["start"], "end": heard[j1 + k]["end"]})
            if i2 - i1 >= SOLID_RUN:
                matched += i2 - i1
            last_end = heard[j2 - 1]["end"]
        elif op == "replace":
            place_gap(last_end, heard[j1]["start"])
            n_said, n_heard = i2 - i1, j2 - j1
            start, end = heard[j1]["start"], heard[j2 - 1]["end"]
            if n_said > 3 * n_heard + 4:
                # Far more script than speech here: the script was not what was said.
                as_heard(j1, j2)
            elif n_heard > 2 * n_said + 2:
                # Far more speech than script: something was said that is not in it (「照片
                # ！第一步」 heard as 「照片好那我們開始一步」 - the aside was swallowed by 第).
                # It stays as heard; the few script characters wait for the next match.
                as_heard(j1, j2)
                last_end = end
                pending_gap.extend(said[i1:i2])
                continue
            else:
                step = max(0.0, end - start) / n_said
                for k in range(n_said):
                    timed.append({**said[i1 + k], "start": start + k * step, "end": start + (k + 1) * step})
            last_end = end
        elif op == "delete":
            pending_gap.extend(said[i1:i2])
        elif op == "insert":
            place_gap(last_end, heard[j1]["start"])
            as_heard(j1, j2)
            last_end = heard[j2 - 1]["end"]
    place_gap(last_end, None)
    return timed, unscripted, matched


def _said_again(said: list[dict], run: list[dict]) -> tuple[list[dict], list[tuple[int, int]]] | None:
    """A heard stretch the main match left over, read against the whole script once more.

    The same sentence can be heard twice on a film's clock - a cold open plays a line that
    plays again later, a speaker repeats a take - while the script has it once, so the first
    pass matches only one of them and the other came out as heard (「開架13 80萬」 over a
    script that says 開價一千三百八十萬). When at least half of the stretch is found in the
    script, it takes the script's words too."""
    sm = difflib.SequenceMatcher(None, [t["key"] for t in said], [t["key"] for t in run], autojunk=False)
    blocks = [b for b in sm.get_matching_blocks() if b.size]
    if not blocks or sum(b.size for b in blocks) < 0.5 * len(run):
        return None
    lo, hi = blocks[0].a, blocks[-1].a + blocks[-1].size
    if hi - lo > 2 * len(run) + 4:
        return None
    timed, unscripted, _n = _walk(said[lo:hi], run)
    return timed, unscripted


def as_written(heard_text: str, script: str) -> str:
    """A heard phrase in the script's own words, or the phrase itself when the script does
    not hold it. The line picked for the cold open is quoted in the reply and may title the
    cover: 「中正路這間三房,開架1380萬」 was said back while the subtitles read 開價一千三百八十萬."""
    said = _script_tokens(read_script(script))
    run = [{"text": p, "key": _norm(p), "start": float(i), "end": float(i + 1)}
           for i, p in enumerate(_TOKEN_RE.findall(heard_text or ""))]
    if not said or len(run) < 4:
        return heard_text
    again = _said_again(said, run)
    if again is None or again[1]:                  # not in the script, or only part of it is
        return heard_text
    tokens = sorted(again[0], key=lambda t: t["start"])
    return _segment(tokens)[2].rstrip(_MARKS + " ") if tokens else heard_text


def align(words, script: str) -> dict[str, Any]:
    """{"words": [(start, end, text)], "segments": [(start, end, text)], "matched": share of
    the script's tokens that were heard, "unscripted": [(start, end, text)], "repeated":
    [(start, end, text as heard)] - lines heard a second time, shown in the script's words}
    - or {} when the script and the speech have too little in common to be the same talk."""
    said = _script_tokens(read_script(script))
    heard = _heard_tokens(words)
    if not said or not heard:
        return {}
    timed, left_over, matched = _walk(said, heard)
    share = matched / max(1, len(said))
    # The film may use only part of a long script (a 30-second highlight of a five-minute
    # talk: 12 % of the script, every word of it heard) - that is still this talk. Single
    # characters that agree by chance are not counted: an unrelated talk matched a quarter
    # of a short script that way.
    if share < SCRIPT_SHARE and matched / max(1, len(heard)) < HEARD_SHARE:
        return {}
    unscripted: list[tuple[float, float, str]] = []
    repeated: list[tuple[float, float, str]] = []
    for j1, j2 in left_over:
        again = _said_again(said, heard[j1:j2]) if j2 - j1 >= 4 else None
        if again is None:
            unscripted.append((heard[j1]["start"], heard[j2 - 1]["end"],
                               "".join(t["text"] for t in heard[j1:j2])))
            continue
        repeated.append((heard[j1]["start"], heard[j2 - 1]["end"], "".join(t["text"] for t in heard[j1:j2])))
        timed = [t for t in timed if not (j1 <= t.get("_heard", -1) < j2)]
        sub_timed, sub_left = again
        timed.extend(t for t in sub_timed if "_heard" not in t)
        for a, b in sub_left:                      # what is still not in the script stays as heard
            part = heard[j1 + a:j1 + b]
            timed.extend({**t, "after": ""} for t in part)
            unscripted.append((part[0]["start"], part[-1]["end"], "".join(t["text"] for t in part)))
    timed.sort(key=lambda t: t["start"])
    out_words = [(round(t["start"], 3), round(t["end"], 3), t["text"] + t.get("after", "").replace("\n", ""))
                 for t in timed]
    segments: list[tuple[float, float, str]] = []
    line: list[dict] = []
    for t in timed:
        line.append(t)
        if any(ch in _SENTENCE_END for ch in t.get("after", "")):
            segments.append(_segment(line))
            line = []
    if line:
        segments.append(_segment(line))
    unscripted.sort()
    return {"words": out_words, "segments": segments, "matched": round(share, 3),
            "heard": round(matched / max(1, len(heard)), 3),
            "unscripted": [u for u in unscripted if len(u[2]) >= 2], "repeated": repeated}


def _segment(tokens: list[dict]) -> tuple[float, float, str]:
    text = ""
    for t in tokens:
        piece = t["text"]
        if text and re.match(r"[A-Za-z0-9]", piece) and re.search(r"[A-Za-z0-9]$", text):
            text += " "
        text += piece + t.get("after", "").replace("\n", "")
    return (round(tokens[0]["start"], 3), round(tokens[-1]["end"], 3), text.strip())
