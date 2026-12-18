"""Task Understanding (§2–§4, §16) — the ONE module that turns a raw, fuzzy,
often-elliptical user utterance into a structured request the agent loop can act
on, plus a clarify decision and a goal-mismatch detector.

Site-agnostic and heuristic (no LLM call here): it produces structured DEFAULTS
and resolves ellipsis from context so the loop sends the model a clean goal
instead of re-deriving meaning every round. The LLM remains the decision maker
and may override. This composes the existing goal_normalizer + text_match rather
than duplicating them.

Public API:
    understand(text, context) -> dict            # the §2 understanding object
    resolve_implicit_context(text, context) -> dict
    should_clarify(understanding, candidates, risk) -> dict
    detect_goal_mismatch(understanding, tool_result, user_text) -> dict
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.agent import goal_normalizer
from app.agent.text_match import relevance

# --- intent vocabulary (reuses goal_normalizer's sets where possible) ---
_RESEARCH = ("調查", "研究", "查一下", "查查", "查詢", "整理", "比較", "分析", "實價登錄",
             "行情", "資料", "賣多少", "多少錢", "成交", "房價", "單價", "均價", "賣多",
             "report", "research", "investigate")
_ORGANIZE = ("整理好", "歸檔", "分類", "整理檔案", "檔案整理", "整理分類",
             "organize", "tidy")
_SAVE = ("存起來", "存檔", "儲存", "save", "存到", "另存")

# Provider-free semantic task classes. These are broad user goals, not examples or
# site rules: consequential decisions deserve reasoning; creative deliverables need
# composition; financial timing/advice is high-stakes reasoning even without an
# external side effect.
_DECISION_FRAMES = ("值不值得", "適不適合", "該不該", "要不要", "是否應該",
                    "幫我評估", "評估一下", "比較利弊", "分析利弊", "比較優缺點",
                    "優缺點")
_OPTION_NOUNS = (
    "平台", "社群", "管道", "渠道", "方式", "方法", "選項", "方案",
    "網站", "工具", "廣告", "推廣",
)
_OPTION_CUES = (
    "有哪些", "有什麼", "有那些", "哪一些", "哪些", "推薦",
    "還有哪些", "還有什麼", "除此之外", "除了這些", "除了上述",
)
_CREATIVE_VERBS = ("幫我想", "幫我取", "取", "命名", "發想", "設計", "提出")
_CREATIVE_OUTPUTS = ("名稱", "名字", "品牌", "標題", "文案", "口號", "點子", "方案")
_FINANCE_TOPICS = ("股票", "基金", "投資", "買股", "進場", "退場", "加碼", "停損")
_FINANCE_JUDGMENT = ("適合", "時機", "該不該", "要不要", "可以買", "值得買")

# Taiwan address components (generic, not a single site). City/county names are
# all two characters + 市/縣 (桃園市, 新北市, 宜蘭縣…); pin to exactly two so a
# preceding verb like 調查 isn't swallowed into the match.
# The same words that are not districts are not cities either: 「問房市」 parsed as a
# city called 問房市, because the pattern is any two characters before 市. The
# district rule already excluded these; the city rule never did.
_ADDR_CITY = re.compile(r"([一-鿿]{2}(?:市|縣))")
# No end-of-text guard: the city is matched first and `pos` moves past it, so a
# district cannot re-match it. The guard instead blocked every district that ends
# the sentence - 「這大安區」, 「換信義區」, and 竹北市 in 新竹縣竹北市.
_ADDR_DISTRICT = re.compile(r"([一-鿿]{1,4}(?:區|鄉|鎮|市))")
_ADDR_ROAD = re.compile(r"([一-鿿0-9]{1,8}(?:路|街|大道))")
_ADDR_SECTION = re.compile(r"((?:[一二三四五六七八九十\d]{1,3})段)")
_ADDR_LANE = re.compile(r"((?:\d{1,4})巷)")
_ADDR_ALLEY = re.compile(r"((?:\d{1,4})弄)")
_ADDR_NUMBER = re.compile(r"((?:\d{1,5})號)")
_NON_LOCATION_DISTRICTS = {"房市", "股市", "樓市", "市場", "夜市", "都市"}
_NON_LOCATION_CITIES = _NON_LOCATION_DISTRICTS | {"房市", "股市", "樓市", "夜市", "都市", "超市"}
_NON_LOCATION_ROAD_TERMS = {
    "網路", "網絡", "線路", "通路", "思路", "出路", "套路", "回路",
    "電路", "水路", "航路", "鐵路", "道路",
    # Something one does, not somewhere one names: 「等一下去夜市逛街」. (Not 上街 / 馬路:
    # 頂上街 and 金馬路 are real streets.)
    "逛街",
}
# 「明天早上要開車去高雄，天氣跟路況要注意什麼」 (2026-10-25) named the road 「天氣跟路」
# and was asked which city it is in. The road pattern takes up to eight characters
# before 路, so the way to somewhere (去台中的路, 回台南的路上) and 路況 / 路線 / 路程
# read as street names. No street name holds 的 / 跟 / 去 / 往 / 走, and a 路 followed
# by 況 / 線 / 程 / 途 / 費 / 人 / 燈 / 標 is a word about roads, not the end of one.
_NOT_IN_A_STREET_NAME_RE = re.compile(r"[的跟去往走]|[那這哪]條")
# 「幫我去民生路附近的實價登錄」 (installed log, 2026-11-10): the 去 before the street made
# the whole match 「not a street」, so no road was read, nobody asked which city, and the
# model answered for 新竹's 民生路 to someone in 楊梅. What stands before 去 / 到 / 往 is
# how one gets there, not the street: the name is what follows (去台中的路 still holds 的
# and 去公司那條路 那條 - neither is a street name).
# 去年 / 往年 / 過去 are times, and 回去 / 出去 / 來往 are not on the way to a street:
# 「幫我查去年民生路的實價登錄」 would have named the road 「年民生路」 (review, 2026-11-11).
_GOES_THERE_RE = re.compile(r"去(?!年)|到|往(?![年來後前常])")


def _split_at_last(pattern: "re.Pattern[str]", text: str) -> tuple[str, str, str]:
    """(before, the match, after) at the LAST match; ("", "", text) when there is none."""
    last = None
    for last in pattern.finditer(text):
        pass
    if last is None:
        return "", "", text
    return text[:last.start()], last.group(0), text[last.end():]
_ROAD_WORD_AFTER_RE = re.compile(r"[況线線程途費人燈標]")

# Ordinal references: 第N個 / 第N家 / 第N筆 / 第N間, plus 上/下一個.
_ORDINAL_RE = re.compile(
    r"第\s*([0-9一二兩三四五六七八九十]+)\s*"
    r"(?:個|家|筆|間|項|則|篇|條|張|部|首|結果|連結)"
)
_NEXT_WORDS = ("下一個", "下一首", "下一筆", "下一家", "next")
_PREV_WORDS = ("上一個", "上一頁", "回上一頁", "previous", "back")
# Chinese points at things with a measure word, and only 個 was listed. A user
# who had just been read a list of songs said 「播放這首音樂」 and 小言 searched
# YouTube for the literal words 這首音樂 - the same shape as the image request that
# drew 呢.png. 首/部/篇/張/項/家/間 are how people refer to what was just offered.
_DEMONSTRATIVE = (
    "剛剛那個", "剛才那個", "之前那個", "那個", "剛剛的", "之前的", "上次的",
    "前面那個", "上面那個", "上面那篇", "最新那則", "最新那篇", "最新那個",
    "這首", "那首", "這部", "那部", "這篇", "那篇", "這張", "那張",
    "這項", "那項", "這家", "那家", "這間", "那間", "這個",
)
# 「把它改短一點」 resolved against nothing: 它 is the commonest pronoun there is and
# was missing, as were the measure-word forms people actually use for a document.
# 其它 ("other") contains 它, so the pronoun needs a guard rather than a substring test.
_PRONOUN_RE = re.compile(r"(?<!其)[它牠]")
_DEMONSTRATIVE_MEASURES = ("這份", "那份", "這封", "那封", "這件", "那件", "這本", "那本",
                           "這支", "那支", "這台", "那台")
_NEGATION = ("不是這個", "不要這個", "不是這", "不對", "換一個", "換一家", "換一首", "再換", "不要這")
_RETRY = ("再試一次", "再試", "重試", "再來一次", "try again")
# 「相關/更多/類似/其他」= 延續上一輪主題(真機:問「相關的新聞有嗎」被當成搜『無相關新聞』的亂碼)
_RELATED = (
    "相關的", "相關", "更多", "類似的", "類似", "同類", "其他的",
    "還有嗎", "還有沒有", "一樣的", "除此之外", "除了這些",
    "除了上述", "還有哪些", "還有什麼",
)
_LOOKUP_ONLY_RE = re.compile(
    r"^(?:(?:可以|能不能|可不可以)?(?:請|麻煩)?(?:你)?(?:幫我|幫忙)?"
    r"(?:查一下|查查|查詢一下|查詢|搜尋一下|搜尋|找一下|找找|找)"
    r"(?:一下|看看)?[吧嗎呢]?[。！？!?]*)$"
)


def _has(text: str, words) -> bool:
    t = (text or "").lower()
    return any(w.lower() in t for w in words)


def is_option_advice_request(text: str) -> bool:
    """True for requests that need compared options, not raw search results."""
    return _has(text, _OPTION_NOUNS) and _has(text, _OPTION_CUES)


_PROFILE_TEXT_RE = re.compile(r"自我介紹|自介|個人簡介|簡介|關於我|帳號介紹|個人檔案|bio", re.I)
_POST_NOUN_RE = re.compile(r"貼文|發文|po文|限動|動態|文章|推文")
_POSTS_AT_A_TIME = ("明天發", "晚上發", "早上發", "排程發", "定時發", "排程發布", "定時發布",
                     "排程貼", "定時貼")


def _schedules_a_post(text: str, context: Optional[dict] = None) -> bool:
    """A schedule word counts as scheduling a POST only with a post in sight: a platform,
    a post noun or verb, a publish word, or a draft already waiting to go out."""
    from app.agent import publish_intent as pi

    t = text or ""
    if (context or {}).get("has_pending_content"):
        return True
    if any(w in t for w in _POSTS_AT_A_TIME):
        return True
    platform = pi.detect_platform(t)
    return (pi._has_social_target(t, platform) or pi._has(t, pi._PUBLISH)
            or pi._has(t, pi._PUBLISH_COMMAND))


def lookup_subject_missing(text: str, context: Optional[dict] = None) -> bool:
    """True when a lookup verb has no subject to search for.

    A bare "幫我查一下" is not an elliptical reference: there is no "that",
    ordinal, retry, or related-result cue binding it to prior context.  Treating
    it as a continuation silently re-runs an old task, which is more surprising
    than asking one short question.
    """
    raw = re.sub(r"\s+", "", text or "")
    implicit = resolve_implicit_context(text, context or {})
    return bool(_LOOKUP_ONLY_RE.fullmatch(raw)) and not implicit.get("resolved")


# Filler/verb words stripped before address parsing so a road name doesn't absorb
# a preceding "幫我找一下…". Removed for parsing only; constraints (附近) are read
# from the original text beforehand.
_ADDR_NOISE = ("幫我", "幫忙", "麻煩", "我要", "我想", "找一下", "查一下", "查詢",
               "找找", "看看", "給我", "請", "幫", "一下", "最近", "附近", "周邊",
               "周圍", "賣多少", "多少錢", "多少", "成交", "查查", "查", "找", "賣多",
               # When, not where: 「去年民生路的實價登錄」 is 民生路 (and its 去 is no journey).
               "去年", "今年", "明年", "前年", "往年", "近年來", "近年", "過去", "上個月", "這個月")


def _strip_address_noise(text: str) -> str:
    out = text or ""
    for w in sorted(_ADDR_NOISE, key=len, reverse=True):
        out = out.replace(w, "")
    return out


def district_of_region(region: str) -> str:
    """The district inside a whole-region string such as 「桃園市楊梅區」.

    extract_address cannot: its district pattern refuses a match at end of text,
    and a bare region ends in 區. Matching directly is not enough either - the
    pattern takes up to four characters before 區 and swallowed the city, turning
    「桃園市楊梅區」 into district 園市楊梅區 and the address into 桃園市園市楊梅區.
    So the city comes off first."""
    import re as _re

    text = str(region or "").strip()
    city = _ADDR_CITY.search(text)
    if city:
        text = text[city.end():]
    # 竹北市, 頭份市 and the like are districts of a 縣; the city has already
    # been removed above, so a trailing 市 here is a township, not a city.
    found = _re.search(r"([一-鿿]{1,4}(?:區|鄉|鎮|市))", text)
    return found.group(1) if found else ""


def _known_districts(context: Optional[dict]) -> tuple:
    """Districts already established: this task's entities, then long-term memory."""
    found: list[str] = []
    ctx = context or {}
    # The remembered home region names a district too, and it is the one most
    # likely to be glued onto a road by someone who lives there.
    region = str(ctx.get("user_default_region") or "")
    if region:
        district = district_of_region(region)
        if district:
            found.append(district)
    for source in (ctx.get("task_entities"), ctx.get("entities"), ctx.get("last_entities")):
        district = (source or {}).get("district") if isinstance(source, dict) else ""
        if district:
            found.append(str(district))
    try:
        from app.agent import user_memory

        for fact in user_memory.load():
            if fact.get("key") == "home_region":
                region = str(fact.get("value") or "")
                part = extract_address(region)
                if part.get("district"):
                    found.append(part["district"])
    except Exception:  # noqa: BLE001 - memory is a hint, never a requirement
        pass
    return tuple(dict.fromkeys(f for f in found if f))


_QUANTIFIER_RE = re.compile(
    r"^[一二三四五六七八九十兩幾半0-9]+(?:份|個月|個|張|篇|下|次|條|筆|項|年|天)(?:以前|之前|以內|之內|以來|前|內|來)?")


def _strip_leading_noise(name: str, *, extra: str = "") -> str:
    """Remove pointing words and quantifiers glued to the front of a place name.

    The address patterns take up to four characters before 區/路, so whatever sits
    there comes along: 「那大安區呢」 named 那大安區, and 「幫我做一份楊梅區…」
    named 一份楊梅區 - then asked which city that was in.
    """
    out = str(name or "")
    pointing = "那|這|那麼|然後|再|改|換"
    if extra:
        pointing += "|" + "|".join(extra)
    while True:
        trimmed = re.sub(r"^(?:" + pointing + r")+", "", out)
        trimmed = _QUANTIFIER_RE.sub("", trimmed)
        if trimmed == out:
            return out
        out = trimmed


def extract_address(text: str, known_districts: tuple = ()) -> dict[str, str]:
    """Pull Taiwan-style address parts out of free text (best-effort, generic).

    Parsed sequentially: each component is searched only in the tail AFTER the
    previous one, so a road match can't swallow the preceding city/district. A
    noise pass first removes polite/verb fillers that could glue onto a road name.

    A district written without its 區/鄉/鎮 suffix is glued onto the road by the
    road pattern: 「楊梅民生路」 parsed as one road and no district, so the gate asked
    「你說的楊梅民生路是指哪個縣市呢？」 of someone who had just said 楊梅. Splitting on
    length would be worse - 「中山北路」 would become 中山 + 北路 - so the split only
    happens against a district already known from context, never guessed.
    """
    text = _strip_address_noise(text)
    # 「94 號」「3 巷」: a space between the number and its unit (typed, or a recogniser's).
    text = re.sub(r"(\d)\s+(?=[號巷弄段樓])", r"\1", text)
    out: dict[str, str] = {}
    pos = 0
    for m in _ADDR_CITY.finditer(text, pos):
        # Substring, not equality: the pattern grabs two characters before 市, so
        # 「問房市」 is what arrives here, not 房市. Matching whole words missed it.
        if any(word in m.group(1) for word in _NON_LOCATION_CITIES):
            continue
        out["city"] = m.group(1)
        pos = m.end()
        break
    for m in _ADDR_DISTRICT.finditer(text, pos):
        # Substring for the same reason as the city rule: the pattern takes up to
        # four characters before 區/鄉/鎮/市, so 「今年房市」 is what arrives, not 房市.
        if any(word in m.group(1) for word in _NON_LOCATION_DISTRICTS):
            continue
        # A pointing word is not part of the name: 「那大安區呢」 named the district
        # 那大安區, because the pattern takes up to four characters before 區.
        # A quantifier is not part of the name either: 「幫我做一份楊梅區…」 named the
        # district 一份楊梅區, and the reply asked which city 一份楊梅區 was in.
        name = _strip_leading_noise(m.group(1))
        if len(name) < 2:
            continue
        out["district"] = name
        pos = m.end()
        break
    for m in _ADDR_ROAD.finditer(text, pos):
        before, went, candidate = _split_at_last(_GOES_THERE_RE, m.group(1))
        if any(term in candidate for term in _NON_LOCATION_ROAD_TERMS):
            continue
        if (_NOT_IN_A_STREET_NAME_RE.search(candidate)
                or (candidate.endswith("路") and _ROAD_WORD_AFTER_RE.match(text, m.end()))):
            continue
        if "district" not in out:
            for district in known_districts:
                bare = str(district or "").rstrip("區鄉鎮市")
                remainder = candidate[len(bare):] if candidate.startswith(bare) else ""
                # What is left has to look like a road on its own. Without this,
                # 「中山北路」 with 中山區 in context became 中山區 + 北路, which is not
                # a street - the split has to leave a name, not a fragment.
                if bare and len(bare) >= 2 and len(remainder) >= 3:
                    out["district"] = district
                    candidate = remainder
                    break
        if not candidate:
            continue
        # Same pointing words as the district rule: 「那改查大成路」 named the road
        # 那改大成路. A street name does not start with 那 or 換.
        candidate = _strip_leading_noise(candidate, extra="查看")
        if len(candidate) < 3:
            continue
        if "district" not in out and before and went == "去":
            # 「楊梅去民生路」 is 楊梅區民生路 as the recogniser writes it (區 and 去 sound
            # alike; two of the owner's own requests arrived this way). A real town name
            # right before that 去 is the district - asking 「民生路是指哪個縣市」 of
            # someone who has just said 楊梅 would be the same mistake again. Only when
            # the town is ALL that stands there: 「從楊梅去中壢中山路」 names where one
            # starts, and 「看新屋去中山路」 is a new house, not 新屋區.
            from app.research import tw_places

            town = tw_places.town_named(_strip_leading_noise(before))
            if town:
                out["district"] = town
        out["road"] = candidate
        pos = m.end()
        break
    if m := _ADDR_SECTION.search(text, pos):
        out["section"] = m.group(1)
        pos = m.end()
    if m := _ADDR_LANE.search(text, pos):
        out["lane"] = m.group(1)
        pos = m.end()
    if m := _ADDR_ALLEY.search(text, pos):
        out["alley"] = m.group(1)
        pos = m.end()
    if m := _ADDR_NUMBER.search(text, pos):
        out["number"] = m.group(1)
        pos = m.end()
    if out.get("road") and "district" not in out and "city" not in out:
        # The town said AFTER the address: 「幫我 Google 中山路 100 號楊梅」 was asked
        # 「你說的中山路是指哪個縣市呢？」 (installed log, 2026-11-20). Only a real town name
        # standing alone there (in / 位於 / a comma allowed before it).
        from app.research import tw_places

        tail = re.sub(r"^[\s，,、。]*(?:在|位於|於)?", "", text[pos:]).strip(" \t，,。.！!？?")
        town = tw_places.town_named(tail)
        if town:
            out["district"] = town
    if out:
        parts = [out.get(k, "") for k in ("city", "district", "road", "section",
                                          "lane", "alley", "number")]
        loc = "".join(parts)
        if loc:
            out["location_text"] = loc
    return out


def parse_ordinal(text: str) -> Optional[int]:
    """1-based index when the text refers to the Nth item, else None.

    Public because it was quietly reimplemented elsewhere and the copy was worse:
    file_browse matched only \d+, so 「第三個是什麼」 - which is how people say it -
    resolved to nothing while 「第3個」 worked.
    """
    return _parse_ordinal(text)


def _parse_ordinal(text: str) -> Optional[int]:
    """Return a 1-based ordinal if the text references the Nth item, else None."""
    from app.agent import zh_numbers

    # 「第十二個」 used to fall to a last-character lookup and pick the second item.
    if m := _ORDINAL_RE.search(text):
        return zh_numbers.to_int(m.group(1))
    # bare 第N or 第二 without a counter
    if m := re.search(r"第\s*([0-9一二兩三四五六七八九十]+)", text):
        return zh_numbers.to_int(m.group(1))
    return None


def resolve_implicit_context(text: str, context: Optional[dict] = None) -> dict[str, Any]:
    """Restore an elliptical/colloquial utterance into an explicit reference.

    Returns {resolved, reference_type, resolved_target, normalized_request, note}.
    Uses last_candidates / active page / previous task summary from context. It
    NEVER re-guesses a brand-new location when the user only refined the previous
    result (e.g. "第二家" keeps the previous query's subject).
    """
    context = context or {}
    text = text or ""
    last_candidates = context.get("last_candidates") or []
    prev_summary = context.get("previous_task_summary") or context.get("last_summary") or ""
    active_url = context.get("active_browser_url") or ""

    out: dict[str, Any] = {
        "resolved": False,
        "reference_type": None,
        "resolved_target": None,
        "normalized_request": text.strip(),
        "note": "",
    }

    ordinal = _parse_ordinal(text)
    if ordinal is not None:
        out.update(resolved=True, reference_type="ordinal")
        idx = ordinal - 1
        if 0 <= idx < len(last_candidates):
            target = last_candidates[idx]
            out["resolved_target"] = target
            label = target.get("name") or target.get("text") or f"第{ordinal}個"
            out["normalized_request"] = f"{prev_summary}：選擇第 {ordinal} 個（{label}）".strip("：")
            out["note"] = f"沿用上一輪結果中的第 {ordinal} 個"
        else:
            out["resolved_target"] = {"ordinal": ordinal}
            out["note"] = f"指第 {ordinal} 個，但目前沒有對應候選，需先取得清單"
        return out

    if _has(text, _NEXT_WORDS):
        out.update(resolved=True, reference_type="next",
                   note="指下一個項目，沿用上一輪內容")
        return out
    if _has(text, _PREV_WORDS):
        out.update(resolved=True, reference_type="previous",
                   note="回到上一頁/上一個")
        return out

    if _has(text, _NEGATION):
        out.update(resolved=True, reference_type="negation",
                   note="使用者否定目前結果，需換一個替代選項，保留原始目的")
        return out

    if _has(text, _RETRY):
        out.update(resolved=True, reference_type="retry",
                   note="重試上一個動作")
        return out

    if _has(text, _DEMONSTRATIVE) or _has(text, _DEMONSTRATIVE_MEASURES) \
            or _PRONOUN_RE.search(text):
        out.update(resolved=True, reference_type="demonstrative")
        if last_candidates:
            out["resolved_target"] = last_candidates[0]
        elif active_url:
            out["resolved_target"] = {"url": active_url}
        out["note"] = "指剛剛/之前提到的對象，沿用上下文"
        return out

    # 「相關的/更多/類似/還有嗎」= 延續上一輪的『主題』,不是新查一個字面詞。
    # 把上一輪主題帶進來,避免像「相關的新聞」被當成搜尋『相關』本身而回空。
    if _has(text, _RELATED) and prev_summary:
        out.update(resolved=True, reference_type="related")
        out["resolved_target"] = {"topic_summary": prev_summary}
        out["note"] = (f"『相關/更多/類似』延續上一輪的主題(上一輪:{prev_summary[:40]}),"
                       f"沿用該主題找更多,不要把『相關/更多』當成搜尋關鍵字。")
        return out

    return out


_TRANSFORM_RE = re.compile(
    r"^[^：:\n]{0,24}?(?:翻成|翻譯成|翻譯|譯成|改寫|潤飾|潤稿|校對|修飾|改成白話|改得|摘要一下|縮短|translate"
    # 「把這段話唸給我聽：今天天氣真好，記得帶傘」 went to the weather tool.
    r"|唸給我聽|念給我聽|唸出來|念出來|讀出來|讀給我聽|朗讀|做成語音|轉成語音)"
    r"[^：:\n]{0,16}[：:]\s*\S", re.IGNORECASE)


# Ten of fifteen ordinary instructions reached the model with intent=chat_or_unknown -
# no requested_outputs, no plan, no clarifying question. Each rule below names a
# capability that exists as a real tool or skill; none of them touch the sentences the
# release-gate corpus expects to stay unnamed (幫我截圖 / 幫我算 35 42 50 的平均 /
# 幫我讀 C:...xlsx / 每天早上八點提醒我吃藥).
_MAKE_VERBS = ("做成", "作成", "存成", "另存成", "匯出", "轉成", "做一份", "做一個",
               "產出", "生成", "幫我做", "幫我寫一封", "寫一封", "寫一份")
_FILE_KINDS = ("excel", "試算表", "word", "文件檔", "pdf", "簡報", "投影片", "表格",
               "csv", "ppt", "docx", "xlsx", "信", "email", "報告", "公告", "通知")
# A question ABOUT a document 小言 can open and read (file_read_document / file_search_text).
_DOC_QUESTION = ("摘要", "重點", "總結", "有沒有提到", "有提到", "裡面寫", "內容是什麼",
                 "寫得如何", "寫得怎麼樣", "幫我看看", "幫我檢查")
_DOC_NOUNS = ("合約", "報告", "文件", "檔案", "word", "pdf", "excel", "試算表",
              "這份", "這篇", "這封", "簡報")
_TRANSFORM_VERBS = ("翻成", "翻譯成", "翻譯", "改寫", "潤飾", "潤稿", "校對", "改成白話",
                    "摘要成", "改短", "縮短", "精簡", "改長", "改口語")
_TRANSFORM_OBJECTS = ("這篇", "這段", "這句", "這份", "這封", "文章", "內容", "文字", "它")
_IMAGE_EDIT = ("去背", "去背景", "背景去掉", "改尺寸", "縮圖", "縮小成", "裁切")
# 「把台南旅遊的 vlog 跟安平老街那支接起來，剪成直式短影音…」 was open_result, its
# 「跟安平老街」 read as a street, and the reply asked which city that street was in.
# Editing a video is a named capability now (video_find / video_edit).
_VIDEO_NOUN_RE = re.compile(r"影片|短片|短影音|vlog|reels?|片段|錄影|那支|這支|\.(?:mp4|mov|m4v|avi|mkv)\b",
                            re.I)
_VIDEO_EDIT_RE = re.compile(r"剪(?!刀)|接起來|接成|串起來|合併|加字幕|字幕|轉場|配樂|調色|色調|濾鏡|片頭|片尾|"
                            r"浮水印|直式|橫式|變速|快轉|慢動作|做成影片|做成短片|調成|調亮|調暗|黑白|復古|"
                            r"加音樂|加配樂|靜音|消音|去掉聲音")
_VIDEO_GENERATE_RE = re.compile(r"生成|生一支|生一段|AI\s*影片|產生一支")
# 「播放剪刀石頭布的影片」 is a video to watch; playback keeps its own route.
_VIDEO_PLAY_RE = re.compile(r"播放|播一下|播給|放給我|放一下|來看|看看|打開|開啟|youtube", re.I)


def _edits_a_video(text: str) -> bool:
    t = text or ""
    return bool(_VIDEO_NOUN_RE.search(t) and _VIDEO_EDIT_RE.search(t)
                and not _VIDEO_GENERATE_RE.search(t) and not _VIDEO_PLAY_RE.search(t))
_SCAM_WORDS = ("詐騙", "詐騙嗎", "是真的嗎", "可疑", "釣魚簡訊", "假的嗎")
_SCAM_SUBJECTS = ("簡訊", "訊息", "連結", "網址", "email", "郵件", "來電", "電話", "包裹")
_LOAN_WORDS = ("貸款", "房貸", "月付", "利率", "頭期款", "自備款", "寬限期", "本息")
_CALENDAR_WORDS = ("行事曆", "日曆", "calendar", "排進行程", "排入行程", "加進行程", "放進行程", "記進行程",
                   "行程刪", "行程取消", "行程改")
# 「我上個月那份估價單放到哪裡去了」: asking where a file is, is a file search.
_ASKS_WHERE_RE = re.compile(r"(?:放到|放在|存到|存在|收到|丟到|擺到)?\s*哪(?:裡|裏|邊|個)|在哪|到哪去了")
_FILEISH = ("檔", "文件", "報表", "估價單", "合約", "照片", "圖片", "影片", "簡報",
            "試算表", "excel", "word", "pdf", "資料夾")
_MOVE_INTO_FOLDER = ("丟到", "丟進", "移到", "移進", "搬到", "搬進", "collect", "歸到")
# Sorting files is file work, not research: 「把這些照片按日期分資料夾」 matched 資料 in
# the research list and was sent to the web.
_SORT_FILES = ("分資料夾", "分到資料夾", "分類到", "按日期分", "依日期分", "按類型分",
               "依類型分", "分門別類", "清乾淨", "整理乾淨")
# 「這個月的收據幫我整理成報帳表」 is a deliverable; 整理 alone made it research.
_MAKE_INTO = ("整理成", "做成", "彙整成", "寫成", "排成", "統整成", "寫好", "草擬")
_DELIVERABLE_NOUNS = ("表", "報表", "報帳表", "清單", "摘要", "信", "郵件", "文件",
                      "簡報", "投影片", "報告")
_IMAGE_NOUNS = ("圖", "圖片", "照片", "相片", "截圖", "海報", "DM", "傳單", "插畫", "Logo", "logo",
                "大頭照", "員工照", "人像")
# Making a picture clear enough to print is picture work (image_enhance and friends):
# 「這張海報好糊」 / 「放大到 300 DPI」 / 「轉成向量」 / 「夠不夠印 A3」.
_IMAGE_RESIZE = ("縮小", "放大", "壓縮", "改大小", "調整大小", "裁掉", "變清楚", "變清晰", "清晰化",
                 "好糊", "很糊", "太糊", "糊掉", "模糊", "解析度", "DPI", "dpi", "向量",
                 "SVG", "svg", "去雜訊", "雜點", "修復", "夠不夠印", "印刷", "大圖輸出")
_CLIPBOARD_VERBS = ("複製", "拷貝", "貼上")
_CLIPBOARD_OBJECTS = ("這段", "這句", "文字", "內容", "剛剛那段")
_TRUST_QUESTION = ("可以信任嗎", "安全嗎", "是真的嗎", "會不會有問題", "可信嗎", "有問題嗎")
_TRUST_SUBJECTS = ("網站", "連結", "網址", "簡訊", "訊息", "郵件", "email", "來電")
_NOTE_NOUNS = ("會議記錄", "會議紀錄", "筆記", "紀錄", "記錄", "備忘")
_NOTE_QUESTIONS = ("寫了什麼", "寫什麼", "內容", "重點", "說了什麼")
# The deterministic read-screen route (direct_local_tasks._READ_SCREEN_RE) already
# claims these; understanding named none of them.
_SCREEN_NOUNS = ("畫面", "螢幕", "視窗")
_SCREEN_QUESTIONS = ("什麼意思", "是什麼", "有什麼", "寫什麼", "寫了什麼", "內容",
                     "在講什麼", "錯誤訊息")
_MERGE_VERBS = ("合併", "併成", "合成", "併在一起", "合在一起")
_MERGE_OBJECTS = ("excel", "試算表", "檔", "表", "pdf", "文件", "資料")


def _asks_about_the_screen(text: str) -> bool:
    body = text or ""
    return any(n in body for n in _SCREEN_NOUNS) and any(q in body for q in _SCREEN_QUESTIONS)


def _merges_files(text: str) -> bool:
    body = (text or "").lower()
    return any(v in body for v in _MERGE_VERBS) and any(o in body for o in _MERGE_OBJECTS)


def _sorts_files(text: str) -> bool:
    body = text or ""
    return any(w in body for w in _SORT_FILES)


def _makes_a_deliverable(text: str) -> bool:
    body = (text or "").lower()
    return any(v in body for v in _MAKE_INTO) and any(n in body for n in _DELIVERABLE_NOUNS)


def _resizes_an_image(text: str) -> bool:
    body = text or ""
    return any(v in body for v in _IMAGE_RESIZE) and any(n in body for n in _IMAGE_NOUNS)


def _asks_about_the_clipboard(text: str) -> bool:
    body = text or ""
    if any(w in body for w in ("檔案", "資料夾", "檔")):
        return False          # copying a FILE is file work, not the clipboard
    return any(v in body for v in _CLIPBOARD_VERBS) and any(o in body for o in _CLIPBOARD_OBJECTS)


def _asks_if_it_is_safe(text: str) -> bool:
    body = (text or "").lower()
    return any(q in body for q in _TRUST_QUESTION) and any(s_ in body for s_ in _TRUST_SUBJECTS)


def _asks_what_a_note_says(text: str) -> bool:
    body = text or ""
    return any(n in body for n in _NOTE_NOUNS) and any(q in body for q in _NOTE_QUESTIONS)


def _names_a_deliverable(text: str) -> bool:
    body = (text or "").lower()
    return any(v in body for v in _MAKE_VERBS) and any(k in body for k in _FILE_KINDS)


def _asks_about_a_document(text: str) -> bool:
    body = (text or "").lower()
    return any(q in body for q in _DOC_QUESTION) and any(n in body for n in _DOC_NOUNS)


def _asks_where_a_file_is(text: str) -> bool:
    body = (text or "").lower()
    return bool(_ASKS_WHERE_RE.search(body)) and any(n in body for n in _FILEISH)


_MESSAGE_TO_RE = re.compile(r"(?:傳|發|回|寄)(?:個|一則|一封)?(?:訊息|訊|簡訊|line|LINE|賴|信|email|e-mail|郵件)?給", re.I)


def _without_message_material(text: str) -> str:
    """The sentence up to 「…給」 when it sends a message: the recipient and the words after
    it are what is sent, not what is asked."""
    t = text or ""
    m = _MESSAGE_TO_RE.search(t)
    if not m or m.end() >= len(t):
        return t
    a_message = re.search(r"訊息|訊給|簡訊|line|賴", m.group(0), re.I)
    said = re.search(r"說|內容是|內容為|[：:]", t[m.end():])
    if not (a_message or said):
        return t                         # 「發給大家一份會議紀錄的 Excel」 asks for the Excel
    return t[:m.end()] + "某人"


def _classify_intent(text: str) -> str:
    # The local-vs-web scope boundary is shared with the deterministic route.
    # If the fast path cannot complete, the normal loop must retain the same
    # intent instead of silently turning a local lookup into web research.
    from app.agent import capability_inquiry, local_file_intent

    # A question about what 小言 itself can do is answered from what it is, not looked
    # up: 「你除了查資料還會什麼」 was research (the 查資料 in it), searched the web for 17 s
    # and cited OpenCode and Microsoft as its sources (2026-11-11). No intent of its own:
    # the model answers, with the catalogue in its note (capability_inquiry.loop_note).
    if capability_inquiry.is_about_abilities(text) or capability_inquiry.is_general_question(text):
        return "chat_or_unknown"
    # What follows the colon of a transform request is material, not instruction.
    # 「把這句翻成英文：我們下季會在南部開一間新門市」 became an open request (the 開 of
    # the sentence to translate), and the reply asked what to search for.
    if _TRANSFORM_RE.search(text):
        return "transform_text"
    if _edits_a_video(text):
        return "edit_video"
    # 「幫我把這篇文章翻成英文」 carries no colon, so the material-after-a-colon rule
    # above missed it and a translation request reached the model as chat.
    if _has(text, _TRANSFORM_VERBS) and _has(text, _TRANSFORM_OBJECTS):
        return "transform_text"
    if _asks_where_a_file_is(text):
        return "local_file_search"
    if _asks_about_a_document(text):
        return "read_document"
    if _names_a_deliverable(text):
        return "compose_document"
    if _has(text, _IMAGE_EDIT):
        return "edit_image"
    if _has(text, _SCAM_WORDS) and _has(text, _SCAM_SUBJECTS):
        return "safety_check"
    if _has(text, _LOAN_WORDS):
        return "financial_guidance"
    if _has(text, _CALENDAR_WORDS):
        return "schedule_task"
    if _has(text, _MOVE_INTO_FOLDER) and "資料夾" in (text or ""):
        return "organize"
    if _sorts_files(text):
        return "organize"
    if _makes_a_deliverable(text):
        return "compose_document"
    if _resizes_an_image(text):
        return "edit_image"
    if _asks_about_the_clipboard(text):
        return "clipboard"
    if _asks_if_it_is_safe(text):
        return "safety_check"
    if _asks_what_a_note_says(text):
        return "read_document"
    if _asks_about_the_screen(text):
        return "read_screen"
    if _merges_files(text):
        return "compose_document"
    if local_file_intent.parse(text).matched:
        return "local_file_search"
    if re.search(r"(?:網路上|網站上|網頁上|上網).{0,20}(?:找|搜尋|查找|新聞)", text):
        return "research"
    if (_has(text, _FINANCE_TOPICS) and _has(text, _FINANCE_JUDGMENT)) \
            or re.search(r"(?:現在|近期|今天)?\s*適合買(?!房|車|保險).+(?:嗎|[?？])?$", text):
        return "financial_guidance"
    if _has(text, _DECISION_FRAMES) or is_option_advice_request(text):
        return "decision_support"
    if _has(text, _CREATIVE_VERBS) and _has(text, _CREATIVE_OUTPUTS):
        return "creative_generation"
    if goal_normalizer._has(text, goal_normalizer._DELETE):
        return "delete_files"
    if _has(text, _SAVE):
        return "save_result"
    if _has(text, _ORGANIZE):
        return "organize"
    # 資料夾 holds 資料: 「幫我打開下載資料夾」 was research. And tidying the desktop is file
    # work, not research (「幫我整理一下桌面，有點太亂了」; replay, 2026-11-07).
    if re.search(r"整理.{0,6}(?:桌面|電腦|資料夾|下載|檔案)|(?:桌面|資料夾|下載).{0,6}整理", text or ""):
        return "organize"
    if _has((text or "").replace("資料夾", ""), _RESEARCH):
        return "research"
    if goal_normalizer.asks_to_play(text):
        return "play_media"
    # Turning something off is not opening it. 開 in 開機 made 「幫我關掉開機自動啟動的
    # 程式」 an open request, and an open request gets the 10-second budget.
    turning_off = _has(text, _TURN_OFF)
    if (not turning_off and goal_normalizer.asks_to_open(text)
            and goal_normalizer._has(text, goal_normalizer._APP_NAMES)):
        return "operate_app" if _more_to_do_in_it(text) else "open_app"
    if re.search(r"https?://\S+", text, re.I) and _has(
            text, ("讀", "看", "摘要", "重點", "內容", "在講什麼", "說什麼")):
        return "open_result"
    if (goal_normalizer._has(text, goal_normalizer._SEARCH)
            or (not turning_off and goal_normalizer.asks_to_open(text))
            or goal_normalizer._has(text, goal_normalizer._PLATFORMS)):
        return "open_result"
    return "chat_or_unknown"


_TURN_OFF = ("關掉", "關閉", "停用", "停止", "禁止", "不要自動", "關起來")


_CONSULTATION = ("open_service", "ask_question", "read_answer")


def _consultation_actions(text: str) -> list[str]:
    """The steps 「幫我用 GPT 問…」 asks for, so the turn cannot end half-done.

    A consultation had no requested_actions at all, which left the Task Graph with
    execution_required=False - and that gate passes immediately. So a run that had
    opened ChatGPT and typed the question into the box could stop there, with the
    question never sent, and nothing objected. Naming the steps gives the same
    completion pressure a publish task already has.

    Publish wins if the user asked for both: a publish turn has its own gate and
    its own authorization, and it must not be re-shaped into a consultation."""
    from app.agent import ai_tool_router

    return list(_CONSULTATION) if ai_tool_router.named_service(text) else []


def understand(text: str, context: Optional[dict] = None) -> dict[str, Any]:
    """Build the structured understanding object (the §2 schema).

    context may include: history, previous_task_summary, active_browser_url,
    snapshot_revision, last_candidates, last_tool_result, pending_confirmation,
    user_settings (with preferred_response_mode).
    """
    context = context or {}
    text = (text or "").strip()

    base = goal_normalizer.normalize(
        text, context={"history": context.get("history")},
        page_state={"active_browser_url": context.get("active_browser_url"),
                    "snapshot_revision": context.get("snapshot_revision")},
    )
    implicit = resolve_implicit_context(text, context)
    # Who a message goes to and what it says are material, not instructions (like the text
    # of a translation): 「傳訊息給測試聯絡人，內容是：…」 was research because the
    # friend's name held 資料 (live LINE test, 2026-11-09).
    asked = _without_message_material(text)
    intent = _classify_intent(asked)
    if lookup_subject_missing(text, context):
        # A subject-less 查/找 request is one incomplete lookup intent, not an
        # instruction to open a result inherited from an older task.
        intent = "research"
    if intent == "chat_or_unknown" and implicit["resolved"]:
        # An elliptical follow-up: inherit the previous task's intent if known.
        intent = context.get("previous_intent") or intent

    # Content/publish task level (§1) — a publish word makes this a publish task,
    # overriding the generic intent so the loop knows to drive to the final submit.
    from app.agent import publish_intent
    pub = publish_intent.classify(asked, has_pending_content=bool(context.get("has_pending_content")))
    if (pub["level"] in (publish_intent.DRAFT_CONTENT, publish_intent.PREVIEW)
            and _PROFILE_TEXT_RE.search(text) and not _POST_NOUN_RE.search(text)):
        # 「幫我寫一段 IG 自我介紹」 is the profile's bio, not a post: it was drafted as a
        # post and wrapped in 「草稿…尚未發布」 twice. Nothing is published either way.
        pub = {"level": None, "intent": None, "requested_actions": [],
               "publish_authorization": None, "source_text": "",
               "publish_after_approval": False, "target_platform": "",
               "action_stage": "", "publish_authorized": False}
    if pub["level"] == publish_intent.SCHEDULE and not _schedules_a_post(text, context):
        # 「今天的待辦：繳電費、回客戶信、買牛奶、預約牙醫」 - 預約 is a schedule word, so a
        # to-do list became schedule_content ([compose, fill_editor, schedule]): 42 s on
        # Pro driving the browser, ending 「文章還在準備中，還沒有發布」. Booking a dentist
        # is not scheduling a post. publish_intent itself is left as it is; a schedule
        # with no post in sight is simply not a publish task.
        pub = {"level": None, "intent": None, "requested_actions": [],
               "publish_authorization": None, "source_text": "",
               "publish_after_approval": False, "target_platform": "",
               "action_stage": "", "publish_authorized": False}
    messenger = ""
    if (pub["level"] in (publish_intent.PUBLISH, publish_intent.FILL_EDITOR)
            and not pub.get("target_platform") and not _POST_NOUN_RE.search(text)):
        # Asked only here: it reads the screen (a callable from the router).
        found = context.get("working_messenger")
        messenger = str((found() if callable(found) else found) or "")
    if messenger:
        # 「改成只有一句「…」再送出」 while 小言 had LINE's chat open: 送出 named no platform and
        # was read as publishing a post, and the browser was searched three times for a
        # publish button (live LINE test, 2026-11-09). With a chat app being worked in, 送出
        # is that app's send - the desktop tools do it and the press asks once.
        pub = {"level": None, "intent": None, "requested_actions": [],
               "publish_authorization": None, "source_text": "",
               "publish_after_approval": False, "target_platform": "",
               "action_stage": "", "publish_authorized": False, "sends_in_messenger": messenger}
    on_screen = answer_on_screen(text, intent)
    if pub["level"] == publish_intent.RESEARCH_ONLY and on_screen:
        # 「幫我打開YOUTUBE 我要看最新新聞」: 最新 / 新聞 made it research_only with
        # requested_actions [research], and the model was told to research - it played
        # the video and then wrote a page of news (owner, 2026-10-15). Opening or
        # playing something is not research; what opens is the answer.
        pub = {"level": None, "intent": None, "requested_actions": [],
               "publish_authorization": None, "source_text": "",
               "publish_after_approval": False, "target_platform": pub.get("target_platform", ""),
               "action_stage": "", "publish_authorized": False}

    # Semantic intent verification (let the MODEL decide, not keywords): the keyword
    # classifier false-positives read-only tasks as publishing (e.g. 「讀我的發文學風格」
    # — 發文 the noun vs the verb). ONLY when it already thinks there is content/
    # publishing, ask the model whether the goal truly needs an external side effect;
    # if the model says it's read-only, downgrade so the flow produces & shows the
    # expected outcome and NEVER opens a composer or tries to publish. The real
    # publish authorization wall (safety.evaluate) is unchanged.
    intent_judgment_result = None
    if pub["level"] in (publish_intent.FILL_EDITOR, publish_intent.PUBLISH):
        # The keyword classifier wants to OPEN A COMPOSER / PUBLISH. This is exactly
        # where a read-only task gets misread (「讀我的發文」 — 發文 the noun). Ask the
        # MODEL whether the goal truly needs an external side effect; if it says the
        # goal is read-only, downgrade so the flow produces & shows the expected
        # outcome and never opens a composer / publishes. (The publish authorization
        # wall, safety.evaluate, is unchanged.) Draft/preview/research levels don't
        # publish, so they are not second-guessed here.
        from app.agent import intent_judgment as _ij

        intent_judgment_result = _ij.judge(text, llm_call=(context or {}).get("intent_llm_call"))
        if (intent_judgment_result.get("source") == "model"
                and intent_judgment_result.get("has_external_side_effect") is False):
            pub = dict(pub)
            pub.update(level=publish_intent.RESEARCH_ONLY, intent="research",
                       requested_actions=["research"], publish_after_approval=False,
                       publish_authorization={"explicit": False,
                                              "reason": "model_judged_read_only"})

    # `publish_intent.RESEARCH_ONLY` intentionally recognises broad content words
    # such as 搜尋/整理/資料. It must not overwrite a stronger local/safety intent
    # already resolved above (delete_files, organize, open_result, decision...).
    # Actual compose/fill/publish/schedule/cancel stages still own the turn.
    if pub["level"] is not None and not (
            pub["level"] == publish_intent.RESEARCH_ONLY
            and intent != "chat_or_unknown"
    ):
        intent = pub["intent"] or intent

    entities: dict[str, Any] = {}
    # Districts this conversation already knows about, so a name written without
    # its 區 suffix can be split off a road: 「楊梅民生路」 from someone whose task
    # state or long-term memory says 楊梅區 is 楊梅區 + 民生路, not an unknown road
    # in an unnamed city.
    addr = extract_address(text, _known_districts(context))
    # 「這邊天氣」 reached the weather tool as the location 「邊」 - the model stripped
    # the pointing word and sent the fragment, and the answer was 「我找不到「邊」這個
    # 地點」. When the owner's own region is known, that is what 這邊 means.
    if not addr:
        from app.agent import entity_resolution as _er

        home = str((context or {}).get("user_default_region") or "")
        if home and _er.means_here(text):
            addr = extract_address(home) or {"location_text": home}
    # Address parsing is intentionally permissive for natural Taiwan addresses.
    # Option advice must never inherit that ambiguity: words such as 網路/通路 are
    # ordinary strategy language, not a reason to ask the user for a county/city.
    if intent == "decision_support":
        addr = {}
    if addr:
        entities.update(addr)
    if "data_type" not in entities and "實價登錄" in text:
        entities["data_type"] = "實價登錄"

    # Location/entity resolution (§1): inherit the operative location from the
    # Task State / recent dialogue so an elliptical follow-up ("查民生路大樓均價")
    # keeps 桃園市/楊梅區/民生路 instead of guessing a different city (台北市).
    from app.agent import context_resolver, entity_ambiguity_gate

    loc_res = context_resolver.resolve_entities(addr, context)
    location = loc_res.get("location") or {}
    # An earlier place is carried only into a lookup that needs one (「查民生路大樓均價」,
    # 「那附近的成交價呢」). 「幫我打特色」 got 楊梅區民生路 from two turns before and the
    # selling points of the 中正路 survey sheet the user had just given were written for
    # 民生路; a turn that carries files is about those files (2026-11-09).
    from app.agent import attachments as _attachments

    needs_a_place = (intent in ("research", "open_result")
                     or _has(text, _PRICE_HINTS) or _has(text, ("附近", "周邊", "地址")))
    if loc_res.get("inherited") and (not needs_a_place or _attachments.has(text)):
        location = {}
    if location:
        for k, v in location.items():
            entities.setdefault(k, v)
        if location.get("location_text"):
            entities["location_text"] = location["location_text"]
    location_task = (
        (intent == "research" and bool(
            addr or _has(text, _PRICE_HINTS) or _has(text, ("附近", "周邊", "地址"))
        ))
        or (intent == "open_result" and bool(addr))
    )
    loc_gate = (
        entity_ambiguity_gate.decide(loc_res)
        if location_task
        else {"clarify": False, "reason": "location_not_required_for_intent"}
    )
    entities_location_source = loc_res.get("source")

    constraints: dict[str, Any] = {}
    if "附近" in text or "周邊" in text or "周圍" in text:
        constraints["nearby"] = True
    if intent == "research":
        constraints["prefer_official_source"] = True
        constraints["must_include_sources"] = True
    if intent == "decision_support":
        constraints["synthesize_options"] = True
        constraints["avoid_raw_search_results"] = True
        if "免費" in text:
            constraints["prefer_free_options"] = True
        if "人流" in text or "流量" in text:
            constraints["prioritize_audience_traffic"] = True
        if "觸及" in text or "曝光" in text:
            constraints["prioritize_reach"] = True

    assumptions: list[str] = []
    missing: list[str] = []
    missing_lookup_subject = intent == "research" and lookup_subject_missing(text, context)
    if missing_lookup_subject:
        missing.append("查詢主題")
    if constraints.get("nearby"):
        assumptions.append("「附近」先以資料源可提供的最小行政區／路段範圍處理")
    if intent == "research" and entities.get("location_text"):
        if loc_res.get("inherited"):
            assumptions.append(f"沿用前文地點：{entities['location_text']}（來源：{entities_location_source}）")
        elif entities_location_source == "user_default" and entities.get("city"):
            assumptions.append(f"未指定縣市，沿用常用地區：{entities['city']}")
        if loc_gate["clarify"]:
            missing.append("縣市")

    risk = "low"
    if base.get("clarification_required") or intent == "delete_files":
        risk = "high"
    elif intent in ("research", "open_result", "play_media"):
        risk = "low"

    normalized = implicit["normalized_request"] if implicit["resolved"] else text
    goal = _goal_sentence(intent, entities, base, text)

    confidence = _confidence(intent, entities, implicit, base, missing)

    # Prefer success conditions derived from OUR resolved intent; fall back to the
    # base normalizer only when we have nothing intent-specific.
    success = _success_conditions(intent, constraints) or base.get("success_conditions")
    # Decided again on the final intent: a publish word turns 「打開FB…發文」 into a
    # publish task, which is answered by a verified post, not by what opened.
    on_screen = on_screen and answer_on_screen(text, intent)
    if on_screen:
        # What opens is the answer: a short reply, no summary (owner, 2026-10-15:
        # 「只要執行使用者指令即可」); and 「最新」 is the site's own newest, not a pick
        # (「我要看最新新聞」 opened a TVBS live stream the model chose: 「看到甚麼最新 開什麼」).
        success = list(success or []) + [_JUST_SAY_IT]
        if _NEWEST_RE.search(text or ""):
            success.append("使用者說最新：用網站自己的最新排序或篩選，開排在最前面的那一個，"
                           "不自己挑特定頻道或來源")

    settings = context.get("user_settings") or {}
    response_mode = settings.get("preferred_response_mode", "text")

    # Note: do NOT pass last_candidates here — those are the PREVIOUS turn's
    # results, not a current ambiguous option set. Candidate-closeness clarifying
    # is decided by the ranker on real scored candidates.
    clarify_decision = should_clarify(
        {"risk_level": risk, "intent": intent, "missing_information": missing,
         "confidence": confidence, "selection_policy": base.get("selection_policy", {}),
         # The rule needs the words and what THIS message named. Passing the merged
         # entities silenced it: after one located turn, every later message carried
         # an inherited address, so 「發出去」 looked like it had named something. What
         # a previous turn established is not what this one said.
         "original_text": text, "entities": dict(addr or {})},
        candidates=None, risk=risk,
    )
    # 「幫我在脆發一篇今日新聞 科技業的」 then 「發布」: the second names the action and
    # nothing else. Only the clarify reason action_without_an_object used to bring the
    # first back, and a publish word is HIGH risk, so its reason was the risk one and
    # 「發布」 ran with no topic and no platform - the model wandered to a profile page
    # and searched news at the end (2026-11-03). Whatever the clarify reason, a bare
    # action continues the earlier request that named its object.
    earlier = (_earlier_request_with_object(text, context.get("history") or [])
               if (clarify_decision.get("reason") == "action_without_an_object"
                   or names_no_object(text)) else "")
    if earlier:
        # 「我想發文 fb 關於最新的房地產新聞 幫我發文」 then 「幫我發文」: the second says
        # the first again, shorter. It was asked 「這件事要對什麼做？」 as if the
        # first had never been said.
        if clarify_decision.get("reason") == "action_without_an_object":
            clarify_decision = {"clarify": False, "reason": "continues_the_earlier_request"}
        normalized = f"{earlier}（接著上一句再說一次：{text}）"
        # The model reads the goal, not normalized_request: it was told 「目標：
        # chat_or_unknown」 and nothing about the post it was continuing.
        # (the fall-through goal type said nothing, so the earlier request is the goal).
        from app.agent import fallthrough as _ft

        goal = _goal_sentence(intent, entities, base, earlier)
        if not goal or goal in _ft.SENTINELS:
            goal = earlier
        if not pub.get("target_platform"):
            pub["target_platform"] = publish_intent.classify(earlier).get("target_platform", "")
        # The bare word takes the earlier request's nature: 「送出」 after a LINE message to
        # someone is that message going out, not a post - it was read as a publish, the
        # browser was searched for a sign-in page and the turn waited 4 minutes on it
        # (live LINE test, 2026-11-09).
        earlier_pub = publish_intent.classify(earlier)
        _posting = (publish_intent.PUBLISH, publish_intent.SCHEDULE, publish_intent.FILL_EDITOR,
                    publish_intent.DRAFT_CONTENT, publish_intent.PREVIEW)
        if pub.get("level") in _posting and earlier_pub.get("level") not in _posting:
            pub = dict(earlier_pub)
            if intent in ("publish_content", "fill_editor", "schedule_content"):
                intent = _classify_intent(earlier) if "_classify_intent" in globals() else intent
    # An explicit ordinal/demonstrative/next selection IS the disambiguation —
    # don't then turn around and ask the user which one they meant.
    if implicit["resolved"] and implicit.get("resolved_target") \
            and implicit["reference_type"] in ("ordinal", "demonstrative", "next"):
        clarify_decision = {"clarify": False, "reason": "explicit_reference_resolved"}
    # An unresolved city (road with no city anywhere in context) needs the one
    # clarifying question — never guess a city.
    if loc_gate["clarify"]:
        clarify_decision = {"clarify": True, "reason": loc_gate["reason"],
                            "question": loc_gate.get("question")}
    if missing_lookup_subject:
        clarify_decision = {
            "clarify": True,
            "reason": "missing_lookup_subject",
            "question": "你想查什麼？請告訴我主題或關鍵字。",
        }

    return {
        "original_text": text,
        "continues_request": earlier,
        "normalized_request": normalized,
        "intent": intent,
        "goal": goal,
        "entities": entities,
        "constraints": constraints,
        "assumptions": assumptions,
        "missing_information": missing,
        "risk_level": risk,
        "clarification_required": clarify_decision["clarify"],
        "clarify_reason": clarify_decision["reason"],
        "clarify_question": clarify_decision.get("question"),
        "location_source": entities_location_source,
        "confidence": round(confidence, 3),
        "preferred_response_mode": response_mode,
        "success_conditions": success,
        "requested_outputs": _requested_outputs(intent, entities),
        "ambiguities": _ambiguities(intent, entities),
        "content_task_level": pub["level"],
        "sends_in_messenger": pub.get("sends_in_messenger") or "",
        "answer_on_screen": on_screen,
        "content_task_intent": pub.get("intent") or "",
        "publish_visibility": pub.get("visibility") or "",
        "requested_actions": pub["requested_actions"] or _consultation_actions(text),
        "publish_authorization": pub["publish_authorization"],
        "publish_after_approval": pub.get("publish_after_approval", False),
        "target_platform": pub.get("target_platform", ""),
        "intent_judgment": intent_judgment_result,
        "implicit_context": implicit,
        "selection_policy": base.get("selection_policy", {}),
        "target_domain": base.get("target_domain", "browser"),
        "search_query": base.get("search_query", ""),
    }


_PRICE_HINTS = ("實價", "房價", "成交", "均價", "一坪", "每坪", "price", "房子", "行情")


def _requested_outputs(intent: str, entities: dict) -> list[str]:
    """What the user expects the final answer to contain (開發指令 §1)."""
    if intent == "decision_support":
        return ["可採用的選項", "各選項適用情境", "成本與主要優缺點", "具體建議"]
    # Naming an intent without naming its output leaves the turn with nothing to
    # finish against; these are what the person asked to end up with.
    if intent == "read_document":
        return ["文件重點", "依據原文的內容（沒有就說沒有）"]
    if intent == "compose_document":
        return ["產出的檔案（含存放位置）"]
    if intent == "local_file_search":
        return ["檔案位置", "找不到時誠實說明找過哪裡"]
    if intent == "safety_check":
        return ["可疑訊號與理由", "建議的下一步"]
    if intent == "edit_image":
        return ["處理後的圖片（含存放位置）"]
    if intent == "edit_video":
        return ["剪好的影片（含存放位置）", "這次做了哪些剪輯"]
    if intent == "transform_text":
        return ["轉換後的文字"]
    if intent == "organize":
        return ["實際搬動了哪些檔案", "怎麼復原"]
    if intent == "clipboard":
        return ["已複製的內容"]
    if intent == "read_screen":
        return ["畫面上實際看到的內容"]
    if intent != "research":
        return []
    data_type = (entities or {}).get("data_type", "") or ""
    location = (entities or {}).get("location_text", "")
    blob = f"{data_type} {location}".lower()
    if any(h in (data_type + location) for h in _PRICE_HINTS) or "實價" in data_type:
        return ["均價（每坪成交單價平均）", "中位數", "成交筆數", "資料期間", "查詢範圍", "資料來源"]
    return ["重點整理", "比較或結論", "資料來源"]


def _ambiguities(intent: str, entities: dict) -> list[dict]:
    """Low-risk ambiguities with a sensible default — act on the default, don't
    immediately ask (開發指令 §1)."""
    if intent != "research":
        return []
    data_type = (entities or {}).get("data_type", "") or ""
    if "實價" in data_type or any(h in data_type for h in _PRICE_HINTS):
        return [
            {"field": "average_type",
             "options": ["每坪成交單價平均", "總價平均"], "default": "每坪成交單價平均"},
            {"field": "nearby_scope",
             "default_strategy": "使用資料來源能提供的最小合理範圍"},
        ]
    return []


def _more_to_do_in_it(text: str) -> bool:
    """Opening the program is the first of several things asked (2026-12-02).

    「幫我打開記事本，輸入『…』，然後存成『….txt』」 was `open_app`: the goal the model was
    given was 「開啟指定的應用程式」 and its only success condition 「應用程式視窗已出現」,
    so the typing and the saving were nowhere in the plan, and the turn had the 10-second
    model deadline of a one-step command. Whether the sentence asks for one thing is the
    claim gate's one rule (a second request joined on, a file to be made)."""
    from app.agent import claim_gate

    return not claim_gate.may_claim(text)


def _goal_sentence(intent: str, entities: dict, base: dict, text: str) -> str:
    if intent == "research" and entities.get("location_text"):
        dt = entities.get("data_type", "相關資訊")
        return f"整理{entities['location_text']}附近的{dt}"
    mapping = {
        "local_file_search": "在使用者允許的本機資料夾中尋找指定檔案",
        "play_media": "播放一個相關的媒體",
        "open_app": "開啟指定的應用程式",
        # The whole request is the goal: what it asks for after opening is the work.
        "operate_app": text,
        "open_result": "找到並開啟最相關的結果",
        "delete_files": "刪除指定的檔案（需確認）",
        "save_result": "把目前結果儲存起來",
        "organize": "整理檔案",
        "research": "查詢並整理相關資訊",
        "decision_support": "比較符合需求的可行選項並提出具體建議",
    }
    return mapping.get(intent, base.get("goal_type", text) or text)


def answer_on_screen(text: str, intent: str) -> bool:
    """The request is answered by what opens on screen, not by a written summary.

    Playing something, opening a program, or opening a NAMED site to look at it
    (「打開FB看最新貼文」, 「打開Google地圖看最新路況」). 「幫我查最新房地產新聞」 is also
    open_result (查 opens search results) and is research: no open word, no site."""
    if intent in ("play_media", "open_app"):
        return True
    if intent != "open_result" or _has(text, _TURN_OFF):
        return False
    if not goal_normalizer.asks_to_open(text):
        return False
    # A question about what the page will show is answered by READING it: 「打開
    # Google 地圖看從桃園火車站開車到台北101要多久」 opened the route and replied
    # only that it had (2026-10-18).
    if _ASKS_WHAT_THE_PAGE_SAYS.search(text or ""):
        return False
    from app.agent import target_resolver

    t = target_resolver.resolve(text)
    return bool(t.get("open_target_first")) or t.get("target_type") in ("web_app", "local_app")


_ASKS_WHAT_THE_PAGE_SAYS = re.compile(
    r"要?多久|多遠|多少|幾(?:分鐘|點|公里|小時|塊|元|班|號)|有沒有|是什麼|是哪|怎麼走|哪一?(?:個|家|班|條)|"
    r"告訴我|跟我說|唸給我|念給我|查一下.{0,6}(?:時間|價格|票價)")
_NEWEST_RE = re.compile(r"最新|最近|剛出|剛上傳|newest|latest", re.I)
_JUST_SAY_IT = "回覆一兩句說做了什麼，不另外搜尋或整理成文字摘要"


def _success_conditions(intent: str, constraints: dict) -> list[str]:
    if intent == "local_file_search":
        return ["只搜尋允許的本機資料夾", "不呼叫網路搜尋或瀏覽器",
                "找到唯一結果時開啟並驗證，否則列出候選"]
    if intent == "research":
        out = ["找到可信資料來源", "取得相關資料或誠實回報查無資料",
               "整理成一般使用者看得懂的摘要"]
        if constraints.get("must_include_sources"):
            out.append("附上來源")
        return out
    if intent == "decision_support":
        return [
            "直接回答有哪些可行選項",
            "依使用者條件比較適用情境與取捨",
            "提出可立即採用的優先建議",
            "搜尋結果只能作為依據，不能直接當成答案",
        ]
    if intent == "read_document":
        return ["真的讀到檔案內容", "答案有依據，讀不到就說讀不到，不猜內容"]
    if intent == "compose_document":
        return ["檔案真的產生", "存到使用者指定的位置", "回覆說出實際存放位置"]
    if intent == "edit_image":
        return ["輸出檔案真的產生", "原檔沒有被覆蓋"]
    if intent == "edit_video":
        return ["先找到使用者說的那支影片，分不出是哪支就請他挑", "成品真的產生並重新量過",
                "原檔沒有被動"]
    if intent == "safety_check":
        return ["逐項說明可疑訊號", "絕不宣稱安全"]
    if intent == "schedule_task":
        return ["提醒或行程真的建立", "說出實際排定的時間"]
    if intent == "transform_text":
        return ["輸出的是轉換後的文字本身", "不把要轉換的內容當成指令執行"]
    if intent == "read_screen":
        return ["真的擷取並讀到畫面", "讀不到就說讀不到，不猜畫面內容"]
    if intent == "play_media":
        return ["頁面為媒體頁", "媒體確實在播放"]
    if intent == "open_app":
        return ["應用程式視窗已出現"]
    if intent == "operate_app":
        return ["每一個交代的步驟都在那個程式裡真的做到，做完一步就從畫面或讀回確認",
                "存成檔案時，確認檔案真的在磁碟上、檔名和內容都對",
                "回覆說出實際做了什麼、檔案存在哪個完整路徑；做不到的步驟照實說"]
    if intent == "open_result":
        return ["頁面已變為目標結果"]
    if intent == "save_result":
        return ["結果已存到輸出資料夾"]
    return []


def _confidence(intent: str, entities: dict, implicit: dict, base: dict,
                missing: list) -> float:
    score = 0.4
    if intent not in ("chat_or_unknown",):
        score += 0.25
    if entities:
        score += 0.15
    if implicit["resolved"]:
        score += 0.15
    if base.get("search_query"):
        score += 0.05
    if missing:
        score -= 0.2
    return max(0.0, min(1.0, score))


# --- clarify decision (§4) — centralizes goal_normalizer.should_clarify ---
# Politeness, deictics and bare command verbs. What is left after removing them is
# what the user actually named.
_COURTESY = ("麻煩你", "麻煩", "幫忙", "幫我", "請你", "請", "你可以", "可以",
             "幫你", "一下", "一下子", "幫", "我要", "我想")
_DEICTIC = ("那個", "這個", "那些", "這些", "它", "他們", "它們", "那件事")
_BARE_VERBS = ("發出去", "發一下", "發布", "發", "弄", "做", "整理", "處理", "搞定",
               "查", "看", "開", "寫", "送出", "傳送", "傳出去", "傳過去", "完成")
# Words for the same action: 「送出」 after 「傳訊息給「測試聯絡人」：…」 is that message going out,
# and was asked 「要發什麼？」 because the earlier sentence said 傳, not 送出 (live LINE
# test, 2026-11-09).
_SAME_ACTION = (("送出", "傳送", "傳出去", "傳過去", "傳", "發送", "寄出", "寄"),)


_OBJECT_QUESTIONS = (
    (("傳送", "傳出去", "傳過去"), "要傳什麼、傳給誰？跟我說一句就好。"),
    (("發布", "發出", "發一", "送出"), "要發什麼？跟我說內容或哪一篇，我就接著做。"),
    (("整理", "分類", "歸檔"), "要整理什麼？檔案、資料、還是一段文字？"),
    (("查", "搜"), "要查什麼？給我一個關鍵字就行。"),
    (("寫",), "要寫什麼？主題跟用途跟我說一句。"),
    (("開", "打開"), "要開哪一個？程式、網址還是檔案？"),
)


def _object_question(text: str) -> str:
    """Ask in the user's own verb, so one word answers it."""
    for words, question in _OBJECT_QUESTIONS:
        if any(w in text for w in words):
            return question
    return "這件事要對什麼做？跟我說對象就好。"


def _earlier_request_with_object(text: str, history: list) -> str:
    """The user's previous request in this conversation when it used the same action
    as `text` and named what to do it on; '' otherwise. Only the last three user
    messages are looked at, and the current one is skipped."""
    verbs = [v for v in _BARE_VERBS if v in text] + [w for w in ("發文", "貼文", "po文", "發布", "上傳")
                                                    if w in text]
    if not verbs:
        return ""
    for family in _SAME_ACTION:
        if any(v in family for v in verbs):
            verbs += [w for w in family if w not in verbs]
    said = [str(m.get("content") or "").strip() for m in history or []
            if isinstance(m, dict) and m.get("role") == "user"]
    if said and said[-1] == text.strip():
        said = said[:-1]
    for earlier in reversed(said[-3:]):
        if earlier and not names_no_object(earlier) and any(v in earlier for v in verbs):
            return earlier
    return ""


def names_no_object(text: str) -> bool:
    """The user named an action and nothing to perform it on.

    「發出去」 arrives as intent=publish_content with confidence 0.7 and not one
    entity - it knows the verb and has no idea what to publish. 「幫我弄一下那個」
    and 「幫我整理」 are the same shape. The clarify rule missed all of them because it
    requires missing_information to be non-empty, and when nothing is recognised that
    list is empty - an absence of recognised requirements read as nothing missing.

    Having no entities is NOT the test: 「幫我查台灣 2026 房市趨勢」 has none either and
    is perfectly clear. What separates them is whether anything is left after the
    courtesy, the pointing words and the verb itself.
    """
    import re as _re

    body = str(text or "").strip()
    if not body:
        return False
    # An action has to have been named. Without this the rule fired on ANY message of
    # one character - 「嗨」 was 「an action with no object」, so a greeting was answered
    # 「這件事要對什麼做？」, and it took the reasoning model to say it.
    if not any(verb in body for verb in _BARE_VERBS):
        return False
    remainder = body
    for word in _COURTESY + _DEICTIC + _BARE_VERBS:
        remainder = remainder.replace(word, "")
    remainder = _re.sub(r"[\s\W_嗎呢吧啊了的把將]", "", remainder)
    return len(remainder) < 2


def should_clarify(understanding: dict, candidates: Optional[list[dict]] = None,
                   risk: str = "low") -> dict[str, Any]:
    """Decide whether to ask the user a question first.

    Autonomous when low-risk with a sensible default; clarify when high-risk /
    irreversible, when required info is genuinely missing with no default, or
    when the goal_normalizer candidate-closeness rule fires.
    """
    risk = understanding.get("risk_level", risk)
    if risk == "high" or understanding.get("clarification_required") is True \
            and not candidates:
        # high risk always confirms; explicit required-clarification with no data
        if risk == "high":
            return {"clarify": True, "reason": "high_risk_or_irreversible"}
    missing = understanding.get("missing_information") or []
    policy = understanding.get("selection_policy", {})
    if missing and not policy.get("choose_best_relevant") \
            and float(understanding.get("confidence", 0) or 0) < 0.5:
        return {"clarify": True, "reason": f"missing_{missing[0]}"}
    # An action with nothing to perform it on. Asked with the verb the user used,
    # so the question is answerable in one word instead of 「請換個說法」.
    text = str(understanding.get("original_text") or understanding.get("normalized_request") or "")
    if text and names_no_object(text) and not (understanding.get("entities") or {}):
        return {"clarify": True, "reason": "action_without_an_object",
                "question": _object_question(text)}
    # Delegate the candidate-closeness logic to the existing rule.
    return goal_normalizer.should_clarify(
        {"clarification_required": False, "selection_policy": policy},
        candidates=candidates, risk=risk,
    )


# --- goal mismatch / self-correction (§16) ---
def detect_goal_mismatch(understanding: dict, tool_result: dict,
                         user_text: str = "") -> dict[str, Any]:
    """Detect that execution drifted from the user's real goal.

    Returns {mismatch, reason, keep_goal}. keep_goal is always the original goal —
    on mismatch we update assumptions/channel, never force the user to restate.
    """
    out = {"mismatch": False, "reason": "", "keep_goal": understanding.get("goal", "")}

    # 1) explicit user negation in the latest utterance
    if _has(user_text, _NEGATION):
        out.update(mismatch=True, reason="user_negation")
        return out

    tr = tool_result or {}
    data = tr.get("data") or {}

    # 2) wrong interaction type surfaced by the form layer
    if tr.get("error_type") == "wrong_interaction_type":
        out.update(mismatch=True, reason="wrong_field_interaction")
        return out

    # 3) navigated somewhere unrelated to the goal/entities
    url = (data.get("current_url") or data.get("url") or "").lower()
    query = understanding.get("search_query", "") or understanding.get("goal", "")
    if url and query and tr.get("success"):
        # only flag when we clearly have a target subject to compare against
        if relevance(query, url) == 0.0 and len(query) >= 3 and intent_is_web(understanding):
            # a content page with zero token overlap to the goal is suspicious
            title = (data.get("title") or "")
            if title and relevance(query, title) == 0.0:
                out.update(mismatch=True, reason="result_unrelated_to_goal")
                return out

    # 4) tool reported success but a success_condition is provably unmet
    if tr.get("error_type") in ("no_media_element", "media_not_playing") \
            and "media_is_playing" in (understanding.get("success_conditions") or []):
        out.update(mismatch=True, reason="success_condition_unmet")
        return out

    return out


def intent_is_web(understanding: dict) -> bool:
    return understanding.get("target_domain") == "browser" or \
        understanding.get("intent") in ("open_result", "research", "play_media")
