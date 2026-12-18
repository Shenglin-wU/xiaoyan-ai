"""Capability-inquiry intent — the user META-asks "這個你自己做，還是要上網找 AI？".

This is NOT a request to DO the task; it's a question about the routing decision. We
answer it locally (no LLM round, quota-free, instant) using the same ai_tool_router
brain that the loop uses, so the answer is consistent with what 小言 would actually do.

Kept deliberately narrow: it only fires on an explicit doer/routing question (mentions
自己/內建/上網/找 AI/哪個 AI + a question marker), so a plain "幫我畫一張圖" or "你會做簡報嗎"
still flows to the real task path instead of being answered as meta-talk.
"""

from __future__ import annotations

import re

from app.agent import ai_tool_router as R

# Markers that the user is asking WHO does it (小言 itself vs a web AI), not asking to
# do it. Any one of these + a question marker qualifies.
# No bare 「你自己」: it asks about anything at all - 「你覺得你自己幽默嗎」 was answered
# with the list of what is built in. 自己做 / 自己會 / 自己能 still name the question.
_ROUTING_MARKERS = (
    "自己做", "自己會", "自己能", "內建", "上網找", "上網搜", "找 ai", "找ai",
    "找別的", "別的 ai", "別的ai", "哪個 ai", "哪個ai", "哪一個 ai", "用哪個", "哪個工具",
    "是你做還是", "你來做還是", "要不要上網", "需要上網", "要用別的",
)
_QUESTION_MARKERS = ("嗎", "還是", "哪", "?", "？", "呢")
_GENERAL_CAPABILITY_MARKERS = (
    "你可以做什麼", "你能做什麼", "你會做什麼",
    "你有哪些功能", "你有什麼功能",
    "可以幫我做什麼", "能幫我做什麼",
)


# The whole question, in the ways people ask it: 「你能幫我做哪些事？」 missed the fixed
# markers and went to the model - 81 s on a busy free key (benchmark, 2026-11-07). The
# sentence must END there: 「你能幫我做一份簡報嗎」 is a task.
_GENERAL_QUESTION_RE = re.compile(
    r"^(?:請問|那|所以)?(?:你|妳|小言)?(?:現在|到底|平常|目前)?(?:可以|能|會|能夠)?(?:幫我|幫忙|替我|為我|幫)?"
    r"(?:做|幹|處理)(?:些)?(?:什麼|哪些|啥|甚麼)(?:事情?|工作|功能)?(?:呢|啊|呀|嗎)?[？?。！!～~\s]*$"
    r"|^(?:你|妳|小言)(?:會|能)(?:做)?(?:什麼|哪些|啥|甚麼)(?:事情?|功能)?(?:呢|啊|呀)?[？?。！!～~\s]*$"
    r"|^(?:你|妳|小言)有(?:什麼|哪些|甚麼)(?:功能|本事|能力|用處)(?:呢|啊)?[？?。！!～~\s]*$")


# The same question put to someone else, or with 「做到 / 做得到」: 「告訴他你能做到什麼」
# (heard as 「告訴你們做到什麼」) went to the model, which listed a dozen things from the
# few tools it had been handed for that turn (installed log, 2026-11-11).
_TELL_WHAT_YOU_CAN_RE = re.compile(
    r"^(?:請|那|所以|來)?(?:你|妳|小言)?(?:自己)?(?:告訴|跟|和|向|介紹給?|說給|講給)(?:我|他|她|他們|她們|大家|客人|客戶|朋友|我們)?"
    r"(?:聽|說|講|看|知道|介紹)?(?:一下)?[，, ]*(?:你|妳|你們|小言)?(?:到底|現在|目前|平常|都)?(?:可以|能|會|能夠)?"
    r"(?:幫忙|幫人|幫我|幫他)?做(?:到|得到)?(?:些)?(?:什麼|哪些|啥|甚麼)(?:事情?|工作|功能)?(?:呢|啊|呀|嗎|吧)?[？?。！!～~\s]*$"
    r"|^(?:請|那)?(?:你|妳|小言)?(?:自我)?介紹(?:一下)?(?:你|妳)?(?:自己)?(?:的|有什麼|有哪些)?(?:功能|能力|本事)(?:吧|呢)?[？?。！!～~\s]*$"
    r"|^(?:你|妳|你們|小言)(?:到底|現在|目前)?(?:可以|能|會)?做(?:到|得到)(?:些)?(?:什麼|哪些|啥|甚麼)(?:事情?|程度)?(?:呢|啊|呀)?[？?。！!～~\s]*$"
    r"|^(?:你|妳|小言)?(?:的)?功能(?:到底)?有(?:什麼|哪些|多少|幾[個項種])(?:呢|啊)?[？?。！!～~\s]*$")


def is_inquiry(text: str) -> bool:
    t = (text or "").lower().strip()
    if not t or len(t) > 60:  # long messages are real tasks, not a meta-question
        return False
    if (any(marker in t for marker in _GENERAL_CAPABILITY_MARKERS) or _GENERAL_QUESTION_RE.search(t)
            or _TELL_WHAT_YOU_CAN_RE.search(t)):
        return True
    if not any(m in t for m in _ROUTING_MARKERS):
        return False
    return any(q in t for q in _QUESTION_MARKERS)


def is_general_question(text: str) -> bool:
    """「你能幫我做什麼」 - about what 小言 IS, not about who does one task."""
    t = (text or "").lower().strip()
    return bool(t) and (any(m in t for m in _GENERAL_CAPABILITY_MARKERS)
                        or bool(_GENERAL_QUESTION_RE.search(t)) or bool(_TELL_WHAT_YOU_CAN_RE.search(t)))


# Looser: the sentence is ABOUT what 小言 can do without being that plain question
# (「你除了查資料還會什麼」「你的功能只有這些嗎」). It goes to the model - with the whole
# catalogue, so the answer is not made from the handful of tools that turn carries.
_ABOUT_ABILITIES_RE = re.compile(
    r"(?:你|妳|你們|小言)[^，,。？?]{0,10}(?:還會|還能|還可以|會什麼|會哪些|能力|功能|本事|做到|做得到|辦得到|辦到)"
    r"|(?:^|[，,。？?\s]|的|實際|使用|可用|能用|所有|全部|這些)(?:功能|能力)[^，,。？?]{0,6}"
    r"(?:只有|就這些|這麼少|有哪些|有什麼|有多少|幾[個項種])"
    r"|(?:通用|全能|萬能|什麼都(?:會|能|可以))[^，,。？?]{0,8}(?:嗎|吧|ai|agent|助理|管家)", re.I)


# Whose abilities? 「幫我查iPhone 17的相機功能有哪些」, 「Excel的樞紐分析功能有什麼用」 and
# 「你們公司的產品功能有哪些，幫我做成簡報」 are about something else, and 「你能力很好，幫我查
# 明天台北天氣」 is a request with a compliment in front: each was read as a question about
# 小言 and lost its lookup (review, 2026-11-11).
_WHOSE_RE = re.compile(r"([^\s，,。？?的]{1,8})的[^，,。？?的]{0,8}(?:功能|能力)")
_XIAOYANS_RE = re.compile(r"(?:你|妳|小言|自己|ai|助理|管家|agent|這(?:個|套)?(?:軟體|程式|app|系統))$", re.I)
_ASKS_FOR_WORK_RE = re.compile(
    r"(?:幫我|幫忙|請你?|麻煩你?)[^，,。？?]{0,4}(?:查|搜|找|做成|寫|整理|訂|打開|開啟|播|算|翻|寄|傳|下載|安裝)")


def _someone_elses(text: str) -> bool:
    found = _WHOSE_RE.search(text)
    if not found:
        return False
    owner = found.group(1)
    if _XIAOYANS_RE.search(owner):
        return False
    try:
        from app.voice import wake_names

        if any(n and n.lower() in owner.lower() for n in wake_names.variants()):
            return False
    except Exception:  # noqa: BLE001 - the name list is optional here
        pass
    return True


def is_about_abilities(text: str) -> bool:
    t = (text or "").strip()
    if not t or len(t) > 80 or not _ABOUT_ABILITIES_RE.search(t):
        return False
    return not (_someone_elses(t) or _ASKS_FOR_WORK_RE.search(t))


def _on_hand() -> set[str]:
    """The tools this computer really offers now (the same gate the model's list passes)."""
    try:
        from app.tools import registry

        registry.ensure_loaded()
        return set(registry.exposed_tool_names())
    except Exception:  # noqa: BLE001 - never fail a question about yourself
        return set()


# What 小言 is, said first: a general-purpose agent on this computer - not a list of
# features. Owner, 2026-11-11: 「我要他是通用型 AI AGENT，但怎麼會告訴我搜尋房地產資訊、抓取
# 比價資料、下載網頁檔案？還有他的實際能使用功能只有 13 項？」 - the model had answered from
# the few tools that turn carried, slanted to the owner's trade, and the voice read the
# list's length out as 「共 13 項」.
OPENING = ("只要是你坐在電腦前用鍵盤、滑鼠、瀏覽器做得到的事，都可以直接交給我——"
           "我會自己找方法、開程式、開網頁把它做完。例如：")
CLOSING = ("這些只是例子，沒列到的也可以直接說，我會想辦法做；真的做不到會直說，不會假裝做完。"
           "發文、付錢、刪東西這類事，我一定先問你。")
# Heard, not read: no list and no count - 「共 13 項」 was heard as 「it has 13 functions」.
SPOKEN = ("只要是你在電腦前用鍵盤、滑鼠、瀏覽器做得到的事，都可以交給我：查資料、操作網頁和程式、整理檔案、"
          "做文件和簡報、做圖、剪影片、寫程式、排提醒、發文都行。畫面上有例子，沒列到的也可以直接說。")

# (tools it needs - any one of them; () = the model itself; an everyday way to say it)
_CATALOGUE = (
    (("web_search", "weather", "exchange_rate"),
     "・查資料、問問題：「明天會下雨嗎」「美金現在多少」「幫我比較這兩款手機」「這封簡訊是不是詐騙」"),
    (("browser_navigate", "browser_open_new_tab"),
     "・在網頁上幫你做事：「打開 YouTube 播周杰倫」「幫我在這個網頁填報名表」、查價訂位、把網頁上的資料整理下來"),
    (("desktop_open_app", "desktop_open_path"),
     "・操作這台電腦：打開程式和檔案、在 LINE 打好訊息、調音量和亮度、截圖、錄螢幕、排時間關機"),
    (("file_list", "file_move", "file_search"),
     "・整理檔案：找檔案、批次改名、按日期分資料夾、找重複的檔案、轉成 PDF"),
    (("create_document", "create_spreadsheet", "create_presentation"),
     "・做文件：Word 報告、Excel 表格和圖表、簡報、PDF；也能改你現有的檔案、讀文件幫你抓重點"),
    ((), "・寫和改文字：信件、貼文、企劃、翻譯、摘要、換個語氣"),
    (("create_image", "image_enhance", "remove_background"),
     "・做圖：海報、卡片、配圖、去背、把照片變清楚、做 QR Code"),
    (("video_edit", "video_produce"),
     "・剪影片、做影片：把拍的影片剪成短影音（字幕、標題、封面）、一句話做出整支影片、配樂、翻譯配音"),
    (("run_python", "data_analyze", "spreadsheet_analyze"),
     "・寫程式、算資料：寫程式和腳本、分析 Excel 裡的數字、畫圖表"),
    (("reminder_create", "calendar_add_event"),
     "・提醒和行程：定時提醒、行事曆、每天早上的簡報、盯著某個網頁有變化就通知你"),
    (("social_inbox", "gmail_list", "browser_commit_action"),
     "・社群和信箱：寫好貼文幫你發、看留言和成效、整理 Gmail"),
    (("ask_other_ai",), "・幫你問其他 AI：到你登入的 ChatGPT、Gemini、Claude 提問，把答案帶回來"),
    (("memory_update",), "・記住你的習慣：交代過的事、常用的資料夾和做法，下次不用再說；也可以示範一次教我新流程"),
    (("security_scan", "system_check", "app_install"),
     "・顧電腦：掃毒、健康檢查、安裝或移除程式、關掉開機自動啟動的程式"),
)


def catalogue_lines() -> list[str]:
    """One line per kind of work this computer can do right now."""
    have = _on_hand()
    return [line for needs, line in _CATALOGUE if not needs or not have or have & set(needs)]


def general_answer() -> str:
    """What 小言 is and the kinds of work it does, with things to say.

    This question used to fall into the ROUTING answer — 「畫圖、做簡報…我內建就會，
    只有作曲、生成影片…才會去找網路 AI」 — which answers a different question and never
    mentions that this thing operates the computer, which is the whole product. Then
    it was seven example lines (2026-10-22: said the way people ask, not feature names)
    - which left out pictures, slides, code, other AIs, mail, and read as the whole of
    it. Now: what it is first, every kind of work this computer offers (each line is
    there only while one of its tools is exposed), and that the list is examples."""
    return chr(10).join([OPENING, *catalogue_lines(), "", CLOSING])


def loop_note(text: str) -> str:
    """For a sentence about what 小言 can do that the model answers: the whole of it."""
    if not (is_about_abilities(text) or is_general_question(text)):
        return ""
    return ("\n\n使用者在問小言能做什麼。小言是通用型的電腦 AI 管家：使用者在電腦前用鍵盤、滑鼠、瀏覽器做得到的事"
            "都可以交給它，不是只有幾項固定功能，也不是某個行業專用的工具。回答時先講這一點，再從下面的類別挑相關的"
            "舉例；不要只依這一回合手上的工具回答，不要說成「只有這幾項」，不要把例子都換成使用者自己行業的事"
            "（可以順帶舉一個）。下面是目前這台電腦上真的能做的類別：\n"
            + chr(10).join(catalogue_lines()) + "\n" + CLOSING)


_ROUTING_FALLBACK = (
    "我會先看能不能自己做——畫圖、做簡報、寫文件、寫程式、算資料、翻譯這些我內建就會，"
    "直接說要什麼我就開始；剪影片、做短影音、做沒有人聲的配樂我也會，"
    "有人聲的歌（用你已登入的 Gemini 做），還能幫你去問 ChatGPT、Gemini 這些 AI；"
    "用 AI 畫面做短片，免費金鑰也可以，只是畫圖比較慢。"
    "你想做的是哪一種？")
# Paid generation the owner has not switched on (「影片／音樂生成（會真的花錢）先不用」).
_GENERATION_OFF = ("{label}目前還沒開放——它會產生費用，所以先關著。想聽音樂或看影片的話，"
                   "我可以幫你在 YouTube 找現成的來播。")


def answer(text: str) -> str:
    """Answer the routing question using ai_tool_router. Falls back to a general
    explanation of 小言's 內建優先 principle when no concrete task is in the sentence."""
    if is_general_question(text):
        return general_answer()
    d = R.route(text)
    cap = d.get("capability")
    if d.get("generation_disabled"):
        return _GENERATION_OFF.format(label=d.get("label") or "這個生成功能")
    if cap == R.CHAT or (not d.get("use_native") and not d.get("needs_web_ai")):
        return _ROUTING_FALLBACK
    label = d.get("label", "")
    if cap == R.MUSIC and d.get("use_native"):
        # Instrumental music is made on this machine; a sung song by the owner's Gemini app.
        return ("沒有人聲的配樂、純音樂我自己就能在電腦上做（免費、沒有版權問題）；"
                "有歌詞、有人唱的歌，我會用你瀏覽器裡已登入的 Gemini 幫你做，大約一兩分鐘，做好存成 MP3。")
    if d.get("use_native"):
        return (f"這個「{label}」我自己就能做，不用上網找別的 AI，也不用登入——你說要什麼，我直接開始。")
    names = "、".join(c["name"] for c in d.get("web_candidates", [])[:3])
    line = f"這個「{label}」我沒有內建模型，最合適的是網路上的 {names}。"
    if d.get("needs_login"):
        line += "那類服務要用你已登入的帳號，我可以用可見瀏覽器幫你操作（需要你在場、且已登入）。"
    return line
