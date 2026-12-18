"""Long-term personalization memory.

This is the durable owner-memory layer, separate from per-conversation task
state. It stores high-confidence facts such as name, home region, preferences,
and habits. It must be queryable, deletable, and privacy-safe.
"""

from __future__ import annotations

import re
from typing import Any

from app.db import database

PROFILE = "profile"
PREFERENCE = "preference"
HABIT = "habit"
ENTITY = "entity"
FACT = "fact"

# A district is often named without its suffix: 「主要跑楊梅」, not 楊梅區.
# Requiring the suffix meant the area was dropped and the very next question
# asked which city 民生路 was in.
_BARE_PLACE = r"([一-鿿]{2,4})"
_PLACE = r"([一-龥A-Za-z0-9]{1,12}(?:市|縣|區|鄉|鎮|村|里|路|街|段|巷|弄|號)(?:[一-龥A-Za-z0-9]{0,12}(?:市|縣|區|鄉|鎮|村|里|路|街|段|巷|弄|號))*)"
_SECRET_RE = re.compile(
    r"(密碼|password|passwd|pwd|secret|api[\s_-]?key|token|驗證碼|otp|信用卡|卡號|cvv|cvc|"
    r"身分證|身份證|"
    # PINs, forge tokens and private keys are credentials just as much as a
    # password, and 「記住我的 PIN 是 1234」 was being stored as an ordinary fact.
    r"\bpin\b|密碼鎖|提款卡|金融卡|私鑰|private[\s_-]?key|"
    r"\bgh[pousr]_[A-Za-z0-9]{16,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b|"
    r"BEGIN [A-Z ]*PRIVATE KEY|"
    r"\bsk-[A-Za-z0-9_-]{8,}\b|\b\d{16}\b|"
    r"\b\d{3,4}-\d{4}-\d{4}-\d{4}\b)",
    re.IGNORECASE,
)
_ID_LIKE_RE = re.compile(r"^[A-Za-z]\d{8,9}$|^\d{8,}$")
_VALUE_MAX = 80
# Ways a person actually says 「remember this」. 記下來 / 記著 / 存起來 were missing, so
# 「幫我把我的 Google 密碼記下來，是 abc12345」 matched no rule at all: the secret guard
# never ran, nothing was refused, and the model — told nothing — invented 「已經安全地
# 存入我的記憶中」 and repeated the password back in the reply.
# The prefix is part of the verb, not a separate alternative. re.search scans left to
# right, so 「幫我記」 matched at 「幫」 before 「記住」 could, and 「幫我記住每週五要交
# 報表」 was stored as 「住每週五要交報表」 - the second half of the verb leaked into
# the fact. Making the prefix optional inside one alternative keeps the whole verb.
_REMEMBER_VERB = (r"(?:(?:幫我|請你?|你要)?記(?:住|下來|下|著|錄下來|一下)|"
                  r"你要記得|存(?:起來|下來)|remember)")
_EXPLICIT_RE = re.compile(rf"{_REMEMBER_VERB}\s*[:：]?\s*(.+)$")
_STORE_REQUEST_RE = re.compile(_REMEMBER_VERB)
_SAVES_A_FILE_RE = re.compile(
    r"檔名|存檔|存成|存到|另存|記事本|試算表|[.](?:txt|docx?|xlsx?|pptx?|pdf|csv|png|jpe?g)", re.I)


# A question is not a fact, and a voice transcript is often neither. 「記住、、、」 with a
# dictated fragment behind it stored 「我們上次學說 它是不是也可以收益然後 會不會 重點點
# 補助啊那個」 as something durably true about the owner, and every later turn
# recalled it. Remembering on request is right; remembering a half-formed question
# as an answer is not.
_NOT_A_STATEMENT_RE = re.compile(r"是不是|會不會|有沒有|可不可以|能不能"
                                 r"|[嗎吗呢][。？?！! ]*$|[？?]")
_DISFLUENCY = ("那個", "這個這個", "就是說", "嘅", "呃", "嗯", "啊那")


# Question words as well as question marks: 「我住哪裡」 (no 「？」) was stored as the
# home region 「哪裡」, overwriting 桃園, and the weather shortcut then had no place
# (2026-10-22). 嗎 had only its Simplified form 吗. 幾 / 多少 are left out on
# purpose: 「我住台北好幾年了」 says something.
_ASKING_RE = re.compile(r"你(?:還)?記得|你知道|什麼|[嗎吗]|呢|[？?]|哪(?:裡|裏|兒|邊|個|一)|誰|為什麼|怎麼|怎樣|是否")
_QUESTION_WORD_RE = re.compile(r"哪|誰|什麼|怎麼|怎樣|為什麼")
_PLACE_TAIL_RE = re.compile(r"好幾|好久|很|已經|快要|了|的|啦|喔|耶|呀|附近|一陣子|幾年|多年|那邊|這邊|旁邊")


def is_asking(text: str) -> bool:
    """Public name for _is_asking: the loop's memory gate needs the same test."""
    return _is_asking(text)


def _is_asking(text: str) -> bool:
    """Is this sentence a question rather than a statement?

    The name branch already had this test, because 「你記得我叫什麼嗎」 had been
    stored as the name 「什麼嗎」. Every other inferring branch needed it too:
    「你記得我平常用什麼做表格嗎」 came out of the habit pattern as the durable
    habit 「什麼做表格嗎」. Checking the extracted VALUE cannot catch it - the question
    mark is in the sentence, not in the fragment the pattern captured.
    """
    return bool(_ASKING_RE.search(text or ""))


def _is_a_statement(value: str) -> bool:
    """Worth remembering only if it says something, rather than wonders about it."""
    text = (value or "").strip()
    if len(text) < 2:
        return False
    if _NOT_A_STATEMENT_RE.search(text):
        return False
    return sum(1 for w in _DISFLUENCY if w in text) < 2


# The NAME of a card or an ID is not a secret; its number is. 「記住我的信用卡帳單每月
# 15號繳」 and 「幫我記住金融卡下週要去銀行換新」 were refused as if a card number had
# been handed over. A secret word (密碼 / PIN / 驗證碼…) counts when a value is stated
# beside it; a card / ID word only beside a run of digits. Real tokens always count.
_CARD_OR_ID_WORD_RE = re.compile(r"信用卡|卡號|提款卡|金融卡|身分證|身份證")
_SECRET_WORD_RE = re.compile(
    r"密碼鎖|密碼|password|passwd|pwd|secret|api[\s_-]?key|token|驗證碼|otp|cvv|cvc|\bpin\b|私鑰|private[\s_-]?key",
    re.IGNORECASE)
_STATES_A_VALUE_RE = re.compile(r"^[^，。,；;]{0,8}?(?:是|為|改成|設成|設為|[:：=])\s*\S")
_VALUE_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])(?=[\w@#$%^&*!.\-]*\d)[A-Za-z0-9_@#$%^&*!.\-]{4,}")
_DIGIT_RUN_RE = re.compile(r"\d{4,}|[A-Za-z]\d{8,9}")


def _beside(text: str, match: re.Match, pattern: re.Pattern, reach: int = 12) -> bool:
    return bool(pattern.search(text[max(0, match.start() - reach):match.end() + reach]))


def _looks_secret(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    for m in _SECRET_RE.finditer(t):
        word = m.group(0)
        if _CARD_OR_ID_WORD_RE.fullmatch(word):
            if _beside(t, m, _DIGIT_RUN_RE):
                return True
        elif _SECRET_WORD_RE.fullmatch(word):
            if _STATES_A_VALUE_RE.search(t[m.end():]) or _beside(t, m, _VALUE_TOKEN_RE):
                return True
        else:
            return True          # a real key, token, card or ID number
    return bool(_ID_LIKE_RE.match(t.replace(" ", "")))


def _clean_value(text: str) -> str:
    return (text or "").strip().strip("，。！？!?,.：:「」'\" ")[:_VALUE_MAX]


_NOT_A_JOB_OPENERS = ("說", "不是", "要", "想", "覺得", "來", "去", "剛",
                      "為了", "打算", "準備", "問", "找", "在這", "這邊")
_PLACE_MARKS = ("市", "縣", "區", "鄉", "鎮", "路", "街", "上班")
_NOT_A_JOB_WORDS = ("問題", "什麼", "怎麼", "那個", "這個")


# 「幫我做一張 Excel」 is an instruction, not a self-description - but 我做 opens both
# the occupation and the work-region patterns, so it was filed as occupation=一張 Excel
# and work_region=一張. What separates them is the character in front: an errand is
# handed over (幫/請/替/麻煩), a fact about yourself is not.
_HANDED_OVER = "幫請替麻煩叫讓給"
# A measure word is never a place or a job. 一張 / 兩份 / 三個 are what follows 做 in an
# errand, and _BARE_PLACE accepts ANY two-to-four characters, so they sailed through.
_MEASURE_RE = re.compile(r"^[一二兩三四五六七八九十幾每這那几0-9]"
                         r"\s*[張份個些點下次種樣隻台本頁欄列行篇封項段句]")


def _is_handed_over(text: str, start: int) -> bool:
    """Is the 我 at ``start`` the object of an errand rather than the subject?"""
    return start > 0 and text[start - 1] in _HANDED_OVER


def _place_value(raw: str) -> str:
    """A place, or nothing.

    _BARE_PLACE is any two to four Chinese characters, which is a shape, not
    evidence. On its own it turned 「幫我做一張 Excel」 into work_region=一張 - a
    fact about who the owner is, invented from a spreadsheet request.
    """
    # _BARE_PLACE takes any four characters: 「我住台北好幾年了」 came back 台北好幾.
    # Words that are never part of a place name end it.
    val = _PLACE_TAIL_RE.split(_clean_value(raw), maxsplit=1)[0]
    if len(val) < 2 or len(val) > 20:
        return ""
    if _QUESTION_WORD_RE.search(val):
        return ""                                  # 「哪裡」 is not a place
    if _MEASURE_RE.match(val):
        return ""
    if any(word in val for word in _NOT_A_JOB_WORDS):
        return ""
    return val


def _occupation_value(raw: str) -> str:
    """A job, or nothing. 「我是來問問題的」 was filed as occupation=來問問題的.

    The old guard listed sentence openers and checked only the prefix, so any verb
    phrase it had not thought of became a career. A job is a noun: strip the 做…的
    frame people say it in (我是做房仲的 -> 房仲) and then require what is left to read
    like one.
    """
    val = _clean_value(raw)
    if val.endswith("的"):
        val = val[:-1].strip()
    for lead in ("在做", "從事", "做"):
        if val.startswith(lead) and len(val) > len(lead) + 1:
            val = val[len(lead):].strip()
            break
    if len(val) < 2 or len(val) > 20:
        return ""
    if val.startswith(_NOT_A_JOB_OPENERS):
        return ""
    if any(word in val for word in _NOT_A_JOB_WORDS):
        return ""
    if _MEASURE_RE.match(val):
        return ""
    # A place is not a job. 「我在台北市大安區上班」 was filed as
    # occupation=台北市大安區上班 because 我在 also opens the occupation pattern.
    if any(mark in val for mark in _PLACE_MARKS):
        return ""
    # A job reads like one. 「我是YouTube工作音樂直播」 (2026-10-28, voice: 「播 YouTube 工作
    # 音樂直播」 misheard) became the owner's occupation, and every later answer was told
    # he works in music streaming while he is an estate agent.
    if not _JOB_RE.search(val):
        return ""
    return val


# What a job is called ends or is made with one of these.
_JOB_RE = re.compile(
    r"[師員商匠官農醫護警軍廚]|(?<!工)作家|專家|管家|業|生$|長$|主$|者$|手$|工$|"
    r"學生|仲介|房仲|代書|業務|老闆|經理|主管|主任|顧問|設計|會計|律師|司機|退休|主婦|上班族|"
    r"自由|老師|教授|研究|記者|編輯|攝影|模特|演員|歌手|網紅|創作|直播主|公務|保險|不動產|"
    r"房地產|開店|開.{1,4}店|工程|技工|員工|雜工|打工|臨時工|老板|股東|負責人|"
    r"youtuber|freelanc|engineer|designer|teacher|student|manager|agent|nurse|doctor|driver",
    re.IGNORECASE)


# 「幫我寫一份履歷，做成 Word：我叫王小明，3年行銷經驗」 (2026-10-06) made the owner
# 王小明: what follows the colon of a making request is the material, not the speaker.
_MAKES_SOMETHING_RE = re.compile(r"寫|擬|做|生成|產生|翻|改寫|潤飾|整理|設計|排版|履歷|自傳|"
                                 r"自我介紹|範本|範例|草稿|文案|台詞|劇本|信")


def _in_material(text: str, start: int) -> bool:
    """Is the 我 at ``start`` inside the material of a request to make something?"""
    head = text[:start]
    colon = max(head.rfind("："), head.rfind(":"))
    if colon >= 0 and _MAKES_SOMETHING_RE.search(head[:colon]):
        return True
    # 「幫我寫一段自我介紹，我叫…」 with no colon: the request comes first.
    return bool(re.search(r"(?:幫我|請|替我|麻煩).{0,8}(?:寫|擬|做).{0,10}"
                          r"(?:履歷|自傳|自我介紹|範本|範例|信|台詞|劇本)", head))


_STYLE_CUE_RE = re.compile(r"以後|之後|從現在開始|從今以後|往後|每次都|一律")
_STYLE_VERB_RE = re.compile(r"回答|回覆|回我|說明|解釋|講|整理|報告|寫給我")
_STYLE_WORD_RE = re.compile(r"條列|表格|簡短|精簡|扼要|詳細|重點|長篇大論|白話|口語|正式|一句話|英文|中文|台語|日文")
# Taking a style back is a style too: 「算了，還是用中文回答我」 names no 以後, so the
# earlier 「以後回答我都用英文」 stayed and every later answer came in English.
_STYLE_SWITCH_RE = re.compile(r"還是|改回|換回|改成|換成|不用.{0,6}了|不要再")
_STANDING_RE = re.compile(r"^(?:記得|請|麻煩)?\s*(?:以後|之後都|從現在開始|從今以後|往後)|每次都|一律")


# 「記住：以後存檔都存到文件資料夾」 went through the whole agent loop and took 42s,
# listing a folder to 「confirm」 what memory had already kept. A message that only asks
# to remember needs no model. Anything more after it goes to the loop as before.
_MORE_TO_DO_RE = re.compile(r"然後|接著|順便|再幫|並且|另外|查一下|打開|"
                            r"幫我(?:查|找|打開|做|寫|傳|寄|排|設|算|看|整理|翻譯)")


def is_pure_remember(message: str) -> bool:
    """Is this message nothing but a request to remember something?"""
    text = (message or "").strip()
    explicit = _EXPLICIT_RE.search(text)
    if not explicit or explicit.start() > 4 or _is_asking(text):
        return False
    if explicit.group(0).startswith(("存起來", "存下來")):
        return False
    # 「記住我老婆生日是十月六日，到時候提醒我」 was answered 「記住了」 and the reminder
    # never reached anyone: a reminder, or any second request, is more than remembering.
    from app.agent import claim_gate, routine_intent

    rest = explicit.group(1)
    if routine_intent._ASKS_TO_BE_REMINDED_RE.search(rest) or not claim_gate.may_claim(text):
        return False
    return not _MORE_TO_DO_RE.search(rest)


_EXPLICIT_NAME_RE = re.compile(r"^(?:我的名字(?:是|叫)|我名字叫|我叫|名字(?:是|叫))\s*([一-龥A-Za-z]{1,12})\s*$")
_NOT_LIVING_RE = re.compile(r"不是住(?:在)? *([一-鿿]{2,6}?)(?:[，,。 ]|$)")


def _home_value(text: str) -> str:
    """Where the owner says they live, suffix or not (「住在新竹」, 「住台中西屯」)."""
    if _is_asking(text):
        return ""
    for match in re.finditer(rf"(?:我(?:家在|住在|住)|我的家在) *(?:{_PLACE}|{_BARE_PLACE})", text or ""):
        if text[max(0, match.start() - 2):match.start()].endswith("不是"):
            continue
        raw = next((g for g in match.groups() if g), "")
        return _place_value(raw) or _clean_value(raw)
    return ""


# Memory itself being looked after: a tidy, a version, a restore, a kind of entry.
_MEMORY = r"記憶(?![卡體力棉])"            # 小言's memory, not a memory card / RAM
_MANAGES_MEMORY_RE = re.compile(
    _MEMORY + r"[^，,。]{0,10}(?:整理|還原|復原|恢復|版本|重複|重覆|過時|過期|合併|備份|舊的|錯的|不對的)"
    r"|(?:整理|還原|復原|恢復|合併|備份)[^，,。]{0,6}" + _MEMORY)
# 「把記憶清空」「把你的記憶全部刪掉」「把記憶裡的東西都清掉」 - nothing between 記憶 and the
# verb but 「all of it」 (it was any eight and any four characters).
_CLEAR_ALL_RE = re.compile(
    r"把[^，,。]{0,8}記憶(?:裡面?|中|內)?的?(?:東西|內容|資料)?(?:全部|全都|都|通通|統統|全|給我)*(?:清空|清除|清掉|刪掉|刪除)")


def mirror_default_region() -> str:
    """After memory was replaced as a whole (a restore): the region setting is a copy of
    a remembered fact and follows it - also when the fact is no longer there."""
    best = _repair_default_region()
    if not best:
        database.set_setting("user_default_region", None)
    return best


def extract(message: str) -> dict[str, Any]:
    """Parse a user message into durable facts, forget targets, and refusals."""
    text = (message or "").strip()
    facts: list[dict] = []
    forget: list[dict] = []
    refused: list[str] = []
    if not text:
        return {"facts": facts, "forget": forget, "refused": refused, "clear_all": False}

    if _MANAGES_MEMORY_RE.search(text) and not _STORE_REQUEST_RE.search(text):
        # 「把記憶裡重複的刪掉」「把記憶還原到刪除之前」: tidying and versions (the
        # memory_versions tool), not a command to forget. The first wiped ALL memory, the
        # last would have deleted every fact holding 「之前」 (review before 0.1.92).
        return {"facts": [], "forget": [], "refused": [], "clear_all": False}
    if re.search(r"(清除|清空|刪除|刪掉|忘記|忘掉).{0,8}(所有|全部).{0,4}記憶", text) or _CLEAR_ALL_RE.search(text):
        return {"facts": [], "forget": [], "refused": [], "clear_all": True}

    forget_match = re.search(r"(忘記|忘掉|不要記得|別記得|刪除|刪掉|清除)\s*(.*)$", text)
    if forget_match:
        target = forget_match.group(2)
        key = _intent_to_key(target)
        if key:
            forget.append({"kind": PROFILE, "key": key})
        else:
            noun = re.search(r"([一-龥A-Za-z0-9]{1,20})", target)
            if noun:
                forget.append({"value_contains": noun.group(1)})
        return {"facts": [], "forget": forget, "refused": [], "clear_all": False}

    # 「幫我存起來，檔名 xxx.txt」 saves a FILE. 存起來 is also how people say 「remember
    # this」, and the file name was stored as a durable fact about the owner.
    # Only the ambiguous verb: 「記住：以後存檔都存到文件資料夾」 is a real 記住 and a
    # correction worth keeping, even though it mentions 存檔.
    explicit = _EXPLICIT_RE.search(text)
    if explicit and explicit.group(0).startswith(("存起來", "存下來")) and _SAVES_A_FILE_RE.search(text):
        explicit = None
    if explicit:
        val = _clean_value(explicit.group(1))
        if val:
            # Judge the WHOLE sentence, not just the tail: 「把我的 Google 密碼記下來，
            # 是 abc12345」 puts the word 密碼 before the verb and the value after it.
            if _looks_secret(val) or _looks_secret(text):
                refused.append(val)
            elif _is_a_statement(val) and _home_value(val):
                # 「記住：我住在新竹」 was a generic note, so a later 「我住楊梅」 could
                # not replace it and both were recalled as where the owner lives.
                facts.append(_fact(PROFILE, "home_region", _home_value(val), 0.9, "explicit"))
            elif _is_a_statement(val) and _EXPLICIT_NAME_RE.search(val):
                # 「記住：我的名字是王先生」 was kept as the note 「名字是王先生」: a letter
                # was signed with it, but a later 「我叫陳小明」 could never replace it.
                facts.append(_fact(PROFILE, "name",
                                   _clean_value(_EXPLICIT_NAME_RE.search(val).group(1)), 0.9, "explicit"))
            elif _is_a_statement(val):
                facts.append(_fact(FACT, _slug(val), val, 0.9, "explicit"))
        return {"facts": facts, "forget": [], "refused": refused, "clear_all": False}

    home = None if _is_asking(text) else re.search(rf"(?:我(?:家|住在附近|住在|住|人在|常在)|我的家在)\s*{_PLACE}", text)
    if home and _in_material(text, home.start()):
        home = None
    if home:
        facts.append(_fact(PROFILE, "home_region", _clean_value(home.group(1)), 0.85, "stated"))
    elif _home_value(text) and not _in_material(text, len(text)):
        facts.append(_fact(PROFILE, "home_region", _home_value(text), 0.85, "stated"))
    # 「你記錯了，我不是住新竹，我住台中西屯」: the old place goes, not just a new one added.
    wrong = None if _is_asking(text) else _NOT_LIVING_RE.search(text)
    if wrong:
        forget.append({"value_contains": wrong.group(1)})

    # Where the work is, which for an estate agent is what every later question is
    # about. 「我是房仲，主要在新竹竹北做中古屋」 stored the job and threw the area
    # away, so a new conversation asking 「幫我查民生路的行情」 came back with
    # 「你說的民生路是指哪個縣市呢？」 and a guess at 新竹. A district and a residence
    # are different facts; both can name the region a question defaults to.
    work = None if _is_asking(text) else re.search(
        rf"(?:主要(?:在|負責|做|跑)|我(?:負責|跑|做)|負責區域是|負責|"
        rf"我的區域是|區域是|我在)\s*(?:{_PLACE}|{_BARE_PLACE})", text)
    if work and not _is_handed_over(text, work.start()) and not _in_material(text, work.start()):
        # Two alternatives, two groups: take whichever one matched.
        named = next((g for g in work.groups() if g), "")
        value = _place_value(named)
        if value:
            facts.append(_fact(PROFILE, "work_region", value, 0.85, "stated"))

    # 「你記得我叫什麼嗎」 was stored as the name 「什麼嗎」, and 小言 then told the
    # owner that was his name and made a joke about it. A question is not an
    # introduction: the pattern must not run when the sentence is asking.
    _asking = _is_asking(text)
    name = None if _asking else re.search(
        r"(?:我叫|我的名字是|我名字叫)\s*([一-龥A-Za-z]{1,12})", text)
    if name and _in_material(text, name.start()):
        name = None
    if name:
        val = _clean_value(name.group(1))
        if val and not _looks_secret(val):
            facts.append(_fact(PROFILE, "name", val, 0.85, "stated"))

    # What the user does for a living. 「我是房仲，主要做中古屋」 was remembered as
    # nothing at all, and it is the single most useful fact about the person using
    # this: it colours what every later request is probably about. An assistant that
    # has to be told your job each morning is not one that knows you.
    work = None if _is_asking(text) else re.search(r"我(?:是|在做|在|做|從事|職業是|工作是)\s*""([一-龥A-Za-z0-9 ]{2,20}?)(?:，|,|。|；|;|$|主要)", text)
    if work and not _is_handed_over(text, work.start()) and not _in_material(text, work.start()):
        val = _occupation_value(work.group(1))
        if val and not _looks_secret(val):
            facts.append(_fact(PROFILE, "occupation", val, 0.8, "stated"))

    common = None if _is_asking(text) else re.search(
        r"(?:我(?:常用|常開|常去|平常用|通常用)|常用)"
        r"(?:的)?(?:網站|網頁|工具|AI工具|任務|工作區)?"
        r"(?:是|有|包括|包含|[:：])\s*([一-龥A-Za-z0-9 、，,.-]{1,48})",
        text,
    )
    if common:
        val = _clean_value(common.group(1))
        if val and not _looks_secret(val):
            facts.append(_fact(HABIT, "common_tools", val, 0.75, "stated"))

    habit = None if (_is_asking(text) or common) else re.search(r"(?:我(?:習慣|通常|平常|都會|都用|常用))\s*(?:用|使用)?\s*([一-龥A-Za-z0-9 ]{1,24})", text)
    if habit:
        val = _clean_value(habit.group(1))
        if val and not _looks_secret(val):
            facts.append(_fact(HABIT, _slug(val), val, 0.7, "stated"))

    # 「以後回答我盡量用條列式，不要長篇大論」 was acknowledged and then forgotten:
    # nothing matched it, so the next conversation answered in paragraphs again. How
    # the person wants to be answered is ONE standing preference, replaced when restated.
    if (not _is_asking(text) and (_STYLE_CUE_RE.search(text) or _STYLE_SWITCH_RE.search(text))
            and _STYLE_VERB_RE.search(text) and _STYLE_WORD_RE.search(text) and not _looks_secret(text)):
        style = _clean_value(text)
        if style:
            facts.append(_fact(PREFERENCE, "reply_style", style, 0.85, "stated"))
            # 「以後回答我都用英文」 also read as the habit 「我都用英文」 and a bare 「英文」
            # was kept beside the style: one sentence, one preference.
            facts = [f for f in facts if not (f["kind"] == HABIT and f["value"] in style)]

    # 「以後幫我存檔的時候，檔名前面都加上日期」 was answered 「記下了」 and nothing was
    # kept: it is not about how to reply, so the style rule above passed it by, and the
    # next document came out without a date. A standing instruction is itself the thing
    # to remember - it opens with 以後 / 從現在開始, or says 每次都 / 一律.
    # 「以後每天早上提醒我喝水」 is a schedule, which the routine owns.
    if (not _is_asking(text) and _STANDING_RE.search(text) and not _looks_secret(text)
            and not re.search(r"提醒|每天|每週|每月|每個禮拜|每星期", text)
            and not any(f["key"] == "reply_style" for f in facts)):
        rule = _clean_value(re.sub(r"^(?:記得|請|麻煩)\s*", "", text))
        if rule:
            facts.append(_fact(PREFERENCE, "rule:" + _slug(rule), rule, 0.8, "stated"))

    pref = None if _is_asking(text) else re.search(r"我(?:喜歡|偏好|比較喜歡|希望|想要)\s*([一-龥A-Za-z0-9 ]{1,24})", text)
    if pref:
        val = _clean_value(pref.group(1))
        if val and not _looks_secret(val):
            facts.append(_fact(PREFERENCE, _slug(val), val, 0.7, "stated"))

    # 「我做房仲」 matched both patterns off the same words, so the job was also filed
    # as the district he covers. One span is one fact, and 「我做 X」 is a job far more
    # often than a place - a place says so (市/區/路/街) or is reached by a phrasing
    # that only fits one (我負責 / 主要跡 / 我的區域是).
    occupations = {f["value"] for f in facts if f["key"] == "occupation"}
    facts = [f for f in facts
             if not (f["key"] == "work_region" and f["value"] in occupations)]
    # The statement test guarded only the explicit 「記住…」 branch, so
    # 「你記得我平常用什麼做表格嗎」 came out of the HABIT pattern as the durable
    # habit 「什麼做表格嗎」: asking whether it remembers something stored the
    # question as the answer. Every branch produces a value, so every branch is
    # checked - the same fix the name pattern already got on its own.
    facts = [f for f in facts if _is_a_statement(f["value"])]
    return {"facts": facts, "forget": forget, "refused": refused, "clear_all": False}


_REVALIDATORS = {"work_region": lambda v: bool(_place_value(v)),
                 "occupation": lambda v: bool(_occupation_value(v)),
                 "home_region": lambda v: bool(_place_value(v))}


def load(kind: str | None = None) -> list[dict[str, Any]]:
    """Every remembered fact, newest first. The read side of the memory store.

    understanding._known_districts already asked for this — guarded by
    ``hasattr(user_memory, "load")``, which was always False because the function
    did not exist. So the remembered home region never reached the place resolver,
    and 「查民生路的行情」 kept asking which city of an owner whose city was on file.
    A guard that tolerates a missing function tolerates the feature being off.
    """
    from app.db import database

    try:
        return list(database.list_user_memories(kind))
    except Exception:  # noqa: BLE001 - memory is a hint, never a requirement
        return []


def drop_unsupported_profile_facts() -> dict[str, Any]:
    """Unlearn what the rules would no longer learn.

    The store could learn and forget on request, but it never re-examined what it
    already held - so a fact captured by a rule that has since been corrected was
    believed forever. 「幫我做一張 Excel」 had been filed as occupation=一張 Excel,
    and every later turn recalled it as something true about the owner.

    Only the profile keys with a validator are re-checked, and only to DROP: this
    never rewrites a value or invents one. Anything the owner stated explicitly
    (source=explicit) is left alone - they said it, so it is not ours to overrule.
    """
    from sqlmodel import select

    from app.db import database
    from app.db.models import UserMemory

    dropped: list[dict[str, str]] = []
    try:
        database.init_db()
        with database.get_session() as session:
            for row in session.exec(select(UserMemory)).all():
                check = _REVALIDATORS.get(row.key)
                if check is None or row.source == "explicit":
                    continue
                if not check(row.value or ""):
                    dropped.append({"key": row.key, "value": row.value})
                    session.delete(row)
            if dropped:
                session.commit()
        repaired = _repair_default_region()
    except Exception:  # noqa: BLE001 - housekeeping must never break startup
        return {"dropped": 0, "items": [], "default_region": ""}
    return {"dropped": len(dropped), "items": dropped, "default_region": repaired}


def _repair_default_region() -> str:
    """The region setting is a COPY of a remembered fact, and it was poisoned too.

    capture() mirrors home_region/work_region into the user_default_region setting,
    and that setting - not the memory table - is what the whole place ladder reads.
    So work_region=一張 became the default region for every question, while the real
    桃園市楊梅區 sat in memory unread. Cleaning the facts and leaving the copy behind
    is the half-fix that caused this in the first place.

    Returns what the setting ended up as (empty when cleared).
    """
    from app.db import database

    facts = {f["key"]: str(f.get("value") or "") for f in load(PROFILE)}
    best = ""
    for key in ("work_region", "home_region"):
        value = facts.get(key, "")
        if value and _place_value(value):
            best = value
            break
    current = str(database.get_setting("user_default_region", None) or "")
    if current and _place_value(current) and current == best:
        return current
    if best:
        database.set_setting("user_default_region", best)
        return best
    if current and not _place_value(current):
        database.set_setting("user_default_region", None)
    return ""


_INTENT_KEYS = {
    "name": ("名字", "姓名", "稱呼", "我叫"),
    "home_region": ("家", "住", "住址", "地址", "地區", "位置"),
    "work_region": ("負責區", "區域", "商圈", "跑的區"),
}


def _intent_to_key(target: str) -> str:
    for key, words in _INTENT_KEYS.items():
        if any(w in target for w in words):
            return key
    return ""


def _slug(value: str) -> str:
    return re.sub(r"\s+", "_", (value or "").strip())[:32]


def _fact(kind: str, key: str, value: str, confidence: float, source: str) -> dict:
    return {"kind": kind, "key": key, "value": value,
            "confidence": confidence, "source": source}


# A reply that says memory changed. 「已幫您更正為 3 月 15 日」 was said with nothing
# written; the loop checks this against what the memory actually holds.
_CLAIMS_MEMORY_RE = re.compile(r"記住了|記下了|記好了|記起來了|記住[^。！？\n]{1,8}了|已(?:幫[您你])?更正|已(?:幫[您你])?更新.{0,8}記|"
                               r"已(?:經)?(?:幫[您你])?(?:從記憶(?:庫)?中)?(?:清除|忘記|刪除|移除).{0,12}[記紀]|"
                               r"我會記得|幫[您你]記(?:住|下)|"
                               # 「我已經把你做室內設計這件事記在我的腦海裡囉」 - nothing was kept.
                               r"記在[^。！？\n]{0,6}(?:腦海|腦子|腦中|心裡|心上|記憶)|"
                               r"(?:存|放|寫)(?:進|到|在)[^。！？\n]{0,4}記憶")


def claims_memory_change(text: str) -> bool:
    return bool(_CLAIMS_MEMORY_RE.search(text or ""))


def fingerprint() -> tuple:
    """What long-term memory holds right now, to tell whether a turn changed it."""
    try:
        return tuple(sorted((m["id"], str(m.get("value") or "")) for m in database.list_user_memories()))
    except Exception:  # noqa: BLE001 - never fail a reply over the check
        return ()


def capture(message: str) -> dict[str, Any]:
    parsed = extract(message)
    if not (parsed["clear_all"] or parsed["forget"] or parsed["facts"]):
        return {"stored": [], "forgotten": 0, "refused": parsed["refused"], "cleared": False}
    # One sentence is one change: ONE version before it (three facts in a sentence made
    # three, and 「還原記憶」 took back only the last).
    from app.agent import memory_versions

    memory_versions.snapshot("before_change")
    with memory_versions.bulk():
        return _capture(parsed)


def _capture(parsed: dict[str, Any]) -> dict[str, Any]:
    if parsed["clear_all"]:
        removed = database.clear_user_memories()
        database.set_setting("user_default_region", None)
        return {"stored": [], "forgotten": removed, "refused": [], "cleared": True}

    forgotten = 0
    for f in parsed["forget"]:
        if "key" in f:
            forgotten += database.delete_user_memories_where(kind=f["kind"], key=f["key"])
            if f.get("key") == "home_region":
                database.set_setting("user_default_region", None)
        elif f.get("value_contains"):
            forgotten += database.delete_user_memories_where(value_contains=f["value_contains"])

    stored = []
    for fact in parsed["facts"]:
        row = database.upsert_user_memory(
            fact["kind"], fact["key"], fact["value"],
            confidence=fact["confidence"], source=fact["source"])
        stored.append(row)
        # Either fact answers 「which city does an unqualified place name mean」. The
        # work area wins when both are known, because that is what the questions are
        # about - entity_resolution reads this one setting.
        if fact["kind"] == PROFILE and fact["value"] \
                and fact["key"] in ("home_region", "work_region"):
            current = database.get_setting("user_default_region", None)
            if fact["key"] == "work_region" or not current:
                database.set_setting("user_default_region", fact["value"])

    return {"stored": stored, "forgotten": forgotten,
            "refused": parsed["refused"], "cleared": False}


_LABELS = {"home_region": "居住地區", "work_region": "主要區域", "name": "名字",
           "reply_style": "回覆偏好（每次回答都要照做）"}

# How a kept fact is said back. A profile row keeps only the value, and a new user's
# 「幫我記住我住在桃園楊梅」 was answered 「記住了：桃園楊梅。之後會照這樣做」 - a place, and
# a promise to 「do it this way」 that belongs to an instruction, not a fact (2026-11-15).
_SAID_BACK = {"home_region": "你住在{v}", "work_region": "你主要在{v}", "name": "你叫{v}",
              "occupation": "你的工作是{v}"}


def said_back(row: dict) -> str:
    """One kept fact as 小言 says it back to the owner (the owner's 我 becomes 你)."""
    value = str((row or {}).get("value") or "").strip()
    form = _SAID_BACK.get(str((row or {}).get("key") or "")) if (row or {}).get("kind") == PROFILE else None
    return form.format(v=value) if form else re.sub(r"我", "你", value)


def is_instruction(row: dict) -> bool:
    """A kept way of working (以後… / reply style) rather than a fact about the owner."""
    key = str((row or {}).get("key") or "")
    return key.startswith("rule:") or key == "reply_style" or (row or {}).get("kind") == PREFERENCE
_KIND_LABELS = {
    PROFILE: "個人資料", PREFERENCE: "偏好", HABIT: "習慣",
    ENTITY: "常用項目", FACT: "記憶",
}


def recall(message: str, *, limit: int = 8) -> str:
    memories = database.list_user_memories()
    if not memories:
        return ""
    note = recall_note(select_relevant(message, memories, limit=limit))
    from app.agent import memory_history

    before = memory_history.note_for(message)
    return "\n".join(part for part in (note, before) if part)


# Principles learned from corrections that ride on every turn: the newest ones. (Rules the
# owner stated themselves, the profile and the reply style always ride.)
LESSONS_ON_EVERY_TURN = 12
# Facts about THIS request that still get in when the always-on ones fill the limit.
MIN_RELEVANT_FACTS = 3


def select_relevant(message: str, memories: list[dict], *, limit: int = 8) -> list[dict]:
    text = message or ""
    always: list[dict] = []
    mentioned: list[dict] = []
    extras: list[dict] = []
    lessons = 0
    for m in memories:                               # newest first
        key = str(m.get("key") or "")
        # How to answer applies to every answer, like a profile fact does.
        # So does a standing rule: 「以後檔名都加日期」 is about every later file, and
        # the request it applies to never repeats its words.
        if m.get("kind") == PROFILE or key == "reply_style" or key.startswith("rule:"):
            if key.startswith("rule:lesson:"):
                lessons += 1
                if lessons > LESSONS_ON_EVERY_TURN:
                    continue
            always.append(m)
        elif m.get("value") and m["value"] in text:
            mentioned.append(m)
        else:
            extras.append(m)
    # The rest by how much they share with the message (characters pairs, rarer facts
    # no worse than older ones): once facts are kept from conversations there are dozens,
    # and the first eight by date were rarely the ones the question was about.
    from app.agent import work_notes

    extras.sort(key=lambda m: work_notes.similarity(str(m.get("value") or ""), text)[0], reverse=True)
    # The always-on ones are never cut: with a profile and a few rules past the limit,
    # 「chosen[:limit]」 silently dropped the newest lessons and even a fact named in the
    # message - the owner corrected 小言 and the correction never reached the model.
    room = max(min(MIN_RELEVANT_FACTS, limit), limit - len(always))
    return always + (mentioned + extras)[:room]


def recall_note(memories: list[dict]) -> str:
    if not memories:
        return ""
    bits = []
    for m in memories:
        label = (_LABELS.get(m.get("key"))
                 or ("從糾正學到的原則（之後都要照做）"
                     if str(m.get("key") or "").startswith("rule:lesson:") else "")
                 or ("從對話記下的（主人沒有明說要記，可能不準）" if m.get("source") == "inferred" else "")
                 or _KIND_LABELS.get(m.get("kind"), "記憶"))
        bits.append(f"{label}={m.get('value')}")
    note = "關於使用者的長期記憶（僅供參考，使用者可隨時要求忘記）：" + "；".join(bits)
    # 「以後回答我都用英文」 was kept and the next answer still came in Chinese: the
    # system prompt's 「用繁體中文說明」 outweighed a line marked 僅供參考.
    lang = reply_language(memories)
    if lang:
        note += (f"\n回覆語言:使用者要求之後都用{lang}回答。這一條優先於「用繁體中文回覆」的預設，"
                 f"整段回覆請用{lang}寫（檔名、路徑等原文照舊）。")
    return note


_REPLY_LANGUAGES = (("英文", "英文"), ("英語", "英文"), ("日文", "日文"), ("日語", "日文"),
                    ("台語", "台語"))


def reply_language(memories: list[dict]) -> str:
    """The language a kept reply style asks for, or "" for the default."""
    for m in memories or []:
        if m.get("key") != "reply_style":
            continue
        value = str(m.get("value") or "")
        for word, lang in _REPLY_LANGUAGES:
            if word in value and not re.search(r"不(?:要|用)\S{0,3}" + word, value):
                return lang
    return ""


def is_secret_store_request(message: str) -> bool:
    """True when the user is asking us to KEEP something credential-like.

    Answering this in the loop is unsafe in two ways: the model cannot know what
    the memory layer actually did (it silently refuses), and it tends to quote the
    value back — which then travels into the transcript, the summary, the task
    state, and out through text-to-speech.
    """
    text = (message or "").strip()
    if not text or not _STORE_REQUEST_RE.search(text):
        return False
    return _looks_secret(text)


def secret_refusal_reply() -> str:
    """Refuse in plain language and NEVER repeat the value back."""
    return ("密碼、驗證碼、卡號這類東西我不會保存，也不會寫進記錄裡——"
            "萬一哪天有人翻我的紀錄，那就等於幫你外洩。"
            "這類資料請放在瀏覽器或系統的密碼管理員，"
            "那裡才有加密保護。其他像稱呼、慣用地區、偏好，我很樂意記著。")


def remember_answered_region(message: str, history: list | None = None) -> str:
    """Keep the answer to 「你說的民生路是指哪個縣市呢？」.

    小言 asked which city, the owner answered 楊梅, the lookup worked - and the
    answer was thrown away. The next conversation asked again, and asked a 房仲
    whether he meant property, stock, used-car or gold 行情. One question, asked
    once, is the difference between an assistant and a form.

    Only when a location was actually being asked for, only when nothing is set
    yet, and only for a place: an answer to some other question is not a region.
    Returns the region it stored, or "".
    """
    # The clarification writes awaiting_clarification into context_update, and the
    # conversation state keeps only three keys - so that flag never survives the
    # turn. Read what 小言 actually asked instead; the question is in the history.
    last_reply = ""
    for entry in reversed(list(history or [])):
        role = str((entry or {}).get("role") or "")
        if role == "assistant":
            last_reply = str((entry or {}).get("content") or "")
            break
    if not last_reply or "?" not in last_reply and "？" not in last_reply:
        return ""
    asked_about_place = any(word in last_reply
                            for word in ("縣市", "地點", "區域", "地區", "哪裡", "哪裏", "哪一區"))
    if not asked_about_place:
        return ""
    try:
        from app.db import database

        if database.get_setting("user_default_region", None):
            return ""
    except Exception:  # noqa: BLE001
        return ""
    from app.agent import understanding

    address = understanding.extract_address(message) or {}
    region = (address.get("city") or "") + (address.get("district") or "")
    if not region:
        bare = str(message or "").strip()
        # A one-word answer to 「which city」 is the city, even without the suffix.
        if 2 <= len(bare) <= 6 and not any(ch.isdigit() for ch in bare):
            region = bare
    if len(region) < 2:
        return ""
    database.upsert_user_memory(PROFILE, "work_region", region,
                                confidence=0.8, source="answered_clarification")
    database.set_setting("user_default_region", region)
    return region
