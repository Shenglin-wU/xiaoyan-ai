"""Deterministic local control for the desktop microphone listener."""

from __future__ import annotations

import re

DISABLE = "disable"
ENABLE = "enable"
MUTE = "mute"          # spoken replies off (text only)
UNMUTE = "unmute"

# 「關閉你自己的聆聽」 / 「關閉自己的語音」 matched nothing (the lists were exact
# sentences) and the model answered that it cannot turn anything off. The words
# people use: listening = 聆聽/收音/聽/麥克風; its own voice = 自己的語音/聲音/講話/出聲.
_OFF = r"(?:關閉|關掉|關起來|停止|停掉|不要再?|別再?|暫停|不用再?|先別|取消)"
_ON = r"(?:開啟|打開|開起來|恢復|重新開啟|繼續|可以)"
# A bare 語音 keeps its older meaning (listening), as 「把語音關掉」 always had.
# 「我要他 關閉語音接收 他怎麼會給我圖片?」: 語音接收 / 語音助理 / 語音辨識 were not in
# this list, so the sentence reached the model, which took a desktop screenshot and
# answered that it had gone quiet while the microphone was still on.
# 「把麥克風聲音關掉」 (owner, 2026-11-05) pressed the media pause key instead: 麥克風的聲音
# is what the microphone takes in.
_LISTEN = (r"(?:聽我的?麥克風|聆聽|收音|收我的?音|聽我?(?:說話|講話)?|聽了|麥克風(?:的)?(?:接收|收音|輸入|聲音|收的音)?|語音常駐|常駐語音|常駐聆聽|"
           r"語音輸入|語音接收|語音收聽|接收語音|語音助理|語音辨識|語音識別|語音功能|監聽|語音)")
# 「幫我關閉語音提示」 means its spoken replies; it reached the model, which pressed
# Ctrl+Win+Enter (Windows Narrator). 語音提示 / 提示音 / 語音播報 are its own voice.
_OWN_VOICE = (r"(?:(?:你|妳|自己)的?(?:語音|聲音)(?:回覆|回應|提示|播報)?|聲音|語音回覆|語音回應|"
              r"語音提示|聲音提示|提示音|語音播報|講話|說話|出聲|唸出來|念出來|發出聲音)")
_WHO = r"(?:你|妳|小言)?(?:自己)?的?"
# 「快點關閉你的麥克風收音」 (owner, 2026-11-05 16:39) reached the model, which said the
# microphone was off while it kept listening for two hours: urging words before the
# switch were not allowed, nor 「先把收音關掉」.
# 「希望你不要再聽我的麥克風了」「取消收音」 reached the model without the switch (replay,
# 2026-11-07).
_LEAD = r"^(?:好|那|欸|喂)?(?:小言)?(?:我)?(?:希望|想要|想請|要)?(?:你|妳)?(?:可以|可不可以)?(?:請|麻煩|幫我|先|快點|快|趕快|趕緊|馬上|立刻|現在|直接)*"
_TAIL = r"(?:了|吧|啦|喔|哦|一下|功能|好嗎|好不好|嗎|呢|謝謝)*"
_MUTE_RE = re.compile(rf"{_LEAD}{_OFF}{_WHO}{_OWN_VOICE}{_TAIL}$|{_LEAD}(?:把|將)?{_WHO}{_OWN_VOICE}(?:功能)?{_OFF}{_TAIL}$")
_UNMUTE_RE = re.compile(rf"{_LEAD}{_ON}{_WHO}{_OWN_VOICE}{_TAIL}$|{_LEAD}(?:把|將)?{_WHO}{_OWN_VOICE}(?:功能)?{_ON}{_TAIL}$")
_LISTEN_OFF_RE = re.compile(rf"{_LEAD}{_OFF}{_WHO}{_LISTEN}{_TAIL}$|{_LEAD}(?:把|將)?{_WHO}{_LISTEN}(?:功能)?{_OFF}{_TAIL}$")
_LISTEN_ON_RE = re.compile(rf"{_LEAD}{_ON}{_WHO}{_LISTEN}{_TAIL}$|{_LEAD}(?:把|將)?{_WHO}{_LISTEN}(?:功能)?{_ON}{_TAIL}$")


# 「你自己的語音常駐，然後待機」 is one instruction with two parts: the listening goes
# off and 小言 rests. Only the standby half happened, and the microphone stayed on.
_STANDBY_TAIL_RE = re.compile(
    r"(?:然後|再|並|接著|就)?(?:進入|去|先)?(?:待機|休息|睡覺|睡)(?:狀態|模式|一下|吧|了)?$")


# Speech recognition cuts the end off: 「幫我關閉語音常駐並且待機」 arrived as 「…並且帶」.
# A dangling joining word and up to three characters after it are that cut tail.
_CUT_TAIL_RE = re.compile(r"(?:然後|並且|接著|而且|並|再|就)[^，。]{0,3}$")


def _split_standby(text: str) -> tuple[str, bool]:
    """(the command itself, whether it also asked to rest).

    A trailing 待機 is a second half; a dangling joining word is what speech
    recognition cut off. Neither is trimmed while the sentence already reads as a
    command on its own - 「不要再聽了」 ends in 再聽了 and means exactly what it says.
    """
    compact = _compact(text)
    if _matches(compact):
        return compact, False
    stripped = _STANDBY_TAIL_RE.sub("", compact)
    if stripped != compact and stripped:
        # 「…並且待機」 leaves 「…並且」 behind; the joining word is not the command.
        return (_CUT_TAIL_RE.sub("", stripped) if not _matches(stripped) else stripped) or stripped, True
    cut = _CUT_TAIL_RE.sub("", compact)
    if cut != compact and cut and _matches(cut):
        # Only the part that was heard is acted on; the cut half is not guessed at.
        return cut, False
    return compact, False


def _compact(text: str) -> str:
    return re.sub(r"[\s，,。.!！?？、:：;；]+", "", text or "").casefold()


_DISABLE_EXACT = {
    "不要再聽我說話", "不要聽我說話", "別再聽我說話", "停止聽我說話",
    "停止聆聽", "關閉麥克風", "關掉麥克風", "麥克風關掉",
    "關閉語音常駐", "關掉語音常駐", "停止語音常駐", "不要再收音",
    "停止收音", "關閉收音", "把語音關掉", "語音關掉",
    "關閉語音接收", "關掉語音接收", "關閉你的語音助理", "關閉語音助理",
    "關閉語音辨識", "不要收我的音", "不要再收我的音",
}

_ENABLE_EXACT = {
    "開始聽我說話", "繼續聽我說話", "開啟麥克風", "打開麥克風",
    "麥克風打開", "開啟語音常駐", "打開語音常駐", "開始收音",
}


def _matches(compact: str) -> str | None:
    """The action a compacted sentence reads as, with nothing trimmed."""
    if compact in _DISABLE_EXACT:
        return DISABLE
    if compact in _ENABLE_EXACT:
        return ENABLE
    if _MUTE_RE.match(compact):
        return MUTE
    if _UNMUTE_RE.match(compact):
        return UNMUTE
    if _LISTEN_OFF_RE.match(compact):
        return DISABLE
    if _LISTEN_ON_RE.match(compact):
        return ENABLE
    return None


_MEDIA_SOUND_RE = re.compile(r"youtube|yt|spotify|音樂|影片|歌|電視|播放|video|music", re.I)
_SAYS_IT_IS_MINE_RE = re.compile(r"你|妳|小言|自己|語音|說話|講話|出聲|唸|念")


def classify(text: str) -> str | None:
    compact, _standby = _split_standby(text)
    found = _matches(compact)
    # Bare 聲音 beside a video or song is that sound, not 小言's voice.
    if found and _MEDIA_SOUND_RE.search(text or "") and not _SAYS_IT_IS_MINE_RE.search(compact):
        return None
    return found


_SPLIT_RE = re.compile(r"[，,。；;、\s]+|然後|並且|而且|接著|再幫我|順便")
# What is left of a joining word, or the cut-off start of the next clause.
_JUST_A_JOIN_RE = re.compile(r"[並而且然後接著再就先的了吧嗎帶待]{1,2}")


_TRANSFORM_RE = re.compile(r"翻成|翻譯|譯成|寫成|改寫|潤飾|潤稿|校對|重寫|改成|摘要|整理成|轉成|念出|唸出")


def find_clause(text: str) -> tuple[str | None, str]:
    """(action, the rest of the sentence).

    「關閉你自己的語音常駐，並且，健保費」 matched nothing as a whole, so it reached the
    model - which answered 「語音常駐功能已經關閉」 while the microphone stayed on. The
    switch is deterministic: find its clause, act on it, and leave the rest to be
    answered normally.
    """
    raw = text or ""
    # Material is not a command. 「使用說明寫成：步驟一，打開麥克風，…」 turned the mic
    # on, and 「幫我翻成英文，關掉麥克風」 turned it off and lost the text to translate.
    # Whatever follows a colon is the content being handed over, and a sentence that
    # asks for text to be translated or rewritten is about that text.
    if _TRANSFORM_RE.search(raw):
        return None, ""
    colon = min((i for i in (raw.find("："), raw.find(":")) if i >= 0), default=-1)
    if colon >= 0:
        raw = raw[:colon]
        if classify(raw):
            return classify(raw), ""
    parts = [p for p in _SPLIT_RE.split(raw) if p.strip()]
    if _MEDIA_SOUND_RE.search(raw) and not _SAYS_IT_IS_MINE_RE.search(raw):
        return None, ""
    for i, part in enumerate(parts):
        if len(parts) > 1 and classify(part):
            others = [p for j, p in enumerate(parts) if j != i and not _JUST_A_JOIN_RE.fullmatch(p)]
            return classify(part), "，".join(others).strip("，")
    # No clause on its own: the whole sentence (which tolerates a cut-off ending).
    return classify(raw), ""


def answer(text: str) -> dict | None:
    action = classify(text)
    _, also_standby = _split_standby(text)
    if action == DISABLE:
        message = "好的，麥克風收聽已關閉。需要時可在選單重新開啟語音常駐。"
        if also_standby:
            message = ("好的，我把聆聽關掉、也進入待機了。要再叫我，"
                       "請用對話框打字或在球上按右鍵開啟語音常駐。")
        return {
            "status": "完成",
            "friendly_message": message,
            "steps": [], "confirmation": None, "context_update": {},
            "meta": {"reason": "voice_input_control",
                     "voice_input_action": DISABLE, "enter_standby": also_standby,
                     "tool_loop": False},
        }
    if action in (MUTE, UNMUTE):
        text = ("好，我先不出聲，回覆只用文字；要我再開口就說「開啟語音回覆」。"
                if action == MUTE else "好，我會把回覆念出來。")
        if action == MUTE and also_standby:
            text = "好，我不出聲，也先待機了；叫我的名字就會回來。"
        return {
            "status": "完成",
            "friendly_message": text,
            "steps": [], "confirmation": None, "context_update": {},
            "meta": {"reason": "voice_output_control",
                     "voice_output_action": action,
                     "enter_standby": bool(action == MUTE and also_standby),
                     "tool_loop": False},
        }
    if action == ENABLE:
        return {
            "status": "完成",
            "friendly_message": "好的，麥克風收聽已開啟。",
            "steps": [], "confirmation": None, "context_update": {},
            "meta": {"reason": "voice_input_control",
                     "voice_input_action": ENABLE, "tool_loop": False},
        }
    return None
