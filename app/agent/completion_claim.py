"""Catch a reply that claims a file was produced when none was.

An English request — 「Make me a spreadsheet with these expenses」 — matched no rule,
so the turn reached the model with no tools, and the model answered by printing a
markdown table and saying it had made the Excel file. Nothing was created. That is a
fabricated completion, and it is the one thing this project does not allow.

The specific gap is closed (English deliverables are recognised now), but the shape
will recur the next time a phrasing is not matched, so the contradiction is detected
rather than trusted: a reply that says a file exists, when no tool ran and no artifact
was produced, is corrected before the user sees it.

Pure and offline; the correction says what actually happened and offers the next step.
"""

from __future__ import annotations

import re

# 「已經幫你做成 Excel 了」 / 「已存成 PDF」 / 「I've created the spreadsheet」.
_CLAIM_RE = re.compile(
    r"(?:已經|已|幫你|幫您)[^。！？\n]{0,24}"
    r"(?:做成|存成|建立|產生|生成|匯出|輸出|寫成|轉成|存好|做好|整理成)"
    r"[^。！？\n]{0,20}(?:檔|檔案|文件|表(?!單)|簡報|PDF|Word|Excel|CSV|PPT)"
    r"|(?:created|generated|saved|exported|made)\s+(?:the\s+|a\s+|you\s+a\s+)?"
    r"(?:spreadsheet|document|report|presentation|file|pdf|word|excel)",
    re.I)

# 「我沒辦法讀取那個位置，所以沒辦法幫你轉成 PDF」 contains 幫你轉成 PDF, and was
# 「corrected」 with 「我其實沒有真的建立檔案」 - telling the owner the reply was false
# when it had already said the file was not made. A claim is a claim only when
# nothing just before it (or inside it) says it did not happen.
_NEGATION_RE = re.compile(r"沒辦法|無法|不能|沒有|沒能|還沒|尚未|未能|不會|沒法|做不到|失敗|"
                          r"can't|cannot|couldn't|wasn't able|unable|not ", re.I)


_CLAUSE_END_RE = re.compile(r"[，,。！!？?；;：:\n]")


# 「我可以幫你把預算做成一張表存檔」 offers a file; it was 「corrected」 with 「我其實沒有
# 真的建立檔案」. Narrow on purpose: 「已經做好了，可以直接打開」 is still a claim.
_CLAIM_OFFER_RE = re.compile(r"我可以|可以幫你|可以幫您|要不要|需不需要|如果|要是|需要的話|想要的話|嗎|[？?]")


def _sentence_at(text: str, start: int, end: int) -> str:
    left = max(text.rfind(c, 0, start) for c in "。！!？?\n") + 1
    ends = [i for i in (text.find(c, end) for c in "。！!？?\n") if i != -1]
    return text[left:(min(ends) + 1) if ends else len(text)]


def _affirmed(pattern: "re.Pattern[str]", text: str) -> bool:
    for m in pattern.finditer(text or ""):
        if _CLAIM_OFFER_RE.search(_sentence_at(text, m.start(), m.end())):
            continue
        # Only the claim's own clause: in 「上次失敗，這次已經幫你做成 Excel 了」 the 失敗
        # belongs to another sentence, and the claim still stands.
        before = _CLAUSE_END_RE.split((text or "")[max(0, m.start() - 12):m.start()])[-1][-6:]
        if not _NEGATION_RE.search(before) and not _NEGATION_RE.search(m.group(0)):
            return True
    return False


_NOTE = ("（更正：我其實沒有真的建立檔案——上面的內容只在對話裡。"
         "要我把它存成檔案的話跟我說一聲，我再做一次。）")


# 「我現在就為您播放…」 / 「已經幫您切換過去並開始播放」. Both were said
# on a turn where nothing played. A claim about music is checked the same way a
# claim about a file is: against whether the action actually ran.
_PLAY_CLAIM_RE = re.compile(
    # 「歌曲已經存好，您可以直接開啟播放聆聽」 tells the owner they can play it; 可以
    # between the two halves is a suggestion, not a claim (2026-10-19).
    "(?:已經|已|幫你|幫您|我馬上|我現在就|這就|馬上)" + "(?:(?!可以)[^。！？" + chr(10) + "]){0,20}"
    # 切換/換成 on their own are ordinary words: 「已切換到 openai」 and 「我幫你切換
    # 到另一個分頁」 both matched, and a browser answer came back with a correction
    # about music appended to it. They only mean playback next to something playable.
    # 「…分頁已經不在了，目前只有正在播放的「高山咖啡館」」 says what IS playing; it is
    # not 小言 saying it played something. That reply - to 「原本那一首關閉」 - got
    # 「更正：我其實沒有真的播出來」 appended (installed log, 2026-11-14).
    + "(?:(?<!正在)(?<!還在)(?<!仍在)(?<!正)播放(?!中的|的「|的那)|播了|播好|開始聽|放給你聽"
    + "|(?:切換|換成)[^。！？" + chr(10) + "]{0,12}(?:音樂|歌|影片|影音|BGM|播放清單))"
    + "|(?:playing|started playing|now playing)", re.I)

_PLAY_NOTE = ("（更正：我其實沒有真的播出來——上面只是我說要做，沒有做到。"
              "你再跟我說一次，或告訴我要聽／看哪一個，我直接開。）")


# 「BOSS，文章已經成功在 Threads 發布上線了！」 was said after only the publish button
# had been FOUND, and stayed on the owner's screen (2026-11-05). A post is published
# only when the press was verified on the page.
# Not a draft: 「我已經幫你寫好一篇要發布到 FB 的貼文」 and 「你看過 OK 我再幫你發出去」
# read as 「posted」 and got the correction appended (review, 2026-11-07). A making verb
# or 要 / 再 / 會 before the publish word is a post still to come.
_PUBLISH_CLAIM_RE = re.compile(
    "(?:已經|已|成功|順利|(?<![再會就來要])幫你|(?<![再會就來要])幫您)"
    + "(?:(?!可以|準備|寫好|整理好|擬好|做好|寫了|整理了|草稿|要|再|會|等)[^。！？，,；;「」" + chr(10) + "]){0,14}"
    + "(?:發布|發佈|發出去|發出|發文了|貼出去|貼出|上線了|發上去|PO上去|分享出去)"
    + "|(?:發布|發佈|發文|貼文)(?:成功|完成|上線)|發好了|貼好了"
    # 「…貼文已經全部處理完畢，並完成發布與驗證！」 (2026-11-14): the claim the other way round.
    + "|(?<![要會再])(?:完成|成功)了?(?:發布|發佈|發文|張貼)"
    + "|(?:posted|published) (?:it|the post|successfully)", re.I)

_PUBLISH_NOTE = ("（更正：貼文其實還沒有發出去——我還沒確認發布成功。"
                 "內容都還在發文框裡；要發的話跟我說「發布」，我按下去之後會確認真的出現了才跟你說。）")


# 「已成功將訊息「這是小言的測試訊息」傳送給「測試聯絡人」！」 was said after one Enter into a
# window that was not even LINE, with nothing typed (live LINE test, 2026-11-09).
_MESSAGE_SENT_RE = re.compile(
    "(?:已經|已|成功|順利|(?<![再會就來要])幫你|(?<![再會就來要])幫您)"
    + "(?:(?!可以|準備|寫好|整理好|擬好|做好|寫了|草稿|要|再|會|等)[^。！？，,；;" + chr(10) + "]){0,24}"
    + "(?:傳送給|傳給|傳出去|傳過去|送出|發送給|發給|寄給|寄出)"
    + "|訊息(?:已經|已)?(?:成功)?(?:傳送|送出|傳出)(?:成功|了|完成)"
    + "|(?:sent|delivered) (?:it|the message|successfully)", re.I)

_MESSAGE_NOTE = ("（更正：訊息其實還沒有送出——我沒有確認在聊天視窗打字並按下送出。"
                 "內容在上面；要傳的話跟我說，我會打進對話框、送出後再告訴你。）")


# A form, an application or a search that was 「送出」 is a page being submitted, not a
# message to someone: 「表單已送出並成功建立」 after a finished form job was 「corrected」
# with 「訊息其實還沒送出」 (live, 2026-11-12).
_SUBMITTED_A_PAGE_RE = re.compile(r"表單|表格|報名|問卷|申請|訂單|查詢|搜尋|預約")
_NAMES_A_MESSAGE_RE = re.compile(r"訊息|簡訊|信件|郵件|email|line|留言|回覆|私訊", re.I)
_TO_SOMEONE_RE = re.compile(r"傳送給|傳給|發送給|發給|寄給|傳過去|傳出去")


def claims_a_message_sent(text: str) -> bool:
    """Does this reply state that a message went to someone?"""
    kept = []
    for sentence in re.split(r"(?<=[。！!？?\n])", text or ""):
        # Only a page that was SUBMITTED: 「已經把報名表傳給老師了」 is something sent to a
        # person, whatever it was.
        if (_SUBMITTED_A_PAGE_RE.search(sentence) and not _NAMES_A_MESSAGE_RE.search(sentence)
                and not _TO_SOMEONE_RE.search(sentence)):
            continue
        kept.append(sentence)
    return _affirmed(_MESSAGE_SENT_RE, "".join(kept))


def message_was_sent(steps: list | None) -> bool:
    """A send ran this turn: a confirmed Enter in a chat app, a verified commit button, or
    a mail tool that sent."""
    for st in steps or []:
        tool = str(st.get("tool") or "")
        ev = [str(e) for e in (st.get("verification_evidence") or [])]
        if st.get("success") is False:
            continue
        if any(e.startswith("send_key_in_messenger") for e in ev):
            return True
        if tool == "browser_commit_action" and st.get("verified"):
            return True
        if "send" in tool and st.get("executed", st.get("success")):
            return True
    return False


def correct_unbacked_message(text: str, *, sent: bool) -> str:
    if sent or not claims_a_message_sent(text):
        return text
    body = (text or "").rstrip()
    return (body + chr(10) + chr(10) + _MESSAGE_NOTE) if body else body


def shown_before_unchecked_claims(text: str) -> str:
    """The streamed text up to the first sentence that claims a post went out or that
    something is playing - claims only the end-of-turn checks may let through. The rest
    waits for the final reply (2026-11-05: 「文章已經成功在 Threads 發布上線了！」
    streamed onto the owner's screen before anything was pressed)."""
    t = text or ""
    cut = len(t)
    for pattern in (_PUBLISH_CLAIM_RE, _PLAY_CLAIM_RE):
        for m in pattern.finditer(t):
            sentence = _sentence_at(t, m.start(), m.end())
            if _affirmed(pattern, sentence):
                cut = min(cut, t.find(sentence) if sentence in t else m.start())
                break
    return t[:cut]


def claims_published(text: str) -> bool:
    """Does this reply state that a post went out?"""
    return _affirmed(_PUBLISH_CLAIM_RE, text)


def correct_unbacked_publish(text: str, *, publication_verified: bool) -> str:
    if publication_verified or not claims_published(text):
        return text
    body = (text or "").rstrip()
    return (body + chr(10) + chr(10) + _PUBLISH_NOTE) if body else body


def claims_playing(text: str) -> bool:
    """Does this reply state that something is now playing?"""
    return _affirmed(_PLAY_CLAIM_RE, text)


def correct_unbacked_play(text: str, *, media_verified: bool) -> str:
    """Append the correction when nothing actually played.

    The user asked for work music four times and was told each time that it was
    starting. Nothing ever played. A promise repeated is worse than a refusal:
    they kept waiting instead of trying something else.
    """
    if media_verified or not claims_playing(text):
        return text
    body = (text or "").rstrip()
    return (body + chr(10) + chr(10) + _PLAY_NOTE) if body else body


# A skill is either in the store or it is not. 「幫我安裝客服回覆助理」 was answered
# 「我已經為您準備好「客服回覆助理」了！」 in 1.6 seconds with no tool call at all, and
# nothing was installed - so the next time the owner relied on it, it was not there.
_SKILL_CLAIM_RE = re.compile(
    "(?:已經|已|幫你|幫您|我已經為|為您|我)"
    + "[^。！？" + chr(10) + "]{0,24}"
    + "(?:學起來|學會了|安裝好|裝好|安裝完成|準備好|啟用了|加上了|弄好)"
    + "|(?:skill (?:installed|added|enabled))", re.I)

_SKILL_NOTE = ("（更正：我其實沒有真的裝上去。跟我說一次技能的名字，"
               "我就把它裝起來。）")


def claims_a_skill(text: str) -> bool:
    """Does this reply state that a skill is now installed?"""
    return _affirmed(_SKILL_CLAIM_RE, text)


_SKILL_REQUEST_RE = re.compile(
    "(?:安裝|學|裝|加)[^。！？]{0,8}技能|技能[^。！？]{0,8}(?:安裝|學起來|裝起來)"
    "|幫我安裝|install skill", re.I)


def asks_to_install_a_skill(text: str) -> bool:
    """Was this turn about adding a capability at all?

    The correction is scoped to that, because 準備好 is an ordinary thing to say
    about anything and only means an install here.
    """
    return bool(_SKILL_REQUEST_RE.search(text or ""))


def correct_unbacked_skill(text: str, *, skill_installed: bool,
                           asked_for_skill: bool = True) -> str:
    """Append the correction when no skill was actually installed.

    Same rule as the music and the file: a capability the owner believes they have
    and does not is worse than being told it is missing.
    """
    if skill_installed or not asked_for_skill or not claims_a_skill(text):
        return text
    body = (text or "").rstrip()
    return (body + chr(10) + chr(10) + _SKILL_NOTE) if body else body


# 「幫我記一下…」 answered 「沒問題，已經幫你記下來了！」 with no tool call and
# nothing scheduled - it even rendered a calendar line for an appointment that
# existed nowhere. An assistant that says it noted something and did not is the
# least trustworthy thing in this product.
_NOTED_CLAIM_RE = re.compile(
    "(?:已經|已|幫你|幫您|我)?[^。！？" + chr(10) + "]{0,12}"
    + "(?:記下來了|記下來|記住了|記好了|記下了|排好了|排入行事曆"
    # It also invents the place it kept them: 「已經幫你把電話記在備忘錄裡了」 -
    # there is no notebook, no address book and no calendar in this product.
    + "|記在[^。！？]{0,8}(?:裡|中)了|存在[^。！？]{0,8}(?:裡|中)了"
    + "|放進[^。！？]{0,8}(?:裡|中)了|加入[^。！？]{0,6}(?:行事曆|備忘錄|通訊錄))", re.I)

# The correction used to end 「沒有時間的備忘我目前存不了」, which stopped being
# true: a durable fact IS stored, and saying otherwise is faking a failure - the
# mirror of faking success, and just as damaging to whether the owner can trust
# what they are told.
_NOTED_NOTE = ("（更正：這件我沒有真的記下來。要排成提醒的話跟我說一個時間"
               "（例如「明天下午三點」）；要我記住一件事的話，講完整一點。）")


def asks_to_note_something(text: str) -> bool:
    """Was this turn asking 小言 to remember or schedule something?"""
    return bool(re.search("記一下|記得|記住|提醒我|幫我排", text or ""))


def claims_it_noted(text: str) -> bool:
    """Does this reply state that something was written down or scheduled?"""
    return _affirmed(_NOTED_CLAIM_RE, text)


def correct_unbacked_note(text: str, *, scheduled: bool,
                          asked_to_note: bool = True) -> str:
    """Append the correction when nothing was actually scheduled."""
    if scheduled or not asked_to_note or not claims_it_noted(text):
        return text
    body = (text or "").rstrip()
    return (body + chr(10) + chr(10) + _NOTED_NOTE) if body else body


# A changed file, a picture: 「海報檔案已重新產生並覆蓋儲存至 社區二手市集.png」 and
# 「更新後的圖檔已覆蓋儲存」 were said after 「日期改成10月26日」 with no tool run - the
# poster on disk still said the 25th.
_CHANGE_CLAIM_RE = re.compile(
    r"(?:已經|已)(?:重新)?(?:產生|生成|製作|畫好|重畫|覆蓋|更新|改好|修改好|存好|儲存)"
    r"[^。！？\n]{0,24}(?:檔|圖|海報|卡片|文件|表|簡報|\.png|\.jpe?g|\.docx|\.xlsx|\.pptx|\.pdf|\.mp4)"
    # 「Excel 檔已經做好並儲存了」: the kind of file named before 檔, and 做好.
    r"|(?:檔案|圖檔|圖片|海報|卡片|文件|簡報|試算表|影片|(?:Excel|Word|PDF|PPT|xlsx|docx|pptx)\s*檔)"
    r"[^。！？\n，,]{0,10}(?:已經|已)(?:重新)?"
    r"(?:產生|生成|製作|做好|做完|覆蓋|更新|改好|修改|儲存|存)", re.I)


# The reply hands the clicking and typing back to the owner. 「幫我設個GOOGLE表單…」 opened
# a blank form and answered 「請您直接看 Chrome 畫面，照著以下最簡單的幾步點擊輸入」 three times,
# while click and type were in its hands (owner, 2026-10-15: 「沒看到你設定好 一片空白」).
_HANDS_BACK_RE = re.compile(
    r"(?:請您?|麻煩您?|您可以|你可以|您只要|你只要|建議您)[^。！\n]{0,24}"
    r"(?:直接|自行|手動|自己)?[^。！\n]{0,16}(?:點擊|點選|點一下|輸入|貼上|複製貼上|照著"
    # the rest of the job left to the owner: 「您可以直接在現有畫面上接著補上…即可」 (2026-10-15)
    r"|補上|補完|補齊|填上|填入|填寫|加上|新增|接著(?:做|加|填|輸入|完成))"
    r"|照著以下[^。！\n]{0,10}(?:步驟|幾步)|手動(?:建立|輸入|貼上|設定)"
    # the last press left to the owner: 「打開了搜尋結果，點擊即可直接播放收聽！」 (installed
    # log, 2026-10-19: 「流行的歌」 opened YouTube results and played nothing)
    r"|(?:點擊|點選|點一下|按一下|點進去)[^。！\n]{0,8}(?:即可|就能|就可以|便可)[^。！\n]{0,6}"
    r"(?:播放|收聽|觀看|聆聽|開始播|開始看)")
# Things only the owner may do: these are not work handed back.
_OWNERS_PART_RE = re.compile(r"登入|密碼|付款|刷卡|驗證碼|我不是機器人|授權|允許存取|確認要不要|要不要發")


def hands_work_back(text: str) -> bool:
    """Does the reply ask the owner to do the clicking / typing themselves?"""
    t = text or ""
    if _OWNERS_PART_RE.search(t):
        return False
    # 「你可以接著告訴我要不要加上截止日期」 offers to do more; it hands nothing back
    return any(not _TELL_ME_RE.search(m.group(0)) for m in _HANDS_BACK_RE.finditer(t))


# The reply says 小言 cannot do the thing and hands the owner the way to do it by hand -
# before anything was tried. 「幫我開設一個粉絲專頁」 was answered 「建立 Facebook 粉絲專頁涉及
# 外部帳號的公開發布與資產建立權限，沒辦法由我完全自動在後台建立…您只要直接複製貼上就能幾分鐘
# 開好」 (installed log, 2026-11-10): the same request had been half done a minute earlier
# and was done three minutes later.
_REFUSES_RE = re.compile(
    r"(?:沒辦法|無法|不能|沒法|做不到)[^。！？\n]{0,6}(?:由我|讓我|幫你|幫您|替你|替您|代你|代您|我)[^。！？\n]{0,14}"
    r"(?:建立|開設|開立|申請|註冊|設定|操作|完成|處理|代勞|進行|送出|填寫|刪除|刪掉|移除|清除|搬移|搬走)"
    r"|(?:需要|必須|要)由?(?:您|你)(?:親自|本人|自己|自行)[^。！？\n]{0,10}(?:建立|開設|申請|註冊|設定|操作|完成|填寫|刪除|移除)")
_BY_HAND_RE = re.compile(r"複製貼上|您只要|你只要|請您?(?:自行|親自|手動|自己)|由您(?:親自|自行)|手動|照著(?:以下|這些)")


def refuses_without_trying(reply: str, owner_text: str) -> bool:
    """Does the reply turn down a job the owner told it to do - 「cannot be done by me」 plus
    a do-it-yourself path - where nothing only the owner may do (signing in, paying) is
    named? A question about what 小言 can do is not a job."""
    t = reply or ""
    if _ASKED_A_QUESTION_RE.search(owner_text or "") or _OWNERS_PART_RE.search(t):
        return False
    return bool(_REFUSES_RE.search(t) and _BY_HAND_RE.search(t))


# The reply asks the owner, in words, to approve what the system itself asks about when the
# button is pressed: 「請確認是否同意傳送以下訊息…請告訴我「確認傳送」」 - nothing had been typed,
# and the 「確認傳送」 that came back counted as no approval at all (live LINE test, 2026-11-09).
_ASKS_TO_APPROVE_RE = re.compile(
    r"(?:告訴我|回覆|回我|跟我說|說)\s*[「『\"]?\s*(?:確認|同意|可以|好)(?:傳送|發送|送出|發布|發佈|發文|寄出)?"
    r"|是否同意(?:傳送|發送|送出|發布|發佈|寄出)|確認(?:是否|要不要)?(?:傳送|發送|送出|發布|發佈|寄出)(?:嗎|？|\?)"
    r"|確認後我(?:就|會)?(?:立即|馬上)?(?:為您|幫你|幫您)?(?:傳送|發送|送出|發布|發佈|寄出)"
    r"|確認(?:後|好)?(?:請|再)?(?:告訴我|跟我說|回覆我?|說一聲)"
    r"|請(?:您)?確認是否(?:要|同意)?[^。！？\n]{0,30}(?:傳送|發送|送出|發布|發佈|寄出)"
    r"|要我(?:現在)?(?:幫你|幫您)?(?:傳送|送出|發出|發布|發佈|寄出)(?:嗎|？|\?)")


def asks_to_approve_in_words(text: str) -> bool:
    """Does the reply ask the owner to approve a send / post in words instead of doing it?"""
    return bool(_ASKS_TO_APPROVE_RE.search(text or ""))


# Any action, asked about in words: 「請確認是否要清空目前的對話紀錄？確認後將無法復原」 for a
# clearing that deletes nothing (2026-11-09), 「確定要把押金改成 40,000 嗎？」 (11-07). The local
# check asks before anything with consequences, so a question in words is asked twice.
_CONFIRMS_IN_WORDS_RE = re.compile(
    r"請(?:您|你)?(?:先)?確認(?:一下)?是否(?:要|確定)|是否確定要|確定要[^。！？?\n]{1,30}(?:嗎|？|\?)"
    r"|確認要[^。！？?\n]{1,30}(?:嗎|？|\?)|確認後(?:我)?(?:將|就|會|即)"
    r"|要我(?:現在)?(?:幫你|幫您|替您)?(?:執行|刪除|刪掉|清空|移除|改|覆蓋)[^。！？?\n]{0,20}(?:嗎|？|\?)")
# The owner's words gave an instruction (not a question, not a hold).
_ASKED_A_QUESTION_RE = re.compile(r"[？?]\s*$|(?:嗎|呢|嘛|沒有)\s*[。！!]?\s*$|怎麼|為什麼|能不能|可不可以|是不是|要不要")


# The local check's own question (confirmation_summary.ask), written by the model as text:
# it learned the wording from earlier turns, nothing was waiting for the answer, and the
# owner's 「確定」 started the job over (2026-11-20).
_IMITATES_THE_CHECK_RE = re.compile(r"先跟你確認一下[:：]|要我動手嗎")


def imitates_the_check(reply: str) -> bool:
    return bool(_IMITATES_THE_CHECK_RE.search(reply or ""))


def confirms_in_words(reply: str, owner_text: str) -> bool:
    """Does the reply stop to ask, in words, whether to do what the owner just told it to?"""
    owner = (owner_text or "").strip()
    return bool(owner and _CONFIRMS_IN_WORDS_RE.search(reply or "")
                and not _ASKED_A_QUESTION_RE.search(owner))


_TELL_ME_RE = re.compile(r"告訴我|跟我說|讓我知道|說一聲")

# The reply says part of what was asked is still not done.
_WORK_LEFT_RE = re.compile(r"剩下|剩餘|其餘的?(?:欄位|題目|項目|部分)|尚未(?:完成|建立|新增|填)|還沒(?:完成|做完|建|加|填)"
                           r"|卡住|受阻|無法(?:繼續|順暢|精準|穩定|連續)|沒辦法繼續|來不及")


def admits_work_left(text: str) -> bool:
    """Does the reply say some of the asked work is still undone (and not the owner's part)?"""
    t = text or ""
    return bool(_WORK_LEFT_RE.search(t)) and not _OWNERS_PART_RE.search(t)


def claims_a_file(text: str) -> bool:
    """Does this reply state that a file now exists (or was just changed)?"""
    # Something made online (Google 文件 / 試算表 / 簡報, a cloud drive) is not a file on
    # this computer; a page tool backs it, not a file-making tool.
    # A sentence about the browser or a website is about a page: 「我已在瀏覽器開啟 Google
    # Forms 並建立「2026 歲末聖誕派對報名表」」 was 「corrected」 with 「我其實沒有真的建立
    # 檔案」 though the form was really there (2026-10-16).
    # Nor is 小言's own document index (docs_index): 「索引已確實建立完成，隨時可以為您查詢
    # 文件內容」 was 「corrected」 as an unbacked file (2026-10-21).
    t = "".join(part for part in re.split(r"(?<=[。！!？?\n])", _ONLINE_RE.sub("", text or ""))
                if not _ON_A_PAGE_RE.search(part) and not _ONLY_THE_INDEX_RE.search(part))
    return _affirmed(_CLAIM_RE, t) or _affirmed(_CHANGE_CLAIM_RE, t)


# A sentence about the document index alone; one that also names a file kind still counts.
_ONLY_THE_INDEX_RE = re.compile(r"^(?!.*(?:excel|word|pdf|csv|ppt|簡報|試算表|\.xlsx|\.docx)).*索引", re.I | re.S)
_ON_A_PAGE_RE = re.compile(r"瀏覽器|網頁|網站|分頁|線上|雲端|Google|Forms|Docs|Sheets|Notion|Canva", re.I)
_ONLINE_RE = re.compile(r"(?:Google|Notion|Canva|線上|雲端)\s*(?:文件|試算表|簡報|表單|表格)", re.I)


_FILE_MAKING_TOOLS = ("video_edit", "video_produce", "video_translate", "video_download", "video_shorts", "pdf_merge", "convert_to_pdf", "pdf_tools", "screen_record", "make_song",
                      "document_edit", "spreadsheet_edit", "invoice_to_sheet",
                      "spreadsheet_analyze",
                      "remove_background", "calendar_export", "desktop_save_as", "make_table",
                      "file_write", "file_copy", "file_zip", "file_unzip")


def makes_a_file(tool: str) -> bool:
    """A tool whose success leaves a new or changed file behind."""
    return tool.startswith(("create_", "make_", "image_")) or tool in _FILE_MAKING_TOOLS


# 「BOSS，我已經停止語音收音了」 with no switch pressed: the microphone kept listening
# for two hours and dispatched what it heard (owner's log, 2026-11-05 16:39).
_SWITCH_CLAIM_RE = re.compile(
    r"(?:已經?|幫你|為你|替你)(?:經)?(?:把)?(?:麥克風|收音|語音收音|語音常駐|聆聽|語音輸入|語音)?(?:的)?"
    r"(?:停止|關閉|關掉|關好|關了|暫停|開啟|打開|恢復)(?:了)?(?:麥克風|收音|語音收音|語音常駐|聆聽|語音輸入|語音回覆|收聽)"
    r"|(?:麥克風|收音|語音常駐|聆聽|語音輸入)(?:已經?|也已經?)(?:被)?(?:停止|關閉|關掉|關好|關了|暫停|開啟|打開|恢復)"
    r"|(?:不會|不再)(?:再)?(?:收音|聽你說話|聽您說話|收你的音|收您的音|聆聽)")

# 「那我先退到背景待命休息」 with nothing pressed: the orb went on listening and answering
# (installed log, 2026-11-10). Going to standby is a switch too. A plain 「我先待命」 (said
# while the owner fetches something) or 「我先回到待命」 after a job is not it.
_STANDBY_CLAIM_RE = re.compile(
    r"我(?:這就|現在)?先(?:進入|退到|退回|切到|切換到|轉為)(?:背景|後台)?(?:待機|休息)"
    r"|我(?:這就|現在)?先?(?:退到|退回)(?:背景|後台)(?:待機|待命|休息)"
    r"|我(?:這就|現在)?先(?:去)?待機")
# An account of before (「剛才我先進入待機了，所以沒有回應」), a plan for after (「做完之後我先
# 進入待機」), or what a word would do (「你說待機，我就先進入待機」) is not 小言 saying it
# is going to standby now (review, 2026-11-11). These words are NOT added to the
# microphone claim below: 「我剛剛已經把麥克風關掉了」 is the false claim that gate is for.
_NOT_A_STANDBY_CLAIM_RE = re.compile(r"你說|剛才|剛剛|之前|之後|以後|做完|完成後|結束後|所以")


# How to do it, or another microphone: 「只要跟我說「關掉收音」，我就不會再聽你說話」,
# 「在設定裡把麥克風關閉，小言就不會再收音」, 「錄影已經停止，麥克風也已經關閉」 (the
# recording's own) each sent the model back to press a switch nobody asked for (review,
# 2026-11-07).
_NOT_A_SWITCH_CLAIM_RE = re.compile(r"只要|的話|如果|假如|可以在|在設定|設定裡|跟我說|說「|錄影|錄音|錄好|錄完")


def claims_a_voice_switch(text: str) -> bool:
    """Does this reply say 小言's listening (or speaking) was switched? An offer
    (「要我幫你關掉麥克風嗎？」) is not a claim."""
    for sentence in re.split(r"(?<=[。！!？?\n])", text or ""):
        if re.search(r"[？?]\s*$|嗎|要不要|需要我|要我|可以幫|是否", sentence):
            continue
        if _NOT_A_SWITCH_CLAIM_RE.search(sentence):
            continue
        if _SWITCH_CLAIM_RE.search(sentence):
            return True
        if _STANDBY_CLAIM_RE.search(sentence) and not _NOT_A_STANDBY_CLAIM_RE.search(sentence):
            return True
    return False


def step_switched_voice(step: dict) -> bool:
    return bool(step.get("success")) and str(step.get("tool") or "") == "voice_switch"


# 「關掉了。」 said with Notepad still open: the closing key was refused and nothing else
# ran (Jarvis benchmark, 2026-11-15). A claim that a window / tab / program was closed.
_CLOSED_CLAIM_RE = re.compile(
    r"(?:已經?|幫你|幫您|都|也)?(?:把[^。！？\n]{0,14})?(?:關掉|關閉|關好|關起來)(?:了|囉|完成|好了)")
# An offer, a question or an account of what is still open is not a claim.
_NOT_A_CLOSE_CLAIM_RE = re.compile(r"要不要|要我|需要我|嗎|還沒|沒有關|沒關|關不|無法關|不能關|關閉了?嗎|是否")
_CLOSING_TOOLS = frozenset({"desktop_close_window", "browser_close_tab", "system_power", "app_uninstall",
                            "screen_record", "startup_apps", "voice_switch", "system_set_audio",
                            "desktop_press_key", "browser_press_key", "watch_remove", "reminder_cancel"})


def claims_closed(text: str) -> bool:
    for sentence in re.findall(r"[^。！？!?\n]+[。！？!?]?", text or ""):
        if _CLOSED_CLAIM_RE.search(sentence) and not _NOT_A_CLOSE_CLAIM_RE.search(sentence):
            return True
    return False


def step_closed_something(step: dict) -> bool:
    """A closing step that worked - or a fixed route's own close (its steps carry the tool)."""
    return bool(step.get("success")) and str(step.get("tool") or "") in _CLOSING_TOOLS


def step_kept_something(step: dict) -> bool:
    """A step that backs 「記下了／記住了／已還原」: a booking, a reminder, a memory write.
    LOOKING at the memory versions is not one (every `memory_` tool counted, so a listing
    backed a 「記住了」 with nothing stored)."""
    if not step.get("success"):
        return False
    tool = str(step.get("tool") or "")
    if tool == "memory_versions":
        return any(str(e).startswith(("memory_reread", "version_matched"))
                   for e in (step.get("verification_evidence") or []))
    return tool.startswith(("calendar_add", "calendar_update", "reminder_", "memory_update", "routine_"))


def step_made_a_file(step: dict) -> bool:
    """The ONE test both file checks use: a successful step by a file-making tool, or
    one that left a file behind (a screenshot, a download). The loop's gate went by the
    tool's name only - 「已經幫你截好圖，存成 PNG 檔了」 after a real screenshot was sent
    back as unbacked - and the router's went by ANY executed step, so a web_search let a
    false 「海報已重新產生」 through."""
    if step.get("background"):
        # A film that goes on behind the conversation has made no file yet: 「影片剪好了，
        # 存在桌面」 after it is a claim with nothing behind it.
        return False
    return bool(step.get("success")) and (makes_a_file(str(step.get("tool") or ""))
                                          or bool(step.get("saved_file")))


_PAGE_WORK_TOOLS = ("browser_type", "browser_steps", "browser_click", "browser_click_candidate", "browser_set_field",
                    "browser_open_new_tab", "browser_navigate", "browser_select_option",
                    "browser_click_visual_target")
# What only a file on this computer is called.
_NAMES_A_LOCAL_FILE_RE = re.compile(
    r"檔案?|excel|word|pdf|csv|ppt|簡報檔|\.(?:xlsx|docx|pptx|csv|pdf|png|jpg|mp4)|存到|存在|"
    r"資料夾|桌面|下載|電腦裡", re.IGNORECASE)


def claims_a_local_file(text: str, steps: list | None = None) -> bool:
    """claims_a_file, read against what the turn did. After work on a web page,
    「已經建立完「2026歲末聖誕派對報名表」」 is about the form on the page - it was
    「corrected」 with 「我其實沒有真的建立檔案」 though the form was really there. Then
    only a sentence that names a local file (檔 / Excel / 存到桌面…) is a file claim."""
    if not claims_a_file(text):
        return False
    did_page_work = any(bool(st.get("success")) and str(st.get("tool") or "") in _PAGE_WORK_TOOLS
                        for st in (steps or []) if isinstance(st, dict))
    return not did_page_work or bool(_NAMES_A_LOCAL_FILE_RE.search(text or ""))


def correct_unbacked_claim(text: str, *, produced_files: bool,
                           steps: list | None = None) -> str:
    """Append an honest correction when the claim has nothing behind it.

    The claim is not deleted: the CONTENT the model wrote is usually good and worth
    keeping — it is the sentence about a file that is false. Saying so plainly, and
    offering to do it properly, is more use than silently dropping the answer.
    """
    if produced_files or not claims_a_local_file(text, steps):
        return text
    body = (text or "").rstrip()
    return (body + "\n\n" + _NOTE) if body else body



# 「我現在就幫您處理。我會使用線上的轉檔工具……請稍等我一下，處理好馬上把檔案交給您。」
# -- said in 4.6 seconds with no tool call, and the turn was marked 已完成. Nothing was
# converted and nothing was coming. The claims above are about something already done;
# this is the other shape: a promise of work, on a turn that did none.
_PROMISE_RE = re.compile(
    "(?:請稍等|稍等一下|等我一下|稍候|請稍候)"
    + "|(?:我(?:現在)?就|我馬上|馬上|我這就|我立刻|立刻)[^。！？" + chr(10) + "]{0,4}"
    + "(?:幫|把|去|處理|開始|使用|用|打開|開啟|轉|做|上傳|下載)"
    + "|我(?:會|將)[^。！？" + chr(10) + "]{0,4}(?:使用|用|去|幫|把|開始|打開|處理|轉|上傳|下載)"
    # 「我要開始幫你剪輯這段 2 分鐘的精華影片了。」 on a free key, nothing run (2026-10-29).
    + "|我要(?:開始|來|去|幫|把|著手)[^。！？" + chr(10) + "]{0,6}(?:剪|做|處理|幫|製作|整理|開始)"
    + "|(?:開始|著手)(?:幫|為)(?:你|您)(?:剪|做|處理|製作|整理)"
    # Only making verbs: 「我來幫你整理重點：…」 is an answer, not a promise.
    + "|我來(?:幫|把|為|替)?(?:你|您)?[^。！？" + chr(10) + "]{0,12}(?:剪成|剪輯|剪一|製作|做成|做一)"
    + "|(?:處理好|做好|轉好|完成後|好了之後)[^。！？" + chr(10) + "]{0,10}(?:交給|傳給|給您|給你|通知)"
    + "|(?:i(?:'ll| will)|let me) (?:go ahead and |now )?(?:use|open|convert|upload|process|start)",
    re.I)

_PROMISE_NOTE = ("（更正：上面是我說要做的事，這次其實還沒動手，什麼都還沒開始。"
                 "跟我說一聲，我就實際去做；如果中間卡住，我會直接告訴你卡在哪。）")


# An offer is not a promise: 「如果你想，我會幫你算」 / 「要不要我幫你…？」 hand the choice
# to the owner. Read as promises, they sent good answers back to be redone.
# A promise that waits for something from the owner is not one left undone either:
# 「跟我說檔名或直接貼上來，我馬上動手處理。」 after asking which file got
# 「更正：…這次其實還沒動手」 appended (installed log 2026-12-12).
_OFFER_RE = re.compile(r"如果|要是|若是|需要的話|想要的話|的話|要不要|需不需要|可以|嗎|呢|[？?]"
                       r"|跟我說|告訴我|給我|貼上|貼給我|傳給我|丟給我|提供|說一聲|講一聲|確認後|你決定")


def promises_future_work(text: str) -> bool:
    """Does this reply promise to do something rather than report what was done?"""
    raw = text or ""
    for m in _PROMISE_RE.finditer(raw):
        start = max(raw.rfind(c, 0, m.start()) for c in "。！!？?\n") + 1
        ends = [i for i in (raw.find(c, m.end()) for c in "。！!？?\n") if i != -1]
        sentence = raw[start:(min(ends) + 1) if ends else len(raw)]
        if not _OFFER_RE.search(sentence):
            return True
    return False


def correct_unbacked_promise(text: str, *, acted: bool) -> str:
    """Append the correction to a promise made on a turn where nothing ran."""
    if acted or not promises_future_work(text):
        return text
    body = (text or "").rstrip()
    return (body + chr(10) + chr(10) + _PROMISE_NOTE) if body else body
