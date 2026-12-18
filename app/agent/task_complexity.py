"""Canonical task-complexity decision used by the single chat router.

This module classifies; it never dispatches.  Keeping classification separate
from execution lets architecture checks prove that L0/L1 cannot fall through to
the provider loop while L2-L4 still use the existing single loop.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
import re


class TaskComplexity(str, Enum):
    L0 = "L0_conversational"
    L1 = "L1_deterministic_single_action"
    L2 = "L2_bounded_multi_step"
    L3 = "L3_agentic_research"
    L4 = "L4_cross_app_workflow"


@dataclass(frozen=True)
class ComplexityDecision:
    level: TaskComplexity
    intent: str
    owner: str
    reason: str
    # Set only by `escalate_unresolved`: the L1 owner that was asked first and
    # declined. Its presence means this turn already spent its one escalation,
    # so a decision can never bounce between the deterministic and loop paths.
    escalated_from: str = ""

    def public_dict(self) -> dict:
        out = asdict(self)
        out["level"] = self.level.value
        return out


_STOP_RE = re.compile(r"^(?:請)?(?:停|停止|取消|等一下|先等等|不要做了)[。！! ]*$", re.I)
# Whole sentence: 「好市多今天在不在營業？」 was answered 「我在」.
_HEARING_RE = re.compile(r"^(?:小言|你)?[，, ]*(?:你?有聽到|聽得到|聽見我|你在嗎|在不在|你在不在)"
                         r"(?:我(?:說話)?)?(?:嗎|呢|啊|呀)?[。！!？? ]*$", re.I)
# The words before a greeting are a name (「小言，早安」). Any 24 characters were allowed,
# so 「明早七點叫我起床」 and 「明天七點提醒我起床」 were greetings - answered 「我在」,
# and the alarm was never set. A time or a request to be woken is not a name.
_GREETING_RE = re.compile(
    # Nor is a request: 「幫我寫一封信給老師說晚安」 was a greeting answered 「我在」.
    r"^(?!.*(?:提醒|叫我|叫醒|點|分鐘|小時|明天|明早|今晚|後天|鬧鐘|幫|請|寫|給|說|傳|查|做|找|播|打開))"
    r"(?:[\w\- ]{1,24}[,， ]*)?(?:早安|午安|晚安|你好|嗨|哈囉|起床)[。！! ]*$", re.I)
_TIME_RE = re.compile(
    r"(?:現在幾點|幾點了|今天(?:是)?(?:幾號|幾月|星期|禮拜|週幾)|(?:現在|目前).{0,4}(?:日期|時間)"
    r"|日期是|時間是幾點"
    # lunar dates and festivals are dates too (lunar_calendar answers them offline)
    r"|(?:農曆|陰曆|舊曆).{0,4}(?:幾|日期|哪一天)"
    r"|(?:春節|過年|新年|除夕|元宵|端午|七夕|中元|中秋|重陽)節?(?:是|在)?(?:哪|幾|什麼時候|何時)"
    r"|(?:距離|離)(?:春節|過年|新年|除夕|元宵|端午|七夕|中元|中秋|重陽)節?(?:還有|剩)"
    # calendar arithmetic: which date a named day is, days until a date, days left
    r"|(?:週|周|星期|禮拜)[一二三四五六日天]\s*(?:是)?\s*(?:幾號|幾月幾號|哪天)"
    r"|(?:天後|天前|個月|月\d{1,2}[號日]|\d{1,2}/\d{1,2}|月\d{1,2})\s*(?:是)?\s*(?:星期幾|禮拜幾|週幾|幾號)"
    r"|^(?:請問)?\s*(?:距離|離|到).{1,14}(?:還有|還剩|剩)\s*(?:幾天|多少天)"
    r"|(?:這個月|本月|今年)\s*(?:還)?\s*剩(?:下)?\s*(?:幾天|多少天)"
    r"|(?:聖誕|耶誕|元旦|跨年|情人節|國慶|雙十|兒童節|勞動節|父親節|母親節|萬聖節|光棍節|教師節|和平紀念日)"
    r"節?(?:是|在)?(?:哪|幾|星期|禮拜|什麼時候))",
    re.I,
)
_WEATHER_RE = re.compile(r"(?:天氣|氣溫|會下雨|降雨)", re.I)
# Screenshot wording lives in image_assets, which also has to tell a screen
# capture apart from a drawing request; two lists disagreed and 「截個圖」
# fell between them.
_VERSION_RE = re.compile(r"(?:版本|檢查更新|更新小言|小言更新)", re.I)
_URL_OPEN_RE = re.compile(r"(?:打開|開啟|前往)\s*(?:https?://|www\.)", re.I)
# The `calculate` skill owns AGGREGATE statistics over a list of numbers and
# documents that it is deliberately not an expression calculator. Claiming more
# than the owner delivers is what turns L1 into a dead end: L1 forbids the
# provider, so an over-claimed turn cannot fall through to the loop that could
# have answered it. These cues mirror the skill's own `_STATS_CUES`.
_CALC_RE = re.compile(
    r"(?:平均|均值|中位數|中位|總和|加總|總計|合計|統計|最大值|最小值|加起來)", re.I,
)
_COMPUTER_OP_RE = re.compile(
    "剪貼簿|複製到|貼上|裝了哪些|有裝哪些|安裝了哪些|有什麼軟體|哪些軟體"
    "|開起來的視窗|目前的視窗|切到|設為前景|最前面")
_OPEN_RE = re.compile(
    r"(?:打開|開啟|啟動|播放).{0,30}"
    r"(?:LINE|Chrome|YouTube|Facebook|FB|Gmail|ChatGPT|記事本|Excel|Word|網站|網頁|音樂|資料夾|檔案)"
    r"|(?:YouTube|LINE|Chrome).{0,20}(?:播放|打開|開啟|啟動)",
    re.I,
)
_DOCUMENT_RE = re.compile(
    # A bare 做 / 建 / 寫 needs a quantifier to be a request: 「做一個 Excel」 and
    # 「建一份文字檔」 matched none of the compound verbs, so a deliverable request
    # reached the model with no tools at all. Requiring 一個/一份 keeps 學生報告 and
    # 匯出 was here and 匯入 was not, so 「把客戶名單匯入 Excel」 fell through while
    # 「轉成 PDF」 routed. Both end in a file; which way the preposition points is
    # not what makes one a deliverable. A format word is still required within 30
    # characters, so 「把資料匯入系統」 is untouched.
    r"(?:(?:整理|製作|建立|匯出|匯入|轉成|做成|存成|存到|放進|填進"
    r"|寫成|寫進|寫入|輸出|另存|存檔|產生|生成)"
    r"|(?:做|建|寫|產)\s*(?:一)?\s*(?:個|份|張|支|本|把|則))"
    r".{0,30}"
    r"(?:PDF|Word|Excel|CSV|PPTX?|XLSX?|DOCX?|簡報|表格|試算表|報告|文件|文字檔|檔案)"
    # English asks for the same things. 「Make me a spreadsheet with these expenses」
    # matched nothing, so the turn got no tools and the model answered by printing a
    # markdown table and saying it had made the file — a fabricated completion, which
    # is the one thing this project does not allow.
    r"|(?:make|create|write|generate|build|export|save|turn|convert)\s[^.!?]{0,40}"
    r"(?:spreadsheet|document|report|presentation|slide\s*deck|word\s*file|excel|pdf|csv|docx?|xlsx?|pptx?)",
    re.I,
)
# Installing or learning a skill changes local state, so it is work — but no rule
# said so, and the L2 fall-through left the turn with zero tools. The model could
# then only TALK about installing, which is exactly what it did: 「我現在立刻為你
# 安裝…請稍等我一下」 with nothing installed.
#
# 啟用 / 停用 are deliberately ABSENT: there is no tool and no router path for them,
# and claiming a route the system cannot walk is what turns a classification into a
# dead end or another empty promise.
_SKILL_OP_RE = re.compile(
    # …技能 named explicitly
    r"(?:學(?:起來|會|一下)?|安裝|下載|裝上?|移除|刪除)\s*[「『\"']?[^」』\"'\s]{0,20}[」』\"']?\s*(?:這個)?技能"
    r"|技能\s*(?:學起來|安裝|下載|移除|刪掉)"
    # 「把「早報」學起來」 / 「把第一個學起來」 — the follow-up to a search, where the
    # word 技能 has already been established by the previous turn.
    r"|(?:把|將)?\s*(?:[「『\"'][^」』\"']{1,24}[」』\"']|第[一二三四五六七八九十\d]+個|它|這個|那個)"
    r"\s*(?:技能)?\s*(?:學起來|學會|裝起來|安裝起來)"
    r"|^\s*學第[一二三四五六七八九十\d]+個\s*$",
    re.I,
)


# Running code is work, and no rule said so, so it fell through to the L2 default and
# `chat_or_unknown` — which tool_access_policy read as 「just chatting」 and answered with
# ZERO tools. 「幫我跑一段程式看看結果」 could then only be talked about. The same trap the
# skill-install rule was added for.
#
# The phrasings matter more than the verb: 「執行以下程式碼」 and 「幫我執行下面這段 Python」
# name the object with 這段/以下/下面 rather than a quantifier.
_CODE_EXEC_RE = re.compile(
    r"(?:寫|跑|執行|run)\s*(?:一)?\s*(?:段|支|個|隻|下)?\s*(?:這段|這個|那個|該|以下|下面(?:這段)?)?\s*"
    r"(?:的)?\s*(?:程式碼|程式|code|script|腳本|python)"
    r"|(?:程式碼|程式|python|script|腳本)\s*(?:執行|跑一下|跑跑看|run)"
    r"|用\s*python",
    re.I)


def asks_for_code(text: str) -> bool:
    """Did the user ask, in their own words, for code to be written or run?

    One definition, shared with tool_access_policy. Two copies of 「is this a code
    request」 would disagree the first time one of them was widened.
    """
    return bool(_CODE_EXEC_RE.search(text or ""))


# The deliverable is code itself: written, fixed or explained. Narrower than asks_for_code
# on purpose - it decides whether a whole turn goes to the web chat that writes code, whose
# answer becomes the reply. The hint classifier (ai_tool_router, any 「程式」/「python」 in
# the text) sent 21 of the owner's 1,882 requests there and 14 were not asking for code
# (2026-11-09): 「幫我關掉開機自動啟動的程式」, 「現在開著哪些程式？」, 「Python 最新版本是多少」,
# a python.org link. 「用 Python 幫我算 1 到 100 的總和」 wants the sum - run_python in the loop.
_LANGS = (r"python|javascript|typescript|java|html|css|sql|vba|c\+\+|c#|golang|kotlin|swift|rust|php|"
          r"react|vue|node\.?js|bash|powershell|批次檔|shell\s*script")
_CODE_THING = r"(?:程式碼|程式|code|script|腳本|函式|function|巨集|爬蟲|api|" + _LANGS + r")"
_WRITE_CODE_RE = re.compile(
    r"(?:寫|編寫|撰寫|產生|生成|做|弄|設計|給我|改寫|修正|修改|修好|修一下|debug|除錯|優化|重構)"
    r"[^，,。！!？?\n]{0,12}?" + _CODE_THING
    + r"|(?:解釋|講解|說明|看看|看一下|檢查)[^，,。！!？?\n]{0,6}?(?:這段|那段|下面|以下)[^，,。！!？?\n]{0,4}?"
      r"(?:程式碼|程式|code|" + _LANGS + r")"
    + r"|用\s*(?:" + _LANGS + r")\s*(?:幫我|來)?\s*(?:寫|做|產生|生成)"
    # 「這段程式碼哪裡錯了」: a question about code someone has
    + r"|(?:這段|那段|下面|以下|我的|這個)\s*(?:程式碼|code|" + _LANGS + r")[^，,。！!\n]{0,10}?"
      r"(?:錯|問題|為什麼|怎麼|意思|在做什麼|做什麼用|bug|報錯|跑不)"
    + r"|(?:寫|做|架|設計)\s*(?:一個|一頁|個)?\s*(?:簡單的|基本的|簡易的)?\s*(?:網站|網頁|landing\s*page)",
    re.I)
# A program on this computer, not code to write: 開機程式, 應用程式, 防毒程式, 程式開著.
_PROGRAM_ON_THIS_PC_RE = re.compile(
    r"(?:開機|啟動|應用|安裝|移除|解除安裝|執行中|開著|打開|關掉|關閉|前面|防毒|病毒|更新)[^，,。？?]{0,6}程式(?!碼)"
    r"|程式(?!碼)[^，,。？?]{0,4}(?:開著|在跑|執行中|自動啟動|自動執行|安裝)", re.I)
# A script for a film, a stream or a talk is writing, not code.
_FILM_SCRIPT_RE = re.compile(r"影片|短影音|直播|口播|業配|拍攝|拍片|劇本|講稿|節目|podcast|演講|台詞|分鏡|"
                             r"抖音|reels|youtube|簡報|主持", re.I)
_CODE_BLOCK_RE = re.compile(r"```|^\s*(?:def |class |import |from \S+ import |function |const |let |var |"
                            r"#include|public |SELECT |<html|<div)", re.I | re.M)
_STRONG_CODE_RE = re.compile(r"程式碼|\bcode\b|" + _LANGS, re.I)


# Codes that are not program code: 「幫我做一個 QR code」 is make_qr_code.
_NOT_PROGRAM_CODE_RE = re.compile(r"qr\s*-?\s*code|qrcode|bar\s*code|條碼|驗證碼|折扣碼|優惠碼|序號|"
                                  r"promo\s*code|coupon\s*code|郵遞區號|zip\s*code|dress\s*code", re.I)


# Talk ABOUT writing code is not a request for code. 「我們沒有自己寫自己的程式」 and 「我寫這個
# 其中一個原因就是 API…」 - the owner explaining 小言 to a visitor - each opened a chat with
# Claude in his browser and typed the sentence into it (installed log, 2026-11-11); 「你會
# 寫程式嗎」 is a question about 小言. Somebody stands before the verb as the one who
# writes, and nothing in the clause asks for it.
_SOMEBODY_RE = re.compile(r"我們?|他們?|她們?|你們?|妳|您|人家|公司|同事|老闆|朋友|客戶|有人|大家|自己")
_ASKS_FOR_IT_RE = re.compile(r"幫我|幫忙|幫|請|麻煩|給我|替我|想要|我要|要你|需要|我想|能不能|可不可以|可以|能否|"
                             r"教我|怎麼|如何|為什麼|哪裡", re.I)
_DID_NOT_RE = re.compile(r"沒有|沒|不是|不用|不要|不會|不想|並非")


def _says_somebody_wrote_code(t: str, match: "re.Match[str]") -> bool:
    start = max(t.rfind(ch, 0, match.start()) for ch in "，,。！!？?\n；;") + 1
    lead = t[start:match.start()]                     # what stands before the verb in its clause
    if not _SOMEBODY_RE.search(lead):
        return False                                  # 「寫一個網站」「這段程式碼哪裡錯了」
    return bool(_DID_NOT_RE.search(lead)) or not _ASKS_FOR_IT_RE.search(lead)


def asks_to_write_code(text: str) -> bool:
    """Is the thing asked for code itself (written, fixed or explained)? Not code run for
    its result, not a program on this computer, not a script for a film."""
    t = _NOT_PROGRAM_CODE_RE.sub(" ", text or "")
    if _CODE_BLOCK_RE.search(t):
        return True                     # code pasted in: it is about that code
    if re.search(r"https?://", t) and not _WRITE_CODE_RE.search(re.sub(r"https?://\S+", " ", t)):
        return False                    # a link that happens to hold 「python」
    match = _WRITE_CODE_RE.search(t)
    if not match:
        return False
    if _says_somebody_wrote_code(t, match):
        return False
    strong = bool(_STRONG_CODE_RE.search(t))
    if not strong and _PROGRAM_ON_THIS_PC_RE.search(t):
        return False
    if not strong and "腳本" in t and _FILM_SCRIPT_RE.search(t):
        return False
    return True


# Someone asking 「這是詐騙嗎」 is mid-decision and short of time. The check is local,
# so the only thing standing between them and an answer is whether the turn is
# recognised as work at all.
_SCAM_CHECK_RE = re.compile(
    r"是不是詐騙|是詐騙嗎|詐騙嗎|會不會是詐騙|詐騙訊息|可疑(?:訊息|簡訊|連結|網址)"
    r"|這(?:封|則|個)?(?:簡訊|訊息|連結|網址|email|郵件)?\s*(?:安全嗎|安不安全|有沒有問題|是真的嗎)"
    r"|幫我看看這個(?:連結|網址|訊息|簡訊)"
    r"|我?收到(?:這|一)?(?:封|則|個)?(?:簡訊|訊息|信|郵件|電話).{0,10}(?:是真的嗎|是不是真的|安全嗎|可信嗎)",
    re.I)


def asks_if_scam(text: str) -> bool:
    """The user asks, out loud, whether a message or link can be trusted."""
    return bool(_SCAM_CHECK_RE.search(text or ""))


_RESEARCH_RE = re.compile(r"(?:研究|比較|調查|查新聞|整理資料|市場分析|房市資料|找資料)", re.I)
_CROSS_APP_RE = re.compile(r"(?:發文|發布|送出|上架|填表|表單|回覆留言|私人訊息|跨軟體|登入後)", re.I)
_STYLE_SAMPLE_RE = re.compile(r"(?:學習我的貼文風格|學我這些貼文|以下是我的貼文|貼文樣本)", re.I)


def _calculation_is_deterministic(raw: str) -> bool:
    """Mirror the `calculate` skill's precondition: a stats cue AND >=2 numbers.

    Reuses the skill's own number parser so 「what counts as a number」 has one
    definition. A stats question with no number list (「這個月平均開銷多少」) is
    not something the local skill can answer, so it must stay out of L1.
    """
    from app.agent.skills import calculate

    if calculate.arithmetic(raw) is not None:
        return True                     # a sentence that is only a sum
    if not _CALC_RE.search(raw):
        return False
    from app.agent import data_analysis

    if data_analysis.mentions_a_range(raw):
        return False
    # The data, not every number in the sentence: in 「這 3 個…：35」 the 3 is a count,
    # and counting it routed a one-number message to a skill that then declined it.
    return len(data_analysis.sample_numbers(raw).get("values") or []) >= 2


def _pasted_scam_material(text: str) -> bool:
    """A message someone pasted BECAUSE it worried them.

    The pattern above only catches the question asked out loud - 「這安全嗎」,
    「是詐騙嗎」. People mostly do not ask that; they paste the thing and say
    「幫我看一下」 or nothing at all. 「幫我看這則訊息 說我包裹地址有誤」 -
    the commonest script in Taiwan - was not recognised.

    The detector decides, not a second keyword list: it already knows the scripts
    and scores 0 on 「明天要寄包裹給客戶」. Being wrong here costs a paragraph of
    analysis; being wrong the other way costs someone their money.
    """
    try:
        from app.agent import scam_check

        return len(scam_check.analyse(text or "").get("signals") or []) >= 2
    except Exception:  # noqa: BLE001 - a router hint must never break the turn
        return False


def _books_a_routine(text: str) -> bool:
    from app.agent import routine_intent

    try:
        kind = str(routine_intent.classify(text).get("kind") or "")
        # Stopping a routine BY ITS NAME is the routine route's too, whatever the name
        # holds: 「明天新竹竹北天氣如何 不用做了」 - the phrasing 小言 itself tells people to
        # use - was answered with tomorrow's weather and the routine went on (2026-11-11).
        return kind.startswith("create") or (
            kind == "disable" and bool(routine_intent._existing_routine_named_in(text)))
    except Exception:  # noqa: BLE001 - classification must never fail a turn
        return False


def _asks_about_own_version(raw: str) -> bool:
    """A question about 小言's own version / update - not any sentence with 版本 in it.

    「…另外也給我一份橫的 YouTube 版本跟封面」 (a video edit) and 「Python 最新版本是多少」
    were labelled product_version_inquiry here while the route that answers version
    questions (product_update_intent) rightly declined both; the turn then took a detour
    through the 「unresolved L1」 escalation carrying the wrong intent. The answering
    route decides, or the sentence is about 小言 itself (你 / 小言), or it is the bare word.
    """
    if not _VERSION_RE.search(raw):
        return False
    from app.agent import product_update_intent

    return bool(product_update_intent.classify(raw) or re.search(r"你|小言", raw) or len(raw) <= 6)


def classify(text: str, *, intent: str = "") -> ComplexityDecision:
    """Return the one authoritative complexity/owner decision for a turn.

    Asked up to a dozen times with the same sentence in one turn (the deliverable gate,
    task_semantics, the router), each time re-reading the skills: inside a turn the
    decision is made once (turn_memo). The decision is frozen, so it can be shared."""
    from app.agent import turn_memo

    return turn_memo.once("task_complexity", (text, intent), lambda: _classify(text, intent=intent))


def _classify(text: str, *, intent: str = "") -> ComplexityDecision:
    raw = (text or "").strip()
    canonical = (intent or "").strip()

    from app.agent import attachments
    if attachments.has(raw):
        # Attached files are material to examine; only the loop's tools can read them.
        return ComplexityDecision(TaskComplexity.L2, "attached_material", "agent_loop",
                                  "attached_material")
    if _STOP_RE.search(raw):
        return ComplexityDecision(TaskComplexity.L1, "interrupt", "interrupt_controller", "explicit_interrupt")
    if _HEARING_RE.search(raw):
        return ComplexityDecision(TaskComplexity.L0, "hearing_check", "local_conversation", "hearing_check")
    if _GREETING_RE.search(raw):
        return ComplexityDecision(TaskComplexity.L0, "greeting", "local_conversation", "greeting")
    if _asks_about_own_version(raw) or canonical in {"product_version_inquiry", "product_update",
                                                     "release_status_inquiry"}:
        return ComplexityDecision(TaskComplexity.L1, canonical or "product_version_inquiry", "product_control", "product_control")
    if _STYLE_SAMPLE_RE.search(raw):
        return ComplexityDecision(TaskComplexity.L2, "style_learning", "agent_loop", "bounded_style_sample")
    # Compound goals outrank a single embedded verb such as "open" or "find".
    # Otherwise "open Facebook and research..." would be truncated into L1.
    if _CROSS_APP_RE.search(raw) or canonical in {
        "publish_content", "fill_editor", "social_post", "delete_files",
    }:
        return ComplexityDecision(TaskComplexity.L4, canonical or "cross_app_workflow", "agent_loop", "external_workflow")
    if asks_for_code(raw):
        return ComplexityDecision(TaskComplexity.L2, "code_execution", "agent_loop",
                                  "code_execution_requested")
    # Teaching a skill IS installing one. 「教你一個技能…以後我說「下班了」…提醒我明天早上
    # 九點打卡」 was read as a routine (提醒 + a time), a positive multi-step reason, so
    # the teach skill was not allowed to claim it and nothing was ever installed.
    from app.agent.skills import teach_skill as _teach_skill

    if _SKILL_OP_RE.search(raw) or any(cue in raw for cue in _teach_skill._TEACH_CUES):
        return ComplexityDecision(TaskComplexity.L2, "skill_operation", "agent_loop",
                                  "skill_install_or_removal")
    if _RESEARCH_RE.search(raw) or canonical in {"research", "decision_support", "financial_guidance"}:
        return ComplexityDecision(TaskComplexity.L3, canonical or "research", "agent_loop", "research_or_reasoning")
    if _DOCUMENT_RE.search(raw) or canonical in {
        "save_result", "organize", "make_table", "read_document", "creative_generation",
    }:
        return ComplexityDecision(TaskComplexity.L2, canonical or "bounded_multi_step", "agent_loop", "bounded_deliverable")
    # Booking a routine outranks the words inside it. 「每天早上9點提醒我看天氣」 was
    # read as a weather question - 天氣 - so the skill layer never ran and the routine
    # was never made; today's weather was answered instead.
    if _books_a_routine(raw):
        return ComplexityDecision(TaskComplexity.L2, "routine", "agent_loop", "schedule_requested")
    # The words after 「翻成英文：」 / 「唸給我聽：」 are material, not a question about
    # the time or the weather (「…：今天天氣真好」 was answered with a forecast).
    from app.agent import understanding as _understanding

    if _understanding._TRANSFORM_RE.search(raw):
        return ComplexityDecision(TaskComplexity.L2, "transform_text", "agent_loop", "material_to_transform")
    if _TIME_RE.search(raw):
        return ComplexityDecision(TaskComplexity.L1, "time", "direct_local_tasks", "time_or_date")
    if _WEATHER_RE.search(raw):
        return ComplexityDecision(TaskComplexity.L1, "weather", "weather_direct", "weather")
    from app.agent import image_assets

    if _SCAM_CHECK_RE.search(raw) or _pasted_scam_material(raw):
        # A new capability with no rule is a capability with no tools: the same trap
        # code execution fell into. check_scam_signals exists and is local.
        return ComplexityDecision(TaskComplexity.L2, "scam_check", "agent_loop",
                                  "scam_check_requested")
    if image_assets.wants_image_edit(raw):
        # remove_background exists and was unreachable: the request matched the bare
        # word 圖 and was answered as a drawing request. Editing a picture is work.
        return ComplexityDecision(TaskComplexity.L2, "image_edit", "agent_loop",
                                  "image_edit_requested")
    if image_assets.is_screenshot_request(raw):
        return ComplexityDecision(TaskComplexity.L1, "screenshot", "direct_local_tasks", "screenshot")
    if _calculation_is_deterministic(raw):
        return ComplexityDecision(TaskComplexity.L1, "calculation", "calculate_skill", "local_calculation")
    # One owner for 「is this a local file lookup」: local_file_intent. This rule used
    # to carry its own looser copy (any folder word within 20 characters of 找), so a
    # web task the parser had already declined -- 「幫我找一個免費的線上工具…電腦裡沒有
    # 剪輯軟體…先不要上傳任何檔案」 -- was still stamped L1 and handed to the local route,
    # and L1 never lets the model see the turn. Two hands on one boundary disagree.
    from app.agent import local_file_intent

    if (canonical == "local_file_search" or local_file_intent.parse(raw).matched
            or local_file_intent.names_a_local_open(raw)):
        return ComplexityDecision(TaskComplexity.L1, "local_file_search", "direct_local_tasks", "local_file_scope")
    if canonical in {"open_app", "play_media", "open_result"} or _OPEN_RE.search(raw) or _URL_OPEN_RE.search(raw):
        return ComplexityDecision(TaskComplexity.L1, canonical or "open_app", "direct_local_tasks", "direct_action")
    # Operating this computer, named plainly. 「把…複製到剪貼簿」 and 「我電腦有裝
    # 哪些軟體」 fell through to semantic_response_required, which tool_access_policy
    # reads as conversation and answers with ZERO tools - so the model said 「我目前
    # 沒有操作這臺電腦工具的權限」 (it has both) and 「請稍等幾秒」 (nothing ran).
    # A deterministic route here is what keeps the tools, per this module's own rule.
    if _COMPUTER_OP_RE.search(raw):
        return ComplexityDecision(TaskComplexity.L2, "computer_operation", "agent_loop",
                                  "names_a_computer_operation")
    # A phrase the user taught is work, but only where nothing else recognised the
    # message. A taught skill was installed with its trigger 「下班了」, and saying it
    # got 「辛苦了」: the fall-through below carries no tools. Checked here, last, so a
    # skill whose name happens to be an ordinary word never takes a research or
    # document request away from the rule that owns it.
    from app.skills import runtime as _skill_runtime

    if _skill_runtime.triggered_skill(raw) is not None:
        return ComplexityDecision(TaskComplexity.L2, "skill_trigger", "agent_loop",
                                  "taught_skill_trigger")
    # Unknown free-form conversation needs language reasoning and is therefore L2,
    # not L0.  L0 is deliberately limited to conversations answerable locally.
    return ComplexityDecision(TaskComplexity.L2, canonical or "chat_or_unknown", "agent_loop", "semantic_response_required")


def handed_to_the_model(decision: ComplexityDecision) -> ComplexityDecision:
    """The owner said the fixed answer to this sentence was wrong (route_lessons): the
    turn takes the one loop, whatever shortcut the words would have claimed."""
    if decision.level not in {TaskComplexity.L0, TaskComplexity.L1}:
        return decision
    return ComplexityDecision(TaskComplexity.L2, decision.intent, "agent_loop",
                              "owner_said_the_fixed_answer_was_wrong", escalated_from=decision.owner)


def is_provider_forbidden(decision: ComplexityDecision) -> bool:
    return decision.level in {TaskComplexity.L0, TaskComplexity.L1}


def escalate_unresolved(decision: ComplexityDecision) -> ComplexityDecision:
    """Hand an L1 turn no deterministic owner could deliver to the agent loop.

    This is a classification correction, not a fallback path: the shortcut was
    claimed by mistake, so the turn rejoins the one loop it should have taken.
    Only L1 escalates — an L0 conversational turn has nothing to execute — and
    an already-escalated decision is returned unchanged.
    """
    if decision.level != TaskComplexity.L1 or decision.escalated_from:
        return decision
    return ComplexityDecision(
        TaskComplexity.L2,
        decision.intent,
        "agent_loop",
        "deterministic_owner_unresolved_escalated",
        escalated_from=decision.owner,
    )
