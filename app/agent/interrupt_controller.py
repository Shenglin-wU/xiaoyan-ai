"""Interrupt Controller (開發指令 §1, §4, §5) — the HIGH-PRIORITY channel that
lets a user take over a running task, like talking to a real assistant.

It is independent of the normal Agent Loop: a 停 / 先不要發 / 是楊梅不是台北 typed
(or spoken) while a task runs is NOT queued behind the task and NOT swallowed by a
normal chat response. It is classified immediately into a structured interrupt and
the side effects are applied synchronously:

  cancel / pause        → flip the cancellation token (loop stops between ops)
  abort_publish         → revoke the pending publish authorization AND cancel, so
                          the commit button is never pressed; content is kept
  correct/constrain/redirect → pause the current strategy (cancel) and signal the
                          router to run ONE fresh turn from corrected Task State,
                          without making the user retype the whole instruction

`handle()` returns what the router / API needs to either reply immediately
(cancel/abort/pause) or run a corrected follow-up turn (correct/constrain/redirect).
Modality-agnostic: a voice "停" goes through the exact same path.
"""

from __future__ import annotations

import re

import datetime
import time
from typing import Any

from app.agent import cancellation, interrupt_intent, publish_intent
from app.db import database

# Interrupt types (the brief's enum).
CANCEL = "cancel"
PAUSE = "pause"
CORRECT = "correct"
CONSTRAIN = "constrain"
REDIRECT = "redirect"
ABORT_PUBLISH = "abort_publish"
NEW_TASK = "new_task"      # a fresh substantive instruction typed WHILE a task runs → take over
AMEND = "amend"            # the rest of the sentence that is running, sent a moment later

_FOLLOWUP_TYPES = (CORRECT, CONSTRAIN, REDIRECT)

# Trivial acknowledgements / fillers — NOT a new command (don't cancel the task for these).
_FILLER = {"好", "好的", "嗯", "喔", "哦", "ok", "okay", "謝謝", "感謝", "讚", "棒", "好喔",
           "嗯嗯", "是", "對", "對對", "好啊", "可以", "了解", "收到", "辛苦了"}
# Questions / progress checks / comments said WHILE a task runs — let the task continue,
# do NOT cancel it (the user is asking or commenting, not giving a new instruction).
_QUESTION_CUES = ("嗎", "呢", "幹嘛", "幹嘛", "做到哪", "到哪了", "好了沒", "怎麼樣", "怎樣",
                  "如何", "為什麼", "為何", "在幹", "?", "？", "多久", "還要多")
_COMMENT_CUES = ("不錯", "很好", "很棒", "辛苦", "慢慢來", "不用急", "別急", "加油", "厲害",
                 "沒問題", "沒關係", "哈哈", "呵呵", "嘿嘿", "太慢", "有點慢", "好慢", "很慢",
                 "慢死", "可惡", "唉", "算了吧", "隨便")
# A real NEW instruction usually carries an action/imperative cue.
_ACTION_CUES = ("幫我", "幫忙", "幫", "去", "開", "打開", "查", "搜", "找", "播放", "播", "讀",
                "學", "寫", "改", "換", "上傳", "下載", "刪", "存", "發", "貼", "翻譯",
                "整理", "換成", "改成", "不要", "不是", "重新", "停掉", "取消")


_ACK_RE = re.compile(
    r"謝謝|多謝|感謝|謝了|辛苦了?|太棒|很棒|好棒|超棒|棒|讚|厲害|好快|很快|真快|不錯|很好|好喔|好的|"
    r"了解|知道了|收到|明白|沒問題|ok(?:ay)?|okay|thanks?|thank you|nice|good|cool|嗯+|好+|對+|"
    r"你|妳|您|喔|哦|啦|呀|耶|欸|啊|了|唷|囉|嘍|吼|蛤|哈+|呵+|[\s\W_]+")


def _looks_like_new_command(text: str) -> bool:
    """A real NEW instruction worth taking over for. Deny-list, not allow-list: anything that
    is NOT a filler/ack, NOT a question/progress-check, and NOT a pure comment counts as a new
    instruction — so short real tasks without a listed verb ('台北天氣', '截圖', '設定鬧鐘',
    '把結果寄給我') still take over, while '做到哪了 / 看起來不錯 / 你在幹嘛' do not cancel the task."""
    t = (text or "").strip().strip("。.!！~～、, ，")
    core = t.strip("?？")
    if len(core) < 2 or t.lower() in _FILLER:
        return False
    # Thanks and praise said while it works (「謝謝你」「太棒了」「好快喔」「OK啦」) are not
    # instructions: read as one, the running task was cancelled and run again with
    # 「…，謝謝你」 tacked on - a long edit started over.
    if len(_ACK_RE.sub("", core.lower())) < 2:
        return False
    has_action = any(a in t for a in _ACTION_CUES)
    # A question / progress-check with NO action → not a command ('做到哪了', '還要多久').
    # A polite imperative ('幫我截圖好嗎') keeps its 嗎 but HAS an action cue → still take over.
    if any(q in t for q in _QUESTION_CUES) and not has_action:
        return False
    if any(c in t for c in _COMMENT_CUES) and not has_action:
        return False                            # a pure comment (no action) → not a new command
    return True


def is_new_task_command(text: str) -> bool:
    """Public, side-effect-free takeover classification shared by transports.

    Voice, SSE and pending-confirmation handling must agree on whether a turn is
    a substantive replacement task.  Keeping this decision here prevents a
    second, slightly different command classifier from growing in the router.
    """
    return _looks_like_new_command(text)


# 「幫我在FB發一篇文章」 → 「發布新德」 (running) → 「房地產新聞」 nine seconds later: one
# sentence sent in two pieces. The second piece was taken as a new task, the post was
# stopped and a news list came back (owner, 2026-10-15: 「他沒有記住上下文?」). A
# piece with no action of its own, sent within AMEND_WINDOW_S of the one running, is
# the rest of that one: the follow-up turn runs both together.
AMEND_WINDOW_S = 20.0
_AMEND_MAX_CHARS = 30
_PENDING_AMEND: dict[str, dict] = {}


def _last_user_message(conversation_id: str) -> tuple[str, float]:
    """(text, seconds ago) of the newest user message in this conversation."""
    try:
        rows = database.recent_messages(conversation_id, limit=4, include_time=True)
    except Exception:  # noqa: BLE001
        return "", 1e9
    for row in reversed(rows or []):
        if row.get("role") != "user":
            continue
        try:
            at = datetime.datetime.fromisoformat(str(row.get("created_at") or ""))
        except ValueError:
            return str(row.get("content") or ""), 1e9
        if at.tzinfo is None:
            at = at.replace(tzinfo=datetime.timezone.utc)
        age = (datetime.datetime.now(datetime.timezone.utc) - at).total_seconds()
        return str(row.get("content") or ""), age
    return "", 1e9


# A piece that asks for something of its own is not 「the rest of the sentence」: 「把那個
# 音量調小一點」, said while 「打開YouTube，播放音樂」 was being checked, was joined to it and
# the whole thing run again - a second YouTube tab, forty more seconds (installed log,
# 2026-11-11). The verb list above has no 把 / 調 / 設 / 關.
# Only what CONTROLS the computer or books something: with 「幫我做一張中秋節海報」 running,
# 「字大一點」, 「然後加上日期」, 「還有要放店名」 and 「主題是聲音療癒」 are details of the poster -
# a leading 然後 / 還有 / 把, a bare 聲音 / 設定 / 大一點 made each of them a new task that
# cancelled it (review, 2026-11-11).
_OWN_REQUEST_RE = re.compile(
    r"(?:音量|聲音|亮度)[^，,。]{0,6}(?:大|小|高|低|亮|暗|關|開|調|靜)|(?:調|轉|開|關)[^，,。]{0,4}(?:音量|聲音|亮度)|"
    r"大聲|小聲|靜音|關掉|關閉|關上|截圖|錄影|提醒我|記住|告訴我|唸給")


# ---- a film being cut (background_jobs) -------------------------------------------------
# Words that mean 「stop that film」. None of them is an interrupt by the classifier's
# lists (a bare 停 is, 「停，不要剪了」 is not), so each was a 「new request」 and the film
# went on behind the conversation - the opposite of what was said (review, 2026-11-12).
# Read only while a film job runs for the conversation.
# (算了 / 不要了 are not here: 「算了，還是用中文回答我」 takes back something else.)
# Each pattern is the WHOLE clause. Loose ones stopped the film on 「影片不要停」 (the
# opposite), 「影片是不是停了？」, 「幫我把YouTube的影片暫停」, 「這段不要剪」 (keep a
# segment), 「把背景的下載取消」 and 「取消 明天下午的會議」 (second review, 2026-11-12).
_STOP_WORD_RE = re.compile(r"^(?:停|停下|停下來|停止|先停|先停下|取消)$")
# The verb says WHICH job: 剪 the cut, 翻 the translation, 下載 the download. They were one
# pattern for a day, and with only a film being cut 「不用翻譯」, 「先不要下載」 and 「不要配音」
# - answers about something else, or a detail of the film - stopped the cut (review,
# 2026-11-12). 配音 is a PART of a translation, like 字幕 of a film: a change, not a stop.
_STOP_LEAD = r"(?:那|就|先|都|那支|這支|那部|這部|影片|片子|它|這個|那個|背景的?)*"
_STOP_NOT = r"(?:不要|不用|不必|別|甭|不|停止|取消|先不要|先別)(?:再)?(?:繼續)?"
_STOP_END = r"(?:停|停掉|停下來|停止|取消|不要了|不用了|算了)(?:了|吧|啦|掉|喔)*"
_STOP_NAMED = r"^(?:背景的?)?(?:那支|這支|那部|這部)?(?:%s)(?:先|就|都)?" + _STOP_END + "$"
# 「把下載取消」「翻譯先不要」: the job named first, then told to stop.
_STOP_PUT = r"|^把?(?:背景的?)?(?:那個|這個|那支|這支)?(?:%s)(?:的)?(?:給我)?(?:先)?(?:取消|停掉|停下來|停止|不要|不用)(?:了|吧|啦|掉|喔)*$"
_STOP_KIND_RE = {
    "cut": re.compile(
        "^" + _STOP_LEAD + _STOP_NOT + r"剪(?:輯|片|接|影片|下去)?(?:了|吧|啦|囉|喔)*$|"
        + _STOP_NAMED % "剪輯|剪片|剪接" + _STOP_PUT % "剪輯|剪片|剪接"),
    "translate": re.compile(
        "^" + _STOP_LEAD + _STOP_NOT + r"翻譯?(?:影片|下去)?(?:了|吧|啦|囉|喔)*$|"
        + _STOP_NAMED % "翻譯" + _STOP_PUT % "翻譯"),
    "download": re.compile(
        "^" + _STOP_LEAD + _STOP_NOT + r"(?:下載|載)(?:影片|下去)?(?:了|吧|啦|囉|喔)*$|"
        + _STOP_NAMED % "下載" + _STOP_PUT % "下載"),
}
# 「幫我停止剪輯」「請不要剪了」「麻煩取消下載」: the same words, asked politely. They were
# not stops, so the job named went on behind the conversation (review before 0.1.94).
_POLITE_LEAD_RE = re.compile(r"^(?:請|麻煩|拜託)?(?:你)?(?:幫我|幫忙|給我)?(?:先)?")
# 「全部停掉」「都取消」「背景的停掉」: every job being done for the conversation.
_STOP_EVERYTHING_RE = re.compile(
    r"^(?:把)?(?:背景的?|背景工作|背景的工作)?(?:全部|通通|統統|都|全都)?(?:先)?(?:停掉|停下來|停止|取消)(?:了|吧|啦|掉)*$")
_NAMES_EVERYTHING_RE = re.compile(r"背景|全部|通通|統統|全都|^都")
# What a bare stop names besides the stopping: the kind of job - or something that is
# no job of 小言's at all (music, a song, an alarm).
_KIND_WORDS = (("cut", re.compile(r"剪")), ("translate", re.compile(r"翻|配音|字幕")),
               ("download", re.compile(r"下載|載")))
_NAMES_SOMETHING_ELSE_RE = re.compile(r"音樂|歌|鬧鐘|提醒|計時|錄影|錄音|播放")


def _kinds_named(text: str) -> set | None:
    """The kinds of job a stop sentence names: a set, empty when it names something that
    is no job of these (「音樂不要了」), None when it names nothing (「停」「算了」)."""
    kinds = {kind for kind, said in _KIND_WORDS if said.search(text or "")}
    if kinds:
        return kinds
    return set() if _NAMES_SOMETHING_ELSE_RE.search(text or "") else None
# 「影片先停」「那支不要了」 name no kind of work: whatever is being made of the video
# (never 暫停: that pauses what is playing).
_STOP_THE_VIDEO_RE = re.compile(
    _STOP_NAMED % "影片|片子"
    + r"|^(?:那支|這支|那部|這部)(?:先|就)?(?:停|停掉|停下來|取消|不要了|不用了)(?:了|吧|啦|掉)*$")
# 做 / 弄 / 跑 name nothing: they stop only what is being done IN FRONT right now.
_STOP_DOING_RE = re.compile(
    r"^(?:那個|這個|那支|這支|影片|它)?(?:先)?(?:不要|不用|不必|別|不|先不要|先別)(?:再)?(?:繼續)?"
    r"(?:做|弄|跑|產)(?:下去|影片)?(?:了|吧|啦|囉)*$")
_BARE_STOP_FIRST_RE = re.compile(r"^(?:停|停下|停下來|停止|先停|先停下|取消|算了|等一下|等等)$")
_FIRST_CLAUSE_RE = re.compile(r"^([^，,、。!！]+)[，,、。!！]+\s*(\S.*)$", re.S)
_ASKS_ABOUT_IT = ("嗎", "呢", "?", "？", "是不是", "怎麼", "為什麼", "有沒有", "多久")
# A short sentence about the film being cut is a change to THAT film, however long ago it
# was asked for (the rest-of-the-sentence rule ends after 20 s): the old cut went on behind,
# and the change was made to an older film. Narrow on purpose - replayed over the owner's
# stored requests, 「播放音樂」, 「字幕by索兰威」 (a recogniser's own noise) and 「幫我寫一封
# 信，簡短一點」 must stay what they are: a part of the film has to be NAMED with a word
# that changes it, or the sentence is only 「cut it again」 / a length.
_FILM_PART_NAMED_RE = re.compile(
    r"字幕|標題|封面|配樂|背景音樂|旁白|配音|特效|轉場|片頭|片尾|字體|濾鏡|直式|橫式|直的|橫的|直向|橫向|"
    r"9\s*[:：]\s*16|16\s*[:：]\s*9")
_CHANGE_WORD_RE = re.compile(r"大|小|改|換|不要|不用|拿掉|去掉|關|加|多|少|快|慢|上面|下面|顏色|位置|要有|重新|重做")
_RECUT_RE = re.compile(r"重新剪|重剪|再剪一次|重新做一次")
# 「快一點」 is 「hurry up」, not a change: only longer / shorter, or a length.
_FILM_LENGTH_RE = re.compile(
    r"^(?:影片|片子|整支|長度)?(?:要)?(?:再)?(?:長|短)一點(?:點)?$"
    r"|(?:剪|縮|拉|改)(?:成|到|短到|長到)?\s*[\d一二兩三四五六七八九十半]+\s*秒(?:就好|的)?$"
    r"|(?:剪|縮|拉)(?:成|到|短到|長到)?\s*[\d一二兩三四五六七八九十半]+\s*(?:分鐘|分半)(?:就好|的)?$"
    r"|^[\d一二兩三四五六七八九十半]+\s*秒(?:就好)?$")
_ANOTHER_FILM_RE = re.compile(
    r"另一|另外|別支|下一支|再(?:剪|做)一支|第二支|新的影片|剪好的|上一支|上次|之前|剛剛那支|"
    r"播放|播|放一首|youtube|歌詞|聽|做一|寫一|畫一|產生|生成|"
    # ...or names another kind of thing (「把剛剛那份會議記錄的標題改成…」, 「記事本字體調大
    # 一點」, 「計時器改成5分鐘」, 「信的標題改成請假申請」).
    r"會議|記錄|紀錄|文件|簡報|報告|海報|文章|貼文|表格|試算表|word|excel|ppt|pdf|檔案|那份|這份|那封|這封|那張|這張|"
    r"記事本|鬧鐘|計時器|倒數|信的|封信|寫信|書的|郵件|email|網頁|瀏覽器|視窗|桌面|電腦|手機|簡訊|line|提醒|行程|行事曆",
    re.IGNORECASE)
# What the film was asked for with: the request a change is joined to has to BE one (a
# film started by 「要」, the answer to a question, gave 「要，字幕大一點」).
_A_FILM_REQUEST_RE = re.compile(r"影片|短片|短影音|片子|剪|精華|video|mp4|mov", re.IGNORECASE)
_FILM_TOOLS = ("video_edit", "video_produce")
# Everything that runs as a job behind the conversation, and the kind of work it is: a
# stop is for the kind it names.
_JOB_KIND = {"video_edit": "cut", "video_produce": "cut",
             "video_translate": "translate", "video_download": "download"}
_JOB_TOOLS = tuple(_JOB_KIND)
# A translation's own parts and what it is asked for with - what 字幕 / 標題 are to a film.
_LANGUAGE = r"(?:[英日韓法德泰越西俄]文|[英日韓法德泰越西俄]語|中文|國語|台語|粵語)"
_TRANSLATION_PART_RE = re.compile(
    r"配音|字幕|旁白|男聲|女聲|男生|女生|聲音|語音|語言|翻成|翻譯成|" + _LANGUAGE)
# What a CHANGE to the translation has to name: the translation's own part, or be nothing
# but another language (「改成韓文」「英文就好」). 聲音 / 語音 / 語言 / a language anywhere in
# the sentence were enough for a day, and with a translation in front 「聲音小一點」,
# 「幫我關閉你的語音」, 「用中文回答就好」, 「英文名字改成 Kevin」 each stopped it and ran it
# again with that sentence joined on - 17 of the owner's own stored requests, every one
# about the volume or 小言's voice (review before 0.1.94).
_TRANSLATION_OWN_PART_RE = re.compile(r"配音|字幕|旁白|男聲|女聲|翻成|翻譯成")
_LANGUAGE_SWAP_RE = re.compile(
    r"^(?:那|就)?(?:(?:改成|換成|改|換)" + _LANGUAGE + r"(?:的|版|版本)?(?:就好|好了|就可以|吧)?"
    r"|" + _LANGUAGE + r"(?:的|版|版本)?(?:就好|好了|就可以))$")
_NOT_THE_TRANSLATION_RE = re.compile(
    r"你的|回答|回覆|回我|說話|講話|跟我說|輸入|麥克風|常駐|名字|歌|音量|怎麼|什麼|還是|是不是|哪")
_TRANSLATION_CHANGE_RE = re.compile(r"翻成|翻譯成|改成|換成|別|只要|只留|就好")
_A_TRANSLATION_REQUEST_RE = re.compile(r"翻|配音|字幕|translate|dub", re.IGNORECASE)
# 「幫我把這句話翻成英文」 said while a film is being translated is its own request: it
# names what to translate, or brings the words along.
_OWN_TEXT_TO_TRANSLATE_RE = re.compile(r"這句|那句|這段|那段|句話|段話|這個字|單字|文字|這篇|內容是|[：:「『\"]")
_FILM_CHANGE_MAX_CHARS = 30


def _film_jobs(conversation_id: str, *, attached_only: bool = False) -> list:
    try:
        from app.agent import background_jobs

        jobs = [j for j in background_jobs.running(conversation_id) if j.tool in _JOB_TOOLS]
        return [j for j in jobs if not j.detached] if attached_only else jobs
    except Exception:  # noqa: BLE001
        return []


def _jobs_stopped_by(conversation_id: str, text: str, *, task_running: bool = True):
    """None, or (what the sentence asks besides, the kinds of job it stops)."""
    t = (text or "").strip()
    if not t or len(t) > 40 or any(q in t for q in _ASKS_ABOUT_IT):
        return None
    jobs = _film_jobs(conversation_id)
    if not jobs:
        return None
    running = {_JOB_KIND[j.tool] for j in jobs}
    in_front = {_JOB_KIND[j.tool] for j in jobs if not j.detached}

    def stops(clause: str) -> set:
        c = re.sub(r"[\s，,。.!！~～、]+$", "", clause or "").strip()
        polite = _POLITE_LEAD_RE.sub("", c, count=1)
        kinds = {k for k in running if _STOP_KIND_RE[k].match(c) or _STOP_KIND_RE[k].match(polite)}
        if _STOP_THE_VIDEO_RE.match(c) or _STOP_THE_VIDEO_RE.match(polite):
            kinds |= running
        if _NAMES_EVERYTHING_RE.search(polite) and _STOP_EVERYTHING_RE.match(polite):
            kinds |= running
        if in_front and _STOP_DOING_RE.match(c):
            kinds |= in_front
        return kinds

    kinds = stops(t)
    if kinds:
        return "", kinds
    two = _FIRST_CLAUSE_RE.match(t)
    if not two:
        return None
    first, rest = two.group(1).strip(), two.group(2).strip()
    kinds = stops(first)
    # 「停，幫我查明天天氣」: the stop is for what is in front. A job in front is that; a
    # job behind is, when nothing else is running.
    if not kinds and _STOP_WORD_RE.match(first) and (in_front or not task_running):
        kinds = in_front or running
    if not kinds and _BARE_STOP_FIRST_RE.match(first) and stops(rest):
        # 「停，不要剪了」 with a page job in front and the cut behind: the first word stops
        # what is in front (the interrupt channel's own business) and the rest names the
        # job. Returning nothing here left the cut running.
        return "", stops(rest)
    if not kinds:
        return None
    rest_bare = re.sub(r"[\s，,。.!！~～、]+$", "", rest)
    if stops(rest) or _STOP_WORD_RE.match(rest_bare) or len(rest_bare) < 2:
        return "", kinds | stops(rest)               # 「停，不要剪了」
    if ("translate" in kinds and "translate" in in_front and _TRANSLATION_PART_RE.search(rest)
            and film_change_base(conversation_id, t)):
        # 「翻譯取消，改成只要字幕」: what follows is about the same job - a change to it
        # (film_change_base takes it), not a stop with half a sentence left over. Only
        # when it DOES take it: 「翻譯取消，把字幕檔存到桌面」 was left to nobody and the
        # translation went on behind.
        return None
    return rest, kinds


def _means_stop_the_film(conversation_id: str, text: str, *, task_running: bool = True) -> bool:
    """Do these words stop a job that is being done for this conversation?"""
    return _jobs_stopped_by(conversation_id, text, task_running=task_running) is not None


def _stop_the_film(conversation_id: str, kinds=None, *, in_front_only: bool = False) -> tuple[list[str], bool]:
    """Stop the conversation's jobs of these kinds (every kind when None), in front or
    behind: (their titles, was one of them held by the turn in front).

    `in_front_only`: a CHANGE to the film in front (「字幕大一點」) is about that film. It
    also stopped a cut of another film going on behind, which was then announced as
    「已經照你說的停下來了」 - a film nobody had mentioned."""
    try:
        from app.agent import background_jobs

        tools = tuple(t for t, k in _JOB_KIND.items() if kinds is None or k in kinds)
        held = list(background_jobs.stop_attached(conversation_id, tools=tools))
        if in_front_only:
            return list(dict.fromkeys(held)), bool(held)
        titles = held + [j["title"] for j in background_jobs.cancel(conversation_id, tools=tools)]
        return list(dict.fromkeys(titles)), bool(held)
    except Exception:  # noqa: BLE001
        return [], False


def film_change_base(conversation_id: str, text: str) -> str:
    """The request that started the film STILL BEING CUT in front, when `text` only changes
    that film (「字幕大一點」, 「改成直式的」, 「不要字幕」, 「重新剪一次」); else ""."""
    t = (text or "").strip()
    if not t or len(t) > _FILM_CHANGE_MAX_CHARS:
        return ""
    if _ANOTHER_FILM_RE.search(t) or any(q in t for q in _QUESTION_CUES):
        return ""
    bare = re.sub(r"[\s，,。.!！?？~～、]+$", "", t)
    front = [j for j in _film_jobs(conversation_id, attached_only=True) if not j.stop_requested]
    held = [j for j in front if j.tool in _FILM_TOOLS]
    if held:
        part_changed = bool(_FILM_PART_NAMED_RE.search(t) and _CHANGE_WORD_RE.search(t))
        # 「字幕關掉」「配樂小聲一點」 name the film's own part: not the computer's volume.
        if not part_changed and _OWN_REQUEST_RE.search(t):
            return ""
        if not (part_changed or _RECUT_RE.search(t) or _FILM_LENGTH_RE.search(bare)):
            return ""
        asked_with = _A_FILM_REQUEST_RE
    else:
        # A translation in front: 「不要翻成日文，翻成英文」, 「配音改男聲」, 「不用配音，只要
        # 字幕」. Left to go on behind, the translation the owner had just taken back ran
        # to its end and was announced.
        held = [j for j in front if _JOB_KIND.get(j.tool) == "translate"]
        if not held or _OWN_TEXT_TO_TRANSLATE_RE.search(t) or _NOT_THE_TRANSLATION_RE.search(t):
            return ""
        swap = any(_LANGUAGE_SWAP_RE.match(c) for c in re.split(r"[\s，,。.!！~～、]+", bare) if c)
        if not swap:
            if not _TRANSLATION_OWN_PART_RE.search(t):
                return ""
            if not (_CHANGE_WORD_RE.search(t) or _TRANSLATION_CHANGE_RE.search(t)):
                return ""
        asked_with = _A_TRANSLATION_REQUEST_RE
    base = str(getattr(held[-1], "request", "") or "").strip()
    if len(base) < 4 or not asked_with.search(base) or _bare(base) == _bare(t):
        return ""
    return base


def _job_changed_by(conversation_id: str, text: str) -> tuple[str, set]:
    """(the request to run again with the change, the kind of job the change is to)."""
    base = film_change_base(conversation_id, text)
    if not base:
        return "", set()
    front = [j for j in _film_jobs(conversation_id, attached_only=True) if not j.stop_requested]
    cut = any(j.tool in _FILM_TOOLS for j in front)
    return base, {"cut" if cut else "translate"}


def recut_with_change(conversation_id: str, text: str) -> str:
    """For a turn that starts while a film is being cut in front: when the sentence only
    changes that film, the cut is stopped and the whole request - the one that started it
    plus the change - is returned to run instead. "" otherwise."""
    try:
        base, kinds = _job_changed_by(conversation_id, text)
        if not base:
            return ""
        _stop_the_film(conversation_id, kinds, in_front_only=True)
        return _whole_sentence(base, text)
    except Exception:  # noqa: BLE001
        return ""


def _rest_of_the_running_sentence(conversation_id: str, text: str) -> str:
    """The running message when `text` only continues it; else ""."""
    t = (text or "").strip()
    if not t or len(t) > _AMEND_MAX_CHARS or any(a in t for a in _ACTION_CUES) or _OWN_REQUEST_RE.search(t):
        return ""
    if any(q in t for q in _QUESTION_CUES):
        return ""
    base, age = _last_user_message(conversation_id)
    if not base.strip() or age > AMEND_WINDOW_S or base.strip() == t:
        return ""
    return base.strip()


def taken_over(conversation_id: str) -> bool:
    """Was the running turn stopped by what the owner said next - a new request, the rest
    of the sentence, a correction - which the turn after it answers? Then its own
    「我停下來了」 is not a reply to read or to keep."""
    why = str((cancellation.status(conversation_id) or {}).get("interrupt") or "")
    return why in (NEW_TASK, AMEND, CORRECT, CONSTRAIN, REDIRECT) or cancellation.newer_turn_started()


def _bare(text: str) -> str:
    return re.sub(r"[\s，,。.、！!？?～~]+", "", text or "")


def _whole_sentence(base: str, rest: str) -> str:
    """The running sentence and the piece that continues it, as ONE sentence.

    The orb's voice path joins a piece said within a few seconds onto the sentence still
    running and sends the two together (「…是什麼時間」 + 「要價格多少」). Joined here once
    more it ran as 「…是什麼時間，…是什麼時間要價格多少」 - the request said twice, and a
    third piece then carried both copies (installed log, 2026-11-10). A piece that
    already begins with the running sentence IS the whole sentence."""
    base, rest = (base or "").strip(), (rest or "").strip()
    # Held anywhere, not only at the start: the saved sentence has its fillers taken out
    # (「呃 楊梅民生路」 is kept as 「楊梅民生路」) while the orb's joined text still has them.
    if _bare(base) and _bare(base) in _bare(rest):
        return rest
    return f"{base}，{rest}"


def merged_with_running(conversation_id: str, text: str) -> str:
    """The message to run: the running sentence and its rest together, when this text
    was recorded as the rest of it a moment ago; else `text` unchanged (taken once)."""
    pending = _PENDING_AMEND.get(conversation_id)
    if not pending or (text or "").strip() != pending["rest"]:
        return text
    _PENDING_AMEND.pop(conversation_id, None)
    if time.time() - pending["at"] > 120:
        return text
    return _whole_sentence(pending["base"], pending["rest"])


# 「幫我發文」 running, then 「發布」 nine seconds later: the owner telling it to go on,
# taken as a new task - the post was stopped (「我已經停下來了」) and 「發布」 ran alone
# (2026-11-03). A bare go-ahead for the very action the running request asks for is
# not a new instruction; the running request already carries that authorization.
_GO_AHEAD_RE = re.compile(
    r"^(?:好|好的|ok|對|嗯|那|那就|就|直接|可以|請|幫我|快)?[\s，,、]*"
    r"(?:發布|發佈|發文|發出去|發吧|發|po文|po出去|po|貼出去|貼文|送出|公開)"
    r"(?:吧|了|啦|喔|囉|嘍|出去|就好|即可)?[\s!！。.~～]*$", re.IGNORECASE)


def _goes_ahead_with_running(conversation_id: str, text: str) -> bool:
    if not _GO_AHEAD_RE.match((text or "").strip()):
        return False
    running, age = _last_user_message(conversation_id)
    if not running.strip() or running.strip() == (text or "").strip() or age > 900:
        return False
    level = publish_intent.classify(running).get("level")
    return level in (publish_intent.PUBLISH, publish_intent.FILL_EDITOR)


def _posting_now(conversation_id: str, text: str) -> bool:
    """The running request is an authorized post whose button was found: it is pressed
    in the next seconds.

    「幫我發布」 had found the Threads button and was about to press it when 「手機待機」
    arrived and was taken as a new task: the post was stopped and never went out
    (2026-11-05). In those seconds a new, unrelated request waits for the post; earlier
    in a post (still searching or writing) the newest instruction still takes over, and
    停 / 先不要發 are interrupts that stop it at any point."""
    return cancellation.about_to_post(conversation_id)


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _interrupt_type(intent: dict) -> str:
    kind = intent.get("kind")
    if kind == interrupt_intent.CANCEL and intent.get("scope") == "publish":
        return ABORT_PUBLISH
    return kind


def _mark_publish_cancelled(conversation_id: str) -> None:
    """Persist that THIS task's publish authorization is cancelled (§4/§9), so a
    later「繼續剛才的任務」never silently re-publishes."""
    ts = database.get_task_state(conversation_id)
    if not ts:
        return
    ts["status"] = "publish_cancelled"
    ts["pending_publish_authorization"] = None
    # Also revoke the durable queued publish (任務-FB §十四): a later contextual
    # "OK" must NOT re-authorize a draft the user told us to hold.
    pa = ts.get("pending_action")
    if isinstance(pa, dict):
        pa = dict(pa)
        pa["consumed"] = True
        ts["pending_action"] = pa
    ts["current_stage"] = "cancelled"
    ts["publish_after_approval"] = False
    database.save_task_state(conversation_id, ts)


def handle(conversation_id: str, text: str, *, modality: str = "text",
           confidence: float = 1.0, allow_new_task: bool = True,
           current_generation: int | None = None,
           task_was_running: bool = False) -> dict[str, Any]:
    """Classify and apply an interrupt. Returns:

    {is_interrupt, handled, type, interrupt, task_running, reply,
     needs_followup_turn}.

    needs_followup_turn=True means the router should run ONE loop turn now using
    the corrected/constrained Task State (the goal is preserved; the user does
    not retype it)."""
    intent = interrupt_intent.classify(text)
    st = cancellation.status(conversation_id)
    task_running = st.get("state") in (cancellation.RUNNING, cancellation.CANCELLING)
    # The shared turn core registers the incoming generation before routing so
    # stale provider/browser workers are cancelled immediately.  That same
    # generation is not an "old task" and must never cancel itself when the
    # interrupt classifier sees the current message.
    if current_generation is not None and int(st.get("generation") or 0) == int(current_generation):
        task_running = False
    # The router registers this turn before routing, which overwrites the record of
    # whatever ran before it; it reports what it saw first. Used only to word the
    # reply: the current turn's own token must never be cancelled on its account.
    work_in_flight = task_running or bool(task_was_running)
    said = re.sub(r"[\s，,。.!！?？~～、]+", "", text or "")
    if work_in_flight and (not intent["is_interrupt"]
                           or (intent.get("kind") == CONSTRAIN and said.endswith("了"))):
        # 「暫停」「不要動」「不要再操作了」「先這樣」 said while it works: a stop, not a new
        # task to hand the model (which went on with the job it was told to pause).
        # 「不要點了」 is a stop too - 「不要點」 alone stays a limit on how to go on.
        kind = interrupt_intent.stops_work_in_flight(text)
        if kind:
            intent = {"is_interrupt": True, "kind": kind, "reason": "stop_while_working",
                      "target_hint": ""}
    held_in_front = _film_jobs(conversation_id, attached_only=True)
    if intent["is_interrupt"] and _leaves_the_job_alone(conversation_id, text, intent):
        # 「翻譯是不是快好了」 (不是 + 是 reads as a correction), 「下載不用了」 with only a film
        # being cut: an ordinary sentence. The job goes on behind and the sentence is read
        # like any other (review before 0.1.94).
        intent = {"is_interrupt": False, "kind": None, "reason": "about_a_job_not_a_stop", "target_hint": ""}
    stopped = _jobs_stopped_by(conversation_id, text, task_running=work_in_flight)
    if stopped is not None:
        # 「影片不要剪了」「停，幫我查明天天氣」 with a film being cut: the job named stops
        # (in front or behind); what the sentence asks besides runs as the next turn.
        besides, kinds = stopped
        titles, was_in_front = _stop_the_film(conversation_id, kinds)
        if titles:
            # 「全部停掉」「停，不要剪了」 with other work in front and the film behind: the
            # words stop what is in front too. Only the film was stopped, and the page job
            # went on (review of the fixes, before 0.1.94).
            if task_running and (was_in_front or _stops_everything(text)):
                # Only the turn that holds the job: with a page job in front and a film
                # behind, 「影片不要剪了」 stopped the page job too.
                cancellation.request_cancel(conversation_id)
            cancellation.note_interrupt(conversation_id, CANCEL)
            interrupt = {
                "type": CANCEL, "priority": "high", "target_task_id": conversation_id,
                "modality": modality, "confidence": confidence,
                "payload": {"text": text, "target_hint": "film"}, "received_at": _now_iso(),
            }
            names = "、".join(f"「{t}」" for t in titles)
            out = _out(CANCEL, interrupt, task_running, f"好，{names}我停下來，不繼續做了。", followup=False)
            if besides:
                out = {**out, "needs_followup_turn": True, "rest_text": besides}
            return out
    if not intent["is_interrupt"]:
        # 使用者:打了一句新指令進來時,要『立刻停掉正在跑的舊任務、改做新的』。所以一個實質的新指令
        # (不是「好/嗯」這種附和)出現在任務進行中 → 視為接管:取消舊任務 + 用新指令跑一輪。
        if task_running and _goes_ahead_with_running(conversation_id, text):
            return {"is_interrupt": False, "handled": False, "type": None, "interrupt": None,
                    "task_running": True, "absorbed": True, "needs_followup_turn": False,
                    "reply": "好，正在處理這篇，發好會跟你說。"}
        if allow_new_task and task_running and is_new_task_command(text)                 and _posting_now(conversation_id, text):
            return {"is_interrupt": False, "handled": False, "type": None, "interrupt": None,
                    "task_running": True, "waits_for_running": True,
                    "needs_followup_turn": False,
                    "reply": "這篇正在發，發好我再接著做你這句。要停下這篇就說「先不要發」。"}
        if allow_new_task and task_running and is_new_task_command(text):
            base = _rest_of_the_running_sentence(conversation_id, text)
            if not base:
                # A change to the film being cut in front: cut again with it.
                base, kinds = _job_changed_by(conversation_id, text)
                if base:
                    _stop_the_film(conversation_id, kinds, in_front_only=True)
            if base:
                cancellation.request_cancel(conversation_id)
                cancellation.note_interrupt(conversation_id, AMEND)
                _PENDING_AMEND[conversation_id] = {"base": base, "rest": text.strip(),
                                                   "at": time.time()}
                interrupt = {
                    "type": AMEND, "priority": "high", "target_task_id": conversation_id,
                    "modality": modality, "confidence": confidence,
                    "payload": {"text": text, "target_hint": ""}, "received_at": _now_iso(),
                }
                out = _out(AMEND, interrupt, True, "好，我把這句接到你剛剛那句，一起處理。",
                           followup=True)
                out["merged_text"] = _whole_sentence(base, text)
                return out
            # Work that needs neither the screen nor an answer (a film being cut) goes on
            # behind the conversation instead of being thrown away (background_jobs).
            moved = _goes_on_behind(conversation_id)
            cancellation.request_cancel(conversation_id)
            cancellation.note_interrupt(conversation_id, NEW_TASK)
            interrupt = {
                "type": NEW_TASK, "priority": "high", "target_task_id": conversation_id,
                "modality": modality, "confidence": confidence,
                "payload": {"text": text, "target_hint": ""}, "received_at": _now_iso(),
            }
            return _out(NEW_TASK, interrupt, True,
                        (f"好，「{moved}」我放到背景繼續做，好了通知你；先處理你現在說的。" if moved
                         else "好，我先停下剛剛那件，改做你現在說的。"), followup=True)
        return {"is_interrupt": False, "handled": False, "type": None,
                "interrupt": None, "task_running": task_running, "reply": "",
                "needs_followup_turn": False}

    itype = _interrupt_type(intent)
    interrupt = {
        "type": itype, "priority": "high", "target_task_id": conversation_id,
        "modality": modality, "confidence": confidence,
        "payload": {"text": text, "target_hint": intent.get("target_hint", "")},
        "received_at": _now_iso(),
    }
    cancellation.note_interrupt(conversation_id, itype)

    # 1) Abort a publish: revoke authorization + cancel; the loop won't commit.
    if itype == ABORT_PUBLISH:
        cancellation.revoke_publish(conversation_id)
        _mark_publish_cancelled(conversation_id)
        out = _out(itype, interrupt, task_running,
                   "已停止發布。文章內容目前還保留著，我不會送出。", followup=False)
        return _with_the_rest(out, text)

    # 2) Plain cancel / pause. With nothing running there is nothing to stop, and
    # saying 「我正在停止目前的操作」 to 「先暫停一下，我去倒杯水」 claims work that is
    # not happening.
    if itype in (CANCEL, PAUSE) and not work_in_flight and not interrupt_intent.is_bare_command(text):
        # Nothing to stop, and the sentence asks for more than stopping: it is an
        # ordinary request (「先暫停，然後把 YouTube 分頁關掉」 pauses the video).
        return {"is_interrupt": False, "handled": False, "type": None,
                "interrupt": None, "task_running": task_running, "reply": "",
                "needs_followup_turn": False}
    if itype in (CANCEL, PAUSE):
        cancellation.request_cancel(conversation_id)
        if itype == CANCEL:
            # A recording running on its own is work in flight too: 「停」 stops it.
            try:
                from app.tools import screen_air

                if screen_air.recording():
                    from app.agent import executor

                    res = executor.run_tool("screen_record", {"action": "stop"})
                    return _out(itype, interrupt, task_running, res.summary, followup=False)
            except Exception:  # noqa: BLE001 - the ordinary stop reply still answers
                pass
        if not work_in_flight and itype == CANCEL:
            # Nothing in front, but something goes on behind the conversation: that is
            # what 「停」 means now.
            try:
                from app.agent import background_jobs

                named = _kinds_named(text)
                tools = None if named is None else tuple(t for t, k in _JOB_KIND.items() if k in named)
                stopped = background_jobs.cancel(conversation_id, tools=tools) if tools != () else []
                if stopped:
                    names = "、".join(f"「{j['title']}」" for j in stopped)
                    return _out(itype, interrupt, task_running, f"好，背景的{names}我停掉了。", followup=False)
            except Exception:  # noqa: BLE001 - the ordinary reply still answers
                pass
        if not work_in_flight:
            reply = ("好，目前沒有正在進行的工作，不用停。" if itype == CANCEL
                     else "好，目前沒有進行中的工作，你忙完再叫我就好。")
        elif itype == PAUSE and held_in_front:
            # A film cannot be picked up where it was left: 「我停在目前這一步等你」 was said
            # of a cut that had been thrown away.
            names = "、".join(f"「{j.title}」" for j in held_in_front)
            reply = f"好的，先停下來。{names}做到一半沒辦法接著做，要繼續的時候跟我說，我會重新做一次。"
        else:
            reply = ("好的，我正在停止目前的操作，不會繼續後面的步驟；先前安全完成的部分我保留著。"
                     if itype == CANCEL else "好的，先暫停，我停在目前這一步等你。")
        out = _out(itype, interrupt, task_running, reply, followup=False)
        return _with_the_rest(out, text) if itype == CANCEL else out

    # 3) Correct / constrain / redirect: pause the current strategy and hand back
    # to the router to run one corrected turn from the preserved goal.
    if task_running:
        cancellation.request_cancel(conversation_id)
    reply = {
        CORRECT: "了解，我先停掉原本那條線，照你更正的方向繼續，不用重講。",
        CONSTRAIN: "好的，我照你說的限制調整做法，目標不變。",
        REDIRECT: "好的，我換你指定的來源／做法繼續，目標不變。",
    }.get(itype, "好的，我照你的指示調整後繼續。")
    return _out(itype, interrupt, task_running, reply, followup=True)


_TAG_QUESTION_RE = re.compile(r"(?:好嗎|好不好|可以嗎|可不可以|行嗎|行不行|對嗎|ok嗎)[\s?？。!！~～]*$", re.IGNORECASE)
_CORRECTION_SHAPE_RE = re.compile(r"不是[^，,。]{1,12}[，,]\s*(?:是|而是|我是說|我說)|是[^，,。]{1,12}不是")


def _stops_everything(text: str) -> bool:
    """Do the words stop what is in front as well as the job they name: a stop word said
    first (「停，不要剪了」), or 「全部／都／通通 停掉」 (not 「背景的停掉」)."""
    t = (text or "").strip()
    two = _FIRST_CLAUSE_RE.match(t)
    if two and _BARE_STOP_FIRST_RE.match(two.group(1).strip()):
        return True
    for clause in re.split(r"[，,、。!！]+", t):
        c = _POLITE_LEAD_RE.sub("", clause.strip(), count=1)
        if c and "背景" not in c and _NAMES_EVERYTHING_RE.search(c) and _STOP_EVERYTHING_RE.match(c):
            return True
    return False


def _leaves_the_job_alone(conversation_id: str, text: str, intent: dict) -> bool:
    """A sentence the classifier calls an interrupt that should not end the job being done
    IN FRONT for this conversation: a question about it (是不是 holds 「不是…是」 and read
    as a correction - the reply was 「我先停掉原本那條線」 and the film was gone), or a stop
    that names another kind of thing than any job running (「下載不用了」 with a cut).

    Only with a job in front: with a page job in front and a film behind, 「不是楊梅，是中壢
    好嗎」 is a correction of the page job. And a correction said politely is still one:
    a tag question at the end (好嗎 / 可以嗎) and the 「不是X，是Y」 shape are not questions."""
    jobs = _film_jobs(conversation_id, attached_only=True)
    if not jobs:
        return False
    t = (text or "").strip()
    kind = intent.get("kind")
    if kind in (CORRECT, CONSTRAIN, REDIRECT):
        asked = _TAG_QUESTION_RE.sub("", t)
        return any(q in asked for q in _ASKS_ABOUT_IT) and not _CORRECTION_SHAPE_RE.search(asked)
    if kind == CANCEL and len(t) <= 20:
        named = _kinds_named(t)
        running = {_JOB_KIND[j.tool] for j in jobs}
        if named is not None and not (named & running) and _jobs_stopped_by(conversation_id, t) is None:
            return True
    return False


def _goes_on_behind(conversation_id: str) -> str:
    """The title of the running work that is let go on behind the conversation, or ""."""
    try:
        from app.agent import background_jobs

        return background_jobs.yield_to_background(conversation_id)
    except Exception:  # noqa: BLE001 - then it is stopped, as it always was
        return ""


def let_running_work_go_on(conversation_id: str, text: str) -> str:
    """For a turn that starts while another still runs (the router registers the new turn
    before the interrupt channel reads the sentence, which supersedes the old one at
    once): unless the sentence is a stop, a correction or the rest of the running sentence,
    the old turn's film goes on behind. Returns its title.

    ANY other sentence - a question (「現在幾點」), a thank-you - lets it go on: the old turn
    is superseded whatever the sentence is, and the only thing decided here is whether the
    film dies with it (live: the question was not 「a new task command」 and the cut was
    stopped 23 seconds in)."""
    try:
        stopped = _jobs_stopped_by(conversation_id, text)
        if stopped is not None:
            # 「不要剪了」 is not on the classifier's stop lists: mark the job it names, so
            # the turn being taken over stops it (the interrupt channel then says so).
            from app.agent import background_jobs

            tools = tuple(t for t, k in _JOB_KIND.items() if k in stopped[1])
            if background_jobs.stop_attached(conversation_id, tools=tools):
                return ""
            # The job named goes on behind and is stopped there; what is in front is
            # another piece of work and is let go like any other.
        intent = interrupt_intent.classify(text)
        if intent.get("is_interrupt") and _leaves_the_job_alone(conversation_id, text, intent):
            return _goes_on_behind(conversation_id)
        if intent.get("is_interrupt") or interrupt_intent.stops_work_in_flight(text):
            return ""
        if _rest_of_the_running_sentence(conversation_id, text):
            return ""
    except Exception:  # noqa: BLE001
        return ""
    return _goes_on_behind(conversation_id)


def _with_the_rest(out: dict[str, Any], text: str) -> dict[str, Any]:
    """The stop is done; what the sentence asks besides it runs as the next turn
    (「停止發布，FB頁面關掉」, replay 2026-11-07)."""
    rest = interrupt_intent.rest_after_stop(text)
    if rest:
        out = {**out, "needs_followup_turn": True, "rest_text": rest}
    return out


def _out(itype: str, interrupt: dict, task_running: bool, reply: str,
         *, followup: bool) -> dict[str, Any]:
    # Any interrupt should also stop speech immediately (任務-FB §十四 barge-in): a
    # user saying 停 / 等一下 / 先不要發 must silence the current TTS playback now.
    return {"is_interrupt": True, "handled": True, "type": itype,
            "interrupt": interrupt, "task_running": task_running,
            "reply": reply, "needs_followup_turn": followup, "stop_voice": True}
