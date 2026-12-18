"""Positive clause accounting: the instruction is checked against the plan, not by the plan (M10-I).

Up to M10-H the coverage check (coverage.py) asked the PARSER what a clause it could not read
was: a topic, a context, a statement. Whatever the parser called a record phrase was taken up
as the record's words, so a description the parser misread swallowed the action inside it:
「該通知的人也順便通知一下」 became the record phrase of the next step (M10-H's H05) and never
appeared in the result. The parser was grading its own reading.

Here every clause must be accounted for POSITIVELY, by what the clause's own words show, as one of

  action        a planned step is SAID here: its operation word, or its own control / field /
                text with an operation word, stands in the clause (evidence in the words)
  prohibition   the clause forbids something (kept as a prohibition of the plan)
  record        the clause names a record by an identifier - a quoted name, a name of two or
                more characters - with a pointer or 的 and a short head noun; the identifier
                must then bind exactly one record on the screen (preflight), else the clause is
                not a record reference
  role          who a message goes to: the name in a recipient position (roles.py)
  non_action    courtesy, ordering words and other closed function words only
  unresolved    anything else

Nothing is taken from the plan's own classification: a step's record phrase (scope) is never
taken up as words, only the plan's concrete arguments (control, field, text, file) and the
operation words of a step attributed to THAT clause. A record reference is recognized by its
shape, and its identifier is never trusted until the screen binds it. A clause is a record only
if no word in it is an operation word, a vague verb, a reduplicated verb (調一調, 修一修), a
verb with 一下, an adverb that adds an action (也, 還, 順便) or a pronoun.

Unresolved clauses are listed - in the plan the owner reviews and in the final result - and
the task does not start (unless the owner explicitly allowed doing only part of it).
"""

from __future__ import annotations

import re
from typing import Any

from app.visual_action import coverage as cov
from app.visual_action import intent as I

ACTION, PROHIBITION, RECORD, ROLE, NON_ACTION, UNRESOLVED = (
    "action", "prohibition", "record", "role", "non_action", "unresolved")

# A verb by its shape, whatever the verb is: reduplicated (調一調, 修一修, 看一看), with 一下
# (通知一下), or with 看看 - the grammar's own marks of an action, not a list of verbs.
_VERB_SHAPE_RE = re.compile(r"(.)一\1|.一下|.看看|.好了|.完了")
_PRONOUN_RE = re.compile(r"[你我他她妳您它]")
_ADDS_RE = re.compile(r"也|還|再|都|順便|順手|一起|一併")
_MEASURE = I._MEASURE
_LINK = r"(?:的\s*)?(?:那|這|該)\s*(?:一)?\s*" + _MEASURE + r"|的"
_LINK_RE = re.compile(_LINK)
# A record reference: [lead] identifier, then one or more (pointer | 的) + head-noun segments
# (「林國棟那件飛鴿快遞的包裹」, 「黃美玲十月的那張報修單」).
_REF_RE = re.compile(r"(?P<lead>把|將|在|對|給)?(?P<ident>[^\x00的]{2,12}?)(?P<rest>(?:(?:" + _LINK + r")[^\x00的]{0,10}?)+)"
                     r"(?P<tail>的)?(?=\x00|$)")
# A record named by its identifier alone (「十月份會議紀錄」, 「訂單A1027」, 「會議紀錄.docx」) -
# accepted only beside a step said in the same clause, and only once the screen binds it.
_BARE_REF_RE = re.compile(r"(?P<lead>把|將|在|對)?(?P<ident>[^\x00]{2,16}?)(?=\x00|$)")
# A message described by whom it is addressed to (「寄給黃郁婷的那封課程通知」): the name is the
# identifier, the record is the message.
_ADDRESSED_REF_RE = re.compile(r"(?P<lead>寄給|寄送給|傳給|發給|轉給|轉寄給|回給|給)(?P<ident>[^\x00的]{2,10}?)"
                               r"(?P<link>的(?:\s*(?:那|這|該)\s*(?:一)?\s*" + _MEASURE + r")?)"
                               r"(?P<head>[^\x00的]{0,10}?)(?P<tail>的)?(?=\x00|$)")
# A statement of how things already are (「那份問卷我填好了」): a subject (我 / 我們 / 已經),
# a verb, 好了 / 完了, at the end of a clause with no request mark - nothing is asked for.
_STATEMENT_TAIL_RE = re.compile(r"(?:我們|我|已經)(?:已經|都|早就)?[^\x00我們]{1,3}?(?:好|完)了(?:喔|啦|耶)?$")


def _is_an_act(text: str) -> bool:
    """Do these words say an operation (so they cannot be a record's name)?"""
    from app.safety import consequence_gate
    from app.visual_action import status

    t = str(text or "")
    if not t:
        return False
    if I.acts_in(t) or I._vague_action(t) or _VERB_SHAPE_RE.search(t) or _ADDS_RE.search(t):
        return True
    if I._OTHER_OPERATION_RE.search(t) or I._INSERT_VERB_RE.search(t) or I._TYPE_VERB_RE.search(t):
        return True
    if I._PRESS_RE.search(t) or I._OPEN_VERB_RE.search(t) or I._SAVE_RE.search(t) or I._CHECK_VERB_RE.search(t):
        return True
    if status.operation_of(t) or consequence_gate.request_kind(t) or I._QUESTION_RE.search(t):
        return True
    if I._FORBID_RE.search(t) or re.search(r"不要|別|勿|不用|不必", t):
        return True
    return False


def _ident_ok(ident: str) -> bool:
    """Could these words identify a record? Any words but a verb's (an operation, a vague verb,
    a verb shape, an adverb that adds an action, a pronoun or pointer) - whether they DO is for
    the screen to show (preflight binds every identifier to a record's own fields)."""
    i = str(ident or "").strip()
    if len(i) < 2 or re.match(r"^[那這該它他她你我妳您]", i) or _PRONOUN_RE.search(i):
        return False
    if _LINK_RE.search(i) and re.search(r"(?:那|這|該)\s*(?:一)?\s*" + _MEASURE, i):
        return False
    return not _says_a_verb(i)


# Typing verbs as words (「填入」「寫上」「改成」), never a single character that is also part of
# nouns (加 in 加班單, 補 in 補助款).
_INSERT_WORD_RE = re.compile(r"(?:寫|填|改|設|打|輸入)(?:成|為)|填入|填上|填寫|輸入|寫上|寫入|寫進|打上|加上|補上|"
                             r"新增|添加|記上|(?:補|加|寫|記|添|填)(?:一行|一筆|一句|一段|一條|一則)")
_ORDER_WORD_RE = re.compile(r"先|然後|接著|之後|再")


def _says_a_verb(text: str) -> bool:
    """A verb a head noun can never be (operations are often nouns too: 報名表, 訂位, 預約 are
    things; 按 / 填入 / 存檔 / 弄 / 調一調 / 也 are not)."""
    t = str(text or "")
    return bool(I._vague_action(t) or _VERB_SHAPE_RE.search(t) or _ADDS_RE.search(t)
                or I._OTHER_OPERATION_RE.search(t) or _INSERT_WORD_RE.search(t) or I._TYPE_VERB_RE.search(t)
                or I._PRESS_VERB_RE.search(t) or I._OPEN_VERB_RE.search(t) or I._QUESTION_RE.search(t)
                or re.search(r"不要|別|勿|不用|不必", t))


def _head_ok(head: str) -> bool:
    """A head noun: short, no verb, no ordering word, no pronoun (「工單備註先寫等料中」 is a
    clause, not a noun)."""
    h = str(head or "").strip()
    return not h or (len(h) <= 10 and not _says_a_verb(h) and not _PRONOUN_RE.search(h)
                     and not _ORDER_WORD_RE.search(h))


def label_ok(label: str) -> bool:
    """Could these words be a control's own name? (A guessed label that holds an adverb, a
    pronoun, 的 or a verb shape - 「排版也順一順」「調一調」 - is a description, not a button.)"""
    t = str(label or "").strip()
    return (bool(t) and len(t) <= 8 and "的" not in t and not _ADDS_RE.search(t) and not _PRONOUN_RE.search(t)
            and not _VERB_SHAPE_RE.search(t) and not re.search(r"不要|別|勿|不用|不必", t))


def _masked(cl: "cov._Clause", through: bool = True) -> str:
    """The clause with what is taken hidden - except an operation word, which a record's own
    name may hold (報名表, 加班申請): a record reference reads through it."""
    see = getattr(cl, "see_through", ()) if through else ()
    return "".join("\x00" if cl.taken(k) and k not in see else ch for k, ch in enumerate(cl.text))


def _take_span(cl: "cov._Clause", a: int, b: int, mark: str = "content") -> None:
    arr = cl.content if mark == "content" else cl.function
    for k in range(a, b):
        arr[k] = True
    if getattr(cl, "see_through", None):
        cl.see_through = set(cl.see_through) - set(range(a, b))       # now taken as a record's words


def _ident_of(cl: "cov._Clause", m) -> str:
    """The identifier without an operation word that only describes it (「蔡宛臻申請」 -> 蔡宛臻)."""
    a, b = m.start("ident"), m.end("ident")
    see = getattr(cl, "see_through", ())
    while b > a and (b - 1) in see:
        b -= 1
    return cl.text[a:b] if b - a >= 2 else m.group("ident")


_TAIL_RE = re.compile(r"(?P<rest>[^\x00的]{0,10}?(?:(?:" + _LINK + r")[^\x00的]{0,10}?)*)(?P<tail>的)?(?=\x00|$)")


def _heads_ok(rest: str) -> bool:
    return all(_head_ok(seg) for seg in _LINK_RE.split(rest or "") if seg)


def _through(cl: "cov._Clause", a: int, b: int) -> bool:
    """Does this span hold an operation word read through? An identifier never does - unless
    the word stands right before 的 and so describes the record (「蔡宛臻申請的特休」)."""
    see = getattr(cl, "see_through", ())
    hits = [k for k in range(a, b) if k in see]
    if not hits:
        return False
    return not (hits[-1] == b - 1 and cl.text[b:b + 1] == "的")


def _record_refs(cl: "cov._Clause", quotes: list[str], *, bare: bool = False) -> list[str]:
    """Record references in the untaken words of a clause; their words are taken up as record
    words. Returns the identifiers (each must still bind on the screen).

    `bare`: a step is said in this clause, so a run of words that is nothing but an identifier
    (「十月份會議紀錄」 before 「幫我封存」) may be its object."""
    found: list[str] = []
    # A quoted name and the head nouns after it (「年終聚餐」報名表, 「黃志明」十二月的加班單).
    for q in quotes:
        pq = cov._plain(q)
        if not pq:
            continue
        start = 0
        while True:
            i = cl.text.find(pq, start)
            if i < 0:
                break
            j = i + len(pq)
            if any(cl.taken(k) for k in range(i, j)):
                start = j
                continue
            m = _TAIL_RE.match(_masked(cl), j)
            end = m.end() if m and _heads_ok(m.group("rest")) else j
            _take_span(cl, i, end)
            found.append(q)
            start = j
    while True:
        hit = next((m for m in _REF_RE.finditer(_masked(cl))
                    if _ident_ok(m.group("ident")) and _heads_ok(m.group("rest"))
                    and not _through(cl, m.start("ident"), m.end("ident"))), None)
        if hit is None:
            break
        ident = _ident_of(cl, hit)
        _take_span(cl, hit.start(), hit.end())
        found.append(ident)
    if bare:
        for m in list(_BARE_REF_RE.finditer(_masked(cl, through=False))):
            ident = m.group("ident")
            if _ident_ok(ident) and not _LINK_RE.search(ident) and not _ORDER_WORD_RE.search(ident) \
                    and not _through(cl, m.start("ident"), m.end("ident")):
                _take_span(cl, m.start(), m.end())
                found.append(ident)
    return found


def _addressed_refs(cl: "cov._Clause") -> list[str]:
    found = []
    while True:
        hit = next((m for m in _ADDRESSED_REF_RE.finditer(_masked(cl))
                    if _ident_ok(m.group("ident")) and _head_ok(m.group("head"))), None)
        if hit is None:
            return found
        _take_span(cl, hit.start(), hit.end())
        found.append(hit.group("ident"))


def addressed_names(instruction: str) -> list[str]:
    """Names the instruction uses to point at a message by whom it is addressed to
    (「寄給黃郁婷的那封課程通知」 -> 黃郁婷): the record IS identified by its recipient there."""
    sk, quotes = I._skeleton(instruction)
    out = []
    for _, c in I._clauses(sk.strip()):
        text = cov._plain(I._put_back(c.strip(), quotes))
        for m in _ADDRESSED_REF_RE.finditer(text):
            if _ident_ok(m.group("ident")) and _head_ok(m.group("head")) and m.group("ident") not in out:
                out.append(m.group("ident"))
    return out


_IDENTITY_RE = re.compile(r"(?:用|以|使用)(?P<who>[^\x00]{2,14}?)(?:的)?(?:帳號|帳戶|身分|身份|名義|粉專|粉絲專頁)")


def _role_spans(cl: "cov._Clause") -> list[str]:
    """Recipient positions (roles.py) and the acting account (「用X帳號」): the verb and the
    name are taken up as the role. An account is returned as 'identity:<name>'."""
    from app.visual_action import roles

    names = []
    for m in _IDENTITY_RE.finditer(_masked(cl)):
        who = m.group("who")
        if who and not _is_an_act(who):
            _take_span(cl, m.start(), m.end())
            names.append("identity:" + who)
    for m in roles._RECIPIENT_RES[0].finditer(cl.text):
        who = m.group("who")
        if who and not _PRONOUN_RE.fullmatch(who) and not _is_an_act(who):
            _take_span(cl, m.start(), m.end())
            names.append(who)
        elif who and _PRONOUN_RE.fullmatch(who):
            _take_span(cl, m.start(), m.end())
            names.append(who)                      # a pronoun recipient: said, but not a name
    return names


def _args(step) -> list[str]:
    out = [step.control, step.text, step.field, step.destination]
    if step.op == "open":
        out.append(step.target.name)
    return [str(w) for w in out if w and str(w).strip()]


_PRESS = re.compile(cov._OP_WORDS["press"], re.I)
_PRESS_BEFORE = r"(?:按下|按一下|按|點擊|點選|點一下|點|click|press|tap)\s*(?:一下)?\s*"


def _kind_patterns(step) -> list:
    """The operation words of the step's own kind (publish / send / save / ...), never the
    generic press words: 「按」 alone says no step is a publish."""
    generic = {_PRESS.pattern}
    return [rx for rx in cov._op_patterns(step) if rx.pattern not in generic]


def evidence(step, clause_plain: str, instruction: str) -> str:
    """How the clause says this step: 'explicit' (its operation word with its own arguments, a
    press word right before its control, a quoted or known control), 'inferred' (a control
    label read off the words, no press word before it), or '' (not said here)."""
    from app.visual_action import plan as plan_mod

    # A message described by its addressee (「寄給鄭宇翔的提案」) says no send: the words that
    # describe a record are never the evidence of an operation.
    p = _ADDRESSED_REF_RE.sub(lambda m: "\x00" * len(m.group(0)), clause_plain)
    args = [cov._plain(a) for a in _args(step)]
    if args and not all(a in p for a in args):
        c = cov._plain(step.control)
        if step.op in ("press", "act", "generic") and c and all(a in p for a in args if a != c) \
                and any(rx.search(p) for rx in _kind_patterns(step)):
            return "explicit"                    # a label the screen shows, for an operation said by its kind
        return ""
    op = step.op
    if op == "type":
        if not cov._plain(step.text) or cov._plain(step.text) not in p:
            return ""
        if re.search(cov._OP_WORDS["type"], p, re.I) or any(rx.search(p) for rx in _kind_patterns(step)):
            return "explicit"
        probe = cov._Clause(p)
        before = sum(probe.content)
        probe.take_typing_verb(step.field, step.text)
        return "explicit" if sum(probe.content) > before else ""
    if op in ("save", "open"):
        return "explicit" if re.search(cov._OP_WORDS[op], p, re.I) else ""
    if op in ("press", "act", "generic") and step.control:
        c = cov._plain(step.control)
        if re.search(_PRESS_BEFORE + re.escape(c), p, re.I):
            return "explicit"
        src = plan_mod.control_source(step, instruction)
        if src in (plan_mod.NAMED, plan_mod.KNOWN):
            return "explicit"
        return "inferred" if label_ok(step.control) else ""
    if op in ("act", "generic"):
        if any(rx.search(p) for rx in _kind_patterns(step)):
            return "explicit"
        if step.requires in ("change", "") and cov._plain(step.clause) and cov._plain(step.clause) in p:
            # 「…封存掉」: a change said by a verb the record's own control is named for - which
            # control, the gate decides on the screen (the record's one control ending the words).
            return "screen"
        return ""
    return ""


def _attribute(steps: list, clauses: list[str], instruction: str) -> list[tuple[int, str]]:
    """Where each step is said: (clause index, 'explicit' / 'inferred'), or (-1, '') when no
    clause says it. The step's own clause is preferred when it says it; two steps said only by
    the same operation word (two saves) take different clauses."""
    plains = [cov._plain(c) for c in clauses]
    out: list[tuple[int, str]] = []
    taken: set[tuple[int, str]] = set()
    for s in steps:
        own = cov._plain(s.clause)
        cands = [(k, evidence(s, p, instruction)) for k, p in enumerate(plains)]
        cands = [(k, e) for k, e in cands if e and (_args(s) or (k, s.op + s.requires) not in taken)]
        if not cands:
            out.append((-1, ""))
            continue
        cands.sort(key=lambda x: (not (own and (own in plains[x[0]] or plains[x[0]] in own)), x[1] != "explicit", x[0]))
        k, e = cands[0]
        if not _args(s):
            taken.add((k, s.op + s.requires))
        out.append((k, e))
    return out


def check(task: str, plan: Any) -> dict[str, Any]:
    """{'ok', 'units': [{'clause', 'class', 'steps', 'records', 'roles', 'residue'}],
    'unresolved': [...], 'records': [identifiers], 'unsupported_steps': [i], 'pronoun_roles': [...]}.

    'unsupported_steps': planned steps no clause says (no operation word or own argument in
    the instruction) - never executed."""
    steps = list(getattr(plan, "steps", []) or [])
    kind = getattr(plan, "kind", "")
    units: list[dict] = []
    if kind in (I.ASK, I.VERIFY):
        return {"ok": True, "units": [{"clause": task, "class": NON_ACTION, "steps": [0], "records": [], "roles": [],
                                       "residue": "", "note": "question"}],
                "unresolved": [], "records": [], "unsupported_steps": [], "pronoun_roles": []}
    if len(steps) == 1 and steps[0].op == "generic" and cov._plain(steps[0].clause) == cov._plain(task):
        # The whole sentence is one general step (decided by the single-step path and the gate).
        return {"ok": True, "units": [{"clause": task, "class": ACTION, "steps": [0], "records": [], "roles": [],
                                       "residue": "", "note": "whole"}],
                "unresolved": [], "records": [], "unsupported_steps": [], "pronoun_roles": []}
    sk, quotes = I._skeleton(task)
    parts = I._clauses(sk.strip())
    full_clauses = [I._put_back(c.strip(), quotes) for _, c in parts]
    where = _attribute(steps, full_clauses, task)
    supported = [w[0] >= 0 for w in where]
    inferred = [i for i, w in enumerate(where) if w[1] == "inferred"]
    unresolved: list[str] = []
    all_records: list[str] = []
    pronoun_roles: list[str] = []
    for k, (sep, c) in enumerate(parts):
        full = full_clauses[k]
        body = I._POLITE_RE.sub("", c.strip(), count=1).strip()
        if I._FORBID_RE.match(body) or I._FORBID_TAIL_RE.search(body) or I._KEEP_OTHERS_RE.match(body):
            units.append({"clause": full, "class": PROHIBITION, "steps": [], "records": [], "roles": [], "residue": ""})
            continue
        if I._COURTESY_RE.match(I._SEQUENCE_LEAD_RE.sub("", body).strip()):
            units.append({"clause": full, "class": NON_ACTION, "steps": [], "records": [], "roles": [], "residue": ""})
            continue
        cl = cov._Clause(full)
        mine = [i for i, w in enumerate(where) if w[0] == k]
        # 1. the plan's concrete arguments and operation words - only for the steps SAID in
        #    this clause (the evidence was read before anything is taken)
        for i in mine:
            st = steps[i]
            for a in sorted(_args(st), key=len, reverse=True):
                cl.take(a)
            before = list(cl.content)
            for rx in _kind_patterns(st) + ([re.compile(cov._OP_WORDS[st.op], re.I)] if st.op in cov._OP_WORDS else []):
                cl.take_re(rx)
            cl.see_through = set(getattr(cl, "see_through", set())) | {
                x for x, (a, b) in enumerate(zip(before, cl.content)) if b and not a}
            if st.op == "type":
                cl.take_typing_verb(st.field, st.text)
        # 2. a verb with its completion or 後 (「加好之後」「填好」「寄出後」) refers back to a step
        #    said elsewhere: when it is done - not something more to do
        for i, st in enumerate(steps):
            for rx in ([re.compile(cov._OP_WORDS[st.op], re.I)] if st.op in cov._OP_WORDS else []) + _kind_patterns(st):
                cl.take_re(re.compile("(?:" + rx.pattern + ")(?:(?:好|完)(?:了)?(?:之後|以後|後)?|(?:之後|以後|後))", re.I),
                           mark="function")
        # 1b. a message described by whom it goes to is a record reference, read first
        addressed = _addressed_refs(cl)
        # 3. who receives: a recipient position
        who = _role_spans(cl)
        pronoun_roles += [w for w in who if _PRONOUN_RE.fullmatch(w)]
        # 4. closed function words
        cl.take_re(I._POSITION_RE, mark="function")
        cl.take_re(cov._FUNCTION_RE, mark="function")
        cl.take_re(cov._LEAD_RE, mark="function")
        # 4b. a statement of how things already are, said with its subject (「…我填好了」)
        statement = False
        if not mine and not I._REQUEST_MARK_RE.search(c) and not re.match(r"^(?:把|將|請)", body):
            sm = _STATEMENT_TAIL_RE.search(cl.text)
            if sm and not any(cl.content[x] for x in range(sm.start(), sm.end())):
                _take_span(cl, sm.start(), sm.end(), mark="function")
                statement = True
        # 5. record references, by their shape, in what is left
        refs = _record_refs(cl, quotes)
        cl.take_re(cov._FUNCTION_RE, mark="function")
        cl.take_re(I._DEICTIC_RE, mark="function")
        cl.take_head_noun()
        cl.take_heading()
        refs += _record_refs(cl, [], bare=bool(mine))
        all_records += [r for r in refs if r not in all_records]
        residue = cl.residue()
        refs = addressed + refs
        all_records += [r for r in addressed if r not in all_records]
        acting = list(mine)
        if residue:
            cls = UNRESOLVED
        elif acting:
            cls = ACTION
        elif refs:
            cls = RECORD
        elif statement:
            cls = NON_ACTION                         # 「…我填好了」: how things are, nothing asked
        elif who:
            cls = ROLE
        elif not any(cl.content):
            cls = NON_ACTION
        else:
            cls = UNRESOLVED
        if cls == UNRESOLVED:
            unresolved.append(full)
        units.append({"clause": full, "class": cls, "steps": acting, "records": refs, "roles": who,
                      "residue": residue})
    unsupported = [i for i, ok in enumerate(supported) if not ok and steps[i].op != "generic"]
    return {"ok": not unresolved and not unsupported, "units": units, "unresolved": unresolved,
            "records": all_records, "unsupported_steps": unsupported, "pronoun_roles": pronoun_roles,
            "inferred_steps": inferred, "said_in": [w[0] for w in where]}


def for_plan(task: str, plan: Any) -> dict[str, Any]:
    """The accounting for any plan. A plan the execution layer made from a semantic frame (M10-K)
    is accounted by its FRAME against the instruction (semantic_check: every word of the
    instruction taken up by the record, the edits, the actions, the questions, a forbidding
    clause or a closed function word) - the clause grammar above was written for the offline
    parser's own steps and cannot read an open the owner never said or a save on the button the
    screen shows. The frame is checked again here, never trusted, and every step must be one
    that planning the frame again gives; a step that is not is unsupported (never executed).
    Any other plan: `check` above."""
    frame = getattr(plan, "frame", None)
    if frame is None:
        return check(task, plan)
    from app.visual_action import gui_planner
    from app.visual_action import semantic_check

    v = semantic_check.validate(task, frame, tuple(getattr(plan, "labels", ()) or ()))
    unresolved = [p.split(":", 1)[1] for p in v["problems"] if p.startswith("words_not_accounted:")]
    other = [p for p in v["problems"] if not p.startswith("words_not_accounted:")]
    unsupported = gui_planner.unplanned_steps(plan)
    record = frame.record
    idents = list(record.identifiers) if record.noun else list(record.words()[1:])
    units = [{"clause": task, "class": ACTION if not unresolved else UNRESOLVED,
              "steps": [i for i in range(len(plan.steps)) if i not in unsupported], "records": idents,
              "roles": [], "residue": "".join(unresolved), "note": "semantic_frame"}]
    return {"ok": not unresolved and not unsupported and not other, "units": units, "unresolved": unresolved,
            "records": idents, "unsupported_steps": unsupported, "pronoun_roles": [], "inferred_steps": [],
            "said_in": [0] * len(plan.steps), "semantic_problems": other, "semantic_notes": v["notes"]}
