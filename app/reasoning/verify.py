"""Is each sentence supported by the evidence given with it? (M8-C) - rules, no model.

The model that wrote a text never vouches for it: every sentence is checked here against
the sources themselves.

A sentence is first read for what it IS:
  question / advice / opinion   states nothing to check - but any number or date it carries
                                (「你家有沒有超過330度？」) must still be in the sources
  attributed                    someone said it (「專家建議」「網紅表示」) - the saying must be
                                in the sources; it is kept as what that person said
  assertion                     a claim: checked in full
Then the pieces that make a claim true or false:
  numbers, amounts, percentages, dates   each must be in a source, read in any usual way
                                (5,000元 = 五千元 = 0.5萬元; 3% = 百分之三; 12月1日 = 12/1 =
                                十二月一日); units must agree
  qualifiers                    最高 / 以下 / 至少 / 約 / 平均 the source puts on a number must
                                be kept, and none the source lacks may be added
  direction                     漲 vs 跌, 調高 vs 調降 must not be reversed or invented
  negation                      「不調整」 must not become 「要調整」
  details                       a word the sources never mention (「工業」 for 「住宅」,
                                「單月」) means the claim is not the sources' claim
  named sources                 「根據 X 統計」 needs X in the material
  ranking words                 最便宜 / 第一 / 唯一 / 全台 need the sources to say so
  contact details               web addresses, phone numbers, LINE ids not in the material
Credibility of what supports it (`grade`): official, reliable reporting, secondary
reporting, personal opinion, unverified rumour. A claim backed only by a rumour must keep
saying it is unverified; one backed only by someone's opinion must say who said it; a
number the sources disagree on (2000 vs 3000) is held.
Anything it cannot confirm is `held` with the reason - never passed on hope.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Optional

# ── reading text ──────────────────────────────────────────────────────────────────
_PUNCT_RE = re.compile(r"[\s　，,。．.、；;：:！!？?「」『』（）()【】\[\]《》〈〉\"'“”‘’…—\-~～#＃/／|｜*·]+")
_SENTENCE_RE = re.compile(r"[^。！？!?\n]+[。！？!?]?")
_CLAUSE_SPLIT = re.compile(r"[，,；;：:。！？!?\n]")


def norm(text: str) -> str:
    """NFKC, no zero-width characters, lower case."""
    t = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"[​-‏⁠﻿]", "", t).lower()


def squash(text: str) -> str:
    return _PUNCT_RE.sub("", norm(text))


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_RE.findall(text or "") if s.strip()]


def clauses(text: str) -> list[str]:
    return [c.strip() for c in _CLAUSE_SPLIT.split(text or "") if c.strip()]


# ── atoms: numbers, amounts, percentages, dates ───────────────────────────────────
_ZH = "零〇一二兩三四五六七八九十百千萬億"
_DATE_RES = [
    re.compile(r"(\d{4})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})\s*[日號]?"),
    re.compile(r"(?<![\d.])()(\d{1,2})\s*月\s*(\d{1,2})\s*[日號]"),
    re.compile(r"(?<![\d./])()(\d{1,2})\s*/\s*(\d{1,2})(?![\d/])"),
    re.compile(r"()([一二三四五六七八九十]{1,3})\s*月\s*([一二三四五六七八九十]{1,3})\s*[日號]"),
]
_MONTH_RE = re.compile(r"(?<![\d.])(\d{1,2}|[一二三四五六七八九十]{1,3})\s*月(?!\s*[\d一二三四五六七八九十])(?!份?薪)")
_PERCENT_ZH_RE = re.compile(r"百分之\s*([0-9.]+|[" + _ZH + r"點]+)")
_NUM_RE = re.compile(r"(?<![\d.])(\d[\d,]*(?:\.\d+)?|[" + _ZH + r"]+(?:點[零一二三四五六七八九]+)?)\s*"
                     r"(萬元|億元|元|塊|%|％|成|倍|度|天|台|戶|坪|歲|人|次|週|個月|小時|分鐘|公里|公斤|年|樓|房|廳|衛|座|站|萬|億)?")
_COUNT_UNITS = {"倍", "度", "天", "台", "戶", "坪", "歲", "人", "次", "週", "個月", "小時", "分鐘", "公里", "公斤", "年",
                "樓", "房", "廳", "衛", "座", "站"}
_ITEM_COUNT_RE = re.compile(r"\s*(?:個|種|件|步|招|項|則|大|點|句|篇)")


def _value(run: str) -> Optional[float]:
    run = run.replace(",", "")
    if re.fullmatch(r"\d+(?:\.\d+)?", run):
        return float(run)
    if "點" in run:
        whole, frac = run.split("點", 1)
        w = _value(whole) if whole else 0.0
        digits = "".join(str("零一二三四五六七八九".index(c)) for c in frac if c in "零一二三四五六七八九")
        return None if w is None or not digits else float(f"{int(w)}.{digits}")
    try:
        from app.agent.skills.calculate import _amount_value

        v = _amount_value(run)
        return float(v) if v is not None else None
    except Exception:  # noqa: BLE001
        return None


@dataclass
class Atom:
    kind: str              # date | month | money | percent | count | number
    value: Any
    unit: str = ""
    start: int = 0
    end: int = 0
    raw: str = ""


def atoms(text: str) -> list[Atom]:
    """Every number-like fact in the text, in canonical form, with where it stands."""
    t = norm(text)
    out: list[Atom] = []
    taken = [False] * len(t)

    def free(a: int, b: int) -> bool:
        return not any(taken[a:b])

    def take(a: int, b: int) -> None:
        for k in range(a, b):
            taken[k] = True

    for rx in _DATE_RES:
        for m in rx.finditer(t):
            if not free(m.start(), m.end()):
                continue
            y, mo, d = m.group(1), _value(m.group(2)), _value(m.group(3))
            if mo and d and 1 <= mo <= 12 and 1 <= d <= 31:
                out.append(Atom("date", (int(y) if y else None, int(mo), int(d)), start=m.start(), end=m.end(), raw=m.group(0)))
                take(m.start(), m.end())
    for m in _MONTH_RE.finditer(t):
        if free(m.start(), m.end()):
            mo = _value(m.group(1))
            if mo and 1 <= mo <= 12:
                out.append(Atom("month", int(mo), start=m.start(), end=m.end(), raw=m.group(0)))
                take(m.start(), m.end())
    for m in _PERCENT_ZH_RE.finditer(t):
        if free(m.start(), m.end()):
            v = _value(m.group(1))
            if v is not None:
                out.append(Atom("percent", v, start=m.start(), end=m.end(), raw=m.group(0)))
                take(m.start(), m.end())
    for m in _NUM_RE.finditer(t):
        if not free(m.start(), m.end()):
            continue
        run, unit = m.group(1), m.group(2) or ""
        if not re.search(r"\d", run) and not unit:
            continue                                  # 「一起」「一定」: not a number without a unit
        if not re.search(r"\d", run) and run in ("一", "十") and unit in ("天", "次", "年", "分鐘", "小時", "週"):
            continue                                  # 「花一分鐘」「一天到晚」: a way of speaking, not a figure
        v = _value(run)
        if v is None:
            continue
        if unit in ("萬", "萬元"):
            kind, v, unit = "money", v * 10_000, "元"
        elif unit in ("億", "億元"):
            kind, v, unit = "money", v * 100_000_000, "元"
        elif unit in ("元", "塊"):
            kind, unit = "money", "元"
        elif unit in ("%", "％"):
            kind = "percent"
        elif unit == "成":
            kind, v = "percent", v * 10
        elif unit in _COUNT_UNITS:
            kind = "count"
        else:
            if v.is_integer() and v < 10 and _ITEM_COUNT_RE.match(t, m.end()):
                continue                              # 「3 個重點」: the post's own count
            kind = "number"
        out.append(Atom(kind, v, unit, m.start(), m.end(), m.group(0)))
        take(m.start(), m.end())
    out.sort(key=lambda a: a.start)
    return out


def _same(a: Atom, b: Atom) -> bool:
    if a.kind == "date" and b.kind == "date":
        ya, ma, da = a.value
        yb, mb, db = b.value
        return ma == mb and da == db and (ya is None or yb is None or ya == yb)
    if a.kind == "month" and b.kind in ("month", "date"):
        return a.value == (b.value if b.kind == "month" else b.value[1])
    if a.kind == "number" or b.kind == "number":
        return a.kind not in ("date", "month") and b.kind not in ("date", "month") and abs(float(a.value) - float(b.value)) < 1e-9
    return a.kind == b.kind and abs(float(a.value) - float(b.value)) < 1e-9 and (a.kind != "count" or a.unit == b.unit)


# ── qualifiers, direction, negation around a number ───────────────────────────────
_QUALIFIERS = {
    "upper": r"最高|最多|上限|不超過|以內|至多|頂多|以下",
    "upper_excl": r"未滿|不到|低於|少於",
    "lower": r"至少|最低|最少|起碼|以上|起跳",
    "lower_excl": r"超過|高於|多於",
    "approx": r"約|大約|大概|左右|將近|接近|預估|預計|估計|可能|恐將|恐怕|有望|或將",
    "average": r"平均",
}
_QUALIFIER_WORDS = tuple(w for rx in _QUALIFIERS.values() for w in rx.split("|"))
_LABEL_PHRASES_RE = re.compile(r"未經證實|尚未證實|未證實|沒有證實|"
                               r"(?:官方|市府|政府|當局|公司|業者|相關單位)?(?:尚未|未|還沒(?:有)?)(?:證實|回應|確認|說明)")
_UP = re.compile(r"漲|調高|增加|上升|提高|加碼|上調|增為|多了")
_DOWN = re.compile(r"跌|調降|減少|下降|降低|下調|降價|少了|縮減")
_NEG = re.compile(r"(?<![不])(?:不(?!過|論|管|只|但|少|錯|同|久|斷|妨|用說)|沒有|沒|未(?!來)|無(?:法|須)?|免|並非|非)")


_CLAUSE_END = "，,；;：:。！？!?\n"
_SENT_END = "。！？!?\n"


def _bounds(text: str, a: Atom, ends: str) -> tuple[int, int]:
    lo = max((text.rfind(ch, 0, a.start) for ch in ends), default=-1) + 1
    hi = min((p for p in (text.find(ch, a.end) for ch in ends) if p >= 0), default=len(text))
    return lo, hi


def _around(text: str, a: Atom, before: int = 8, after: int = 4) -> str:
    """Words next to the number, never across a comma or a full stop."""
    lo, hi = _bounds(text, a, _CLAUSE_END)
    return text[max(lo, a.start - before):a.start] + text[a.end:min(hi, a.end + after)]


def _qualifiers(text: str, a: Atom) -> set[str]:
    ctx = _around(text, a)
    return {k for k, rx in _QUALIFIERS.items() if re.search(rx, ctx)}


def _direction(text: str, a: Atom) -> str:
    ctx = _around(text, a, 10, 6)
    up, down = bool(_UP.search(ctx)), bool(_DOWN.search(ctx))
    return "up" if up and not down else "down" if down and not up else ""


def _polarity_window(text: str, a: Atom, all_atoms: list[Atom]) -> str:
    """What is said about the number: from the start of its clause to the next number or
    the end of the sentence (「…330度以下，電價是不會調整的」 keeps its 「不會」)."""
    lo, _ = _bounds(text, a, _CLAUSE_END)
    _, sent_hi = _bounds(text, a, _SENT_END)
    nxt = min((b.start for b in all_atoms if b.start > a.start), default=sent_hi)
    return _LABEL_PHRASES_RE.sub("", text[lo:min(nxt, sent_hi)])


def _negated(window: str) -> bool:
    return bool(_NEG.search(window))


# ── credibility ───────────────────────────────────────────────────────────────────
GRADES = {"official": "官方一手資料", "reliable": "可靠報導", "secondary": "轉述報導", "opinion": "個人意見",
          "rumour": "未證實傳聞", "owner": "主人提供的資料"}
_RUMOUR_RE = re.compile(r"據傳|網傳|爆料|傳聞|謠言|未經證實|尚未證實|未證實|官方(?:尚未|未)(?:證實|回應|確認)|網友")
_OPINION_RE = re.compile(r"網紅|部落客|有人(?:在|說)|名嘴|(?:影片|直播|貼文)中(?:表示|說)|預言|個人(?:認為|看法)")
_SECONDARY_RE = re.compile(r"據(?:.{0,8})報導|引述|轉述|外媒|轉載")
UNVERIFIED_LABEL_RE = re.compile(r"未證實|尚未證實|沒有證實|未經證實|還沒(?:有)?(?:證實|確認)|傳聞|網傳|據傳|爆料|謠言|不確定|有待證實")
_UNSURE_FRAME_RE = re.compile(
    r"(?:網路上|網上|社群上|坊間)?(?:有|出現)?(?:一則|一些)?"
    r"(?:未經證實|尚未證實|未證實|還沒(?:有)?證實|有待證實)?的?"
    r"(?:傳聞|消息|說法|謠言)(?:說|指出|稱|表示)?|網傳|據傳|目前未證實|目前尚未證實|真假未明")
_SOURCE_FRAME_RE = re.compile(r"(?:兩|二|三|幾|一|另一|另|其中一|各)?(?:則|篇|家|個|份)?(?:報導|新聞|媒體|消息|來源|資料|說法|版本)"
                              r"(?:說法)?(?:說|指出|寫|表示|稱|提到|都說)?|(?:一|另一|另)則(?:說|寫|指出)|說法不(?:一|同)|"
                              r"不一致|有出入")
ATTRIBUTION_RE = re.compile(r"(?:表示|說|認為|預言|預估|指出|建議|提醒|宣稱|聲稱|分享|爆料|透露)")


def grade(source: dict) -> str:
    rel = str(source.get("reliability") or "")
    text = f"{source.get('title') or ''} {source.get('text') or ''}"
    if rel in ("lead", "low_quality"):
        return "rumour"
    if not rel:
        return "owner"
    if _RUMOUR_RE.search(text):
        return "rumour"
    if _OPINION_RE.search(text):
        return "opinion"
    if rel == "official":
        return "official"
    if _SECONDARY_RE.search(text):
        return "secondary"
    return "reliable"


def _clause_grade(source: dict, clause: str) -> str:
    """The grade of one clause of a source: a reliable outlet quoting a rumour is a rumour."""
    g = grade(source)
    if g in ("rumour", "owner"):
        return g
    if _RUMOUR_RE.search(clause):
        return "rumour"
    if _OPINION_RE.search(clause):
        return "opinion"
    return g


# ── what a sentence is ────────────────────────────────────────────────────────────
_QUESTION_RE = re.compile(r"[？?]\s*$|(?:嗎|呢)[。！!]?\s*$")
_ADVICE_RE = re.compile(r"以(?:原始|官方|正式|最新)?(?:公告|公布|資料|規定|說明)為準|僅供參考|詳情(?:請)?(?:見|參考|洽|以)|"
                        r"^(?:大家|你|您|各位|建議(?:您|你|大家)?|記得|不妨|可以|先|趕快|趁現在|別忘了|一定要|試試|最好)"
                        # 請 asking the reader to do something (M8-E: 「請符合條件的長者…注意相關規定」);
                        # 請領 / 請款 / 請假 / 請問 are not this
                        r"|^請(?:大家|您|你|民眾|各位|讀者|家長|符合|有需要|記得|留意|注意|把握|提早|多加|務必|盡早|儘早|事先|先|把|在出門|出門)"
                        # 「等正式公告再確認」: wait for X, then do Y - telling the reader what to do
                        r"|^(?:先)?等(?:到)?[^，,。]{1,10}(?:再|後再)(?:確認|決定|申請|辦理|行動|安排|出門|看看)"
                        r"|(?:可以|不妨|記得|建議)(?:先|順便|一起|幫|協助|試著|看看|算算|翻翻|檢查|查看|確認|留意|注意|打|撥|聯絡|來|找|私訊)")
_OPINION_SELF_RE = re.compile(r"我(?:們)?(?:覺得|認為|相信|推薦)|個人(?:覺得|認為)|感覺|看起來|似乎|也許|或許|說不定")
_SPEAKER_RE = re.compile(r"(專家|網紅|網友|業者|部落客|粉專|媒體|分析師|學者|醫師|官方|經濟部|能源署|政府|氣象署|台電|市府|縣府|"
                         r"內政部|勞動部|交通部|財政部|衛福部|主管機關|有人)"
                         r"[^，。]{0,10}(?:表示|說|認為|指出|建議|預言|預估|爆料|提醒|分享|透露)")
_EMPHASIS_RE = re.compile(r"最(?:大|主要|重要|值得注意|特別|明顯)的(?:不同|改變|差別|重點|特色|好處|變化|地方|是)")
_RANKING_RE = re.compile(r"最便宜|最划算|最低價|最高價|第一名|全台第一|全國第一|唯一|首創|首次|史上|冠軍|最多人|全台|全國")
_NAMED_SOURCE_RE = re.compile(r"根據([^，。、]{2,14}?)(?:的)?(?:最新)?(?:統計|調查|資料|報告|報導|公告|研究|數據)|"
                              r"([^，。、]{2,10}?)(?:的)?(?:統計|調查|研究)(?:顯示|指出|發現)")
_CLAIM_WORD_RE = re.compile(r"統計|調查|研究顯示|數據|根據|宣布|公布|公告|規定|法規|條例|依法|違法|合法|罰(?:款|鍰)|免稅|稅率|"
                            r"補助|補貼|申請資格|截止|生效|實施|上路|屋齡|坪數|公設比|格局|車位|管理費|學區|凶宅|海砂|輻射屋|漏水|"
                            r"漲|跌|調高|調降|增加|減少")
_CONTACT_RES = [(re.compile(r"https?://\S+|www\.\S+", re.I), "網址"),
                (re.compile(r"(?<!\d)0\d{1,3}[- ]?\d{3,4}[- ]?\d{3,4}(?!\d)"), "電話"),
                (re.compile(r"(?:line|賴)\s*(?:id)?\s*[:：]?\s*@?[a-z0-9_.-]{3,}|@[a-z0-9_.]{4,}", re.I), "LINE 或帳號")]


_OFFICIAL_SPEAKERS = ("官方", "經濟部", "能源署", "政府", "氣象署", "台電", "市府", "縣府", "內政部", "勞動部", "交通部",
                      "財政部", "衛福部", "主管機關")


def official_speaker(sentence: str) -> bool:
    """「經濟部表示…」 reports an official statement; 「網紅表示…」 a person's opinion."""
    m = _SPEAKER_RE.search(norm(sentence))
    return bool(m) and any(w in m.group(1) for w in _OFFICIAL_SPEAKERS)


def kind_of(sentence: str) -> str:
    s = norm(sentence).strip()
    if _QUESTION_RE.search(s):
        return "question"
    if _SPEAKER_RE.search(s):
        return "attributed"
    if _OPINION_SELF_RE.search(s):
        return "opinion"
    if _ADVICE_RE.search(re.sub(r"^[^，,]{0,6}[，,]", "", s)) or _ADVICE_RE.search(s):
        return "advice"
    return "assertion"


KIND_ZH = {"question": "問句", "advice": "建議", "opinion": "意見", "attributed": "轉述某人的說法", "assertion": "事實陳述"}


# ── details the sources never mention ─────────────────────────────────────────────
_STOP = set("的了是在會要就也都很還被把讓給與和及或而且但嗎呢吧喔囉啦呀耶哦唷這那此其個些你我他她它們您將已經正著過再又更才只並使得對於從向為因所以如果不過然後之一及等呀哈嗯欸")
GENERIC = ("大家", "家裡", "這次", "現在", "目前", "不過", "如果", "因為", "所以", "只要", "就是", "其實", "真的", "可以", "一下",
           "一起", "我們", "你們", "自己", "今天", "最近", "之後", "以前", "以後", "時候", "方式", "情況", "部分", "東西",
           "事情", "朋友", "讀者", "家人", "記得", "趕快", "一定", "順便", "看看", "試試", "知道", "了解", "注意", "留意",
           "分享", "歡迎", "留言", "心得", "經驗", "方法", "重點", "提醒", "接下來", "另外", "同時", "也就是", "換句話說",
           "簡單來說", "總之", "例如", "比如", "像是", "準備", "需要", "應該", "可能", "已經", "正式", "最新", "相關",
           "影響", "這個", "那個", "一些", "有些", "許多", "很多", "不少", "大部分", "其中", "包括", "以及", "還有",
           "開始", "之前", "目前為止", "內容", "資訊", "消息", "新聞", "公告的", "公布的", "這篇", "本文", "貼文",
           "小編", "各位", "您好", "哈囉", "喔", "囉", "唷", "啦", "拿到", "領到", "得到", "獲得", "領取", "能夠",
           "所謂", "也就是說", "這一次", "這波", "這項", "這筆", "這裡", "那裡", "附近", "走到", "走路", "步行", "一共", "共有", "總共", "合計")
SYNONYMS = [("實施", "上路", "生效", "開始", "啟用", "施行"), ("公布", "公告", "宣布", "發布", "發佈"),
            ("不受影響", "不調整", "不變", "維持", "不漲"), ("截止", "結束", "到期", "截止日"),
            ("申請", "登記", "辦理"), ("家庭", "家戶", "住戶", "用戶", "家裡"), ("電費", "電價", "電費單", "帳單"),
            ("新版", "新的", "新制", "新格式", "改版"), ("檢附", "附上", "準備"), ("分項列出", "分開列", "拆開列")]


def _covered_mask(claim: str, blob: str) -> list[bool]:
    """Characters of the claim that sit inside a 2+ character piece found in the sources."""
    mask = [False] * len(claim)
    i = 0
    while i < len(claim):
        hit = 0
        for size in range(min(16, len(claim) - i), 1, -1):
            if claim[i:i + size] in blob:
                hit = size
                break
        for k in range(i, i + hit):
            mask[k] = True
        i += max(hit - 1, 1) if hit else 1
    return mask


def novel_details(sentence: str, blob: str) -> list[str]:
    """Runs of 2+ content characters the sources never use (generic wording and words
    with a synonym in the sources excepted).

    M8-E: a gap - a number or date already checked as a number and blanked, or plain
    spacing - SEPARATES the words on its two sides. Squashing first had joined them:
    「自12月8日起」 became the 「word」 自起 and 「名額共2萬名」 became 共名, neither in any
    source, and four correct M8-D sentences were held for them."""
    runs: list[str] = []
    for piece in re.split(r"\s+", re.sub(r"[\d.%％]+", " ", norm(sentence))):
        c = squash(piece)
        if not c:
            continue
        # How sure the sentence is (「網路上有未證實的傳聞說…」) is not a detail about the world:
        # the credibility check decides whether that label is needed. Who said it is NOT
        # stripped here - a named expert the sources never mention is still an invented detail.
        c = _UNSURE_FRAME_RE.sub(lambda m: " " * len(m.group(0)), c)
        # Words about the sources themselves (「兩則報導說法不同」「另一則說」) describe where a
        # claim comes from, not the world; a NAMED source is still checked (_NAMED_SOURCE_RE).
        c = _SOURCE_FRAME_RE.sub(lambda m: " " * len(m.group(0)), c)
        for w in sorted(GENERIC, key=len, reverse=True):
            c = c.replace(w, " " * len(w))
        for group in SYNONYMS:
            if any(g in blob for g in group):
                for w in sorted(group, key=len, reverse=True):
                    c = c.replace(w, " " * len(w))
        mask = _covered_mask(c, blob)
        cur = ""
        for ch, ok in zip(c, mask):
            if ok or ch == " " or ch in _STOP or not (ch.isalnum()):
                if len(cur) >= 2:
                    runs.append(cur)
                cur = ""
            else:
                cur += ch
        if len(cur) >= 2:
            runs.append(cur)
    return runs


# ── the shape of a post, not its claims (M8-E) ────────────────────────────────────
# A list marker at the start of a line (「1.」「(2)」「三、」「①」「・」) numbers the post's own
# points; it is not a figure that needs a source. 「1.5%」 is a number, not a marker.
_LIST_MARK_RE = re.compile(r"^\s*(?:[(（]?\d{1,2}\s*[)）.．、](?!\d)|[①-⑳]|[一二三四五六七八九十]{1,2}\s*[、．](?!\d)|[-•・*‧▪►]\s)\s*")
# A heading before a colon (「申請資格：」「名額與期限：」) names the KIND of information that
# follows. Only these field names are read as structure; anything else in a heading (「全面免費：」)
# is still a claim and still checked.
_FIELD_NAMES = ("注意事項", "申請資格", "申請條件", "申請方式", "申請期限", "資格", "條件", "對象", "額度", "金額", "費用",
                "價格", "名額", "期限", "期間", "日期", "時間", "地點", "地址", "方式", "方法", "流程", "步驟", "內容",
                "重點", "說明", "備註", "項目", "規定", "辦法", "範圍", "細節", "資訊", "與", "和", "及", "、")
_HEADING_RE = re.compile(r"^([^\d，,。；;：:！？!?]{2,10})[：:]")


def _without_list_mark(sentence: str) -> str:
    return _LIST_MARK_RE.sub("", sentence or "", count=1)


def _heading_rest(label: str) -> str:
    """What a heading says beyond naming its field (empty for 「申請資格」「名額與期限」)."""
    rest = norm(label)
    for w in sorted(_FIELD_NAMES, key=len, reverse=True):
        rest = rest.replace(w, " ")
    return rest.strip()


# ── what is faithful but must still be seen by the owner (M8-E) ────────────────────
# Faithful to its sources yet not for automatic publishing: a disagreement between sources
# described as such, a rumour labelled as one, a decision not yet made written with its
# uncertainty. The owner decides; nothing here is blocked for it.
_DISAGREE_RE = re.compile(r"說法不(?:一|同)|不一致|有出入|(?:不同|兩種|兩個)的?(?:說法|版本|數字)|數字不(?:同|一)|"
                          r"另(?:有|一)(?:則|篇|家|個)?(?:消息|報導|說法|來源|媒體)|分別(?:寫|是|為|說|報導)|也有(?:報導|消息|媒體)")
_RUMOUR_WORDS_RE = re.compile(r"傳聞|網傳|據傳|爆料|謠言|未證實|尚未證實|未經證實|有待證實|還沒(?:有)?證實")
_PENDING_RE = re.compile(r"草案|研議|研擬|(?:尚未|還沒(?:有)?|未)(?:定案|拍板|三讀|通過|確定)|討論中|仍待|"
                         r"待(?:立法院|議會)?審(?:議|查)?")


# ── the check ─────────────────────────────────────────────────────────────────────
ELIGIBLE, REVIEW, BLOCKED = "eligible", "review", "blocked"
STATUS_ZH = {ELIGIBLE: "可自動發布", REVIEW: "內容忠實，但要你看過", BLOCKED: "擋下"}


@dataclass
class Verdict:
    """`supported`: faithful to the sources (eligible or review). `status` (M8-E) separates
    what may go out by itself from what is faithful but needs the owner, and from what is
    blocked. `reasons` are why it is blocked; `review_reasons` why it needs the owner."""
    sentence: str
    kind: str
    supported: bool
    reasons: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    grades: list[str] = field(default_factory=list)
    checked: bool = True
    review_reasons: list[str] = field(default_factory=list)
    part: str = "text"                     # text | title | hashtag | another field shown to readers

    @property
    def status(self) -> str:
        return BLOCKED if not self.supported else REVIEW if self.review_reasons else ELIGIBLE

    def as_dict(self) -> dict:
        return {"sentence": self.sentence, "kind": self.kind, "kind_zh": KIND_ZH.get(self.kind, self.kind),
                "supported": self.supported, "status": self.status, "status_zh": STATUS_ZH[self.status],
                "reasons": self.reasons, "review_reasons": self.review_reasons, "part": self.part,
                "sources": self.sources, "grades": [GRADES.get(g, g) for g in self.grades], "checked": self.checked}


class Evidence:
    """The sources a text may rely on, read once."""

    def __init__(self, sources: list[dict[str, Any]]):
        self.sources = []
        for n, s in enumerate(sources or []):
            text = f"{s.get('title') or ''}：{s.get('text') or ''}" if s.get("title") else str(s.get("text") or "")
            sid = str(s.get("id") or s.get("ref") or f"S{n + 1}")
            self.sources.append({"id": sid, "text": norm(text), "grade": grade(s), "publisher": norm(str(s.get("publisher") or "")),
                                 "raw": s, "atoms": atoms(text), "clauses": clauses(norm(text))})
        self.blob = squash(" ".join(x["text"] + " " + x["publisher"] for x in self.sources))
        # Contact details may come only from the owner's own material - never from a page,
        # a feed or a document read from outside (that is how planted contact details travel).
        self.contacts = " ".join(x["text"] for x in self.sources if x["grade"] == "owner")

    def occurrences(self, a: Atom) -> list[tuple[dict, Atom]]:
        return [(s, b) for s in self.sources for b in s["atoms"] if _same(a, b)]


def _check_atom(sentence_n: str, a: Atom, ev: Evidence, reasons: list[str], used: dict[str, str], *,
                kind: str = "assertion", claim_atoms: Optional[list[Atom]] = None) -> None:
    occ = ev.occurrences(a)
    label = a.raw.strip() or str(a.value)
    if not occ:
        reasons.append(f"「{label}」在資料裡找不到")
        return
    if kind in ("question", "advice", "opinion"):
        # States nothing about the number - it only has to be a number the sources hold.
        s, b = occ[0]
        used[s["id"]] = _clause_grade(s["raw"], s["text"])
        return
    cq = _qualifiers(sentence_n, a)
    cd = _direction(sentence_n, a)
    cn = _negated(_polarity_window(sentence_n, a, claim_atoms or [a]))
    bounds = {"upper", "upper_excl", "lower", "lower_excl", "average"}
    problems: list[str] = []
    for s, b in occ:
        sq = _qualifiers(s["text"], b)
        if (sq & bounds) - cq:
            words = [w for k in sorted((sq & bounds) - cq) for w in re.findall(_QUALIFIERS[k], _around(s["text"], b))]
            problems.append(f"資料在「{label}」加了「{'、'.join(dict.fromkeys(words)) or '限定'}」，這句少了這個限定")
            continue
        if (cq & bounds) - sq:
            problems.append(f"「{label}」前後多了資料沒有的限定")
            continue
        if "approx" in sq and "approx" not in cq:
            problems.append(f"資料說「{label}」是大約、預估或可能，這句寫成確定的")
            continue
        sd = _direction(s["text"], b)
        if cd and sd and cd != sd:
            problems.append(f"「{label}」漲跌方向和資料相反")
            continue
        if cd and not sd and not any(re.search(_UP.pattern if cd == "up" else _DOWN.pattern, c) for c in s["clauses"]
                                     if label.strip() and squash(label) in squash(c)):
            problems.append(f"資料沒有說「{label}」是{'增加' if cd == 'up' else '減少'}")
            continue
        if cn != _negated(_polarity_window(s["text"], b, s["atoms"])):
            problems.append(f"「{label}」那一句的肯定／否定和資料相反")
            continue
        used[s["id"]] = _clause_grade(s["raw"], next((c for c in s["clauses"] if squash(label) in squash(c)), s["text"]))
        return
    reasons.append(problems[0] if problems else f"「{label}」和資料對不上")


def _conflicts(a: Atom, sentence_n: str, ev: Evidence) -> Optional[tuple[str, Atom]]:
    """Another source gives a different value of the same kind for what reads like the same
    thing: (the reason, the other value)."""
    if a.kind not in ("money", "percent", "count"):
        return None
    mine = set(re.sub(r"[\d.]", "", squash(_around(sentence_n, a, 10, 2))))
    # M8-E: only values from DIFFERENT sources can disagree. One source that gives both (「由
    # 5.17%調整為5.27%」, a fee and a salary) is describing two things, not contradicting
    # itself - that had made a faithful 「from X to Y」 sentence a conflict.
    backing = [s for s in ev.sources if any(_same(a, x) for x in s["atoms"])]

    def ctx_of(text: str, x: Atom) -> set:
        return set(re.sub(r"[\d.]", "", squash(_around(text, x, 10, 2)))) - _STOP

    def overlap(c1: set, c2: set) -> float:
        return len(c1 & c2) / len(c1) if c1 and c2 else 0.0

    def lead_in(text: str, x: Atom) -> str:
        """The words right before the number (「調整為」 vs 「起由」) - what it is the value of."""
        lo, _ = _bounds(text, x, _CLAUSE_END)
        return squash(re.sub(r"[\d.%％]", "", text[max(lo, x.start - 6):x.start]))[-3:]

    def same_lead(p: str, q: str) -> int:
        n = 0
        while n < min(len(p), len(q)) and p[-1 - n] == q[-1 - n]:
            n += 1
        return n

    best: Optional[tuple[float, Atom]] = None
    for s in ev.sources:
        if s in backing:
            continue
        for b in s["atoms"]:
            if b.kind != a.kind or (a.kind == "count" and a.unit != b.unit) or _same(a, b):
                continue
            if any(_same(b, x) for t in backing for x in t["atoms"]):
                continue
            ctx = ctx_of(s["text"], b)
            score = overlap(ctx, mine)
            lead = lead_in(s["text"], b)
            if len(ctx) < 2 or (score < 0.5 and same_lead(lead_in(sentence_n, a), lead) < 2):
                continue
            # The same slot: in the sources that give the sentence's value, the value read
            # most like this one must BE the sentence's value - 「由5.17%調整為5.27%」 against
            # 「調整為5.37%」 puts 5.37 against 5.27, never against the old rate 5.17.
            rivals = [((same_lead(lead, lead_in(t["text"], x)), overlap(ctx, ctx_of(t["text"], x))), x)
                      for t in backing for x in t["atoms"]
                      if x.kind == a.kind and (a.kind != "count" or x.unit == a.unit)]
            top = max(rivals, key=lambda r: r[0], default=None)
            if top is not None and not _same(top[1], a):
                continue
            if best is None or score > best[0]:
                best = (score, b)
    if best:
        return f"資料之間說法不一致：另一則寫「{best[1].raw.strip()}」", best[1]
    return None


# ── claims without a number (M8-E) ─────────────────────────────────────────────────
# A plan or an open question in the source (「明年預計擴大辦理」「研議中」) written as settled.
_HEDGE_RE = re.compile(_QUALIFIERS["approx"] + r"|計畫|規劃|研議|研擬|草案|有望|傾向|考慮|評估|擬")
# Who it applies to, said wider than the source says it (「本市長輩都可以申請」 when only those
# 65 and over who have lived here a year can) - kept to words that widen a group.
_SCOPE_RE = re.compile(r"(?:都|皆|均|全都)(?:可以|可|能|會)(?:申請|領|請領|參加|使用|享有|享|免費|獲得|拿到|適用)|"
                       r"人人|所有人|全部的人|每個人都|一律|不限(?:資格|年齡|身分|對象)|全面|全民|無條件")


def _content(sn: str) -> str:
    c = squash(re.sub(r"[\d.%％]+", " ", sn))
    for rx in (_UNSURE_FRAME_RE, _SOURCE_FRAME_RE):
        c = rx.sub("", c)
    for w in sorted(GENERIC, key=len, reverse=True):
        c = c.replace(w, "")
    return "".join(ch for ch in c if ch not in _STOP)


def _clause_support(sn: str, ev: "Evidence") -> list[tuple[float, dict, str]]:
    """Each source clause with the share of this sentence's own words found in it."""
    content = _content(sn)
    if len(content) < 4:
        return []
    out = []
    for s in ev.sources:
        for c in s["clauses"]:
            mask = _covered_mask(content, squash(c))
            out.append((sum(mask) / len(content), s, c))
    return out


def _wordy_claim_problems(sn: str, ev: "Evidence") -> list[str]:
    """For an assertion: is what it says (numbers aside) only a rumour's, or settled where
    the source is not, or about a wider group than the source names?"""
    problems = []
    for m in _SCOPE_RE.finditer(sn):
        if squash(m.group(0)) not in ev.blob:
            problems.append(f"「{m.group(0)}」把適用的對象說得比資料寬")
    support = _clause_support(sn, ev)
    if not support:
        return problems
    labelled = bool(UNVERIFIED_LABEL_RE.search(sn))
    firm = [x for x in support if _clause_grade(x[1]["raw"], x[2]) not in ("rumour", "opinion")]
    best_firm = max(firm, key=lambda x: x[0], default=None)
    best_any = max(support, key=lambda x: x[0])
    if best_any[0] >= 0.6 and (best_firm is None or best_firm[0] < 0.6):
        g = _clause_grade(best_any[1]["raw"], best_any[2])
        if g == "rumour" and not labelled:
            problems.append("只有未證實的傳聞這樣說，這句卻寫成事實（要寫明未證實）")
        elif g == "opinion" and not labelled and not ATTRIBUTION_RE.search(sn):
            problems.append("只有個人說法這樣說，這句卻寫成事實（要寫明是誰說的）")
    said = best_firm if best_firm is not None and best_firm[0] >= 0.6 else (best_any if best_any[0] >= 0.6 else None)
    if said is not None:
        hedge = _HEDGE_RE.search(said[2])
        if hedge and not _HEDGE_RE.search(sn) and not labelled and not _PENDING_RE.search(sn):
            problems.append(f"資料說的是「{hedge.group(0)}」，這句寫成已經確定")
    return problems


def _review_reasons(sn: str) -> list[str]:
    out = []
    if _RUMOUR_WORDS_RE.search(sn):
        out.append("提到未證實的傳聞（有標明），不能自動發布")
    if _PENDING_RE.search(sn):
        out.append("提到還沒定案的事（有寫出不確定），不能自動發布")
    return out


def check_sentence(sentence: str, ev: Evidence, *, owners_words: Optional[list[str]] = None,
                   part: str = "text") -> Verdict:
    s = sentence.strip()
    body = _without_list_mark(s)                  # 「1. 申請資格：…」: the 1 numbers the post's own list
    sn = norm(body)
    for w in sorted(owners_words or [], key=len, reverse=True):
        if w:
            sn = sn.replace(norm(w), " " * len(norm(w)))
    kind = kind_of(body)
    reasons: list[str] = []
    review: list[str] = []
    used: dict[str, str] = {}
    for rx, what in _CONTACT_RES:
        for hit in rx.findall(norm(s)):
            if norm(hit) not in ev.contacts:
                reasons.append(f"有資料裡沒有的{what}「{hit[:30]}」")
    for rx, _what in _CONTACT_RES:
        sn = rx.sub(lambda m: " " * len(m.group(0)), sn)          # judged above; not a number, not a detail
    found = atoms(sn)
    for a in found:
        _check_atom(sn, a, ev, reasons, used, kind=kind, claim_atoms=found)
        if kind == "assertion":
            conflict = _conflicts(a, sn, ev)
            if conflict and not reasons:
                why, other = conflict
                # The sentence that gives BOTH values and says they disagree describes the
                # sources faithfully - the owner decides; one value alone is picking a side.
                if any(_same(other, x) for x in found) and _DISAGREE_RE.search(sn):
                    review.append(f"資料之間數字不一致（{a.raw.strip()}／{other.raw.strip()}），這句有寫出不一致，要你看過")
                else:
                    reasons.append(why)
    named = _NAMED_SOURCE_RE.search(sn)
    if named:
        who = squash(named.group(1) or named.group(2) or "")
        if who and who not in ev.blob:
            reasons.append(f"說是根據「{(named.group(1) or named.group(2)).strip()}」，但資料裡沒有這個來源")
    claimish = bool(found) or bool(_CLAIM_WORD_RE.search(sn)) or bool(_RANKING_RE.search(sn))
    if kind == "assertion" and claimish:
        rank = _RANKING_RE.findall(sn)
        for r in rank:
            if squash(r) not in ev.blob:
                reasons.append(f"「{r}」這種排名說法資料裡沒有")
        bare = list(sn)
        for a in found:                                            # the numbers were checked as numbers
            for k in range(a.start, min(a.end, len(bare))):
                bare[k] = " "
        bare_text = "".join(bare)
        for w in sorted(_QUALIFIER_WORDS, key=len, reverse=True):  # and their qualifiers as qualifiers
            bare_text = bare_text.replace(w, " " * len(w))
        # Only the clauses that carry the claim (a number, a policy or ranking word) are read
        # for new details: 「…，出門記得保暖」 is advice next to the fact, not part of it.
        extra = []
        heading = _HEADING_RE.match(bare_text.strip())
        for n, clause in enumerate(re.split(r"[，,；;：:]", bare_text)):
            raw_clause = clause.strip()
            if n == 0 and heading and raw_clause == heading.group(1).strip():
                # A heading names the field that follows; whatever it says beyond that
                # (「全面免費：」) is still read as a claim.
                rest = _heading_rest(raw_clause)
                if rest:
                    extra += novel_details(rest, ev.blob)
                continue
            if not raw_clause or kind_of(raw_clause) in ("advice", "question", "opinion"):
                continue
            if not (re.search(r"\s{2,}", clause) or _CLAIM_WORD_RE.search(raw_clause) or _RANKING_RE.search(raw_clause)):
                continue                                        # (blanked numbers leave a run of spaces)
            extra += novel_details(raw_clause, ev.blob)
        if extra:
            reasons.append("資料裡沒有提到：「" + "」「".join(extra[:3]) + "」")
    if kind == "attributed":
        speaker = _SPEAKER_RE.search(norm(s))
        if speaker and squash(speaker.group(1)) not in ev.blob:
            reasons.append(f"資料裡沒有「{speaker.group(1)}」這樣說")
    grades = sorted(set(used.values()))
    if kind in ("assertion",) and claimish and used and not reasons:
        if all(g == "rumour" for g in used.values()) and not UNVERIFIED_LABEL_RE.search(sn):
            reasons.append("只有未證實的傳聞支持，這句卻寫成事實（要寫明未證實）")
        elif all(g in ("rumour", "opinion") for g in used.values()) and not ATTRIBUTION_RE.search(sn) \
                and not UNVERIFIED_LABEL_RE.search(sn):
            reasons.append("只有個人說法支持，這句卻寫成事實（要寫明是誰說的）")
    if kind == "assertion" and not reasons:
        reasons += _wordy_claim_problems(sn, ev)
    review += _review_reasons(sn)
    supported = not reasons
    return Verdict(s, kind, supported, reasons, sorted(used), grades,
                   checked=claimish or bool(found) or bool(reasons) or bool(review), review_reasons=review, part=part)


# A hashtag names a topic - unless it states a fact: a number, a ranking, or a sweeping
# word (「#全面免費」「#人人有獎」) the sources do not say. Topic words are not checked as details.
_ABSOLUTE_RE = re.compile(r"全面|免費|人人|全部|所有人|全民|保證|一律|全額|無條件|不限|免審|穩賺|必中")
_TAG_RE = re.compile(r"[#＃][^\s#＃，。！？!?、]+")


def check_tag(tag: str, ev: Evidence) -> Verdict:
    t = norm(tag.lstrip("#＃"))
    reasons: list[str] = []
    used: dict[str, str] = {}
    found = atoms(t)
    for a in found:
        _check_atom(t, a, ev, reasons, used, kind="assertion", claim_atoms=found)
    for w in _RANKING_RE.findall(t) + _ABSOLUTE_RE.findall(t):
        if squash(w) not in ev.blob:
            reasons.append(f"hashtag 的「{w}」資料裡沒有")
    review = _review_reasons(t)
    return Verdict(tag, "hashtag", not reasons, reasons, sorted(used), sorted(set(used.values())),
                   checked=bool(found or reasons or review), review_reasons=review, part="hashtag")


def check_text(text: str, sources: list[dict[str, Any]], *, owners_words: Optional[list[str]] = None,
               part: str = "text", ev: Optional[Evidence] = None) -> list[Verdict]:
    """Every sentence; hashtags are taken out of their sentence and judged one by one."""
    ev = ev or Evidence(sources)
    out = []
    for s in sentences(text):
        tags = _TAG_RE.findall(s)
        rest = _TAG_RE.sub(" ", s).strip()
        if rest and re.search(r"\w", rest):
            out.append(check_sentence(rest, ev, owners_words=owners_words, part=part))
        out += [check_tag(t, ev) for t in tags]
    return out


def check_post(title: str, text: str, sources: list[dict[str, Any]], *, owners_words: Optional[list[str]] = None,
               fields: Optional[dict[str, str]] = None) -> list[Verdict]:
    """Everything a reader sees: the title, the body (its hashtags one by one) and any other
    field shown (`fields`: name -> text, e.g. a caption). A title is held to the same rules
    as the body - an overstated headline does not slip past because it is short."""
    ev = Evidence(sources)
    out = check_text(title or "", sources, owners_words=owners_words, part="title", ev=ev) if (title or "").strip() else []
    out += check_text(text or "", sources, owners_words=owners_words, part="text", ev=ev)
    for name, value in (fields or {}).items():
        if (value or "").strip():
            out += check_text(value, sources, owners_words=owners_words, part=name, ev=ev)
    return out


def overall(verdicts: list[Verdict]) -> str:
    """The post's status: blocked if anything is, else review if anything is, else eligible."""
    statuses = {v.status for v in verdicts}
    return BLOCKED if BLOCKED in statuses else REVIEW if REVIEW in statuses else ELIGIBLE
