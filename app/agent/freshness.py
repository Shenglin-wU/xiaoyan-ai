"""Freshness judgment — does this question need REAL, up-to-the-minute data?

通用三層判斷(對所有領域一致,不是某個主題專用):

  A 層  會變動的『事實』(任何領域的新聞/股價/匯率/天氣/比分/票價/即時狀態…)
        → 強制真查:用 web_search 拿現在的真實結果,不准憑記憶掰、不准反問要哪個來源。
  B 層  可能涉及最新資訊(時間詞 + 一般主題,例「最新的 AI 趨勢」)
        → 鼓勵查證,但不強制(模型自己判斷)。
  C 層  創意 / 判斷 / 解釋知識 / 分析給定內容 / 穩定事實
        → 完全放手,維持模型的理解與創意(這是『不變笨』的保護線)。

設計取捨(務必守住):
  - 創意/意見/解釋/分析給定內容 **優先排除**:即使句子有「今天/最新」也判 C
    (「幫我想今天的天氣文案」=創意;「你覺得現在該買房嗎」=意見)。
  - 寧可漏判、不可錯殺創意:借不準就降級到 B/C,不強制。
  - has_subject / requires_subject:給 gate 用——「查股價」沒講哪家公司=缺主體=合理問;
    「台積電股價」「房市新聞」有主體=該查卻反問就是打太極。

純函式、可離線測;不操作任何東西,只回判斷。
"""

from __future__ import annotations

import re
from typing import Any, Optional

# ── time markers: the answer is about "now" and drifts over time ──────────────
_TIME = ("今天", "今日", "現在", "目前", "最新", "即時", "近期", "這週", "本週", "這星期",
         "這個月", "這幾天", "最近", "剛剛", "當前", "今晚", "今早", "this week",
         "today", "latest", "現今", "近日", "新近")

# ── volatile topics by domain (A-tier on their own) ───────────────────────────
_VOLATILE: dict[str, tuple[str, ...]] = {
    "news": ("新聞", "頭條", "快訊", "報導", "時事", "消息面"),
    "market": ("股價", "股市", "台股", "美股", "港股", "陸股", "收盤", "開盤", "大盤", "指數",
               "匯率", "匯價", "油價", "金價", "幣價", "比特幣", "加密貨幣", "利率", "漲跌", "跌幅", "漲幅", "成交量"),
    "weather": ("天氣", "氣溫", "氣象", "降雨", "雨勢", "颱風", "空氣品質", "紫外線", "風速",
                "氣候預報"),
    "sports": ("比分", "比數", "賽果", "戰績", "賽程", "戰況", "得分"),
    "availability": ("票價", "機票", "車票", "有沒有票", "有沒有貨", "庫存", "到貨", "現貨",
                     "營業時間", "還開著", "有沒有開", "路況", "班機", "誤點", "候位"),
    "realtime": ("疫情", "確診", "災情", "停電", "開獎", "中獎號碼", "選情", "民調", "票房",
                 "上映", "排行榜", "榜單", "熱搜", "趨勢榜"),
    "current_person": ("現任", "誰當選", "誰是現任"),
}
_VOLATILE_FLAT = tuple(w for ws in _VOLATILE.values() for w in ws)
# Kinds where a CONCRETE subject is required to answer — without one, asking is legit
# (查股價/查匯率 → 哪一檔/哪個幣別?). News / weather / headlines / status do NOT need one.
_REQUIRES_SUBJECT = {"market", "sports"}

# ── factual question shape (asks for a number / list / rank / status) ─────────
_FACTUAL_SHAPE = ("多少", "幾點", "幾號", "哪些", "哪幾", "排行", "排名", "查一下", "查詢",
                  "列出", "報給我", "現在是", "是多少", "多少錢", "幾度", "狀況如何",
                  "怎麼樣了", "最新消息", "有哪些")

# ── C-tier overrides (creative / opinion / explain / given-content) — win first ─
# Creative: produce something new (these mean "create", even with a time word).
_CREATIVE = ("幫我想", "想一個", "想一句", "想幾句", "想幾個", "想個", "發想", "構思",
             "取名", "命名", "標語", "口號", "slogan", "文案", "寫一首", "寫個", "寫首",
             "作詞", "設計一", "設計個", "腦力激盪", "點子", "創意", "廣告詞", "幫我寫",
             "想幾則", "想標題")
# Opinion / judgment: wants a view, not a fact lookup.
_OPINION = ("你覺得", "你認為", "覺得呢", "怎麼看", "如何看待", "該不該", "要不要", "值不值得",
            "值得嗎", "適不適合", "適合嗎", "划不划算", "好不好", "好嗎", "建議我", "推薦我",
            "你會選", "你會不會", "比較好", "哪個好", "利弊", "優缺點", "該選", "幫我決定",
            "你比較推")
# Explain knowledge / how-to / definition — stable, model answers from understanding.
_EXPLAIN = ("解釋", "什麼是", "什麼意思", "是什麼意思", "定義", "原理", "為什麼", "怎麼運作",
            "運作原理", "教我", "怎麼做", "如何做", "如何使用", "怎麼用", "翻譯", "幫我翻",
            # A formula question is how-to: 「BMI 指數怎麼算」 is not a market index.
            "怎麼算", "如何算", "怎麼計算", "如何計算", "計算方式", "算法", "公式")

_WHY = ("為什麼", "為何", "原因", "怎麼會")
_SCHEDULES_RE = re.compile(r"每(?:天|日|週|周|星期|個?月|個?禮拜)|定時|排程|固定.{0,4}(?:報|告訴|說)|"
                           r"提醒我|(?:點|分).{0,6}(?:跟我|幫我|給我)(?:報|說|講|唸|念)")
_RECALLS_RE = re.compile(r"我(?:剛剛|剛才|之前|上次|昨天|前幾天|上週)?.{0,4}(?:問過|說過|講過|提過|查過)"
                         # 「我們最近三天聊過哪些事？」 was Tier A and sent to web search (replay,
                         # 2026-11-07): what WE talked about is in the conversation.
                         r"|(?:我們|我跟你|跟你|你跟我).{0,8}(?:聊過|聊了|談過|談了|討論過|說過|講過)")
# Advice on how to get ready / what to watch for is stable know-how. 「跟我說一個關於颱風
# 天要準備什麼的小建議」 was Tier A for 颱風 and the reply asked which live data to look up
# (2026-10-17). With a time word (「明天颱風要注意什麼」) the live situation matters: not here.
_ADVICE = ("要準備什麼", "該準備什麼", "準備哪些", "怎麼準備", "如何準備", "要注意什麼",
           "該注意什麼", "注意哪些", "注意事項", "小建議", "一些建議", "幾個建議", "給我建議",
           "小撇步", "撇步", "訣竅", "小技巧")

# ── local work: make / open / compute something here, not look up the world ────
# The volatile words are substrings of ordinary local requests: 庫存 in 「做一份庫存
# 管理的 Excel」, 新聞 in 「新聞稿.docx」, 得分 in 「把這些學生的得分算平均」. Each was
# enforced Tier A, and after create_spreadsheet had already succeeded the gate forced
# two more rounds and replaced a good reply with a search.
_FILE_NAME_RE = re.compile(
    r"[\w一-鿿\-]+\.(?:docx?|xlsx?|xlsm|csv|pptx?|pdf|txt|md|json|png|jpe?g|gif|zip)\b",
    re.I)
_DELIVERABLE_RE = re.compile(
    r"(?:做|製作|建立|產生|生成|弄|建|開|寫|整理成|做成|匯出成?|存成|輸出成?)[^。！？\n]{0,20}?"
    r"(?:excel|word|ppt|pdf|簡報|試算表|表格|報表|文件|檔案|範本|模板|清單)", re.I)
_OPEN_LOCAL_RE = re.compile(
    r"(?:打開|開啟|開一下|讀|讀取|看一下)[^。！？\n]{0,12}?(?:桌面|資料夾|文件夾|下載|我的文件|檔案|檔)")
_COMPUTE_GIVEN_RE = re.compile(r"(?:算|計算|加總|總和|平均|統計|中位數)")
_GIVEN_RATE_RE = re.compile(r"(?:利率|利息|報酬率|年化|年息|月息|漲幅|跌幅)\s*(?:是|為|約)?\s*\d+(?:\.\d+)?\s*[%％]")
_GIVEN_DATA_RE = re.compile(r"這些|以下|上面|這份|這張|這個表|表裡|表中|\d+(?:\.\d+)?[\s,，、和跟]+\d")
# Words that make a deliverable request a lookup after all (「把今天的新聞整理成 Word」).
_LOOKUP_WORDS = ("查", "搜尋", "搜", "找一下", "上網", "最新", "即時")
# Analysis / summary of GIVEN content (not a live lookup).
_GIVEN = ("這段", "這篇", "這份", "上面這", "以下這", "根據以下", "分析以下", "分析這",
          "總結這", "總結以下", "摘要這", "摘要以下", "整理這段", "幫我總結", "幫我摘要")
# Bare analysis verbs lean to C (judgement on something), per the product rule.
_ANALYSIS = ("分析一下", "分析", "評估一下", "比較一下")

# tokens stripped when sniffing for a concrete SUBJECT (so 台積電 survives, 股價/多少 don't)
_SUBJECT_STOP = (_TIME + _VOLATILE_FLAT + _FACTUAL_SHAPE +
                 ("幫我", "幫忙", "我想", "我要", "請", "一下", "的", "是", "有", "查", "列",
                  "給我", "告訴我", "嗎", "呢", "喔", "啊", "如何", "怎樣", "怎麼樣"))

TIER_A, TIER_B, TIER_C = "A", "B", "C"


def _has(text: str, words) -> bool:
    low = (text or "").lower()
    return any(w.lower() in low for w in words)


def _volatile_kind(text: str) -> Optional[str]:
    low = (text or "").lower()
    for kind, words in _VOLATILE.items():
        if any(w.lower() in low for w in words):
            return kind
    return None


def _residual_subject(text: str) -> str:
    """What's left after removing time/volatile/question/filler tokens — a concrete
    subject (台積電 / 美金 / 房市) survives; a bare '股價多少' leaves nothing."""
    t = text or ""
    for w in sorted(_SUBJECT_STOP, key=len, reverse=True):
        t = t.replace(w, " ")
    t = re.sub(r"[，。、？！?!,.\s]+", " ", t).strip()
    return t


def classify(text: str, understanding: Optional[dict] = None) -> dict[str, Any]:
    """Return {tier, kind, requires_subject, has_subject, reason}.

    tier A → force a real search; B → encourage; C → leave it to the model entirely.
    """
    raw = (text or "").strip()
    low = raw.lower()

    # 0) The material of a transform request is not a question about the world.
    # 「把這句翻成英文：我們下季會在南部開一間新門市，並導入新的庫存系統」 read 門市 /
    # 庫存 as an availability lookup, and the reply asked what to search for.
    from app.agent import understanding as _understanding

    if ((understanding or {}).get("intent") == "transform_text"
            or _understanding._TRANSFORM_RE.search(raw)):
        return _r(TIER_C, kind="given_content", reason="c_override:transform_material")

    # 0a) What a video is about is not a question. 「幫我打開YOUTUBE 我要看最新新聞」
    #     played a news video and was then sent back to web_search and list headlines
    #     with sources: the reply was a page of 桃園 news the owner never asked for
    #     (owner, 2026-10-15: 「只要執行使用者指令即可」).
    #     The same for anything opened to be looked at: 「打開Google地圖看最新路況」 and
    #     「打開FB看最新貼文」 - the page that opens IS the answer.
    if (understanding or {}).get("answer_on_screen"):
        return _r(TIER_C, kind="on_screen", reason="c_override:on_screen")

    # 0b) Local work is not a live-fact lookup: a named file, making a deliverable
    #     (unless it also asks for current facts), opening something local, or
    #     computing over data the user gave.
    local = _local_work(raw)
    if local:
        return _r(TIER_C, kind=local, reason=f"c_override:{local}")

    # 1) C-tier overrides win FIRST — creative/opinion/explain/given/analysis are NOT
    #    fact lookups, even with a time word ("幫我想今天的天氣文案" / "你覺得現在該買房嗎").
    has_time = _has(low, _TIME)
    kind = _volatile_kind(low)
    for words, why in ((_CREATIVE, "creative"), (_OPINION, "opinion"),
                       (_GIVEN, "given_content"), (_EXPLAIN, "explain_knowledge"),
                       (_ANALYSIS, "analysis")):
        if _has(low, words):
            # 「為什麼今天台股大跌」 / 「台積電股價為什麼跌」 ask why something HAPPENED.
            # As explain_knowledge they were answered from memory with no data at all.
            if why == "explain_knowledge" and _has(low, _WHY) and (has_time or kind):
                break
            return _r(TIER_C, kind=why, reason=f"c_override:{why}")
    # Booking a report is not asking for one now: 「每天早上七點跟我報桃園天氣」 booked the
    # routine, then was sent to search and asked 「想查哪方面的即時消息」. And a question
    # about the conversation is answered from it: 「我剛剛問過你哪個城市的天氣？」 was
    # asked which city to look up (2026-10-18).
    if _SCHEDULES_RE.search(raw):
        return _r(TIER_C, kind="schedule", reason="c_override:schedule")
    if _RECALLS_RE.search(raw):
        return _r(TIER_C, kind="recall", reason="c_override:recall")
    # Only how the owner feels or what they are going through (「我好累喔 今天老闆又罵我」):
    # nothing to look up (replay, 2026-11-07; it was Tier B and pointed at web search).
    try:
        from app.agent import aside

        if aside.is_aside(raw):
            return _r(TIER_C, kind="feeling", reason="c_override:feeling")
    except Exception:  # noqa: BLE001 - the plain rules below still apply
        pass
    soon = _has(low, ("明天", "後天", "明早", "明晚", "週末", "這幾天"))
    if not has_time and not soon and _has(low, _ADVICE):
        return _r(TIER_C, kind="advice", reason="c_override:advice")
    has_shape = _has(low, _FACTUAL_SHAPE)
    residual = _residual_subject(raw)
    has_subject = len(residual.replace(" ", "")) >= 2

    # 2) clear volatile topic → A (any domain)
    if kind is not None:
        requires_subject = kind in _REQUIRES_SUBJECT
        return _r(TIER_A, kind=kind, requires_subject=requires_subject,
                  has_subject=has_subject, reason="volatile_topic")

    # 3) time marker + a factual-shape question → A (e.g. 今天油價多少 / 現在幾度)
    if has_time and has_shape:
        return _r(TIER_A, kind="time_fact", requires_subject=False,
                  has_subject=has_subject, reason="time+factual_shape")

    # 4) time marker + some topic (no clear volatile word) → B: encourage, don't force
    if has_time and has_subject:
        return _r(TIER_B, kind="time_topic", has_subject=True, reason="time+topic")

    # 5) everything else → C: model decides freely (stable knowledge / chat / etc.)
    return _r(TIER_C, kind="general", reason="no_freshness_signal")


# A question about the owner's OWN computer. 「我現在電腦上開著哪些東西？」 has 現在 and
# 哪些, so it read as a live fact to search for: the model listed the windows, was
# then pushed toward web_search, and answered 「請問想查哪一方面的即時資訊」. What is
# open, on the desktop or in a folder right now is looked at, not looked up.
_LOCAL_STATE_RE = re.compile(
    r"電腦上|電腦裡|電腦裏|這台電腦|我的電腦|桌面上|螢幕上|畫面上|視窗|開著|"
    r"資料夾裡|資料夾裏|資料夾內|下載裡|剪貼簿|工作列|在跑的(?:程式|軟體)")


def _local_work(text: str) -> str:
    """The kind of local work this sentence asks for, or "" when it asks none."""
    raw = text or ""
    if _LOCAL_STATE_RE.search(raw):
        return "local_state"
    asks_now = _has(raw, _TIME) or _has(raw, _LOOKUP_WORDS)
    if _FILE_NAME_RE.search(raw) and not asks_now:
        return "local_file"
    if _OPEN_LOCAL_RE.search(raw) and not asks_now:
        return "local_file"
    if _DELIVERABLE_RE.search(raw) and not asks_now:
        return "local_deliverable"
    if _COMPUTE_GIVEN_RE.search(raw) and _GIVEN_DATA_RE.search(raw):
        return "given_content"
    if _GIVEN_RATE_RE.search(raw):
        # The rate is given: 「10 萬元、年利率 2%、存 3 年後本利和是多少」 is arithmetic, and
        # it was answered 「請問想查詢哪一項即時資訊」 (accuracy benchmark, 2026-11-07).
        return "given_content"
    return ""


def _r(tier: str, *, kind: str = "", requires_subject: bool = False,
       has_subject: bool = False, reason: str = "") -> dict[str, Any]:
    return {"tier": tier, "kind": kind, "requires_subject": requires_subject,
            "has_subject": has_subject, "reason": reason}


def should_enforce(fresh: Optional[dict]) -> bool:
    """The gate fires (must really search, asking = 打太極) only for a Tier-A query that
    is answerable now: either the kind needs no subject (news/weather/…), or a concrete
    subject is present. A subject-requiring kind with NO subject (裸『查股價』) is a LEGIT
    clarification — not gated."""
    f = fresh or {}
    if f.get("tier") != TIER_A:
        return False
    return (not f.get("requires_subject")) or bool(f.get("has_subject"))


def directive(fresh: Optional[dict]) -> str:
    """The hint injected into the loop's context for A/B (empty for C)."""
    f = fresh or {}
    tier = f.get("tier")
    if tier == TIER_A:
        if should_enforce(f):
            return (
                "\n【即時資訊】使用者問的是會變動的『事實』(例如新聞／股價／匯率／天氣／比分／"
                "即時狀態)。請務必用 web_search 取得『現在的真實結果』再回答:自己挑可靠來源、"
                "直接把查到的重點列出來並附上來源連結;不要憑記憶或常識掰,也不要反問使用者"
                "『要哪個來源／哪個媒體』。天氣用 weather、地震用 taiwan_earthquake 查到的就是即時"
                "結果,直接回答即可。若真的查不到,就誠實說查不到即時資料、再給已知背景,"
                "絕不編造假內容。")
        return (
            "\n【即時資訊】這是會變動的即時數據。若缺少具體標的(例如哪一檔股票、哪個幣別),"
            "可以先問一句確認;確定後請務必用 web_search 查實際數字,不要憑記憶回答。")
    if tier == TIER_B:
        return ("\n【可能涉及最新資訊】若這題答案可能隨時間改變,建議先用 web_search 查證再回答;"
                "若屬於你有把握的常識,可直接回答。")
    if f.get("kind") == "explain_knowledge":
        # 「為什麼天空是藍的」 was searched, and the answer ended citing a blog and a
        # content farm for textbook physics. Settled knowledge is explained, not looked up.
        return ("\n【使用者問的是常識或原理】用你自己的理解講清楚就好：有把握就直接回答，"
                "不用上網搜尋、不附來源。只有牽涉最近才出現的東西、或你不確定的名稱與數字才查。")
    if f.get("kind") == "opinion":
        # 「我問他的想法 他給我搜尋資料 我是要他能夠思考跟我對話」: 「你覺得明年的房地產
        # 會好嗎」 came back as a researched report with headings and a source list. An
        # opinion question is a conversation: say what you think and why.
        return ("\n【使用者問的是你的看法】這是聊天，不是查資料的任務。用對話的口吻說你自己的判斷："
                "先直接回答你怎麼看（會／不會／看情況），再用兩三句說理由，也說你不確定的地方；"
                "不要列清單、不要分段標題、不要貼來源、不要寫成報告。"
                "除非缺一個關鍵的最新事實才查一次，否則不要搜尋。"
                "可以反問一句跟使用者本身有關的事（例如是自住還是投資），讓對話接得下去。")
    return ""
