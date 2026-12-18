"""Voice transcript quality gate.

This is a text-level guard that runs after STT/client transcript and before the
agent. It prevents common non-speech hallucinations and low-quality fragments
from becoming real tasks.
"""

from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher

from app.voice import voice_lexicon

_UI_NOISE_WORDS = (
    "截圖", "停止", "取消", "送出", "複製", "貼上", "搜尋", "發文",
    "開啟", "關閉", "下載", "貼圖",
)
_FILLER_CHARS = set("嗯啊呃呣唔喔哦齁哼")
_COMMAND_CUES = (
    "幫我", "請", "查", "搜尋", "整理", "打開", "開啟", "轉成", "下載",
    "發文", "發布", "回覆", "留言", "提醒", "排程", "早安", "晚安",
    "播放", "暫停", "音樂", "影片", "YouTube", "LINE", "Chrome", "Google",
    "Gmail", "PDF", "匯出", "建立", "截圖", "複製", "貼上",
)
# The shape that matters is a dangerous verb with its object cut off. 幫我把 is how
# most of these sentences actually start in Chinese (幫我把…刪掉 / 寠出去) and it was
# not listed, so a transcript that stopped at 幫我把那個 passed as a complete order.
# Only truncations match: the rule allows at most two characters after the prefix,
# so 幫我把報表整理好 stays an ordinary instruction.
_HIGH_RISK_PREFIXES = ("幫我發", "幫我刪", "幫我送", "幫我買", "幫我付", "發布", "刪除",
                        "幫我把", "幫我轉", "幫我寄", "幫我清", "幫我改")
_CONFIRM_CUES = ("繼續", "確認", "確定", "可以", "好的", "好", "就用這個", "用這個", "對", "是")
_SOCIAL_CUES = ("早安", "午安", "晚安", "你好", "哈囉", "嗨", "在嗎", "謝謝")
_QUESTION_CUES = (
    "有聽到", "聽得到", "可以嗎", "好嗎", "是嗎", "什麼", "為什麼",
    "怎麼", "如何", "哪裡", "哪個", "多少", "幾點", "幾號", "目前",
)
_LOW_RISK_ACTION_CUES = (
    "查", "搜尋", "整理", "打開", "開啟", "播放", "暫停", "提醒",
    "匯出", "建立", "截圖", "複製",
)
_ACTION_TARGET_CUES = (
    "YouTube", "LINE", "Chrome", "Google", "Gmail", "PDF", "音樂", "影片",
    "網站", "網頁", "檔案", "資料夾", "天氣", "時間", "新聞",
)
_ALLOWED_LATIN_TERMS = {
    "ai", "api", "chatgpt", "chrome", "claude", "doc", "docx", "excel",
    "facebook", "fb", "gmail", "google", "jpg", "jpeg", "line", "mp3",
    "mp4", "pdf", "png", "powerpoint", "ppt", "pptx", "word", "xlsx",
    "youtube", "yt",
    "daiji", "dai", "ji", "taiji", "tai",
}
_COMMON_ENGLISH_SINGLE_TURNS = {
    "hello", "hi", "thanks", "thankyou", "yes", "no", "okay", "ok",
    "stop", "continue", "cancel", "search", "open", "close", "play", "pause",
}
_UNSUPPORTED_SCRIPT_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uac00-\ud7af\u1100-\u11ff]")
def _compact(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").strip())


# One Chinese character that is by itself an instruction about the thing named after it.
_ONE_CHARACTER_ORDERS = frozenset("開關播放找查搜用看聽裝刪")
_NAME_MAX_WORDS = 4


def _names_something_in_english(lowered: str, han_chars: int, unknown_words: list) -> bool:
    """A Chinese sentence that names a program, a singer or a product in English.

    「幫我打開 Illustrator」, 「打開 Photoshop」, 「播放 Taylor Swift 的歌」 and 「打開 Visual
    Studio Code」 were all dropped as 「English where Mandarin was spoken」 and answered
    「沒有辨識清楚，請再說一次」: a long name beside a few Chinese characters counted as
    English taking over (five of the owner's own voiceprint-vouched sentences in the
    installed log, read 2026-11-11). The rule is for a recogniser that TRANSLATED
    Mandarin - which gives a sentence of English, not a name inside Chinese."""
    if len(unknown_words) > _NAME_MAX_WORDS:
        return False
    if han_chars >= 2:
        return True
    han = re.findall(r"[一-龥]", lowered)
    return han_chars == 1 and han[0] in _ONE_CHARACTER_ORDERS


def mandarin_compatibility(transcript: str, *, wake_name: str = "",
                           language_hint: str = "") -> dict:
    """Allow Taiwan Mandarin and English while rejecting Japanese/Korean output.

    A one-word unknown English guess such as ``time`` remains suspicious because
    Live STT commonly emits it for a Mandarin wake phrase. English tagged by the
    cloud recognizer, common short turns, product names, and mixed input are valid.
    """
    text = (transcript or "").strip()
    if not text:
        return {"ok": False, "reason": "empty_transcript", "score": 0.0}

    hint = str(language_hint or "").strip().lower().replace("_", "-")
    unsupported_script = _UNSUPPORTED_SCRIPT_RE.search(text)
    # Cloud language detection can mislabel a valid Mandarin utterance as ja/ko.
    # The characters in the transcript are stronger evidence than that metadata.
    # Reject actual Japanese/Korean script, but do not discard Han text solely
    # because a provider returned the wrong language hint.
    if unsupported_script:
        return {"ok": False, "reason": "unsupported_stt_language", "score": 0.0,
                "language": hint or "unsupported"}

    lowered = text.lower()
    wake = (wake_name or "").strip().lower()
    if wake:
        compact_wake = re.sub(r"\s+", "", wake)
        flexible_wake = r"\s*".join(re.escape(char) for char in compact_wake)
        lowered = re.sub(flexible_wake, " ", lowered, count=1, flags=re.IGNORECASE)
        # STT commonly renders an English wake name as Fryday / Fly Day. Remove
        # only a leading one- or two-word near match; arbitrary English prose is
        # still evaluated below.
        leading = re.match(r"^\s*([a-z]+)(?:\s+([a-z]+))?", lowered)
        if leading:
            variants = [leading.group(1), "".join(g for g in leading.groups() if g)]
            best = max(
                (SequenceMatcher(None, compact_wake, value).ratio(), value)
                for value in variants if value
            )
            if best[0] >= 0.72:
                lowered = lowered[leading.end():]

    latin_words = re.findall(r"[a-z]+(?:'[a-z]+)?", lowered)
    unknown_words = [word for word in latin_words if word not in _ALLOWED_LATIN_TERMS]
    unknown_latin_chars = sum(len(word) for word in unknown_words)
    han_chars = len(re.findall(r"[一-龥]", lowered))

    if han_chars == 0 and latin_words:
        compact_latin = "".join(latin_words)
        known_only = not unknown_words
        common_short_turn = compact_latin in _COMMON_ENGLISH_SINGLE_TURNS
        # A cloud recognizer can mislabel a short Mandarin utterance as English
        # and return a plausible-looking token ("time", "Zide", etc.).  An
        # ``en`` hint alone is therefore not enough to trust one unknown word.
        # Real English remains supported when it is a known product/command or
        # contains enough words to establish an English utterance.
        tagged_english_phrase = hint.startswith("en") and len(latin_words) >= 2
        if known_only or common_short_turn or tagged_english_phrase:
            return {
                "ok": True,
                "reason": "ok",
                "score": 0.92,
                "language": "en",
                "han_chars": 0,
                "unknown_latin_words": unknown_words,
            }
    if unknown_latin_chars >= 4 and han_chars == 0:
        return {
            "ok": False,
            "reason": ("likely_english_translation" if len(latin_words) >= 2
                       else "ambiguous_single_english_guess"),
            "score": 0.0,
            "han_chars": han_chars,
            "unknown_latin_words": unknown_words,
        }
    if (unknown_latin_chars >= 8 and unknown_latin_chars > max(6, han_chars * 2)
            and not _names_something_in_english(lowered, han_chars, unknown_words)):
        return {
            "ok": False,
            "reason": "latin_dominates_mandarin",
            "score": 0.15,
            "han_chars": han_chars,
            "unknown_latin_words": unknown_words,
        }
    return {
        "ok": True,
        "reason": "ok",
        "score": 1.0 if han_chars else 0.72,
        "language": "zh-TW" if han_chars else (hint or "unknown"),
        "han_chars": han_chars,
        "unknown_latin_words": unknown_words,
    }


def normalize_domain_terms(transcript: str) -> str:
    """Fix common Taiwan STT homophones before routing.

    This is intentionally conservative and domain-level, not user-specific. It
    corrects high-frequency real-estate terms that are almost always intended in
    Xiaoyan tasks, e.g. "實佳的路" / "時價登陸" → "實價登錄".
    """
    text = transcript or ""
    # Live cloud STT sometimes streams Mandarin with a space between every Han
    # character: 「打 開 YouTube」「取 消」. Those spaces break deterministic
    # routing and interrupt matching even though the displayed words are right.
    # Preserve real spaces between Latin words while joining only Han-to-Han
    # boundaries and normalizing punctuation spacing.
    text = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", text)
    text = re.sub(r"\s+([，。！？、；：,.!?;:])", r"\1", text)
    text = re.sub(r"([，。！？、；：])\s+", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    return voice_lexicon.normalize(text)


_REPEATED_COMMAND_SPLIT_RE = re.compile(r"[\n\r，,。；;！!?？]+")
_CONTINUATION_BEFORE_ACTION_RE = re.compile(
    r"(?:然後再?|接著|接下來|再來)(?=(?:幫我|請|麻煩)?(?:打開|開啟|開一下|播放|搜尋|查|截圖|整理|下載))"
)
_LEADING_CONTINUATION_RE = re.compile(r"^(?:然後再?|接著|接下來|再來)\s*")
_POLITE_COMMAND_PREFIX_RE = re.compile(r"^(?:幫我|請你?|麻煩你?|可以幫我)\s*")
_INLINE_ACTION_RE = re.compile(
    r"(?:幫我|請你?|麻煩你?|可以幫我)?\s*"
    r"(?P<action>打開|開啟|開一下|播放|搜尋|查|截圖|整理|下載)"
)


def _split_inline_commands(clause: str) -> list[str]:
    """Split merged STT commands only when a second action verb is present."""
    raw_matches = list(_INLINE_ACTION_RE.finditer(clause))
    matches = []
    for match in raw_matches:
        action = str(match.group("action") or "")
        tail = clause[match.end():].lstrip()
        # 「下載」 is also the Windows Downloads folder name.  In
        # 「打開下載資料夾」 it is the object of 打開, not a second action.
        if (
            matches
            and action == "下載"
            and str(matches[0].group("action") or "") in {"打開", "開啟", "開一下"}
            and (not tail or re.match(r"^(?:資料夾|裡面|裡|中的|中|的)", tail))
        ):
            continue
        matches.append(match)
    if len(matches) < 2:
        return [clause]
    starts = [0] + [match.start() for match in matches[1:]]
    ends = starts[1:] + [len(clause)]
    return [clause[start:end].strip() for start, end in zip(starts, ends) if clause[start:end].strip()]


def collapse_repeated_command_clauses(transcript: str) -> str:
    """Fold overlapping STT clauses while preserving distinct commands."""
    text = re.sub(r"\s+", " ", (transcript or "").strip())
    if not text:
        return ""
    text = _CONTINUATION_BEFORE_ACTION_RE.sub("，", text)
    clauses = [
        command
        for part in _REPEATED_COMMAND_SPLIT_RE.split(text)
        if part.strip()
        for command in _split_inline_commands(part.strip())
    ]
    unique: list[str] = []
    seen: set[str] = set()
    for clause in clauses:
        cleaned = _LEADING_CONTINUATION_RE.sub("", clause).strip()
        key = _POLITE_COMMAND_PREFIX_RE.sub("", cleaned).strip()
        key = re.sub(r"[\s，,。.!！?？~～、]+", "", key).casefold()
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(cleaned)
    return "，".join(unique)


def _tokenish(text: str) -> list[str]:
    return re.findall(r"[A-Za-z]+|[一-龥]{1,4}", text or "")


_ONE_WORD_ANSWERS = frozenset("好對是不要行")


def looks_like_noise(transcript: str, *, wake_name: str = "", trusted_voice: bool = False) -> bool:
    """Detect eating/background-noise style STT hallucinations.

    `trusted_voice`: the voiceprint says this IS the owner speaking. Then only what
    cannot be a sentence at all is noise (nothing, one character, fillers); the guesses
    below - a word said three times, the name called three times, many short pieces -
    are about a recogniser making words out of a room, and they dropped what the owner
    really said (「小言小言小言，你有聽到嗎」; six vouched sentences in the installed log)."""
    t = _compact(transcript)
    if not t:
        return True
    if len(t) <= 1:
        # One character is noise - except the one-word things people do say. 「停」 is THE
        # stop word and was answered 「沒有辨識清楚，請再說一次」 from anyone (found
        # 2026-11-11 while testing the stop words); a 「好」 / 「對」 / 「不」 answering 小言's
        # question was thrown away the same way. Those short answers are also what a
        # recogniser makes out of a quiet room, so they count only from a voice the
        # voiceprint vouches for; 「停」 counts from anyone.
        return not (t == "停" or (trusted_voice and t in _ONE_WORD_ANSWERS))
    if all(ch in _FILLER_CHARS for ch in t):
        return True
    if trusted_voice:
        return False

    tokens = _tokenish(t)
    if tokens:
        counts = Counter(tok.lower() for tok in tokens)
        most = counts.most_common(1)[0][1]
        if most >= 3 and most / max(len(tokens), 1) >= 0.45:
            return True

    wake = _compact(wake_name).lower()
    if wake and t.lower().count(wake) >= 3 and not any(cue in t for cue in _COMMAND_CUES):
        return True

    ui_hits = sum(1 for w in _UI_NOISE_WORDS if w in t)
    if ui_hits >= 5 and not any(cue in t for cue in ("幫我", "請你", "我要")):
        return True

    # Many short unrelated CJK chunks with no command cue is usually STT garbage
    # (「嗯 啊 那個 好 的 對…」). The chunks are what the recogniser itself separated:
    # cutting the compacted text into threes made EVERY sentence of 22+ characters
    # 「eight chunks」, and 「我明天晚上七點要去客戶家你七點的時候跟我講一聲」, said fast
    # in one breath, was dropped as background noise (owner's log, 2026-11-05).
    if len(t) >= 18 and not any(cue in t for cue in _COMMAND_CUES):
        pieces = [p for p in re.split(r"[\s，,。.！!？?、…;；:：]+", transcript or "") if p]
        short = [p for p in pieces if re.fullmatch(r"[一-龥]{1,3}", p)]
        singles = [p for p in short if len(p) == 1]
        # Words a person said are mostly two characters (明天 晚上 七點); noise heard as
        # speech falls apart into single characters.
        if len(short) >= 8 and len(short) >= 0.7 * len(pieces) and len(singles) * 2 >= len(short):
            return True
    return False


def high_risk_incomplete(transcript: str) -> bool:
    t = _compact(transcript)
    if not t:
        return False
    if any(t == p or (t.startswith(p) and len(t) <= len(p) + 2) for p in _HIGH_RISK_PREFIXES):
        return True
    return False


def has_clear_intent(transcript: str) -> bool:
    """Return true when the text contains an obvious user command/social turn."""
    t = _compact(transcript)
    if not t:
        return False
    return any(
        cue in t
        for cue in (_COMMAND_CUES + _CONFIRM_CUES + _SOCIAL_CUES + _QUESTION_CUES)
    )


def has_coherent_mandarin_utterance(transcript: str, *, wake_name: str = "") -> bool:
    """Recognize a complete Mandarin turn without requiring an action keyword.

    Acoustic models on laptop microphones often assign pessimistic scores to a
    perfectly readable question. This semantic signal is used only to relax an
    already-active conversation; it never overrides noise/script/high-risk gates.
    """
    text = (transcript or "").strip()
    if not text or _UNSUPPORTED_SCRIPT_RE.search(text):
        return False
    if looks_like_noise(text, wake_name=wake_name) or high_risk_incomplete(text):
        return False
    compact = _compact(text)
    wake = _compact(wake_name)
    if wake and compact.lower().startswith(wake.lower()):
        compact = compact[len(wake):].lstrip("，,。.!！?？")
    if any(cue in compact for cue in _HIGH_RISK_PREFIXES):
        return False
    han_chars = len(re.findall(r"[\u3400-\u9fff]", compact))
    if han_chars < 4:
        return False
    unique_han = len(set(re.findall(r"[\u3400-\u9fff]", compact)))
    if unique_han < 3:
        return False
    return has_clear_intent(compact) or han_chars >= 6


def has_complete_low_risk_command(transcript: str) -> bool:
    """Identify a structurally complete command that is safe to accept.

    This is intentionally narrower than ``has_clear_intent``. It is used only
    to keep a calibrated laptop microphone's pessimistic no-speech score from
    vetoing an already-awake, explicit low-risk command.
    """
    t = _compact(transcript)
    if len(t) < 5 or high_risk_incomplete(t):
        return False
    if any(cue in t for cue in _HIGH_RISK_PREFIXES):
        return False
    has_action = any(cue in t for cue in _LOW_RISK_ACTION_CUES)
    has_target = any(cue.lower() in t.lower() for cue in _ACTION_TARGET_CUES)
    return has_action and has_target


def lexicon_match_count(transcript: str, *, limit: int = 4) -> int:
    """Count plausible domain terms without exposing or mutating user vocabulary."""
    text = _compact(transcript).lower()
    if not text:
        return 0
    matches = 0
    # Longest first prevents a phrase and every short fragment from dominating.
    words = sorted(voice_lexicon.Lexicon().words(), key=len, reverse=True)
    consumed: list[tuple[int, int]] = []
    for word in words:
        needle = _compact(word).lower()
        if len(needle) < 2:
            continue
        start = text.find(needle)
        if start < 0:
            continue
        span = (start, start + len(needle))
        if any(span[0] >= old[0] and span[1] <= old[1] for old in consumed):
            continue
        consumed.append(span)
        matches += 1
        if matches >= max(1, int(limit)):
            break
    return matches


def assess_stt_quality(transcript: str, *, avg_logprob: float | None = None,
                       no_speech_prob: float | None = None,
                       strong_signal: bool = False,
                       wake_name: str = "",
                       language_hint: str = "",
                       trusted_voice: bool = False) -> dict:
    """Gate local Whisper output with acoustic confidence signals.

    `strong_signal` means the user either said the configured wake name or is
    already inside the follow-up window. We relax short, clear turns there, but
    still reject obvious silence/background hallucinations.
    """
    text_gate = assess(transcript, confidence=1.0, wake_name=wake_name, trusted_voice=trusted_voice)
    if not text_gate.get("ok"):
        return text_gate
    language_gate = mandarin_compatibility(
        transcript,
        wake_name=wake_name,
        language_hint=language_hint,
    )
    if not language_gate.get("ok"):
        return language_gate

    t = (transcript or "").strip()
    avg = -9.0 if avg_logprob is None else float(avg_logprob)
    nosp = 1.0 if no_speech_prob is None else float(no_speech_prob)
    coherent = has_coherent_mandarin_utterance(t, wake_name=wake_name)
    clear = has_clear_intent(t) or coherent
    compact_len = len(_compact(t))
    contains_high_risk = any(cue in _compact(t) for cue in _HIGH_RISK_PREFIXES)

    complete_low_risk = has_complete_low_risk_command(t)
    trusted_structure = complete_low_risk or coherent
    # Inside an explicitly active conversation, a readable command, question,
    # or social turn is stronger evidence than Whisper's often-pessimistic
    # no_speech score on laptop microphones. Text/language/noise/high-risk
    # guards already ran above, so do not let the same acoustic metadata veto
    # the transcript a second time.
    if strong_signal and clear and not contains_high_risk and avg > -2.2:
        return {"ok": True, "reason": "ok"}
    if nosp >= 0.92 and not (
            strong_signal and trusted_structure and avg > -2.2):
        return {"ok": False, "reason": "likely_silence"}

    if not strong_signal:
        if nosp >= 0.72:
            return {"ok": False, "reason": "likely_background_noise"}
        if avg <= -1.35 and nosp >= 0.45:
            return {"ok": False, "reason": "low_audio_confidence"}
        if avg <= -1.65 and not clear:
            return {"ok": False, "reason": "low_audio_confidence"}
    else:
        # Clear wake-name turns like "Friday 早安" can have mediocre logprob on
        # small local models. Reject only when both acoustic signals are bad and
        # the transcript has no clear intent.
        if avg <= -1.85 and nosp >= 0.55 and not clear:
            return {"ok": False, "reason": "low_audio_confidence"}
        if compact_len >= 10 and avg <= -1.55 and nosp >= 0.65 and not clear:
            return {"ok": False, "reason": "low_audio_confidence"}

    return {"ok": True, "reason": "ok"}


def assess(transcript: str, *, confidence: float = 1.0, wake_name: str = "",
           trusted_voice: bool = False) -> dict:
    t = (transcript or "").strip()
    if not t:
        return {"ok": False, "reason": "empty_transcript"}
    structured_low_risk = (
        has_complete_low_risk_command(t)
        or has_coherent_mandarin_utterance(t, wake_name=wake_name)
    )
    if confidence < 0.55 and not (confidence >= 0.35 and structured_low_risk):
        return {"ok": False, "reason": "low_confidence"}
    if looks_like_noise(t, wake_name=wake_name, trusted_voice=trusted_voice):
        return {"ok": False, "reason": "likely_background_noise"}
    if high_risk_incomplete(t):
        return {"ok": False, "reason": "high_risk_incomplete"}
    return {"ok": True, "reason": "ok"}
