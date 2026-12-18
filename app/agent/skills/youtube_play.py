"""SKILL: youtube_play — 「播 X」用【網址】直接播 YouTube 第一支,不用視覺點擊。

使用者說「播 X / 播放 X / 放一首 X / 聽 X 的歌 / 看 X 的 MV」(X = 任何歌、藝人、影片、
關鍵字)→ 小言用 `youtube_search` 抓出搜尋的**第一支正片**(跳過廣告/Shorts/播放清單),
直接開 `watch?v=<id>` 播(程度二);**抓不到就誠實降級**回搜尋結果頁、請使用者點第一個,
**絕不假裝播了**。給的是 YouTube 連結就直接開那個連結。**全程用網址導航,不靠視覺找畫面、
不點擊**——這正是比通用視覺迴圈穩的地方(URL 不會漂移、不會點錯)。Deterministic、tier-2、tool 型。

(畫面自動播會做到;聲音的自動播可能被瀏覽器政策擋住、最壞要手動取消靜音——這是瀏覽器
硬限制、所有網站皆然,不是小言的問題。build_target 維持純函式;只有 run() 真的被選中時
才上網抓第一支,_eligible 不碰網路。)

精準度設計(避免誤觸發):播放/播/撥放/點播/play 是強指令詞,放/聽/看 是弱詞、只有句中
出現媒體字(歌/音樂/MV/影片/直播…)才算;而且指令詞必須在句首(允許「幫我/請」前綴),
所以「直播」「轉播」「主播」「聽說…」「看天氣」這些都不會被當成播放指令。

互斥:先排除 paste/routine/calculate/make_table/read_document/file_browse,所以
「看一下 D:\\work 裡有什麼」(file_browse)永遠不會落到這裡。
"""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import quote_plus

from app.voice import wake_names

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_youtube_play"

_YT_SEARCH = "https://www.youtube.com/results?search_query="
_URL_RE = re.compile(r"https?://[^\s，。、！？]+", re.IGNORECASE)
_YT_RE = re.compile(r"(youtube\.com|youtu\.be)", re.IGNORECASE)
# Strong, unambiguous play cues. Sorted longest-first at use so 播放 matches before 播.
_STRONG_CUES = ("播放", "撥放", "點播", "播", "play")
# Weak cues only count when a media word is present (so 「聽說…」「看天氣」never trigger).
_WEAK_CUES = ("來一首", "來首", "來點", "放", "聽", "看")
_MEDIA_WORDS = ("歌", "音樂", "mv", "影片", "演唱會", "演唱", "直播", "podcast", "廣播",
                "首", "專輯", "歌曲", "音樂會", "現場",
                # 「幫我放張震嶽合集」 went to the model and opened another tab (2026-11-20).
                "合集", "合輯", "精選", "串燒", "歌單", "金曲", "神曲")
_POLITE = re.compile(r"^(?:幫我|幫忙|麻煩|可以|請|幫)+\s*")
_PUTS_A_FILE_RE = re.compile(r"照片|相片|圖片|圖檔|檔案|文件|資料夾|桌面|簡報|表格|excel|word|ppt", re.I)
# 「我放音樂吧，我今天心情不好」 kept its 我 and was not claimed: the model drove the
# browser and opened YouTube in a tab of its own (owner's log, 2026-11-05).
_I_WANT = re.compile(r"^(?:我(?:想要|想|要)?|想要|想|要)\s*")
# A leading "go to / open <platform>" navigation prefix. Stripped BEFORE the play-cue
# check so 「去YOUTUBE播放音樂」「打開YouTube播音樂」「上youtube聽歌」are claimed by this
# skill (the cue then sits at the start) instead of dropping to the visual loop. It only
# strips when a platform name FOLLOWS the nav verb, so it never exposes a bare weak cue on
# its own — the 直播/轉播/聽說/看天氣 false-trigger defence below is unaffected.
_NAV_PREFIX = re.compile(r"^(?:去|上|到|打開|開啟|開|連上|連到)\s*(?:youtube|油管|yt)\s*",
                         re.IGNORECASE)
_PLATFORM_PREFIX = re.compile(r"^(?:youtube|油管|yt)\s*", re.IGNORECASE)
# Leading fillers / media nouns stripped off the front of the extracted query.
_LEAD_FILLER = re.compile(
    r"^(?:一首|一部|一下|幾首|那首|這首|首|個|點|的|播放|播|放(?!鬆)|聽|看|"
    r"影片|音樂|歌曲|歌|mv|直播|給我聽|給我)+\s*", re.IGNORECASE)
_TAIL_FILLER = re.compile(r"(?:嗎|吧|喔|呢|啦|的歌|的音樂|的影片|這首歌|這首|來聽聽|來聽一下|來聽|來看看|來看|聽聽|"
                          r"給我聽聽|給我聽|給我)+$")


_WANT_RE = re.compile(r"^(?:我)?(?:想要|想|要)\s*")


# 「幫我播放工作音樂吧 我現在很躁鬱」 searched YouTube for 「工作音樂吧 我現在很躁鬱」 and
# replied as if that were a song (installed log, 2026-11-05): the clause after the space
# is how the owner feels, not part of what to play. It is cut only when the part before
# it is a kind of music (so 「周杰倫 我很忙」, an artist and a title, stays whole) and the
# part after it is about the speaker.
_ASIDE_SPLIT_RE = re.compile(r"^(.+?)[\s　，,。！!？?；;～~]+(.+)$")
_ASIDE_LEAD_RE = re.compile(
    r"^(?:我(?:現在|今天|最近|很|好|有點|覺得|感覺|心情|快|超|真的|正在|在|需要|想要?放鬆)"
    r"|因為|心情|現在|今天|最近|有點|覺得|感覺|壓力|讓我|真的|拜託|謝謝|謝啦"
    r"|好(?:累|煩|悶|躁|鬱|難過|無聊|想睡|焦慮)|超(?:累|煩|悶|躁)|快(?:累|煩|瘋))")
_TRAILING_PARTICLE_RE = re.compile(r"(?:吧|啦|喔|哦|呢|嗎|好了|一下)+$")


# 「幫我播放音樂好了，這個」 (installed log, 2026-11-15: a sentence that trailed off into
# the next thing said) searched YouTube for 「好了，這個」: a last clause that is only a
# pointing word or a filler names nothing to play.
_DANGLING_TAIL_RE = re.compile(r"^(?:這個|那個|這樣|就這樣|就好|好了|就是|然後|還有|嗯+|呃+|欸|喂+|謝謝|好)+[，,。 ]*$")


def _cut_if_aside(head: str, rest: str) -> str:
    from app.agent import aside

    head_core = _TRAILING_PARTICLE_RE.sub("", head.strip()).strip()
    rest = rest.strip()
    if head_core and _DANGLING_TAIL_RE.match(rest):
        return head_core
    if head_core and rest and (_ASIDE_LEAD_RE.match(rest) or aside.is_aside(rest)) and (
            has_music_intent(head_core) or is_vague_query(head_core)):
        return head_core
    return ""


def _without_aside(q: str) -> str:
    q = (q or "").strip()
    m = _ASIDE_SPLIT_RE.match(q)
    if m:
        return _cut_if_aside(m.group(1), m.group(2)) or q
    # No space or comma: cut where the speaker starts talking about themselves.
    for lead in _NO_SPACE_ASIDE_RE.finditer(q):
        cut = _cut_if_aside(q[:lead.start()], q[lead.start():])
        if cut:
            return cut
    return q


_NO_SPACE_ASIDE_RE = re.compile(r"(?<=.)(?=我(?:現在|今天|最近|很|好|有點|覺得|心情|快|超|真的|正在|要)|"
                                r"今天|心情|因為|最近|好(?:累|煩|悶|躁|鬱|難過)|壓力)")


# The leading aside: 「我現在很躁鬱 幫我播放工作音樂」「心情不好想聽歌」「唉 播放音樂」.
_FIRST_CLAUSE_RE = re.compile(r"^(.*?)(?:[，,。！!；;～~…]+|(?<=[一-鿿])[ \t　]+(?=[一-鿿]))(.*)$")
_PLAY_START_RE = re.compile(
    r"(?:幫我|請|可以幫我|麻煩)?(?:播放|撥放|點播|播|想聽|想看|我想聽|來一首|來首|來點|"
    r"放一首|放首|放點|放個|聽點)")


def _request_part(m: str) -> str:
    from app.agent import aside

    text = (m or "").strip()
    for _ in range(4):
        cm = _FIRST_CLAUSE_RE.match(text)
        if not cm or not cm.group(2).strip() or not aside.is_aside(cm.group(1)):
            break
        text = cm.group(2).strip()
    if _PLAY_START_RE.match(text):
        return text
    for cue in _PLAY_START_RE.finditer(text):
        if cue.start() and aside.is_aside(text[:cue.start()]):
            return text[cue.start():]
    return text


def _clean_query(s: str) -> str:
    raw = _without_aside((s or "").strip(" 　,.，。、!！?？:：'\"「」《》()（）"))
    raw = _TRAILING_PARTICLE_RE.sub("", raw).strip() or raw
    # 「我想聽歌 流行的」 searched YouTube for those very words (installed log,
    # 2026-10-19): the wish and the generic 聽歌 go, a describing 「…的」 becomes 「…歌」.
    q = _LEAD_FILLER.sub("", _WANT_RE.sub("", raw)).strip()
    if q.endswith("的") and len(q) >= 3 and re.search(r"歌|音樂|首", raw) and not re.search(r"歌|音樂", q):
        q = q[:-1].strip() + "歌"
    descriptive = any(q.startswith(w) for w in (
        "放鬆", "熱血", "輕鬆", "舒壓", "專注", "讀書", "工作", "睡覺", "助眠", "運動",
    ))
    if not descriptive:
        q = _TAIL_FILLER.sub("", q).strip()
    # Common Taiwan STT slips seen in field tests. Keep this tiny and scoped to
    # media queries so the general recognizer does not silently rewrite user text.
    if any(w in q for w in ("音樂", "歌曲", "歌", "mv", "MV", "搖滾", "熱飯")):
        q = q.replace("熱飯", "熱血")
    return q


_NEWEST_RE = re.compile(r"最新|最近(?:上傳|發布|的)?|剛上傳|newest|latest", re.I)


def _yt_search_url(query: str) -> str:
    return _YT_SEARCH + quote_plus(query)


# ── 具體 vs 模糊 判準(詞庫,純函式,可調) ─────────────────────────────────────
# A query is VAGUE (a vibe/scenario/genre, not a title) -> list 3-5 to pick. A
# concrete title/artist -> blind-grab the first (music-ranked). 「不確定就列清單」:
# any descriptor word present, or a bare category word, makes it vague.
_VAGUE_WORDS = (
    "適合", "推薦", "一些", "一點", "那種", "類似", "之類", "好聽的歌", "輕鬆", "放鬆",
    "上班", "工作", "讀書", "唸書", "念書", "睡覺", "助眠", "運動", "專注", "咖啡廳",
    "background", "study", "work", "relax", "chill", "focus", "sleep", "workout",
    "純音樂", "背景音樂", "輕音樂", "古典", "爵士", "lofi", "lo-fi", "bgm", "playlist",
    "歌單", "合輯", "氛圍", "情境",
)
_CATEGORY_ONLY = {"音樂", "歌", "歌曲", "bgm", "music", "純音樂", "背景音樂", "輕音樂"}
_MUSIC_INTENT_WORDS = (
    "音樂", "歌", "歌曲", "bgm", "music", "純音樂", "背景音樂", "輕音樂", "mv",
    "演唱會", "lofi", "lo-fi", "歌單", "playlist", "ost", "古典", "爵士", "合輯", "鋼琴",
    # 「幫我放張震嶽合集」 went to the model and opened another tab (2026-11-20).
    "合集", "精選", "串燒", "專輯", "組曲", "金曲", "神曲", "連播",
)


def is_vague_query(query: str) -> bool:
    """True when the query is a description/genre/scenario rather than a concrete
    title — so we should LIST candidates instead of blind-grabbing one."""
    q = (query or "").strip().lower()
    if not q:
        return False
    if q in _CATEGORY_ONLY or query.strip() in _CATEGORY_ONLY:
        return True
    return any(w in q for w in _VAGUE_WORDS)


def has_music_intent(query: str) -> bool:
    """True when the query is about music (so candidate ranking should prefer
    music-titled, longer videos over talking clips)."""
    q = (query or "").lower()
    return any(w in q for w in _MUSIC_INTENT_WORDS)


def _search_target(query: str) -> dict:
    return {"kind": "search", "url": _yt_search_url(query), "query": query,
            "vague": is_vague_query(query), "music_intent": has_music_intent(query)}


_CLEAN_ZH_POLITE_RE = re.compile(r"^(?:幫我|請|麻煩|哈囉|嘿)\s*", re.I)
_CLEAN_ZH_NAV_RE = re.compile(r"^(?:打開|開啟|開一下|進入|到)\s*(?:youtube|YouTube|YT|油管)\s*", re.I)
_CLEAN_ZH_PLAY_RE = re.compile(r"^(?:播放|播|放|放點|撥放)\s*(.+)$", re.I)
_CLEAN_ZH_MEDIA_WORDS = (
    "音樂", "歌曲", "歌", "熱血", "搖滾", "流行", "抒情", "輕音樂", "放鬆",
    "工作", "專注", "讀書", "睡眠", "BGM", "bgm", "MV", "mv", "影片", "Podcast",
)
_CLEAN_ZH_NON_MEDIA_PLAY_WORDS = (
    "簡報", "投影片", "PPT", "ppt", "文件", "檔案", "報告", "錄音檔",
)


def _clean_zh_target(message: str) -> Optional[dict]:
    """Parse normal Traditional Chinese media commands before legacy mojibake cues.

    Examples: 播放熱血音樂, 幫我開啟 YouTube 播放工作音樂. The route stays
    conservative: a plain "播放簡報" is not a YouTube task unless a media word is
    present.
    """
    text = (message or "").strip()
    if not text:
        return None
    for alias in wake_names.variants():
        text = re.sub(
            rf"^\s*{re.escape(alias)}[\s，,。:：!！?？、]*",
            "",
            text,
            count=1,
            flags=re.IGNORECASE,
        )
    text = _CLEAN_ZH_POLITE_RE.sub("", text).strip()
    text = _CLEAN_ZH_NAV_RE.sub("", text).strip()
    m = _CLEAN_ZH_PLAY_RE.match(text)
    if not m:
        return None
    query = m.group(1).strip(" ，,。.!！?？")
    query = _without_aside(query)
    query = _TRAILING_PARTICLE_RE.sub("", query).strip(" ，,") or query
    query = re.sub(r"(?:給我聽聽|給我聽|給我|來聽聽|來聽一下|來聽|聽聽)$", "", query).strip(" ，,") or query
    # 「播個周杰倫的歌」: 個 / 些 / 點 belong to the verb, not to what is searched.
    query = re.sub(r"^(?:個|些|點|一些|一點)(?=\S)", "", query).strip() or query
    if not query:
        return None
    if any(word in query for word in _CLEAN_ZH_NON_MEDIA_PLAY_WORDS):
        return {"kind": "not_youtube", "url": "", "query": query}
    if not any(word.lower() in query.lower() for word in _CLEAN_ZH_MEDIA_WORDS):
        return None
    return {
        "kind": "search",
        "url": _yt_search_url(query),
        "query": query,
        "vague": True,
        "music_intent": any(word.lower() in query.lower() for word in (
            "音樂", "歌曲", "歌", "熱血", "搖滾", "流行", "抒情", "輕音樂",
            "放鬆", "工作", "專注", "讀書", "睡眠", "bgm", "mv",
        )),
        "clean_zh": True,
    }


def _bare_category(rest: str) -> str:
    """When the text after the play cue is just a music CATEGORY word (音樂/歌/BGM…)
    with no concrete title, return that category. Used to turn 「播放音樂」into a VAGUE
    list-the-options request instead of None (which would drop to the visual loop) or
    blind-playing a wrong one. '' when the remainder is empty or not a music word."""
    raw = (rest or "").strip(" 　,.，。、!！?？:：'\"「」《》()（）的").strip()
    if raw and any(w in raw for w in _MUSIC_INTENT_WORDS):
        return next((w for w in _MUSIC_INTENT_WORDS if w in raw), "音樂")
    return ""


def _target_from_rest(rest: str) -> Optional[dict]:
    """Build a target from the text after a matched play cue: a concrete query → search
    that; a bare music category (no title) → a VAGUE search so run() LISTS options to
    pick (consistent with 「適合上班的音樂」); nothing usable → None."""
    q = _clean_query(rest)
    if q:
        return _search_target(q)
    cat = _bare_category(rest)
    if cat:
        return {"kind": "search", "url": _yt_search_url(cat), "query": cat,
                "vague": True, "music_intent": True}
    return None


def _without_pointing(query: str) -> str:
    """Drop a leading pointing phrase from a search term.

    「播放這首音樂」 went to YouTube as the literal keywords 這首音樂. When a
    candidate list is pending, run_pick resolves the pointing word to the top one.
    When there is nothing to point at, what the user still named is 音樂 - which the
    vague path already handles well by offering a few and asking which. Pointing at
    nothing is not a keyword, and it is not a reason to refuse either.
    """
    from app.agent import understanding

    q = (query or '').strip()
    for word in sorted(understanding._DEMONSTRATIVE, key=len, reverse=True):
        if q.startswith(word):
            return q[len(word):].strip()
    return q


# 「隨機播放一首流行音樂」 and then 「你不用問我要哪一首」: a request that leaves the
# choice to 小言 is played, not answered with a list. A list is only for a user
# who asks to choose.
_LEAVE_IT_TO_YOU_RE = re.compile(
    r"隨機|隨便|任意|不用問我?|(?:你|幫我)(?:幫我)?(?:挑|選)(?:一首|一下)?")
_WANTS_TO_CHOOSE_RE = re.compile(
    r"推薦幾|有哪些|有什麼|列出|給我選|讓我選|幾個選項|選項|清單讓我")


# 播 has to be the verb. 「播放器壞了怎麼辦」 opened a YouTube search for 「器壞了怎麼辦」:
# the cue matched the first character of a noun (播放器, 播客, 播放清單). And a how-to
# question about playing is not a request to play anything.
_PLAY_NOUN_RE = re.compile(
    r"^\s*(?:(?:幫我|幫忙|麻煩|可以|請|幫)+\s*)?"
    r"(?:播放(?:器|清單|列表|次數|量|鍵|速度|設定|紀錄|記錄|權|時間|軟體|程式)"
    r"|播(?:客|報員|音員|種|出時間|放器))")
_HOW_TO_RE = re.compile(
    r"怎麼(?:辦|用|建立|設定|弄|修|做|開|關|處理|新增|刪除|找|下載|改)|如何|怎樣|為什麼|為何|"
    r"壞了|故障|不能用|沒反應|是什麼|什麼意思|在哪|教學")


# Work ON a video the owner has is not playing one. 「幫我看這支影片在說什麼，給我逐字稿：
# C:\\…\\0027_D.MP4」 met the weak cue 看 + the media word 影片, opened YouTube results for
# the whole sentence and replied 「已經為你播放」 (live, 2026-10-20). A file on this
# computer, or a request for what is said / a cut / subtitles / a translation, belongs
# to the video tools.
_STRONG_PLAY_RE = re.compile(r"播放|撥放|點播|^\s*(?:幫我)?播")
_LOCAL_FILE_RE = re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/](?![\\/])|\.(?:mp4|mov|m4v|avi|mkv|wmv|mp3|wav|m4a)\b", re.I)
# 「這首是誰的音樂」「現在播的是什麼歌」 ask about what is playing. The first was taken for
# a request and a search for 「是誰音樂」 was played over the song it asked about (live,
# 2026-11-14).
_ASKS_ABOUT_WHAT_PLAYS_RE = re.compile(
    r"^(?:請問|那)?(?:這首|這個|這支|這是|那首|剛剛那首|剛剛播的|現在(?:播|放|聽)的|正在(?:播|放)的)"
    r"[^，,。]{0,8}(?:是誰|誰的|誰唱|誰彈|誰寫|誰演|叫什麼|什麼名字|是什麼|什麼歌|哪一首|哪首|歌名|曲名)")
_WORK_ON_IT_RE = re.compile(r"逐字稿|字幕|在說什麼|說了什麼|講了什麼|剪(?:成|掉|輯|一下|片)|翻(?:成|譯)|配音|封面|縮圖")


_LEAD_ACK_RE = re.compile(r"^(?:(?:好(?:啊|的|吧|啦|喔)?|對(?:啊|的)?|ok|okay|欸)\s*[，,、。 ]\s*|(?:嗯+|恩+)\s*[，,、。 ]?\s*|那(?=幫|請|你|就|再|播|放|來))", re.I)


def build_target(message: str) -> Optional[dict]:
    """Pure: turn 「播 X」/「給的連結」into {kind, url, query}, or None. Testable
    without any browser. kind='url' opens a link directly; kind='search' opens the
    YouTube results page for the query."""
    from app.agent import claim_gate

    # 「打開YouTube，播放音樂」 is one request (claim_gate): read with the comma, 「幫我開
    # YouTube，放一首周杰倫的歌」 searched for 「歌」.
    m = claim_gate.one_place_one_action((message or "").strip())
    if not m:
        return None
    if _PLAY_NOUN_RE.search(m) or (_HOW_TO_RE.search(m) and not _URL_RE.search(m)):
        return None
    if _ASKS_ABOUT_WHAT_PLAYS_RE.search(m):
        return None
    if _LOCAL_FILE_RE.search(m) or (_WORK_ON_IT_RE.search(m) and not _STRONG_PLAY_RE.search(m)):
        return None
    m = _request_part(m)
    m, longer = _said_the_way_people_ask(m)
    # 「好，播一首音樂」「對，播周杰倫」「那幫我放首歌」: the word that answers the last
    # reply kept the fast route from seeing the request, and the model drove the browser
    # for almost a minute instead of ~5 s (owner, 2026-11-05: 「執行速度也要快一點」).
    m = _LEAD_ACK_RE.sub("", m).strip() or m
    leave_it = bool(_LEAVE_IT_TO_YOU_RE.search(m))
    if leave_it:
        m = _LEAVE_IT_TO_YOU_RE.sub("", m).strip(" ，,")
    target = _build_target(m)
    if target is not None and target.get("kind") == "search":
        target = dict(target, leave_it=leave_it,
                      wants_list=bool(_WANTS_TO_CHOOSE_RE.search(message or "")))
        raw_query = target.get("query", "")
        cleaned = (_LEAD_FILLER.sub("", raw_query).strip()
                   or _bare_category(raw_query) or raw_query)
        if cleaned != target.get("query"):
            target.update(query=cleaned, url=_yt_search_url(cleaned))
        if longer and target.get("query") and "小時" not in target["query"]:
            q = target["query"] + " 一小時"
            target.update(query=q, url=_yt_search_url(q), music_intent=True)
    return target


# How music is asked for when nobody says 「播放 X」 (installed log, 2026-12-01 / 12-04):
# 「我要聽搖滾樂，時間長一點」 reached the model and stalled two minutes, 「幫我找一個，搖滾樂
# 時間長一點」 opened a web search for those words, 「幫我安靜的播放一首音樂」 searched YouTube
# for 「安靜的播放一首音樂」.
_LONGER_RE = re.compile(r"[，,、\s]*(?:時間|播放時間|長度)?(?:長|久)一點(?:的)?|[，,、\s]*(?:要)?(?:很長|長版|長一點)的?$")
_FIND_MUSIC_RE = re.compile(r"^(?:幫我|請|麻煩)?(?:找|搜尋|搜)(?:一個|一首|一些|個|首|點)?[，,、\s]*")
_HOW_BEFORE_PLAY_RE = re.compile(r"^(?:幫我|請|麻煩)?([一-鿿]{1,4})的(?:播放|撥放|播|放)(?:一首|一下|首|點)?")


def _said_the_way_people_ask(m: str) -> tuple[str, bool]:
    """(the request with the play words where the route looks for them, whether a long one
    was asked for). Only for music: anything else comes back as it was."""
    text = (m or "").strip()
    musical = any(w in text.lower() for w in _MUSIC_INTENT_WORDS) or any(
        w in text for w in ("搖滾", "流行", "抒情", "爵士", "饒舌", "嘻哈", "電音"))
    if not musical:
        return text, False
    longer = bool(_LONGER_RE.search(text))
    if longer:
        text = _LONGER_RE.sub("", text).strip(" ，,、")
    found = _FIND_MUSIC_RE.match(text)
    if found and text[found.end():]:
        text = "播放" + text[found.end():]
    how = _HOW_BEFORE_PLAY_RE.match(text)
    if how:
        text = "播放" + how.group(1) + "的" + text[how.end():]
    # 「我要聽搖滾樂」 with the wish in front: the route reads 聽 after a wish word.
    text = re.sub(r"^(?:我)?(?:想要|想|要)聽", "播放", text)
    return text, longer


_WISH_FOR_MUSIC_RE = re.compile(
    r"^(?:我)?(?:想要|想|要|換|換一下|換個|換點|換首|來點|來些|來個|來首|給我)?\s*"
    r"([一-鿿A-Za-z0-9]{0,8}?)\s*(?:的)?\s*(音樂|歌曲|歌|bgm|BGM)\s*(?:吧|啦|喔|好了)?[。！!～~\s]*$")
# Words before 歌 / 音樂 that are not a kind of music.
_NOT_A_KIND = {"這", "那", "這首", "那首", "什麼", "哪首", "誰的", "你的", "我的", "好", "一首", "首", "點",
               "這個", "那個", "什麼樣", "怎樣", "你", "我", "他", "她", "誰", "啥", "哪", "它", "妳"}


def _build_target(m: str) -> Optional[dict]:
    clean_zh = _clean_zh_target(m)
    if clean_zh and clean_zh.get("kind") == "not_youtube":
        return None
    if clean_zh is not None:
        bare = _without_pointing(clean_zh.get("query", ""))
        if bare != clean_zh.get("query", ""):
            if not bare:
                return None
            clean_zh = dict(clean_zh, query=bare, vague=True,
                            url=_yt_search_url(bare))
        return clean_zh
    core = _POLITE.sub("", m).strip()
    has_cue = (any(core.startswith(c) for c in _STRONG_CUES)
               or (any(w in m.lower() for w in _MEDIA_WORDS)
                   and any(core.startswith(c) for c in _WEAK_CUES)))
    # A link: open it directly if it's YouTube, or if it came with a play cue.
    um = _URL_RE.search(m)
    if um:
        url = um.group(0).rstrip("，。、！？)）」")
        if _YT_RE.search(url) or has_cue:
            return {"kind": "url", "url": url, "query": ""}
        return None  # a bare non-YouTube link is not this skill's job
    # Strip a leading 「去/上/打開 + youtube」navigation prefix so the play cue lands at
    # the start (「去YOUTUBE播放音樂」→「播放音樂」). Only fires when a platform follows,
    # so it never weakens the imperative-at-start false-trigger defence.
    stripped = _NAV_PREFIX.sub("", core).strip()
    nav_stripped = stripped != core
    if not nav_stripped:
        platform_stripped = _PLATFORM_PREFIX.sub("", core).strip()
        nav_stripped = platform_stripped != core
        stripped = platform_stripped
    # 「打開youtube 我想看新聞直播」 (owner's other computer, 2026-10-25): the wish before
    # the cue hid it, nothing claimed the turn and the model drove the browser until the
    # turn ran out of time. 我想 / 我要 / 想要 are not part of what to play.
    core = _I_WANT.sub("", stripped).strip()
    # A keyword: the cue must be a leading imperative (播 X / 放 X的歌 …).
    for cue in sorted(_STRONG_CUES, key=len, reverse=True):
        if core.startswith(cue):
            return _target_from_rest(core[len(cue):])
    # With YouTube named, 看 / 聽 something there is to play it: 「打開YOUTUBE 我要看最新新聞」.
    # 放 + a file or a place is putting something somewhere: 「放精選照片到桌面」.
    if (any(w in m.lower() for w in _MEDIA_WORDS) and not _PUTS_A_FILE_RE.search(m)) or nav_stripped:
        for cue in _WEAK_CUES:
            if core.startswith(cue):
                if cue == "放" and core.startswith("放鬆"):
                    continue
                return _target_from_rest(core[len(cue):])
    # A wish for a kind of music with no verb in front: 「我要工作音樂」「換工作音樂」
    # 「流行的歌」 reached the model with no browser tools (replay, 2026-11-07).
    wish = _WISH_FOR_MUSIC_RE.match(_POLITE.sub("", m).strip())
    if wish and not _HOW_TO_RE.search(m):
        kind = (wish.group(1) or "").strip()
        noun = wish.group(2)
        if kind and kind not in _NOT_A_KIND:
            q = kind + ("音樂" if noun in ("音樂", "bgm", "BGM") else "歌")
            return _search_target(q)
        return {"kind": "search", "url": _yt_search_url("音樂"), "query": "音樂", "vague": True,
                "music_intent": True}
    if nav_stripped:
        q = _clean_query(core)
        if q and (has_music_intent(q) or is_vague_query(q) or any(w in q for w in ("熱血", "搖滾"))):
            return _search_target(q)
        category = _bare_category(core)
        if category:
            return {
                "kind": "search",
                "url": _yt_search_url(category),
                "query": category,
                "vague": True,
                "music_intent": True,
            }
    return None


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    from app.agent.skills import calculate as calc
    from app.agent.skills import file_browse as fb
    from app.agent.skills import make_table as mt
    from app.agent.skills import read_document as rd
    from app.agent.skills import routine_reminder as routine
    from app.agent.skills import style_learning_from_paste as paste

    msg = message or ""
    if paste._eligible(msg, context) or routine._eligible(msg, context):
        return False
    if calc._eligible(msg, context) or mt._eligible(msg, context):
        return False
    if rd._eligible(msg, context) or fb._eligible(msg, context):
        return False
    return build_target(msg) is not None


# A video's title as a person would say it. 「現在播：Best Music Rock N Roll 🎸 Rock N Ride 🔥
# Screaming Wheels | Rock N' Roll Across the States」 was read out whole (2026-11-20): the
# part before a 「|」 / 「｜」 / 「~」 is the name, emoji and hashtags are decoration.
_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")
_TITLE_CUT_RE = re.compile(r"\s*(?:[|｜~～]|\s-\s(?=.*\s-\s)|#)")


_VIDEO_WORDS_RE = re.compile(r"[\s(（\[]*(?:official\s*(?:music\s*)?(?:mv|video)|官方\s*(?:完整\s*)?(?:mv|版)"
                             r"|\bmv\b|lyrics?(?:\s*video)?|動態歌詞|歌詞版)[)）\]]*\s*$", re.I)


def short_title(title: str, limit: int = 32) -> str:
    t = _EMOJI_RE.sub("", str(title or "")).strip()
    t = _TITLE_CUT_RE.split(t, maxsplit=1)[0].strip(" ，,。.-–—:：")
    t = _VIDEO_WORDS_RE.sub("", t).strip(" ，,。.-–—:：")
    t = re.sub(r"\s{2,}", " ", t)
    if len(t) <= limit:
        return t
    cut = t[:limit - 1]
    if " " in cut and re.match(r"[A-Za-z]", t[limit - 1:limit] or ""):
        cut = cut.rsplit(" ", 1)[0]            # never inside an English word
    return cut.rstrip() + "…"


def run(message: str, conversation_id: str) -> Optional[dict]:
    import time

    from app.agent import persona
    from app.browser import youtube_search

    started = time.perf_counter()
    t = build_target(message or "")
    if t is None:
        return None
    prefix = persona.current_address_prefix()
    query = t.get("query", "")
    if t["kind"] == "search" and query.strip().lower() in _NAMES_NO_VIDEO:
        # 「幫我播放影片」 names nothing to play: a search for the word 「影片」 played a
        # stranger's drama (installed log, 2026-11-15 - and what had been SAID was
        # 「播放音樂」, heard wrong). Asked, in one line, instead of guessed.
        from app.agent import progress

        return {"status": progress.NEEDS_USER_ATTENTION,
                "friendly_message": prefix + "要播哪一種影片？說個主題或名字我就播；要聽歌就說「播放音樂」。",
                "steps": [], "confirmation": None, "context_update": {},
                "meta": {"reason": "youtube_play_needs_subject", "tool_loop": False}}
    # A play started while the one 小言 started before is still up takes its place: the
    # tab is reused when it is in front, and closed when the new one opened beside it.
    again = {"reuse_if_title": "YouTube", "replaces": _last_title(conversation_id),
             "replaces_tab": str((_LAST_PLAY.get(conversation_id or "") or {}).get("tab_id") or "")} \
        if has_recent_play(conversation_id) else {}

    # 「放音樂」 with no kind named, from someone who asks for 工作音樂 day after day:
    # the kind they usually name is played, and the reply says so (usage_habits). Not
    # when they ask for a surprise, for something else, or to choose from a list.
    if (t["kind"] == "search" and query.strip().lower() in _NO_KIND_NAMED
            and not t.get("wants_list") and not _WANTS_ANOTHER_RE.search(message or "")):
        from app.agent import usage_habits

        usual = usage_habits.usual_music()
        if usual:
            t = {**t, **_search_target(usual), "usual": True}
            query = usual

    # A given link -> open directly.
    if t["kind"] == "url":
        return _navigate_and_reply(t["url"], "url", query, t, prefix,
                                   started=started)

    if _NEWEST_RE.search(message or ""):
        # 「最新」 is YouTube's own newest-first order, played from the top - not a
        # pick by relevance or taste (owner, 2026-10-15: 「看到甚麼最新 開什麼」).
        bare = _NEWEST_RE.sub("", query).strip(" 的") or query
        from app.agent import site_catalog

        newest_page = site_catalog.newest_search_url("youtube", bare)
        t = {**t, "query": bare, "url": newest_page or t.get("url"), "newest": True}
        cands = youtube_search.fetch_results(bare, newest=True)
        _clear_pending(conversation_id)
        t = {**t, "search_count": 1, "candidate_count": len(cands)}
        if not cands:
            return _navigate_and_reply(t["url"], "search_fallback", bare, t, prefix,
                                       started=started, **again)
        vid = cands[0]["video_id"]
        env = _navigate_and_reply(youtube_search.watch_url(vid), "play_first", bare,
                                  {**t, "title": _title_of(cands, vid)}, prefix,
                                  started=started, **again)
        from app.agent import progress

        if env.get("status") == progress.DONE:
            _remember_play(conversation_id, bare, cands, vid, t, tab_id=_tab_of(env))
        return env

    cands = youtube_search.fetch_results(query)
    # Only a user who asks to choose gets a list. A vague or 「隨機」 request is
    # played: the owner answered the list with 「你不用問我要哪一首」.
    if t.get("wants_list") and len(cands) >= 2:
        return _list_for_pick(cands[:5], query, conversation_id, prefix)

    _clear_pending(conversation_id)       # a fresh play supersedes any pending list
    t = {**t, "search_count": 1, "candidate_count": len(cands)}
    if not cands:
        return _navigate_and_reply(t["url"], "search_fallback", query, t, prefix,
                                   started=started, **again)
    vid = youtube_search.pick_best(cands, music_intent=t.get("music_intent", False))
    if vid and (t.get("leave_it") or t.get("vague")):
        vid = _pick_one_of_the_good(cands, vid, music_intent=t.get("music_intent", False))
        t = {**t, "picked": True}
    if not vid:
        return _navigate_and_reply(t["url"], "search_fallback", query, t, prefix,
                                   started=started, **again)
    env = _navigate_and_reply(youtube_search.watch_url(vid), "play_first", query,
                              {**t, "title": _title_of(cands, vid)}, prefix, started=started, **again)
    from app.agent import progress

    if env.get("status") == progress.DONE:
        _remember_play(conversation_id, query, cands, vid, t, tab_id=_tab_of(env))
        # A kind the owner NAMED is what 「放音樂」 will mean later; one played because
        # it was the usual teaches nothing new (it would only confirm itself).
        if t.get("music_intent") and not t.get("usual"):
            from app.agent import usage_habits

            usage_habits.note_music(query)
    return env


# A surprise, or something other than what is playing: 「放音樂」 said this way is never
# answered with the usual kind.
_WANTS_ANOTHER_RE = re.compile(r"隨機|隨便|隨意|別的|其他|其它|不一樣|不同|新的|沒聽過|換|重新|再來"
                               # ...or points back at something played: 「播放剛剛的音樂」 is
                               # that one, not the kind usually asked for (review, 2026-11-11).
                               r"|剛剛|剛才|上次|上一|之前|同一|那首|這首|繼續")
# Words that name NO kind. 輕音樂 / 純音樂 / 背景音樂 are kinds: 「播放輕音樂」 was answered with
# 工作音樂 and 「你沒說要哪一種」 (review, 2026-11-11).
_NO_KIND_NAMED = frozenset({"音樂", "歌", "歌曲", "bgm", "music"})
# ... and words that name no video at all.
_NAMES_NO_VIDEO = frozenset({"影片", "視頻", "video", "videos", "一部影片", "一支影片", "個影片"})


# ── 「換一首」 ────────────────────────────────────────────────────────────────
# The reply to a picked song says 「想換就說『換一首』」, but nothing handled it:
# 「換一首」 went to the media keys, and on a single YouTube video 「next track」
# did not change the song while the reply said 「已經幫你切到下一首」. The songs
# this search found are kept, so 「換一首」 plays another good one.
NEXT_SONG_WINDOW_S = 3 * 3600
_LAST_PLAY: dict[str, dict] = {}


def _remember_play(conversation_id: str, query: str, cands: list, vid: str, t: dict,
                   *, tab_id: str = "") -> None:
    import time

    _LAST_PLAY[conversation_id or ""] = {
        "query": query, "cands": list(cands or []), "played": [vid],
        "music_intent": bool(t.get("music_intent")), "at": time.time(), "tab_id": tab_id}


def _tab_of(env: dict) -> str:
    """The identity of the tab the song plays in (the browser tool reports it)."""
    return str(((env or {}).get("meta") or {}).get("tab_id") or "")


def _query_like(seed: dict) -> str:
    """A search for more music like what is playing: its channel, else its title."""
    import re

    artist = str(seed.get("artist") or "").strip()
    if artist and not artist.lower().endswith("- topic"):
        return f"{artist} 音樂"[:60]
    title = re.sub(r"[「」【】\[\]()（）|｜☕♪♫★☆~～]+", " ", str(seed.get("title") or ""))
    title = re.sub(r"\s+", " ", title).strip()
    return title[:40]


def play_like(conversation_id: str, hint: str) -> Optional[dict]:
    """「換一首，要可以安靜工作的」: a new search for what the owner described,
    replacing the song that is playing in the same tab."""
    import time

    from app.browser import youtube_search

    hint = (hint or "").strip()
    if not hint:
        return None
    query = hint if any(w in hint for w in ("音樂", "歌", "曲", "BGM", "bgm", "playlist")) \
        else f"{hint} 音樂"
    cands = youtube_search.fetch_results(query, limit=12)
    if not cands:
        return None
    _LAST_PLAY[conversation_id or ""] = {"query": query, "cands": cands, "played": [],
                                         "music_intent": True, "at": time.time()}
    return next_song(conversation_id)


def _last_title(conversation_id: str) -> str:
    """The title of what 小言 last started playing in this conversation."""
    last = _LAST_PLAY.get(conversation_id or "") or {}
    played = last.get("played") or []
    return next((str(c.get("title") or "") for c in last.get("cands") or []
                 if played and c.get("video_id") == played[-1]), "")


def has_recent_play(conversation_id: str) -> bool:
    import time

    last = _LAST_PLAY.get(conversation_id or "")
    return bool(last) and time.time() - float(last.get("at") or 0) <= NEXT_SONG_WINDOW_S


def next_song(conversation_id: str, seed: Optional[dict] = None) -> Optional[dict]:
    """Another song from the last YouTube search. Without one, `seed` (the media
    session that is playing: title + channel) starts a search for more like it.
    None when there is nothing to go on."""
    import time

    from app.agent import persona, progress
    from app.browser import youtube_search

    if not has_recent_play(conversation_id):
        if not seed:
            return None
        query = _query_like(seed)
        if not query:
            return None
        now_title = str(seed.get("title") or "")
        cands = [c for c in youtube_search.fetch_results(query, limit=12)
                 if str(c.get("title") or "") != now_title]
        _LAST_PLAY[conversation_id or ""] = {"query": query, "cands": cands, "played": [],
                                             "music_intent": True, "at": time.time()}
    last = _LAST_PLAY[conversation_id or ""]
    prefix = persona.current_address_prefix()
    query, played = last["query"], last["played"]
    remaining = [c for c in last["cands"] if c.get("video_id") not in played]
    if not remaining:
        fresh = youtube_search.fetch_results(query, limit=16)
        remaining = [c for c in fresh if c.get("video_id") not in played]
        last["cands"] = list(last["cands"]) + remaining
    best = youtube_search.pick_best(remaining, music_intent=last["music_intent"]) if remaining else None
    vid = _pick_one_of_the_good(remaining, best, music_intent=last["music_intent"]) if best else None
    if not vid:
        return {"status": progress.PARTIAL,
                "friendly_message": prefix + f"「{query}」這批我都幫你放過了，想換什麼風格？",
                "steps": [], "confirmation": None, "context_update": {},
                "meta": {"reason": "youtube_next_song_exhausted", "tool_loop": False}}
    title = next((str(c.get("title") or "") for c in remaining if c.get("video_id") == vid), "")
    # The song this one replaces (the last one 小言 itself started here).
    before = next((str(c.get("title") or "") for c in last["cands"]
                   if played and c.get("video_id") == played[-1]), "") or str((seed or {}).get("title") or "")
    env = _navigate_and_reply(youtube_search.watch_url(vid), "play_next", query,
                              {"query": query, "title": title}, prefix, reuse_if_title="YouTube",
                              replaces=before, replaces_tab=str(last.get("tab_id") or ""))
    if env.get("status") == progress.DONE:
        played.append(vid)
        last["at"] = time.time()
        last["tab_id"] = _tab_of(env) or str(last.get("tab_id") or "")
    return env


def _tab_words(title: str, limit: int = 3) -> str:
    """The first words of a song's title that a tab of it is sure to carry: the pieces
    with letters or characters in them (an emoji or a bullet between them may be written
    differently in the tab's own name)."""
    words = [w for w in str(title or "").split() if any(ch.isalnum() for ch in w)]
    return " ".join(words[:limit])


def _close_the_song_replaced(old_title: str, new_title: str, *,
                             old_tab: str = "", new_tab: str = "") -> tuple[bool, dict | None]:
    """「換一首」 opened the next song in a new tab: the tab of the song it replaces is
    closed, wherever in the browser it is. (closed?, the step for the record.)

    The owner (2026-11-14): 「換一首 應該原本的就要關閉」 - the reply only said 「舊的那首
    如果還在播，跟我說暫停」, two songs played at once, and the tab was in another window
    than the one 小言 then looked in. Never closed when the words would also fit the new
    song's tab (the same title twice)."""
    from app.agent import executor

    if old_tab and old_tab != new_tab:
        # The tab itself: YouTube moves on to the next video and renames it, and the title
        # 小言 remembered was 「not found」 (installed log, 2026-11-15 12:22).
        args = {"tab_id": old_tab}
    else:
        words = _tab_words(old_title)
        if len(words) < 4 or all(w.casefold() in str(new_title or "").casefold() for w in words.split()):
            return False, None
        args = {"title": words}
    try:
        res = executor.run_tool("browser_close_tab", args, confirmed=False)
    except Exception:  # noqa: BLE001 - the new song plays either way
        return False, None
    ok = bool(res.success and getattr(res, "verified", False))
    return ok, {"tool": "browser_close_tab", "success": bool(res.success), "verified": ok,
                "error_type": getattr(res, "error_type", ""),
                "summary": getattr(res, "summary", "") or getattr(res, "error_message", "")}


def _navigate_and_reply(url: str, mode: str, query: str, t: dict, prefix: str,
                        *, started: float | None = None, reuse_if_title: str = "",
                        replaces: str = "", replaces_tab: str = "") -> dict:
    import time

    from app.agent import executor, progress

    first_action_ms = int((time.perf_counter() - (started or time.perf_counter())) * 1000)
    nav_args = {"url": url, "reuse_playing_on": "YouTube"}
    if reuse_if_title:
        nav_args["reuse_if_title"] = reuse_if_title
    res = executor.run_tool("browser_navigate", nav_args, confirmed=False)
    step = {"tool": "browser_navigate", "success": bool(res.success),
            "verified": bool(getattr(res, "verified", False)),
            "error_type": getattr(res, "error_type", ""),
            "summary": (getattr(res, "summary", "")
                        or getattr(res, "error_message", ""))}
    if not res.success:
        return {"status": progress.PARTIAL,
                "friendly_message": prefix + "我打不開 YouTube，瀏覽器那邊好像有狀況，你再試一次或看一下瀏覽器。",
                "steps": [step], "confirmation": None, "context_update": {},
                "metrics": {"llm_rounds": 0, "tool_calls": 1,
                            "time_to_first_action_ms": first_action_ms},
                "meta": {"reason": "youtube_play_failed", "error_type": res.error_type,
                         "mode": mode, "target": {**t, "url": url}}}
    extra_steps: list[dict] = []
    # Said when the kind was 小言's own choice from what the owner usually asks for.
    usual = "你沒說要哪一種，我照你平常聽的，" if t.get("usual") else ""
    if mode == "play_first" and t.get("picked"):
        # 「幫你挑了一首「工作音樂」」 read as a song called 工作音樂: name what is playing.
        title = short_title(str(t.get("title") or ""))
        if title:
            friendly = prefix + usual + f"放了「{title}」，不合口味就說「換一首」。"
        else:
            friendly = prefix + usual + f"幫你挑了一首{query}播起來了，想換就說「換一首」。"
    elif mode == "play_first":
        friendly = prefix + usual + f"幫你直接播「{query}」的第一支了。"
    elif mode == "play_pick":
        friendly = prefix + f"好，幫你播這個了：{query}。"
    elif mode == "play_next":
        opened = str(((getattr(res, "data", None) or {}).get("opened_in")) or "")
        song = short_title(str(t.get("title") or ""))
        friendly = prefix + (f"換成「{song}」了。" if song else f"換了另一首{query}。")
    elif mode == "search_fallback":
        friendly = prefix + f"第一支我沒抓到，先幫你開了「{query}」的 YouTube 搜尋結果，點第一個就能看。"
    else:  # a given link
        friendly = prefix + "幫你打開這個 YouTube 連結了。"
    opened = str(((getattr(res, "data", None) or {}).get("opened_in")) or "")
    if replaces and opened == "new_tab" and mode in ("play_next", "play_first", "search_fallback"):
        # Two songs at once: what this one replaces is closed (owner, 2026-11-14: 「換一首
        # 應該原本的就要關閉」; 2026-11-15: three plays in a row left three tabs).
        closed, close_step = _close_the_song_replaced(
            replaces, str(t.get("title") or ""), old_tab=replaces_tab,
            new_tab=str(((getattr(res, "data", None) or {}).get("tab_id")) or ""))
        if close_step:
            extra_steps.append(close_step)
        gone_already = bool(close_step) and close_step.get("error_type") == "tab_not_found"
        if closed:
            friendly += "（原本那首的分頁我關掉了。）"
        elif close_step and not gone_already:
            friendly += "（開在新分頁；原本那首的分頁我沒關成，如果還在播，跟我說「把原本那首關掉」。）"
    task_context = {
        "search_count": int(t.get("search_count") or 0),
        "candidate_count": int(t.get("candidate_count") or 0),
        "mode": mode,
    }
    return {"status": progress.DONE, "friendly_message": friendly,
            "steps": [step, *extra_steps], "confirmation": None,
            "context_update": {"task_context": task_context},
            "metrics": {"llm_rounds": 0, "tool_calls": 1 + len(extra_steps),
                        "time_to_first_action_ms": first_action_ms},
            "meta": {"reason": "youtube_play", "tool_loop": False, "mode": mode,
                     "target": {**t, "url": url},
                     "tab_id": str(((getattr(res, "data", None) or {}).get("tab_id")) or ""),
                     # what the tab will be called, for the quick 「is it playing」 look
                     "playing_title": str(t.get("title") or "") if mode.startswith("play")
                     else ""}}


def _title_of(cands: list, vid: str) -> str:
    return next((str(c.get("title") or "") for c in cands or []
                 if c.get("video_id") == vid), "")


def _pick_one_of_the_good(cands: list[dict], best: str, *, music_intent: bool) -> str:
    """A different good one each time: random among the well-ranked few."""
    import random

    from app.browser import youtube_search

    good = []
    pool = list(cands[:8])
    while pool and len(good) < 3:
        vid = youtube_search.pick_best(pool, music_intent=music_intent)
        if not vid:
            break
        good.append(vid)
        pool = [c for c in pool if c.get("video_id") != vid]
    return random.choice(good) if good else best


def _list_for_pick(cands: list[dict], query: str, conversation_id: str, prefix: str) -> dict:
    from app.agent import progress
    from app.db import database

    ts = database.get_task_state(conversation_id) or {}
    import time as _time

    ts["youtube_candidates"] = [{"video_id": c["video_id"], "title": c.get("title", "")}
                                for c in cands]
    ts["youtube_candidates_at"] = _time.time()
    database.save_task_state(conversation_id, ts)
    # The newest list is the one 「選第二個」 means: an older news list was still held and
    # the news route (which runs first) opened its second article instead of the video.
    from app.agent import router_state

    router_state.LAST_CANDIDATES.pop(conversation_id, None)
    lines = [prefix + f"「{query}」我找到這幾個，要播第幾個跟我說："]
    for i, c in enumerate(cands, start=1):
        lines.append(f"{i}. {c.get('title') or c['video_id']}")
    return {"status": progress.DONE, "friendly_message": "\n".join(lines),
            "steps": [], "confirmation": None, "context_update": {},
            "metrics": {"llm_rounds": 0, "tool_calls": 1},
            "meta": {"reason": "youtube_play", "tool_loop": False, "mode": "list",
                     "count": len(cands)}}


def _clear_pending(conversation_id: str) -> None:
    from app.db import database

    ts = database.get_task_state(conversation_id) or {}
    if ts.pop("youtube_candidates", None) is not None:
        database.save_task_state(conversation_id, ts)


# ── phase 2: the user picks one of the listed candidates -> play it ──────────
# Accept BOTH ASCII digits and Chinese numerals — 「第二個」(二, not 2) is the natural
# way to pick, and parsing it here is what keeps the pick on the fast direct-URL path
# (run_pick → watch_url) instead of dropping to the slow visual loop.
_NUMTOK = r"([0-9]+|[一二兩三四五六七八九十]+)"
_PICK_RE = re.compile(r"第\s*" + _NUMTOK + r"\s*[個个支首部]?"
                      r"|^\s*" + _NUMTOK + r"\s*$"
                      r"|播\s*第?\s*" + _NUMTOK)


def _to_int(tok: str) -> Optional[int]:
    """Parse a pick token — ASCII digits or a Chinese numeral (一..十, 兩, 十一..九十九)."""
    from app.agent import zh_numbers

    return zh_numbers.to_int(tok)


def resolve_pick(message: str, candidates: list[dict]) -> Optional[dict]:
    """Map 「播第3個 / 第三支 / 第二個 / 3 / 二」to one of the listed candidates, or None."""
    if not candidates:
        return None
    m = (message or "").strip()
    mi = _PICK_RE.search(m)
    if mi:
        tok = next((g for g in mi.groups() if g), None)
        n = _to_int(tok) if tok else None
        if n and 1 <= n <= len(candidates):
            return candidates[n - 1]
    # title substring match (longest listed title contained in the message)
    best = None
    for c in candidates:
        title = (c.get("title") or "").strip()
        if title and title in m:
            if best is None or len(title) > len(best.get("title", "")):
                best = c
    if best is not None:
        return best
    # Weakest form, checked last: the user points instead of naming. After a list was
    # read out, 「播放這首音樂」 means the top one - it used to fall through to a
    # fresh search for the literal words 這首音樂. One vocabulary, shared with
    # understanding, so 換一個 (negation) still does NOT resolve to the same candidate.
    from app.agent import understanding

    ref = understanding.resolve_implicit_context(m, {"last_candidates": candidates})
    if ref.get("reference_type") == "demonstrative":
        return candidates[0]
    return None


def run_pick(conversation_id: str, message: str) -> Optional[dict]:
    """State-gated: only when a youtube candidate list is pending and the message
    names one -> play that one. Returns None otherwise (nothing else affected)."""
    from app.agent import persona
    from app.browser import youtube_search
    from app.db import database

    import time as _time

    ts = database.get_task_state(conversation_id) or {}
    cands = ts.get("youtube_candidates")
    if not cands:
        return None
    shown_at = ts.get("youtube_candidates_at")
    if shown_at and _time.time() - float(shown_at) > 3600:
        return None              # a list from more than an hour ago is not what 「第二個」 means
    pick = resolve_pick(message, cands)
    if pick is None:
        return None
    ts.pop("youtube_candidates", None)
    database.save_task_state(conversation_id, ts)
    title = pick.get("title") or pick["video_id"]
    return _navigate_and_reply(youtube_search.watch_url(pick["video_id"]), "play_pick",
                               title, {"kind": "pick", "title": pick.get("title") or ""},
                               persona.current_address_prefix())


SKILL = SkillSpec(
    name="youtube_play",
    intent_description=(
        "使用者要『播放/觀看/收聽』某個東西(歌、藝人、MV、影片、關鍵字),或給了一個 YouTube "
        "連結。小言用網址直接打開 YouTube 搜尋結果頁(或該連結),不用視覺找畫面、不點擊。"
    ),
    trigger_examples={
        "positive": ["播周杰倫的稻香", "播放五月天", "幫我播 lofi 音樂", "放一首告白氣球",
                     "聽周杰倫的歌", "看蔡依林的 MV", "https://youtu.be/dQw4w9WgXcQ"],
        "negative": ["列出我桌面的檔案", "幫我讀 C:\\a\\報表.xlsx", "幫我算平均 35 42",
                     "把這些整理成表格 A\t1", "聽說你會做表格", "看一下 D:\\work 裡有什麼"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=("browser_navigate",),
    steps=Steps.deterministic(HANDLER),
    output_contract="youtube_open",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=64,
    enabled=True,
    kind="tool",
    tier=2,
    intent_key="youtube_play",
    requested_actions=("play_media",),
)
# Eligibility + execution here; the router dispatches `run` on a tier-2 gate (both the
# /api/chat and /api/chat/stream paths). Registered by registry.ensure_loaded().
