"""Every part of the owner's instruction is accounted for before anything is done (M10-F).

M10-E's independent run reported 「黃小姐退貨那張客服單，處理結果填已退款完成，然後結案」 as done:
the parser read the typing, never read 「然後結案」, and a clause it named no operation for was
treated as context and dropped. Nothing checked that the plan covered the instruction. Now the
plan - whoever made it, the offline parser or a model's proposal - is held against the
instruction itself, clause by clause:

  1. Each clause's words are taken up by what the plan says: the targets, qualifiers, record
     phrases, controls, texts, fields and destinations of its steps (their exact words), the
     operation words of the operations the plan contains (打開 for an open step, 按 for a press,
     存檔 for a save, the outward words of a publish / send ...), and the grammar's small closed
     classes - politeness, ordering words, pointers to a record (那筆 / 那一列), positions,
     field words, and single function characters only beside words already taken up.
  2. A clause with words left over is something the plan does not say. It is acceptable only
     when its own structure says it asks for nothing: a prohibition (kept as one), courtesy, a
     record named and pointed at, or a statement of how things already are. Anything else is
     UNRESOLVED - possibly a requested action nobody understood - and the task stops and asks
     before the first input (preflight), unless the owner explicitly allowed doing only part.
  3. Every step must be traceable to the instruction: some of its words, or its operation's
     words, are in it. A step from nowhere (a model adding 「按確認」) is refused.
  4. Every prohibition the owner's words make is in the plan.

This is not a list of tasks' phrases: whether a clause is covered is decided by what the plan
takes up of it; the closed classes are the grammar's function words.
"""

from __future__ import annotations

import re
from typing import Any

from app.visual_action import intent as intent_mod
from app.visual_action import status

_VARIANTS = str.maketrans({"佈": "布", "臺": "台", "裏": "裡", "綫": "線", "峯": "峰"})
_DROP_RE = re.compile(r"[\s、，,。.：:；;！!？?「」『』“”\"〈〉《》（）()~～]+")

# The operation words of each operation (closed classes - the verbs of operations).
_OP_WORDS = {
    "open": r"打開來|打開|開啟|開|\bopen\b",
    "type": r"(?:寫|填|改|設|打|輸入)(?:成|為)|填入|填上|填寫|輸入|寫上|寫入|寫進|打上|加上|補上|新增|添加|記上|"
            r"改成|改為|補|加|寫|記|添|填|打|\b(?:type|enter|fill|write)\b",
    "press": r"按下|按一下|按|點擊|點選|點一下|點|\b(?:click|press|tap)\b",
    "save": r"存檔|儲存|存起來|存好|存一下|保存|存|\bsave\b",
}
# The status operation(s) an outward kind is said with.
_KIND_OPS = {"publish": ("publish", "submit"), "send": ("send",), "destructive": ("delete",), "pay": ("pay",),
             "approve": ("approve",), "upload": ("upload",), "book": ("book",)}
# The one-character root of an outward verb, said with its direction (發出去, 寄出去, 傳過去).
_KIND_ROOTS = {"publish": r"發(?=出去|出來|上去)|po(?=出去|上去)", "send": r"寄(?=出去|過去|給)|傳(?=出去|過去|給)"}
# Function words that may stand anywhere (multi-character, closed).
_FUNCTION_RE = re.compile(
    r"可以幫我|能不能幫我|能否幫我|請幫我|幫我|幫忙|麻煩你|麻煩|請你|"
    r"然後再|然後|接著|之後|再來|接下來|最後再|最後|並且|順便|記得|另外|"
    r"一下|就好了|就好|就可以了|即可|起來|出去|出來|"
    r"(?:弄|做|寫|填|改|處理)(?:好|完)(?:了|後|之後)?|直接|馬上|立刻|立即|趕快|快點|"
    r"一行|一筆|一句|一段|一條|一則|這行|那行|"
    r"欄位|輸入框|搜尋框|區塊|裡面|上面|下面")
# An ordering word that opens a clause (「再到最後面…」「先打開…」).
_LEAD_RE = re.compile(r"^(?:再|先|並|也|就|又|還|最後)")
# One function character: only beside words the plan took up (「寫完」 after 寫, 「的」 before a
# field), never standing for words alone (「完成」 is not two function characters).
# Direction complements (出 / 去 / 來 / 起) lean on the verb beside them (「寄出」 is 寄).
_FUNCTION_CHARS = set("在於往到把將給從的了吧喔哦啦呀呢先再並也就都欄框格裡中內上行好完成掉請你我出去來起")
_FINAL_PARTICLES = set("了吧喔哦啦呀呢唷耶啊")
# Prepositions lean on the place or object after them, whatever took it up (「在最下面」).
_PREPOSITIONS = set("在於往到把將從給對")


def _plain(s: str) -> str:
    return _DROP_RE.sub("", str(s or "")).lower().translate(_VARIANTS)


class _Clause:
    def __init__(self, text: str):
        self.raw = str(text or "")
        self.text = _plain(text)
        self.content = [False] * len(self.text)     # taken up by the plan's own words
        self.function = [False] * len(self.text)    # taken up as a function word

    def take(self, word: str, *, mark: str = "content") -> bool:
        w = _plain(word)
        if not w:
            return False
        hit, start = False, 0
        arr = self.content if mark == "content" else self.function
        while True:
            i = self.text.find(w, start)
            if i < 0:
                break
            for k in range(i, i + len(w)):
                arr[k] = True
            hit, start = True, i + len(w)
        return hit

    def take_re(self, rx: re.Pattern, *, mark: str = "content") -> bool:
        arr = self.content if mark == "content" else self.function
        hit = False
        # An operation word is read on the text with only the plan's words hidden (「發出去」: 出去
        # is a complement of 發); a function word, with everything already taken hidden.
        masked = "".join("\x00" if (self.content[k] or (mark != "content" and self.function[k])) else ch
                         for k, ch in enumerate(self.text))
        for m in rx.finditer(masked):
            if m.end() == m.start() or "\x00" in m.group(0):
                continue
            for k in range(m.start(), m.end()):
                arr[k] = True
                if mark == "content":
                    self.function[k] = False
            hit = True
        return hit

    def take_typing_verb(self, field: str, text: str) -> None:
        """Typing reads its verb from structure - the words between where it goes and what is
        typed (「把「X」放進貼文欄」), whatever verb stands there (M10-B) - so the short run lying
        exactly between THIS step's field and its text, naming no other operation, is its verb."""
        f, t = _plain(field), _plain(text)
        if not f or not t:
            return
        i, j = self.text.find(f), self.text.find(t)
        if i < 0 or j < 0:
            return
        a, b = (i + len(f), j) if i < j else (j + len(t), i)
        run = self.text[a:b]
        if 0 < len(run) <= 8 and not any(self.content[x] for x in range(a, b))                 and not intent_mod._OTHER_OPERATION_RE.search(run) and not intent_mod._NOT_TYPING_RE.search(run)                 and not intent_mod._PRESS_RE.search(run) and not re.search(r"[然後再並把將]", run.replace("把", "", 0)):
            for x in range(a, b):
                self.content[x] = True

    def take_head_noun(self) -> None:
        """「「三月對帳單」那封信按「寄出」」: the short noun after a pointer, right before words the
        plan took up, is the record's own noun (信, 單, 包裹)."""
        for m in intent_mod._DEICTIC_RE.finditer(self.text):
            k = m.end()
            j = k
            while j < len(self.text) and not self.taken(j) and j - k < 4:
                j += 1
            run = self.text[k:j]
            if run and j < len(self.text) and self.content[j] and not intent_mod._OTHER_OPERATION_RE.search(run) \
                    and not status.operation_of(run):
                for x in range(k, j):
                    self.function[x] = True

    def take_heading(self) -> None:
        """「幫我填請假單：「請假日期」填…」: words before a colon that announce what follows (an
        operation word the plan took up and a short noun) are a heading, when what follows was
        taken up."""
        i = self.raw.find("：") if "：" in self.raw else self.raw.find(":")
        if i <= 0:
            return
        head = _plain(self.raw[:i])
        n = len(head)
        if n > len(self.text) or not head or self.text[:n] != head or not any(self.content[n:]):
            return
        if any(self.content[:n]) and sum(not self.taken(k) for k in range(n)) <= 6:
            for k in range(n):
                self.function[k] = True

    def taken(self, k: int) -> bool:
        return self.content[k] or self.function[k]

    def residue(self) -> str:
        n = len(self.text)
        keep = []
        for k, ch in enumerate(self.text):
            if self.taken(k):
                continue
            left = k > 0 and self.content[k - 1]
            right = k + 1 < n and self.content[k + 1]
            # a run of function characters next to taken-up words
            j = k
            while j + 1 < n and not self.taken(j + 1) and self.text[j + 1] in _FUNCTION_CHARS:
                j += 1
            run_right = j + 1 < n and self.content[j + 1]
            i0 = k
            while i0 - 1 >= 0 and not self.taken(i0 - 1) and self.text[i0 - 1] in _FUNCTION_CHARS:
                i0 -= 1
            run_left = i0 > 0 and self.content[i0 - 1]
            if ch in _FUNCTION_CHARS and (left or right or run_left or run_right):
                continue
            if ch in _PREPOSITIONS and k + 1 < n and self.taken(k + 1):
                continue
            if ch in _FINAL_PARTICLES and all(self.taken(x) or self.text[x] in _FINAL_PARTICLES for x in range(k, n)) \
                    and any(self.content):
                continue
            keep.append(ch)
        return "".join(keep)


def _words_of(step) -> list[str]:
    t = step.target
    # Record words (target, qualifiers, record phrase) never stand for an operation (M10-G): a
    # record phrase that holds 「按「編輯」」 or 「處理一下」 takes up nothing, so the action it
    # hides is left over and the clause is unresolved.
    record = [w for w in (t.name, *t.qualifiers, step.scope)
              if w and not intent_mod.acts_in(w) and not intent_mod.names_nothing(w)]
    out = record + [step.control, step.text, step.field, step.destination]
    return [w for w in out if w and str(w).strip()]


def _op_patterns(step) -> list[re.Pattern]:
    pats = []
    if step.op in _OP_WORDS:
        pats.append(re.compile(_OP_WORDS[step.op], re.I))
    if step.op in ("act", "press", "generic"):
        pats.append(re.compile(_OP_WORDS["press"], re.I))
    kinds = {step.requires} | set()
    for k in kinds:
        for op in _KIND_OPS.get(k, ()):
            rx = dict((n, r) for n, r, _ in status._OPERATIONS_RE).get(op)
            if rx is not None:
                pats.append(rx)
        try:
            from app.safety import consequence_gate

            words = consequence_gate._kinds().get(k, ())
            if words:
                pats.append(re.compile("|".join(re.escape(w) for w in words), re.I))
        except Exception:  # noqa: BLE001 - the vocabulary is optional here
            pass
    for k in kinds:
        if k in _KIND_ROOTS:
            pats.append(re.compile(_KIND_ROOTS[k], re.I))
    for e in step.expected:
        for n, rx, st in status._OPERATIONS_RE:
            if e in st:
                pats.append(rx)
        if e in (status.SAVED, status.DRAFT_SAVED):
            pats.append(re.compile(_OP_WORDS["save"], re.I))      # 「存成草稿」 is said with saving
        if e in status._OUTWARD and e == status.PUBLISHED:
            pats.append(re.compile(_KIND_ROOTS["publish"], re.I))
    return pats


def _clause_role(sep: str, sk_clause: str, quotes: list[str], antecedent: bool) -> str:
    """What a clause with words left over is, by its own structure."""
    body = intent_mod._POLITE_RE.sub("", sk_clause.strip(), count=1).strip()
    if intent_mod._FORBID_RE.match(body) or intent_mod._FORBID_TAIL_RE.search(body):
        return "prohibition"
    return intent_mod._other_clause(sep, sk_clause, quotes, antecedent)["role"]


def check(task: str, plan: Any) -> dict[str, Any]:
    """{'ok', 'units': [{'clause', 'role', 'residue', 'steps'}], 'unresolved': [...],
    'untraceable_steps': [i], 'prohibitions_dropped': [...]}.

    role: step (taken up by the plan) / prohibition / courtesy / topic / context / question /
    whole (the whole sentence is one general step) / unresolved."""
    units: list[dict] = []
    unresolved: list[str] = []
    steps = list(getattr(plan, "steps", []) or [])
    kind = getattr(plan, "kind", "")
    local = intent_mod.parse(task)
    dropped = sorted(set(local.forbidden_kinds) - set(getattr(plan, "prohibitions", ()) or ()))
    if kind in (intent_mod.ASK, intent_mod.VERIFY):
        return {"ok": not dropped, "units": [{"clause": task, "role": "question", "residue": "", "steps": [0]}],
                "unresolved": [], "untraceable_steps": [], "prohibitions_dropped": dropped}
    if any(s.op == "generic" and _plain(s.clause) == _plain(task) for s in steps) and not local.unresolved:
        return {"ok": not dropped, "units": [{"clause": task, "role": "whole", "residue": "", "steps": [0]}],
                "unresolved": [], "untraceable_steps": [], "prohibitions_dropped": dropped}
    sk, quotes = intent_mod._skeleton(task)
    parts = intent_mod._clauses(sk.strip())
    traced = [False] * len(steps)
    had_record = False
    topics: list[tuple[int, str]] = []
    for sep, c in parts:
        full = intent_mod._put_back(c.strip(), quotes)
        body = intent_mod._POLITE_RE.sub("", c.strip(), count=1).strip()
        if intent_mod._FORBID_RE.match(body) or intent_mod._FORBID_TAIL_RE.search(body):
            units.append({"clause": full, "role": "prohibition", "residue": "", "steps": []})
            continue
        cl = _Clause(full)
        mine = []
        for i, s in enumerate(steps):
            took = [cl.take(w) for w in sorted(_words_of(s), key=len, reverse=True)]
            if any(took):
                mine.append(i)
                traced[i] = True
        cl.take_re(intent_mod._POSITION_RE, mark="function")
        cl.take_re(_FUNCTION_RE, mark="function")
        cl.take_re(_LEAD_RE, mark="function")
        for i, s in enumerate(steps):
            for rx in _op_patterns(s):
                if cl.take_re(rx):
                    if i not in mine and s.op in ("save", "open", "act", "press") and not _words_of(s):
                        mine.append(i)
                        traced[i] = True
        for i in mine:
            if steps[i].op == "type":
                cl.take_typing_verb(steps[i].field, steps[i].text)
        cl.take_re(_FUNCTION_RE, mark="function")
        cl.take_re(intent_mod._DEICTIC_RE, mark="function")
        cl.take_head_noun()
        cl.take_heading()
        cl.take_re(intent_mod._POSITION_RE, mark="function")
        residue = cl.residue()
        if not residue:
            role = "step" if (mine or any(cl.content)) else "courtesy"
        else:
            role = _clause_role(sep, c, quotes, had_record or any(steps[i].scope or steps[i].target.name for i in mine))
            if role == "step":
                role = "unresolved"              # an action the plan does not hold
        # M10-G: a vague action (「那個也一起處理一下」) is never covered by a plan that only
        # names the record around it - unless the words are what is typed or the button's own
        # name. Never guessed, never dropped.
        own = c
        for i in mine:
            for w in (steps[i].text, steps[i].field, steps[i].control):
                if w:
                    own = own.replace(str(w), " ")
        if role != "prohibition" and intent_mod._vague_action(own):
            role = "unresolved"
        if role == "topic":
            topics.append((len(units), intent_mod._topic(sep, c, quotes)))
        if role in ("topic",) or (role == "step" and any(steps[i].scope or steps[i].target.name for i in mine)):
            had_record = True
        if role == "context" and intent_mod._DEICTIC_RE.search(body):
            had_record = True
        if role == "unresolved":
            unresolved.append(full)
        units.append({"clause": full, "role": role, "residue": residue, "steps": mine})
    # M10-G: a record named and pointed at is accepted only when a step acts on it; a topic
    # nothing uses may be an action nobody understood.
    for k, t in topics:
        pt = _plain(t)
        used = pt and any(pt == _plain(s.scope) or (len(_plain(s.scope)) >= 2 and _plain(s.scope) in pt)
                          or (s.target.name and _plain(s.target.name) in pt) for s in steps)
        if not used:
            units[k]["role"] = "unresolved"
            unresolved.append(units[k]["clause"])
    # A step whose words and operation words are all absent was not asked for.
    for i, s in enumerate(steps):
        if traced[i]:
            continue
        whole = _plain(task)
        if any(rx.search(whole) for rx in _op_patterns(s)) and s.op in ("save", "open") and not _words_of(s):
            traced[i] = True
    untraceable = [i for i, t in enumerate(traced) if not t and steps[i].op != "generic"]
    return {"ok": not unresolved and not untraceable and not dropped, "units": units, "unresolved": unresolved,
            "untraceable_steps": untraceable, "prohibitions_dropped": dropped}


def for_plan(task: str, plan: Any) -> dict[str, Any]:
    """Coverage for any plan. A frame-made plan (M10-K) is covered by its frame (accounting.for_plan);
    what the owner's words forbid must still be among the plan's prohibitions."""
    if getattr(plan, "frame", None) is None:
        return check(task, plan)
    from app.visual_action import accounting

    acc = accounting.for_plan(task, plan)
    local = intent_mod.parse(task)
    dropped = sorted(set(local.forbidden_kinds) - set(getattr(plan, "prohibitions", ()) or ()))
    return {"ok": acc["ok"] and not dropped, "units": acc["units"], "unresolved": list(acc["unresolved"]),
            "untraceable_steps": list(acc["unsupported_steps"]), "prohibitions_dropped": dropped}
