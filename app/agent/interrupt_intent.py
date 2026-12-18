"""Interrupt-intent classifier (開發指令 §6 — 停止、取消與中途更正).

While a task is running (or as a new utterance), the user may interrupt to:

  cancel    — 停 / 取消 / 不要了 / 先不要發 / 不要這個
  correct   — 是楊梅，不是台北 / 不是這個，是… (replace a wrong entity/target)
  constrain — 不要開瀏覽器 / 不要用搜尋 (add a constraint, keep the goal)
  redirect  — 換官方資料 / 改用… (switch source/strategy, keep the goal)
  pause     — 等一下 / 先暫停

A focused, pure classifier (like publish_intent) composed by the router; it does
NOT replace understanding. Site-agnostic. The router maps cancel → cancellation
token, and correct/constrain/redirect → a fresh turn that preserves the goal.
"""

from __future__ import annotations

import re
from typing import Any

CANCEL = "cancel"
CORRECT = "correct"
CONSTRAIN = "constrain"
REDIRECT = "redirect"
PAUSE = "pause"

# Order matters: cancel of a publish ("先不要發") must win over a bare 發 elsewhere.
# 「停止發布」 said while a Facebook post was being written was read as a new request
# and the publish authorization stayed in force (owner's log, 2026-11-05).
_CANCEL_PUBLISH = ("先不要發", "不要發", "先別發", "別發了", "先不發", "不要送出", "不要貼",
                   "停止發布", "停止發佈", "停止發文", "停止貼文", "取消發布", "取消發佈", "取消發文",
                   "別發布", "別發佈", "停發", "不發了", "不用發了", "不要PO", "不要po", "先不要PO")
# Phrases that cannot take an object, so they are safe to find anywhere in a short
# utterance. 停止 / 停下 / 請停 are NOT here: 停止付款 / 停止扣款 / 請停止訂閱 are
# ordinary content, and matching them cancelled the task the user asked for.
_CANCEL = ("停一下", "停手", "停吧", "別做了", "不要做了", "算了", "不用了", "不要了",
           "stop", "cancel", "abort")
# 停 and 取消 take objects (停水 / 停電 / 停車 / 停損, 取消訂單 / 取消訂閱 / 取消預約),
# so they are an interrupt only when the object is OUR OWN WORK — nothing at all,
# a particle, or a self-reference like 這次搜尋 / 剛剛那個 / 任務. An allow-list of
# self-references is closed and therefore safe; trying to list the external nouns
# instead is open-ended, which is how 停水通知 and 取消訂單通知信 got cancelled.
_CANCEL_COMMAND_RE = re.compile(
    r"^(?:先|請|麻煩|我|你|快|趕快)*"
    r"(?:停(?:止|下|手|下來)?|取消)"
    r"(?:吧|了|它|掉)?"
    r"(?:(?:這|那|剛剛|剛才|目前|現在|上面|前面)[^，。]{0,4}"
    r"|任務|工作|操作|動作)?$"
)
_PAUSE = ("等一下", "等等", "先暫停", "暫停一下", "先停一下", "稍等", "pause", "hold on")
_CONSTRAIN = ("不要開瀏覽器", "不要用瀏覽器", "不要開網頁", "不要用搜尋", "不要點",
              "不要開新分頁", "不要登入")
_REDIRECT = ("換官方", "改用官方", "用官方資料", "換個來源", "改用", "換一個來源",
             "換成", "改去", "用 api", "用api")
# "不是A，是B" correction pattern words.
_CORRECT = ("不是", "不對", "錯了", "應該是", "我是說", "我指的是")
_CORRECT_HINT = ("是", "，是", "不是台北", "不是這個")


_FILLER = ("先", "請", "好", "了", "吧", "啦", "啊", "喔", "哦", "嗎", "一下", "幫我", "麻煩", "你", "我",
           "就", "快", "趕快", "那", "這", "個", "ok", "okay")


def is_bare_command(text: str) -> bool:
    """Is this sentence nothing but a stop / pause (「停」「先暫停一下」「算了吧」)?

    With nothing running, a stop word inside a longer sentence names something
    else: 「先暫停，然後把那個 YouTube 分頁關掉」 is about the video, and it was
    answered 「目前沒有進行中的工作」 with the video still playing."""
    rest = re.sub(r"[\s，,。.!！?？~～、]+", "", (text or "").lower())
    for word in sorted(_CANCEL + _PAUSE + ("停止", "停下來", "停下", "停", "取消", "暫停"), key=len, reverse=True):
        rest = rest.replace(word, "")
    for word in sorted(_FILLER, key=len, reverse=True):
        rest = rest.replace(word, "")
    return len(rest) <= 2


_CLAUSE_SPLIT_RE = re.compile(r"[，,；;。！!？?\s]+|然後|接著|順便|再幫我")


def rest_after_stop(text: str) -> str:
    """What a stop sentence asks for besides stopping: 「停止發布，FB頁面關掉」 stopped the
    post and the closing of the tab was lost (replay, 2026-11-07). "" when the sentence is
    only the stop."""
    parts = [p for p in _CLAUSE_SPLIT_RE.split(text or "") if p and p.strip()]
    if len(parts) < 2 or not is_bare_command(parts[0]):
        return ""
    rest = "，".join(parts[1:]).strip()
    return "" if is_bare_command(rest) else rest


def _has(text: str, words) -> bool:
    t = text or ""
    return any(w in t for w in words)


def _is_bulk_content(text: str) -> bool:
    """A real interrupt is a SHORT, explicit command (停 / 取消 / 先不要發 / 是楊梅不是
    台北). A message that carries a large PASTED body is not an interrupt — the bare
    keywords 停 / 取消 / 算了 frequently occur INSIDE pasted articles (停下來 / 不停 /
    取消訂閱…) and must never be read as a cancel command. So when the message looks
    like pasted content (multi-line body, or one long paragraph) we never classify
    it as an interrupt; the style-learning / paste path owns it instead.

    Deliberately generous: every genuine interrupt command is a single short line,
    so this only ever fires on a paste."""
    t = (text or "").strip()
    nonempty_lines = [ln for ln in t.splitlines() if ln.strip()]
    if len(nonempty_lines) >= 2 and len(t) >= 40:   # multi-line pasted body
        return True
    if len(t) >= 100:                               # one long pasted paragraph
        return True
    return False


_WORK_AFTER_PAUSE = ("提醒", "幫我", "幫忙", "叫我", "告訴我", "跟我說", "查", "搜",
                     "播", "寫", "發", "整理", "排", "設", "做", "打開", "完成", "記")


def _asks_for_work_after_pause(command: str) -> bool:
    """True when a pause cue is followed by something to do.

    等一下 is a command on its own and an adverb of time in front of a request.
    Only the second one carries a verb after it.
    """
    tail = str(command or "")
    for cue in _PAUSE:
        idx = tail.find(cue)
        if idx >= 0:
            tail = tail[idx + len(cue):]
            break
    if any(word in tail for word in _WORK_AFTER_PAUSE):
        return True
    # Anything said after the cue beyond filler decides instead: 「等等，是楊梅不是台北」
    # is a correction and 「等一下要下雨嗎」 a question - read as a pause, the task stopped
    # with 「好的，先暫停」 and what was said was lost.
    rest = tail
    # 「等等再說」「晚點再說」 only say when: still a pause.
    for w in ("再說", "晚點", "待會", "稍後", "一會兒", "一會"):
        rest = rest.replace(w, "")
    for w in sorted(_FILLER, key=len, reverse=True):
        rest = rest.replace(w, "")
    return len(re.sub(r"[\s\W_]+", "", rest)) >= 2


# 復原 / 改回 are work too: 「還是算了，全部復原」 was read as 「stop」 because of 算了,
# answered 「我正在停止目前的操作」 with nothing running, and nothing was put back.
_WORK_VERBS = ("寫", "擬", "草稿", "製作", "整理", "查", "搜尋", "列出", "給我看",
               "看一下", "計算", "翻譯", "摘要", "比較", "建立", "做一份", "做一個",
               "安排", "設一個", "復原", "還原", "改回", "放回", "恢復原",
               # A new way to do it, not a stop: 「算了，還是用中文回答我」 was answered
               # 「我正在停止目前的操作」 and the language never changed.
               "還是用", "改成", "換成", "改用", "回答我", "回覆我",
               # Changing the draft that must not go out yet: 「改得口語一點，先不要發」
               # was answered 「已停止發布」 and the change was never made.
               "改得", "改短", "改長", "改一下", "潤飾", "修改", "縮短", "精簡", "口語",
               "加上", "加入", "刪掉", "拿掉", "調整")


def _asks_for_work(text: str) -> bool:
    """Does this sentence ask for something to be produced?

    「幫我寫一篇…貼文，先給我看不要發」 was answered 「已停止發布」 and nothing
    was written. The cancel cue was matched anywhere in the sentence, so a
    CONSTRAINT on work still to be done - write it, show me, do not publish - read
    as a cancellation of work in flight, with no task even running. A bare 停 or
    先不要發 asks for nothing and still cancels.
    """
    return any(verb in (text or "") for verb in _WORK_VERBS)


# Said while 小言 is working, these mean 「stop what you are doing」. 「暫停」 alone was not
# on any list: spoken while a page was being operated it was taken as a NEW task, the old
# one was cancelled and 「暫停」 was handed to the model as an instruction - which went on
# clicking through the same job until the owner said it a second time (installed log,
# 2026-11-10: 「我叫他暫停 他還是繼續操作電腦」). With nothing running the same words keep
# their other meanings (「暫停」 pauses the music), so this is asked only about work in flight.
_STOP_LEAD = r"(?:先|請|麻煩|你|妳|我說|我叫你|叫你|快點?|趕快|好了|好|喂|欸|誒|那|就|都|全部)*"
_STOP_TAIL = r"(?:吧|了|啦|啊|呀|喔|哦|好嗎|可以嗎|好不好|一下)*"
_PAUSE_WHILE_RUNNING_RE = re.compile(
    "^" + _STOP_LEAD + r"(?:暫停(?:操作|任務|工作|動作|執行)?|等+(?:一下|會兒?)?|慢著|稍等|hold|pause)" + _STOP_TAIL + "$")
_STOP_WHILE_RUNNING_RE = re.compile(
    "^" + _STOP_LEAD + r"(?:"
    r"停+(?:止|下來?|手)?(?:操作|任務|工作|動作|執行)?"
    r"|中止|中斷|住手|夠了|stop|cancel"
    r"|(?:不要|別|不用|不准|不可以|不能)再?(?:動|點|按|弄|做|操作|繼續|執行|碰|打字|輸入|跑|搞)"
    r"(?:了|下去|電腦|滑鼠|鍵盤|它)*"
    r"|先?不要(?:做|弄|搞)?|先?別(?:做|弄|搞)"
    r"|(?:先)?到這(?:裡|邊|兒)(?:就好|就可以|就行|為止)?|先這樣(?:就好)?"
    r")" + _STOP_TAIL + "$")
# A thing that is playing, named: the pause is for it, not for the work.
_NAMES_WHAT_PLAYS_RE = re.compile(r"音樂|歌|影片|視頻|播放|youtube|yt|聲音|音量|錄影|錄音|鬧鐘|提醒", re.I)


def stops_work_in_flight(text: str) -> str:
    """PAUSE / CANCEL when this short sentence, said while a task runs, tells 小言 to stop
    working; "" otherwise. Not for a sentence that names what is playing (「暫停音樂」) or
    that goes on to ask for something."""
    t = re.sub(r"[\s，,。.!！?？~～、]+", "", (text or "").lower())
    if not t or len(t) > 14 or _NAMES_WHAT_PLAYS_RE.search(t):
        return ""
    if _PAUSE_WHILE_RUNNING_RE.match(t):
        return PAUSE
    if _STOP_WHILE_RUNNING_RE.match(t):
        return CANCEL
    return ""


def classify(text: str) -> dict[str, Any]:
    """Return {is_interrupt, kind, reason, target_hint}. kind is None when the
    utterance is not an interrupt."""
    t = (text or "").strip()
    low = t.lower()
    # Cloud STT may separate every Han character (「取 消」「停 止」).
    # Normalize control-plane commands before classifying them.
    short_command = re.sub(r"[\s，,。.!！?？~～、]+", "", low)
    if len(short_command) <= 16:
        for prefix in ("請幫我", "可以幫我", "麻煩幫我", "幫我", "請", "去"):
            if short_command.startswith(prefix):
                short_command = short_command[len(prefix):].lstrip()
                break

    # 0) A large pasted body is NEVER an interrupt (§2/§3): an explicit interrupt is
    # short. This stops a 停 / 取消 buried inside pasted articles from hijacking a
    # style-learning paste — the paste skill keeps priority.
    if _is_bulk_content(t):
        return {"is_interrupt": False, "kind": None, "reason": "bulk_content_not_interrupt",
                "target_hint": ""}

    # 1) Cancel a pending publish specifically (先不要發) - highest priority, unless
    # the same sentence is commissioning the work the cue is limiting.
    asks_for_work = _asks_for_work(t)
    if _has(short_command, _CANCEL_PUBLISH) and not asks_for_work:
        return _r(CANCEL, "cancel_publish", scope="publish")

    # 2) General cancel / stop. The command form already states the rule precisely -
    # 取消 with our own work as its object - so it decides on its own; the work-request
    # guard applies only to the looser keyword match, where 取消這次搜尋 would otherwise
    # read as a request to search.
    if (_CANCEL_COMMAND_RE.match(short_command)
            or any(w == short_command or short_command.startswith(w)
                   for w in ("stop", "cancel"))):
        return _r(CANCEL, "cancel_task")
    if _has(short_command, _CANCEL) and not asks_for_work:
        return _r(CANCEL, "cancel_task")

    # 3) Pause. 等一下 is both a command and an ordinary adverb of time, so it only
    # counts when nothing is asked after it: 「等一下提醒我看謄本」 is a reminder being
    # booked, and answering it with 「好，先暫停」 loses the request entirely. Same shape
    # as the bare 停 that used to cancel 「幫我寫一份停水通知」.
    if _has(short_command, _PAUSE) and not _asks_for_work_after_pause(short_command):
        return _r(PAUSE, "pause_task")

    # 4) Constrain (keep goal, add a restriction).
    if _has(short_command, _CONSTRAIN):
        return _r(CONSTRAIN, "add_constraint", target_hint=_first_match(t, _CONSTRAIN))

    # 5) Redirect (switch source/strategy).
    if _has(short_command, _REDIRECT):
        return _r(REDIRECT, "switch_source", target_hint=_first_match(t, _REDIRECT))

    # 6) Correction (不是A，是B) — must contain a negation AND a positive cue.
    if _has(short_command, _CORRECT) and ("是" in short_command or "改" in short_command):
        return _r(CORRECT, "correct_entity", target_hint=t)

    return {"is_interrupt": False, "kind": None, "reason": "not_an_interrupt",
            "target_hint": ""}


# Resume a previously-stopped task (§9: 繼續剛才的任務). NOT an interrupt — a
# request to pick the task back up from its last safe checkpoint.
_RESUME = ("繼續剛才", "繼續剛剛", "繼續上次", "繼續任務", "繼續未完成", "接續剛才",
           "接續上次", "繼續剛才的任務", "把剛才的任務繼續", "回到剛才的任務")


def is_resume(text: str) -> bool:
    return _has(text or "", _RESUME)


def _first_match(text: str, words) -> str:
    return next((w for w in words if w in (text or "")), "")


def _r(kind: str, reason: str, *, scope: str = "", target_hint: str = "") -> dict[str, Any]:
    return {"is_interrupt": True, "kind": kind, "reason": reason,
            "scope": scope, "target_hint": target_hint}
