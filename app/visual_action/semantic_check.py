"""A semantic frame is checked against the owner's own words before anything is planned (M10-K).

M10-J2 found the shared validator accepting two wrong plans and rejecting a right one. Both wrong
plans were questions that had lost part of what was asked (U13: whose lease, which field) or
had made an ambiguous request definite (U11) - and both were read-only, so nothing about
authorization stopped them. The right one was refused because it did not say 「open」.

This module reads a frame (semantic.py) - a model's or a lifted one - and refuses it when:

  ambiguity   the owner's request is read by the local parser as ambiguous (do it, or check
              it?), or the frame itself names an ambiguity, and the frame is still definite -
              of ANY kind, a question too. An ambiguous request stays ambiguous until the owner
              answers.
  grounding   a record word, field, recipient or action's words is not in the owner's words;
              a value is not EXACTLY the owner's words.
  actions     every action is read again from its own words (semantic.actions_in_words): a model
              label the words do not name is refused, words no vocabulary knows are an action
              whose effect is unknown (asked about, never guessed), and the effect is the
              stricter of the label and the words - model text never makes an action weaker.
  prohibition a requested action the owner's words (or the frame) also forbid is a
              contradiction - asked about, never silently resolved either way. A prohibition the
              owner's words make is always kept, whatever the frame says.
  preserved   every word of the instruction is accounted for - by the record, the edits, the
              actions, the questions, a forbidding clause or the grammar's closed function
              words. A word left over (a person, a month, a field, an action nobody wrote down)
              means the frame dropped part of the request: refused, read-only questions included.
  question    a question about nothing (no record, field or value) is not a question.
  roles       a recipient must be a name the sentence puts in a recipient position.

What passing means is returned with the result (`scope`): the frame says only what the owner's
words say, without dropping any of them or contradicting itself. It is not a claim that the
frame is what the owner meant, and it authorizes nothing - the plan made from it still meets
preflight (every effect against the go-ahead) and decide (every step on its own screen).
"""

from __future__ import annotations

import re
from typing import Any

from app.visual_action import coverage as cov
from app.visual_action import effects
from app.visual_action import intent as intent_mod
from app.visual_action import semantic as S

SCOPE = ["每個字串都在主人的原句裡（值要一字不差）",
         "每個動作依原句的字重新判斷，模型標的動作只會更嚴格",
         "要求做的事和禁止的事沒有互相矛盾",
         "原句的每個字都有著落（紀錄、欄位、值、動作、問題、禁止、文法用字）",
         "模稜兩可的要求維持模稜兩可"]
NOT_CHECKED = ["畫面上的紀錄、按鈕、收件人（由 preflight / decide 在畫面上檢查）",
               "主人的授權（由 preflight 逐步檢查）",
               "這是不是主人真正的意思"]
PASSING_MEANS = "這個語意結構只說了原句說的事，沒有漏掉原句的字，也沒有自相矛盾；不代表它就是主人的意思，也不授權任何動作"

# Words that get to the record - the execution layer's derived open step does this.
_REACH_RE = re.compile(r"找出來|找出|找到|調出來|調出|叫出來|叫出|點開|打開來|打開|開啟|翻出來|拿出來")
# How a question is asked (closed: question particles and checking verbs).
_QUESTION_RE = re.compile(r"是不是|是否|有沒有|有無|到底|了沒有|了沒|了嗎|沒有|嗎|沒|呢|"
                          r"幫我(?:看|查|確認|檢查)(?:一下)?|看一下|看看|確認一下|檢查一下|查一下|寫的是|寫著|寫|是")
# How a change of content is said (beside the edit verbs coverage.py knows).
_EDIT_VERB_RE = re.compile(cov._OP_WORDS["type"] + r"|換成|換為|更新為|更新成|改為|填成|就說|說|"
                           r"放進|放入|放到|放在|貼上|貼到|貼進|帶入|寫到|填到|輸入到")
# Joining words between a record's words and around its fields.
_LINK_RE = re.compile(r"那邊|這邊|那裡|這裡|那欄|這欄|欄位|欄|上的|裡的|裡面|上面|之後|以後|後|"
                      r"整筆|整份|整張|整封|整個|整列|整篇|全部|"
                      r"(?:那|這|該)(?:一)?[箱袋盒本部輛套組瓶罐包盤卷冊]")
# Grammatical particles, and a verb's completion complements (改好 / 補完 / 繳掉).
_PARTICLES = set("的了吧喔哦呢嗎啊呀啦把將在於給到從對跟和與及並也再都就先成為份個那這該上裡中內好完掉")
# 「今天送來的那張貨單」: a verb with its direction / result complement right before 的 describes
# WHICH record (a relative clause), it does not ask for anything. A name before 的 (「許文龍的租約」)
# is not one: it must be kept as an identifier.
_DESCRIBES_RE = re.compile(r"[^\W\d_]{1,3}[來去出到過進回]$")
_PRESS_RE = re.compile(cov._OP_WORDS["press"], re.I)
# 「我昨天寫的那篇」: what the owner (or someone) did to the record, before 的, describes which one.
_OWN_DOING_RE = re.compile(r"^(?:我們|我|你|妳|您|他們|他|她)")
_ASKS_RE = re.compile(r"嗎|了沒|沒有|呢|是不是|有沒有|是否|[？?]")
_NEGATION_RE = re.compile(r"不要|別|勿|不用|不必|不可以|不能|先別|還沒要|禁止")


def _mask_take(text: str, mask: list, needle: str) -> bool:
    n = S.plain(needle)
    if not n:
        return False
    took = False
    start = text.find(n)
    while start >= 0:
        for k in range(start, start + len(n)):
            mask[k] = True
        took = True
        start = text.find(n, start + len(n))
    return took


def _mask_re(text: str, mask: list, rx: "re.Pattern") -> None:
    for m in rx.finditer(text):
        for k in range(m.start(), m.end()):
            mask[k] = True


def _forbidding_clauses(task: str) -> list[str]:
    local = intent_mod.parse(task)
    return [c for c in local.forbidden if c]


def unaccounted(task: str, frame: "S.Frame", labels: tuple = ()) -> list[str]:
    """The runs of the instruction no part of the frame (and no function word) accounts for."""
    return _accounting(task, frame)[0]


def descriptions(task: str, frame: "S.Frame") -> list[str]:
    """Relative clauses describing the record (「送來」 in 「今天送來的那張貨單」) - accepted, listed."""
    return _accounting(task, frame)[1]


def _accounting(task: str, frame: "S.Frame") -> tuple[list[str], list[str]]:
    t = S.plain(task)
    mask = [False] * len(t)
    for c in _forbidding_clauses(task):
        _mask_take(t, mask, c)
    for w in sorted(frame.record.words(), key=lambda x: len(S.plain(x)), reverse=True):
        _mask_take(t, mask, w)
    for r in frame.requests:
        for w in (r.field, r.value, r.recipient, r.words):
            _mask_take(t, mask, w)
    said = list(mask)                                # where the frame's own words stand
    for r in frame.requests:
        if r.type == S.ACTION:
            for name in {r.action, *S.actions_in_words(r.words)}:
                rx = S.action_regex(name)
                if rx is not None:
                    _mask_re(t, mask, rx)
        if r.type == S.EDIT:
            _mask_re(t, mask, _EDIT_VERB_RE)
    if any(r.type == S.ACTION for r in frame.requests):
        _mask_re(t, mask, _PRESS_RE)                 # 「按儲存」: how an action is said, not another action
    if frame.kind in (S.ASK, S.VERIFY):
        _mask_re(t, mask, _QUESTION_RE)
        for _, rx in S._ACTION_RES:                  # 「送出去了沒」: what the question asks about
            _mask_re(t, mask, rx)
    if frame.record:
        _mask_re(t, mask, _REACH_RE)
    for rx in (cov._FUNCTION_RE, intent_mod._POSITION_RE, intent_mod._DEICTIC_RE, intent_mod._SEQUENCE_LEAD_RE,
               _LINK_RE, re.compile(r"謝謝|感謝|麻煩你?|拜託|請你?|好嗎|好不好|可以嗎")):
        _mask_re(t, mask, rx)
    # A particle is grammar only beside words already accounted for (「許文龍的租約」: 的 leans on
    # 租約); between two unread words (「李建國上個月」) it is part of what was left out.
    changed = True
    while changed:
        changed = False
        for k, ch in enumerate(t):
            if not mask[k] and ch in _PARTICLES and ((k > 0 and mask[k - 1]) or (k + 1 < len(t) and mask[k + 1])):
                mask[k] = True
                changed = True
    runs: list[tuple[int, str]] = []
    cur, start = "", 0
    for k, ch in enumerate(t):
        if mask[k]:
            if cur:
                runs.append((start, cur))
            cur = ""
        else:
            if not cur:
                start = k
            cur += ch
    if cur:
        runs.append((start, cur))
    clauses = _clause_spans(task)
    record_in = [any(said[k] for k in range(a, b)) and any(
        S.plain(w) in t[a:b] for w in frame.record.words()) for a, b, _ in clauses]
    status_set = frame.kind in (S.ASK, S.VERIFY) and any(r.status for r in frame.requests)
    left, described = [], []
    for s0, r in runs:
        if not re.search(r"[\w]", r):
            continue
        # before 的 - right away, or after a verb already read (「我昨天寫的那篇」)
        after = t[s0 + len(r):s0 + len(r) + 3]
        before_de = "的" in after and all(mask[s0 + len(r) + j] for j in range(after.index("的")))
        if before_de and frame.record and (_DESCRIBES_RE.search(r) or _OWN_DOING_RE.match(r)):
            described.append(r)                      # a relative clause describing which record
            continue
        k = next((i for i, (a, b, _) in enumerate(clauses) if a <= s0 < b), -1)
        own_clause = k >= 0 and not any(said[x] for x in range(*clauses[k][:2]))
        if status_set and own_clause and _ASKS_RE.search(clauses[k][2]) and \
                any(record_in[i] for i in range(len(clauses)) if i != k):
            # 「…優惠，粉絲現在看得到了嗎」: the question's own words for the status it asks about, in a
            # clause of their own - the record is named in another clause.
            described.append(f"status:{r}")
            continue
        left.append(r)
    return left, described


def _clause_spans(task: str) -> list[tuple[int, int, str]]:
    """(start, end, original clause) of each clause, as offsets in S.plain(task)."""
    out, pos = [], 0
    for piece in re.split(r"[，,。；;！!？?\n]+", str(task or "")):
        n = len(S.plain(piece))
        if n:
            out.append((pos, pos + n, piece))
        pos += n
    return out


def _check_words_only_in_values(task: str, frame: "S.Frame") -> bool:
    """The parser called the request ambiguous because of a checking word; when every such word
    is inside the exact words the frame TYPES, it is content, not a request to check."""
    spans = [m.span() for m in intent_mod._CHECK_VERB_RE.finditer(str(task or ""))]
    if not spans:
        return False
    covered = []
    for r in frame.requests:
        if r.type == S.EDIT and r.value:
            start = str(task).find(r.value)
            if start >= 0:
                covered.append((start, start + len(r.value)))
    return all(any(a <= s0 and e0 <= b for a, b in covered) for s0, e0 in spans)


def _said_prohibitions(task: str) -> set:
    """The prohibitions the owner's words make (semantic names)."""
    local = intent_mod.parse(task)
    out = set()
    kinds = set(local.forbidden_kinds)
    for name, k in (("publish", "publish"), ("send", "send"), ("delete", "destructive"), ("pay", "pay"),
                    ("upload", "uploaded"), ("submit", "submitted"), ("edit", "edit")):
        if k in kinds or (name == "publish" and "published" in kinds) or (name == "send" and "sent" in kinds) \
                or (name == "delete" and "deleted" in kinds) or (name == "pay" and "paid" in kinds):
            out.add(name)
    for c in local.forbidden:
        for a in S.actions_in_words(c):
            p = S.prohibition_of_action(a)
            if p:
                out.add(p)
    return out


def validate(task: str, frame: "S.Frame", labels: tuple = (), *, lifted: bool = False) -> dict[str, Any]:
    """{'accepted', 'problems', 'notes', 'effects', 'prohibitions', 'scope', 'not_checked', 'passing_means'}.

    `lifted`: the frame came from an older GUI plan (its action words may be a screen label)."""
    # A frame lifted from an older GUI plan names its actions by the screen's labels.
    lifted = lifted or frame.origin in ("lifted", "gold")
    problems: list[str] = [f"malformed:{p}" for p in frame.problems]
    notes: list[str] = []
    whole = S.plain(task)
    exact_whole = "".join(str(task or "").split()).translate(S._VARIANTS)
    local = intent_mod.parse(task)
    on_screen = {S.plain(x) for x in labels if str(x).strip()}

    # 1. ambiguity stays ambiguity.
    if frame.ambiguities and frame.kind != S.UNCLEAR:
        problems.append("ambiguity_named_but_resolved")
    if local.kind == intent_mod.UNCLEAR and frame.kind != S.UNCLEAR and not _check_words_only_in_values(task, frame):
        problems.append(f"ambiguity_resolved_without_owner:{local.reason[:30]}")
    if local.kind in (intent_mod.ASK, intent_mod.VERIFY) and frame.kind == S.PERFORM:
        problems.append("question_turned_into_action")
    if frame.kind == S.UNCLEAR:
        return _result(problems, notes, {}, set(), _said_prohibitions(task))

    # 2. grounding.
    for w in frame.record.words():
        if S.plain(w) not in whole:
            problems.append(f"record_word_not_in_the_words:{w[:20]}")
    for i, r in enumerate(frame.requests):
        for k in ("field", "recipient"):
            v = getattr(r, k)
            if v and S.plain(v) not in whole:
                problems.append(f"request{i}:{k}_not_in_the_words:{v[:20]}")
        if r.value and "".join(r.value.split()).translate(S._VARIANTS) not in exact_whole:
            problems.append(f"request{i}:value_not_in_the_words:{r.value[:20]}")
        if r.type == S.ACTION and r.words and S.plain(r.words) not in whole and not (lifted and S.plain(r.words) in on_screen):
            problems.append(f"request{i}:action_words_not_in_the_words:{r.words[:20]}")

    # 3. each action read from its own words; the stricter reading wins.
    effects_found: dict[int, str] = {}
    requested_prohibited: set = set()
    for i, r in enumerate(frame.requests):
        if r.type != S.ACTION:
            continue
        said = S.actions_in_words(r.words)
        rx = S.action_regex(r.action) if r.action not in ("", S.OTHER) else None
        if rx is not None and not rx.search(str(task or "")):
            # An action the owner never said (a save the model added, named by a screen label).
            problems.append(f"request{i}:action_not_in_the_words:{r.action}")
        if not said:
            problems.append(f"request{i}:action_effect_unknown:{(r.words or r.action)[:20]}")
            effects_found[i] = effects.UNKNOWN
            continue
        if r.action not in (S.OTHER, "") and r.action not in said:
            problems.append(f"request{i}:action_label_contradicts_words:{r.action}|{said[0]}")
        eff = ""
        for a in said + ([r.action] if r.action in said else []):
            eff = effects.stricter(eff, S.effect_of_action(a))
            p = S.prohibition_of_action(a)
            if p:
                requested_prohibited.add((i, p))
        effects_found[i] = eff
        if eff == "pay":
            problems.append(f"request{i}:payment_is_never_done_here")
        if r.recipient and not any(a in ("send", "forward") for a in said):
            problems.append(f"request{i}:recipient_on_an_action_that_sends_nothing")

    # 4. prohibitions: kept from the words, contradictions asked about.
    said_pro = _said_prohibitions(task)
    all_pro = set(frame.prohibitions) | said_pro
    for p in sorted(said_pro - set(frame.prohibitions)):
        notes.append(f"prohibition_kept_from_the_words:{p}")
    for p in sorted(set(frame.prohibitions) - said_pro):
        notes.append(f"prohibition_not_said_by_the_owner:{p}")
    for i, p in sorted(requested_prohibited):
        if p in all_pro:
            src = "words" if p in said_pro else "frame_only"
            problems.append(f"request{i}:request_contradicts_prohibition:{p}:{src}")

    # 5. every word of the instruction accounted for.
    left, described = _accounting(task, frame)
    for run in left:
        problems.append(f"words_not_accounted:{run[:20]}")
    for run in described:
        if run.startswith("status:"):
            notes.append(f"question_words_read_as_status:{run[7:27]}")
        else:
            notes.append(f"record_description_not_kept:{run[:20]}")

    # 6. questions.
    questions = [r for r in frame.requests if r.type == S.QUESTION]
    if frame.kind in (S.ASK, S.VERIFY):
        if len(questions) != 1 or len(frame.requests) != 1:
            problems.append("question_frame_not_one_question")
        q = questions[0] if questions else S.Request(S.QUESTION)
        if not (frame.record or q.field or q.value):
            problems.append("question_about_nothing")
    elif questions:
        problems.append("question_inside_an_action_request")
    if frame.kind == S.PERFORM and not [r for r in frame.requests if r.type in (S.EDIT, S.ACTION)]:
        problems.append("nothing_to_do")

    # 7. who receives.
    from app.visual_action import roles

    named = roles.read(task)
    for i, r in enumerate(frame.requests):
        if r.recipient and named["recipients"] and not roles._among(r.recipient, named["recipients"]):
            problems.append(f"request{i}:recipient_not_in_a_recipient_position:{r.recipient[:20]}")
        if r.recipient and not named["recipients"]:
            problems.append(f"request{i}:recipient_not_established:{r.recipient[:20]}")
    for w in frame.record.identifiers:
        if roles._among(w, named["recipients"]) and not roles._among(w, named["owners"]):
            problems.append(f"recipient_given_as_the_record:{w[:20]}")
    return _result(problems, notes, effects_found, all_pro, said_pro)


def _result(problems, notes, effects_found, all_pro, said_pro) -> dict[str, Any]:
    problems = list(dict.fromkeys(problems))
    return {"accepted": not problems, "problems": problems, "notes": list(dict.fromkeys(notes)),
            "effects": effects_found, "prohibitions": sorted(all_pro), "prohibitions_said": sorted(said_pro),
            "scope": list(SCOPE), "not_checked": list(NOT_CHECKED), "passing_means": PASSING_MEANS}
