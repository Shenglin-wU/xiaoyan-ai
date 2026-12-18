"""本機原生語音 — 球自己聽你說、轉中文,完全不開瀏覽器。

麥克風(sounddevice) → 能量 VAD(numpy) → faster-whisper(離線中文) → 喚醒詞「拼音」比對
(同音字全收:小言/小燕/小炎 拼音都是 xiaoyan) → 回呼給球。
脈動:只有「真的喚醒、處理中」才讓球脈動;閒置(就算有雜音)維持靜止。
寫 runtime/orb_voice.log 方便診斷。
"""
from __future__ import annotations

import os
import re
import inspect
import threading
import time
import uuid
from concurrent import futures
from collections import deque
from difflib import SequenceMatcher

from app.orb import live_stt, voice_out
from app.voice import audio_frontend, candidate_ranker
from app.voice.stt import registry as stt_registry
from app.voice.stt.model_selection import mark_warmup, select_whisper_model

# Provider selection is centralized. Candidate acceptance still happens once
# in app.voice.acceptance. Dedicated STT is resolved per utterance so login,
# logout, token refresh, and circuit-breaker recovery take effect immediately.
cloud_stt = stt_registry.cloud_provider()
from app.voice import acceptance, device_profile, latency_metrics, transcript_filter, voice_lexicon, wake_names

SR = 16000


def whisper_threads(cores: int | None = None) -> int:
    """Threads for local Whisper: at most 4 (more is slower on a weak CPU), and one
    logical core always left for the rest of the computer, 小言's server included."""
    n = cores if cores is not None else (os.cpu_count() or 4)
    return min(4, max(1, n - 1))


BLOCK_S = 0.03
# A pause this long while 小言 talks ends what was collected of an interruption;
# shorter dips are the gaps between syllables.
BARGE_GAP_S = 0.45
# How much clear human onset stops the reply. Shorter than the voiceprint check,
# because a loud onset over 小言's own voice is already unlike its echo.
BARGE_ONSET_S = 0.18
# 2026-09-17: 0.18 s cut 「幫我整理楊梅民生路大樓的實價登錄」 into four commands at
# every breath. A spoken sentence needs room for a natural pause.
SILENCE_HANG_S = float(os.environ.get("XIAOYAN_VOICE_SILENCE_HANG_S", "0.45"))
ENROLL_HANG_S = 1.0
# 講完到切段的等待。0.18s 讓短句更快出字；筆電底噪情境由 _speech_end_ratio 動態處理。
# 開口前先緩衝這麼久的音:0.25 太短,字頭(幾個字)還沒到門檻就被當閒置丟掉→漏前幾字。
# 拉到 0.7:偵測到「有人講話」時,往前補 0.7 秒,含較安靜的開口音節,不再吃掉前幾個字。
PREROLL_S = float(os.environ.get("XIAOYAN_VOICE_PREROLL_S", "0.6"))
# A capture pause this long is Windows sleeping, not the machine being busy.
_SLEEP_GAP_S = 30.0
MIN_SPEECH_S = 0.34
MAX_UTTER_S = float(os.environ.get("XIAOYAN_VOICE_MAX_UTTER_S", "8.0"))
VOICE_TAIL_LOCK_S = float(os.environ.get("XIAOYAN_VOICE_TAIL_LOCK_S", "0.09"))
VOICE_POST_SUBMIT_COOLDOWN_S = float(os.environ.get("XIAOYAN_VOICE_POST_SUBMIT_COOLDOWN_S", "0.28"))
VOICE_WEAK_ONSET_S = float(os.environ.get("XIAOYAN_VOICE_WEAK_ONSET_S", "0.09"))
# Recognising before the pause is over (owner, 2026-11-11: 「優化收音速度」). A sentence
# is closed after SILENCE_HANG_S of quiet, and only then was its audio sent to be
# recognised - a request of ~1.3 s that nothing about the request makes shorter (a
# shorter word list, trimmed audio: measured, no difference). So it leaves earlier: once
# the quiet has lasted this long the audio so far is sent, and when the sentence closes
# with nothing more said the answer is already on its way. Sound after that point means
# the owner went on: what was sent is dropped and the whole sentence is heard as before.
# 0 switches it off.
SPECULATE_AFTER_S = float(os.environ.get("XIAOYAN_VOICE_SPECULATE_AFTER_S", "0.2"))
SPECULATE_MIN_SPEECH_S = 0.5       # a cough or a click is not worth a request
SPECULATE_MAX_PER_UTTERANCE = 2    # a sentence full of pauses does not send one at each
# What was heard early is the sentence's own start: the closed sentence may be longer
# only by the quiet that closed it (longer for a slow talker; pieces joined with others
# are longer by a whole piece, well past this).
SPECULATE_MATCH_SLACK_S = 0.8
FOLLOWUP_S = 180.0    # 賈維斯式連續對話窗:先叫名字喚醒,接著 3 分鐘內可直接對話;安靜後自動收回。
# 「他會辨識環境音 能否調整 只有使用者對他說話她才會辨識?」: with this on, only a
# sentence that calls the name is a command - room talk, a video and a phone call
# beside the microphone are heard and ignored. The owner switches it in the orb's
# menu; the environment variable stays as the override.
# The ORB turns this on by default (orb_state "require_wake"); the module keeps the
# older default so a NativeVoice built without the switch behaves as before.
# Characters per second of VOICED audio beyond which a sentence from a voice the
# voiceprint is unsure of is not believed. Quiet speech counts few loud frames, and
# the owner's own far-away sentences measured up to 15; the invented one was 26.
UNSURE_MAX_CHARS_PER_VOICED_S = 18.0
# How long after a sentence the voiceprint vouched for the owner keeps talking without
# saying the name again. A stranger scores below STRANGER_BELOW and never gets here.
OWNER_FOLLOWUP_S = 12.0
# After 小言 finishes (or is cut off) speaking a reply in an exchange the owner's own voice
# opened this recently, the owner's answer needs no name for this long.
OWNER_EXCHANGE_S = 300.0
ANSWER_AFTER_REPLY_S = 20.0
# How long 「請確認辨識內容」 waits for 「確認」 before the guess is dropped.
UNCERTAIN_CONFIRM_TTL_S = 30.0
REQUIRE_WAKE_EACH_TURN = os.environ.get("XIAOYAN_VOICE_REQUIRE_WAKE_EACH_TURN", "0").lower() \
    not in ("0", "false", "no", "off")
TTS_ECHO_COOLDOWN_S = 0.9  # 小言說完後喇叭/房間回音仍可能進麥克風;短暫隔離避免自我觸發。
# 本機 Whisper 僅作離線備援；模型依 CPU/RAM 選 small 或 medium，也可用環境變數覆蓋。
WHISPER_BEAM = max(1, int(os.environ.get("XIAOYAN_WHISPER_BEAM", "2")))
WHISPER_SHORT_AUDIO_S = float(os.environ.get("XIAOYAN_WHISPER_SHORT_AUDIO_S", "1.35"))
# 不用 initial_prompt:任何 prompt 都可能被 whisper 直接吐進結果變亂碼(真機:「以下是繁體
# 中文的日常對話」整句漏出來)。改用 OpenCC 把輸出簡轉繁,乾淨又不會漏詞。


def _audio_duration_s(audio) -> float:
    try:
        return max(0.0, float(len(audio)) / float(SR))
    except Exception:  # noqa: BLE001
        return 0.0


def _looks_like_human_voice_onset(mono, np, *, rms: float, threshold: float) -> bool:
    """Conservative near-field speech onset used only for TTS barge-in."""
    if rms < threshold or len(mono) < 8:
        return False
    centered = mono - float(np.mean(mono))
    zero_crossings = float(np.mean(np.abs(np.diff(np.signbit(centered)))))
    peak = float(np.max(np.abs(centered)))
    crest = peak / max(rms, 1e-6)
    return 0.015 <= zero_crossings <= 0.38 and 1.15 <= crest <= 8.0


class _ResamplingInputStream:
    """Expose a stable 16 kHz mono read interface over a native input stream."""

    def __init__(self, stream, *, native_rate: float, native_channels: int):
        self._stream = stream
        self.native_rate = float(native_rate)
        self.native_channels = max(1, int(native_channels))

    def read(self, frames: int):
        import numpy as np

        native_frames = max(1, int(round(frames * self.native_rate / SR)))
        data, overflowed = self._stream.read(native_frames)
        array = np.asarray(data, dtype=np.float32)
        if array.ndim == 1:
            mono = array
        else:
            mono = np.mean(array[:, :self.native_channels], axis=1)
        if len(mono) == frames:
            return mono.reshape(-1, 1), overflowed
        old_x = np.linspace(0.0, 1.0, num=max(1, len(mono)), endpoint=False)
        new_x = np.linspace(0.0, 1.0, num=frames, endpoint=False)
        resampled = np.interp(new_x, old_x, mono).astype(np.float32)
        return resampled.reshape(-1, 1), overflowed

    def stop(self):
        return self._stream.stop()

    def close(self):
        return self._stream.close()


def _speak_status_with_latency(text: str, *, started_at: float | None = None) -> bool:
    """Speak a short native-voice status and record when audio really starts."""
    baseline = started_at if started_at is not None else time.perf_counter()
    started = {"done": False}
    lock = threading.Lock()

    def on_started() -> None:
        with lock:
            started["done"] = True
        latency_metrics.record_response(
            response_to_tts_ms=max(0.0, time.perf_counter() - baseline) * 1000,
            capture_mode="physical_mic",
        )

    try:
        queued = voice_out.speak(text, on_started=on_started)
    except TypeError:
        # Backward compatibility for older/test TTS providers that do not yet
        # accept on_started. Speaking should continue; the missing callback only
        # means we cannot measure exact audio-start latency for this sample.
        queued = voice_out.speak(text)
        if queued:
            latency_metrics.record_response(
                success=False,
                capture_mode="physical_mic",
                reason="tts_on_started_callback_unsupported",
            )
    if not queued:
        latency_metrics.record_response(
            success=False,
            capture_mode="physical_mic",
            reason="tts_not_queued",
        )
        return False

    stops = _stops_so_far()

    def mark_timeout() -> None:
        with lock:
            if started["done"]:
                return
        if _stops_so_far() != stops:
            return      # stopped before it began (the owner talked over it): not a failure
        latency_metrics.record_response(
            success=False,
            capture_mode="physical_mic",
            reason="tts_start_timeout",
        )

    timer = threading.Timer(8.0, mark_timeout)
    timer.daemon = True
    timer.start()
    return True


def _stops_so_far() -> int:
    try:
        return int(voice_out.stops_so_far())
    except Exception:  # noqa: BLE001 - an older or test speaker: every late start counts
        return 0


def _to_traditional(text: str) -> str:
    """whisper(language=zh)常輸出簡體 → 用 OpenCC 轉台灣正體;沒裝 opencc 就原樣回。"""
    if not text:
        return text
    # The one converter (agent/language.py): characters only. This used OpenCC's s2twp,
    # whose phrase table also rewrites VOCABULARY - what the local recogniser wrote in
    # Simplified came out as other words: 「实价登录」 → 「實價登入」, 「通过审核」 → 「透過稽核」,
    # 「台币」 → 「臺幣」. The speaker's words are the speaker's (survey, 2026-11-11).
    try:
        from app.agent import language

        return language.to_zh_hant(text)
    except Exception:  # noqa: BLE001
        return text

# 雜音/音樂常被 whisper 亂編的『片段』(用 substring 比對,含到就丟;比整句相符更能擋)
_HALLUCINATION_SUBSTR = ("字幕", "索兰威", "索蘭威", "沛队", "沛隊", "剪辑", "剪輯", "點贊", "点赞",
                         "訂閱", "订阅", "請不吝", "请不吝", "內容關於天氣", "查詢、操作", "查询")
# whisper 在靜音/雜音時常亂編的幻覺句,整句等於這些就丟掉
_HALLUCINATION = {"謝謝觀看", "謝謝大家", "謝謝收看", "請不吝點贊", "點贊訂閱", "下次再見",
                  "謝謝", "字幕志願者", "明鏡與點點欄目", "嗯", "啊", "喔", "好", "請看"}
# 待機/休息指令(整句就是這個才算,避免「查休息站」誤判);名字會先被拿掉再比對。
# 前綴可疊(你先/請你/幫我)、尾綴語氣詞(吧/喔/啦/了/一下)也收——「你先待機吧」也算(使用者回報比對太嚴)。
_STANDBY = re.compile(r"^(先|你|請|我要|幫我|可以|去)*"
                      r"(待機|休眠|睡眠|休息一下|先休息|休息|睡覺|睡|安靜一下|安靜|閉嘴|別吵|沒事了|不用了|可以了)"
                      r"(一下|吧|喔|哦|啦|囉|了|呢|捏)*$")
_STANDBY_ROMAN = {"daiji", "daij", "dai ji", "tai ji", "taiji", "daiji吧", "daiji了"}
# The rest words that are also how a conversation with someone else ends (see _handle).
_PARTING_WORD_RE = re.compile(r"^(先|你|請|我要|幫我|可以|去)*(沒事了|不用了)(一下|吧|喔|哦|啦|囉|了|呢|捏)*$")
# 講完一句後再等這麼久:若你接著講(自然停頓/補充),合併成同一個指令再送——
# 解決「話沒講完就急著操作」(0.3s 靜音會把一句話切成碎片,每片各自變成指令/插話)。
# 0.45:長指令仍可合併補充,短互動另走 fast path 立即送出。
MERGE_QUIET_S = float(os.environ.get("XIAOYAN_VOICE_MERGE_QUIET_S", "0.6"))
VOICE_MERGE_COMMANDS = os.environ.get("XIAOYAN_VOICE_MERGE_COMMANDS", "0").lower() \
    not in ("0", "false", "no", "off")
# 切段後再等一小拍,把自然停頓的補句合併成同一個指令。原本 0.45s 體感偏慢。
# 多段指令合併上限:句尾像「…然後 / …幫我」代表還沒講完,先別送、繼續等後面那段合成一句,
# 最多等這麼久。解決「開啟X(停頓)然後開啟Y」被切成兩段、第二段被當插話把第一段的任務打斷。
MERGE_MAX_S = float(os.environ.get("XIAOYAN_VOICE_MERGE_MAX_S", "1.5"))
MEDIA_MERGE_QUIET_S = float(os.environ.get("XIAOYAN_VOICE_MEDIA_MERGE_QUIET_S", "0.8"))
MEDIA_MERGE_MAX_S = float(os.environ.get("XIAOYAN_VOICE_MEDIA_MERGE_MAX_S", "2.0"))
# 句尾出現這些字 → 使用者還在講同一串(後面還有),先不要送出。
# 「我還沒說完他就切斷」: 「FRIDAY 幫我重新播放搖滾一點的音樂」 was cut after 重新,
# sent as 「幫我重新」, and the rest arrived as a second command. A sentence that ends
# on a word which cannot be the last one is still going.
_CONTINUATION = ("然後", "接著", "再", "還有", "而且", "以及", "並且", "幫我", "幫忙",
                 "跟", "和", "就", "那", "先", "、", "，", ",",
                 "重新", "重", "順便", "麻煩", "幫", "我要", "想要", "能不能", "可不可以",
                 "要不要", "有沒有", "是不是", "一下子", "比較", "稍微", "應該")
_MEDIA_CUES = ("youtube", "YouTube", "播放", "播", "聽歌", "音樂", "歌曲", "歌", "影片", "MV")
_MEDIA_PARTIAL_CUES = ("開啟youtube", "打開youtube", "上youtube", "去youtube", "開YouTube",
                       "打開YouTube", "播放", "播", "聽歌")


def _status_for_command(text: str) -> str:
    compact = _compact_command(text).lower()
    if any(w in compact for w in ("pdf", "docx", "xlsx", "檔案", "下載", "整理成", "匯出", "報告")):
        return "整理檔案中…"
    if any(w in compact for w in ("音樂", "歌曲", "播放", "聽歌")):
        return "準備播放…"
    if any(w in compact for w in ("天氣", "氣溫", "下雨", "颱風")):
        return "查天氣中…"
    if re.fullmatch(r"(現在)?(幾點|幾點了|時間|現在時間|日期|幾月幾號|星期幾|禮拜幾)", compact):
        return "確認時間中…"
    if any(w in compact for w in ("截圖", "螢幕截圖", "擷取畫面", "screenshot")):
        return "擷取畫面中…"
    if any(w in compact for w in ("查", "搜尋", "找", "看一下", "分析", "實價登錄")):
        return "查資料中…"
    if any(w in compact for w in ("開啟", "打開", "開", "關閉", "發文", "回覆", "送出", "複製", "貼上", "line")):
        return "操作中…"
    return "處理中…"


def _unfinished(text: str) -> bool:
    """句尾看起來『還沒講完』(以連接詞/逗號結尾)→ 該再等後面那段一起送。"""
    t = (text or "").rstrip("。.!！?？ ")
    return bool(t) and any(t.endswith(c) for c in _CONTINUATION)


# 「把 / 將」 announces an object and then the verb that acts on it. With no verb after
# the object the sentence is not over: 「幫我把今天的股票狀況」 was sent on its own, and
# 「開一個頁面我要看」 then had to stop it and start again.
_BA_OPEN_RE = re.compile(r"(?:把|將)([^，,。!！?？]{0,16})$")
_BA_VERB_RE = re.compile(
    r"打開|開|關|放|傳|寄|整理|做|改|存|移|刪|翻|查|給|拿|換|加|設|排|寫|印|複製|貼|丟|下載|上傳|"
    r"轉|切|調|顯示|播|念|唸|讀|找|看|拍|截|記|收|列|算|分|合併|壓縮|解壓|備份|傳給|告訴|說|講|"
    r"變|弄|搬|拉|拖|點|按|選|填|送|發|貼上|回覆|回|叫|關掉|打|畫|標|整|清|用")


# How a person sounds while still thinking of the rest (owner, 2026-11-05: 「我還沒念完
# 就送出文字了」 - 「我放音樂吧，我今天」, 「公司那個啊」, 「…每個月都是繳繳」 were each
# sent at the pause and re-run when the rest came).
_THINKING_TAIL_RE = re.compile(
    r"(?:那個|這個|就是說?|然後呢?|那個啊|嗯+|呃+|欸+|齁|那那|就那個)[啊阿呀喔]*$"
    r"|那個[啊阿呀]$"
    r"|^(?:我|你|那)?(?:今天|現在|明天|剛剛|等一下|最近|那個)$")
_DOUBLED_OK = set("謝看試想走聊問等說坐玩查逛練慢剛常好天個漸輕靜偷默多大小哈呵嘿媽爸哥姐弟妹寶")
UNFINISHED_MERGE_MAX_S = float(os.environ.get("XIAOYAN_VOICE_UNFINISHED_MAX_S", "3.5"))
# 「我還沒說完 他就切斷」 (installed log, 2026-11-14 18:12:40): 「我要你每天早上十點幫我發最新
# 的新聞」 was recognised while the owner was already saying 「然後是跟房地產相關的」 - 3.7 s of
# it. A held piece waited for sound to stop only MERGE_MAX_S + 1 s (2.5 s: the limit that
# keeps music or a video from holding a command for a minute), so it was sent in the middle
# of the owner's own sentence and a routine was booked from half of it. While it is the
# OWNER who is still talking - the voiceprint on what is being said right now, or a piece
# of his still being recognised - the held piece waits for him, this long at most: the
# longest piece (8 s) and its recognition.
OWNER_STILL_TALKING_MAX_S = float(os.environ.get("XIAOYAN_VOICE_OWNER_TALKING_MAX_S", "12"))
# A clause begun and left hanging: 「幫我去民生路附近的實價登錄，我只」 was sent at the
# pause after 「我只」, and 「要電梯大樓」 arrived two seconds later as a scrap (owner,
# 2026-11-10). A sentence cannot end on a word that opens a clause (但是 / 因為 / 如果…)
# or on a subject with an adverb that still needs its verb (我只 / 我也 / 我希望).
_DANGLING_END_RE = re.compile(
    r"(?:但是?|可是|不過|所以|因為|如果|另外|或是|或者|尤其是?|特別是|比如說?|例如|像是|只是)$"
    r"|(?:我們?|你|他|她)(?:只要?|只想|只有|想|希望|也|還|都|才|又|最好|應該)$"
    # 「你剛剛查的實價登錄幫我做成」: what it is to become (PPT) had not been said yet.
    r"|(?:做|存|改|換|變|翻|轉|整理|寫|弄|排|翻譯)成$")
_DANGLING_MIN_CHARS = 6


def _left_hanging(text: str) -> bool:
    compact = _compact_command(text)
    return len(compact) >= _DANGLING_MIN_CHARS and bool(_DANGLING_END_RE.search(compact))


def _join_pieces(pieces) -> str:
    """Held pieces as one sentence: a piece left hanging mid-clause (「…，我只」) runs
    straight into the next one, the others are joined by a comma."""
    out = ""
    for piece in pieces:
        piece = (piece or "").strip()
        if not piece:
            continue
        out = piece if not out else out + ("" if _left_hanging(out) else "，") + piece
    return out


def _still_thinking(text: str) -> bool:
    last = re.split(r"[，,。.!！?？、]+", (text or "").strip())
    last = [c for c in last if c.strip()]
    if not last:
        return False
    clause = _compact_command(last[-1])
    if not clause or clause.endswith(("嗎", "呢", "吧", "了")) and not _THINKING_TAIL_RE.search(clause):
        return False
    if _THINKING_TAIL_RE.search(clause):
        return True
    # A stutter at the end (「繳繳」): the word is still being found.
    return len(clause) >= 3 and clause[-1] == clause[-2] and "一" <= clause[-1] <= "鿿"         and clause[-1] not in _DOUBLED_OK


def _unfinished_sentence(text: str) -> bool:
    """A sentence that is plainly still going: it ends on a joining word, or it
    opened a 把/將 clause and has not said what to do with the object yet."""
    if _unfinished(text) or _still_thinking(text) or _left_hanging(text):
        return True
    m = _BA_OPEN_RE.search(_compact_command(text))
    return bool(m) and not _BA_VERB_RE.search(m.group(1))


def _compact_command(text: str) -> str:
    return re.sub(r"[\s，,。.!！?？~～、]+", "", text or "")


def _looks_like_media_chain(text: str) -> bool:
    raw = text or ""
    compact = _compact_command(raw).lower()
    if "youtube" in compact and any(cue in raw for cue in ("播放", "播", "聽歌", "音樂", "歌曲", "歌")):
        return True
    return sum(1 for cue in _MEDIA_CUES if cue.lower() in raw.lower()) >= 2


def _should_buffer_media_fragment(pending: list[str], body: str) -> bool:
    """Hold short media-control fragments so one spoken task is sent once.

    Example STT/VAD split: "開啟 YouTube" / "播放" / "熱血音樂" must become one
    command, not three independent commands that interrupt each other.
    """
    b = (body or "").strip()
    if not b:
        return False
    combined = "，".join([*pending, b])
    if _looks_like_media_chain(combined):
        return True
    compact = _compact_command(b).lower()
    if not pending:
        return any(cue.lower() in compact for cue in _MEDIA_PARTIAL_CUES)
    return any(cue.lower() in compact for cue in _MEDIA_CUES) or len(_compact_command(b)) <= 8


def _complete_media_command(text: str) -> bool:
    """A full media command can be routed now; only fragments need merge waiting."""
    compact = _compact_command(text).lower()
    if not compact:
        return False
    has_platform = any(cue in compact for cue in ("youtube", "yt"))
    has_play = any(cue in compact for cue in ("播放", "播", "聽歌"))
    has_target = any(cue in compact for cue in ("音樂", "歌曲", "歌", "mv", "熱血", "搖滾", "放鬆", "lofi"))
    return has_platform and has_play and has_target


def _merge_quiet_for(text: str) -> float:
    return MEDIA_MERGE_QUIET_S if _looks_like_media_chain(text) else MERGE_QUIET_S


def _merge_max_for(text: str) -> float:
    return MEDIA_MERGE_MAX_S if _looks_like_media_chain(text) else MERGE_MAX_S


def _norm_latin(text: str) -> str:
    return re.sub(r"[\s，,。.!！~、…?？]+", " ", (text or "").strip().lower()).strip()


_MEDIA_CONTROL_RE = re.compile(
    r"^(?:幫我|請|先|把)?(?:音樂|歌|影片|youtube|聲音|播放)?(?:關掉|關閉|關起來|停止|停掉|暫停|停|"
    r"小聲一?點|大聲一?點|靜音|下一首|上一首|換一首|換首|換別首|切歌|跳過這首)"
    r"(?:音樂|歌|影片|播放)?(?:吧|一下|了)?$",
    re.I)


_STANDBY_TAIL_RE = re.compile(r"(?:然後|再|並|就)?(?:進入|去)?(?:待機|休息)(?:狀態|模式)?(?:吧|了)?$")


# ── transcripts nobody said ──────────────────────────────────────────────────
# 2026-09-17: with the owner silent, 「小言」 and then 「小言，幫我查一下新竹市民生路
# 的實價登錄」 - word for word a request from minutes earlier - were typed and
# run. A cloud recognizer given near-silence (and a vocabulary hint) can return a
# fluent sentence; 小言's own voice re-entering the microphone did the same with
# 「查的」 right after a barge-in.
MAX_SYLLABLES_PER_SECOND = 9.0   # fast Mandarin is ~7; the phantom was ~19
REPLAY_WINDOW_S = 900.0
QUIET_PEAK = 0.03
NOISE_PEAK = 0.008      # speech onset needs 0.005; real talk here peaks at 0.05-0.1
NAME_PEAK = 0.03


def _voiced_seconds(audio) -> float:
    """How much of a clip is voice (20 ms frames well above the clip's own quiet), not
    its length: an utterance carries its lead-in and the pause that ended it."""
    try:
        import numpy as np

        a = np.asarray(audio, dtype=np.float32).reshape(-1)
        hop = int(SR * 0.02)
        n = a.shape[0] // hop
        if n == 0:
            return 0.0
        rms = np.sqrt((a[:n * hop].reshape(n, hop) ** 2).mean(axis=1))
        floor, loud = float(np.percentile(rms, 20)), float(np.percentile(rms, 95))
        if loud - floor < 0.002:                 # no rise and fall: all voice or all quiet
            return float((rms > 0.005).sum()) * 0.02
        return float((rms > floor + 0.25 * (loud - floor)).sum()) * 0.02
    except Exception:  # noqa: BLE001
        return _audio_seconds(audio)


def _audio_seconds(audio) -> float:
    try:
        return float(len(audio)) / float(SR)
    except Exception:  # noqa: BLE001
        return 0.0


def _norm_words(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?~～:：;；]+", "", text or "").lower()


def _syllables(words: str) -> int:
    """Spoken units: one per CJK character, vowel groups for Latin, one per digit."""
    cjk = len(re.findall(r"[㐀-鿿]", words))
    latin = len(re.findall(r"[aeiouy]+", re.sub(r"[^a-z]", " ", words)))
    digits = len(re.findall(r"\d", words))
    return cjk + latin + digits


def _own_voice_active() -> bool:
    try:
        return bool(voice_out.echo_guard_active())
    except Exception:  # noqa: BLE001
        return False


def _name_and_a_rest_word(words: str, names) -> bool:
    """「小言待機」 / 「小言休息」: the name and a word that rests it is a command."""
    for n in sorted(names, key=len, reverse=True):
        if n and words.startswith(n) and len(words) > len(n):
            return _is_standby_command(words[len(n):])
    return False


def _phantom_reason(text: str, dur: float, source: str, *, recent=(), local_text: str = "",
                    speaking: bool = False, wake_name: str = "", now: float | None = None,
                    peak: float = 1.0, wake_aliases=(), owner_voice: bool = False) -> str:
    """Why this transcript should not be trusted as something the user said, or "".

    `owner_voice`: the voiceprint vouches for the capture. A quiet burst with nobody at
    the computer does not pass it, so the name heard in the owner's own voice is not a
    guess - the name and 待機 said quietly (peak 0.019) right after a misheard 「待機」 was
    thrown away, and had to be said twice more (installed log, 2026-11-11)."""
    words = _norm_words(text)
    if not words:
        return ""
    cloud = not str(source or "").startswith("local")
    name = _norm_words(wake_name)
    local = _norm_words(local_text)
    if cloud and peak < NOISE_PEAK:
        return "cloud_text_from_near_silence"
    # 「小言」 kept appearing from quiet bursts (peak 0.008-0.019 with nobody at the
    # computer): the recognizer is told the name and guesses it, or a sound-alike.
    # A short transcript that is just the name needs a real voice (talk here peaks
    # 0.05-0.1); Whisper "agreeing" is no proof, it hallucinates on noise too.
    names = {_norm_words(a) for a in (wake_aliases or ())} | ({name} if name else set())
    names.discard("")
    bare_name = any(n in words for n in names) and len(words) <= max(len(n) for n in names) + 2         if names else False
    if cloud and bare_name and peak < NAME_PEAK and not owner_voice \
            and not _name_and_a_rest_word(words, names):
        return "name_guessed_from_noise"
    # A cloud model given near-silence writes fluent sentences; Whisper's own
    # confidence gates already cover its hallucinations.
    if cloud and dur > 0 and _syllables(words) > 3 and _syllables(words) / dur > MAX_SYLLABLES_PER_SECOND:
        return "too_many_words_for_the_audio"
    if cloud:
        now = time.time() if now is None else now
        for at, said in recent or ():
            if now - float(at) > REPLAY_WINDOW_S or len(words) < 6:
                continue
            if SequenceMatcher(None, words, _norm_words(said)).ratio() >= 0.9:
                # A real repeat is loud and the local recognizer hears it too.
                disagrees = bool(local) and SequenceMatcher(None, words, local).ratio() < 0.6
                if disagrees or (not local and peak < QUIET_PEAK):
                    return "replay_of_an_earlier_request"
    if speaking and len(words) <= 3 and not (name and name in words):
        return "fragment_while_xiaoyan_speaks"
    return ""


def _window_is_still_the_owners(verdict: dict) -> bool:
    """Inside the follow-up window, may this voice go on without the name?

    Only a voice that at least resembles the owner may. A verdict with no opinion
    (no voiceprint enrolled, or the check is off) keeps the window as it was.
    """
    from app.voice import voiceprint

    if (verdict or {}).get("reason") != "unsure":
        return True
    return float((verdict or {}).get("score") or 0.0) >= voiceprint.LEARN_FROM


# A name from a voice the voiceprint is unsure of counts only this close to the mic
# (the owner talking to it measured 0.04-0.08; a video across the room 0.01-0.03).
UNSURE_NAME_MIN_PEAK = 0.035


def _media_playing_blocks(voice, body: str) -> bool:
    try:
        playing = bool(voice.media_playing())
    except Exception:  # noqa: BLE001
        playing = False
    if not playing:
        return False
    compact = re.sub(r"[\s，。！？、,.!?]+", "", body or "")
    compact = re.sub(r"^(?:對|好|嗯)", "", compact)
    compact = _STANDBY_TAIL_RE.sub("", compact) or compact
    return not (len(compact) <= 10 and _MEDIA_CONTROL_RE.match(compact))


def _is_standby_command(text: str) -> bool:
    raw = (text or "").strip()
    if _STANDBY.match(raw):
        return True
    latin = _norm_latin(raw)
    compact = latin.replace(" ", "")
    return latin in _STANDBY_ROMAN or compact in {w.replace(" ", "") for w in _STANDBY_ROMAN}


# 去重窗:同一句在這麼久內重覆出現(回音、或你因為慢而再講一次)→ 只送一次。
# 解決真機:兩行一樣的文字、以及「因為慢又講一次 → 每次都被當新指令取消重跑」的迴圈。
DEDUP_WINDOW_S = 9.0
STT_RACE_SECOND_WAIT_S = float(os.environ.get("XIAOYAN_STT_RACE_SECOND_WAIT_S", "2.25"))
STT_LOCAL_MAX_WAIT_S = float(os.environ.get("XIAOYAN_STT_LOCAL_MAX_WAIT_S", "4.5"))
STT_LOCAL_PREFERENCE_WAIT_S = float(
    os.environ.get("XIAOYAN_STT_LOCAL_PREFERENCE_WAIT_S", "0.06")
)
# How long a ready local transcript waits for the cloud transcript of the same audio.
# Installed log, 2026-11-15 11:09:03 (awake, 12 s after 「我在，請說」): the command the
# owner then said came back from the recogniser on this computer as the name alone - the
# name is the one hot word it is given, and it writes it back by itself (3 of 59 scraps,
# measured 2026-11-14) - 0.4 s before the cloud had heard the sentence. It was taken as
# 「only the name」, answered 「我在，請說」 again, and the command was gone. A local result
# that is nothing but the name therefore waits this long for the recogniser that is not
# told to expect the name; calling the name alone answers that much later when both agree.
NAME_ONLY_CLOUD_WAIT_S = float(os.environ.get("XIAOYAN_STT_NAME_ONLY_CLOUD_WAIT_S", "2.6"))
# Owner, 2026-11-15: 「我每次第一句話都有叫他名字+指令，但是他還是會說『我在，請連同名字說指令』…
# 如果我只叫名字才要提醒，如果我名字加指令就不用再提醒」. A breath after the name closes a
# piece that holds the name alone; 「我在，請…」 was said at once, over the command, which
# was then lost. The name alone is answered only after this much quiet with nothing being
# said or recognised, and what is said within NAME_THEN_COMMAND_MAX_S of the name is that
# call's command (it needs no second name, also where every command must carry one).
NAME_THEN_COMMAND_S = float(os.environ.get("XIAOYAN_VOICE_NAME_THEN_COMMAND_S", "1.1"))
NAME_THEN_COMMAND_MAX_S = float(os.environ.get("XIAOYAN_VOICE_NAME_THEN_COMMAND_MAX_S", "7"))
# What the recogniser on this computer writes for the name when it is said quickly at the
# start of a sentence. Measured on synthetic speech at the owner's pace (2026-11-15):
# 「Friday 幫我播放音樂」 came back 「大家幫我播放音樂」, 「Friday 現在幾點」 「不來在現在幾點」 -
# 10 of 24 sentences lost the name, so resting (where only this recogniser listens) a
# name + command was heard as a command nobody was called for and dropped in silence. A
# form is LEARNT from sentences where the cloud heard the name and this recogniser wrote
# something else in its place (awake, both listen); the measured ones start the list.
# A learnt form only gets the clip a second hearing by the cloud - it never wakes 小言 alone.
NAME_HEARD_AS_SEEDS = {"friday": ("大家", "不來")}
NAME_HEARD_AS_NEEDS = 2
# What may follow a form of the name for the clip to be worth a second hearing: a
# request lead, or a word people only say to an assistant (「大家幫我播音樂」 yes,
# 「大家好」「大家都來了」 no).
_SAID_TO_XIAOYAN_RE = re.compile(
    r"^[\s，,、]*(?:在|啊|呀|喔)?[\s，,、]*(?:幫我|幫忙|請|麻煩|你|播|放|打開|開啟|開|關|查|找|搜尋|提醒|叫|起床|醒|在嗎|在不在|"
    r"聽得到|告訴|跟我|把|待機|休息|安靜|暫停|停|下一首|換|音量|現在|今天|明天)")
# A voice the voiceprint is this sure of may put 小言 to rest while something plays: the
# owner's 「待機」 was refused three times on 2026-11-25 with music on (scores 0.57-0.61);
# a video's voice through the speakers scores far lower (measured 0.07-0.22).
REST_OVER_MEDIA_FROM = 0.55
STT_CLOUD_PREFERENCE_WAIT_S = float(
    os.environ.get("XIAOYAN_STT_CLOUD_PREFERENCE_WAIT_S", "0.6")
)
# Kept as a compatibility alias for diagnostics/tests that tune the old grace
# setting. The one real local-result budget is STT_LOCAL_MAX_WAIT_S.
STT_RACE_EMPTY_WAIT_S = STT_LOCAL_MAX_WAIT_S
STT_RACE_FAST_CONFIDENCE = float(os.environ.get("XIAOYAN_STT_RACE_FAST_CONFIDENCE", "0.68"))
VALIDATED_PARTIAL_TTL_S = float(os.environ.get("XIAOYAN_VALIDATED_PARTIAL_TTL_S", "15.0"))
LIVE_STT_FINAL_WAIT_S = float(os.environ.get("XIAOYAN_LIVE_STT_FINAL_WAIT_S", "1.05"))


_INFRASTRUCTURE_REASONS = frozenset({
    "timeout", "backend_busy", "stt_backend_busy", "service_unavailable",
    "connection_error", "rate_limited", "unauthorized", "forbidden", "circuit_open",
    "cancelled", "no_gemini_key", "no_openai_key", "cloud_stt_unavailable",
})
# The recognisers report a failed call as the exception's class name
# (「ReadTimeout: …」, 「ConnectError」, 「RemoteProtocolError」) or as the HTTP status
# of each endpoint tried (「generate_429_interactions_429」, 「openai_503」).
_INFRASTRUCTURE_REASON_RE = re.compile(
    r"^(?:generate_|interactions_|openai_|http_|connect|read|write|remote|pool|proxy|ssl|"
    r"network|dns|socket)"
    r"|timeout|timed?_?out|429|5\d\d|rate|quota|unavailable|refused|reset|unreachable",
    re.I)


def _is_infrastructure_reason(reason) -> bool:
    """Is this a failed call to the recogniser - not speech it could not make out?

    「沒有辨識清楚，請再說一次」 after a timeout blamed the owner for a network problem
    and counted it against the microphone."""
    raw = str(reason or "").strip()
    if not raw:
        return False
    head = raw.split(":", 1)[0].strip()
    return head in _INFRASTRUCTURE_REASONS or bool(_INFRASTRUCTURE_REASON_RE.search(head))


def _stt_hedge_delay_s() -> float:
    """Give cloud STT a short head start before spending CPU on Whisper.

    Low-core laptops get a longer head start because simultaneous network audio
    encoding and local inference hurts both latency and microphone continuity.
    The fallback still starts quickly when cloud is slow or unreliable.
    """
    configured = os.environ.get("XIAOYAN_STT_HEDGE_DELAY_S", "").strip()
    if configured:
        try:
            return max(0.05, min(0.8, float(configured)))
        except ValueError:
            pass
    cores = max(1, os.cpu_count() or 1)
    if cores <= 4:
        return 0.55
    if cores <= 8:
        return 0.35
    return 0.22
# 常見 App / 指令詞只拿來做本地判斷,不要丟進 Whisper hotwords。
# 真機證據:faster-whisper 可能把 hotwords 原樣吐成轉錄文字,造成「使用者沒講的指令清單」
# 被送進聊天;所以 transcribe() 的 hotwords 僅保留喚醒名字。
_SOCIAL_HINTS = ("早安", "午安", "晚安", "你好", "哈囉", "嗨", "在嗎", "謝謝", "辛苦了")
_CONFIRM_HINTS = transcript_filter._CONFIRM_CUES      # the one list of short confirming words
_INTERRUPT_HINTS = ("停", "停止", "停下", "取消", "等一下", "等等", "暫停")
_ACTION_HINTS = (
    "開", "關", "查", "找", "搜", "寫", "傳", "發", "貼", "複製", "建立", "新增", "刪",
    "改", "幫", "看", "讀", "整理", "下載", "上傳", "播放", "暫停", "停止", "取消", "截圖",
    "翻譯", "計算", "提醒", "寄", "打", "輸入", "選", "點", "登入", "回覆",
)


def _py(s: str) -> str:
    """整串轉拼音(中文→拼音、英文原樣),用來比對喚醒詞,同音字也比得中。"""
    try:
        from pypinyin import lazy_pinyin
        return "".join(lazy_pinyin(s or "")).lower().replace(" ", "")
    except Exception:  # noqa: BLE001 — 沒裝 pypinyin 就退回原字串比對
        return (s or "").lower().replace(" ", "")


def _lev(a: str, b: str) -> int:
    """Levenshtein 編輯距離(小字串,足夠快)。"""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _fuzzy_contains(hay: str, needle: str, tol: int | None = None) -> bool:
    """needle 的拼音是否『近似』出現在 hay 裡:滑窗比對,容許少量字元差
    (對付把名字聽錯,例:friday→fryday/faraday)。名字越長容忍越多,但比例受控。"""
    n = len(needle)
    if n < 3 or not hay:
        return False
    # 容忍要小:太鬆會把別的名字(小明/小新 vs 小言)也喚醒。只收『精確同音 + 差 1~2 音』。
    # 呼叫端可用 tol 覆蓋(英文名經中文 whisper 常整段聽歪,由 _woke 判斷原始名字放寬)。
    if tol is None:
        tol = 1 if n <= 8 else (2 if n <= 12 else 3)
    for L in (n, n - 1, n + 1):
        if L < 3 or L > len(hay):
            continue
        for i in range(0, len(hay) - L + 1):
            if _lev(hay[i:i + L], needle) <= tol:
                return True
    return False


def _thresh_for_noise(noise: float) -> float:
    """自適應語音門檻。

    筆電內建麥克風常見輸入增益偏低、風扇與回音底噪偏高。使用相對底噪的
    SNR 邊界，讓低增益人聲能起音；防誤觸仍由持續起音、喚醒詞、信心分數
    與雜音過濾負責。
    """
    n = max(0.0, float(noise))
    # Use an SNR-style margin instead of a fixed 0.012 floor. Built-in laptop
    # microphones often deliver clear speech around 0.006-0.011 RMS; the old
    # floor could never start capture for those devices.
    return min(0.04, max(0.005, n + max(0.0025, n * 0.9)))


def _weak_speech_threshold(noise: float, threshold: float) -> float:
    """Lower onset threshold used only after several consecutive frames."""
    n = max(0.0, float(noise))
    regular = max(0.005, float(threshold))
    weak = n + max(0.0015, n * 0.45)
    return min(regular * 0.9, max(0.0035, weak))


def _speech_start_detected(*, rms: float, noise: float, threshold: float,
                           weak_onset_s: float) -> bool:
    return (
        float(rms) > float(threshold)
        or (
            float(rms) > _weak_speech_threshold(noise, threshold)
            and float(weak_onset_s) >= max(BLOCK_S, VOICE_WEAK_ONSET_S)
        )
    )


def _robust_noise_floor(samples, previous: float) -> float:
    """Track the quiet lower quartile without learning weak speech as noise."""
    values = sorted(
        float(value) for value in samples
        if 0.00001 <= float(value) <= 0.2
    )
    old = max(0.0001, float(previous or 0.0001))
    if len(values) < 6:
        return old
    target = max(0.0001, values[int((len(values) - 1) * 0.25)])
    if target > old:
        # Windows AGC/fan pulses may raise every frame temporarily. Adapt upward
        # slowly so quiet speech is not immediately reclassified as background.
        return min(target, old * 1.02 + 0.00005)
    return 0.82 * old + 0.18 * target


def _normalize_capture_level(audio, peak: float, target_peak: float = 0.06):
    """Apply bounded gain to a captured low-level utterance before STT.

    This runs only after VAD has already isolated speech. It improves laptop
    microphones whose Windows input level is low without amplifying idle noise
    or changing the original peak used by confidence and diagnostics.
    """
    return audio_frontend.prepare_for_stt(
        audio,
        peak=peak,
        target_peak=target_peak,
    ).audio


def _speech_end_ratio(noise: float, peak: float) -> float:
    """Return the threshold ratio that counts as real silence while speaking.

    On laptop microphones, the "silent" tail after speech often sits between
    0.6x and 0.8x of the adaptive threshold because of fan noise, room echo, or
    Windows AGC. If we require <0.6x forever, Xiaoyan keeps recording until the
    hard max and the transcript becomes slow/one giant sentence.
    """
    n = float(noise or 0.0)
    p = float(peak or 0.0)
    if n >= 0.012 or (p and p <= 0.045):
        return 0.84
    if n >= 0.008 or (p and p <= 0.06):
        return 0.76
    return 0.65


def _max_utter_for(noise: float, peak: float) -> float:
    """Cap continuous recording sooner when the mic profile looks laptop-like."""
    base = max(3.5, float(MAX_UTTER_S))
    n = float(noise or 0.0)
    p = float(peak or 0.0)
    if n >= 0.012 or (p and p <= 0.045):
        return min(base, 5.8)
    if n >= 0.008 or (p and p <= 0.06):
        return min(base, 6.8)
    return base


def _should_hold_speech_tail(*, rms: float, thresh: float, peak: float,
                             silence: float, speech_len: float) -> bool:
    """Commit an utterance once its trailing-silence lock has started.

    The old path allowed a later loud frame to reopen the same utterance. On a
    laptop, room speech, a fan pulse, or a table tap could therefore keep the
    capture open until the hard maximum. Once real speech has reached the tail
    lock, the remaining ~90 ms is committed regardless of new ambient energy.
    A genuine follow-up becomes the next utterance instead of contaminating the
    one whose transcript is already being finalized.
    """
    if speech_len < MIN_SPEECH_S or silence < VOICE_TAIL_LOCK_S:
        return False
    return True


# A sentence has small gaps in it - between words, before a stop consonant, at a breath.
# The tail lock above was written when a piece closed after 0.18 s of quiet; when that
# became 0.45 s (2026-09-17, so that a breath would not split a sentence) the lock still
# began at 0.09 s, and so ANY gap of 0.09 s still closed the piece - 0.45 s later, in the
# middle of whatever was being said by then (measured 2026-11-11 on synthetic speech
# whose longest gap is 0.15 s: sentences came out in two pieces with a syllable or two
# lost at the cut, and each extra piece is another recognition and a wait to be joined).
# Sound that comes back before the piece is closed, and lasts, is the sentence going on:
# the pause that closes a piece is the room a sentence has for its own pauses, which is
# what it was lengthened for. Speech returns after such a gap at 0.18-0.55 of the loudest
# block so far (measured on the same sentences), so the level asked is low: it keeps out
# a fan or a tap, not another voice - while someone else has been heard in the room, or
# something is playing, the lock stays as it was (_others_are_talking).
REOPEN_SOUND_S = 0.09
# Against the piece's AVERAGE speech level, not its loudest block: one bump of the
# microphone or one shouted word raised a bar set by the peak above the rest of the
# sentence, and a bar low enough for the peak (0.15) let a quieter voice across the room in.
REOPEN_LEVEL_SHARE = 0.4
# A gap this long inside a piece is a pause, not part of the saying (speaking_pace).
PAUSE_S = 0.15
OTHERS_TALKING_S = 20.0
# Someone else heard this recently + no name said = the sentence may be theirs to hear
# (NativeVoice._note_how_heard). After one was read as said to someone else, the owner's
# voice needs the name for ASIDE_S, renewed by each sentence left alone.
AMONG_OTHERS_S = 30.0
ASIDE_S = 60.0
ASIDE_REPEAT_MIN_CHARS = 4
# The name, said alone or in a sentence, covers what is said in the next seconds:
# 「小言」 ... 「幫我查…」 is one request, and nobody doubts whom it is for.
NAME_COVERS_S = 20.0
# 「我沒開語音 他自己收聽我的對話」 (owner, 2026-11-11). The microphone had been on since the
# evening before - the rest he asked for then was heard wrong and never took - and when he
# explained 小言 to a visitor the next afternoon, thirty-five sentences of that talk were
# sent to the recogniser, run and answered. The owner's voice needs no name while he is
# talking WITH 小言. After this long without a word to it, his voice alone no longer means
# it: the name is needed once, and until then nothing he says is sent to the cloud when
# this computer can hear the name by itself. 0 switches it off.
IDLE_NAME_S = float(os.environ.get("XIAOYAN_VOICE_IDLE_NAME_S", "600"))
# 「我叫他待機 我也沒叫他名子 怎麼會收音?」 (installed log, 2026-11-14): 待機 at 17:01 held
# for eighteen minutes; at 17:19:50 the update restarted 小言, and at 17:29:42 a sentence
# said to a colleague with no name was sent and answered. Two things were lost with the
# process: that it was resting (kept on disk now, see _set_resting), and - because a start
# counted as 「listening was just switched on, so the owner means to talk」 - the whole
# long-quiet rule for the next ten minutes. A start nobody made by hand (the program
# coming up, an update, the watchdog) leaves only this long in which the owner's voice
# needs no name: enough for someone who opened 小言 to say what they opened it for.
START_GRACE_S = float(os.environ.get("XIAOYAN_VOICE_START_GRACE_S", "120"))
# A one-word answer (好 / 對 / 不 …) is an answer for this long after 小言 last said something.
ONE_WORD_ANSWER_S = 60.0


def _same_words(a: str, b: str) -> bool:
    """The same sentence, as two recognitions of it would write it."""
    strip = r"[\s，,。.!！?？~～、；;：:]+"
    a, b = re.sub(strip, "", a or ""), re.sub(strip, "", b or "")
    if not a or not b:
        return False
    if a == b:
        return True
    import difflib

    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.75
# Talking again this soon after a sentence was closed means it was not its end - for
# this speaker the closing pause is too short (speaking_pace stretches it).
CUT_SHORT_WITHIN_S = 0.6
# Past this share of the longest a piece may be, it ends at its next pause.
LONG_PIECE_SHARE = 0.75


def _went_straight_on(began: float, closed: float) -> bool:
    """Did a piece begin right after (or, carried over, just before) the one before it
    was closed? A piece that began long before that close is not a continuation of
    it - the two clocks do not belong together."""
    return -1.0 <= began - closed <= CUT_SHORT_WITHIN_S


def _speech_came_back(*, back_s: float, back_peak: float, level: float) -> bool:
    """Is the sound after a pause the same sentence going on? It has lasted, and it is
    not far below how loud the speaker has been on average. (How soon it must come back
    is the pause that closes the piece: the loop asks before that has run out.)"""
    return back_s >= REOPEN_SOUND_S and back_peak >= level * REOPEN_LEVEL_SHARE


def _letters(text: str) -> str:
    return "".join(re.findall(r"[一-鿿]|[a-z0-9]+", (text or "").casefold()))


def enrollment_line_read(heard: str, line: str) -> bool:
    """Has `heard` (what the recogniser heard so far) read `line` to its end?

    Most of the line's characters, in order, and one of its last two characters near
    the end of what was heard - so 「今天天氣怎麼樣」 (stopped at the comma) is not the
    whole of 「今天天氣怎麼樣，出門要不要帶傘」, and a slightly misheard ending still is."""
    want, got = _letters(line), _letters(heard)
    if not want or not got:
        return False
    # longest common subsequence: the order matters, a few misheard characters do not
    prev = [0] * (len(got) + 1)
    for ch in want:
        cur = [0]
        for j, g in enumerate(got, 1):
            cur.append(prev[j - 1] + 1 if ch == g else max(prev[j], cur[j - 1]))
        prev = cur
    if prev[-1] < 0.6 * len(want):
        return False
    return any(ch in got[-4:] for ch in want[-2:])


def _wake_aliases(name: str) -> list[str]:
    return wake_names.variants([(name or "").strip() or "小言"])


def _fast_wake_match(text: str, name: str, aliases: list[str] | None = None) -> bool:
    """Exact alias match for provisional wake activation; never fuzzy."""
    compact = re.sub(r"[\s，,。:：!！?？、]+", "", text or "").casefold()
    if not compact:
        return False
    for alias in aliases if aliases is not None else _wake_aliases(name):
        alias_key = re.sub(r"\s+", "", alias).casefold()
        if alias_key and compact.startswith(alias_key):
            return True
    return False


# Taking the called name off a sentence lives beside the names (voice/wake_names.py):
# the server and the standby check use the same copy.
_LEADING_CALL_RE = wake_names.LEADING_CALL_RE
_NAME_EDGE = wake_names.NAME_EDGE
_alias_at = wake_names.alias_at
_after_leading_call = wake_names.after_leading_call


def _strip_wake_name(text: str, name: str) -> str:
    """Remove the name the owner CALLED - at the start (after a greeting such as
    嘿/hey), or said last after a pause (「…，小言」) - never inside the sentence."""
    return wake_names.strip_called_name(text, [(name or "").strip() or "小言"])


def _names_anywhere(text: str, names) -> bool:
    """The name itself (or a spelling the owner taught) as a whole word anywhere."""
    hay = text or ""
    folded = hay.casefold()
    for name in names:
        key = (name or "").casefold()
        if not key:
            continue
        at = folded.find(key)
        while at >= 0:
            before = hay[at - 1:at]
            if _alias_at(hay, name, at) and not (
                    name[:1].isascii() and before.isascii() and before.isalnum()):
                return True
            at = folded.find(key, at + 1)
    return False


def _has_repeated_noise_shape(text: str) -> bool:
    compact = re.sub(r"\s+", "", text or "")
    if re.search(r"(.)\1{2,}", compact):
        return True
    chars = [ch for ch in compact if "\u4e00" <= ch <= "\u9fff"]
    if len(chars) >= 10 and len(set(chars)) / max(1, len(chars)) < 0.45:
        return True
    return False


def _looks_non_speech_hallucination(text: str, avg_lp: float, no_sp: float, name: str) -> bool:
    """Reject structurally obvious wake-name hallucinations.

    Acoustic/no-speech confidence belongs exclusively to VoiceDecision.
    Reapplying ``no_sp`` here used to discard a
    correctly recognized question after the shared quality gate had accepted
    it. This guard now handles only repeated-name/noise shapes.
    """
    del avg_lp, no_sp
    raw = text or ""
    compact = re.sub(r"\s+", "", raw)
    if len(compact) < 4:
        return False
    if (
        any(h in compact for h in _ACTION_HINTS)
        or any(h in compact for h in _SOCIAL_HINTS)
        or transcript_filter.has_clear_intent(raw)
    ):
        return False
    py = _py(raw)
    wake_like = py.count("xiaoyan")
    wake_like += sum(1 for alias in _wake_aliases(name or "小言") if alias and alias in raw)
    generic_xiaoyan_noise = ("小言", "小妍", "小嚴", "小研", "曉言", "小顏", "小炎", "曉妍", "小燕")
    generic_hits = sum(1 for alias in generic_xiaoyan_noise if alias in raw)
    repeated_shape = _has_repeated_noise_shape(raw)
    if wake_like >= 2 or generic_hits >= 3:
        return True
    return repeated_shape and bool(wake_like or generic_hits)


def _is_fast_turn(text: str) -> bool:
    """Short social turns should display/send immediately instead of waiting for merge."""
    compact = _compact_command(text)
    if not compact:
        return False
    social = compact in _SOCIAL_HINTS or (
        len(compact) <= 8 and any(compact.startswith(h) for h in _SOCIAL_HINTS)
    )
    # Confirmation words are commands only when they are the whole turn.
    # Substring matching made 「我今天心情還可以，幫我播放一首」 dispatch
    # immediately at 「可以」 and split the rest into unrelated tasks.
    return social or _is_confirm_turn(text) or _is_interrupt_turn(text)


def _is_confirm_turn(text: str) -> bool:
    compact = re.sub(r"[\s，,。.!！?？~～、]+", "", text or "")
    return compact in set(_CONFIRM_HINTS)


def _is_interrupt_turn(text: str) -> bool:
    compact = re.sub(r"[\s，,。.!！?？~～、]+", "", text or "")
    if compact in set(_INTERRUPT_HINTS):
        return True
    # The server's own reading of 「stop working」 (不要動 / 不要再操作了 / 先這樣 / 暫停操作):
    # sent at once, like 停 - not held as a sentence that might go on.
    try:
        from app.agent import interrupt_intent

        return bool(interrupt_intent.stops_work_in_flight(compact))
    except Exception:  # noqa: BLE001 - the short list above still stands
        return False


def _confidence_score(*, avg_lp: float, no_sp: float, peak: float,
                      strong: bool, cloud_ok: bool = False) -> float:
    """Map STT/acoustic signals into a user-facing confidence score."""
    if cloud_ok:
        return 0.95
    lp_score = max(0.0, min(1.0, (float(avg_lp) + 2.0) / 2.0))
    speech_score = max(0.0, min(1.0, 1.0 - float(no_sp)))
    peak_score = max(0.0, min(1.0, float(peak) / 0.08))
    score = 0.45 * lp_score + 0.4 * speech_score + 0.15 * peak_score
    if strong:
        score += 0.08
    return round(max(0.0, min(1.0, score)), 2)


class _NoCloudWhileResting:
    """Stands in for the cloud provider while 小言 rests: never available."""

    name = "none_while_resting"

    @staticmethod
    def available() -> bool:
        return False


_NO_CLOUD = _NoCloudWhileResting()


class _Speculation:
    """One early recognition: the audio up to a pause, sent before the pause was over."""

    __slots__ = ("samples", "started", "cancel", "decided", "asks_cloud", "future")

    def __init__(self, samples: int):
        self.samples = int(samples)
        self.started = time.monotonic()
        self.cancel = threading.Event()
        self.decided = threading.Event()      # set once it is known whether the cloud is asked
        self.asks_cloud = False
        self.future = None


def _ears_note(stt: dict) -> str:
    """Which recogniser's words were used and whether the two agreed - never the words.
    「換一首搖滾樂」 arrived as 「播放音樂」 and nothing told which ear had heard what
    (installed log, 2026-11-20 20:25)."""
    ears = (stt or {}).get("ears")
    chosen = str((stt or {}).get("chosen") or "")
    if not isinstance(ears, dict):
        return " chosen=%s" % chosen if chosen else ""
    gem, other = ears.get("gemini"), ears.get("other")
    if gem is None or other is None:
        agree = "one_ear"
    else:
        agree = "same" if re.sub(r"\W", "", str(gem)) == re.sub(r"\W", "", str(other)) else "differ"
    return " chosen=%s ears=%s gemini_chars=%s other_chars=%s" % (
        chosen or "?", agree, "-" if gem is None else len(str(gem)), "-" if other is None else len(str(other)))


class NativeVoice:
    _instance = None

    def __init__(self, model_dir, ca_cert, on_text, get_name, on_status, on_active=None,
                 on_standby=None, on_level=None, on_partial=None, on_uncertain=None,
                 media_playing=None, require_wake=None):
        self.media_playing = media_playing or (lambda: False)
        self._require_wake_fn = require_wake or (lambda: REQUIRE_WAKE_EACH_TURN)
        self.model_dir = model_dir
        self.ca_cert = ca_cert
        self.on_text = on_text
        self.get_name = get_name
        self.on_status = on_status
        self.on_active = on_active or (lambda b: None)
        # 進入/離開待機時通知球端(顯示在面板,讓使用者看得到「好的,待機」);entering=True 進待機
        self.on_standby = on_standby or (lambda entering: None)
        self.on_level = on_level or (lambda level: None)
        self.on_partial = on_partial or (lambda text: None)
        self.on_uncertain = on_uncertain or (lambda text, confidence, reason: None)
        self._run = False
        self._run_id = 0               # +1 per start(); a loop from an older run stops
        self._thread = None
        self._model = None
        self._model_lock = threading.Lock()
        self._model_warmup_started = False
        self._model_ready = threading.Event()
        self._stt_executors = {"dedicated": None, "cloud": None, "local": None}
        self._stt_inflight = {"dedicated": None, "cloud": None, "local": None}
        self._stt_executor_lock = threading.Lock()
        self._spec_pool = None                     # early recognitions run beside the usual lanes
        self._spec_running: list = []
        self._speculations: dict[str, _Speculation] = {}
        self._piece_spans: dict[str, float] = {}   # how long each piece's saying took
        self._pace = 1.0                           # this person's pace (speaking_pace.scale)
        self._others_until = 0.0                   # someone else was heard until then
        self._others_checked = (0.0, False)
        self._heard = ("", "", 0.0)                # (sentence, how it was heard, when) for the one being sent
        self._other_person_at = 0.0                # when a person who is not the owner was last heard
        self._talked_to_at = time.time()           # when something was last said TO 小言 (or listening began)
        self._name_said_at = 0.0                   # when the name was last said (alone or in a sentence)
        self._insisted = ("", 0.0)                 # a sentence said again after being left alone, and when
        self._aside_until = 0.0                    # the owner is talking to someone else until then
        self._aside_text = ""
        self.task_running = lambda: False          # set by the orb: is 小言 working on something?
        self._owner_closed_at = 0.0                # when the owner's last sentence was closed
        self._awake_until = 0.0
        self._standby = False          # 「待機/休息」→ 只認名字喚醒,不接續對話
        self._owner_until = 0.0        # until when the owner's turn continues (voiceprint)
        self._owner_barge = False      # the owner started talking over a reply
        self._owner_barge_gen = 0      # ...over which reply (see _speak_gen)
        self._speak_gen = 0            # +1 each time a reply ends
        self._barge_check_busy = False
        self._barge_checked_at = 0.0
        self._stt_q = None             # 辨識佇列:收音把音丟進來,背景 worker 慢慢辨識(不卡麥克風)
        self._speech_active = False    # 收音端正在收一句話(合併判斷用)
        self._pending: list[str] = []  # 已辨識、等著合併的片段(講完等一拍再送)
        self._pending_utterance_ids: list[str] = []
        self._pending_t = 0.0
        self._pending_first_t = 0.0    # 第一段進緩衝的時間(多段合併的等待上限用)
        self._last_sent_text = ""      # 上一句送出的文字(去重:同句短時間內只送一次)
        self._last_sent_key = ""
        self._last_sent_t = 0.0
        self._seen_utterance_ids: set[str] = set()
        self._seen_utterance_order = deque(maxlen=256)
        self._last_loop_t = 0.0        # 麥克風讀取迴圈最後一次有活動的時間
        self._last_submit_t = 0.0      # 最近一次收完語音送進 STT 佇列
        self._last_stt_t = 0.0         # 最近一次 STT worker 完成辨識
        self._last_rms = 0.0           # 最近一次麥克風音量(給球端診斷)
        self._last_noise = 0.0
        self._last_thresh = 0.0
        self._last_end_ratio = 0.0
        self._last_max_utter_s = MAX_UTTER_S
        self._last_confidence = None
        self._last_stt_source = ""
        self._last_cloud_reason = ""
        self._last_stt_race = {}
        self._recent_dispatches = deque(maxlen=12)
        self._last_local_text = ""
        self._stt_context_entities: deque[str] = deque(maxlen=8)
        self._unclear_count = 0
        self._last_voice_timing = {}
        self._partial_emitted_at = 0.0
        self._last_valid_partial_text = ""
        self._last_valid_partial_at = 0.0
        self._last_valid_partial_language = ""
        self._fast_wake_at = 0.0
        # Resolve custom pronunciations during listener construction. Doing the
        # first DB-backed alias lookup after speech ends adds a visible delay to
        # the first otherwise-correct utterance.
        configured_name = (self.get_name() or "").strip() or "小言"
        self._wake_alias_cache_name = configured_name
        self._wake_alias_cache: list[str] = _wake_aliases(configured_name)
        _py(configured_name)  # pre-load phonetic normalization before first speech
        self._live_stt = live_stt.LiveInputTranscriber(self._on_live_partial)
        self._pending_uncertain_text = ""
        self._pending_uncertain_t = 0.0
        self._last_level_emit_t = 0.0
        self._capture_cooldown_until = 0.0
        self._last_resume_at = 0.0
        self._resume_count = 0
        self._mic_open = False
        self._mic_open_failures = 0
        self._mic_error_kind = ""
        self._mic_device_index = None
        self._mic_device_name = ""
        self._mic_device_id = device_profile.device_id("system default input")
        self._device_profile = {}
        self._last_profile_save_t = 0.0
        self._mic_candidate_cursor = 0
        self._mic_candidate_count = 0
        self._last_mic_open_at = 0.0
        self._last_mic_failure_at = 0.0
        self._next_mic_retry_at = 0.0
        self._noise_samples = deque(maxlen=80)
        self._speech_samples = deque(maxlen=80)
        # The last ~1.2 s of the sentence being said right now (see _more_is_coming).
        self._live_frames = deque(maxlen=int(1.2 / BLOCK_S))
        self._active_reported = False   # 避免每個 audio block 都重複通知 UI
        self._log_path = os.path.join(os.path.dirname(model_dir.rstrip("/\\")), "orb_voice.log")

    @staticmethod
    def available() -> bool:
        try:
            import numpy  # noqa: F401
            import sounddevice  # noqa: F401
            if cloud_stt.available():
                return True
            from faster_whisper import WhisperModel  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False

    def _log(self, msg):
        try:
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%H:%M:%S") + "  " + msg + "\n")
        except Exception:  # noqa: BLE001
            pass

    def _set_active(self, active: bool):
        active = bool(active)
        if not active:
            self._clear_partial()
        if self._active_reported == active:
            return
        self._active_reported = active
        self.on_active(active)

    def _clear_partial(self):
        try:
            self.on_partial("")
        except Exception:  # noqa: BLE001
            pass

    def _on_live_partial(self, text: str) -> None:
        shown = voice_lexicon.normalize_stt_entities(
            _to_traditional(str(text or "").strip()))
        if not shown:
            return
        configured_name = self.get_name() or "小言"
        name_hit = _fast_wake_match(
            shown,
            configured_name,
            aliases=self._current_wake_aliases(),
        )
        if name_hit:
            # 「那天我沒來公司 所以根本不存在我叫他名字」: a PROVISIONAL subtitle that
            # looked like the name opened the 3-minute window - with no audio and no
            # voiceprint behind it, so a voice from the room could open it. Waking up
            # happens on the finished utterance, where the voiceprint has spoken.
            self._fast_wake_at = time.time()
            self.on_status("我在 · 正在聽你說")
        awake = (
            time.time() < self._awake_until
            and not self._standby
            and not self._require_wake()
        )
        # A provisional subtitle must follow the same activation rule as final
        # dispatch. Otherwise room speech appears in the panel as correct text
        # even though the command is intentionally not executable.
        if not (name_hit or awake):
            return
        # Live transcription is provisional and may auto-translate Mandarin to
        # English. Do not show an unverified English guess such as "time" while
        # the Mandarin cloud/local finalizers are still comparing results.
        language_gate = transcript_filter.mandarin_compatibility(
            shown, wake_name=self.get_name() or "小言")
        if not language_gate.get("ok"):
            self._log("live partial hidden reason=%s chars=%d" % (
                language_gate.get("reason"), len(shown)))
            return
        self._last_valid_partial_text = shown
        self._last_valid_partial_at = time.monotonic()
        self._last_valid_partial_language = str(language_gate.get("language") or "")
        self._partial_emitted_at = time.time()
        # Only a sentence that is for 小言 gets a subtitle row; the rest (room talk,
        # a video) would appear and vanish. The verified text is shown by
        # _show_heard_transcript once the sentence is accepted.
        if self._woke(shown) or (time.time() < self._awake_until and not self._require_wake()):
            self.on_partial("我聽到：" + shown)

    def _validated_partial_result(self, peak: float) -> dict:
        """Use a recently displayed, validated subtitle if final STT times out."""
        text = str(self._last_valid_partial_text or "").strip()
        age = time.monotonic() - float(self._last_valid_partial_at or 0.0)
        if not text or age < 0.0 or age > max(4.0, VALIDATED_PARTIAL_TTL_S):
            return {}
        result = {
            "ok": True,
            "text": text,
            "avg_lp": 0.0,
            "no_sp": 0.0,
            "source": "cloud:live_partial",
            "language": self._last_valid_partial_language,
            "reason": "validated_live_partial",
            "latency_s": round(age, 3),
        }
        confidence = self._stt_candidate_confidence(result, peak)
        if confidence <= 0.0:
            return {}
        result["candidate_confidence"] = confidence
        return result

    def _trusted_partial_for_turn(self, peak: float, *, awake: bool,
                                  final_result: dict | None = None) -> dict:
        """Promote a validated live subtitle when the finalizer is over-cautious.

        A partial is actionable only in an explicit conversation context: it
        contains the configured wake name or the three-minute follow-up window
        is active. It must also be substantial enough not to replace a longer
        final transcript with an early fragment.
        """
        partial = self._validated_partial_result(peak)
        if not partial:
            return {}
        text = voice_lexicon.normalize_stt_entities(
            _to_traditional(str(partial.get("text") or "").strip()))
        if not text:
            return {}
        name_hit = self._woke(text)
        if not (awake or name_hit):
            return {}
        clean = text.strip("！。，、？!,.?～ ")
        # A provisional transcript remains a candidate. It is never accepted or
        # rejected here; the sole VoiceDecision evaluates the selected candidates.
        final_text = str((final_result or {}).get("text") or "").strip()
        final_reliable = bool(
            final_text
            and self._stt_candidate_confidence(final_result or {}, peak) > 0.0
        )
        if final_reliable:
            partial_len = len(re.sub(r"\W+", "", text))
            final_len = len(re.sub(r"\W+", "", final_text))
            partial_han = len(re.findall(r"[\u3400-\u9fff]", text))
            final_han = len(re.findall(r"[\u3400-\u9fff]", final_text))
            final_latin = re.findall(r"[A-Za-z]+", final_text)
            cross_language_rewrite = (
                partial_han >= 2
                and final_han == 0
                and bool(final_latin)
            )
            if not cross_language_rewrite and partial_len < max(2, int(final_len * 0.6)):
                return {}
            if cross_language_rewrite:
                partial["prefer_over_final"] = True
        partial["text"] = text
        partial["trusted_first_pass"] = True
        return partial

    def _heard_as_path(self) -> str:
        return os.path.join(os.path.dirname(getattr(self, "_log_path", "") or ""), "voice", "name_heard_as.json")

    def _name_heard_as(self) -> list[str]:
        """What this computer's recogniser writes for the name (learnt + measured)."""
        key = ((self.get_name() or "").strip() or "小言").casefold()
        forms = {f: NAME_HEARD_AS_NEEDS for f in NAME_HEARD_AS_SEEDS.get(key, ())}
        try:
            import json

            with open(self._heard_as_path(), "r", encoding="utf-8") as fh:
                for form, n in (json.load(fh).get(key) or {}).items():
                    forms[form] = max(forms.get(form, 0), int(n))
        except Exception:  # noqa: BLE001 - nothing learnt yet
            pass
        return sorted((f for f, n in forms.items() if n >= NAME_HEARD_AS_NEEDS), key=len, reverse=True)

    def _may_be_the_name_misheard(self, text: str) -> bool:
        """Does the sentence begin with something this recogniser writes for the name,
        and go on (a command)?"""
        head = re.sub(r"^[\s，,。.!！?？、]+", "", str(text or ""))
        # ...and what follows reads like something said TO 小言. The seed form 大家 opens a
        # great many ordinary sentences (「大家好」「大家都在等」), and each one heard while
        # resting was sent to the cloud for the name check although the status says
        # 「不上傳」 (installed log 2026-11-20..25, reviewed 11-27).
        return any(head.startswith(form) and len(head) - len(form) >= 2
                   and _SAID_TO_XIAOYAN_RE.match(head[len(form):]) is not None
                   for form in self._name_heard_as())

    def _learn_how_the_name_is_heard_here(self, results: list) -> None:
        """Awake, both recognisers heard one sentence: where the cloud wrote the name
        first and this computer's wrote something else in its place, that something is
        how the name sounds to it. Counted; used from the second time."""
        try:
            local = next((str(r.get("text") or "") for r in results
                          if r.get("ok") and str(r.get("source") or "") == "local"), "")
            cloud = next((str(r.get("text") or "") for r in results
                          if r.get("ok") and str(r.get("source") or "").startswith("dedicated:")), "")
            local = voice_lexicon.normalize_stt_entities(_to_traditional(local.strip()))
            cloud = voice_lexicon.normalize_stt_entities(_to_traditional(cloud.strip()))
            if not local or not cloud or self._woke(local) or not self._woke(cloud):
                return
            rest = _strip_wake_name(cloud, self.get_name() or "小言").strip("，,。.!！?？ ")
            if len(rest) < 3 or rest == cloud:
                return                                  # the name was not CALLED first
            block = SequenceMatcher(None, local, rest, autojunk=False).find_longest_match(0, len(local), 0, len(rest))
            if block.size < max(2, len(rest) // 2) or block.b > 1:
                return                                  # not the same sentence after the name
            form = local[:block.a].strip("，,。.!！?？、 ")
            if not 1 <= len(form) <= 5:
                return
            import json

            path = self._heard_as_path()
            key = ((self.get_name() or "").strip() or "小言").casefold()
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except Exception:  # noqa: BLE001
                data = {}
            seen = data.setdefault(key, {})
            seen[form] = int(seen.get(form) or 0) + 1
            if len(seen) > 12:                          # the ones heard most are kept
                for extra in sorted(seen, key=seen.get)[:len(seen) - 12]:
                    seen.pop(extra, None)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".tmp", "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False)
            os.replace(path + ".tmp", path)
            self._log("learnt how the name is written here (form chars=%d, heard %d times)"
                      % (len(form), seen[form]))
        except Exception:  # noqa: BLE001 - learning never costs the sentence
            pass

    def _follows_the_bare_name(self) -> bool:
        """Is this said right after the name was called alone? Then it is that call's
        command."""
        return 0.0 < time.time() - float(getattr(self, "_bare_name_at", 0.0) or 0.0) <= NAME_THEN_COMMAND_MAX_S

    def _answer_the_name_unless_a_command_follows(self, line: str) -> None:
        """「我在，請說」 for a name called alone - said only once nothing more is being
        said or recognised. A command that follows is done, and nothing is said over it."""
        if NAME_THEN_COMMAND_S <= 0:
            _speak_status_with_latency(line)          # no wait asked for: said at once
            return
        token = object()
        self._greet_token = token
        heard = int(getattr(self, "_commands_heard", 0) or 0)
        began = time.time()

        def busy() -> bool:
            try:
                return bool(self._speech_active or getattr(self, "_handling", False)
                            or getattr(self, "_stt_carry", None) is not None or not self._stt_q.empty())
            except Exception:  # noqa: BLE001
                return False

        def wait() -> None:
            quiet_since = time.time()
            while time.time() - began < NAME_THEN_COMMAND_MAX_S:
                time.sleep(0.08)
                if self._greet_token is not token or self._standby:
                    return
                if int(getattr(self, "_commands_heard", 0) or 0) != heard:
                    return                              # a command followed the name
                if busy():
                    quiet_since = time.time()
                elif time.time() - quiet_since >= NAME_THEN_COMMAND_S:
                    break
            if (self._greet_token is token and not self._standby
                    and int(getattr(self, "_commands_heard", 0) or 0) == heard):
                _speak_status_with_latency(line)

        threading.Thread(target=wait, name="xiaoyan-name-answer", daemon=True).start()

    def _rest_path(self) -> str:
        return os.path.join(os.path.dirname(getattr(self, "_log_path", "") or ""), "voice", "resting.json")

    def _set_resting(self, resting: bool) -> None:
        """The one place the resting state changes. It is kept on disk, because the
        owner's 「待機」 is theirs to end - with the name, or by switching listening on -
        and not a restart's."""
        self._standby = bool(resting)
        if not getattr(self, "_log_path", ""):
            return
        path = self._rest_path()
        try:
            if resting:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write('{"resting": true, "since": %d}' % int(time.time()))
            elif os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    def _rest_was_kept(self) -> bool:
        try:
            return bool(getattr(self, "_log_path", "")) and os.path.exists(self._rest_path())
        except OSError:
            return False

    def carry_on_from(self, old) -> None:
        """This listener replaces `old` inside the same program (the watchdog found it
        dead or stuck): the conversation the owner was in goes on."""
        for field in ("_talked_to_at", "_name_said_at"):
            try:
                setattr(self, field, float(getattr(old, field, 0.0) or 0.0))
            except (TypeError, ValueError):
                pass
        self._carried = True

    def start(self, by_owner: bool = True):
        """`by_owner`: the owner switched listening on (the menu, 「打開麥克風」). Anything
        else is a start nobody made by hand - see START_GRACE_S."""
        if self._run:
            return
        first = getattr(self, "_run_id", 0) == 0
        if by_owner:
            self._talked_to_at = time.time()       # switching listening on is meaning to talk
            if getattr(self, "_standby", False) or self._rest_was_kept():
                self._set_resting(False)
                self._log("← standby (listening switched on)")
        else:
            if not getattr(self, "_carried", False) and IDLE_NAME_S > 0:
                self._talked_to_at = time.time() - max(0.0, IDLE_NAME_S - START_GRACE_S)
            if first and not getattr(self, "_standby", False) and self._rest_was_kept():
                self._standby = True
                self._awake_until = 0.0
                self._log("→ standby (kept across the restart)")
        NativeVoice._instance = self
        # stop() only asks the loop to end; a loop still loading the model or reading
        # the microphone keeps going until it next looks. Each start is a new run, and
        # a loop from an older run ends there instead of capturing alongside this one.
        self._run_id = getattr(self, "_run_id", 0) + 1
        run_id = self._run_id
        self._run = True
        self._last_loop_t = time.time()
        self._thread = threading.Thread(target=lambda: self._loop(run_id),
                                        name="orb-native-voice", daemon=True)
        self._thread.start()

    def _running(self, run_id=None) -> bool:
        """Is this run (or, with no run given, any run) still wanted?"""
        return bool(self._run and (run_id is None or run_id == getattr(self, "_run_id", 0)))

    def stop(self):
        self._run = False
        self._live_stt.stop()
        if NativeVoice._instance is self:
            NativeVoice._instance = None
        with self._stt_executor_lock:
            executors = [item for item in self._stt_executors.values() if item is not None]
            self._stt_executors = {"dedicated": None, "cloud": None, "local": None}
            self._stt_inflight = {"dedicated": None, "cloud": None, "local": None}
        for executor in executors:
            executor.shutdown(wait=False, cancel_futures=True)
        # A voiceprint recording in progress can no longer hear anything: say so,
        # instead of leaving its card waiting for clips that will never come.
        job = getattr(self, "_enroll", None)
        self._enroll = None
        if job:
            try:
                job["on_done"]({"ok": False, "reason": "voice_stopped"})
            except Exception:  # noqa: BLE001
                pass

    def is_alive(self) -> bool:
        """收聽執行緒還活著嗎(給球端看門狗判斷要不要重啟)。"""
        return bool(self._run and self._thread and self._thread.is_alive())

    def health(self, now: float | None = None) -> dict:
        """本機語音健康快照。alive 但長時間沒有 loop heartbeat 也算 stale。"""
        now = time.time() if now is None else now
        qsize = None
        try:
            qsize = self._stt_q.qsize() if self._stt_q is not None else None
        except Exception:  # noqa: BLE001
            qsize = None
        last_loop_age = (now - self._last_loop_t) if self._last_loop_t else None
        try:
            from app.voice import runtime as voice_runtime

            calibration = voice_runtime.calibration_report(
                noise_rms=list(self._noise_samples),
                speech_rms=list(self._speech_samples),
            )
        except Exception:  # noqa: BLE001
            calibration = {"ok": False, "status": "unavailable"}
        return {
            "alive": self.is_alive(),
            "last_loop_age_s": round(last_loop_age, 1) if last_loop_age is not None else None,
            "last_submit_age_s": round(now - self._last_submit_t, 1) if self._last_submit_t else None,
            "last_stt_age_s": round(now - self._last_stt_t, 1) if self._last_stt_t else None,
            "last_rms": round(float(self._last_rms or 0.0), 5),
            "noise": round(float(self._last_noise or 0.0), 5),
            "threshold": round(float(self._last_thresh or 0.0), 5),
            "speech_end_ratio": round(float(self._last_end_ratio or 0.0), 3),
            "max_utter_s": round(float(self._last_max_utter_s or 0.0), 2),
            "last_confidence": self._last_confidence,
            "last_stt_source": self._last_stt_source,
            "last_cloud_reason": self._last_cloud_reason,
            "last_stt_race": self._last_stt_race,
            "last_voice_timing": self._last_voice_timing,
            "last_fast_wake_age_s": round(now - self._fast_wake_at, 2)
            if self._fast_wake_at else None,
            "calibration": calibration,
            "queue_size": qsize,
            "stt_inflight": {
                kind: bool(fut is not None and not fut.done())
                for kind, fut in self._stt_inflight.items()
            },
            "resume_count": self._resume_count,
            "last_resume_age_s": round(now - self._last_resume_at, 1) if self._last_resume_at else None,
            "microphone": {
                "open": self._mic_open,
                "failure_count": self._mic_open_failures,
                "error_kind": self._mic_error_kind,
                "device_index": self._mic_device_index,
                "device_name": self._mic_device_name,
                "device_id": self._mic_device_id,
                "profile": dict(self._device_profile or {}),
                "last_open_age_s": round(now - self._last_mic_open_at, 1) if self._last_mic_open_at else None,
                "last_failure_age_s": round(now - self._last_mic_failure_at, 1) if self._last_mic_failure_at else None,
                "retry_in_s": round(max(0.0, self._next_mic_retry_at - now), 1)
                if self._next_mic_retry_at else 0.0,
            },
            "stale": bool(self.is_alive() and self._model is not None
                          and last_loop_age is not None and last_loop_age > 120.0),
        }

    @staticmethod
    def _mic_retry_delay(failures: int) -> float:
        """Retry quickly at first, then back off to avoid permanent log spam."""
        return min(60.0, 0.5 * (2 ** max(0, min(int(failures) - 1, 7))))

    @staticmethod
    def _classify_mic_error(exc: Exception) -> tuple[str, str]:
        detail = str(exc).lower()
        if any(token in detail for token in ("permission", "denied", "access")):
            return "permission_denied", "麥克風權限未開啟，授權後會自動重試…"
        if any(token in detail for token in ("no default", "no device", "unavailable", "not found")):
            return "device_removed", "找不到原本的麥克風，連接後會自動重試…"
        if any(token in detail for token in ("busy", "occupied", "in use", "unanticipated host")):
            return "device_busy", "麥克風被其他程式占用，等待釋放後自動重試…"
        if any(token in detail for token in ("sample rate", "invalid channel", "unsupported", "format")):
            return "unsupported_format", "麥克風格式不相容，正在改用原生格式…"
        return "open_failed", "麥克風暫時無法使用，重新連線中…"

    @staticmethod
    def _is_normal_voice_input(name: str) -> bool:
        lowered = " ".join(str(name or "").casefold().split())
        blocked = (
            "stereo mix", "stereomix", "line input", "line in", "loopback",
            "what u hear", "monitor of", "cable output", "立體聲混音", "線路輸入",
        )
        return bool(lowered) and not any(token in lowered for token in blocked)

    @staticmethod
    def _input_device_candidates(sd) -> list[tuple[object, str]]:
        """Return default input first, then every explicit input device."""
        candidates: list[tuple[object, str]] = []
        seen: set[int] = set()
        try:
            default = sd.default.device
            if isinstance(default, (tuple, list)) and default:
                idx = default[0]
                if isinstance(idx, int) and idx >= 0:
                    info = sd.query_devices(idx)
                    name = str(info.get("name") or f"input {idx}")
                    if NativeVoice._is_normal_voice_input(name):
                        candidates.append((idx, name))
                        seen.add(idx)
        except Exception:  # noqa: BLE001
            pass
        try:
            devices = sd.query_devices()
        except Exception:  # noqa: BLE001
            devices = []
        for idx, info in enumerate(devices or []):
            try:
                if int(info.get("max_input_channels") or 0) <= 0 or idx in seen:
                    continue
                name = str(info.get("name") or f"input {idx}")
                if not NativeVoice._is_normal_voice_input(name):
                    continue
                candidates.append((idx, name))
                seen.add(idx)
            except Exception:  # noqa: BLE001
                continue
        preferred = device_profile.last_successful_device_id()
        candidates.sort(
            key=lambda item: 0 if preferred and device_profile.device_id(item[1]) == preferred else 1
        )
        return candidates

    def _open_input_stream(self, sd, block: int):
        candidates = self._input_device_candidates(sd)
        self._mic_candidate_count = len(candidates)
        start = self._mic_candidate_cursor % max(1, len(candidates))
        ordered = candidates[start:] + candidates[:start]
        errors: list[str] = []
        for offset, (device, name) in enumerate(ordered):
            try:
                info = sd.query_devices(device)
                native_rate = float(info.get("default_samplerate") or 0.0)
                if native_rate <= 0:
                    native_rate = 48000.0
                channels = 1 if int(info.get("max_input_channels") or 1) >= 1 else 0
                if channels <= 0:
                    raise RuntimeError("unsupported input channel format")
                native_block = max(1, int(round(native_rate * BLOCK_S)))
                kwargs = {
                    "samplerate": native_rate,
                    "channels": channels,
                    "dtype": "float32",
                    "blocksize": native_block,
                }
                kwargs["device"] = device
                stream = sd.InputStream(**kwargs)
                stream.start()
                # Keep using a healthy microphone. Advancing here made every
                # reconnect rotate from the laptop mic to webcam/Stereo Mix.
                self._mic_candidate_cursor = (start + offset) % max(1, len(candidates))
                self._mic_device_index = device
                self._mic_device_name = name
                self._mic_device_id = device_profile.device_id(name)
                self._device_profile = device_profile.record_capture_success(
                    name, sample_rate=native_rate, channels=channels
                )
                return _ResamplingInputStream(
                    stream, native_rate=native_rate, native_channels=channels
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}: {type(exc).__name__}")
        raise RuntimeError("; ".join(errors[-4:]) or "no input candidates")

    def reset_microphone_selection(self) -> None:
        """Allow diagnostics/UI to retry selection from the preferred/default mic."""
        self._mic_candidate_cursor = 0
        self._mic_open_failures = 0
        self._next_mic_retry_at = 0.0
        self._mic_error_kind = ""

    def _advance_mic_candidate(self) -> None:
        count = max(1, int(self._mic_candidate_count or 1))
        self._mic_candidate_cursor = (int(self._mic_candidate_cursor) + 1) % count

    def _load_model(self):
        with self._model_lock:
            return self._load_model_unlocked()

    def _load_model_unlocked(self):
        if self._model is not None:
            self._model_ready.set()
            return
        if self.ca_cert and os.path.exists(self.ca_cert):
            for k in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
                os.environ.setdefault(k, self.ca_cert)
        from faster_whisper import WhisperModel
        # 執行緒數封頂 4:弱 CPU 用「全部邏輯核心」會互搶(oversubscription)反而更慢;
        # 4 條在多數家用 CPU 上最快。可用 XIAOYAN_WHISPER_THREADS 覆蓋。
        # One logical core is always left to the rest of the computer: on a 4-core
        # laptop 4 Whisper threads starved 小言's own server for 30 s after an
        # utterance (another computer's log, 2026-11-03, three restarts in an hour).
        try:
            threads = int(os.environ.get("XIAOYAN_WHISPER_THREADS", "0")) or whisper_threads()
        except ValueError:
            threads = whisper_threads()
        model_name = select_whisper_model()
        started = time.perf_counter()
        try:
            self._model = WhisperModel(model_name, device="cpu", compute_type="int8",
                                       download_root=self.model_dir, cpu_threads=threads,
                                       num_workers=1)
            # Force model initialization before microphone capture begins. The
            # first user utterance must never trigger a model download/load.
            import numpy as np
            silence = np.zeros(1600, dtype=np.float32)
            list(self._model.transcribe(silence, language="zh", beam_size=1,
                                        vad_filter=False)[0])
            mark_warmup(model=model_name, installed=True, warmed=True, reason="ready",
                        warmup_ms=(time.perf_counter() - started) * 1000.0)
            self._model_ready.set()
        except Exception as exc:
            mark_warmup(model=model_name, installed=False, warmed=False,
                        reason=type(exc).__name__,
                        warmup_ms=(time.perf_counter() - started) * 1000.0)
            raise

    def _submit_stt(self, kind: str, fn, audio):
        """Submit at most one operation per backend; never build an unbounded backlog."""
        with self._stt_executor_lock:
            current = self._stt_inflight.get(kind)
            if current is not None and not current.done():
                return None
            executor = self._stt_executors.get(kind)
            if executor is None:
                executor = futures.ThreadPoolExecutor(
                    max_workers=1,
                    thread_name_prefix=f"orb-stt-{kind}",
                )
                self._stt_executors[kind] = executor
            future = executor.submit(fn, audio)
            self._stt_inflight[kind] = future
            return future

    def _others_are_talking(self) -> bool:
        """Has someone else just been heard in the room, or is something playing? Then
        sound after a pause may be theirs, and a piece is closed as it always was rather
        than kept open for it. Looked up at most once a second (the microphone loop asks)."""
        now = time.time()
        if now < getattr(self, "_others_until", 0.0):
            return True
        cached = getattr(self, "_others_checked", (0.0, False))
        if now - cached[0] < 1.0:
            return cached[1]
        try:
            playing = bool(self.media_playing())
        except Exception:  # noqa: BLE001
            playing = False
        self._others_checked = (now, playing)
        return playing

    # ── recognising before the pause is over (SPECULATE_AFTER_S) ─────────────────
    def _hears_locally_first(self, verdict: dict) -> bool:
        """A voice the voiceprint cannot vouch for, outside a conversation, only matters
        if it says the name: the recogniser on this computer listens for it before any
        audio goes to the cloud (see _handle). The same for the owner's own voice after
        a long quiet (IDLE_NAME_S): what he says to other people stays on this computer."""
        awake = (time.time() < self._awake_until) and not self._require_wake()
        # ...and while he is known to be talking to someone else (_aside_until): those
        # sentences were each sent to the cloud before being left alone (2026-11-23).
        aside = time.time() < float(getattr(self, "_aside_until", 0.0) or 0.0)
        outside = (verdict.get("reason") == "unsure"
                   or (verdict.get("owner") is True and (self._name_needed_again() or aside)))
        return (outside and not awake and not self._pending
                and self._model is not None and not self._standby)

    def _name_needed_again(self) -> bool:
        """Has it been so long since anything was said TO 小言 that the owner's voice
        alone no longer means it?"""
        if IDLE_NAME_S <= 0:
            return False
        last = max(float(getattr(self, "_talked_to_at", 0.0) or 0.0),
                   float(getattr(self, "_name_said_at", 0.0) or 0.0))
        return time.time() - last > IDLE_NAME_S

    def _something_to_answer(self) -> bool:
        """Did 小言 say something in the last minute that a one-word answer could be for?"""
        try:
            from app.orb import cloud_stt

            said_at = float(cloud_stt._LAST_REPLY.get("at") or 0.0)
        except Exception:  # noqa: BLE001
            said_at = 0.0
        return said_at > 0 and time.time() - said_at <= ONE_WORD_ANSWER_S

    def note_talked_to(self) -> None:
        """A sentence was meant for 小言 (the orb says so when the server answered one it
        had sent on with a note): the quiet starts over."""
        self._talked_to_at = time.time()

    def _speculate(self, frames, peak: float, np):
        """Called by the microphone loop when a pause has lasted SPECULATE_AFTER_S: send
        what was said so far to be recognised now. Cheap here - one copy of the audio and
        a job handed to a thread; whether anything is sent is decided there. None when it
        is switched off, resting, enrolling, or two earlier ones are still out."""
        if (SPECULATE_AFTER_S <= 0 or SPECULATE_AFTER_S >= SILENCE_HANG_S or self._standby
                or getattr(self, "_enroll", None) or not frames):
            return None
        try:
            running = [f for f in (getattr(self, "_spec_running", None) or []) if not f.done()]
            if len(running) >= 2:
                return None
            if getattr(self, "_spec_pool", None) is None:
                self._spec_pool = futures.ThreadPoolExecutor(
                    max_workers=2, thread_name_prefix="orb-stt-early")
            audio = np.concatenate(frames)
            spec = _Speculation(len(audio))
            spec.future = self._spec_pool.submit(self._speculation_work, spec, audio, float(peak or 0.0))
            self._spec_running = running + [spec.future]
            return spec
        except Exception as exc:  # noqa: BLE001 - an optimisation never costs the sentence
            self._log("early recognition skipped: %r" % (exc,))
            return None

    def _speculation_work(self, spec: "_Speculation", audio, peak: float):
        """The early request itself: the same checks _handle makes before it lets audio
        leave the computer, then the same recogniser. None when nothing was sent."""
        try:
            try:
                from app.agent import model_availability

                # A free key's requests are counted by the minute: one thrown away at
                # each pause would be taken from the sentences that follow.
                if model_availability.is_free_key("gemini"):
                    return None
            except Exception:  # noqa: BLE001 - not knowing is not a reason to hold back
                pass
            provider = stt_registry.dedicated_provider()
            if not provider.available() or spec.cancel.is_set():
                return None
            target_peak = float((self._device_profile or {}).get("target_peak") or 0.06)
            stt_audio = _normalize_capture_level(audio, peak, target_peak)
            verdict = self._owner_verdict(stt_audio)
            if verdict.get("owner") is False or self._hears_locally_first(verdict) \
                    or spec.cancel.is_set():
                return None
            spec.asks_cloud = True
            spec.decided.set()
            return self._dedicated_transcribe_result(stt_audio, provider=provider,
                                                     cancel_event=spec.cancel, early=True)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "text": "", "avg_lp": -9.0, "no_sp": 1.0, "source": "dedicated",
                    "reason": type(exc).__name__, "latency_s": 0.0}
        finally:
            spec.decided.set()

    def _drop_speculation(self, spec, why: str = "") -> None:
        if spec is None:
            return
        spec.cancel.set()
        if why:
            self._log("early recognition dropped: %s" % why)

    def _take_speculation(self, utterance_id: str):
        try:
            return (getattr(self, "_speculations", None) or {}).pop(utterance_id, None)
        except Exception:  # noqa: BLE001
            return None

    def _speculated_future(self, spec, audio):
        """The early request's future, when it heard THIS sentence and the cloud was
        asked; None otherwise (and the request is called off)."""
        if spec is None or spec.future is None:
            return None
        longer = len(audio) - spec.samples
        usable = (not spec.cancel.is_set() and 0 <= longer <= int(SPECULATE_MATCH_SLACK_S * SR)
                  and spec.decided.wait(0.25) and spec.asks_cloud)
        if not usable:
            spec.cancel.set()
            return None
        return spec.future

    def _require_wake(self) -> bool:
        """Must this sentence call the name to count as a command?"""
        try:
            return bool(self._require_wake_fn())
        except Exception:  # noqa: BLE001
            return True

    def _hotwords(self) -> str:
        """辨識偏好詞只放喚醒名字;指令/App 熱詞會造成 Whisper 幻覺吐詞。"""
        names = " ".join(self._current_wake_aliases())
        return names.strip()

    def _current_wake_aliases(self) -> list[str]:
        """Cache configured-name aliases off the live partial hot path."""
        configured = (self.get_name() or "").strip() or "小言"
        if configured != self._wake_alias_cache_name or not self._wake_alias_cache:
            self._wake_alias_cache_name = configured
            self._wake_alias_cache = _wake_aliases(configured)
        return list(self._wake_alias_cache)

    def _woke(self, text: str) -> bool:
        """Was the configured name called?

        The name itself (and a spelling the owner taught, wake_names.pronunciations_for)
        counts anywhere as a word. A sound-alike - a built-in homophone such as 小燕,
        a same-pinyin transcription, a fuzzy Latin spelling - counts only where a name
        is called: at the start, after at most a greeting. 「幫我查一下小燕子這部劇」
        mentions a word, it does not call 小言.
        """
        configured = (self.get_name() or "").strip() or "小言"
        try:
            taught = tuple(wake_names.pronunciations_for(configured))
        except Exception:  # noqa: BLE001
            taught = ()
        if _names_anywhere(text, (configured, *taught)):
            return True
        tpy = _py(_after_leading_call(text))
        allow_fuzzy = configured.isascii()
        for nm in self._current_wake_aliases():
            name_py = _py(nm)
            if len(name_py) < 2:
                continue
            if tpy.startswith(name_py):            # 精確/同音命中(在句首)
                return True
            # Latin names are often transcribed phonetically (Friday → Fry Day).
            # Chinese names already have explicit same-sound aliases; fuzzy
            # matching them would wake on another person's name (小明 vs 小言).
            if allow_fuzzy and _fuzzy_contains(tpy[:len(name_py) + 2], name_py, 2):
                return True
        return False

    def _nothing_but_the_name(self, result: dict) -> bool:
        """Is this transcript the name and nothing else (said once or several times)?"""
        text = voice_lexicon.normalize_stt_entities(
            _to_traditional(str((result or {}).get("text") or "").strip()))
        if not text or not self._woke(text):
            return False
        left = re.sub(r"[\W_]+", "", text).casefold()
        configured = (self.get_name() or "").strip() or "小言"
        names = sorted({re.sub(r"[\W_]+", "", str(n)).casefold()
                        for n in (configured, *self._current_wake_aliases())} - {""},
                       key=len, reverse=True)
        for name in names:
            left = left.replace(name, "")
        return len(left) <= 1 or self._only_the_name(text)

    def _more_than_the_name(self, results: list, chosen: dict, peak: float) -> dict:
        """The local recogniser wrote the name alone; when the cloud heard a sentence in
        the same audio, the sentence is what was said."""
        for r in results:
            if not (str(r.get("source") or "").startswith("dedicated:") and r.get("ok")):
                continue
            if str(r.get("text") or "").strip() and not self._nothing_but_the_name(r):
                picked = self._choose_stt_result([r], peak)
                picked["provider_results"] = list(results)
                self._log("local heard the name alone; the cloud heard a sentence (chars=%d): the sentence is taken"
                          % len(str(r.get("text") or "")))
                return picked
        return chosen

    def _only_the_name(self, text: str) -> bool:
        """Is the whole utterance the name in a spelling _woke only matched loosely?

        「Fry Day」 for Friday, never taught as a pronunciation: _woke heard the name,
        _strip_wake_name could not take it off, and a voice the voiceprint vouched for
        sent 「Fry Day」 as a command instead of waking 小言.
        """
        configured = (self.get_name() or "").strip() or "小言"
        if not configured.isascii():
            return False                 # Chinese names have exact same-sound aliases
        heard = _py(_after_leading_call(text or "").strip(_NAME_EDGE))
        name_py = _py(configured)
        return (bool(heard) and len(name_py) >= 3 and len(heard) <= len(name_py) + 2
                and _fuzzy_contains(heard, name_py, 2))

    def _loop(self, run_id=None):
        import numpy as np
        import sounddevice as sd
        self._log("=== voice start ===")
        local_ready = False
        cloud_ready = stt_registry.dedicated_provider().available() or cloud_stt.available()
        self._live_stt.start()
        if cloud_ready:
            self._model_warmup_started = True
            threading.Thread(target=self._warm_local_model, name="orb-stt-warmup", daemon=True).start()
            self.on_status("雲端語音就緒")
        else:
            try:
                self.on_status("語音載入中…")
                self._load_model()
                local_ready = True
            except Exception as e:  # noqa: BLE001
                self._log("model load FAILED: %r" % (e,))
                self.on_status("語音引擎載入失敗")
                return
        # Do not start microphone capture until the selected local model is
        # installed and warmed. A first utterance must never trigger download.
        if not local_ready and not self._model_ready.is_set():
            try:
                self._load_model()
                local_ready = True
            except Exception as exc:  # noqa: BLE001
                self._log("local STT prewarm failed: %r" % (exc,))
        if not cloud_ready and not local_ready:
            self.on_status("語音引擎載入失敗")
            return

        if not self._running(run_id):
            return                       # stopped (or restarted) while the model loaded
        import queue as _queue
        self._stt_q = stt_q = _queue.Queue()
        threading.Thread(target=lambda: self._stt_worker(run_id, stt_q),
                         name="orb-stt", daemon=True).start()

        block = int(SR * BLOCK_S)
        fails = 0
        # 外層復原迴圈:放整晚後麥克風常會睡眠/驅動打嗝 → stream 出錯。以前一出錯就 break、
        # 執行緒默默死掉,再也不聽了(叫不動的根因)。改成:重開麥克風繼續聽,只有真的要停
        # (self._run=False)才結束。失敗會退避重試,不緊迴圈。
        while self._running(run_id):
            self._last_loop_t = time.time()
            try:
                stream = self._open_input_stream(sd, block)
                self._mic_open = True
                self._last_mic_open_at = time.time()
                self._next_mic_retry_at = 0.0
                self._mic_error_kind = ""
                self._log("mic opened: %s" % (self._mic_device_name or "?",))
            except Exception as e:  # noqa: BLE001
                fails += 1
                delay = self._mic_retry_delay(fails)
                self._mic_open = False
                self._mic_open_failures += 1
                self._last_mic_failure_at = time.time()
                self._next_mic_retry_at = self._last_mic_failure_at + delay
                self._mic_error_kind, status = self._classify_mic_error(e)
                if fails <= 3 or (fails & (fails - 1)) == 0:
                    self._log("mic open FAILED (%d), retry in %.1fs: %r" % (fails, delay, e))
                self.on_status(status)
                self._interruptible_sleep(delay, run_id)
                continue
            t_open = time.time()
            try:
                self._listen(stream, np, run_id)  # 持續聽;read 出錯會 raise → 外層重開
            except Exception as e:  # noqa: BLE001 — 裝置中斷 → 重開麥克風,不讓執行緒死
                self._mic_open_failures += 1
                self._last_mic_failure_at = time.time()
                self._advance_mic_candidate()
                if "silent_input_device" in str(e):
                    self._mic_error_kind = "silent_input"
                    self.on_status("麥克風收音太低，正在切換輸入裝置…")
                else:
                    self._mic_error_kind = "stream_lost"
                    self.on_status("麥克風中斷，重新連線…")
                self._log("mic stream lost: %r -> re-open" % (e,))
            finally:
                self._mic_open = False
                try:
                    stream.stop(); stream.close()
                except Exception:  # noqa: BLE001
                    pass
            if time.time() - t_open > 20:          # 撐過一段時間才斷 → 視為健康,退避歸零
                fails = 0
            else:
                fails += 1
            if self._running(run_id):
                self._interruptible_sleep(min(8.0, 1.0 + fails), run_id)
        self._log("=== voice stop ===")
        if run_id is None or run_id == getattr(self, "_run_id", 0):
            self.on_status(None)          # an older run ending says nothing about this one

    def _warm_local_model(self):
        """Preload local Whisper so cloud fallback does not block the first command."""
        self._model_warmup_started = True
        try:
            self._load_model()
            self._log("local stt warmup ok")
            if self._standby:
                self.on_status(self._standby_status())   # it can hear the name now
        except Exception as e:  # noqa: BLE001
            self._log("local stt warmup failed: %r" % (e,))

    def _interruptible_sleep(self, secs: float, run_id=None) -> None:
        end = time.time() + max(0.0, secs)
        while self._running(run_id) and time.time() < end:
            time.sleep(0.2)

    def _recover_capture_after_gap(self, gap_s: float) -> bool:
        """Reset stale transports/playback after Windows sleep or a long scheduler pause."""
        if float(gap_s or 0.0) <= 5.0:
            return False
        self._resume_count += 1
        self._last_resume_at = time.time()
        try:
            cloud_stt.reset_connection()
        except Exception:  # noqa: BLE001
            pass
        # A busy machine pauses capture for a few seconds; a sleep lasts far longer.
        # Stopping playback on a 6.3s pause cut off the reply that had just started.
        if float(gap_s) >= _SLEEP_GAP_S:
            voice_out.stop()
        self._log("system resume/audio gap %.1fs -> reset voice transports" % gap_s)
        self.on_status("系統已喚醒 · 重新連線語音…")
        return True

    def _listen(self, stream, np, run_id=None) -> None:
        """一次麥克風連線期間的持續聆聽。stream.read 出錯就往外 raise(交給 _loop 重開麥克風);
        正常返回代表 self._run 已為 False(要停了)。"""
        block = int(SR * BLOCK_S)
        floor = 0.006
        try:
            s = []
            for _ in range(int(1.0 / BLOCK_S)):
                d, _o = stream.read(block); s.append(float(np.sqrt(np.mean(d[:, 0] ** 2))))
            s.sort()
            floor = s[max(0, int(len(s) * 0.2))]      # 取低百分位:校準時的瞬間雜音不會把門檻拉高
        except Exception:  # noqa: BLE001
            pass
        # 門檻不再只於開啟麥克風時計算一次。閒置時以低四分位數追蹤安靜底噪，
        # 再用 SNR 邊界持續調整；風扇脈衝或弱人聲不會立刻被學成新底噪。
        stored_noise = float((self._device_profile or {}).get("noise_floor") or 0.0)
        # Current room audio remains authoritative; persisted device calibration
        # only stabilizes cold start after updates/restarts.
        blended_floor = (
            floor * 0.75 + stored_noise * 0.25
            if stored_noise > 0 else floor
        )
        noise = max(1e-4, blended_floor)               # 持續更新的環境噪音估計
        noise_window = deque(maxlen=max(40, int(3.0 / BLOCK_S)))
        noise_window.extend(s)
        thresh = _thresh_for_noise(noise)
        self._log("calibrated floor=%.5f noise=%.5f thresh=%.5f" % (floor, noise, thresh))
        self._last_noise = noise
        self._last_thresh = thresh

        self.on_status(self._idle_status())
        buf, speaking, silence, speech_len, peak = [], False, 0.0, 0.0, 0.0
        weak_onset = 0.0
        live_token = 0
        early, early_tried = None, 0      # the early recognition of the piece being said
        back, back_peak, back_from = 0.0, 0.0, None   # sound since the pause began
        lead = 0                          # blocks of quiet at the head of the piece (the pre-roll)
        level_sum, level_n = 0.0, 0       # the piece's speech blocks: their average level
        pauses = 0.0                      # pauses taken inside the piece (not part of the saying)
        self._refresh_pace()
        preroll = deque(maxlen=max(1, int(PREROLL_S / BLOCK_S)))   # 開口前的音緩衝(不漏字頭)
        barge = 0.0
        barge_t0 = 0.0
        barge_frames: list = []            # what the owner said while interrupting
        barge_quiet = 0.0                  # how long the room has been quiet since
        tts_echo_levels = deque(maxlen=max(8, int(0.9 / BLOCK_S)))
        last = time.time()
        was_speaking = False
        last_tts_t = 0.0
        prev_win = False
        last_capture_monotonic = time.monotonic()
        last_input_signal_t = time.time()
        while self._running(run_id):
            d, _o = stream.read(block)                # 出錯 → raise → _loop 重開(不再靜默 break)
            capture_monotonic = time.monotonic()
            capture_gap = capture_monotonic - last_capture_monotonic
            last_capture_monotonic = capture_monotonic
            if self._recover_capture_after_gap(capture_gap):
                buf, speaking, silence, speech_len, peak = [], False, 0.0, 0.0, 0.0
                weak_onset = 0.0
                preroll.clear()
                self._speech_active = False
                self._set_active(False)
                continue
            self._last_loop_t = time.time()
            mono = d[:, 0]
            rms = float(np.sqrt(np.mean(mono ** 2)))
            now = time.time()
            if rms > 0.00015:
                last_input_signal_t = now
            elif not speaking and (now - last_input_signal_t) > 25.0:
                raise RuntimeError("silent_input_device")
            self._last_rms = rms
            self._last_noise = noise
            self._last_thresh = thresh
            # This person's pace (speaking_pace): how long a pause closes a sentence, how
            # soon a returning voice is still the same sentence, when the early request
            # leaves - shorter for a quick talker, longer for a slow one.
            pace = float(getattr(self, "_pace", 1.0) or 1.0)
            hang_s = ENROLL_HANG_S if getattr(self, "_enroll", None) else SILENCE_HANG_S * pace
            if not speaking:
                back, back_peak, back_from = 0.0, 0.0, None
                if early is not None or early_tried:
                    # The piece was thrown away (小言's own voice, an echo, a gap in the
                    # capture) rather than closed: its early request goes with it.
                    self._drop_speculation(early)
                    early, early_tried = None, 0
            end_ratio = _speech_end_ratio(noise, peak)
            max_utter_s = _max_utter_for(noise, peak)
            self._last_end_ratio = end_ratio
            self._last_max_utter_s = max_utter_s
            if now - self._last_level_emit_t >= 0.08:
                level = 0.0
                # Resting, the ball does not move with the room's sound: it looked like
                # listening (owner 2026-11-27: 「待命狀態下我沒叫他 他會收音」).
                if thresh > 0 and not self._standby:
                    level = max(0.0, min(1.0, (rms - thresh * 0.45) / max(thresh * 2.2, 0.001)))
                try:
                    self.on_level(round(level, 3))
                except Exception:  # noqa: BLE001
                    pass
                self._last_level_emit_t = now
            sp = voice_out.is_speaking()
            if was_speaking and not sp:
                # The reply is over. What was collected over it, and a voiceprint
                # verdict still on its way about it, belonged to that reply: left
                # alone, they stopped the NEXT reply on its first silent frame and
                # sent the old interruption again as a new command.
                self._reply_ended()
                barge, barge_frames, barge_quiet = 0.0, [], 0.0
            if was_speaking and not sp and not self._standby and not self._require_wake():
                # 小言剛講完 → 從「現在」起算對話窗,你接著講不必再叫名字
                self._awake_until = now + FOLLOWUP_S
            was_speaking = sp
            in_win = (now < self._awake_until) and not self._standby
            if in_win != prev_win and not sp:     # 對話窗開/關 → 更新狀態提示
                self.on_status("對話中 · 直接講就好" if in_win else "聆聽中 · 先叫我名字")
                prev_win = in_win
            barge_thresh = max(0.05, thresh * 3.5)    # 隨自適應門檻連動
            if sp:                                # 小言講話中:偵測「明顯插話」就打斷它、改聽你
                last_tts_t = now
                echo_baseline = (
                    sorted(tts_echo_levels)[len(tts_echo_levels) // 2]
                    if tts_echo_levels else 0.0
                )
                onset_threshold = max(barge_thresh, echo_baseline * 1.8)
                human_onset = _looks_like_human_voice_onset(
                    mono, np, rms=rms, threshold=onset_threshold
                )
                # 「我在講話 他不會停下來聽我講」: a loud reply raised the bar above the
                # owner's own voice, so nothing counted as an interruption. Softer
                # speech is collected and the voiceprint decides: the owner's voice
                # stops the reply, its own echo and the room do not.
                soft_threshold = max(thresh * 2.0, echo_baseline * 1.15)
                if rms > soft_threshold:
                    barge_quiet = 0.0
                    if not barge_frames:
                        barge_t0 = now             # when the sound over the reply began
                if not human_onset and rms > soft_threshold:
                    barge_frames.append(mono.copy())
                    self._maybe_owner_interrupting(barge_frames, np)
                if self._owner_barge_now():
                    self._owner_barge = False
                    self._log("BARGE-IN (owner voice, rms=%.3f, score=%s, %.2fs after the voice began) → 打斷"
                              % (rms, getattr(self, "_owner_barge_score", None), now - barge_t0))
                    voice_out.stop(suppress_echo_tail=False)
                    buf = list(barge_frames)
                    lead = 0
                    barge_frames = []
                    speaking, silence = True, 0.0
                    speech_len = len(buf) * BLOCK_S
                    peak = rms
                    weak_onset = 0.0
                    barge = 0.0
                    last_tts_t = 0.0
                    self._speech_active = True
                    self._set_active(True)
                    continue
                if human_onset:
                    barge += BLOCK_S
                    barge_frames.append(mono.copy())
                    # A normal speaking voice crosses the loud bar only on some
                    # syllables: the voiceprint looks at these frames too, instead of
                    # waiting until enough loud ones have added up.
                    self._maybe_owner_interrupting(barge_frames, np)
                    if barge >= BARGE_ONSET_S:
                        self._log("BARGE-IN (rms=%.3f, %.2fs after the voice began) → 打斷"
                                  % (rms, now - barge_t0))
                        voice_out.stop(suppress_echo_tail=False)
                        # The interruption is the start of a sentence: keep it and go
                        # on recording, instead of dropping what was said so far.
                        buf = list(barge_frames)
                        lead = 0
                        barge_frames = []
                        speaking, silence = True, 0.0
                        speech_len, peak = barge, rms
                        weak_onset = 0.0
                        barge = 0.0
                        last_tts_t = 0.0
                        self._speech_active = True
                        self._set_active(True)
                        continue
                elif rms <= soft_threshold:
                    # 「他在說話時候 我有新指令 他應該停下來聽」: a 30 ms dip between two
                    # syllables emptied the collected speech, so it never reached the
                    # second of voice the voiceprint needs. Only a real pause ends it.
                    barge_quiet += BLOCK_S
                    if barge_quiet >= BARGE_GAP_S:
                        barge = 0.0
                        barge_frames = []
                    tts_echo_levels.append(rms)
                buf, speaking, silence, speech_len, peak = [], False, 0.0, 0.0, 0.0
                weak_onset = 0.0
                self._speech_active = False
                if not self._pending:
                    self._set_active(False)
                continue
            if voice_out.echo_guard_active() or (
                    last_tts_t and (now - last_tts_t) < TTS_ECHO_COOLDOWN_S):
                # SAPI/喇叭尾音常在 voice_out.is_speaking() 變 False 後仍進麥克風。
                # 不隔離會在喚醒窗內把小言自己的回答辨識成下一個使用者指令。
                buf, speaking, silence, speech_len, peak = [], False, 0.0, 0.0, 0.0
                weak_onset = 0.0
                self._speech_active = False
                if not self._pending:
                    self._set_active(False)
                continue
            if now < self._capture_cooldown_until and not speaking:
                # We just cut and submitted one utterance. Ignore the very short
                # tail immediately after it so keyboard/cup/fan sounds do not
                # become a second "unclear speech" capture. Nothing starts here - but
                # what is heard is kept as the lead of whatever starts next: thrown
                # away, a speaker who went on after a long pause lost the first
                # syllable of the rest.
                preroll.append(mono.copy())
                weak_onset = 0.0
                self._speech_active = False
                if not self._pending:
                    self._set_active(False)
                continue
            tts_echo_levels.clear()
            if live_token and self._standby:
                # Rest began mid-sentence: stop streaming it. Resting, no audio
                # leaves this computer (the status says so).
                self._live_stt.finish(live_token)
                live_token = 0
            if time.time() - last > 5:
                self._log("level rms=%.5f noise=%.5f thresh=%.5f end_ratio=%.2f max_utter=%.1f"
                          % (rms, noise, thresh, end_ratio, max_utter_s))
                last = time.time()
            tail_noise = _should_hold_speech_tail(
                rms=rms, thresh=thresh, peak=peak, silence=silence, speech_len=speech_len)
            weak_thresh = _weak_speech_threshold(noise, thresh)
            if not speaking:
                weak_onset = weak_onset + BLOCK_S if rms > weak_thresh else 0.0
            speech_started = _speech_start_detected(
                rms=rms,
                noise=noise,
                threshold=thresh,
                weak_onset_s=weak_onset,
            )
            if speech_started and not tail_noise:
                if not speaking:
                    buf = list(preroll)          # 開口:帶入開口前的緩衝,不漏字頭
                    lead = len(buf)
                    level_sum, level_n, pauses = 0.0, 0, 0.0
                    self._partial_emitted_at = 0.0
                    self._last_valid_partial_text = ""
                    self._last_valid_partial_at = 0.0
                    self._last_valid_partial_language = ""
                    # 「休息中 · 只聽名字，不上傳」: live transcription streams the room
                    # to the cloud as it is spoken, so resting it never starts.
                    live_token = (self._live_stt.begin()
                                  if self._live_stt.enabled and not self._standby else 0)
                    if live_token and buf:
                        live_audio = np.concatenate(buf)
                        pcm16 = (np.clip(live_audio, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
                        self._live_stt.push(live_token, pcm16)
                    if not self._standby:
                        self._set_active(True)   # 使用者一開口,球立刻脈動,不用等 STT 完成
                        self.on_status("聆聽中…")
                    weak_onset = 0.0
                    self._live_frames.clear()
                buf.append(mono.copy()); speaking = True; silence = 0.0
                self._live_frames.append(buf[-1])
                if live_token:
                    pcm16 = (np.clip(mono, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
                    self._live_stt.push(live_token, pcm16)
                self._speech_active = True       # 你正在講 → 合併窗先別送出
                speech_len += BLOCK_S; peak = max(peak, rms)
                level_sum += rms; level_n += 1
                if early is not None:
                    # Speech again: whatever left during a pause is not this piece.
                    self._drop_speculation(early, "the sentence went on")
                    early = None
                self._speech_samples.append(rms)
            elif speaking:
                buf.append(mono.copy())
                self._live_frames.append(buf[-1])
                if live_token:
                    pcm16 = (np.clip(mono, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
                    self._live_stt.push(live_token, pcm16)
                self._speech_samples.append(rms)
                # 遲滯:一般麥克風低於 thresh×0.65 才算停頓；筆電底噪/低增益情境會自動提高
                # 到 0.76~0.84，避免風扇/回音尾音卡住 VAD，讓整段拖到 hard max 才送 STT。
                below_tail_threshold = tail_noise or rms < thresh * end_ratio
                tail_locked = _should_hold_speech_tail(
                    rms=rms,
                    thresh=thresh,
                    peak=peak,
                    silence=silence,
                    speech_len=speech_len,
                )
                if below_tail_threshold or tail_locked:
                    silence += BLOCK_S
                    # Sound since the pause began: how long it has lasted, how loud it
                    # got, and where in the piece it started.
                    if rms >= thresh:
                        if back_from is None:
                            back_from = len(buf) - 1
                        back += BLOCK_S
                        back_peak = max(back_peak, rms)
                    else:
                        back, back_peak, back_from = 0.0, 0.0, None
                    if early is not None and rms >= thresh * end_ratio:
                        # Sound after the early request left - anything the pause itself
                        # would not count as quiet, a soft last word included: what was
                        # sent is not the whole of this piece.
                        self._drop_speculation(early, "sound after the pause began")
                        early = None
                    # Someone who talks on and on reaches the limit on a piece's length,
                    # where it is cut wherever the speaker happens to be. Close to that
                    # limit the piece takes the next pause instead of talking through it.
                    nearly_full = speech_len >= max_utter_s * LONG_PIECE_SHARE
                    if _speech_came_back(back_s=back, back_peak=back_peak,
                                         level=level_sum / max(1, level_n)) \
                            and not nearly_full and not self._others_are_talking():
                        # The gap was one inside the sentence (between words, before a
                        # stop, a breath): it goes on as one piece.
                        if silence - back >= PAUSE_S:
                            pauses += silence - back
                        silence = 0.0
                        speech_len += back
                        peak = max(peak, back_peak)
                        back, back_peak, back_from = 0.0, 0.0, None
                    elif (early is None and early_tried < SPECULATE_MAX_PER_UTTERANCE
                            and SPECULATE_AFTER_S * pace <= silence < hang_s
                            and speech_len >= SPECULATE_MIN_SPEECH_S and rms < thresh * end_ratio):
                        early = self._speculate(buf, peak, np)
                        early_tried += 1
                    # Sound that came back just as the pause ran out gets the moment it
                    # needs to show whether it is the sentence going on.
                    deciding = (0.0 < back < REOPEN_SOUND_S and not nearly_full
                                and not self._others_are_talking())
                    # While a voiceprint line is read, a comma's pause is not its end.
                    if silence >= hang_s and not deciding:
                        carried = None
                        # From the first sound to the last, without the pauses taken on
                        # the way: what the saying itself took. And when it began.
                        span = (len(buf) - lead) * BLOCK_S - silence - pauses
                        began = now - (len(buf) - lead) * BLOCK_S
                        if back >= REOPEN_SOUND_S and back_from and not self._others_are_talking():
                            # Sound is back and still going as the piece closes - too
                            # soft to have been taken as the same sentence. It is the
                            # start of what comes next: the piece ends where the quiet
                            # ended and the next one begins with that sound. Cut where
                            # the piece's time ran out, the word being said was split
                            # in two.
                            carried = (buf[max(0, back_from - 2):], back, back_peak)
                            buf = buf[:back_from]
                        submitted = False
                        if speech_len >= MIN_SPEECH_S:
                            self._submit(np.concatenate(buf), speech_len, peak, live_token,
                                         early=early, span=span, began=began)
                            submitted = True
                        else:
                            self._drop_speculation(early)
                        buf, speaking, silence, speech_len, peak = [], False, 0.0, 0.0, 0.0
                        weak_onset = 0.0
                        live_token = 0
                        early, early_tried = None, 0
                        back, back_peak, back_from = 0.0, 0.0, None
                        self._speech_active = False
                        # What the pre-roll still holds is from before the piece that
                        # just closed: it is not the lead of what comes next.
                        preroll.clear()
                        if carried is not None:
                            buf, speech_len, peak = list(carried[0]), carried[1], carried[2]
                            lead = min(2, len(buf))
                            level_sum, level_n, pauses = carried[2], 1, 0.0
                            speaking = True
                            self._speech_active = True
                            self._live_frames.clear()
                            self._live_frames.extend(buf)
                        elif not submitted and not self._pending:
                            self._set_active(False)
                else:
                    silence = 0.0
                    back, back_peak, back_from = 0.0, 0.0, None
                    if early is not None:
                        self._drop_speculation(early, "the sentence went on")
                        early = None
            else:
                preroll.append(mono.copy())      # 閒置:持續記錄,當下次開口的字頭緩衝
                # Only feed plausible quiet frames to the lower-quartile floor.
                # A weak voice just below the regular threshold must not raise
                # its own threshold on the next frame.
                if rms <= max(noise * 1.45, noise + 0.002):
                    noise_window.append(rms)
                noise = _robust_noise_floor(noise_window, noise)
                thresh = _thresh_for_noise(noise)
                self._noise_samples.append(rms)
            if speech_len >= max_utter_s and buf:
                self._drop_speculation(early)       # cut at the limit, not at a pause
                self._submit(np.concatenate(buf), speech_len, peak, live_token)
                preroll.clear()
                buf, speaking, silence, speech_len, peak = [], False, 0.0, 0.0, 0.0
                weak_onset = 0.0
                live_token = 0
                early, early_tried = None, 0
                self._speech_active = False

    def _refresh_pace(self) -> None:
        """Read this person's pace (see the microphone loop); 1.0 when it cannot be read."""
        try:
            from app.voice import speaking_pace

            self._pace = float(speaking_pace.scale())
        except Exception:  # noqa: BLE001 - listening goes on at the usual pace
            self._pace = 1.0

    def _learn_pace(self, utterance_id: str, text: str, verdict: dict, addressed: bool,
                    closed_at: float = 0.0) -> None:
        """A sentence heard clearly and meant for 小言, from the owner (or from whoever
        talks to it, where no voiceprint was recorded): how fast it was said teaches the
        waits, and so does whether it began right after the owner's last one was closed -
        which means that one was closed too soon. Decided here, where it is known whose
        sentence it was: in the microphone loop a click or another voice counted as the
        owner going on. A voice the voiceprint is unsure of teaches nothing."""
        span, began, went_on = (getattr(self, "_piece_spans", None) or {}).pop(
            utterance_id, (0.0, 0.0, False))
        if not addressed or self._standby or getattr(self, "_enroll", None):
            return
        if verdict.get("owner") is not True and verdict.get("reason") == "unsure":
            return
        last = float(getattr(self, "_owner_closed_at", 0.0) or 0.0)
        cut_short = went_on or bool(began and last and _went_straight_on(began, last))
        self._owner_closed_at = float(closed_at or 0.0)
        try:
            from app.voice import speaking_pace

            if cut_short:
                speaking_pace.note_cut_short()
            else:
                speaking_pace.note_clean()
            if span:
                speaking_pace.note_sentence(text, span)
            self._pace = float(speaking_pace.scale())
        except Exception:  # noqa: BLE001 - learning never costs the sentence
            pass

    def note_sent_too_soon(self) -> None:
        """The orb joined what was just said onto a sentence it had already sent (the
        owner paused to think and went on): that sentence left too soon. The waits for
        this person grow a step (the closing pause, and the quiet before a sentence is
        sent); every sentence that ends where it was closed eases them back."""
        try:
            from app.voice import speaking_pace

            speaking_pace.note_cut_short()
            self._pace = float(speaking_pace.scale())
            self._log("sent too soon: the owner went on - waits are now x%.2f" % self._pace)
        except Exception:  # noqa: BLE001 - learning never costs the sentence
            pass

    def _submit(self, audio, dur, peak, live_token: int = 0, early=None, span: float = 0.0,
                began: float = 0.0):
        """收音端:一講完就立刻回饋(球脈動+聽到了),再把辨識丟給背景 worker。
        關鍵:辨識不在收音執行緒跑 → 慢辨識(機器忙時 15~40s)不會卡住麥克風,
        你後面講的還是收得到(解決『有聽到但沒反應/漏掉指令』)。"""
        if not self._standby:            # 待機中對環境音完全靜默:不脈動、不顯示「聽到了」
            # No chat row here: most captures (a TV, someone else, a sentence
            # without the name) are dropped, and a row that appears and vanishes
            # for each one made the conversation jump. The orb pulses instead.
            self._set_active(True)
            self.on_status("聽到了…")
        self._last_submit_t = time.time()
        if self._last_submit_t - self._last_profile_save_t >= 15.0:
            try:
                from app.voice import runtime as voice_runtime

                calibration = voice_runtime.calibration_report(
                    noise_rms=list(self._noise_samples),
                    speech_rms=list(self._speech_samples),
                )
                if calibration.get("noise_floor") and calibration.get("speech_level"):
                    device_profile.defer_calibration(
                        self._mic_device_name or "system default input",
                        noise_floor=float(calibration["noise_floor"]),
                        speech_level=float(calibration["speech_level"]),
                    )
                    self._last_profile_save_t = self._last_submit_t
            except Exception as exc:  # noqa: BLE001
                self._log("device calibration save skipped: %r" % (exc,))
        if live_token:
            self._live_stt.finish(live_token)
        self._capture_cooldown_until = self._last_submit_t + max(0.0, VOICE_POST_SUBMIT_COOLDOWN_S)
        q = self._stt_q
        if q is None:
            self._drop_speculation(early)
            self._set_active(False)
            return
        try:
            while q.qsize() >= 2:      # 只留最新的;積壓的舊音(多半是環境雜音)丟掉,不排隊拖時間
                q.get_nowait()
        except Exception:  # noqa: BLE001
            pass
        try:
            utterance_id = uuid.uuid4().hex
            target_peak = float((self._device_profile or {}).get("target_peak") or 0.06)
            stt_audio = _normalize_capture_level(audio, peak, target_peak)
            if early is not None:
                # The request that left during the pause belongs to this sentence; the
                # worker picks it up by the sentence's id. Only the last few are kept.
                kept = getattr(self, "_speculations", None)
                if kept is None:
                    kept = self._speculations = {}
                for old in list(kept)[:-3]:
                    self._drop_speculation(kept.pop(old, None))
                kept[utterance_id] = early
            if span and span > 0:
                # How long the saying took and when it began, for this person's pace
                # (see _learn_pace).
                spans = getattr(self, "_piece_spans", None)
                if spans is None:
                    spans = self._piece_spans = {}
                for old in list(spans)[:-7]:
                    spans.pop(old, None)
                spans[utterance_id] = (float(span), float(began or 0.0), False)
            q.put_nowait((stt_audio, dur, peak, self._last_submit_t, live_token,
                          utterance_id))
        except Exception:  # noqa: BLE001
            self._drop_speculation(early)

    # Fragments queued this close together are one person still talking.
    STT_JOIN_GAP_S = 4.0
    STT_JOIN_MAX_AUDIO_S = 12.0

    def _join_queued_fragments(self, item, q):
        """Transcribe fragments that are already waiting together, in one call.

        A pause mid-sentence splits it, and each piece waited for the one before it
        to be transcribed: the third piece of one sentence sat in the queue 1.4 s, a
        second 1.7 s, before its own ~2 s transcription began. Pieces already in the
        queue are joined (a short silence between them) and transcribed once. A piece
        that is clearly not the owner's voice is left out, as _handle would drop it.
        """
        carry = None
        if getattr(self, "_enroll", None) or not isinstance(item, tuple) or len(item) != 6:
            return item, carry
        try:
            import numpy as np
        except Exception:  # noqa: BLE001
            return item, carry
        parts = [item]
        while True:
            try:
                nxt = q.get_nowait()
            except Exception:  # noqa: BLE001 - empty
                break
            last = parts[-1]
            fits = (isinstance(nxt, tuple) and len(nxt) == 6
                    and isinstance(nxt[0], np.ndarray) and isinstance(last[0], np.ndarray)
                    and float(nxt[3] or 0) - float(last[3] or 0) <= self.STT_JOIN_GAP_S
                    and sum(_audio_seconds(p[0]) for p in parts) + _audio_seconds(nxt[0])
                    <= self.STT_JOIN_MAX_AUDIO_S)
            if not fits:
                carry = nxt
                break
            parts.append(nxt)
        if len(parts) == 1:
            return item, carry
        # Several pieces heard as one: no single piece's length is the sentence's. Whether
        # the speaker went straight on after one of them was closed is still known.
        spans = getattr(self, "_piece_spans", None)
        if spans is None:
            spans = self._piece_spans = {}
        went_on = False
        for before, piece in zip(parts, parts[1:]):
            began = (spans.get(piece[5]) or (0.0, 0.0, False))[1]
            went_on = went_on or bool(began and _went_straight_on(began, float(before[3] or 0.0)))
        for p in parts:
            spans.pop(p[5], None)
        if went_on:
            spans[parts[0][5]] = (0.0, 0.0, True)
        kept = [p for p in parts if self._owner_verdict(p[0]).get("owner") is not False]
        if len(kept) <= 1:
            return (kept[0] if kept else item), carry
        gap = np.zeros(int(SR * 0.25), dtype=kept[0][0].dtype)
        audio = np.concatenate([x for p in kept for x in (p[0], gap)][:-1])
        self._log("joined %d queued fragments audio=%.2f" % (len(kept), _audio_seconds(audio)))
        joined = (audio, sum(float(p[1] or 0) for p in kept), max(float(p[2] or 0) for p in kept),
                  kept[-1][3], 0, kept[0][5])
        return joined, carry

    def _stt_worker(self, run_id=None, q=None):
        import queue as _queue
        queue_ = q if q is not None else self._stt_q
        # A piece taken off the queue that did not belong to the joined sentence waits
        # here for its own turn; _maybe_dispatch_pending counts it as still queued.
        self._stt_carry = None
        while self._running(run_id):
            try:
                if self._stt_carry is not None:
                    item, self._stt_carry = self._stt_carry, None
                else:
                    item = queue_.get(timeout=0.25)
            except _queue.Empty:
                self._maybe_dispatch_pending()   # 安靜了一拍 → 把合併好的整句送出
                continue
            except Exception:  # noqa: BLE001
                continue
            try:
                item, self._stt_carry = self._join_queued_fragments(item, queue_)
            except Exception as e:  # noqa: BLE001 - joining is an optimisation only
                self._log("fragment join skipped: %r" % (e,))
            try:
                self._handling = True
                self._handle(*item)
            except Exception as e:  # noqa: BLE001 — 一句辨識出錯不能弄死 worker
                self._log("stt worker error: %r" % (e,))
                self._set_active(False)
                self.on_status("聆聽中 · 語音辨識暫時失敗，請再說一次")
                latency_metrics.record_recognition(
                    success=False,
                    timing=self._last_voice_timing,
                    race=self._last_stt_race,
                    source=self._last_stt_source,
                    reason=type(e).__name__,
                    capture_mode="physical_mic",
                    device_id=self._mic_device_id,
                )
            finally:
                self._handling = False
            self._maybe_dispatch_pending()

    def _maybe_dispatch_pending(self):
        """合併送出:你講完一句後,等 MERGE_QUIET_S 看你是否接著講(自然停頓/補條件)。
        還在講、或還有音在辨識佇列 → 繼續等;真的安靜了才把片段合成一句送給大腦。
        這樣「我要你幫我查楊梅實價登錄…(停頓)…我要大樓的」是一個指令,不是兩次插話。"""
        if not self._pending:
            return
        text = transcript_filter.collapse_repeated_command_clauses(_join_pieces(self._pending))
        still_talking = (self._speech_active
                         or getattr(self, "_stt_carry", None) is not None
                         or (self._stt_q is not None and not self._stt_q.empty()))
        # Music or a video keeps the microphone 「talking」: the wait for quiet never
        # ended and a held command was sent a minute later. Past the merge limit it
        # goes, sound or not.
        waited = time.time() - self._pending_first_t
        if still_talking and waited < _merge_max_for(text) + 1.0:
            return                       # 你還在講/還有話沒辨識完 → 先不送
        if still_talking and waited < OWNER_STILL_TALKING_MAX_S and self._the_owner_is_still_talking():
            if not getattr(self, "_held_for_owner_logged", False):
                self._held_for_owner_logged = True
                self._log("held: the owner is still saying the rest (chars=%d)" % len(text))
            return                       # the owner himself is still talking: his sentence is not over
        self._held_for_owner_logged = False
        # Someone whose sentences keep being sent before they are over (speaking_pace's
        # stretch) is waited for a little longer here too; nobody is waited for less.
        if time.time() - self._pending_t < _merge_quiet_for(text) * max(1.0, float(getattr(self, "_pace", 1.0) or 1.0)):
            return
        # 句尾像「…然後 / …幫我」→ 還在講同一串多段指令 → 先別送,繼續等後面那段(有上限)。
        # 讓「開啟X,然後開啟Y」合成一句一次送出 → 一個任務,不會被切成兩段互相打斷。
        # 「幫我把今天的股票狀況」 opens a 把 clause with no verb yet: it is as unfinished
        # as a sentence ending on 然後, and it was sent 0.65 s after the pause.
        if (_unfinished_sentence(text)
                and (time.time() - self._pending_first_t) < max(_merge_max_for(text), UNFINISHED_MERGE_MAX_S)):
            return
        self._pending = []
        utterance_id = self._pending_utterance_ids[0] if self._pending_utterance_ids else ""
        self._pending_utterance_ids = []
        self._dispatch_text(text, "merged", utterance_id=utterance_id)

    # How much of the sentence still being said the voiceprint needs to say whose it is.
    MORE_COMING_CHECK_S = 0.4

    def _the_owner_is_still_talking(self) -> bool:
        """For the longer wait of a held piece: is it the OWNER whose sentence is not
        over - a piece of it still being recognised, or his voice in what is being said
        right now? Sound with too little of it to tell whose says nothing here (a test
        that stands in for music with a busy microphone and no sound caught that)."""
        try:
            if getattr(self, "media_playing", lambda: False)():
                return False
        except Exception:  # noqa: BLE001 - unknown: go on to what the microphone says
            pass
        queued = getattr(self, "_stt_q", None)
        if getattr(self, "_stt_carry", None) is not None or (queued is not None and not queued.empty()):
            return True
        if not getattr(self, "_speech_active", False):
            return False
        frames = list(getattr(self, "_live_frames", None) or ())
        if len(frames) * BLOCK_S < self.MORE_COMING_CHECK_S:
            return False
        import numpy as np

        return self._owner_verdict(np.concatenate(frames)).get("owner") is not False

    def _more_is_coming(self) -> bool:
        """Is the owner still talking while this piece was being recognised?

        A pause of 0.45 s ends a piece and recognising it takes a second or two. By
        then the owner was often saying the rest (「…，我只」 / 「要電梯大樓」): the first
        half went to work alone, 小言 began to answer, and the second half was dropped
        as a scrap heard over its own voice (installed log, 2026-11-10). The piece is
        held instead and goes out with what follows - `_maybe_dispatch_pending` bounds
        the wait. Music keeps the microphone busy and so does someone else in the room:
        neither holds a sentence back.
        """
        try:
            if getattr(self, "media_playing", lambda: False)():
                return False
        except Exception:  # noqa: BLE001 - unknown: go on to what the microphone says
            pass
        queued = getattr(self, "_stt_q", None)
        if getattr(self, "_stt_carry", None) is not None or (queued is not None and not queued.empty()):
            return True
        if not getattr(self, "_speech_active", False):
            return False
        frames = list(getattr(self, "_live_frames", None) or ())
        if len(frames) * BLOCK_S < self.MORE_COMING_CHECK_S:
            return True                       # only just begun: too little to tell whose
        import numpy as np

        return self._owner_verdict(np.concatenate(frames)).get("owner") is not False

    # ---- said to someone else in the room -------------------------------------------
    # The owner's voice needs no name, so a phone call taken on the speaker was answered
    # sentence by sentence, out loud (installed log, 2026-11-10 17:28). The orb cannot
    # know what a sentence means; it knows the situation: no name was said and someone
    # else was heard a moment ago. Such a sentence is sent on WITH that note, the server
    # reads whether it was meant for 小言 (app/agent/addressed.py), and when it was not,
    # the owner's voice needs the name while that conversation goes on.

    def _note_other_person(self) -> None:
        """A voice that is not the owner's was just heard - and it is a person's: not
        小言's own voice coming back through the speakers, and not a video or a song
        (those are not somebody the owner talks TO). A phone on the speaker is neither."""
        try:
            if _own_voice_active():
                return
        except Exception:  # noqa: BLE001 - when in doubt it is a person
            pass
        now = time.time()
        if now < float(getattr(self, "_aside_until", 0.0) or 0.0):
            # The owner is known to be talking to someone else: every other voice keeps
            # that going, music playing or not. Only his own sentences renewed the wait,
            # so while a colleague did most of the talking it ran out after 60 s and 13
            # sentences of the talk were sent, eight answered (installed log, 2026-11-20
            # 19:19-19:22, a song playing - which also kept those voices from counting).
            self._aside_until = now + ASIDE_S
        try:
            if self._others_are_talking_media():
                return
        except Exception:  # noqa: BLE001
            pass
        self._other_person_at = now

    def _others_are_talking_media(self) -> bool:
        """Is this computer playing something (looked up at most once a second)?"""
        now = time.time()
        cached = getattr(self, "_others_checked", (0.0, False))
        if now - cached[0] < 1.0:
            return cached[1]
        try:
            playing = bool(self.media_playing())
        except Exception:  # noqa: BLE001
            playing = False
        self._others_checked = (now, playing)
        return playing

    def _someone_else_was_just_heard(self) -> bool:
        heard_at = float(getattr(self, "_other_person_at", 0.0) or 0.0)
        return heard_at > 0 and time.time() - heard_at <= AMONG_OTHERS_S

    def _name_covers(self, now: float | None = None) -> bool:
        said = float(getattr(self, "_name_said_at", 0.0) or 0.0)
        return said > 0 and (now or time.time()) - said <= NAME_COVERS_S

    def _never_in_doubt(self, text: str) -> bool:
        """Words that reach 小言 whoever else is in the room. 「停」 always. 「算了」 /
        「不用了」 / 「先不要發」 stop something too - when something is running; with
        nothing running they are ordinary words (they end many a phone call)."""
        if _is_interrupt_turn(text):
            return True
        try:
            running = bool(self.task_running())
        except Exception:  # noqa: BLE001
            running = False
        if not running:
            return False
        try:
            from app.agent import interrupt_intent

            return interrupt_intent.classify(text).get("kind") in (
                interrupt_intent.CANCEL, interrupt_intent.PAUSE)
        except Exception:  # noqa: BLE001
            return False

    def _note_how_heard(self, text: str, now: float, source: str = "") -> None:
        """For the sentence being sent now: was it heard among other people's talk, with
        no name? Words that stop something are never in doubt, and neither is a sentence
        the owner confirmed or said a second time."""
        insisted_text, insisted_at = getattr(self, "_insisted", ("", 0.0))
        insisted = now - insisted_at <= 10.0 and _same_words(insisted_text, text)
        how = ""
        if (not self._name_covers(now) and not insisted and source != "confirmed_uncertain"
                and not self._never_in_doubt(text)):
            # Nobody else heard: still no name. A phone call taken on the handset sounds
            # like this; the server lets the model that answers read whom it was for.
            # Talking over something this computer plays is the same situation: the owner
            # reacting to a video (「不是，不是阿嬤，阿嬤特拉斯」 over YouTube) was sent as a
            # command, web pages were searched, and each next piece cut the last one off
            # (installed records, 2026-11-15 12:23). Media commands are fixed routes and
            # skip the reading, so 「下一首」 stays instant.
            others = self._someone_else_was_just_heard() or self._others_are_talking_media()
            how = "among_others" if others else "no_name"
        self._heard = (text, how, now)
        if how == "among_others":
            self._log("heard among other people's talk, no name: the server reads whom it is for")
        else:
            self._talked_to_at = now               # said to 小言: the long quiet starts over

    def heard_how(self, text: str) -> str:
        """How the sentence the orb is about to send was heard: "among_others" or ""."""
        said, how, at = getattr(self, "_heard", ("", "", 0.0))
        if how == "among_others" and time.time() - at <= 10.0 and _same_words(said, text):
            return how
        return ""

    def heard_without_name(self, text: str) -> bool:
        """Was the sentence the orb is about to send heard with no name and nobody else
        around? (The weaker note: it changes nothing here, it only rides the request.)"""
        said, how, at = getattr(self, "_heard", ("", "", 0.0))
        return how == "no_name" and time.time() - at <= 10.0 and _same_words(said, text)

    def note_not_for_me(self, text: str, sent_at: float = 0.0) -> None:
        """The server read the sentence as said to someone else: until that conversation
        is over, the owner's voice needs the name. (Called from the orb's own thread,
        seconds after the sentence went out: a name said in between already settled it.
        `sent_at` is when THAT sentence went out - a later one may have gone since.)"""
        said, _how, at = getattr(self, "_heard", ("", "", 0.0))
        if not sent_at and _same_words(said, text):
            sent_at = at
        if float(getattr(self, "_name_said_at", 0.0) or 0.0) > sent_at > 0:
            self._log("said to someone else - but the name was said since: no wait")
            return
        self._aside_until = time.time() + ASIDE_S
        self._aside_text = str(text or "")
        self._awake_until = 0.0
        self._log("said to someone else: the name is needed for the next %ds" % int(ASIDE_S))

    def _left_to_the_others(self, body: str, name_hit: bool) -> bool:
        """Is this sentence part of the conversation the owner is having with someone
        else? True = leave it alone. The name ends that at once; words that stop
        something always reach 小言; and a sentence said a second time was meant for
        小言 after all."""
        now = time.time()
        if name_hit or self._name_covers(now):
            self._aside_until = 0.0
            return False
        if now >= float(getattr(self, "_aside_until", 0.0) or 0.0):
            return False
        if self._never_in_doubt(body):
            return False
        if (len(body) >= ASIDE_REPEAT_MIN_CHARS
                and _same_words(body, getattr(self, "_aside_text", ""))):
            self._aside_until = 0.0
            self._insisted = (body, now)
            self._log("said again after being left alone: taken as meant for me")
            return False
        self._aside_until = now + ASIDE_S
        self._aside_text = body
        self._other_person_at = now               # that conversation is still going on
        self._log("left alone: the owner is talking to someone else chars=%d" % len(body))
        return True

    def _send_heard(self, text: str, source: str, utterance_id: str, verdict: dict, owner_ok: bool) -> None:
        """Send a sentence just heard, with what the voiceprint said of its voice."""
        if owner_ok:
            # The owner's own voice opened (or went on with) this exchange: the reply to it
            # is spoken to them, and their answer follows it (see _reply_ended).
            self._owner_spoke_at = time.time()
        self._owner_voice_now = (verdict or {}).get("owner") is True
        try:
            self._dispatch_text(text, source, utterance_id=utterance_id)
        finally:
            self._owner_voice_now = False

    def _dispatch_text(self, text: str, source: str, *, utterance_id: str = ""):
        text = (text or "").strip()
        if not text:
            return
        # Set by the caller for the sentence it is sending now (_send_heard): the
        # voiceprint vouched for the voice that said it.
        owner_voice = bool(getattr(self, "_owner_voice_now", False))
        if getattr(self, "_recent_dispatches", None) is None:
            self._recent_dispatches = deque(maxlen=12)
        self._recent_dispatches.append((time.time(), text))
        self._pending_uncertain_text = ""
        self._pending_uncertain_t = 0.0
        now = time.time()
        if utterance_id:
            if utterance_id in self._seen_utterance_ids:
                self._log("dedup skip utterance_id=%s" % utterance_id)
                return
            if len(self._seen_utterance_order) == self._seen_utterance_order.maxlen:
                oldest = self._seen_utterance_order.popleft()
                self._seen_utterance_ids.discard(oldest)
            self._seen_utterance_order.append(utterance_id)
            self._seen_utterance_ids.add(utterance_id)
        # Cloud/local STT may return the same sentence with different spaces or
        # punctuation. Deduplicate by normalized command content, not raw text.
        dedup_key = transcript_filter.collapse_repeated_command_clauses(text)
        dedup_key = re.sub(r"[\s，。！？、,.!?;；:：]+", "", dedup_key).casefold()
        # Keep explicit stop/cancel available as true barge-in commands, but
        # never let Xiaoyan's recent spoken acknowledgement/reply become a new
        # task after leaking through laptop speakers into the microphone.
        # ...and never the owner's own voice either: 「請您確認是否要永久刪除此粉絲專頁？」 was
        # answered 「永久刪除」 - the question's own words - and the answer was thrown away
        # as an echo although the voiceprint had vouched for it (0.554, 2026-11-10). The
        # reply's voice coming back through the speakers is not the owner's voice.
        if not _is_interrupt_turn(text) and not owner_voice and voice_out.is_recent_echo(text):
            self._log("tts echo rejected source=%s chars=%d" % (source, len(text)))
            self._set_active(False)
            self.on_status("對話中 · 直接講就好")
            return
        if (not utterance_id and dedup_key and dedup_key == self._last_sent_key and (
                now - self._last_sent_t) < DEDUP_WINDOW_S):
            self._log("dedup skip source=%s chars=%d" % (source, len(text)))
            self.on_status("處理中 · 這句剛剛收過了")
            return
        self._last_sent_text, self._last_sent_key, self._last_sent_t = text, dedup_key, now
        self._note_how_heard(text, now, source)
        if isinstance(self._last_voice_timing, dict):
            self._last_voice_timing.update({
                "dispatch_elapsed_s": round(max(0.0, now - float(self._last_submit_t or now)), 3),
                "dispatch_source": source,
                "dispatched_text_len": len(text),
            })
        self._log("dispatch source=%s chars=%d" % (source, len(text)))
        self._awake_until = 0.0 if self._require_wake() else now + FOLLOWUP_S
        self._set_active(True)           # 真的要處理了 → 球開始脈動(回完由球停)
        self.on_status(_status_for_command(text))
        try:
            params = list(inspect.signature(self.on_text).parameters.values())
            supports_utterance_id = (
                any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
                or len(params) >= 2
            )
        except (TypeError, ValueError):
            supports_utterance_id = True
        if supports_utterance_id:
            self.on_text(text, utterance_id)
        else:
            self.on_text(text)

    def _ask_uncertain(self, text: str, confidence: float, reason: str) -> None:
        text = (text or "").strip()
        if not text:
            self._set_active(False)
            return
        self._pending_uncertain_text = text
        self._pending_uncertain_t = time.time()
        self._pending = []
        self._pending_utterance_ids = []
        self._pending_t = 0.0
        self._set_active(False)
        self.on_status("請確認辨識內容")
        try:
            self.on_uncertain(text, confidence, reason)
        except Exception:  # noqa: BLE001
            pass
        self._log("uncertain pending chars=%d conf=%.2f reason=%s" % (
            len(text), confidence, reason,
        ))

    def _mark_unclear(self, reason: str = "") -> None:
        if self._standby:
            self._set_active(False)
            self.on_status(self._standby_status())
            self._log("standby rejected silently reason=%s" % reason)
            return
        self._unclear_count += 1
        self._record_device_result(False, reason)
        self._set_active(False)
        self._mic_error_kind = ""
        self._log("unclear x%d reason=%s -> ask retry without mic recalibration"
                  % (self._unclear_count, reason))
        if self._unclear_count >= 3:
            self.on_status("我有聽到，但沒有辨識清楚，請靠近麥克風再說一次")
        else:
            self.on_status("聆聽中 · 沒有辨識清楚，請再說一次")

    def _mark_recognition_busy(self, reason: str = "") -> None:
        if self._standby:
            self._set_active(False)
            self.on_status(self._standby_status())
            self._log("standby backend failure suppressed reason=%s" % reason)
            return
        self._record_device_result(False, reason)
        self._set_active(False)
        self._mic_error_kind = ""
        self._log("stt busy/waiting reason=%s race=%r" % (reason, self._last_stt_race))
        still_working = reason in ("stt_backend_busy", "stt_timeout_no_result", "no_stt_result")
        if not still_working and (reason == "stt_service_unavailable"
                                  or _is_infrastructure_reason(reason)):
            # The recogniser could not be reached - the words were never judged, and
            # the owner is not told they spoke unclearly.
            self.on_status("聆聽中 · 語音辨識連線不穩，請再說一次")
            return
        self.on_status("語音辨識正在處理，請稍等…")

    def _mark_clear_transcript(self) -> None:
        self._unclear_count = 0
        self._record_device_result(True, "ok")

    def enter_standby(self, *, announce: bool = True) -> None:
        """Enter the one native standby state from voice or router control."""
        # 「我剛剛叫他待機了 但是他居然還在收音?」 - the log said nothing about standby
        # either way, so neither the owner nor this log could tell whether it took.
        self._log("→ standby (announce=%s)" % announce)
        self._set_resting(True)
        self._awake_until = 0.0
        self._pending = []
        self._pending_utterance_ids = []
        self._pending_t = 0.0
        self._pending_uncertain_text = ""
        self._pending_uncertain_t = 0.0
        voice_out.stop()
        self._set_active(False)
        self.on_status(self._standby_status())
        if announce:
            from app.agent import quick_line
            # A varied line, said instantly (standby must not wait for the model).
            self.last_standby_line = quick_line.local_line(quick_line.STANDBY)
            self.on_standby(True)
            _speak_status_with_latency(self.last_standby_line)

    STANDBY_STATUS = "休息中 · 只聽名字，不上傳"
    STANDBY_DEAF_STATUS = "休息中 · 聽不到名字，打字叫醒我"

    def _standby_status(self) -> str:
        """What resting really means on this machine.

        Resting, nothing leaves the computer; only the recogniser on it can hear the
        name. Without one (not installed, or still loading) the name cannot be heard,
        and saying 「只聽名字」 then was a promise nothing kept."""
        return self.STANDBY_STATUS if self._model is not None else self.STANDBY_DEAF_STATUS

    def standby_cannot_hear_name(self) -> bool:
        return bool(self._standby and self._model is None)

    def leave_standby(self) -> None:
        """Wake without the name (the owner typed to 小言 while it rested)."""
        if not self._standby:
            return
        self._set_resting(False)
        self._log("← standby (typed)")
        self.on_status("聆聽中")

    def _record_device_result(self, success: bool, reason: str) -> None:
        try:
            elapsed = float((self._last_voice_timing or {}).get("stt_elapsed_s") or 0.0)
            device_profile.defer_recognition(
                self._mic_device_name or "system default input",
                success=success,
                confidence=float(self._last_confidence or 0.0),
                latency_ms=elapsed * 1000.0,
                reason=reason,
            )
        except Exception as exc:  # noqa: BLE001
            self._log("device profile recognition skipped: %r" % (exc,))

    def _show_heard_transcript(self, text: str) -> None:
        """Show the recognized words as a provisional subtitle before routing."""
        shown = (text or "").strip()
        if not shown:
            return
        try:
            self.on_partial("我聽到：" + shown)
        except Exception:  # noqa: BLE001
            pass

    def _gemini_heard_nobody(self, audio) -> bool:
        """Did Gemini, as the dedicated recogniser, just answer 「nobody spoke」 for THIS audio?"""
        try:
            samples, at = getattr(self, "_nobody_spoke", None) or (-1, 0.0)
            return samples == len(audio) and time.time() - at < 20.0
        except Exception:  # noqa: BLE001
            return False

    def _idle_status(self) -> str:
        """The status after a sound that is let go: resting stays 「休息中」. Four places
        wrote 「聆聽中」 over it - 332 times in one evening's rest (2026-11-20) - so the
        panel said 小言 was listening while it rested."""
        return self._standby_status() if self._standby else "聆聽中"

    def _name_in(self, stt: dict, text: str = "") -> bool:
        """Was the name heard - by a recogniser that was not told to expect it?

        This computer's recogniser is handed the name as a hot word and writes it back by
        itself from a scrap of speech. When another recogniser heard the same clip, the
        name counts only if THAT one wrote it. Installed log 2026-11-27 09:15: after ten
        quiet minutes (the name is needed again) both cloud recognisers heard the same five
        characters with no name, the local candidate had the name, and the sentence - talk
        not addressed to 小言 - was answered. With only the local recogniser (no cloud at
        all) its word is the only word."""
        cands = [c for c in (stt.get("all_candidates") or stt.get("candidates") or []) if isinstance(c, dict)]
        def local(src) -> bool:
            return str(src or "").startswith("local")
        others = [c for c in cands if not local(c.get("source"))]
        chosen = text if text else str(stt.get("text") or "")
        norm = (lambda t: voice_lexicon.normalize_stt_entities(_to_traditional(str(t or "").strip())))
        if others or not local(stt.get("source")):
            texts = [str(c.get("text") or "") for c in others]
            if not local(stt.get("source")):
                texts.append(chosen)
            return any(self._woke(norm(t)) for t in texts if str(t).strip())
        return self._woke(norm(chosen)) or any(self._woke(norm(c.get("text"))) for c in cands)

    def _name_confirmed_by_the_cloud(self, audio, probe: dict):
        """The name heard only by this computer's recogniser, after a long quiet: the same
        clip is heard by the recogniser that is not told to expect the name (as while
        resting). Confirmed -> its whole sentence; not confirmed, or nobody could be asked
        while one is set up -> None (the sentence is let go). With no cloud recogniser on
        this computer at all, the local result is the only one there is."""
        try:
            provider = stt_registry.dedicated_provider()
            configured = bool(provider is not None and provider.available())
        except Exception:  # noqa: BLE001
            configured = False
        if not configured:
            return probe
        second, why = {}, ""
        try:
            second = self._dedicated_transcribe_result(audio)
        except Exception as exc:  # noqa: BLE001
            second, why = {}, type(exc).__name__
        if second.get("ok"):
            texts = [str(second.get("text") or "")] + [
                str((item or {}).get("text") or "") for item in (second.get("candidates") or [])]
            if any(self._woke(voice_lexicon.normalize_stt_entities(_to_traditional(t.strip())))
                   for t in texts if t.strip()):
                self._log("name heard locally - confirmed")
                return second
            self._log("name heard locally - not confirmed (other words, chars=%d): let go"
                      % len(str(second.get("text") or "")))
            return None
        if (second.get("gemini_answer") or {}).get("ok"):
            self._log("name heard locally - not confirmed (nobody spoke): let go")
            return None
        self._log("name heard locally - nobody could confirm it (%s): let go"
                  % (why or second.get("reason") or "no answer"))
        return None

    def _name_confirmed_while_resting(self, audio, stt: dict):
        """Resting, only the recogniser on this computer listens, and it is the one
        recogniser that is handed the name as a hot word - which it writes back by
        itself from a scrap of speech (see _hotwords). Installed log, 2026-11-14 18:04:10,
        two minutes after 「待機」: 0.39 s of the owner talking to a colleague came back as
        the name alone, in the owner's own voice, so the rest ended with 「我在，請說」 and
        the next three sentences of that talk (「開價多少？開價多少」…) were answered.

        So a name heard only here does not end the rest by itself: the same clip is
        heard once more by the recogniser that is not told to expect the name alone.
        Returns what to go on with, or None to stay resting. When nobody can be asked
        (no key, offline, an error) the name heard here wakes 小言 as it always did - the
        name must always be able to. Only a clip this computer heard the name in is sent.

        Owner, 2026-11-20: 「待機就是無論如何都不能回復 除非主人叫他」. A name nobody could
        confirm used to wake 小言 anyway (19:15 and 20:31 that day the check timed out and
        the conversation that followed was answered). Now it is asked once more, and a
        name still unconfirmed keeps 小言 resting; the ball and typing always wake it."""
        if not (stt.get("ok") and str(stt.get("source") or "").startswith("local")):
            return stt
        heard = voice_lexicon.normalize_stt_entities(
            _to_traditional(str(stt.get("text") or "").strip()))
        if not self._woke(heard) and not self._may_be_the_name_misheard(heard):
            return stt                              # no name: resting drops it as before
        second, why = {}, ""
        for _attempt in range(2):
            try:
                second = self._dedicated_transcribe_result(audio)
            except Exception as exc:  # noqa: BLE001
                second, why = {}, type(exc).__name__
                continue
            if second.get("ok") or (second.get("gemini_answer") or {}).get("ok"):
                break
            why = str(second.get("reason") or "no answer")
        if second.get("ok"):
            texts = [str(second.get("text") or "")] + [
                str((item or {}).get("text") or "") for item in (second.get("candidates") or [])]
            if any(self._woke(voice_lexicon.normalize_stt_entities(_to_traditional(t.strip())))
                   for t in texts if t.strip()):
                self._log("name heard while resting - confirmed")
                return second
            self._log("name heard while resting - not confirmed (other words, chars=%d): still resting"
                      % len(str(second.get("text") or "")))
            return None if self._woke(heard) else stt   # (a guessed form: dropped as before, no name)
        if (second.get("gemini_answer") or {}).get("ok"):
            self._log("name heard while resting - not confirmed (nobody spoke): still resting")
            return None
        self._log("name heard while resting - nobody could confirm it (%s): still resting" % why)
        self.on_status("叫名字沒確認到 · 再叫一次或點小言球")
        return None

    def _cloud_transcribe_result(self, audio) -> dict:
        t0 = time.time()
        res = cloud_stt.transcribe(
            audio,
            sample_rate=SR,
            wake_name=self.get_name() or "小言",
        )
        raw_text = _to_traditional(str(res.get("text") or "").strip()) if res.get("ok") else ""
        text = voice_lexicon.normalize_stt_entities(raw_text) if raw_text else ""
        return {
            "ok": bool(res.get("ok") and text),
            "text": text,
            "avg_lp": 0.0 if text else -9.0,
            "no_sp": 0.0 if text else 1.0,
            "source": "cloud:" + str(res.get("source") or "unknown") if text else "cloud",
            "language": str(res.get("language") or ""),
            "reason": str(res.get("reason") or ""),
            "latency_s": float(res.get("latency_s") or (time.time() - t0)),
            "raw_transcript": raw_text,
            "normalized_transcript": text,
            "correction_reason": (
                "conservative_normalization" if raw_text != text else "provider_top_candidate"
            ),
            "candidates": res.get("candidates") or ([{
                "text": raw_text, "confidence": 0.5,
                "language": str(res.get("language") or ""),
                "source": "gemini_cloud_stt",
            }] if text else []),
        }

    def _dedicated_transcribe_result(self, audio, provider=None, cancel_event=None,
                                     early: bool = False, gemini_answer=None) -> dict:
        t0 = time.time()
        provider = provider or stt_registry.dedicated_provider()
        # `early`: a head start that may be thrown away - the recogniser asks once (no
        # backup, no second ear) and its slowness is not held against the model.
        # `gemini_answer`: the early request's own answer for this sentence - only the
        # other ear is asked now, and the two are made into one.
        extra = {"early": True} if early else {}
        if gemini_answer is not None:
            extra = {"gemini_answer": gemini_answer}
        res = provider.transcribe(
            audio, sample_rate=SR, language="zh-TW", cancel_event=cancel_event, **extra,
        )
        # What Gemini itself said, kept for the sentence's own request: 「nobody spoke」
        # (ok, no words) is a different answer from 「could not hear」.
        if (res.get("ok") and not str(res.get("text") or "").strip()
                and str(res.get("source") or "") == "gemini_cloud_stt" and not early):
            self._nobody_spoke = (len(audio), time.time())
        said = {"ok": bool(res.get("ok")), "text": str(res.get("text") or ""),
                "reason": str(res.get("reason") or ""), "language": str(res.get("language") or ""),
                "model": str(res.get("model") or "")}
        candidates = list(res.get("candidates") or [])[:3]
        ranked = candidate_ranker.rank_candidates(
            candidates,
            context_entities=tuple(self._stt_context_entities),
        )
        if ranked is None:
            return {
                "ok": False, "text": "", "avg_lp": -9.0, "no_sp": 1.0,
                "source": "dedicated", "reason": str(res.get("reason") or "empty"),
                "latency_s": time.time() - t0, "candidates": candidates, "gemini_answer": said,
            }
        confidence = ranked.confidence
        return {
            "ok": True,
            "text": ranked.normalized_transcript,
            "raw_transcript": ranked.raw_transcript,
            "normalized_transcript": ranked.normalized_transcript,
            "correction_reason": ranked.correction_reason,
            "avg_lp": -0.25 if confidence >= 0.75 else -0.85,
            "no_sp": max(0.0, 1.0 - confidence),
            "confidence": confidence,
            "source": "dedicated:" + str(res.get("source") or provider.name),
            "language": ranked.language,
            "reason": "ok",
            "latency_s": time.time() - t0,
            "candidates": candidates,
            "gemini_answer": said,
            **({"chosen": res.get("chosen")} if res.get("chosen") else {}),
            **({"ears": res.get("ears")} if isinstance(res.get("ears"), dict) else {}),
        }

    # The early request left before the sentence closed and Gemini answers within 2.1 s:
    # a longer wait only held the one 「dedicated」 place from the sentences that follow.
    EARLY_ANSWER_WAIT_S = 2.5

    def _early_answer(self, early_future) -> dict:
        """Gemini's own answer from the early request (waited for, it is usually moments away)."""
        try:
            got = early_future.result(timeout=self.EARLY_ANSWER_WAIT_S)
        except Exception as exc:  # noqa: BLE001 - it never came: the other ear alone
            return {"ok": False, "text": "", "reason": type(exc).__name__}
        said = (got or {}).get("gemini_answer")
        if isinstance(said, dict):
            return said
        return {"ok": bool((got or {}).get("ok")), "text": str((got or {}).get("text") or ""),
                "reason": str((got or {}).get("reason") or "")}

    def _local_transcribe_result(self, audio) -> dict:
        t0 = time.time()
        try:
            self._load_model()
            audio_duration_s = _audio_duration_s(audio)
            # Short voice commands such as "早安" or "開 YouTube" should not pay
            # the same decoding cost as long dictation. Keep the accurate
            # default beam for longer utterances, but decode short snippets with
            # beam=1 so the first reliable STT result can return immediately.
            beam_size = 1 if 0.0 < audio_duration_s <= WHISPER_SHORT_AUDIO_S else WHISPER_BEAM
            # The server froze four times on a slower computer, each while this ran
            # (2026-11-15): the orb steps back while Whisper decodes (machine_load).
            # Decoding happens inside list(segs), so both lines are inside the block.
            from app.runtime import machine_load as _load

            with _load.stepped_back():
                seg_list = self._decode(audio, beam_size)
            raw_text = _to_traditional("".join(s.text for s in seg_list).strip())
            text = voice_lexicon.normalize_stt_entities(raw_text) if raw_text else ""
            return {
                "ok": bool(text),
                "text": text,
                "avg_lp": (sum(s.avg_logprob for s in seg_list) / len(seg_list)) if seg_list else -9.0,
                "no_sp": max((s.no_speech_prob for s in seg_list), default=1.0),
                "source": "local",
                "reason": "ok" if text else "empty_local",
                "latency_s": time.time() - t0,
                "beam_size": beam_size,
                "audio_duration_s": round(audio_duration_s, 3),
                "raw_transcript": raw_text,
                "normalized_transcript": text,
                "correction_reason": (
                    "conservative_normalization" if raw_text != text
                    else "provider_top_candidate"
                ),
                "candidates": ([{"text": raw_text, "confidence": 0.0,
                                  "language": "zh", "source": "local"}]
                               if text else []),
            }
        except Exception as e:  # noqa: BLE001
            self._log("local transcribe FAILED: %r" % (e,))
            return {
                "ok": False,
                "text": "",
                "avg_lp": -9.0,
                "no_sp": 1.0,
                "source": "local",
                "reason": type(e).__name__,
                "latency_s": time.time() - t0,
            }

    def _decode(self, audio, beam_size) -> list:
        """Whisper's decoding: the segments, decoded (the generator runs in list())."""
        segs, _info = self._model.transcribe(
            # vad_filter=False:收音端已用能量門檻切好句子,再跑 whisper 內建 Silero VAD
            # 是多一次模型推論的重工(弱 CPU 上很吃時間)→ 關掉,短句更快。
            # temperature=0.0(單一值,關掉預設 6 段溫度回退):雜音/靜音/沒收乾淨的音檔
            # 原本會用 6 種溫度一路重試→一段卡 14~19 秒才放棄(真機日誌實證),
            # 且結果多半是空白;關掉後 <1 秒就快速放棄,你真正的話才不會排在後面等它跑完。
            # hotwords 只放名字:原本塞整串領域詞(天氣 租金 坪數 建案…),whisper 在長句/
            # 快講時會把整串熱詞重複吐出來變亂碼(真機:「租金 坪數 建案」重複幾十次)。
            # no_repeat_ngram_size=3:再保險擋住任何 3-gram 重複幻覺。initial_prompt 也不放領域詞。
            audio, language="zh", vad_filter=False, beam_size=beam_size,
            temperature=0.0, condition_on_previous_text=False,
            no_repeat_ngram_size=3, no_speech_threshold=0.6,
            hotwords=self._hotwords())
        return list(segs)

    def _stt_candidate_confidence(self, result: dict, peak: float) -> float:
        if not result.get("ok"):
            return 0.0
        text = str(result.get("text") or "").strip()
        wake_name = self.get_name() or "小言"
        awake = (time.time() < self._awake_until) and not self._require_wake()
        strong = awake or self._woke(text)
        score = _confidence_score(
            avg_lp=float(result.get("avg_lp", -9.0)),
            no_sp=float(result.get("no_sp", 1.0)),
            peak=peak,
            strong=strong,
            cloud_ok=str(result.get("source") or "").startswith(("cloud:", "dedicated:")),
        )
        # Ranking only. No candidate may be rejected before the single final
        # VoiceDecision in _handle.
        final_score = max(0.35, score)
        result["confidence"] = final_score
        result["candidate_confidence"] = final_score
        return final_score

    def _stt_candidate_ready(self, result: dict, peak: float) -> bool:
        """Return as soon as a quality-approved conversational turn is usable."""
        score = self._stt_candidate_confidence(result, peak)
        if score <= 0.0:
            return False
        if score >= STT_RACE_FAST_CONFIDENCE:
            return True
        text = str(result.get("text") or "").strip()
        wake_name = self.get_name() or "小言"
        strong = (
            (time.time() < self._awake_until and not self._require_wake())
            or self._woke(text)
        )
        return strong and (
            transcript_filter.has_clear_intent(text)
            or transcript_filter.has_coherent_mandarin_utterance(
                text, wake_name=wake_name)
        )

    def _choose_stt_result(self, results: list[dict], peak: float) -> dict:
        candidates = [r for r in results if r and r.get("ok") and str(r.get("text") or "").strip()]
        if not candidates:
            return results[0] if results else {
                "ok": False, "text": "", "avg_lp": -9.0, "no_sp": 1.0,
                "source": "none", "reason": "no_stt_result", "latency_s": 0.0,
            }
        for r in candidates:
            r["candidate_confidence"] = self._stt_candidate_confidence(r, peak)
            r["lexicon_matches"] = transcript_filter.lexicon_match_count(str(r.get("text") or ""))
            r["intent_clear"] = transcript_filter.has_clear_intent(str(r.get("text") or ""))
        if len(candidates) >= 2:
            normalized = [re.sub(r"\W+", "", str(r.get("text") or "").lower()) for r in candidates]
            for idx, result in enumerate(candidates):
                agreement = max(
                    SequenceMatcher(None, normalized[idx], other).ratio()
                    for other_idx, other in enumerate(normalized)
                    if other_idx != idx
                )
                result["agreement"] = round(agreement, 3)
                score = float(result.get("candidate_confidence") or 0.0)
                if score <= 0.0:
                    result["candidate_confidence"] = 0.0
                    continue
                if agreement >= 0.94:
                    score += 0.03
                else:
                    # Cloud multimodal STT does not expose a calibrated confidence.
                    # On disagreement, let a strong local acoustic result and known
                    # Taiwan/task terms beat an unverified cloud guess.
                    if str(result.get("source") or "").startswith("cloud:"):
                        score = min(score, 0.88)
                    elif (str(result.get("source") or "") == "local"
                          and any(str(o.get("source") or "").startswith("dedicated:")
                                  for o in candidates)):
                        # Whisper's own confidence says nothing about whether it heard
                        # right: on 46 clips (fast speech, room noise) it rated its wrong
                        # guesses -0.24..-0.54 avg_logprob, scored ~1.0 and beat the cloud
                        # 32 times; where the two disagreed the cloud was right 12 times,
                        # Whisper once (「開啟風搜尋臺北天氣」 over 「打開 Chrome 搜尋台北
                        # 天氣」, 2026-11-04). The dedicated transcript decides.
                        score = min(score, 0.9)
                    score += min(0.08, int(result.get("lexicon_matches") or 0) * 0.02)
                    if result.get("intent_clear"):
                        score += 0.02
                result["candidate_confidence"] = round(min(1.0, score), 3)
        candidates.sort(
            key=lambda r: (
                float(r.get("candidate_confidence") or 0.0),
                1 if str(r.get("source") or "") == "local" else 0,
                -float(r.get("latency_s") or 0.0),
            ),
            reverse=True,
        )
        selected = dict(candidates[0])
        selected["provider_results"] = list(results)
        selected["all_candidates"] = [
            item
            for result in candidates
            for item in (result.get("candidates") or [{
                "text": result.get("text"),
                "confidence": result.get("candidate_confidence", 0.0),
                "language": result.get("language", ""),
                "source": result.get("source", ""),
            }])
            if str(item.get("text") or "").strip()
        ]
        return selected

    @staticmethod
    def _stt_future_result(future, kind: str) -> dict:
        try:
            return future.result()
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "text": "",
                "source": kind,
                "reason": type(exc).__name__,
                "latency_s": 0.0,
                "avg_lp": -9.0,
                "no_sp": 1.0,
            }

    def _run_stt_race(self, audio, peak: float, *, live_token: int = 0,
                      local_only: bool = False, early=None) -> dict:
        """Race dedicated cloud STT with the already-warmed local recognizer.

        「是否叫他待機後他就不會收音?」: resting, only the owner's name matters, and
        the recognizer on this computer can hear a name. Nothing leaves the machine
        until 小言 is awake again - no cloud call, no quota, no room audio uploaded.
        """
        started = time.monotonic()
        if self._standby or local_only:
            self._drop_speculation(early)       # nothing leaves the computer on this path
            early = None
        if self._standby and self._model is None:
            # Resting with no recogniser on this computer: the name cannot be heard,
            # and the room's audio does not go to the cloud to find out.
            self._last_stt_race = {"mode": "standby_local_only", "chosen": "none",
                                   "results": []}
            return {"ok": False, "text": "", "source": "none",
                    "reason": "standby_no_local_stt", "latency_s": 0.0,
                    "avg_lp": -9.0, "no_sp": 1.0}
        dedicated_provider = (_NO_CLOUD if (self._standby or local_only)
                              else stt_registry.dedicated_provider())
        pending = {}
        results: list[dict] = []
        remote_cancel = threading.Event()

        # The local recognizer participates only after startup warmup completed.
        # Starting it cold here could download/load a model on the first utterance
        # and turn a normal cloud failure into a multi-minute user-visible stall.
        if self._model is not None:
            local_future = self._submit_stt("local", self._local_transcribe_result, audio)
            if local_future is not None:
                pending[local_future] = "local"
        # The request that left while the pause was still running, when it heard this
        # very sentence: its answer is this sentence's, and no second request is made.
        early_future = self._speculated_future(early, audio)
        early_lead_s = round(started - early.started, 3) if early_future is not None else None
        if early_future is not None:
            # The early request asked Gemini alone. With a second ear on hand it hears
            # the closed sentence now, while Gemini's answer is still on its way, and one
            # answer is made of the two (cloud_stt._two_ears) - no later than before.
            joined = None
            try:
                # (Only when the recogniser asked early IS Gemini: another service in
                # front of it has no 「Gemini's answer」 to combine.)
                from app.orb import cloud_stt as two_ears      # the module, not the provider object

                if (getattr(dedicated_provider, "name", "") == "gemini_cloud_stt"
                        and two_ears.other_ear_available()):
                    joined = self._submit_stt(
                        "dedicated",
                        lambda payload, held=early_future, provider=dedicated_provider:
                            self._dedicated_transcribe_result(
                                payload, provider=provider, cancel_event=remote_cancel,
                                gemini_answer=lambda: self._early_answer(held)),
                        audio,
                    )
            except Exception:  # noqa: BLE001 - the early answer alone, as before
                joined = None
            pending[joined if joined is not None else early_future] = "dedicated"
            self._log("early recognition used: left %.2fs before the sentence closed%s"
                      % (early_lead_s, " (the other ear hears the whole sentence)" if joined is not None else ""))
        elif dedicated_provider.available():
            dedicated_future = self._submit_stt(
                "dedicated",
                lambda payload, provider=dedicated_provider: self._dedicated_transcribe_result(
                    payload, provider=provider, cancel_event=remote_cancel),
                audio,
            )
            if dedicated_future is not None:
                pending[dedicated_future] = "dedicated"

        if not pending:
            return {
                "ok": False, "text": "", "source": "none",
                "reason": "stt_backend_busy", "latency_s": 0.0,
                "avg_lp": -9.0, "no_sp": 1.0,
            }

        short_deadline = started + max(0.05, STT_RACE_SECOND_WAIT_S)
        local_deadline = started + max(STT_RACE_SECOND_WAIT_S, STT_LOCAL_MAX_WAIT_S)
        chosen = None
        while pending and time.monotonic() < short_deadline:
            done, _ = futures.wait(
                set(pending),
                timeout=max(0.0, short_deadline - time.monotonic()),
                return_when=futures.FIRST_COMPLETED,
            )
            if not done:
                break
            for future in done:
                kind = pending.pop(future)
                results.append(self._stt_future_result(future, kind))
            local = next(
                (r for r in results if r.get("source") == "local" and r.get("ok")),
                None,
            )
            if local and self._stt_candidate_ready(local, peak):
                dedicated_pending = next(
                    (f for f, kind in pending.items() if kind == "dedicated"), None
                )
                name_alone = self._nothing_but_the_name(local)
                if dedicated_pending is not None:
                    # The cloud usually lands a moment after a short local result and
                    # hears far better (CER ~9 % vs 22 % under room noise, 10 % vs 10-22 %
                    # on fast speech; 2026-11-04). 0.06 s meant the local guess won
                    # almost every time it finished first.
                    done, _ = futures.wait(
                        {dedicated_pending},
                        timeout=max(0.0, NAME_ONLY_CLOUD_WAIT_S if name_alone
                                    else STT_CLOUD_PREFERENCE_WAIT_S)
                    )
                    if done:
                        pending.pop(dedicated_pending, None)
                        results.append(self._stt_future_result(
                            dedicated_pending, "dedicated"))
                chosen = self._choose_stt_result(results, peak)
                if name_alone:
                    chosen = self._more_than_the_name(results, chosen, peak)
                break
            cloud = next(
                (r for r in results
                 if str(r.get("source") or "").startswith("dedicated:") and r.get("ok")),
                None,
            )
            if cloud and self._stt_candidate_ready(cloud, peak):
                # Gemini is a backup. Give an already-running local recognizer a
                # small preference window before accepting the cloud transcript.
                local_pending = next(
                    (f for f, kind in pending.items() if kind == "local"), None
                )
                if local_pending is not None:
                    done, _ = futures.wait(
                        {local_pending}, timeout=max(0.0, STT_LOCAL_PREFERENCE_WAIT_S)
                    )
                    if done:
                        pending.pop(local_pending, None)
                        results.append(self._stt_future_result(local_pending, "local"))
                chosen = self._choose_stt_result(results, peak)
                if chosen.get("ok"):
                    break

        # A cloud timeout or service error is not evidence that the user spoke
        # unclearly. If local Whisper is still within its realistic budget, wait.
        if (not chosen or not chosen.get("ok")):
            local_pending = next(
                (f for f, kind in pending.items() if kind == "local"), None
            )
            if local_pending is not None and time.monotonic() < local_deadline:
                done, _ = futures.wait(
                    {local_pending}, timeout=max(0.0, local_deadline - time.monotonic())
                )
                if done:
                    pending.pop(local_pending, None)
                    results.append(self._stt_future_result(local_pending, "local"))
            chosen = self._choose_stt_result(results, peak)

        if (not chosen or not chosen.get("ok")) and live_token:
            partial = self._validated_partial_result(peak)
            if partial:
                results.append(partial)
                chosen = partial

        remote_cancel.set()
        if early is not None:
            early.cancel.set()
        for future in pending:
            future.cancel()
        cloud_reason = next(
            (str(r.get("reason") or "") for r in results
             if str(r.get("source") or "").startswith("dedicated")), ""
        )
        self._last_cloud_reason = cloud_reason
        self._learn_how_the_name_is_heard_here(results)
        if chosen and chosen.get("ok") and chosen.get("source") == "local":
            from app.voice.stt.runtime_state import record as record_stt_route

            record_stt_route(
                provider="local_whisper",
                ok=True,
                latency_ms=float(chosen.get("latency_s") or 0.0) * 1000.0,
                reason="ok",
                route="local_fallback",
                fallback_reason=cloud_reason,
            )
        for result in results:
            if result.get("ok") and str(result.get("text") or "").strip():
                self._stt_candidate_confidence(result, peak)
        if not chosen or not chosen.get("ok"):
            if any(_is_infrastructure_reason(r.get("reason")) for r in results):
                chosen = {
                    "ok": False, "text": "", "source": "none",
                    "reason": "stt_service_unavailable", "latency_s": 0.0,
                    "avg_lp": -9.0, "no_sp": 1.0,
                }
        chosen = chosen or {
            "ok": False, "text": "", "source": "none",
            "reason": "no_stt_result", "latency_s": 0.0,
            "avg_lp": -9.0, "no_sp": 1.0,
        }
        self._last_stt_race = {
            "mode": "dedicated_local_parallel",
            "chosen": chosen.get("source"),
            "decision_latency_s": round(time.monotonic() - started, 3),
            # How long before this sentence closed its recognition had already left.
            "early_lead_s": early_lead_s,
            "local_budget_s": round(max(STT_RACE_SECOND_WAIT_S, STT_LOCAL_MAX_WAIT_S), 3),
            "results": [
                {
                    "source": r.get("source"), "ok": bool(r.get("ok")),
                    "reason": r.get("reason"),
                    "candidate_reject_reason": r.get("candidate_reject_reason"),
                    "latency_s": round(float(r.get("latency_s") or 0.0), 2),
                    "confidence": r.get("candidate_confidence"),
                }
                for r in results
            ],
        }
        # Kept in memory only (never in the race record, which diagnostics export):
        # the phantom check compares a cloud transcript with what Whisper heard.
        self._last_local_text = next(
            (str(r.get("text") or "") for r in results
             if r.get("source") == "local" and r.get("ok")), "")
        return chosen

    def _transcribe_audio(self, audio, peak: float, live_token: int = 0, *,
                          local_only: bool = False, early=None) -> dict:
        """Use dedicated STT plus warmed local first; Gemini is last resort."""
        raced = self._run_stt_race(audio, peak, live_token=live_token, local_only=local_only,
                                   early=early)
        if raced.get("ok"):
            return raced
        if self._standby or local_only:
            # Resting: the local recognizer heard nothing usable (or there is none),
            # and that is the whole answer. Nothing leaves the machine while resting.
            return raced
        if live_token and self._live_stt.ready:
            live = self._live_stt.result(
                live_token, timeout=max(0.2, LIVE_STT_FINAL_WAIT_S)
            )
            if live.get("ok"):
                live["text"] = _to_traditional(str(live.get("text") or "").strip())
                self._last_stt_race.setdefault("results", []).append({
                    "source": live.get("source"), "ok": True,
                    "reason": live.get("reason"),
                    "latency_s": live.get("latency_s"),
                })
                self._last_stt_race["mode"] = "gemini_live_last_resort"
                self._last_stt_race["chosen"] = live.get("source")
                return live
        # Gemini audio understanding is deliberately a last-resort fallback,
        # never the primary speech recognizer.
        if self._gemini_heard_nobody(audio):
            # The dedicated recogniser WAS Gemini, and it answered that nobody spoke: the
            # same audio to the same recogniser again says the same - and with two ears
            # it was two more paid requests for every sound in the room (review, 2026-11-11).
            return raced
        if cloud_stt.available():
            gemini = self._cloud_transcribe_result(audio)
            if gemini.get("ok"):
                self._last_stt_race.setdefault("results", []).append({
                    "source": gemini.get("source"), "ok": True,
                    "reason": gemini.get("reason"),
                    "latency_s": gemini.get("latency_s"),
                })
                self._last_stt_race["mode"] = "gemini_last_resort"
                self._last_stt_race["chosen"] = gemini.get("source")
                return gemini
        return raced

    # ── voiceprint enrolment: the next few utterances are samples, not commands ──
    def start_enrollment(self, clips: int, on_clip, on_done, on_short=None,
                         need_seconds=None, lines=None) -> None:
        """`need_seconds`: how much speech each line takes at the least. A pause at a
        comma ends an utterance after 0.45 s, so 「今天天氣怎麼樣，」 was taken as the whole
        first line - ticked while the owner was still reading it - and its second half
        became line two (a new user, 2026-11-02). Pieces of one line are joined until
        the line has been said."""
        self._enroll = {"need": int(clips), "clips": [], "on_clip": on_clip, "on_done": on_done,
                        "on_short": on_short, "need_s": list(need_seconds or []),
                        "lines": list(lines or []), "piece": [], "piece_at": 0.0}

    def cancel_enrollment(self) -> None:
        self._enroll = None

    # A line's pieces belong together only this close: a later sound starts the line over.
    ENROLL_PIECE_GAP_S = 5.0

    def _take_enrollment_clip(self, audio) -> bool:
        job = getattr(self, "_enroll", None)
        if not job:
            return False
        import numpy as np

        from app.voice import voiceprint

        now = time.time()
        if job["piece"] and now - job["piece_at"] > self.ENROLL_PIECE_GAP_S:
            job["piece"] = []                    # an old fragment, not this reading
        job["piece"].append(audio)
        job["piece_at"] = now
        idx = len(job["clips"])
        wanted = job["need_s"][idx] if idx < len(job["need_s"]) else 0.0
        need = max(voiceprint.MIN_CLIP_S, float(wanted or 0.0))
        said = sum(_voiced_seconds(a) for a in job["piece"])
        # Whether the line has been read is decided by WHAT was said, not by how long:
        # a seconds estimate ticked a line at a pause in its middle, and kept a fast
        # reader waiting after the end (owner, 2026-11-05: 「還沒講完就跳到下一句…講完要
        # 等很久才會下一句」). The words heard so far are compared with the line; only
        # when they cannot be heard does the seconds rule decide.
        line = job["lines"][idx] if idx < len(job["lines"]) else ""
        read = self._enroll_line_read(job["piece"], line) if (line and said >= voiceprint.MIN_CLIP_S) else None
        if read is True:
            said = max(said, need)
        elif read is False:
            said = 0.0
        if said < need:
            if said < voiceprint.MIN_CLIP_S and job.get("on_short") and len(job["piece"]) > 1:
                try:
                    job["on_short"]()
                except Exception:  # noqa: BLE001
                    pass
            return True                          # keep listening to the same line
        job["clips"].append(np.concatenate(job["piece"]) if len(job["piece"]) > 1 else job["piece"][0])
        job["piece"] = []
        try:
            job["on_clip"](len(job["clips"]), job["need"])
        except Exception:  # noqa: BLE001
            pass
        if len(job["clips"]) >= job["need"]:
            self._enroll = None
            try:
                result = {"ok": True, "profile": voiceprint.enroll(job["clips"], SR)}
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "reason": str(exc) or type(exc).__name__}
            try:
                job["on_done"](result)
            except Exception:  # noqa: BLE001
                pass
        return True

    def _remember_stranger(self, verdict: dict) -> None:
        """Teach the voiceprint a voice that was not the owner's (numbers only)."""
        vec = verdict.get("vector")
        if vec is None:
            return
        try:
            from app.voice import voiceprint

            if voiceprint.note_stranger(vec):
                self._log("voiceprint kept a stranger's voice score=%s" % verdict.get("score"))
        except Exception:  # noqa: BLE001 - learning is a bonus, never a failure
            pass

    def _enroll_line_read(self, pieces, line: str):
        """True when the words heard reach the end of `line`, False when they clearly do
        not yet, None when nothing could be heard (the seconds rule decides then)."""
        import numpy as np

        audio = np.concatenate(pieces) if len(pieces) > 1 else pieces[0]
        try:
            peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
            heard = self._transcribe_audio(audio, peak)
        except Exception:  # noqa: BLE001 - unheard: the seconds rule decides
            return None
        if not heard.get("ok") or not str(heard.get("text") or "").strip():
            return None
        return enrollment_line_read(_to_traditional(str(heard["text"])), line)

    def _owner_verdict(self, audio) -> dict:
        """voiceprint.check, or {owner: None} when no voiceprint is in use."""
        try:
            from app.voice import voiceprint

            if voiceprint.env_disabled() or not voiceprint.active():
                return {"owner": None}
            return voiceprint.check(audio, SR)
        except Exception:  # noqa: BLE001 - never drop a sentence because the check broke
            return {"owner": None}

    # Enough speech for the voiceprint, and how often it may look while 小言 talks.
    # 「他在說話 聽到我說話他要立即停下聽我說」: a full second of speech before the
    # first look, checked no more than once a second, meant the reply ran on for
    # two seconds after the owner started talking.
    #
    # 「我講話他會繼續念句子 然後突然斷掉」 (owner, 2026-11-10). The look itself takes 16-27 ms
    # (measured); the wait was for 0.55 s of voice, a look every 0.4 s, and a verdict of
    # 「the owner」 (0.45) from audio that has 小言's own voice mixed into it. Measured on
    # the installed profile: 小言's spoken voice scores 0.07 against the owner (max 0.22
    # over 267 pieces of 0.4 s), the other voices in that room 0.20-0.24. So over a reply
    # a voice that RESEMBLES the owner (LEARN_FROM, 0.35) is the owner talking, 0.4 s of
    # it is enough to look at, and the look repeats every quarter second.
    BARGE_CHECK_S = 0.4
    BARGE_CHECK_EVERY_S = 0.25

    def _owner_barge_now(self) -> bool:
        """Did the voiceprint say the owner is talking over THIS reply?"""
        return bool(self._owner_barge
                    and getattr(self, "_owner_barge_gen", 0) == getattr(self, "_speak_gen", 0))

    def _reply_ended(self) -> None:
        """A reply finished: any barge verdict about it is void."""
        self._speak_gen = getattr(self, "_speak_gen", 0) + 1
        self._owner_barge = False
        # 小言 has just spoken to the owner - finished, or cut off by them: what they say
        # next is their answer and needs no name, as long as the voice still resembles
        # theirs (_owner_is_still_talking keeps the floor: LEARN_FROM, no quiet scraps).
        # 「需要我現在幫您點開…嗎？」 was cut off with 「確定就用那個方式」 at 0.394 and the
        # answer was ignored for not calling the name; the owner said it again (2026-11-10).
        if time.time() - float(getattr(self, "_owner_spoke_at", 0.0) or 0.0) < OWNER_EXCHANGE_S:
            self._owner_until = max(float(getattr(self, "_owner_until", 0.0) or 0.0),
                                    time.time() + ANSWER_AFTER_REPLY_S)

    @staticmethod
    def _resembles_owner_over_a_reply(verdict: dict) -> bool:
        """An unsure voice heard over 小言's own: the mix lowers the owner's score, and
        nothing else in the room reaches LEARN_FROM (see BARGE_CHECK_S)."""
        from app.voice import voiceprint

        score = (verdict or {}).get("score")
        return bool((verdict or {}).get("reason") == "unsure" and score is not None
                    and float(score) >= voiceprint.LEARN_FROM)

    def _maybe_owner_interrupting(self, frames: list, np) -> None:
        """Is the owner talking over the reply? Checked off the capture thread."""
        if getattr(self, "_barge_check_busy", False) or self._owner_barge_now():
            return
        if len(frames) * BLOCK_S < self.BARGE_CHECK_S:
            return
        now = time.time()
        if now - getattr(self, "_barge_checked_at", 0.0) < self.BARGE_CHECK_EVERY_S:
            return
        self._barge_checked_at = now
        audio = np.concatenate(list(frames)[-int(self.BARGE_CHECK_S * 2 / BLOCK_S):])
        gen = getattr(self, "_speak_gen", 0)       # the reply this check is about

        def work():
            try:
                verdict = self._owner_verdict(audio)
                score = verdict.get("score")
                owner = verdict.get("owner") is True or self._resembles_owner_over_a_reply(verdict)
                if owner and gen == getattr(self, "_speak_gen", 0):
                    self._owner_barge_score = score
                    self._owner_barge_gen = gen
                    self._owner_barge = True
                elif owner:
                    self._log("barge verdict arrived after its reply ended - ignored")
                elif score is not None and score >= 0.2:
                    self._log("voice over the reply score=%s - not taken as the owner yet" % score)
            except Exception:  # noqa: BLE001 - a failed check never interrupts
                pass
            finally:
                self._barge_check_busy = False

        self._barge_check_busy = True
        threading.Thread(target=work, daemon=True).start()

    # A 3-character transcript from audio this quiet is what the recogniser writes
    # when it hears almost nothing (桃園市 / 健保費 arrived that way, at peak 0.009-0.017).
    QUIET_PEAK = 0.03
    SHORT_CHARS = 4

    def _owner_is_still_talking(self, verdict: dict, text: str = "", peak: float = 1.0) -> bool:
        """Is this the owner's own turn continuing - a held fragment, or a sentence
        within seconds of one the voiceprint vouched for?

        A quiet scrap of a word is not a continuation: it is what the recogniser
        produces from room noise, and letting those through interrupted the task the
        owner was actually doing.
        """
        from app.voice import voiceprint

        if float(verdict.get("score") or 0.0) < voiceprint.LEARN_FROM:
            return False
        if len(text) <= self.SHORT_CHARS and float(peak or 0.0) < self.QUIET_PEAK:
            return False
        return bool(self._pending) or time.time() < getattr(self, "_owner_until", 0.0)

    def _may_rest_by_voice(self, name_hit: bool, verdict: dict) -> bool:
        """May a spoken 「待機 / 不用了 / 安靜」 put 小言 to rest (and stop its task)?"""
        if name_hit:
            return True
        if (verdict or {}).get("owner") is not True:
            return False
        try:
            playing = bool(self.media_playing())
        except Exception:  # noqa: BLE001
            playing = False
        return not playing or float((verdict or {}).get("score") or 0.0) >= REST_OVER_MEDIA_FROM

    def _learn_owner_voice(self, verdict: dict, text: str = "", peak: float = 1.0) -> None:
        """A command the owner really gave, in a voice the voiceprint was unsure of:
        keep it as another sample, so they are recognised from further away.

        Only a real command teaches: a short scrap from quiet audio is what the
        recogniser invents, and learning from those walked the profile away from the
        owner's own voice (measured drift to cosine 0.356 in a single day).
        """
        if verdict.get("reason") != "unsure" or verdict.get("vector") is None:
            return
        if len(str(text or "")) <= self.SHORT_CHARS or float(peak or 0.0) < self.QUIET_PEAK:
            return
        try:
            from app.voice import voiceprint

            # Only reached for a sentence that was accepted: with the name at
            # NAME_SAID_ACCEPT_FROM, inside the owner's turn at LEARN_FROM. Learning
            # the far voice at the bar it was accepted at is how it stops being
            # "unsure"; MIN_RESEMBLANCE keeps the profile on the recorded voice.
            if float(verdict.get("score") or 0.0) < voiceprint.NAME_SAID_ACCEPT_FROM:
                return
            if voiceprint.learn(verdict["vector"]):
                self._log("voiceprint learned a sample score=%s" % verdict.get("score"))
        except Exception:  # noqa: BLE001 - learning is a bonus, never a failure
            pass

    def _not_the_owner(self, audio, verdict: dict | None = None) -> str:
        """'' when the voice may be the owner's (or no voiceprint is in use)."""
        if verdict is None:
            verdict = self._owner_verdict(audio)
        if verdict.get("owner") is False:
            return "not_owner_voice score=%s" % verdict.get("score")
        return ""

    def _handle(self, audio, dur, peak, submitted_at: float | None = None,
                live_token: int = 0, utterance_id: str = ""):
        early = self._take_speculation(utterance_id)     # the request that left during the pause
        self._refresh_pace()                             # forgotten or changed in the other process
        if self._take_enrollment_clip(audio):
            self._drop_speculation(early)
            self._log("voiceprint sample dur=%.2f" % _audio_seconds(audio))
            return
        # 注意:此函式現在跑在『背景 STT worker』執行緒,不在收音執行緒(即時回饋已在 _submit 給了)。
        # The voiceprint runs first: a voice that is clearly not the owner's (a song,
        # the TV) is dropped before it costs a cloud transcription. While music played,
        # every lyric was sent to Gemini and then thrown away.
        pre_verdict = self._owner_verdict(audio)
        if pre_verdict.get("owner") is False:
            self._drop_speculation(early)
            self._others_until = time.time() + OTHERS_TALKING_S      # someone else is in the room
            self._note_other_person()
            self._remember_stranger(pre_verdict)
            self._log("not transcribed: not_owner_voice score=%s audio=%.2f peak=%.4f"
                      % (pre_verdict.get("score"), _audio_seconds(audio), float(peak or 0.0)))
            self._set_active(False)
            self.on_status(self._idle_status())
            return
        awake = ((time.time() < self._awake_until) and not self._require_wake()) or self._follows_the_bare_name()
        t0 = time.time()
        submitted = float(submitted_at or t0)
        self._last_voice_timing = {
            "audio_duration_s": round(float(dur or 0.0), 2),
            "peak": round(float(peak or 0.0), 5),
            "queue_wait_s": round(max(0.0, t0 - submitted), 3),
            "stt_started_at": round(t0, 3),
        }
        # A voice the voiceprint cannot vouch for, outside a conversation, only matters
        # if it says the name: the recogniser on this computer listens for it first.
        # Every TV line and every word across the room went to the cloud and was then
        # thrown away, and on a free key the owner's own next sentence waited behind
        # them for the minute's allowance (owner, 2026-11-05: 「免費金鑰辨識語音也要快
        # 一點」). Once the name is heard locally the cloud hears the whole sentence.
        if self._hears_locally_first(pre_verdict):
            self._drop_speculation(early)
            probe = self._transcribe_audio(audio, peak, local_only=True)
            heard = voice_lexicon.normalize_stt_entities(
                _to_traditional(str(probe.get("text") or "").strip()))
            if probe.get("ok") and _fast_wake_match(heard, self.get_name() or "小言",
                                                     aliases=self._current_wake_aliases()):
                self._log("name heard locally - asking the cloud for the whole sentence")
                stt = self._name_confirmed_by_the_cloud(audio, probe)
                if stt is None:
                    self._set_active(False)
                    self.on_status(self._idle_status())
                    return
            else:
                stt = probe
        elif early is not None:
            stt = self._transcribe_audio(audio, peak, live_token, early=early)
        else:
            stt = (self._transcribe_audio(audio, peak, live_token)
                   if live_token else self._transcribe_audio(audio, peak))
        if self._standby:
            stt = self._name_confirmed_while_resting(audio, stt)
            if stt is None:
                self._set_active(False)
                self.on_status(self._standby_status())
                return
        first_pass = self._trusted_partial_for_turn(
            peak, awake=awake, final_result=stt) if live_token else {}
        if self._standby and not self._name_in(stt) and not self._name_in(first_pass or {}):
            # Resting and no name anywhere: nothing more is done with it - no decision, no
            # pace learning from talk not addressed to 小言, no status but resting
            # (2026-11-27).
            self._set_active(False)
            self.on_status(self._standby_status())
            return
        final_confidence = self._stt_candidate_confidence(stt, peak) if stt.get("ok") else 0.0
        if first_pass and (
                not stt.get("ok")
                or final_confidence < STT_RACE_FAST_CONFIDENCE
                or first_pass.get("prefer_over_final")):
            self._log("trusted first-pass selected over conservative final final_conf=%.2f"
                      % final_confidence)
            stt = first_pass
        stt_done = time.time()
        if self._partial_emitted_at:
            self._last_voice_timing["speech_end_to_partial_s"] = round(
                max(0.0, self._partial_emitted_at - submitted), 3)
            self._last_voice_timing["speech_start_to_partial_s"] = round(
                max(0.0, self._partial_emitted_at - submitted + float(dur or 0.0)), 3)
        self._last_voice_timing.update({
            "stt_elapsed_s": round(stt_done - t0, 3),
            "stt_source": str(stt.get("source") or "unknown"),
            "stt_ok": bool(stt.get("ok")),
        })
        latency_metrics.record_recognition(
            success=bool(stt.get("ok")),
            timing=self._last_voice_timing,
            race=self._last_stt_race,
            source=str(stt.get("source") or "unknown"),
            reason=str(stt.get("reason") or ""),
            capture_mode="physical_mic",
            device_id=self._mic_device_id,
        )
        text = _to_traditional(str(stt.get("text") or "").strip())
        avg_lp = float(stt.get("avg_lp", -9.0))
        no_sp = float(stt.get("no_sp", 1.0))
        stt_source = str(stt.get("source") or "unknown")
        self._last_stt_t = time.time()
        if not stt.get("ok"):
            self._log("transcribe failed source=%s reason=%s race=%r"
                      % (stt_source, stt.get("reason"), self._last_stt_race))
            reason = str(stt.get("reason") or "stt_failed")
            if reason in {"stt_backend_busy", "stt_timeout_no_result", "no_stt_result",
                          "stt_service_unavailable"} or _is_infrastructure_reason(reason):
                self._mark_recognition_busy(reason)
            else:
                self._mark_unclear(reason)
            return
        text = str(stt.get("normalized_transcript") or
                   voice_lexicon.normalize_stt_entities(text))
        if not text.strip():
            self._mark_unclear("empty_transcript")
            return
        raw_clean = text.strip("！。，、？!,.?～ ")
        wake_name = self.get_name() or "小言"
        # dur counts only the frames above the speech threshold (0.36 s for a whole
        # sentence); the rate check needs the length of the audio that was heard.
        audio_s = max(_audio_seconds(audio), float(dur or 0.0))
        phantom = _phantom_reason(raw_clean, audio_s, stt_source,
                                  recent=list(getattr(self, "_recent_dispatches", ()) or ()),
                                  local_text=getattr(self, "_last_local_text", ""),
                                  speaking=_own_voice_active(), wake_name=wake_name,
                                  wake_aliases=tuple(self._current_wake_aliases()),
                                  peak=float(peak or 0.0),
                                  owner_voice=(pre_verdict or {}).get("owner") is True)
        self._log("heard source=%s dur=%.2f audio=%.2f peak=%.4f chars=%d%s%s"
                  % (stt_source, float(dur or 0.0), audio_s, float(peak or 0.0), len(raw_clean),
                     (" phantom=" + phantom) if phantom else "", _ears_note(stt)))
        owner_ok = False
        idle_owner = False
        continues_held = False
        verdict: dict = {}
        provider_candidates = list(stt.get("all_candidates") or stt.get("candidates") or [])
        candidate_name_hit = self._name_in(stt, raw_clean)
        if not phantom:
            verdict = pre_verdict
            phantom = self._not_the_owner(audio, verdict)
            if phantom:
                self._log("heard but " + phantom)
            elif (verdict.get("owner") is True and self._name_needed_again()
                    and not candidate_name_hit and not self._pending
                    and not self._never_in_doubt(raw_clean)):
                # The owner's voice - after a long quiet. He may be talking to someone
                # else; the name says he means 小言 (IDLE_NAME_S).
                idle_owner = True
                self._log("owner voice score=%s - nothing said to me for %d min: the name is needed"
                          % (verdict.get("score"), int(IDLE_NAME_S // 60)))
            elif verdict.get("owner") is True:
                # 「如果有聲紋 是否就不用每一句話叫他名字?」: a sentence the voiceprint is
                # sure is the owner's needs no name. Anyone else, or a video, still does.
                owner_ok = True
                self._owner_until = time.time() + OWNER_FOLLOWUP_S
                self._log("owner voice score=%s name not needed" % verdict.get("score"))
            elif (verdict.get("reason") == "unsure"
                    and self._owner_is_still_talking(verdict, raw_clean, peak)):
                # The tail of the owner's own sentence: 「幫我打開 YouTube」 went through
                # and 「播放音樂」, two seconds later at 0.42, was dropped for not saying
                # the name again. Inside the owner's own turn the name is not needed.
                owner_ok = True
                self._owner_until = time.time() + OWNER_FOLLOWUP_S
                self._log("owner continues score=%s" % verdict.get("score"))
            elif self._pending and verdict.get("reason") != "unsure":
                # 「小言幫我把今天的股票狀況」…「打開給我看」: the first half is held,
                # waiting for the rest, and the rest came without the name. With no
                # voiceprint (or a clip too short for it) there is no voice to say
                # otherwise, so the rest of the held sentence is taken. A voice the
                # voiceprint rejects never gets here (not_owner_voice above).
                continues_held = True
                self._log("continues the held sentence (voiceprint: %s)"
                          % (verdict.get("reason") or "no opinion"))
            elif verdict.get("reason") == "unsure":
                self._log("voiceprint unsure score=%s (name needed)" % verdict.get("score"))
                # 「我沒有下 幫我查一下新竹市民生路的實價登錄 這個指令 他自己出現」: 0.87 s
                # of voice came back as 23 characters, the name included, built from
                # the conversation's own places. Nobody says 26 characters a second;
                # from a voice the voiceprint cannot vouch for, that is the recogniser
                # writing, not the owner speaking.
                # 「我希望他是辨識到我的聲音 才送出指令」: below this the voice does not
                # resemble the owner at all (the room measured 0.20-0.24 while the
                # owner is 0.45-0.60). Saying the name is not a way past the
                # voiceprint - it is what the television said too.
                # With the name said, the bar is NAME_SAID_ACCEPT_FROM: the owner
                # across the room was dropped at 0.35 even when calling the name
                # (and so could never be learned), while the room's other voices
                # measured 0.20-0.24.
                from app.voice import voiceprint as _vp

                floor = _vp.NAME_SAID_ACCEPT_FROM if candidate_name_hit else _vp.LEARN_FROM
                score = float(verdict.get("score") or 0.0)
                if score < floor:
                    phantom = "not_the_owner_voice score=%s" % verdict.get("score")
                    self._log("heard but " + phantom)
                elif candidate_name_hit:
                    # 「我沒有叫他設定鬧鐘 他自己跳」 (2026-11-05): a video was playing and its
                    # sound came back as the name + 「幫我設定鬧鐘」 at 0.294, quiet
                    # (peak 0.0275) - accepted, because the name was heard. While something
                    # plays, a voice the voiceprint cannot vouch for only controls the
                    # playback; and the name from a quiet, unsure voice is the room, not
                    # the owner talking to the microphone.
                    body = _strip_wake_name(raw_clean, wake_name)
                    if _media_playing_blocks(self, body):
                        phantom = "unsure_voice_while_media_plays score=%s" % verdict.get("score")
                        self._log("heard but " + phantom)
                        self._remember_stranger(verdict)
                    elif score < _vp.LEARN_FROM and float(peak or 0.0) < UNSURE_NAME_MIN_PEAK:
                        phantom = "unsure_voice_far_from_the_mic score=%s peak=%.4f" % (
                            verdict.get("score"), float(peak or 0.0))
                        self._log("heard but " + phantom)
                voiced = max(float(dur or 0.0), 0.1)
                if not phantom and len(raw_clean) / voiced > UNSURE_MAX_CHARS_PER_VOICED_S:
                    phantom = "unsure_voice_too_many_words chars=%d voiced=%.2f" % (
                        len(raw_clean), voiced)
                    self._log("heard but " + phantom)
        if phantom:
            self._others_until = time.time() + OTHERS_TALKING_S     # a voice that was not ours
            if phantom.startswith(("not_owner_voice", "not_the_owner_voice", "unsure_voice_far")):
                self._note_other_person()                           # ...and it was a person's
            self._set_active(False)
            self.on_status(self._idle_status())
            return
        # A candidate is trusted as conversational context only after the
        # configured wake name matched or while the 3-minute follow-up window is
        # active. Merely being outside explicit standby is not an activation.
        strong = candidate_name_hit or awake or owner_ok or continues_held
        confidence = _confidence_score(
            avg_lp=avg_lp, no_sp=no_sp, peak=peak, strong=strong,
            cloud_ok=stt_source.startswith("cloud:"),
        )
        self._last_confidence = confidence
        self._last_stt_source = stt_source
        decision_text = _strip_wake_name(raw_clean, wake_name) if candidate_name_hit else raw_clean
        only_the_name = candidate_name_hit and self._only_the_name(raw_clean)
        if only_the_name:
            decision_text = ""
        decision = acceptance.decide_candidates(
            [] if only_the_name else provider_candidates,
            fallback_text=decision_text,
            context_entities=tuple(self._stt_context_entities),
            wake_name=wake_name,
            active_conversation=awake or owner_ok or continues_held,
            wake_matched=candidate_name_hit,
            avg_logprob=avg_lp,
            no_speech_prob=no_sp,
            language_hint=str(stt.get("language") or ""),
            confidence=confidence,
            audio_duration_s=float(dur or 0.0),
            peak=float(peak or 0.0),
            trusted_provider=stt_source.startswith(("cloud:", "dedicated:")),
            owner_voice=verdict.get("owner") is True,
        )
        stt["voice_decision"] = decision
        canonical_text = str(decision.text or "").strip("！。，、？!,.?～ ")
        canonical_body = _strip_wake_name(canonical_text, wake_name)
        name_hit = candidate_name_hit
        # 「9/22我沒有上班」: 「可以一」 and 「15萬」 were sent as commands at voiceprint
        # 0.235 and 0.203 - a voice from the room, inside the conversation window the
        # owner's name had opened minutes earlier. The window continues the OWNER's
        # conversation; a voice the voiceprint cannot place still has to say the name.
        if awake and not (name_hit or owner_ok) and not _window_is_still_the_owners(verdict):
            self._log("window left to a voice that is not the owner score=%s"
                      % verdict.get("score"))
            awake = False
        woke = awake or name_hit or owner_ok or continues_held
        stt["normalized_transcript"] = canonical_text
        self._log("utterance decision id=%s status=%s reason=%s chars=%d corrected=%s"
                  % (utterance_id, decision.status, decision.reason, len(canonical_text),
                     str(stt.get("correction_reason") or "none")))
        if decision.status == "needs_confirmation":
            if self._standby:
                self._mark_unclear(decision.reason)
                return
            self._ask_uncertain(canonical_body, decision.confidence, decision.reason)
            return
        if decision.status == "rejected":
            if decision.reason == "weak_wakeword_only":
                self._set_active(False)
                self.on_status(
                    self._standby_status() if self._standby else "聆聽中"
                )
                self._log("weak wake-only rejected silently")
                return
            self._mark_unclear(decision.reason)
            return
        if (canonical_body in transcript_filter._ONE_WORD_ANSWERS and not name_hit
                and not self._pending_uncertain_text and not self._something_to_answer()):
            # 「好」 / 「對」 / 「不」 are answers. With nothing 小言 said lately to answer they
            # are what people say to each other all day - not sent, not answered.
            self._log("one word with nothing to answer - ignored")
            self._set_active(False)
            self.on_status(self._standby_status() if self._standby else "聆聽中")
            return
        if (self._pending_uncertain_text
                and time.time() - float(self._pending_uncertain_t or 0.0) > UNCERTAIN_CONFIRM_TTL_S):
            # 「請確認辨識內容」 is a question about the last sentence, not a door left
            # open: a 「確認」 half an hour later (from anyone - no name is needed to
            # confirm) ran the old guess.
            self._log("uncertain transcript expired unconfirmed")
            self._pending_uncertain_text = ""
            self._pending_uncertain_t = 0.0
        if self._pending_uncertain_text and _is_confirm_turn(canonical_body):
            pending = self._pending_uncertain_text
            self._pending_uncertain_text = ""
            self._pending_uncertain_t = 0.0
            self.on_status("送出語音…")
            self._dispatch_text(pending, "confirmed_uncertain",
                                utterance_id=utterance_id)
            return
        if self._pending_uncertain_text and canonical_body:
            self._pending_uncertain_text = ""
            self._pending_uncertain_t = 0.0
        self._mark_clear_transcript()
        self._learn_pace(utterance_id, canonical_text, verdict, woke, submitted)
        if "Threads" in canonical_body and "Threads" not in self._stt_context_entities:
            self._stt_context_entities.append("Threads")
        if "脆文" in canonical_body and "脆文" not in self._stt_context_entities:
            self._stt_context_entities.append("脆文")
        # 「待機/休息」是低風險指令(只是安靜下來)→ 就算現在不在喚醒窗、也沒先喊名字,
        # 只要整句就是待機命令(可帶名字前綴)就照做。解決:STT 慢導致喚醒窗過期後「待機」失效。
        body0 = canonical_body
        if name_hit:
            self._name_said_at = time.time()
            self._aside_until = 0.0            # the name ends 「talking to someone else」 at once
        # 「不用了」 / 「沒事了」 end a phone call as often as they send 小言 to rest. Heard
        # among other people's talk with no name they are not acted on here: left alone
        # while the owner is talking to someone else, otherwise sent on, and the server
        # reads whom they were for (and rests 小言 when it was). A word that can only be
        # a command - 待機 / 休息 / 安靜 / 閉嘴 / 睡覺 - rests 小言 as it always did, whoever
        # else is in the room: nobody says 「待機」 to a caller.
        among_others = (_PARTING_WORD_RE.match(body0 or "") is not None
                        and not name_hit and not self._name_covers()
                        and (self._someone_else_was_just_heard()
                             or time.time() < float(getattr(self, "_aside_until", 0.0) or 0.0)))
        if not self._standby and _is_standby_command(body0) and not among_others:
            # 「不用了 / 可以了 / 安靜」 from a video or someone in the room put 小言 to
            # rest and stopped the owner's running task. Rest is the owner's word: the
            # name, or a voice the voiceprint is sure of - and while something plays,
            # only the name (the sound from the speakers says these words too).
            if not self._may_rest_by_voice(name_hit, verdict):
                self._set_active(False)
                self.on_status("聆聽中")
                self._log("standby words without the name%s - ignored"
                          % (" while something plays" if verdict.get("owner") is True
                             else " or the owner's voice"))
                return
            self.enter_standby()
            self._log("→ standby (cold)")
            return
        if not name_hit and not owner_ok and _media_playing_blocks(self, canonical_body):
            # Music or a video is playing: the microphone hears its lyrics too
            # (「作詞作曲作詛咒」 arrived as a command). Without the name, only a
            # short command about the playback itself gets through.
            self._set_active(False)
            self.on_status(self._standby_status() if self._standby else "播放中 · 叫我名字再說")
            self._others_until = time.time() + OTHERS_TALKING_S
            self._log("dropped while media plays chars=%d" % len(canonical_body))
            return
        if self._standby and not name_hit:
            # 待機中:只認名字。旁邊的話/雜音一律靜默丟棄,不脈動、不顯示、不當指令。
            self._set_active(False)
            self.on_status(self._standby_status())
            return
        if woke:
            body = canonical_body
            if name_hit and not body:
                self._set_resting(False)
                self._awake_until = 0.0 if self._require_wake() else time.time() + FOLLOWUP_S
                self._bare_name_at = time.time()      # what is said next is this call's command
                self._set_active(False)
                if self._require_wake():
                    self.on_status("我在 · 請連同名字說指令")
                    self._answer_the_name_unless_a_command_follows("我在，請連同名字說指令。")
                else:
                    self.on_status("我醒著了 · 直接講就好")
                    self._answer_the_name_unless_a_command_follows("我在，請說。")
                self._log("wake only chars=%d" % len(canonical_text))
                return
            self._commands_heard = int(getattr(self, "_commands_heard", 0) or 0) + 1
            self._bare_name_at = 0.0
            nm = self.get_name() or "小言"
            if body.startswith(nm):       # 拿掉開頭的名字再判是不是「待機」指令
                body = body[len(nm):].strip("，、。!！?? ")
            if self._left_to_the_others(body, name_hit):
                self._set_active(False)
                self.on_status("你在跟別人說話 · 叫我名字再說")
                return
            self._show_heard_transcript(body)
            if _is_standby_command(body) and not among_others:  # 「待機/休息」→ 休息,只認名字喚醒
                self.enter_standby()
                self._log("→ standby")
                return
            was_standby = self._standby
            self._set_resting(False)       # 名字喚醒 → 解除休息
            if was_standby:
                self.on_standby(False)     # 面板顯示「小言:我醒著,請說」
            self._awake_until = 0.0 if self._require_wake() else time.time() + FOLLOWUP_S
            # 不立刻送出:先進合併緩衝,等你講完(MERGE_QUIET_S 安靜)再合成一句送出——
            # 解決「話沒講完就急著操作」。狀態顯示讓你知道它在等你講完。
            if not self._pending:
                self._pending_first_t = time.time()   # 這串的第一段 → 記時間(合併等待上限用)
            playback = bool(_MEDIA_CONTROL_RE.match(_compact_command(body)))
            if _is_fast_turn(body) or _complete_media_command(body) or playback:
                # 「換一首歌」 is a whole command. It used to join a held fragment
                # (「播一首歌」) and wait for quiet - which never comes while music
                # plays - so it was sent a minute late.
                self._pending = []
                self._pending_utterance_ids = []
                self._pending_t = 0.0
                self.on_status("送出語音…")
                source = (
                    "fast_interrupt" if _is_interrupt_turn(body)
                    else ("fast_media" if (_complete_media_command(body) or playback) else "fast")
                )
                self._send_heard(body, source, utterance_id, verdict, owner_ok)
                return
            if ((not VOICE_MERGE_COMMANDS) and (not _should_buffer_media_fragment(self._pending, body))
                    and not _unfinished_sentence("，".join([*self._pending, body]))
                    and not self._more_is_coming()):
                # A held first half (「幫我把今天的股票狀況」) goes out with the half
                # that finishes it, as one sentence.
                whole = "".join([*self._pending, body]) if self._pending else body
                first_id = (self._pending_utterance_ids or [utterance_id])[0]
                self._pending = []
                self._pending_utterance_ids = []
                self._pending_t = 0.0
                self.on_status("送出語音…")
                # Learn from what the owner really said and really sent - not from a
                # name-only fragment, and not from a sentence that was then rejected.
                self._learn_owner_voice(verdict, whole, peak)
                self._send_heard(whole, "voice", first_id or utterance_id, verdict, owner_ok)
                return
            self._pending.append(body)
            self._pending_utterance_ids.append(utterance_id)
            self._pending_t = time.time()
            self.on_status("聽你說完…")
            return
        # 閒置時聽到的『不是喊名字』的話(別人聊天等):收回剛剛的即時脈動,不當指令
        self._others_until = time.time() + OTHERS_TALKING_S         # talk in the room, not to 小言
        if not idle_owner:
            self._note_other_person()
        self._log("ignored without the name chars=%d" % len(canonical_body))
        self._set_active(False)
        self.on_status("好一陣子沒叫我了 · 叫我名字再說" if idle_owner else "聆聽中")
