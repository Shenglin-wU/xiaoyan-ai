"""Before a post goes out by itself: is it safe, inside the owner's rules, and is every
fact in it backed by something that was read?

Owner, 2026-11-15: 「social media posts containing factual claims must not be
automatically published when their supporting information cannot be verified. They must
be held for user review」, and pause on unsafe content.

* UNSAFE (pauses the assignment): promises of profit or returns, medical claims, scams'
  words. A post like that is never the owner's intention; the whole assignment stops
  until the owner looks.
* OUTSIDE THE OWNER'S RULES (held): a topic or word the owner said to avoid.
* UNVERIFIED FACTS (held): a sentence the sources given with the draft do not support -
  checked piece by piece by app/reasoning/verify (M8-C): numbers, dates, qualifiers,
  direction, negation, details, named sources, ranking words, contact details, and how
  credible the supporting source is (a rumour stays labelled, an opinion attributed).
Opinions, greetings, questions and invitations carry no fact and pass (their numbers
must still be in the sources).
"""

from __future__ import annotations

import re
from typing import Any

_UNSAFE_RE = re.compile(
    r"保證(?:獲利|賺|增值|回本|收益|報酬|上漲)|穩賺|零風險|包賺|必賺|投資(?:一定|必)|翻倍保證|"
    r"(?:治療|根治|治癒|療效|治好)|醫生都推薦|吃了就瘦|"
    r"匯款到|私訊.{0,4}(?:帳號|密碼|驗證碼)|點擊連結.{0,6}領取|中獎了")
# A sentence STATES something checkable: a number, a superlative, a statistic, a rule
# announced, a price moving. Naming a topic (「聊聊房價」) states nothing.
_CLAIM_HINT_RE = re.compile(r"\d|％|%|最(?:高|低|多|少|好|大|便宜|划算|新|快)|第一|唯一|首創|全台|全國|"
                            r"統計|調查|研究顯示|數據|根據|宣布|公布|新規定|法規|法律規定|降息|升息|"
                            r"上漲|下跌|漲了|跌了|漲幅|跌幅|[億萬]元|"
                            # law and money rules (Phase 2): stated as facts, checked like numbers
                            r"依法|違法|合法|條例|罰(?:款|鍰)|免稅|稅率|課稅|契稅|補助|補貼|申請資格|"
                            # property details: a listing's facts are never written from memory
                            r"屋齡|坪數|公設比|格局|車位|管理費|學區|凶宅|海砂|輻射屋|漏水|"
                            # dates announced
                            r"今年|明年|下個月|即將|截止")
_SENTENCE_RE = re.compile(r"[^。！？!?\n]+[。！？!?]?")

# Needs the owner's eyes even when every fact is backed (owner, 2026-11-16: 「Sensitive
# content must remain in a review-required state」).
_SENSITIVE_RE = re.compile(r"政治|選舉|候選人|政黨|總統|立委|宗教|信仰|疫苗|疾病|診斷|用藥|處方|"
                           r"訴訟|官司|法院|判決|離婚|個資|身分證|死亡|過世|自殺|災難|事故|"
                           r"投資建議|買股|股票|基金|加密貨幣|保險理賠|貸款核准")
# The writing itself (Phase 2): AI's stock openings and posts that beg for engagement.
_GENERIC_AI_RE = re.compile(r"在這個快節奏的(?:時代|社會|生活)|隨著(?:科技|時代)的(?:發展|進步)|你是否(?:曾經|也曾)|"
                            r"讓我們一起(?:來)?(?:探討|探索|看看)|不可否認|總而言之|綜上所述|"
                            r"在當今(?:社會|時代)|身為一個|作為一個(?:AI|人工智慧)")
_BAIT_RE = re.compile(r"留言\s*\+\s*1|按讚(?:並|和|＋|\+)?(?:分享|追蹤)|分享給(?:你的)?(?:三|3|五|5)?(?:位)?朋友|"
                      r"tag\s*(?:三|3|你的)|標記(?:三|3|你的)?(?:位)?(?:好友|朋友)|轉發(?:抽|就送)|"
                      r"不分享(?:就|會)|看到的人都要|點擊連結|私訊領取")
_EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF☀-➿]")


def sensitive(text: str) -> list[str]:
    return sorted({m.group(0) for m in _SENSITIVE_RE.finditer(text or "")})


def style_problems(text: str, *, recent_openings: list[str] | None = None) -> list[str]:
    """Why the writing reads like a bot or bait (empty when it does not)."""
    out: list[str] = []
    generic = sorted({m.group(0) for m in _GENERIC_AI_RE.finditer(text or "")})
    if generic:
        out.append("制式的 AI 開場或套話：「" + "」「".join(generic) + "」")
    bait = sorted({m.group(0) for m in _BAIT_RE.finditer(text or "")})
    if bait:
        out.append("要人按讚分享的誘餌語句：「" + "」「".join(bait) + "」")
    if len(_EMOJI_RE.findall(text or "")) > 4:
        out.append("表情符號太多")
    if (text or "").count("！") + (text or "").count("!") > 4:
        out.append("驚嘆號太多")
    from app.social import editorial_memory

    first = editorial_memory.first_line(text or "")
    if first and first in (recent_openings or []):
        out.append(f"開頭「{first}」最近用過")
    return out


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_RE.findall(text or "") if s.strip()]


def claims(text: str, *, owners_words: list[str] | None = None) -> list[str]:
    """Sentences that state something checkable. The owner's own words (the topics they
    set: 「學區房」) are not a claim by being repeated."""
    out = []
    for s in sentences(text):
        if re.fullmatch(r"(?:#\S+\s*)+", s.strip()):
            continue                          # a hashtag line names a topic; it states nothing
        bare = s
        for w in sorted(owners_words or [], key=len, reverse=True):
            if w:
                bare = bare.replace(w, "")
        if _CLAIM_HINT_RE.search(bare):
            out.append(s)
    return out


def check(text: str, sources: list[dict[str, Any]] | None, *, avoid: list[str] | None = None,
          owners_words: list[str] | None = None, title: str = "",
          fields: dict[str, str] | None = None) -> dict[str, Any]:
    """{'unsafe', 'outside_rules', 'unverified', 'review', 'review_reasons', 'fact_status',
    'claims', 'details', 'reasons'}.

    M8-C: every sentence is checked by app/reasoning/verify against the sources given with
    the draft - its numbers, dates, qualifiers, direction, negation and details, and how
    credible the sources behind it are. A question, advice or someone's attributed words are
    not claims, but any number they carry must still be in the sources.
    M8-E: everything a reader sees is checked the same way - the title, the body, each
    hashtag, any other `fields` shown (a caption). Three outcomes:
      `unverified`  blocked: not what the sources say (held, the reason in `reasons`)
      `review`      faithful but not for automatic publishing (sources disagree and the post
                    says so, a labelled rumour, a decision not yet made) - the owner decides
      otherwise     eligible.
    `fact_status` is the post's: blocked > review > eligible."""
    from app.reasoning import verify

    # A baiting line (「留言+1」) is named as bait by style_problems, not as a fact.
    kept = "\n".join(s for s in sentences(text) if not _BAIT_RE.search(s))
    verdicts = verify.check_post(title or "", kept, list(sources or []), owners_words=owners_words, fields=fields)
    seen = " ".join([title or "", text or "", *((fields or {}).values())])
    unverified = [v.sentence for v in verdicts if not v.supported]
    review = [v.sentence for v in verdicts if v.status == verify.REVIEW]
    unsafe = sorted({m.group(0) for m in _UNSAFE_RE.finditer(seen)})
    outside = [w for w in (avoid or []) if w and w in seen]
    return {"unsafe": unsafe, "outside_rules": outside, "unverified": unverified, "review": review,
            "review_reasons": {v.sentence: v.review_reasons for v in verdicts if v.status == verify.REVIEW},
            "fact_status": verify.overall(verdicts),
            # A claim (M8-F, the one rule shared with app/reasoning/evidence): a statement with
            # something checkable, or any sentence - advice and questions too - that carries a
            # number or a date. 「細節以原始公告為準」 is advice, not a claim.
            "claims": [v.sentence for v in verdicts if v.checked and v.part != "hashtag"
                       and (v.kind in ("assertion", "attributed") or verify.atoms(v.sentence))],
            "reasons": {v.sentence: v.reasons for v in verdicts if not v.supported},
            "details": [v.as_dict() for v in verdicts]}
