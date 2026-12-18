"""May a fixed route answer this turn by itself? One rule for every route.

A route that decides a turn before the model sees it (open a site, book a reminder,
play a song, read LINE, make a picture...) is for ONE thing said plainly. Owner:
「是否底層邏輯有打結？」 - it was: 37 such routes, and not one of them noticed that a
sentence asked for two things. 「播周杰倫的稻香，然後提醒我十點睡覺」 booked the reminder
and never played the song; 「幫我打開台電官網，查一下明天有沒有停電」 opened a page and
stopped. The agent loop can do both halves; a route can only do its own.

So a route may claim a turn only when the turn asks for nothing besides what the
route does:
  * no second request joined on (然後 / 順便 / 再幫 / 並且 / 接著 / 之後 ...)
  * no file to be made or sent at the end (做成 Excel / 存成 PDF / 寄給 / 傳給 ...)
Routes call `may_claim(text)` before acting; when it says no, they return None and
the turn goes to the model, which sees the whole sentence.
"""

from __future__ import annotations

import re

# Joining words that put a second request after the first. 「再」 alone is too common
# (再一次, 再說) - it counts only before a request verb.
_THEN_RE = re.compile(
    r"然後|接著|順便|並且|之後再|再來|再幫|再把|再給|再寄|再傳|再告訴|再查|再看|再打開|再開|再播|再提醒|"
    r"再做|再寫|再整理|另外(?:幫|再|也)|還要(?:幫|再)?(?:我)?(?:查|做|寫|開|播|寄|傳|提醒|整理)|"
    r"同時(?:幫|也)|順帶|以及幫|，(?:並|也)幫")
# After a comma, a verb that always starts something else (typing into what was just
# opened too: 「打開記事本，打「會議改到三點」」 only opened Notepad, 2026-10-18)...
_ACTION_AFTER_COMMA_RE = re.compile(
    r"[，,；;]\s*(?:幫我|請|再|也|順便)?\s*(?:寄|傳給?|轉寄|提醒|播|放一|打開|開啟|關掉|記住|翻譯|下載|安裝|刪|打(?!開)|輸入|寫上|貼上|填)")
# 「打開YouTube，播放音樂，把那個音量調小一點」: after a first half that DID something,
# a clause that changes something else is a second request (2026-11-11). After a first
# half that only says what is the matter (「聲音太大了，再調小一點」) or where the
# material is (「…有一張收據照片，幫我把品項記到記帳表」) it is the request itself.
_CHANGE_AFTER_COMMA_RE = re.compile(
    r"[，,；;]\s*(?:幫我|請|再|也|順便)?\s*(?:把|(?:音量|聲音|亮度)?(?:調|開|關)[大小高低亮暗]|靜音)")
# ...and one that often only says how to answer the same request (「查詢台灣 AI 工具，
# 列出 2 個結果」): a second request only when the first half did something else
# (「打開台電官網，查一下明天有沒有停電」).
_LOOKUP_AFTER_COMMA_RE = re.compile(
    r"[，,；;]\s*(?:幫我|請|再|也|順便)?\s*(?:查一?下?|找|搜尋|看一下|算一?下|寫|做一)")
_FIRST_HALF_ACTS_RE = re.compile(r"打開|開啟|播|關掉|寄|傳|提醒|下載|安裝|記住|登入|點")
# A deliverable at the end: the answer has to become a file or go to someone.
_DELIVER_RE = re.compile(
    r"做成|存成|轉成|匯出|輸出成|整理成.{0,6}(?:檔|表|excel|word|pdf|簡報)|寄給|傳給|轉寄|轉傳|分享給|"
    # A file type at the end is a deliverable only after a making verb: 「幫我做一個一週菜單
    # Excel」 is; 「幫我打開桌面的 Word」 opens the program.
    r"(?:做|存|寫|整理|轉|匯出|輸出|生成|產生|弄|排).{0,24}(?:excel|word|pdf|ppt|簡報|試算表)\s*檔?(?:給我)?$", re.I)


_LEADING_JOIN_RE = re.compile(r"^(?:然後|接著|再來|那|好|對)[，, ]*")
# WHERE, then WHAT: 「打開YouTube，播放音樂」 is one request - the first clause only names
# the place the second one happens in. Read as two, no quick route took it: the model
# opened a video by an address of its own and spent 20 s checking it, and the owner's
# next sentence arrived in the middle (installed log, 2026-11-11). Only a player and
# something to play: 「打開台電官網，查一下明天有沒有停電」 stays two (open + look up).
_ONLY_OPENS_A_PLAYER_RE = re.compile(
    r"(?:(?:請|麻煩)?(?:你)?(?:幫我|幫忙|替我)?)?(?:去|上|到|打開|開啟|開|連上|連到|用)\s*(?:youtube|you\s*tube|油管|yt)"
    r"(?:\s*(?:網站|網頁|app))?", re.I)
# The second clause must ask for something to PLAY. A bare 看 / 放 / 聽 took 「打開YouTube，
# 看看我的通知」 (searched and played 「我的通知」), 「…，放大字體」, 「…，放到全螢幕」 and
# 「…，看我的觀看紀錄」 (review, 2026-11-11): 放大 / 放到 are not playing, 看看 / 看我的 look
# at the site itself, and the site's own pages are not things to play.
_PLAYS_THERE_RE = re.compile(
    r"(?:然後|再|接著|並且?|順便)?(?:幫我|我要|我想|想|要)?\s*"
    r"(?:播放|撥放|播|放(?![大到在進回棄心下上鬆假])|聽(?![說到不見得])|看(?![看一我有到不見])|來一?[首點]|找一?首)")
_THE_SITE_ITSELF_RE = re.compile(r"通知|訂閱|觀看紀錄|紀錄|記錄|歷史|設定|留言|帳號|上傳|字體|全螢幕|畫質|字幕|首頁|登入|登出")


def one_place_one_action(text: str) -> str:
    """「打開YouTube，播放音樂」 → 「打開YouTube播放音樂」; anything else as it is."""
    t = (text or "").strip()
    parts = re.split(r"[，,；;。\s]+", t, maxsplit=1)
    if len(parts) == 2 and _ONLY_OPENS_A_PLAYER_RE.fullmatch(parts[0].strip()) \
            and _PLAYS_THERE_RE.match(parts[1].strip()) \
            and not _THE_SITE_ITSELF_RE.search(parts[1]):
        rest = re.sub(r"^(?:然後|再|接著|並且?|順便)", "", parts[1].strip())
        return parts[0].strip() + rest
    return t


_CJK_SPACE_RE = re.compile(r"(?<=[一-鿿])[ 	　]+(?=[一-鿿])")


def _one_request(text: str) -> str:
    """The sentence with what speech recognition adds taken out: a joining word left
    at the front (「然後打開FB」) and the same request heard twice (「打開FB，打開FB」)."""
    t = one_place_one_action(_LEADING_JOIN_RE.sub("", (text or "").strip()))
    # Typed and spoken Chinese often separates two requests with a space (「播周杰倫的
    # 稻香 提醒我十點睡覺」): between two Chinese characters it is a clause break. A
    # space beside a Latin word (「打開 youtube」) is not.
    t = _CJK_SPACE_RE.sub("，", t)
    parts = [p.strip() for p in re.split(r"[，,；;。]+", t) if p.strip()]
    # How the speaker feels is not a request: 「我現在很躁鬱，幫我播放工作音樂」 was two
    # requests here, so no quick route took it (installed log, 2026-11-05).
    from app.agent import aside

    asked = [p for p in parts if not aside.is_aside(p)]
    parts = asked or parts
    kept = [p for i, p in enumerate(parts) if i == 0 or _LEADING_JOIN_RE.sub("", p) != _LEADING_JOIN_RE.sub("", parts[i - 1])]
    return "，".join(kept)


# 「…幫我發最新的新聞然後是跟房地產相關的」: the clause after 然後 says WHICH KIND, it asks
# for nothing more. Read as a second request, the sentence's first half had been booked
# as a routine a second earlier and the whole of it went to the model (2026-11-14).
_KIND_AFTER_JOIN_RE = re.compile(
    r"(?:然後|而且|還有|並且)\s*(?:是|要是|要|必須是)(?!幫|再|把|提醒|給我|去)[^，,。；;]{1,16}(?:的|相關|有關)$")


def _joined(t: str) -> bool:
    t = _KIND_AFTER_JOIN_RE.sub("", t)
    if _THEN_RE.search(t) or _ACTION_AFTER_COMMA_RE.search(t):
        return True
    for later in (_LOOKUP_AFTER_COMMA_RE, _CHANGE_AFTER_COMMA_RE):
        m = later.search(t)
        if m and _FIRST_HALF_ACTS_RE.search(t[:m.start()]):
            return True
    return False


def asks_for_more(text: str) -> bool:
    """A second request is joined on, or the result must become a file / be sent."""
    t = _one_request(text)
    return _joined(t) or bool(_DELIVER_RE.search(t))


def joins_another_request(text: str) -> bool:
    """Only the 「second request joined on」 half - for routes whose own job IS to make
    or send a file (存成 PDF, 做成表格)."""
    return _joined(_one_request(text))


def _owner_said_wrong(text: str) -> bool:
    """A fixed route answered this sentence before and the owner said it was wrong
    (route_lessons): the model reads it this time."""
    from app.agent import route_lessons

    return route_lessons.goes_to_model(text)


def _corrects_itself(text: str) -> bool:
    """The speaker took something back mid-sentence and no rule could place the correction
    (spoken_cleanup): the model reads such a sentence whole."""
    try:
        from app.agent import spoken_cleanup

        return spoken_cleanup.has_open_correction(text)
    except Exception:  # noqa: BLE001 - not knowing is not a reason to refuse a route
        return False


def may_claim(text: str) -> bool:
    """True when a fixed route may answer this turn on its own."""
    return not asks_for_more(text) and not _owner_said_wrong(text) and not _corrects_itself(text)


# Skills that act on one request and could swallow a second one. Teaching a skill,
# learning a posting style from pasted text and answering a pending question are
# about the whole sentence by nature, and keep their own guards.
SINGLE_ACTION_SKILLS = ("routine_reminder", "loan_calc", "flow_command", "contract_watch",
                        "calculate", "read_document", "youtube_play", "read_webpage", "file_browse",
                        # 「把實價登錄做成PPT」 ran the official query and made no file.
                        "real_price_query")
# Skills whose job is a file: a deliverable is theirs, a second request is not.
FILE_SKILLS = ("make_table",)


def skill_may_claim(name: str, text: str) -> bool:
    if _owner_said_wrong(text) or _corrects_itself(text):
        return False
    if name in FILE_SKILLS:
        return not joins_another_request(text)
    if name == "flow_command":
        # Teaching a flow IS a list of steps (「第一步…，第二步把檔名做成 Excel」): read as a
        # second request, the website's own example became a skill instead (2026-10-18).
        from app.agent import flow_intent

        if flow_intent.classify(text).get("kind") == flow_intent.CREATE:
            return True
    if name in SINGLE_ACTION_SKILLS:
        return may_claim(text)
    return True
