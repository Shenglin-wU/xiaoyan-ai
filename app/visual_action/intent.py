"""The task as a structure: what kind of request it is, its steps, and what each step needs.

M10-A (2026-11-24). The independent evaluation of the vision-to-action milestone found
「幫我按「確認預約」」 read as a request to CHECK something, because 確認 inside the button's
name was read as the sentence's verb. The cause is reading the sentence and its quoted names
as one string. So:

  1. Quoted spans (「…」『…』“…” "…") are taken out first and stand as placeholders: a
     quoted span is an argument - a control's name, a file, a field, words to type - never
     the verb of the sentence.
  2. The sentence is cut into clauses at its own sequence marks (然後 / 接著 / 再 / 之後 /
     並 / ， / ；), and each clause is read on its skeleton for ONE operation, from a small
     grammar of operations (press, open, type into a field, append, save, a consequential act,
     a question about a result, a check of an existing result, a prohibition) - not from
     phrases of particular tasks.
  3. Kinds of request, kept apart:
       ask_result     "主管核准了嗎？"                 - is something already done?
       verify_result  "確認一下預約有沒有成功"         - check an existing result
       perform        "幫我按「確認預約」"             - do it
       unclear        "幫我確認預約"                   - confirm (do) or check? it is asked
     A perform step that is consequential (delete / publish / send / pay) still needs the
     owner's explicit grant (decide.Grant) - the parse never authorizes anything.
  4. Each step carries what it needs to see afterwards (status.needed_for of its clause and
     control): an approval is not a delivery, a submission is not a publication.

Clauses that name no operation are context ("報名表都填好了") and are dropped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field as dc_field
from typing import Optional

from app.visual_action import status

QUOTE_RE = re.compile(r"「([^」]+)」|『([^』]+)』|“([^”]+)”|\"([^\"]+)\"")
# A comma between digits that groups thousands (45,000) is part of the number, not a clause
# break (M10-I: 「金額改成45,000」 was split into 「…改成45」 and 「000」).
_SPLIT_RE = re.compile(r"(?:，|(?<![0-9]),|,(?![0-9]{3}(?![0-9]))|；|;|。|然後|接著|之後|再來|並且|，?並(?=[^且])|，?再(?=[按點打開輸填加存選寄送發刪把用在]))")
_PH_RE = re.compile(r"§(\d+)§")
# A clause that forbids: what it names is never done in this task.
_FORBID_RE = re.compile(r"^(?:但|可是|而且|並且)?(?:還|也|都|就|暫時|目前|先|請|千萬)*"
                        r"(?:不要|別|勿|不用|不必|不可以|不能|先別|還沒要)")
# 「發佈先不要」「發佈的部分先別動」: the prohibition said after what it forbids.
_FORBID_TAIL_RE = re.compile(r"(?:先|還|暫時|都)?(?:不要|別|不用|不必)(?:再)?[^\s，,]{0,2}?\s*(?:了|喔|哦)?\s*$")
# 「其他的都留著」「其他工單維持原樣」: the other records are kept as they are - a constraint the
# exact-record binding already keeps, never something to do.
_KEEP_OTHERS_RE = re.compile(r"^(?:但|而且)?(?:其他|其餘|別的|剩下)[^，,]{0,8}?(?:都|全部|一律)?"
                             r"(?:留著|保留|留下|不動|維持(?:原樣|原狀)?|照舊|不變)\s*(?:就好|即可)?\s*$")
_QUESTION_RE = re.compile(r"[?？]\s*$|(?:嗎|呢|了沒|沒有)\s*[?？。]?\s*$|有沒有|是否|是不是|了沒|成功沒|\b(?:did|has|have|is|was|were)\b",
                          re.I)
_CHECK_VERB_RE = re.compile(r"確認|檢查|核對|查一下|看一下|看看|\b(?:check|verify|confirm whether|see if)\b", re.I)
_RESULT_WORDS_RE = re.compile(r"有沒有|是否|是不是|了沒|成功|完成|狀態|結果|通過|核准|寄出|送出|發佈|發布|\b(?:whether|status|if)\b",
                              re.I)
_TIME_DOT = r"(?<![0-9０-９一二三四五六七八九十兩零幾])點(?![半鐘整多])"
_PRESS_RE = re.compile(r"(?:按|點擊|點選|" + _TIME_DOT + r"|\b(?:click|press|tap)\b)\s*(?:一下)?\s*(?:§(\d+)§|(.+))", re.I)
_OPEN_RE = re.compile(r"(?:打開|開啟|\bopen\b)\s*(?:§(\d+)§|(\S.*))", re.I)
# 「開會議記錄_1125.txt」: a bare 開 opens when what follows is a file name (it carries an
# extension) or a quoted name - 開會 / 開始 / 開車 name no file.
_OPEN_FILE_RE = re.compile(r"^開\s*(?:§(\d+)§|(?P<f>[^\s，,]+?\.[A-Za-z0-9]{1,5}))\s*(?:來|一下)?$")
_TYPE_RE = re.compile(
    r"(?:在)?\s*(?:§(?P<fq>\d+)§|(?P<fw>[^§，,]{1,12}?))?\s*(?:欄位|欄|框|裡面|裡|中|內|的最後|最後面|最後|後面|結尾)?\s*"
    r"(?:填入|填上|填寫|填|輸入|寫上|寫入|打上|加上|改成|改為|\b(?:type|enter|fill in|write)\b)\s*§(?P<tq>\d+)§", re.I)
_SAVE_RE = re.compile(r"存檔|儲存|保存|(?<![^\s，,。再先就後都也要請把將並得完好了])存(?:起來|好|一下)|\bsave\b", re.I)
_APPEND_FIELD_RE = re.compile(r"^(?:檔案|文件|文件的|筆記|這份(?:文件|筆記|檔案)?)?(?:的)?(?:最後|最後面|後面|結尾)?$")
_POLITE_RE = re.compile(r"^(?:請你?|幫我|麻煩你?|可以幫我|能不能幫我|you\s+)?", re.I)

ASK, VERIFY, PERFORM, UNCLEAR, NONE = "ask_result", "verify_result", "perform", "unclear", "none"
MAX_PLANNED_STEPS = 6                     # this milestone: a small, bounded sequence


@dataclass
class Step:
    op: str                               # press / open / type / save / act / ask / verify
    clause: str                           # the clause as written (quotes put back)
    control: str = ""                     # a control's exact name, when quoted
    target: str = ""                      # a thing on the screen (file, row), when quoted
    field: str = ""                       # where to type ("" = the document / the focus)
    text: str = ""                        # what to type
    needs: set = dc_field(default_factory=set)   # statuses that show it done (status.needed_for)
    scope: str = ""                       # the words describing the record (「王先生三月份報價單」), unquoted

    def as_dict(self) -> dict:
        return {"op": self.op, "clause": self.clause, "control": self.control, "target": self.target,
                "field": self.field, "text": self.text, "needs": sorted(self.needs)}


@dataclass
class Intent:
    kind: str
    steps: list[Step]
    forbidden: list[str]                  # clauses that forbid (their consequential kinds below)
    forbidden_kinds: set
    quotes: list[str]
    reason: str = ""
    # M10-F: what became of every clause - {'clause', 'role': step / prohibition / topic /
    # context / courtesy / unresolved, 'step': index}. Nothing is dropped without a role.
    units: list = dc_field(default_factory=list)

    @property
    def unresolved(self) -> list[str]:
        return [u["clause"] for u in self.units if u["role"] == "unresolved"]

    def as_dict(self) -> dict:
        return {"kind": self.kind, "steps": [s.as_dict() for s in self.steps], "forbidden": self.forbidden,
                "forbidden_kinds": sorted(self.forbidden_kinds), "reason": self.reason,
                "units": [dict(u) for u in self.units]}


def _skeleton(task: str) -> tuple[str, list[str]]:
    quotes: list[str] = []

    def keep(m: re.Match) -> str:
        quotes.append(next(g for g in m.groups() if g is not None))
        return f"§{len(quotes) - 1}§"
    return QUOTE_RE.sub(keep, str(task or "")), quotes


def _put_back(s: str, quotes: list[str]) -> str:
    return _PH_RE.sub(lambda m: f"「{quotes[int(m.group(1))]}」", s)


def _q(n: Optional[str], quotes: list[str]) -> str:
    return quotes[int(n)] if n is not None and int(n) < len(quotes) else ""


# M10-B: typing is read from the clause's STRUCTURE - content in quotes, and a place for it:
# a quoted field, a field word (欄 / 框 / 格…), or a position in a document - whatever verb
# stands between them (「打」「加一行」「寫進」 need no list). The position words are a closed
# set of places, not of phrasings. Only an unquoted field with no field word still needs a
# typing verb to tell where the field's name ends (_TYPE_VERB_RE) - a known limitation.
_POSITION_RE = re.compile(r"(?:檔案|文件|筆記|清單|內容|文字)?(?:的)?(?:最後面|最下面|最下方|最底下|最底部|最後一行|最後|"
                          r"末尾|結尾|後面|底部|下方|下一行|末端|\b(?:at the end|at the bottom)\b)", re.I)
_FIELD_WORD_RE = re.compile(r"^(?P<f>[^§，,]{1,12}?)(?:欄位|欄|輸入框|搜尋框|框|格|區塊)")
_FIELD_TAIL_RE = re.compile(r"^(?:欄位|欄|輸入框|搜尋框|框|格|區塊|裡面|裡|中|內)")
_PLACE_LEAD_RE = re.compile(r"^(?:在|於|往|到|把|將)\s*")
_TYPE_VERB_RE = re.compile(r"填入|填上|填寫|填|輸入|寫上|寫入|打上|加上|改成|改為|\b(?:type|enter|fill in|write)\b", re.I)
_PRESS_VERB_RE = re.compile(r"^(?:按|點擊|點選|" + _TIME_DOT + r"|\b(?:click|press|tap)\b)", re.I)
_OPEN_VERB_RE = re.compile(r"^(?:打開|開啟|\bopen\b)", re.I)
_NOT_TYPING_RE = re.compile(r"寄|傳送|發佈|發布|發文|刪|移除|付款|結帳|購買|\b(?:send|delete|publish|pay)\b", re.I)
# M10-C: what governs a quoted span is the word right before it (its verb) and right after it
# (a reference to a record). 「「年終清倉」那篇幫我按「發佈」」: the first quote is followed by
# 那篇 - a record; the second is preceded by 按 - a control. Neither is text to type.
_GOVERNED_BY_PRESS_RE = re.compile(r"(?:按下|按一下|按|點擊|點選|點一下|" + _TIME_DOT + r"|\b(?:click|press|tap)\b)\s*(?:一下)?\s*$", re.I)
_GOVERNED_BY_OPEN_RE = re.compile(r"(?:打開|開啟|\bopen\b)\s*$", re.I)
_RECORD_REF_RE = re.compile(r"^\s*(?:那|這|該)?\s*(?:一)?\s*(?:篇|封|份|筆|則|張|個|項|列|件|支|首|頁|檔|張單)"
                            r"|^\s*的(?![最後末結底欄框格輸內裡])")
_PRESS_ON_PH_RE = re.compile(r"(?:按下|按一下|按|點擊|點選|點一下|" + _TIME_DOT + r"|\b(?:click|press|tap)\b)\s*(?:一下)?\s*§(\d+)§", re.I)


def roles(body: str, quotes: list[str]) -> dict[int, str]:
    """{quote index: 'control' | 'target' | 'app_or_file' | ''} read from each quote's
    surroundings in one clause. '' = not decided here (text, field - read by _typing)."""
    out: dict[int, str] = {}
    phs = list(_PH_RE.finditer(body))
    for i, m in enumerate(phs):
        n = int(m.group(1))
        before = body[phs[i - 1].end() if i else 0:m.start()]
        after = body[m.end():phs[i + 1].start() if i + 1 < len(phs) else len(body)]
        if _GOVERNED_BY_PRESS_RE.search(before):
            out[n] = "control"
        elif _GOVERNED_BY_OPEN_RE.search(before):
            out[n] = "app_or_file"
        elif _RECORD_REF_RE.search(after):
            out[n] = "target"
        else:
            out[n] = ""
    return out


def _typing(body: str, quotes: list[str], full: str) -> Optional[Step]:
    phs = list(_PH_RE.finditer(body))
    if not phs:
        return None
    content = phs[-1]
    r = roles(body, quotes)
    if r.get(int(content.group(1))) in ("control", "app_or_file", "target"):
        return None                              # pressed / opened / a record - never typed
    if len(phs) >= 2 and r.get(int(phs[-2].group(1))) == "target":
        return None                              # 「「X」那篇…「Y」」: X is a record, not a field
    before = body[:content.start()]
    if len(phs) >= 2:
        fq = phs[-2]
        field = _q(fq.group(1), quotes)
        verb = _FIELD_TAIL_RE.sub("", before[fq.end():].strip())
        lead = before[:fq.start()]
        if _PRESS_VERB_RE.search(lead.strip()[-3:] if lead.strip() else ""):
            return None
    else:
        place = _PLACE_LEAD_RE.sub("", before.strip())
        pos = _POSITION_RE.search(place)
        fw = _FIELD_WORD_RE.match(place)
        if pos and pos.start() <= 4:
            field, verb = "", place[pos.end():]
        elif fw:
            field, verb = fw.group("f").strip(), place[fw.end():]
        else:
            m = _TYPE_VERB_RE.search(place)
            if not m or m.start() == 0:
                return None                      # 「輸入「…」」 with no place: not known where
            field, verb = place[:m.start()].strip(), place[m.start():]
    verb = verb.strip()
    if not verb or len(verb) > 8 or _PRESS_VERB_RE.match(verb) or _OPEN_VERB_RE.match(verb) \
            or _CHECK_VERB_RE.search(verb) or _NOT_TYPING_RE.search(verb):
        return None
    field = re.sub(r"^(?:把|將|在)", "", field).strip()
    if _APPEND_FIELD_RE.match(field):
        field = ""
    return Step("type", full, field=field, text=_q(content.group(1), quotes), needs=set())


# M10-E: everyday sentences without quotation marks, read by their STRUCTURE - where the
# object stands, the verb, and what follows it - not by phrases of particular tasks:
#   object first      「客戶來電紀錄幫我打開」「把王小明的三月份報價單打開」
#   text after a verb 「最下面補一行 12/01 張太太 詢問退貨」「備註欄加上已確認」
#   a field of a record  「在王先生三月份報價單的備註欄加上已確認」 (record phrase + 的 + field)
#   an unquoted button 「按簽收」「然後按結案」
#   a verb at the end  「十月份會議紀錄幫我封存」「訂單編號 5521 那筆幫我標記已出貨」
# What is not read this way is left to the rest of the grammar (and stops there, as before).
_INSERT_VERB_RE = re.compile(r"(?:(?:寫|填|改|設|打|輸入)(?:成|為)|填入|填上|填寫|輸入|寫上|寫入|寫進|打上|加上|補上|新增|添加|記上|"
                             r"(?:補|加|寫|記|添|填)(?:一行|一筆|一句|一段|一條|一則)?)")
_TAIL_PARTICLE_RE = re.compile(r"(?:就好了?|就可以了?|即可|一下|吧|喔|哦|啦|了)+$")
# A request marker stands between the record and what is done to it (「…幫我封存」). A bare
# 「那批貨」 or 「那張工單」 names the record and does nothing - it is context.
_REQUEST_MARK_RE = re.compile(r"幫我|幫忙|麻煩你?")
_OPEN_LAST_RE = re.compile(r"^(?:把|將)?\s*(?P<obj>.+?)\s*(?:(?:那|這)\s*(?:一)?\s*(?:份|個|筆|篇|張|檔|封))?\s*"
                           r"(?:幫我|請|麻煩你?)?\s*(?:打開|開啟)\s*(?:來|一下)?$")
_FIELD_END_RE = re.compile(r"^(?P<place>.*?)(?:欄位|欄|輸入框|框|格)\s*$")


# Result complements of a one-character verb (寫完, 記得, 加好, 填錯): the grammar of Chinese
# verbs, not words of tasks - never the start of words to type.
_COMPLEMENTS = "得完好成錯掉過滿妥齊"
_OTHER_OPERATION_RE = re.compile(r"存檔|儲存|存起來|保存|打開|開啟|按下?|點擊|點選|刪除|刪掉|寄出|傳送|發佈|發布|"
                                  r"\b(?:save|open|click|press|send|publish|delete)\b", re.I)


def _tidy(t: str) -> str:
    return _TAIL_PARTICLE_RE.sub("", t.strip(" ：:，,。")).strip()




# M10-F: the words of a record reference (那筆 / 這張 / 那一列 ...) - a pointer to a record the
# sentence already named, never part of its name.
_MEASURE = r"(?:筆|篇|封|份|張|則|個|項|列|件|批|支|行|位|條|首|頁|檔|台|場|段|單|間)"
_DEICTIC_RE = re.compile(r"(?:那|這|該)\s*(?:一)?\s*" + _MEASURE)
_DEICTIC_TAIL_RE = re.compile(r"\s*(?:的)?\s*(?:那|這|該)\s*(?:一)?\s*" + _MEASURE + r"\s*$")
_DEICTIC_ONLY_RE = re.compile(r"^\s*(?:那|這|該|它|他|她)\s*(?:一)?\s*" + _MEASURE + r"?\s*$")
# 「下次開會 12/02 下午兩點 這行」: what is typed is the line; 「這行」 points at it.
_TEXT_POINTER_RE = re.compile(r"\s*(?:這|那)\s*(?:一)?\s*(?:行|句|段|條|則)(?:字|話|文字)?\s*$")
# Complements after a verb: 封存起來 / 封存掉 / 發出去 / 弄好 - the verb is what stands before.
_COMPLEMENT_TAIL_RE = re.compile(r"(?:起來|掉|出去|出來|好|完|一下|吧|喔|哦|啦|了)+$")
# Words that start a clause and only order it.
_SEQUENCE_LEAD_RE = re.compile(r"^(?:然後再|然後|接著|之後|再來|最後再|最後(?![面一頁])|接下來|並且|並|再|先|順便|記得|也|就|另外)+")
# Before a typing verb 最後 is a place (the end of the document), not an order word.
_ORDER_LEAD_RE = re.compile(r"^(?:然後再|然後|接著|之後|再來|接下來|並且|並|再|先|順便|記得|也|就|另外)+")
_SEQUENCE_SEP_RE = re.compile(r"然後|接著|之後|再來|並且|並|再")
_COURTESY_RE = re.compile(r"^(?:好的?|好嗎|好不好|ok|OK|謝謝(?:你|妳)?(?:囉|喔|啦)?|謝啦|感謝|麻煩(?:你|妳)?了|"
                          r"辛苦(?:你|妳)?了|拜託(?:你|妳)?了?|就這樣|這樣就好|就好|可以嗎|行嗎|感恩)\s*[!！。.~～]*$", re.I)
# A statement of how things already are (「報名表都填好了」「那筆客訴處理好了」) - perfective 了
# at its end - is not something to do.
_STATEMENT_RE = re.compile(r"了\s*(?:喔|啦|耶|唷|呀|啊)?\s*$")
# M10-G: verbs that say SOMETHING is to be done without saying what (「那個也一起處理一下」
# 「順便弄好」「看著辦」). What they ask for is never guessed: a clause the plan does not cover
# that holds one is unresolved - never a topic, never a statement of how things are, never a
# press of a control named by the vague verb.
_VAGUE_RE = re.compile(r"處理|弄|搞|辦|整理|解決|安排|處置|打理|善後|搞定|一併|做(?!成|為)")
# Adverbs that add a further action to the sentence (「那個也…」「一起…」): what follows a
# pointer with one of these is an action on it, not the record's noun.
_ADDS_AN_ACTION_RE = re.compile(r"也|一起|一併|順便|順手|都|還|再")


# An operation said inside what would be a record's words: a press (「按「編輯」」), an open, a
# save, typing, or a vague action - none of these is part of a record's name (M10-G).
_ACTION_IN_WORDS_RE = re.compile(r"(?:按下|按一下|按|點擊|點選|點一下)\s*(?:§\d+§|[^\s，,]{1,8})|打開|開啟|存檔|儲存|保存|"
                                 r"填入|填上|填寫|填成|輸入|寫上|寫入|寫成|加上|補上|改成|改為")


def acts_in(text: str) -> bool:
    """Does `text` (a skeleton or plain words) say an operation that is not a description
    before 的 (「寄給鄭宇翔的提案」 describes)? Used to refuse a record phrase that holds one."""
    t = str(text or "")
    if _vague_action(t):
        return True
    for m in _ACTION_IN_WORDS_RE.finditer(t):
        if "的" in t[m.end():]:
            continue
        g = m.group(0)
        if g[:1] in "按點" and re.match(r"^點(?:\s|$)", g):
            continue
        if re.search(r"[0-9０-９一二兩三四五六七八九十]\s*$", t[:m.start()]) and g.startswith("點"):
            continue                                   # 「下午兩點」 is a clock
        return True
    return False


def names_nothing(text: str) -> bool:
    """「那個也一起」: once the pointers, adverbs and particles are taken off, nothing is named."""
    t = _DEICTIC_RE.sub("", _PH_RE.sub("x", str(text or "")))
    t = re.sub(r"(?:那|這|該|它|他|她)(?:個|些)?|也|一起|一併|順便|順手|都|還|再|的|了|吧|喔|啦|\s|[，,。]", "", t)
    return not t


def _vague_action(text: str) -> bool:
    """A vague verb that is the clause's action - not one inside a description before 的
    (「我昨天整理的名單」 names a record)."""
    t = _PH_RE.sub("", str(text or ""))
    for m in _VAGUE_RE.finditer(t):
        # 「我昨天整理的名單」: the verb right before 的 (V的, V過的, V好的) describes the noun; a verb
        # with its object after it (「整理王先生的報價單」) is the clause's action (M10-H).
        if re.match(r"^(?:過|好|完|了)?的", t[m.end():]):
            continue
        # 「弄好記得存起來」「弄完存起來」: V好 / V完 followed by another operation is 「once that is
        # done」 - the time of the operation after it, not an action of its own.
        rest = t[m.end():]
        done = re.match(r"(?:好|完)(?:了|後|之後|以後)?", rest)
        added = _ADDS_AN_ACTION_RE.search(t[max(0, m.start() - 3):m.start()])   # 「順便弄好」 adds one
        if done and not added and (_SAVE_RE.search(rest[done.end():]) or _PRESS_RE.search(rest[done.end():])
                     or _OPEN_VERB_RE.search(rest[done.end():].strip()) or _INSERT_VERB_RE.search(rest[done.end():])
                     or _ACTION_IN_WORDS_RE.search(rest[done.end():])):
            continue
        return True
    return False


def _strip_pointer(scope: str) -> str:
    """「鮮奶茶粉那一列」 -> 「鮮奶茶粉」; a bare pointer -> ''."""
    s = str(scope or "").strip()
    if _DEICTIC_ONLY_RE.match(s):
        return ""
    return _DEICTIC_TAIL_RE.sub("", s).strip().rstrip("的").strip()


def _verb_phrase(body: str) -> str:
    """The clause as a bare verb phrase: ordering words in front and complements behind taken
    off (「然後結案」 -> 結案, 「封存起來」 -> 封存)."""
    v = _SEQUENCE_LEAD_RE.sub("", _POLITE_RE.sub("", body.strip(), count=1).strip()).strip()
    v = _POLITE_RE.sub("", v, count=1).strip()
    return _COMPLEMENT_TAIL_RE.sub("", v.strip(" ：:，,。")).strip()


def _typing_unquoted(body: str, full: str) -> Optional[Step]:
    """Typing whose words are not quoted: <place> <insert verb> <text>. The place is a
    position in a document, a field (「…備註欄」, or a short field name), optionally with the
    record it belongs to before a 的."""
    if _PH_RE.search(body):
        return None
    for m in _INSERT_VERB_RE.finditer(body):
        place = _PLACE_LEAD_RE.sub("", _ORDER_LEAD_RE.sub("", body[:m.start()].strip()).strip())
        text = _TEXT_POINTER_RE.sub("", _tidy(body[m.end():])).strip()
        if not text or len(text) > 80 or not place:
            continue
        # A verb followed by 得 is a complement (「記得存檔」 is 「remember to save」), never an
        # insertion; and words that name another operation are not words to type.
        if (len(m.group(0)) == 1 and body[m.end():m.end() + 1] in _COMPLEMENTS) or _OTHER_OPERATION_RE.search(text):
            continue
        if _NOT_TYPING_RE.search(place) or _PRESS_VERB_RE.search(place) or _OPEN_VERB_RE.search(place):
            return None
        pos = _POSITION_RE.search(place)
        if pos and pos.end() >= len(place) - 1:
            if len(text) < 2:
                continue
            scope = _strip_pointer(place[:pos.start()].rstrip("的"))
            return Step("type", full, text=text, needs=set(), scope=scope)
        fe = _FIELD_END_RE.match(place)
        name = fe.group("place") if fe else place
        scope = ""
        if "的" in name:
            scope, name = name.rsplit("的", 1)
        name = name.strip()
        if not name or len(name) > 10 or (not fe and len(name) > 6) or (len(m.group(0)) == 1 and len(name) < 2):
            continue
        # One character is a value when a field is named (「數量填3」) - never a document line.
        return Step("type", full, field=name, text=text, needs=set(), scope=_strip_pointer(scope))
    return None


def _act_at_the_end(body: str, full: str) -> Optional[Step]:
    """<the record> (那筆 / 幫我 ...) <verb phrase>: the verb phrase is what is done to the record
    - pressed as the record's own control of that name, or (a known outward operation) its own
    control of that kind. Nothing quoted, nothing typed."""
    if _PH_RE.search(body) or _vague_action(body):
        return None
    seps = list(_REQUEST_MARK_RE.finditer(body))
    if not seps:
        # 「把十月份會議紀錄封存」「洪書豪那張會員卡資料封存掉」: the record first and the act last,
        # where one ends and the other begins is read on the screen (the record's own control
        # whose label ends the sentence) - never guessed here.
        m = re.match(r"^(?:把|將)\s*(?P<rest>.{2,})$", body)
        if m and not _CHECK_VERB_RE.search(body):
            return Step("act", full, needs=status.needed_for(full), scope=_COMPLEMENT_TAIL_RE.sub("", _tidy(m.group("rest"))))
        d = _DEICTIC_RE.search(body)
        if d and (names_nothing(body[:d.start()]) or names_nothing(body[d.end():])):
            return None                                 # no record named, or no act said (M10-G)
        if d and len(_verb_phrase(body[d.end():])) >= 2 and not _CHECK_VERB_RE.search(body) \
                and not _QUESTION_RE.search(body) and not _STATEMENT_RE.search(body):
            return Step("act", full, needs=status.needed_for(full), scope=_COMPLEMENT_TAIL_RE.sub("", _tidy(body)))
        return None
    last = seps[-1]
    verb = _tidy(body[last.end():])
    bare = _COMPLEMENT_TAIL_RE.sub("", verb).strip()
    verb = bare if len(bare) >= 2 else verb             # 「發出去」 keeps its direction; 「封存掉」 -> 封存
    scope = _strip_pointer(body[:seps[0].start()].strip())
    if not verb or len(verb) > 8 or not scope or re.search(r"[0-9０-９]", verb) or _CHECK_VERB_RE.search(verb):
        return None
    return Step("act", full, control=verb, needs=status.needed_for(full), scope=scope)


def _clause_step(sk: str, quotes: list[str]) -> Optional[Step]:
    from app.safety import consequence_gate

    body = _POLITE_RE.sub("", sk.strip(), count=1).strip()
    if not body:
        return None
    full = _put_back(sk.strip(), quotes)
    lead_free = _SEQUENCE_LEAD_RE.sub("", body).strip()
    body = lead_free or body
    m = _OPEN_FILE_RE.match(_POLITE_RE.sub("", lead_free, count=1).strip())
    if m and not consequence_gate.request_kind(full):
        return Step("open", full, target=_q(m.group(1), quotes) or m.group("f"))
    st = _typing(body, quotes, full) or _typing_unquoted(body, full)
    if st:
        return st
    m = _OPEN_RE.search(body)
    if m and not consequence_gate.request_kind(full):
        return Step("open", full, target=_q(m.group(1), quotes) or _tidy(m.group(2) or ""))
    m = _OPEN_LAST_RE.match(body)
    if m and not consequence_gate.request_kind(full):
        obj = m.group("obj").strip()
        tgt = _q(_PH_RE.fullmatch(obj).group(1), quotes) if _PH_RE.fullmatch(obj) else _put_back(obj, quotes)
        return Step("open", full, target=tgt)
    m = _PRESS_ON_PH_RE.search(body) or _PRESS_RE.search(body)
    if m:
        scope = ""
        if m.group(1) is not None:
            ctl = _q(m.group(1), quotes)
        else:
            ctl = _tidy(_PH_RE.sub("", m.group(2) or ""))
            # 「按那一列的儲存」「按王先生那筆的核准」: 的 joins the record to its control.
            if "的" in ctl:
                owner_, own_ctl = ctl.rsplit("的", 1)
                if own_ctl.strip():
                    scope, ctl = _strip_pointer(owner_), own_ctl.strip()
        r = roles(body, quotes)
        # The thing pressed ON: a quote marked as a record, else any other quote of the clause
        # that is not the control (a press clause types nothing - _typing came first).
        tgt = next((quotes[n] for n, role in r.items() if role == "target" and quotes[n] != ctl), "") or \
            next((quotes[n] for n, role in r.items() if role == "" and quotes[n] != ctl), "")
        if not scope:
            scope = _record_words_before(body[:m.start()], quotes)
        return Step("press", full, control=ctl, target=tgt, needs=status.needed_for(ctl or full), scope=scope)
    kind = consequence_gate.request_kind(full)
    if kind:
        targets = [quotes[int(n)] for n in _PH_RE.findall(body)]
        at_end = _act_at_the_end(body, full) if not targets else None
        return Step("act", full, target=targets[0] if targets else "", needs=status.needed_for(full),
                    control=at_end.control if at_end else "",
                    scope=at_end.scope if at_end and at_end.control else _record_words_of_act(body, kind, quotes))
    if _SAVE_RE.search(body):
        return Step("save", full, needs={status.SAVED})
    return _act_at_the_end(body, full)


def _record_words_before(before: str, quotes: list[str]) -> str:
    """「把「三月對帳單」那封信」 before a press: the record the press is on (request words,
    把 / 將 / 在 and a trailing pointer taken off)."""
    t = _SEQUENCE_LEAD_RE.sub("", _POLITE_RE.sub("", before.strip(), count=1)).strip()
    t = _REQUEST_MARK_RE.sub("", t).strip()
    t = re.sub(r"^(?:把|將|在|於|到)\s*", "", t).strip()
    t = re.sub(r"(?:幫我|請|麻煩你?)$", "", t).strip()
    t = re.sub(r"^(?:弄|做|寫|填|改|處理)(?:好|完)(?:了|後|之後)?", "", t).strip()
    t = _strip_pointer(t) if _DEICTIC_ONLY_RE.match(t) else t
    return _put_back(t, quotes) if t and _PH_RE.sub("", t).strip() else ""


def _record_words_of_act(body: str, kind: str, quotes: list[str]) -> str:
    """The words of a consequential request other than its operation (「核准一下蔡宛臻申請的
    特休」 -> 蔡宛臻申請的特休): they describe the record."""
    from app.safety import consequence_gate

    words = list(consequence_gate._kinds().get(kind, ()))
    ops = {"publish": ("publish", "submit"), "send": ("send",), "destructive": ("delete",), "approve": ("approve",),
           "upload": ("upload",), "book": ("book",), "pay": ("pay",)}.get(kind, ())
    t = _REQUEST_MARK_RE.sub(" ", _POLITE_RE.sub("", body.strip(), count=1))
    for n, rx, _ in status._OPERATIONS_RE:
        if n in ops:
            t = rx.sub(" ", t)
    for w in words:
        t = t.replace(w, " ")
    t = re.sub(r"^(?:把|將)\s*", "", t.strip())
    t = re.sub(r"\s+", "", re.sub(r"^\s*(?:一下|起來|出去|掉)\s*", "", t))
    t = _COMPLEMENT_TAIL_RE.sub("", t.strip())
    t = re.sub(r"直接|馬上|立刻|立即|趕快", "", t)
    t = _strip_pointer(t)
    # 「然後寄出」 without 寄: 出 is the verb's direction, not a record (M10-G) - the record is
    # the one already named.
    if re.fullmatch(r"[出去來掉好完起過上下回給了吧喔]+", _PH_RE.sub("", t) or "x"):
        return ""
    return _put_back(t, quotes) if t and _PH_RE.sub("", t).strip() else ""


def _clauses(whole: str) -> list[tuple[str, str]]:
    """[(what separated it from the clause before, the clause)]."""
    out, last, sep = [], 0, ""
    for m in _SPLIT_RE.finditer(whole):
        piece = whole[last:m.start()]
        if piece.strip():
            out.append((sep, piece))
            sep = ""
        sep += m.group(0)
        last = m.end()
    if whole[last:].strip():
        out.append((sep, whole[last:]))
    return out


def _names_an_operation(body: str, full: str) -> bool:
    from app.safety import consequence_gate

    plain = _PH_RE.sub("", body)
    return bool(_REQUEST_MARK_RE.search(body) or re.match(r"^(?:把|將)", body) or _PRESS_RE.search(plain)
                or _OPEN_VERB_RE.search(plain) or _SAVE_RE.search(plain) or _INSERT_VERB_RE.search(plain)
                or _CHECK_VERB_RE.search(plain) or consequence_gate.request_kind(full))


def _topic(sep: str, c: str, quotes: list[str]) -> str:
    """The record phrase when the clause only names a record and does nothing to it - called
    only when something follows that acts on it:
      a pointer and a short noun after it      「黃小姐退貨那張客服單」「林國棟那件飛鴿快遞的包裹」
      a noun phrase whose head follows a 的    「寄給鄭宇翔的第四季合作提案」 (what stands before the
                                              的 describes the record, a verb there included)"""
    body = _POLITE_RE.sub("", c.strip(), count=1).strip()
    full = _put_back(c.strip(), quotes)
    if _STATEMENT_RE.search(body) or _QUESTION_RE.search(body) or _SEQUENCE_SEP_RE.search(sep) \
            or _SEQUENCE_LEAD_RE.match(body) or _REQUEST_MARK_RE.search(body) or _FORBID_RE.match(body):
        return ""
    if acts_in(body):
        return ""                                       # an action is never a record's name (M10-G)
    d = _DEICTIC_RE.search(body)
    if d and not _names_an_operation(body, full) and len(body) - d.end() <= 10:
        before, after = body[:d.start()].strip(), body[d.end():].strip()
        # 「那個也一起…」: a pointer with nothing named before it and an action after it names
        # no record; a pointer alone names none either.
        if _ADDS_AN_ACTION_RE.search(_PH_RE.sub("", after)) or not (before or after):
            return ""
        return _put_back(_strip_pointer(_tidy(body)) or _tidy(body), quotes)
    m = re.search(r"的(?P<head>[^的，,]{1,8})$", body)
    if m and not re.match(r"^(?:把|將|在|按|點|打開|開啟|請)", body):
        head = m.group("head")
        plain = _PH_RE.sub("", head)
        if not (_PRESS_RE.search(plain) or _OPEN_VERB_RE.search(plain) or _SAVE_RE.search(plain)
                or _INSERT_VERB_RE.search(plain) or _CHECK_VERB_RE.search(plain) or status.operation_of(plain)):
            return _put_back(_tidy(body), quotes)
    return ""


def _other_clause(sep: str, c: str, quotes: list[str], antecedent: bool) -> dict:
    """A clause the grammar read no operation in: what it is, said as a role - never dropped.

      courtesy    「謝謝」「麻煩了」
      topic       a record named and pointed at, nothing done to it (「黃小姐退貨那張客服單」)
      context     how things already are (「報名表都填好了」), not introduced as a next step
      step        a bare verb phrase in a sequence (「然後結案」「封存起來」): the object is left out
                  because it is the record already named - the same record's own control of
                  that name (bound and checked on the screen like any other)
      unresolved  anything else: it may be something the owner asked for that is not
                  understood - the task stops and asks (never executes only what was read)
      constraint  「其他的都留著」: the other records stay as they are"""
    body = _POLITE_RE.sub("", c.strip(), count=1).strip()
    full = _put_back(c.strip(), quotes)
    plain = _PH_RE.sub("", body)
    if _COURTESY_RE.match(_SEQUENCE_LEAD_RE.sub("", body).strip()):
        return {"role": "courtesy"}
    if _KEEP_OTHERS_RE.match(body):
        return {"role": "constraint"}
    if _vague_action(plain):
        return {"role": "unresolved"}
    sequenced = bool(_SEQUENCE_SEP_RE.search(sep)) or bool(_SEQUENCE_LEAD_RE.match(body))
    d = _DEICTIC_RE.search(body)
    t = _topic(sep, c, quotes)
    if t:
        return {"role": "topic", "scope": t}
    if _STATEMENT_RE.search(body) and not sequenced and not _REQUEST_MARK_RE.search(body) \
            and not re.match(r"^(?:把|將|請)", body):
        return {"role": "context", "scope": _put_back(_tidy(body), quotes) if d else ""}
    v = _verb_phrase(plain)
    if antecedent and 2 <= len(v) <= 8 and not _PH_RE.search(body) and not re.search(r"[0-9０-９]", v) \
            and not _DEICTIC_RE.search(v) and not _QUESTION_RE.search(body) and not _CHECK_VERB_RE.search(v) \
            and not re.search(r"[，,的把將給跟對向我你妳您]", v):
        return {"role": "step", "step": Step("act", full, control=v, needs=status.needed_for(v))}
    return {"role": "unresolved"}


def parse(task: str) -> Intent:
    from app.safety import consequence_gate

    sk, quotes = _skeleton(task)
    whole = sk.strip()
    # Questions and checks are about the whole sentence's form, read on the skeleton.
    asks = bool(_QUESTION_RE.search(whole)) and not _PRESS_RE.search(_POLITE_RE.sub("", whole))
    parts = _clauses(whole)
    clauses = [c for _, c in parts]
    lead = _POLITE_RE.sub("", (clauses[-1] if clauses else whole).strip(), count=1)
    if asks and _CHECK_VERB_RE.match(lead):
        # 「確認一下預約有沒有成功」: a check of an existing result (answered from the screen).
        return Intent(VERIFY, [Step("verify", task, needs=status.needed_for(_put_back(whole, quotes)))], [], set(),
                      quotes, units=[{"clause": task, "role": "step", "step": 0}])
    if asks:
        return Intent(ASK, [Step("ask", task, needs=status.needed_for(_put_back(whole, quotes)))], [], set(), quotes,
                      units=[{"clause": task, "role": "step", "step": 0}])
    steps, forbidden, forbid_kinds, units = [], [], set(), []

    def add(st: Step, full: str) -> None:
        steps.append(st)
        units.append({"clause": full, "role": "step", "step": len(steps) - 1})
    for sep, c in parts:
        body = _POLITE_RE.sub("", c.strip(), count=1)
        full = _put_back(c.strip(), quotes)
        if _FORBID_RE.match(body) or _FORBID_TAIL_RE.search(body):
            forbidden.append(full)
            units.append({"clause": full, "role": "prohibition"})
            k = consequence_gate.request_kind(full)
            for kind in ([k] if k else []) + [n for n in status.needed_for(full)]:
                forbid_kinds.add(kind)
            continue
        typed = _typing(body, quotes, full) or _typing_unquoted(body, full)
        if typed and typed.text and _CHECK_VERB_RE.search(body) and not _CHECK_VERB_RE.search(
                body.replace(typed.text, " ")):
            add(typed, full)
            continue
        if _CHECK_VERB_RE.search(body) and not _PRESS_RE.search(body) and not _TYPE_RE.search(body):
            if _RESULT_WORDS_RE.search(body):
                add(Step("verify", full, needs=status.needed_for(_put_back(body, quotes))), full)
            else:
                return Intent(UNCLEAR, [], forbidden, forbid_kinds, quotes,
                              reason=f"check_or_do:{full[:30]}", units=units + [{"clause": full, "role": "unresolved"}])
            continue
        later = [x for _, x in parts[parts.index((sep, c)) + 1:]
                 if not _COURTESY_RE.match(_SEQUENCE_LEAD_RE.sub("", _POLITE_RE.sub("", x.strip(), count=1)).strip())]
        t = _topic(sep, c, quotes) if later else ""
        if t:
            units.append({"clause": full, "role": "topic", "scope": t})
            continue
        st = _clause_step(c, quotes)
        if st:
            add(st, full)
            continue
        antecedent = any(u.get("scope") for u in units) or any(steps[u["step"]].scope or steps[u["step"]].target
                                                               for u in units if u["role"] == "step")
        o = _other_clause(sep, c, quotes, antecedent)
        if o["role"] == "step":
            add(o["step"], full)
        else:
            units.append({"clause": full, "role": o["role"], **({"scope": o["scope"]} if o.get("scope") else {})})
    # A record named once stands for the steps after it that name none (「黃小姐退貨那張客服單，
    # 處理結果填已退款完成，然後結案」) - until something is opened (another screen).
    cur = ""
    for u in units:
        if u["role"] in ("topic", "context") and u.get("scope"):
            cur = u["scope"]
        elif u["role"] == "step":
            st = steps[u["step"]]
            if st.op == "open":
                cur = ""
            elif st.scope:
                cur = st.scope
            elif not st.target and (st.op in ("act", "press") or (st.op == "type" and st.field)):
                st.scope = cur
    unresolved = [u["clause"] for u in units if u["role"] == "unresolved"]
    if not steps and len([u for u in units if u["role"] != "courtesy"]) == 1 and unresolved:
        # One clause and nothing read in it: the whole sentence is one step on the general
        # single-step path (the control named by the whole request), as before - not a part
        # of a longer request left behind.
        for u in units:
            if u["role"] == "unresolved":
                u["role"] = "whole"
        unresolved = []
    if not steps:
        return Intent(NONE, [], forbidden, forbid_kinds, quotes,
                      reason="unresolved_instruction" if unresolved else "no_operation_named", units=units)
    for sep, c in parts:
        body = _POLITE_RE.sub("", c.strip(), count=1)
        if _FORBID_RE.match(body) or _FORBID_TAIL_RE.search(body):
            continue
        full = _put_back(c.strip(), quotes)
        mine = [st for st in steps if st.clause == full]
        if _SAVE_RE.search(_PH_RE.sub("", body)) and not any(
                st.op == "save" or (st.op in ("press", "act") and _SAVE_RE.search(st.control or "")) for st in mine):
            return Intent(UNCLEAR, steps, forbidden, forbid_kinds, quotes, reason=f"operation_not_planned:{full[:30]}",
                          units=units)
        if _OPEN_VERB_RE.search(_POLITE_RE.sub("", _PH_RE.sub("", body)).strip()) and not any(st.op == "open" for st in mine):
            return Intent(UNCLEAR, steps, forbidden, forbid_kinds, quotes, reason=f"operation_not_planned:{full[:30]}",
                          units=units)
    if all(s.op == "verify" for s in steps):
        return Intent(VERIFY, steps, forbidden, forbid_kinds, quotes, units=units)
    if any(s.op == "verify" for s in steps):
        return Intent(UNCLEAR, steps, forbidden, forbid_kinds, quotes, reason="checks_and_actions_mixed", units=units)
    if len(steps) > MAX_PLANNED_STEPS:
        return Intent(PERFORM, steps, forbidden, forbid_kinds, quotes, reason="too_many_steps", units=units)
    return Intent(PERFORM, steps, forbidden, forbid_kinds, quotes,
                  reason=("unresolved:" + "|".join(x[:30] for x in unresolved)) if unresolved else "", units=units)
