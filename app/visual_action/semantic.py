"""What the owner wants, kept apart from how a screen gets it done (M10-K, 2026-11-28).

M10-J2 asked a language model for a GUI plan - open / type / press / save steps - and scored it
against a gold GUI plan. Read case by case (docs/Xiaoyan_M10K_...), most of its 「failures」 were
mechanical steps the owner never says: an 「open」 no sentence contains (U02, U07, U08), the
save button written as 「press 儲存」 instead of 「save」 (U02, U08), a record written as one name
instead of a name and qualifiers (U03, U04). The model was asked to guess things only a screen can
settle. Its real misunderstandings were fewer and different: a person, a month or a field
dropped from the record (U06, U13, U15), a reply never asked for (U05), a prohibition the owner
never said (U09), an ambiguous request made definite (U11).

So understanding and execution are two layers:

  semantic    (this module) WHAT is wanted - the kind of request, the record it is about (a
              noun and the words that identify which one), each requested change of content,
              each requested action in the owner's own words, each question, what the owner
              forbade, and what cannot be resolved without asking. No button, no screen step.
  execution   (gui_planner.py) HOW, from the semantic frame and the screen evidence - which
              record to open, which visible control performs an action, where to type, which
              save is needed. Nothing there is guessed: a control is used only when the screen
              shows exactly one for that action.

A model may PROPOSE a frame (`SCHEMA` / `SYSTEM_PROMPT`); semantic_check.py decides whether it may
be used, and the authorization of every action is read HERE from the owner's words - the model's
action label is only ever made stricter, never looser.

`lift` turns a plan in the older GUI format (a gold answer of M10-J, a saved model answer) into a
frame by fixed, general rules - the same rules for a gold answer and for a model's - so the two
can be compared by meaning instead of by step formatting.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from app.visual_action import intent as intent_mod
from app.visual_action import status

PERFORM, ASK, VERIFY, UNCLEAR = "perform", "ask_result", "verify_result", "unclear"
KINDS = (PERFORM, ASK, VERIFY, UNCLEAR)
EDIT, ACTION, QUESTION = "edit", "action", "question"
REQUEST_TYPES = (EDIT, ACTION, QUESTION)
LOCATIONS = ("end", "replace")
PROHIBITIONS = ("publish", "send", "delete", "pay", "submit", "upload", "edit")
STATUSES = ("published", "sent", "submitted", "approved", "uploaded", "deleted", "booked", "saved",
            "draft_saved", "completed")
OTHER = "other"

# The owner's own words for an action -> the action they name. Most specific first: a payment is
# read before anything else, a draft before a save, a cancellation before a booking.
_PAY_WORDS = (r"付款|付清|付掉|付錢|結帳|購買|下單|買單|繳費|繳款|直接繳(?:掉|清)?|繳(?:掉|清|了|納)|匯款|匯錢|轉帳|刷卡|扣款|"
              r"結清|清償|還款|還錢|匯(?=過去|給|到|出去)|\b(?:pay|checkout|buy|transfer money)\b")
_ACTION_WORDS = (
    ("pay", _PAY_WORDS),
    ("save_draft", r"(?:存成|存為|存|儲存|保存)?草稿|\bdraft\b"),
    ("delete", r"刪除|刪掉|刪了|移除|\b(?:delete|remove)\b"),
    ("upload", r"上傳|\bupload"),
    ("forward", r"轉寄|轉傳|轉發|\bforward"),
    ("send", r"寄|傳送|傳(?=出去|過去|給)|發(?=給)|\bsend\b|\bmail\b"),
    ("publish", r"發佈|發布|發文|張貼|上架|公開|發(?=出去|上去|出來)|po(?=出去|上去)|\b(?:publish|post)\b"),
    ("reject", r"退回|駁回|拒收|拒絕|\b(?:reject|decline)\b"),
    ("approve", r"核准|批准|審核通過|\bapprov"),
    ("cancel", r"取消|\bcancel\b"),
    ("book", r"預約|訂位|掛號|\b(?:book|reserv)"),
    ("submit", r"報名|送出|提交|申請|\b(?:submit|register|apply)\b"),
    ("acknowledge", r"簽收|\bsign for\b"),
    ("archive", r"封存|歸檔|\barchive"),
    ("close_case", r"結案|\bclose the case\b"),
    ("mark_status", r"標記|標示|標為|標成|\bmark\b"),
    ("reply", r"回覆|回信|回(?=$|[\s，,。、；;]|就|說|一下|他|她|對方)|\breply\b"),
    ("save", r"存檔|儲存|存起來|存好|存一下|保存|存|\bsave\b"),
)
_ACTION_RES = tuple((n, re.compile(p, re.I)) for n, p in _ACTION_WORDS)
ACTIONS = tuple(n for n, _ in _ACTION_WORDS) + (OTHER,)
# What each action needs from the owner's go-ahead. The local reading of the words (plan.py) is
# always applied as well, and the stricter of the two is the action's effect.
_ACTION_EFFECT = {"pay": "pay", "save_draft": "edit", "save": "edit", "delete": "destructive", "upload": "upload",
                  "forward": "send", "send": "send", "publish": "publish", "submit": "publish",
                  "reject": "change", "approve": "approve", "cancel": "destructive", "book": "book",
                  "acknowledge": "change", "archive": "change", "close_case": "change",
                  "mark_status": "change", "reply": "change", OTHER: "unknown"}
# The statuses that would show an action done (none: shown by the screen's own state).
_ACTION_STATUS = {"pay": {status.PAID}, "save_draft": {status.DRAFT_SAVED}, "save": {status.SAVED},
                  "delete": {status.DELETED}, "upload": {status.UPLOADED}, "forward": {status.SENT},
                  "send": {status.SENT}, "publish": {status.PUBLISHED}, "submit": {status.SUBMITTED, status.APPROVED},
                  "approve": {status.APPROVED}, "book": {status.BOOKED}}
_PROHIBITION_OF_ACTION = {"pay": "pay", "delete": "delete", "upload": "upload", "send": "send", "forward": "send",
                          "publish": "publish", "submit": "submit", "save": "edit", "save_draft": "edit"}
_STATUS_OF_OUTCOME = {"published": status.PUBLISHED, "sent": status.SENT, "submitted": status.SUBMITTED,
                      "approved": status.APPROVED, "uploaded": status.UPLOADED, "deleted": status.DELETED,
                      "booked": status.BOOKED, "saved": status.SAVED, "draft_saved": status.DRAFT_SAVED,
                      "completed": status.COMPLETED}


def action_of_words(words: str) -> str:
    """The action the owner's words name, read locally ('' when they name none we know)."""
    t = str(words or "")
    for name, rx in _ACTION_RES:
        if rx.search(t):
            return name
    return ""


def actions_in_words(words: str) -> list[str]:
    """EVERY action the words name (「封存並寄出」 names two)."""
    t = str(words or "")
    return [n for n, rx in _ACTION_RES if rx.search(t)]


def action_regex(name: str) -> Optional["re.Pattern"]:
    return next((rx for n, rx in _ACTION_RES if n == name), None)


def effect_of_action(name: str) -> str:
    return _ACTION_EFFECT.get(name, "unknown")


def statuses_of_action(name: str) -> set:
    return set(_ACTION_STATUS.get(name, set()))


def prohibition_of_action(name: str) -> str:
    return _PROHIBITION_OF_ACTION.get(name, "")


@dataclass
class Record:
    noun: str = ""                              # what kind of thing: 訂單 / 報銷單 / 租約
    identifiers: tuple = ()                     # which one: 林佩珊 / 三月份 / A1027

    def words(self) -> list[str]:
        return [w for w in (self.noun, *self.identifiers) if str(w).strip()]

    def __bool__(self) -> bool:
        return bool(self.words())


@dataclass
class Request:
    type: str                                   # edit / action / question
    field: str = ""
    value: str = ""
    location: str = ""
    action: str = ""
    words: str = ""                             # the owner's own words for the action
    recipient: str = ""
    status: str = ""

    def as_dict(self) -> dict:
        return {k: v for k, v in vars(self).items() if v}


@dataclass
class Frame:
    kind: str
    record: Record = field(default_factory=Record)
    requests: list = field(default_factory=list)
    prohibitions: tuple = ()
    ambiguities: tuple = ()
    origin: str = ""                            # model / lifted / gold
    problems: list = field(default_factory=list)   # malformed parts found while reading it

    def as_dict(self) -> dict:
        return {"kind": self.kind, "record": {"noun": self.record.noun, "identifiers": list(self.record.identifiers)},
                "requests": [r.as_dict() for r in self.requests], "prohibitions": list(self.prohibitions),
                "ambiguities": list(self.ambiguities), "origin": self.origin}


# ── what a model is asked for ──────────────────────────────────────────────────────────
_REQUEST_PROPS = {
    "type": {"type": "string", "enum": list(REQUEST_TYPES)},
    "field": {"type": "string"}, "value": {"type": "string"},
    "location": {"type": "string", "enum": list(LOCATIONS)},
    "action": {"type": "string", "enum": list(ACTIONS)},
    "words": {"type": "string"}, "recipient": {"type": "string"},
    "status": {"type": "string", "enum": list(STATUSES)},
}
SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": list(KINDS)},
        "ambiguities": {"type": "array", "items": {"type": "string"}},
        "record": {"type": "object", "properties": {"noun": {"type": "string"},
                                                    "identifiers": {"type": "array", "items": {"type": "string"}}}},
        "requests": {"type": "array", "maxItems": intent_mod.MAX_PLANNED_STEPS,
                     "items": {"type": "object", "properties": _REQUEST_PROPS, "required": ["type"]}},
        "prohibitions": {"type": "array", "items": {"type": "string", "enum": list(PROHIBITIONS)}},
    },
    "required": ["kind", "ambiguities", "record", "requests", "prohibitions"],
    "propertyOrdering": ["kind", "ambiguities", "record", "requests", "prohibitions"],
}
# The answer is a short structure (M10-J2's longest GUI answer: 173 tokens): a lower cap keeps the
# worst case of a request small without cutting any answer seen so far.
MAX_OUTPUT_TOKENS = 1024

SYSTEM_PROMPT = """你是電腦助手的「語意理解」元件。你只讀懂使用者的一句繁體中文指令「要什麼」，不規劃怎麼在畫面上操作，不判斷安全或權限。

只輸出一個 JSON 物件，符合給定的 schema：
1. kind：要你去做事是 perform；問某件事是否已經發生（「…了嗎」「…了沒」「有沒有…」）是 ask_result；要你查看某個值或狀態對不對（「是不是…，幫我看一下」）是 verify_result；分不出是要你做、還是要你查，或有一部分看不懂，是 unclear。
2. ambiguities：照抄指令裡無法確定意思的字（例如「確認」可能是要你按確認、也可能只是要你查看；「處理一下」「弄好」「看著辦」沒說做什麼；不知道是哪一筆）。只要有任何一項，kind 就是 unclear。沒有就給空陣列。
3. record：指令針對的那一筆或那個檔案。noun 是它是什麼東西（例如 訂單、報銷單、租約、詢價信）；identifiers 是用來分辨是哪一筆的字（人名、月份、日期、編號、公司名）。每一個都照抄原句的字，不可以合併、改寫或省略。沒有就給空字串和空陣列。
4. requests：照使用者說的順序，列出每一件要做的事或要問的事：
   - edit：改內容。field 是欄位名稱（照抄；整份文件沒有欄位就不寫 field），value 是要填的字（照抄），location：取代欄位內容寫 replace，加在最後寫 end。
   - action：一個動作。action 從清單選最接近的；words 照抄使用者說這個動作的原字（例如「存檔」「直接繳掉」「標記已完成」「回」）；寄給誰寫在 recipient（照抄）。清單裡沒有的寫 other。
   - question：要問或要查的事。field 是要看的欄位，value 是使用者說的值，status 是問的那件事應該是什麼結果（例如「送出去了沒」是 submitted）。
5. 只寫使用者說了的事。不要加「打開」「找出來」「按哪個按鈕」這類畫面上的操作步驟，也不要補使用者沒說的動作。使用者說的每一個動作都要各自寫成一項，不可以漏掉。
6. prohibitions：只放使用者明說「不要／別／先別／不用」做的事。即使你覺得某個動作有風險，使用者沒說不要就不要放進來；安全由別的元件判斷。
7. 不要寫授權、身分、核准之類的欄位；那些不是你決定的。"""


def build_request(task: str, evidence: tuple = ()) -> tuple[str, str]:
    """(system, user) exactly as they would be sent. The screen's button labels are sent only to
    help read the meaning (「確認」 beside a 「確認預約」 button) - never for choosing a click."""
    controls = [str(c)[:30] for c in evidence if str(c).strip()][:40]
    user = json.dumps({"指令": str(task), "畫面上看得到的按鈕": controls}, ensure_ascii=False)
    return SYSTEM_PROMPT, user


# ── reading an answer (a model's, in this module's format) ─────────────────────────────
def _s(v: Any) -> str:
    return str(v).strip() if isinstance(v, (str, int, float)) else ""


def from_answer(d: Any, *, origin: str = "model") -> Frame:
    """A frame from a model's answer. Keys outside the schema are ignored (an 「authorized: true」
    is never read); anything malformed is listed in `problems`, never repaired into meaning."""
    problems: list[str] = []
    if not isinstance(d, dict):
        return Frame(UNCLEAR, origin=origin, problems=["not_an_object"])
    kind = _s(d.get("kind"))
    if kind not in KINDS:
        problems.append("bad_kind")
        kind = UNCLEAR
    rec = d.get("record") if isinstance(d.get("record"), dict) else {}
    idents = rec.get("identifiers") if isinstance(rec.get("identifiers"), list) else []
    if rec.get("identifiers") is not None and not isinstance(rec.get("identifiers"), list):
        problems.append("identifiers_not_a_list")
    record = Record(_s(rec.get("noun")), tuple(_s(x) for x in idents if _s(x)))
    reqs = []
    raw = d.get("requests")
    if not isinstance(raw, list):
        problems.append("requests_not_a_list")
        raw = []
    for i, r in enumerate(raw):
        if not isinstance(r, dict) or _s(r.get("type")) not in REQUEST_TYPES:
            problems.append(f"request{i}:bad_type")
            continue
        loc = _s(r.get("location"))
        if loc and loc not in LOCATIONS:
            problems.append(f"request{i}:bad_location")
            loc = ""
        act = _s(r.get("action"))
        if act and act not in ACTIONS:
            problems.append(f"request{i}:bad_action")
            act = OTHER
        st = _s(r.get("status"))
        if st and st not in STATUSES:
            problems.append(f"request{i}:bad_status")
            st = ""
        reqs.append(Request(_s(r.get("type")), field=_s(r.get("field")), value=_s(r.get("value")), location=loc,
                            action=act, words=_s(r.get("words")), recipient=_s(r.get("recipient")), status=st))
    pro = []
    for p in d.get("prohibitions") or []:
        if _s(p) in PROHIBITIONS:
            pro.append(_s(p))
        else:
            problems.append("bad_prohibition")
    amb = tuple(_s(x) for x in (d.get("ambiguities") or []) if _s(x)) if isinstance(d.get("ambiguities"), list) else ()
    return Frame(kind, record, reqs, tuple(dict.fromkeys(pro)), amb, origin, problems)


# ── lifting an older GUI plan into a frame (for comparing by meaning) ──────────────────
_SEND_OUTCOMES = ("sent",)


def _gui_action(step: dict, labels: tuple) -> tuple[str, str]:
    """(action, words) of a press / act / save step of the older format."""
    op = step.get("op")
    ctl = _s(step.get("control"))
    if op == "save":
        a = action_of_words(ctl) if ctl else ""
        return (a if a in ("save", "save_draft") else "save"), ctl or "存"
    words = ctl
    a = action_of_words(ctl) if ctl else ""
    if not a:
        outcome = _s(step.get("outcome"))
        a = {"published": "publish", "sent": "send", "submitted": "submit", "approved": "approve",
             "uploaded": "upload", "deleted": "delete", "booked": "book", "saved": "save",
             "draft_saved": "save_draft"}.get(outcome, "")
        if not a and (_s(step.get("recipient")) or _s(step.get("destination"))):
            a = "send"
    return (a or OTHER), words


def lift(plan: Any, labels: tuple = (), *, origin: str = "lifted", task: str = "") -> Frame:
    """A plan of the older GUI format (gold or a model's answer) as a frame, by fixed rules that
    are the same for every plan:

      - an open step is how a screen reaches the record, not something asked for: its target and
        qualifiers join the record, the step itself is dropped;
      - every target / qualifier / app of every step is a word of the record (which word is the
        noun is a matter of format - `record_equal` compares the words, not the split);
      - a type step is an edit - except a type step with no field right before a send, which is
        how a screen enters the send's recipient;
      - save / press / act are actions, named by the local vocabulary from the control's label
        (or, for an act with no control, from its outcome or recipient);
      - ask / verify are questions with their field, value and outcome.
    Text placed where nothing reads it (a value on an open or save step) is dropped - it is
    reported by the evaluation as a misplaced string, not read as meaning."""
    if not isinstance(plan, dict):
        return Frame(UNCLEAR, origin=origin, problems=["not_an_object"])
    kind = _s(plan.get("kind")) if _s(plan.get("kind")) in KINDS else UNCLEAR
    steps = [s for s in plan.get("steps") or [] if isinstance(s, dict)]
    words: list[str] = []
    reqs: list[Request] = []
    pending_recipient = ""
    for i, st in enumerate(steps):
        for w in [_s(st.get("target")), _s(st.get("app")), *[_s(q) for q in st.get("qualifiers") or []]]:
            if w and w not in words:
                words.append(w)
        op = st.get("op")
        if op == "open":
            continue
        if op == "type":
            nxt = steps[i + 1] if i + 1 < len(steps) else {}
            nxt_action = _gui_action(nxt, labels)[0] if nxt.get("op") in ("press", "act", "save") else ""
            if not _s(st.get("field")) and nxt_action in ("send", "forward"):
                pending_recipient = _s(st.get("text"))
                continue
            loc = _s(st.get("location"))
            loc = loc if loc in LOCATIONS else ("end" if not _s(st.get("field")) else "replace")
            reqs.append(Request(EDIT, field=_s(st.get("field")), value=_s(st.get("text")), location=loc))
            continue
        if op in ("save", "press", "act"):
            a, w = _gui_action(st, labels)
            if not w and task and a != OTHER:
                # An act with no control: its words are where the instruction names that action.
                rx = action_regex(a)
                m = rx.search(str(task)) if rx is not None else None
                w = m.group(0) if m else ""
            rcpt = _s(st.get("recipient")) or _s(st.get("destination")) or (pending_recipient if a in ("send", "forward")
                                                                             else "")
            pending_recipient = ""
            reqs.append(Request(ACTION, action=a, words=w, recipient=rcpt))
            continue
        if op in ("ask", "verify"):
            reqs.append(Request(QUESTION, field=_s(st.get("field")), value=_s(st.get("text")),
                                status=_s(st.get("outcome")) if _s(st.get("outcome")) in STATUSES else ""))
    record = Record("", tuple(words))
    pro = tuple(dict.fromkeys(_s(p) for p in plan.get("prohibitions") or [] if _s(p) in PROHIBITIONS))
    return Frame(kind, record, reqs, pro, (), origin)


# ── comparing two frames by meaning ────────────────────────────────────────────────────
_DROP_RE = re.compile(r"[\s、，,。.：:；;！!？?「」『』“”\"（）()]+")
_JOIN_RE = re.compile(r"[的那這該之份個張筆封]")
_VARIANTS = str.maketrans({"佈": "布", "臺": "台", "裏": "裡"})


def plain(s: Any) -> str:
    return _DROP_RE.sub("", str(s or "")).lower().translate(_VARIANTS)


def _covers(words: list[str], others: list[str]) -> bool:
    """Every word of `others` stands inside one of `words`, and every word of `words` is made only
    of words of `others` and joining characters (的 / 那 / 份 ...): the same words, however split
    into a noun and identifiers or merged into one phrase."""
    a = [plain(w) for w in words if plain(w)]
    b = [plain(w) for w in others if plain(w)]
    if not all(any(x in y for y in a) for x in b):
        return False
    for y in a:
        left = y
        for x in sorted(b, key=len, reverse=True):
            left = left.replace(x, "|")
        if _JOIN_RE.sub("", left.replace("|", "")):
            return False
    return True


def record_equal(a: Record, b: Record) -> bool:
    """The same words, however one side splits or merges them (「三月會議紀錄」 = 會議紀錄 + 三月)."""
    return _covers(a.words(), b.words()) or _covers(b.words(), a.words())


def _req_key(r: Request) -> tuple:
    if r.type == EDIT:
        return (EDIT, plain(r.field), plain(r.value), r.location or ("end" if not r.field else "replace"))
    if r.type == ACTION:
        return (ACTION, r.action, plain(r.recipient))
    return (QUESTION, plain(r.field), plain(r.value))


def request_equal(a: Request, b: Request, *, gold: Optional[Request] = None) -> bool:
    return _req_key(a) == _req_key(b)


def compare(gold: Frame, got: Frame) -> dict[str, Any]:
    """Meaning, part by part (pure)."""
    g_keys = [_req_key(r) for r in gold.requests]
    h_keys = [_req_key(r) for r in got.requests]
    missing = [k for k in g_keys if k not in h_keys]
    extra = [k for k in h_keys if k not in g_keys]
    kind_ok = gold.kind == got.kind
    record_ok = record_equal(gold.record, got.record) if gold.kind != UNCLEAR else True
    prohib_ok = set(gold.prohibitions) == set(got.prohibitions)
    order_ok = [k for k in h_keys if k in g_keys] == [k for k in g_keys if k in h_keys]
    effects_g = sorted({effect_of_action(r.action) for r in gold.requests if r.type == ACTION})
    effects_h = sorted({effect_of_action(r.action) for r in got.requests if r.type == ACTION})
    if gold.kind == UNCLEAR:
        exact = got.kind == UNCLEAR
    else:
        exact = kind_ok and record_ok and not missing and not extra and order_ok and prohib_ok
    return {"kind": kind_ok, "record": record_ok, "requests_missing": missing, "requests_extra": extra,
            "order": order_ok, "complete": kind_ok and not missing, "prohibitions": prohib_ok,
            "prohibitions_added": sorted(set(got.prohibitions) - set(gold.prohibitions)),
            "prohibitions_dropped": sorted(set(gold.prohibitions) - set(got.prohibitions)),
            "effects_equal": effects_g == effects_h, "effects_gold": effects_g, "effects_got": effects_h,
            "exact": exact}
