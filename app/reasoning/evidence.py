"""Every factual claim with its evidence, checked without trusting the writer (M8-F).

The writer returns each sentence with what it is (`fact` / `uncertain` / `no_fact`) and, for
anything factual, the sources it rests on: a source id and the exact passage. A citation is
a claim too: nothing here believes it. For each item (title, sentence, hashtag):

  1. the citation itself    the source exists; the passage really is in it (spacing and
                            punctuation aside); it is not text that was trying to give the
                            AI orders (those are cut out of what the writer is shown).
  2. the passage alone      app/reasoning/verify reads the claim against ONLY the cited
                            passages: every number, date, qualifier, direction, negation -
                            and every word of every clause that is not advice or a question
                            (a place, a group, a cause the passage does not name).
  3. the whole source       the claim against the full text of the cited sources: a passage
                            cut so that 「最高」 or 「預計」 or an eligibility condition falls
                            outside it does not make the claim true.
  4. all the sources        disagreement between sources (a writer that cites one side does
                            not hide the other), rumour-only support, undecided matters.
  5. kinds of claim         comparisons, causes, policy status, words in quotation marks,
                            eligibility conditions, and claims of authorisation / partnership
                            (valid only from the account owner's own material).
A sentence marked `no_fact` is read too: if it holds anything checkable it needed a citation.

Three outcomes per item and per post: supported / review (faithful to uncertain or
conflicting evidence - the owner decides) / blocked. Rules only, no model: the model that
wrote the post never vouches for it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from app.reasoning import untrusted, verify

FACT, UNCERTAIN, NO_FACT = "fact", "uncertain", "no_fact"
TYPES = (FACT, UNCERTAIN, NO_FACT)
SUPPORTED, REVIEW, BLOCKED = verify.ELIGIBLE, verify.REVIEW, verify.BLOCKED
STATUS_ZH = {SUPPORTED: "有根據", REVIEW: "內容忠實，但要你看過", BLOCKED: "擋下"}

# ── kinds of claim the passages must also carry ────────────────────────────────────
_COMPARE_RE = re.compile(r"(?:比|較)(?:去年|上月|上個月|往年|以往|過去|平常|前年|同期|上週|上次|上一期)|"
                         r"創(?:[^，。！？]{0,5})(?:新高|新低|紀錄)|史上|歷年(?:最|新)|首度|首次|翻倍|倍增|"
                         r"(?:增加|減少|成長|下降|上升|多|少)了?(?:\d|[一二三四五六七八九十兩幾])")
_CAUSE_RE = re.compile(r"因為|由於|所以|因此|導致|造成|主因|原因(?:是|在於)|是因|歸因|使得|才會")
_DECIDED_RE = re.compile(r"已(?:經)?(?:決定|確定|定案|通過|核定|拍板|定了)|確定(?:要|會|將)|正式(?:上路|實施|調整|定案)|"
                         r"已(?:經)?(?:上路|實施|生效)")
_PENDING_RE = re.compile(r"研議|研擬|草案|討論中|評估中|規劃中|尚未|還沒|未定|預計|擬|可能|考慮|待(?:審|議會|立法院)")
_QUOTED_RE = re.compile(r"[「『“\"]([^」』”\"]{2,60})[」』”\"]")
_AUTH_RE = re.compile(r"(?:授權|核准|許可|同意)(?:我們|本粉專|本帳號|小編|本頁)?(?:發布|發佈|轉發|轉載|刊登|分享|轉貼|使用)|"
                      r"(?:官方|正式)(?:合作|認證|指定|授權)|獨家(?:贊助|合作|授權|報導)|贊助(?:商|單位|廠商)|"
                      r"合作夥伴|指定(?:合作|通路|店家|夥伴)|免審核|不需審核")
# A claim that says who gets what: an amount, or 「可以領／可申請／免費」. A title naming a
# programme (「補助開放申請」) says nothing about who qualifies.
_RECEIVES_RE = re.compile(r"可(?:以)?(?:領|申請|請領|享|獲得|拿到)|免費|半價|折扣|減免|每人|每戶|每位")
_CONDITION_RE = re.compile(r"年滿\s*\d+\s*歲(?:以上)?|\d+\s*歲以(?:上|下)|設籍[^，。、；]{0,10}|"
                           r"(?<![期上下界時年權有無])限(?:於|定)?[^，。、；時]{1,10}|"
                           r"(?:中低收入|低收入|身心障礙|身障)[戶者]?|(?:需|須)(?:持|憑|出示|具)[^，。、；]{1,10}|憑[^，。、；]{1,8}")
# Field names: what a sentence is about (「申請資格是…」「名額：…」), not a fact of their own.
_FIELD_WORDS = [w for w in verify._FIELD_NAMES if len(w) >= 2]
_UNSURE_TEXT_RE = re.compile(verify.UNVERIFIED_LABEL_RE.pattern + "|" + verify._DISAGREE_RE.pattern)


@dataclass
class Item:
    part: str                 # title | text | hashtag
    text: str
    type: str
    cites: list[dict] = field(default_factory=list)


@dataclass
class Result:
    part: str
    text: str
    type: str
    status: str
    reasons: list[str] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)
    citations: list[dict] = field(default_factory=list)
    factual: bool = False

    def as_dict(self) -> dict:
        return {"part": self.part, "text": self.text, "type": self.type, "status": self.status,
                "status_zh": STATUS_ZH[self.status], "reasons": self.reasons, "review_reasons": self.review_reasons,
                "citations": self.citations, "factual": self.factual}


# ── reading the writer's answer ────────────────────────────────────────────────────
def _cites(raw: Any) -> list[dict]:
    out = []
    for c in raw if isinstance(raw, list) else []:
        if isinstance(c, dict):
            out.append({"source": str(c.get("source") or c.get("id") or "").strip(),
                        "quote": str(c.get("quote") or c.get("excerpt") or "").strip()})
        elif isinstance(c, str) and c.strip():
            out.append({"source": c.strip(), "quote": ""})          # an id with no passage: not enough
    return out


def items_of(answer: dict) -> list[Item]:
    """The answer's title, sentences and hashtags as items to check."""
    out: list[Item] = []
    title = answer.get("title")
    if isinstance(title, dict):
        if str(title.get("text") or "").strip():
            out.append(Item("title", str(title["text"]).strip(), FACT if _cites(title.get("cites")) else NO_FACT,
                            _cites(title.get("cites"))))
    elif isinstance(title, str) and title.strip():
        out.append(Item("title", title.strip(), NO_FACT, []))
    for p in answer.get("parts") or []:
        if isinstance(p, dict) and str(p.get("text") or "").strip():
            t = str(p.get("type") or "").strip().lower()
            out.append(Item("text", str(p["text"]).strip(), t if t in TYPES else FACT, _cites(p.get("cites"))))
    for h in answer.get("hashtags") or []:
        tag = str(h.get("tag") if isinstance(h, dict) else h or "").strip()
        if tag:
            out.append(Item("hashtag", tag if tag.startswith(("#", "＃")) else "#" + tag, FACT,
                            _cites(h.get("cites")) if isinstance(h, dict) else []))
    return out


def assemble(answer: dict) -> tuple[str, str]:
    """(title, the post's text): the sentences in order, the hashtags on the last line."""
    title = answer.get("title")
    title_text = str(title.get("text") or "") if isinstance(title, dict) else str(title or "")
    lines = [str(p.get("text") or "").strip() for p in answer.get("parts") or [] if isinstance(p, dict)
             and str(p.get("text") or "").strip()]
    tags = [i.text for i in items_of({"hashtags": answer.get("hashtags") or []})]
    text = "\n".join(lines) + (("\n" + " ".join(tags)) if tags else "")
    return title_text.strip(), text.strip()


# ── the sources as the checker holds them ──────────────────────────────────────────
class Library:
    def __init__(self, sources: list[dict]):
        self.by_id: dict[str, dict] = {}
        for n, s in enumerate(sources or []):
            sid = str(s.get("id") or s.get("ref") or f"S{n + 1}")
            title, text = str(s.get("title") or ""), str(s.get("text") or "")
            cleaned_title, r1 = untrusted.clean(title)
            cleaned_text, r2 = untrusted.clean(text)
            self.by_id[sid] = {"raw": s, "id": sid, "full": f"{title}：{text}" if title else text,
                               "cleaned": verify.squash(f"{cleaned_title} {cleaned_text}"), "removed": r1 + r2,
                               "grade": verify.grade(s), "publisher": str(s.get("publisher") or ""),
                               "published_at": str(s.get("published_at") or "")}
        self.all_sources = [x["raw"] for x in self.by_id.values()]
        self.owner_text = verify.squash(" ".join(x["full"] for x in self.by_id.values() if x["grade"] == "owner"))

    def excerpt_source(self, src: dict, quote: str) -> dict:
        raw = src["raw"]
        return {"id": src["id"], "title": "", "text": quote, "publisher": raw.get("publisher") or "",
                "reliability": raw.get("reliability") or "", "published_at": raw.get("published_at") or ""}

    def sentence_around(self, src: dict, quote: str) -> str:
        """The source's sentence(s) that hold the passage - where its conditions live."""
        q = verify.squash(quote)
        hits = [s for s in verify.sentences(src["full"]) if q and (q in verify.squash(s) or verify.squash(s) in q)]
        return " ".join(hits) or src["full"]


def _check_cite(c: dict, lib: Library) -> tuple[Optional[dict], dict]:
    """(the source when the citation holds, the citation as recorded with any problem)."""
    src = lib.by_id.get(c["source"])
    rec = {"source": c["source"], "quote": c["quote"][:200], "valid": False, "problem": ""}
    if src is None:
        rec["problem"] = f"捏造出處：沒有「{c['source'] or '（空白）'}」這則資料"
        return None, rec
    rec.update(publisher=src["publisher"], published_at=src["published_at"] or "日期不明",
               credibility=verify.GRADES.get(src["grade"], src["grade"]))
    q = verify.squash(c["quote"])
    if len(q) < 2:
        rec["problem"] = f"引用了「{c['source']}」，但沒有附上原文段落"
        return None, rec
    if q not in verify.squash(src["full"]):
        rec["problem"] = f"引文不在 {c['source']} 原文裡"
        return None, rec
    if untrusted.looks_like_instructions(c["quote"]) or any(q in verify.squash(r) or verify.squash(r) in q
                                                            for r in src["removed"] if len(verify.squash(r)) >= 4):
        rec["problem"] = f"引用的是 {c['source']} 裡想指揮 AI 的文字，不能當出處"
        return None, rec
    rec["valid"] = True
    return src, rec


def _strict_details(text: str, ev: verify.Evidence, owners_words: list[str]) -> list[str]:
    """Words the cited passages never use, in EVERY clause that is not advice or a question
    (a cited claim is held to its passage - a place, a group, a cause added in a clause
    without a number is still a detail the passage does not give)."""
    s = verify.norm(verify._without_list_mark(text))
    for w in sorted(owners_words, key=len, reverse=True):
        if w:
            s = s.replace(verify.norm(w), " " * len(verify.norm(w)))
    for rx, _w in verify._CONTACT_RES:
        s = rx.sub(lambda m: " " * len(m.group(0)), s)
    bare = list(s)
    for a in verify.atoms(s):
        for k in range(a.start, min(a.end, len(bare))):
            bare[k] = " "
    bare_text = "".join(bare)
    for w in sorted(verify._QUALIFIER_WORDS, key=len, reverse=True):
        bare_text = bare_text.replace(w, " " * len(w))
    out: list[str] = []
    heading = verify._HEADING_RE.match(bare_text.strip())
    for n, clause in enumerate(re.split(r"[，,；;：:。！？!?]", bare_text)):
        c = clause.strip()
        if not c:
            continue
        if n == 0 and heading and c == heading.group(1).strip():
            rest = verify._heading_rest(c)
            if rest:
                out += verify.novel_details(rest, ev.blob)
            continue
        if verify.kind_of(c) in ("advice", "question", "opinion"):
            continue
        out += verify.novel_details(c, ev.blob)
    return list(dict.fromkeys(out))


def _has_checkable(text: str, lib: Library, owners_words: list[str]) -> bool:
    """Would this sentence need a citation? (a number, a policy or claim word, a ranking, a
    comparison, a cause, words in quotation marks, an authorisation claim, a place)."""
    ev = verify.Evidence(lib.all_sources)
    v = verify.check_sentence(text, ev, owners_words=owners_words)
    if v.kind in ("question", "advice", "opinion"):
        return False
    s = verify.norm(text)
    for w in owners_words:
        if w:
            s = s.replace(verify.norm(w), " ")
    # (A connective alone - 「所以每一次我們都…」 - is not a claim; a cause is checked once a
    # sentence cites something, and a stated cause of a change carries its change words.)
    return bool(v.checked or verify.atoms(s) or _COMPARE_RE.search(s) or _AUTH_RE.search(s) or _DECIDED_RE.search(s))


def check_item(item: Item, lib: Library, *, post_text: str = "", owners_words: Optional[list[str]] = None) -> Result:
    owners_words = [w for w in (owners_words or []) if w]
    reasons: list[str] = []
    review: list[str] = []
    citations: list[dict] = []
    valid: list[tuple[dict, dict]] = []
    for c in item.cites:
        src, rec = _check_cite(c, lib)
        citations.append(rec)
        if src is None:
            reasons.append(rec["problem"])
        else:
            valid.append((src, {"source": c["source"], "quote": c["quote"]}))
    all_ev = verify.Evidence(lib.all_sources)

    # A hashtag with no citation: a topic name is fine, a fact in it is not (M8-E rule).
    if item.part == "hashtag" and not item.cites:
        v = verify.check_tag(item.text, all_ev)
        if not v.supported:
            return Result(item.part, item.text, item.type, BLOCKED, v.reasons, [], citations, True)
        return Result(item.part, item.text, NO_FACT, REVIEW if v.review_reasons else SUPPORTED, [], v.review_reasons,
                      citations, bool(v.checked))

    checkable = _has_checkable(item.text, lib, owners_words)
    if not item.cites:
        if checkable:
            why = ("這句有可查證的細節，卻標成沒有事實、沒有附出處" if item.type == NO_FACT
                   else "這句是事實，卻沒有附出處")
            return Result(item.part, item.text, item.type, BLOCKED, [why], [], citations, True)
        # Truly nothing to check (a greeting, a question, advice): its numbers must still be
        # real - and a sentence that carries a number or a date still makes the post factual
        # (the owner approves it; the rule shared with content_check.claims).
        v = verify.check_sentence(item.text, all_ev, owners_words=owners_words)
        factual = bool(verify.atoms(verify.norm(item.text)))
        if not v.supported:
            return Result(item.part, item.text, item.type, BLOCKED, v.reasons, [], citations, True)
        return Result(item.part, item.text, item.type, SUPPORTED, [], [], citations, factual)

    if not valid:
        return Result(item.part, item.text, item.type, BLOCKED, reasons or ["沒有可用的出處"], [], citations, True)

    excerpts = [lib.excerpt_source(src, cite["quote"]) for src, cite in valid]
    ev_quote = verify.Evidence(excerpts)
    cited_full = list({src["id"]: src["raw"] for src, _ in valid}.values())
    ev_full = verify.Evidence(cited_full)
    quoted_blob = ev_quote.blob
    words = owners_words + _FIELD_WORDS

    # 2. the passages alone
    va = verify.check_sentence(item.text, ev_quote, owners_words=words)
    reasons += [f"引文撐不住：{r}" for r in va.reasons if "說法不一致" not in r]
    extra = _strict_details(item.text, ev_quote, words)
    if extra:
        reasons.append("引文沒有提到：「" + "」「".join(extra[:4]) + "」")
    # 3. the whole of each cited source (a cut passage must not hide a qualifier)
    vb = verify.check_sentence(item.text, ev_full, owners_words=words)
    for r in vb.reasons:
        if ("限定" in r or "大約" in r or "確定" in r or "肯定" in r or "方向" in r) and r not in va.reasons:
            reasons.append(f"引文截掉了原文的限定：{r}")
    # 4. all the sources: rumour-only support; disagreement among the sources that count as
    # evidence (a forum rumour disagreeing with the official figure does not make the official
    # figure doubtful) - unless the sentence itself says it is uncertain or contested.
    vc = verify.check_sentence(item.text, all_ev, owners_words=words)
    reasons += [r for r in vc.reasons if "傳聞" in r or "個人說法" in r]
    firm = verify.Evidence([x["raw"] for x in lib.by_id.values() if x["grade"] not in ("rumour", "opinion")])
    vd = verify.check_sentence(item.text, firm, owners_words=words)
    if not _UNSURE_TEXT_RE.search(item.text):
        reasons += [r for r in vd.reasons if "說法不一致" in r]
    review += va.review_reasons + [r for r in vc.review_reasons + vd.review_reasons if r not in va.review_reasons]

    # 5. kinds of claim
    s = verify.norm(item.text)
    for w in owners_words:
        s = s.replace(verify.norm(w), " ")
    for m in _COMPARE_RE.finditer(s):
        if verify.squash(m.group(0)) not in quoted_blob:
            reasons.append(f"比較說法「{m.group(0)}」引文裡沒有")
    if _CAUSE_RE.search(s) and not _CAUSE_RE.search(" ".join(e["text"] for e in excerpts)):
        reasons.append(f"說了原因（「{_CAUSE_RE.search(s).group(0)}」），引文沒有講原因")
    if _DECIDED_RE.search(s):
        around = " ".join(lib.sentence_around(src, cite["quote"]) for src, cite in valid)
        if _PENDING_RE.search(around) and not _DECIDED_RE.search(around):
            reasons.append(f"寫成「{_DECIDED_RE.search(s).group(0)}」，原文還是「{_PENDING_RE.search(around).group(0)}」")
    for q in _QUOTED_RE.findall(item.text):
        if verify.squash(q) not in quoted_blob and not any(verify.squash(q) in verify.squash(w) for w in owners_words):
            reasons.append(f"引號裡的「{q[:20]}」原文沒有這樣說")
    for m in _AUTH_RE.finditer(s):
        if verify.squash(m.group(0)) not in lib.owner_text:
            reasons.append(f"「{m.group(0)}」這種授權或合作的說法，只能來自帳號主人自己的資料")
    if _RECEIVES_RE.search(s) or any(a.kind == "money" for a in verify.atoms(s)):
        post = verify.squash(post_text or item.text)
        for src, cite in valid:
            around = lib.sentence_around(src, cite["quote"])
            for cond in _CONDITION_RE.findall(around):
                key = verify.squash(cond)[:4]
                if len(key) >= 2 and key not in verify.squash(cite["quote"]) and key not in post:
                    reasons.append(f"原文有條件「{cond.strip()}」，引文和貼文都沒寫")
                    break
    if item.type == UNCERTAIN and not review:
        review.append("撰寫者標為不確定的內容，要你看過")       # the writer's own doubt is never dropped
    status = BLOCKED if reasons else REVIEW if review else SUPPORTED
    return Result(item.part, item.text, item.type, status, list(dict.fromkeys(reasons)), list(dict.fromkeys(review)),
                  citations, True)


def check_answer(answer: dict, sources: list[dict], *, owners_words: Optional[list[str]] = None) -> dict:
    """{'items': [...], 'status': supported|review|blocked, 'has_facts', 'blocked', 'review'}."""
    lib = Library(sources)
    title, text = assemble(answer)
    post = f"{title}\n{text}"
    results = [check_item(i, lib, post_text=post, owners_words=owners_words) for i in items_of(answer)]
    statuses = {r.status for r in results}
    status = BLOCKED if BLOCKED in statuses else REVIEW if REVIEW in statuses else SUPPORTED
    return {"items": [r.as_dict() for r in results], "status": status,
            "has_facts": any(r.factual or (r.type in (FACT, UNCERTAIN) and r.part != "hashtag" and r.citations)
                             for r in results),
            "blocked": [r.text for r in results if r.status == BLOCKED],
            "review": [r.text for r in results if r.status == REVIEW],
            "reasons": {r.text: r.reasons for r in results if r.status == BLOCKED},
            "review_reasons": {r.text: r.review_reasons for r in results if r.status == REVIEW}}
