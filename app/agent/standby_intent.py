"""Standby intent classifier.

This is intentionally deterministic and conservative. A standby command should
only be a short, explicit request such as "待機" or "先休息"; a longer sentence
that contains work instructions must stay in the normal agent path.
"""

from __future__ import annotations

import re

STANDBY = "standby"

_STANDBY_CUES = (
    "待機", "先待機", "進入待機", "休息", "先休息", "安靜", "先安靜",
    "不用了", "先不用", "沒事了", "晚安", "bye", "掰掰", "daiji", "dai ji",
    "daij", "taiji",
)

# 「我說待機 他辨識代誌」: what speech recognition writes for 待機 in Taiwan. 代誌 is
# also Taiwanese for 「a matter」, so these count only as the WHOLE sentence -
# 「有什麼代誌需要處理」 is a question, not a request to rest.
_STANDBY_HOMOPHONES = ("代誌", "代志", "帶機", "帶幾", "呆機", "待幾", "戴機")

# 「待機休息」 was written 「再機休息」 by the recogniser (installed log, 2026-11-10): the
# homophones above count only as the whole sentence, so it went to the model, which said
# it would rest while the orb went on listening. These are not words of their own, so
# inside a short command they are read as 待機 - and the sentence must then still BE a
# standby command, whole (「現在機場有誤點嗎」 holds 在機 and is nothing of the kind).
_HEARD_FOR_STANDBY = ("再機", "在機", "載機", "帶機", "呆機", "戴機", "袋機")

_TASK_WORDS = (
    "幫我", "幫忙", "請你", "開啟", "打開", "搜尋", "查", "整理", "寫",
    "做", "產生", "下載", "轉成", "發文", "發布", "回覆", "留言", "傳訊",
    "寄信", "刪除", "建立", "排程", "提醒",
    # 「把音樂關掉進入待機狀態」 has work in it before the standby.
    "關掉", "關閉", "暫停", "停止", "音樂", "影片", "下一首", "上一首",
)


def _norm(text: str) -> str:
    return re.sub(r"[\s，。！？!?,.～~]+", "", (text or "").strip().lower())


# The whole sentence has to BE the command. A substring match put 小言 on standby for
# 「安靜的咖啡廳推薦」, 「休息時間到了嗎」, 「晚安的英文怎麼說」 and 「午休休息多久比較好」.
# Around the cue only the name, 你, a softener (先/請/好/那就…) and a closing particle
# are allowed.
# 快點 / 趕快 before it and 「有需要叫你」 after it are said around the command too:
# 「快點待機」「你先待機休息」「你休息 有需要叫你」 reached the model, which said it would
# rest while nothing switched (replay of the owner's requests, 2026-11-07).
# A correction names the command again: 「快點待機」 was heard 「快點開機」, the owner said
# 「是待機」, and it reached the model, which asked whether to put the COMPUTER to sleep
# (installed log, 2026-11-11). 「不是待機」 / 「是不是該休息了」 are not corrections: only
# 不是 followed by 是 (「不是，是待機」) is taken off.
_LEAD_RE = re.compile(r"^(?:你|妳|請|先|好|好的|好了|嗯|那|那就|就|可以|現在|我要你|你可以|你先|去|回去|"
                      r"快點|快|趕快|趕緊|馬上|"
                      r"不是啦是|不是是|不對|我說的是|我是說|我的意思是|我說|我是叫你|我叫你|是叫你|叫你|是)+")
_TAIL_RE = re.compile(r"(?:狀態|模式|一下|一會兒?|吧|了|啦|喔|囉|嘍|好了|去|囉|"
                      r"有(?:需要|事)(?:再|的話|我)?(?:會)?叫你|需要(?:再|的話)?(?:我)?(?:會)?叫你|等等叫你|晚點叫你)+$")
_CORE_CUES = frozenset({
    "待機", "進入待機", "休息", "安靜", "不用了", "先不用", "沒事了", "沒事", "晚安",
    "待機休息", "休息待機", "去休息", "待機去",
    "bye", "byebye", "掰掰", "拜拜", "daiji", "daij", "taiji",
})


def _strip_names(n: str) -> str:
    try:
        from app.voice import wake_names

        rest = wake_names.strip_called_name(n)
    except Exception:  # noqa: BLE001 - the name list is optional here
        rest = n[2:] if n.startswith("小言") else n
    return rest if rest else n


def _core(n: str) -> str:
    n = _strip_names(n)
    if n in _CORE_CUES:
        return n
    stripped = _LEAD_RE.sub("", n) or n
    if stripped in _CORE_CUES:
        return stripped
    stripped = _TAIL_RE.sub("", stripped) or stripped
    return stripped


def is_standby(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    if any(w in t for w in _TASK_WORDS):
        return False
    n = _norm(t)
    if len(n) > 12:
        return False
    if any(_norm(w) in (n, _core(n)) for w in _STANDBY_HOMOPHONES):
        return True
    if n in _CORE_CUES or _core(n) in _CORE_CUES:
        return True
    as_said = n
    for heard in _HEARD_FOR_STANDBY:
        as_said = as_said.replace(heard, "待機")
    return as_said != n and _core(as_said) in _CORE_CUES


def reply(user_title: str = "") -> str:
    who = (user_title or "").strip()
    prefix = f"好的，{who}。" if who else "好的。"
    return f"{prefix}我先進入待機；叫我的名字就會回來。"
