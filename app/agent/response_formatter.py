"""Response Formatter (開發指令 — 回覆排版與可讀性).

The unified presentation layer every user-facing reply passes through after the
Response Composer. It turns a (possibly markdown-ish, possibly wall-of-text)
reply into a clean, structured form:

  display_text     — safe, paragraphed PLAIN text (no raw **/###/``` symbols)
  content_blocks    — [{type: heading|paragraph|list|quote|status|source_list|content}]
  speakable_text    — 1–3 sentences for voice (no URLs/markdown)
  actions           — optional [{type,label}]

Rules: separate article body from the assistant's own message; cap paragraph
length (no 8–10 line walls); strip raw Markdown symbols; limit emoji by persona;
drop repeated filler. Length levels: compact / normal / detailed. Site-agnostic,
business-content-agnostic.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse
from typing import Any, Optional

from app.agent import response_composer
from app.agent.persona import Persona

# Rough emoji matcher (covers the common pictographic ranges). Arrows (← → ⇒, the
# dingbat and supplemental arrows) and math symbols are TEXT, not emoji: counting
# them removed every → after the first from 「A → B → C」. The variation selector
# U+FE0F is not an emoji of its own; it follows the one before it.
_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U00002793\U000027B0\U000027BF"
    "\U0001F1E6-\U0001F1FF\u2B1B\u2B1C\u2B50\u2B55]")
_VS16 = "\ufe0f"

# Filler phrases that should appear at most once (and never as a reflexive tail).
_FILLER = ("好的", "沒問題", "我幫你", "隨時告訴我", "歡迎告訴我", "我可以再幫你",
           "請確認看看", "如果覺得 OK", "如果覺得ok", "有任何需要隨時告訴我",
           "有任何問題隨時告訴我", "有需要再跟我說")

MAX_PARA_CHARS = 120
MAX_PARA_SENTENCES = 4

# Phrases the brief forbids in user-facing replies (§15): reflexive "rephrase",
# step-limit jargon, internal verbs, and future-tense that pretends the backend
# is still working after the loop has stopped. Mapped to honest replacements.
_FORBIDDEN_PHRASES = [
    ("你可以換個說法再試一次", ""),
    ("可以換個說法再試一次", ""),
    ("換個說法再試一次", ""),
    ("換個說法", "換個方式"),
    ("請我接續完成", ""),
    ("我會繼續處理發布步驟", ""),
    ("我會繼續處理", ""),
    ("會繼續處理", ""),
    # Same fault, other wordings: promising an action instead of taking it. Seen on
    # 「學這個技能」 — 「我現在就去下載並安裝…等安裝完成後我再通知你」 with no tool run
    # and nothing installed. The real fix is making the tool usable; this is the
    # backstop so a promise never reads as a completion.
    ("等安裝完成後我再通知你", ""),
    ("安裝完成後我再通知你", ""),
    ("完成後我再通知你", ""),
    ("稍後通知你", ""),
    ("等一下再回報給你", ""),
    ("步數上限", "目前的進度"),
    ("max_elements", ""),
    ("Page.goto", ""),
    # 別對使用者解釋內部機制。模型說「因為系統限制我無法使用搜尋工具(web_search)」時,
    # 既洩漏實作又常與實際執行步驟矛盾;改成一般人聽得懂、且同樣誠實的說法。
    ("網路搜尋工具", "網路搜尋"),
    ("搜尋工具", "網路搜尋"),
    ("因為目前系統限制，", ""),
    ("因為系統限制，", ""),
    ("目前系統限制", "目前"),
    ("系統限制", "目前的限制"),
    # §十: never push a self-service "you do the search/click yourself" when results
    # already exist — 小言 must select and click the candidate itself first.
    ("你可以自己在搜尋框輸入並點一個結果", ""),
    ("你可以自己在搜尋框輸入", ""),
    ("你可以自己點一個結果", ""),
    ("你可以自己點選", ""),
    ("你可以自己點", ""),
    ("請你自己點", ""),
    ("你可以自己搜尋", ""),
    # 通用 Web Agent §二: never offer "I'll copy it, you paste it yourself" as a
    # solution. 小言 must try visual candidate + safe probe; only a real
    # needs_user_attention reason stops it. These self-paste offers are scrubbed.
    ("你自己去 FB 貼上", ""),
    ("你自己去貼上", ""),
    ("你自己到平台貼上", ""),
    ("你自己貼上", ""),
    ("你再自己貼上", ""),
    ("你自己貼", ""),
    ("你自己去發布", ""),
    ("複製到剪貼簿，你", "我先把草稿留著，"),
    ("我把文章複製到剪貼簿", "草稿我先幫你留著"),
    ("你現在可以直接在瀏覽器裡點一下那個發文框", ""),
    ("你現在可以直接在瀏覽器裡點一下", ""),
    ("你可以自己在瀏覽器上點一下那個發文框，它就會展開，然後告訴我", ""),
    ("你可以自己在瀏覽器上點一下那個發文框", ""),
    ("你可以自己在瀏覽器上點一下", ""),
    ("你可以直接在瀏覽器裡點", ""),
    ("你可以直接在瀏覽器畫面上點一下", ""),
    ("編輯器打開後告訴我", ""),
    ("然後告訴我", ""),
    ("框打開之後告訴我", ""),
    ("你先點開發文框", ""),
    # 通用 §四.4/§六: never "next time"; never claim site/API abnormal after it opened.
    ("我會在下一次嘗試", ""),
    ("下一次嘗試改用", ""),
    ("下次再嘗試", ""),
    ("下次再試", ""),
    ("官方實價登錄網站和開放資料 API 今天都回應異常", "我已經開啟官方網站，但查詢步驟還沒完成"),
    ("官方網站和開放資料 API 今天都回應異常", "我已經開啟官方網站，但查詢步驟還沒完成"),
    ("官方網站異常", "查詢步驟卡住"),
    ("API 異常", "查詢步驟卡住"),
    # §七 don't sound like a debug machine / don't over-claim / don't blame the user
    ("我正在理解你", ""),
    ("我正在理解您", ""),
    ("我無法驗證但應該完成了", ""),
    ("我無法驗證但應該已完成", ""),
    ("無法驗證但應該", ""),
]


_PUNCT_ONLY = set("。！？，、,.!?… " + chr(9))

# Measured on a real session: 「我現在就為您播放…」 and 「我馬上為您繼續播放工作音樂！」
# both said on turns where nothing played. The correction in completion_claim is
# the real answer; this is the backstop for the phrasing itself.
_PROMISE_WORDS = ("畫面馬上來", "馬上就來", "馬上好", "稍等我一下",
                  "給我一點時間", "很快就好", "馬上呈上")
_NOT_END = "[^。！？" + chr(10) + "]*"
_PROMISE_SENTENCE = re.compile(
    _NOT_END + "(?:" + "|".join(_PROMISE_WORDS) + ")" + _NOT_END + "[。！？]?")


def _scrub_forbidden(text: str) -> str:
    t = text or ""
    for bad, good in _FORBIDDEN_PHRASES:
        t = t.replace(bad, good)
    t = re.sub(r"你可以[^。！？\n]{0,40}(自己|直接)[^。！？\n]{0,40}(點|貼)[^。！？\n]*(。|！|？)?", "", t)
    t = re.sub(r"請[^。！？\n]{0,20}(自己|手動)[^。！？\n]{0,40}(點|貼)[^。！？\n]*(。|！|？)?", "", t)
    # 本機路徑/sandbox 假下載連結絕不進回覆(模型會自作聰明寫 [下載 檔名](sandbox:/C:\…)
    # ——那不可點還洩本機路徑;真下載點由 UI 依 artifacts 渲染)
    t = re.sub(r"\[([^\[\]]{0,80})\]\((?:sandbox:|file:)[^)]*\)", r"\1", t)
    t = re.sub(r"(?:sandbox:|file:)//?\S+", "", t)
    # A promised deliverable is not a deliverable: 「請稍等我一下，畫面馬上來！」
    # produced no poster, and the next turn said 「我正在規劃接下來的步驟」. The whole
    # sentence goes, terminator included - replacing the phrase alone stranded its
    # punctuation on the end of the previous one.
    t = re.sub(_PROMISE_SENTENCE, "", t)
    # Removing a clause leaves its punctuation behind: 「…安裝這個技能，。」
    t = re.sub(r"[，,、]\s*(?=[。！？!?])", "", t)
    t = re.sub(r"([。！？!?])\s*[，,、]", r"\1", t)
    # Removing a whole clause can leave a line holding nothing but its punctuation
    # (「我會繼續處理。」 -> 「。」). An empty line reads better than a stray mark.
    t = chr(10).join(
        "" if line and all(ch in _PUNCT_ONLY for ch in line) else line
        for line in t.split(chr(10)))
    return t


def _link(match: "re.Match[str]") -> str:
    """[text](url) keeps its address: the reader needs somewhere to go."""
    label, url = match.group(1).strip(), match.group(2)
    return url + " " if label in (url, "") else f"{label} {url} "


def _underscore_bold(match: "re.Match[str]") -> str:
    inner = match.group(1)
    # __init__ / __name__ are identifiers, not emphasis.
    return match.group(0) if re.fullmatch(r"[A-Za-z0-9_]+", inner) else inner


def _strip_inline_md(text: str) -> str:
    """Strip markdown emphasis only where it is PAIRED emphasis around words.

    The old pass removed every `*` pair and every `__x__`: 「3 * 4 * 5」 became
    「3  4  5」, `__init__` became `init`, and 2**10 lost its operator. Links lost
    their address. Emphasis now needs a non-space right inside each marker, and an
    identifier is never emphasis."""
    t = text or ""
    t = re.sub(r"```(?:[A-Za-z0-9_+#.-]*[ \t]+)?([^`]*)```", r"\1", t)   # one-line fence
    t = re.sub(r"`([^`\n]+)`", r"\1", t)                                # `code`
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)                            # images
    t = re.sub(r"\[([^\]]*)\]\((https?://[^)\s]+)\)", _link, t)            # [text](url)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)                        # [text](not a url)
    t = re.sub(r"(?<![A-Za-z0-9*])\*\*\*(?=[^\s*])(.+?)(?<=[^\s*])\*\*\*(?![A-Za-z0-9*])",
               r"\1", t)                                               # ***bold italic***
    t = re.sub(r"(?<![A-Za-z0-9*])\*\*(?=[^\s*])(.+?)(?<=[^\s*])\*\*(?![A-Za-z0-9*])",
               r"\1", t)                                               # **bold**
    t = re.sub(r"(?<![A-Za-z0-9_])__(?=[^\s_])(.+?)(?<=[^\s_])__(?![A-Za-z0-9_])",
               _underscore_bold, t)                                    # __bold__
    t = re.sub(r"(?<![A-Za-z0-9*])\*(?=[^\s*])([^*\n]+?)(?<=[^\s*])\*(?![A-Za-z0-9*])",
               r"\1", t)                                              # *italic*
    # ~~struck~~ reached the owner as literal tildes (「~~3. 買牛奶~~ (已完成)」). Plain text
    # cannot strike through, so the meaning is said instead - once.
    t = re.sub(r"~~(?=\S)(.+?)(?<=\S)~~(\s*[（(]?\s*(?:已完成|完成|已劃掉|劃掉|已刪除)[）)]?)?",
               lambda m: m.group(1) + (m.group(2) or "（已劃掉）"), t)
    # A stray, unpaired ** at the edge of a word; 2**10 and 2 ** 10 keep theirs.
    t = re.sub(r"(?:(?<=^)|(?<=\s))\*\*(?=[^\s*])|(?<=[^\s*])\*\*(?=\s|$)", "", t)
    t = re.sub(r"(?:(?<=^)|(?<=\s))#{2,}(?=\s|$)", "", t)
    t = re.sub(r" +(?=[。，、！？；：])", "", t)
    return re.sub(r"[ \t]{2,}", " ", t).strip()


def _limit_emoji(text: str, level: str) -> str:
    cap = {"none": 0, "low": 1, "medium": 3}.get(level, 1)
    kept = 0
    out = []
    last_kept = True          # whether the emoji a following U+FE0F belongs to was kept
    for ch in text:
        if ch == _VS16:
            if last_kept:
                out.append(ch)
            continue
        if _EMOJI_RE.match(ch):
            last_kept = kept < cap
            if last_kept:
                out.append(ch)
                kept += 1
            # else drop
        else:
            last_kept = True
            out.append(ch)
    return "".join(out).strip() if cap == 0 else "".join(out)


def _split_sentences(text: str) -> list[str]:
    # An ASCII ?/! ends a sentence only when a space follows: inside a URL
    # (https://x.com/a?id=1) it is part of the address, and splitting there broke
    # the link in two.
    parts = re.split(r"(?<=[。！？\n])|(?<=[!?])(?=\s)", text or "")
    return [p.strip() for p in parts if p.strip()]


def _chunk_paragraph(text: str) -> list[str]:
    """Split a long paragraph into reader-friendly chunks (≤4 sentences / ≤120 chars)."""
    sents = _split_sentences(text)
    if len(text) <= MAX_PARA_CHARS and len(sents) <= MAX_PARA_SENTENCES:
        return [text.strip()] if text.strip() else []
    chunks, cur = [], ""
    for s in sents:
        if cur and (len(cur) + len(s) > MAX_PARA_CHARS or len(_split_sentences(cur)) >= 3):
            chunks.append(cur.strip())
            cur = s
        else:
            cur = (cur + s) if cur else s
    if cur.strip():
        chunks.append(cur.strip())
    return chunks


_FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})[ \t]*([A-Za-z0-9_+#.-]*)[ \t]*$")


def _split_code(text: str) -> "list[tuple[bool, str]]":
    """[(is_code, text)] - fenced code blocks kept apart from the prose around them.

    Code is content: its newlines, indentation, `# comments`, `*` and `__dunder__`
    are exactly what the reader needs. An unclosed fence runs to the end."""
    segments: "list[tuple[bool, str]]" = []
    buf: list[str] = []
    fence = ""
    for line in (text or "").replace("\r\n", "\n").split("\n"):
        match = _FENCE_RE.match(line)
        if not fence and match:
            if buf:
                segments.append((False, "\n".join(buf)))
            buf, fence = [line], match.group(1)
            continue
        if fence and match and match.group(1)[0] == fence[0] \
                and len(match.group(1)) >= len(fence) and not match.group(2):
            buf.append(line)
            segments.append((True, "\n".join(buf)))
            buf, fence = [], ""
            continue
        buf.append(line)
    if buf:
        segments.append((bool(fence), "\n".join(buf)))
    return segments


def _code_block(segment: str) -> "dict | None":
    lines = segment.split("\n")
    match = _FENCE_RE.match(lines[0]) if lines else None
    language = match.group(2) if match else ""
    body = lines[1:]
    if body and _FENCE_RE.match(body[-1]) and not _FENCE_RE.match(body[-1]).group(2):
        body = body[:-1]
    code = "\n".join(body).strip("\n")
    if not code.strip():
        return None
    # A paragraph block flagged as code: every client already renders paragraphs,
    # so the code is never dropped; one that knows the flag can show it as code.
    return {"type": "paragraph", "text": code, "code": True, "language": language}


def markdown_to_blocks(text: str, *, emoji_level: str = "low") -> list[dict]:
    """Parse a markdown-ish reply into clean content blocks (symbols stripped).
    Fenced code is kept verbatim as a code paragraph (see _code_block)."""
    blocks: list[dict] = []
    for is_code, segment in _split_code(text):
        if is_code:
            block = _code_block(segment)
            if block:
                blocks.append(block)
        else:
            blocks.extend(_prose_to_blocks(segment, emoji_level=emoji_level))
    return blocks


_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_RULE_RE = re.compile(r"^[\s|:\-]+$")


def _tables_to_lists(text: str) -> str:
    """A markdown table becomes one list item per row (「0502：桃園發車 06:49、台中抵達
    07:27」). The pipes reached the owner as 「| 車次 | 桃園發車 | … |」 in one run-on
    paragraph (2026-10-18); no screen this replies on draws tables."""
    out: list[str] = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        if not _TABLE_ROW_RE.match(lines[i]):
            out.append(lines[i])
            i += 1
            continue
        group = []
        while i < len(lines) and _TABLE_ROW_RE.match(lines[i]):
            group.append(lines[i])
            i += 1
        rows = [[c.strip() for c in g.strip().strip("|").split("|")] for g in group
                if not _TABLE_RULE_RE.match(g)]
        if len(rows) < 2:
            out.extend(group)
            continue
        head, body = rows[0], rows[1:]
        for cells in body:
            rest = "、".join(f"{h} {v}".strip() for h, v in zip(head[1:], cells[1:]) if v)
            out.append("- " + (f"{cells[0]}：{rest}" if rest else cells[0]))
    return "\n".join(out)


def _prose_to_blocks(text: str, *, emoji_level: str = "low") -> list[dict]:
    blocks: list[dict] = []
    lines = _tables_to_lists((text or "").replace("\r\n", "\n")).split("\n")
    para: list[str] = []
    listing: list[tuple[int, str]] = []       # (indent, item text)

    def flush_para():
        if para:
            joined = " ".join(para).strip()
            for chunk in _chunk_paragraph(_strip_inline_md(joined)):
                c = _limit_emoji(chunk, emoji_level).strip()
                if c:
                    blocks.append({"type": "paragraph", "text": c})
            para.clear()

    def clean(item: str) -> str:
        return _limit_emoji(_strip_inline_md(item), emoji_level).strip()

    def flush_list():
        # A nested list was flattened: 「・生活雜事 ・繳電費 ・買牛奶 ・工作與聯絡 ・回客戶信」 -
        # the categories read as to-dos. An item with deeper items under it is their
        # heading; items at the top level with nothing under them stay a list.
        if not listing:
            return
        top = min(indent for indent, _ in listing)
        # Markdown nests at two spaces or more; a one-space wobble is the same level.
        leveled = [(0 if indent - top < 2 else 1, item) for indent, item in listing]
        if all(level == 0 for level, _ in leveled):
            # The same nesting written flat: 「・民生物資：」 then its items at the same
            # level, so the categories read as more items (2026-10-22). An item that
            # ends in a colon with items after it heads the ones up to the next such item.
            heads = [n for n, (_l, item) in enumerate(leveled)
                     if item.rstrip().endswith(("：", ":")) and n + 1 < len(leveled)]
            if heads and len(heads) < len(leveled) - len(heads):
                leveled = [(0 if n in heads or n < heads[0] else 1, item)
                           for n, (_l, item) in enumerate(leveled)]
        listing[:] = leveled
        top = 0
        run: list[str] = []

        def emit_run():
            items = [i for i in run if i]
            if items:
                blocks.append({"type": "list", "items": items})
            run.clear()

        for n, (indent, item) in enumerate(listing):
            has_children = (indent == top and n + 1 < len(listing)
                            and listing[n + 1][0] > top)
            if indent == top and has_children:
                emit_run()
                heading = clean(item).rstrip("：:")
                if heading:
                    blocks.append({"type": "heading", "text": heading})
            else:
                run.append(clean(item))
                if n + 1 < len(listing) and indent > top and listing[n + 1][0] == top:
                    emit_run()          # a group ends where the next top-level item starts
        emit_run()
        listing.clear()

    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            flush_para()
            flush_list()
            continue
        # A markdown divider (***, ---, ___, * * *) is a break between paragraphs: the
        # model framed a drafted LINE message with 「***」 lines and they reached the owner
        # as they were (accuracy benchmark, 2026-11-09).
        if re.match(r"^\s*(?:([*\-_＿—─])\s*){3,}$", line):
            flush_para()
            flush_list()
            continue
        h = re.match(r"^\s*(#{1,6})\s+(.*)$", line)
        if h:
            flush_para()
            flush_list()
            blocks.append({"type": "heading",
                           "text": _limit_emoji(_strip_inline_md(h.group(2)), emoji_level)})
            continue
        li = re.match(r"^(\s*)(?:[•・·●▪◦]\s*|(?:[-*+]|\d+[.)])\s+)(.*)$", line)
        if li:
            flush_para()
            listing.append((len(li.group(1).expandtabs(4)), li.group(2).strip()))
            continue
        q = re.match(r"^\s*>\s?(.*)$", line)
        if q:
            flush_para()
            flush_list()
            blocks.append({"type": "quote",
                           "text": _limit_emoji(_strip_inline_md(q.group(1)), emoji_level)})
            continue
        flush_list()
        para.append(line.strip())
    flush_para()
    flush_list()
    return blocks


def _clean_preserving_newlines(text: str) -> str:
    """Strip tool names / jargon and dedupe filler WITHOUT collapsing newlines
    (paragraph structure must survive for markdown_to_blocks). Fenced code is
    passed through untouched."""
    segments = _split_code(text or "")
    last_prose = max((i for i, (is_code, _) in enumerate(segments) if not is_code), default=-1)
    out: list[str] = []
    for index, (is_code, segment) in enumerate(segments):
        if is_code:
            out.append(segment)
            continue
        t = _scrub_forbidden(segment)
        if index == last_prose:
            t = _dedupe_filler(t)
        t = response_composer.strip_tool_names(t)
        t = response_composer.strip_reason_codes(t)
        t = response_composer.strip_jargon(t)
        # Collapse spaces/tabs inside a line, keep newlines - and keep a line's own
        # indentation: it is what says a list item sits UNDER another. With it gone,
        # 「1. 瀏覽器操作  * 打開網頁  * 填表單」 became thirteen items of one flat list,
        # the four headings among them, and the voice said 「共 13 項」 (2026-11-11).
        t = re.sub(r"(?<=\S)[ \t]{2,}", " ", t)
        t = re.sub(r"\n{3,}", "\n\n", t)          # at most one blank line
        out.append(t.strip())
    return "\n".join(part for part in out if part).strip()


# Fillers that are also the first word of real sentences (好的咖啡廳 / 沒問題的是 /
# 我幫你把…). As a sign-off they stand alone, followed by punctuation.
_FILLER_PREFIXES = ("好的", "沒問題", "我幫你")


def _dedupe_filler(text: str) -> str:
    t = text or ""
    # Strip a reflexive filler SIGN-OFF tail — but ONLY when the phrase genuinely
    # begins a new trailing sentence (immediately after 。！？ or a newline), never
    # when it is embedded mid-sentence in front of real content. Otherwise a result
    # whose tail has no 。！？ before the end (e.g. 「…我幫你算好了：總和 X、平均 Y。」,
    # separated only by 、 / ：) gets eaten whole — the calculate-reply truncation bug.
    # And never a line that carries content: 「好的咖啡廳有：木子咖啡、山小孩、晨光」
    # is an answer, and it vanished. A sign-off tail is short and lists nothing.
    for f in _FILLER:
        after = r"(?:[，,、！!。～~ ]|$)" if f in _FILLER_PREFIXES else ""
        t = re.sub(rf"(?<=[。！？\n])\s*{re.escape(f)}{after}[^。！？\n：:\d]{{0,24}}[。！？]?\s*$",
                   "", t).rstrip()
    # The same sign-off in other words: 「只要直接告訴我具體內容，我隨時動手幫你處理！」,
    # 「後面隨時接著說，我幫你順著理成一份清晰的方案比較！」 - a last sentence that only offers
    # more help (installed replies, 2026-11-20: 「隨時」 in 19 of 174). One that says HOW to
    # do something (a name to call, a menu, a quoted phrase, a number) is kept.
    m = re.search(r"(?<=[。！？!\n])\s*([^。！？!\n]{4,34}[。！？!]?)\s*$", t)
    if m:
        last = m.group(1)
        if (re.search(r"隨時|儘管", last)
                and re.search(r"告訴我|跟我說|說一聲|接著說|吩咐|叫我|找我|處理|幫你|動手", last)
                and not re.search(r"名字|選單|按|點|「|」|\d|設定", last)):
            t = t[:m.start()].rstrip()
    return t.strip()


_SECTION_HINTS = ("category", "categories", "tag", "tags", "topic", "topics", "section",
                  "channel", "list", "archive", "archives", "index")


def _site_name(url: str) -> str:
    """A human-friendly site label from a url host (strip www.), e.g. estate.ltn.com.tw."""
    try:
        host = (urlparse(url).netloc or "").lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:  # noqa: BLE001
        return url


def _source_precision(url: str, kind: str) -> int:
    """How precise this source link is: 3=READ (the exact page 小言 fetched), 2=article-
    looking, 1=other specific page, 0=homepage/section. Used to rank exact pages first and
    drop homepage/section noise when a deeper page on the same site exists."""
    if kind == "read":
        return 3
    try:
        p = urlparse(url)
    except Exception:  # noqa: BLE001
        return 1
    path = (p.path or "").strip("/")
    if not path:
        return 0                                  # homepage
    segs = path.lower().split("/")
    article_like = (bool(re.search(r"\d{4,}", path))
                    or path.lower().endswith((".html", ".htm", ".aspx", ".php", ".shtml")))
    if article_like:
        return 2
    if any(s in _SECTION_HINTS for s in segs):
        return 0                                  # category / section page
    return 2 if len(segs) >= 3 else 1


def _normalize_sources(sources: Optional[list]) -> list[dict]:
    """Normalise + RANK a sources list into [{label, url}] for a clickable source_list.

    Accepts plain strings (legacy) and dicts from web_search / web_fetch / news_research
    ({title|source|label, url|href, kind}). Label prefers the page title, else the site
    name (never a bare url). Ranks the exact page 小言 read and article-looking pages above
    homepage/section pages, and drops a homepage/section link when a deeper page on the
    SAME site is present. Deduped by url|label; empties dropped (honest: no fake source)."""
    raw: list[dict] = []
    seen: set[str] = set()
    for s in (sources or []):
        kind = "found"
        if isinstance(s, str):
            label, url = s.strip(), ""
        elif isinstance(s, dict):
            label = (s.get("title") or s.get("label") or s.get("source") or "").strip()
            url = s.get("url") or s.get("href") or ""
            url = url.strip() if isinstance(url, str) else ""
            if not url.startswith(("http://", "https://")):
                url = ""
            kind = s.get("kind") or "found"
            if not label:
                label = _site_name(url) if url else ""
        else:
            continue
        if not label and not url:
            continue
        key = url or label
        if key in seen:
            continue
        seen.add(key)
        raw.append({"label": label, "url": url, "_read": kind == "read",
                    "_p": _source_precision(url, kind) if url else 0})
    # A content farm or a spam page is not support, even when it was read
    # (research.source_quality) - unless nothing else is left to name.
    from app.research import source_quality

    real = [i for i in raw if not source_quality.low_quality(i["url"], i["label"])]
    if real:
        raw = real
    # Cite what was read. Every search hit used to be listed - TSMC's 「sources」
    # included a warrant page and a gossip item - which claims more support than the
    # answer had. Pages actually read stand alone; with none read, the top three hits.
    if any(i["_read"] for i in raw):
        raw = [i for i in raw if i["_read"] or not i["url"]]
    else:
        linked = sorted((i for i in raw if i["url"]), key=lambda i: -i["_p"])[:3]
        keep = {id(i) for i in linked}
        raw = [i for i in raw if not i["url"] or id(i) in keep]
    # drop homepage/section noise when a deeper page on the SAME site is present
    deep = {_site_name(i["url"]) for i in raw if i["url"] and i["_p"] >= 2}
    pruned = [i for i in raw
              if not (i["_p"] == 0 and i["url"] and _site_name(i["url"]) in deep)]
    pruned.sort(key=lambda i: -i["_p"])           # exact/article first; stable within a tier
    return [{"label": i["label"], "url": i["url"]} for i in pruned]


def _normalize_news(news: Optional[list]) -> list[dict]:
    """Normalise a news list into [{headline, url, source, date}] for a clickable
    news_list. Each item needs a headline and a real http(s) article url (Google News RSS
    gives a per-article link); items missing either are dropped, deduped by url."""
    out: list[dict] = []
    seen: set[str] = set()
    for n in (news or []):
        if not isinstance(n, dict):
            continue
        headline = (n.get("headline") or n.get("title") or "").strip()
        url = (n.get("url") or "").strip()
        if not headline or not url.startswith(("http://", "https://")) or url in seen:
            continue
        seen.add(url)
        out.append({"headline": headline, "url": url,
                    "source": (n.get("source") or "").strip(),
                    "date": (n.get("date") or n.get("published_at") or "").strip()})
    return out


def _blocks_to_plain(blocks: list[dict]) -> str:
    out = []
    for b in blocks:
        if b["type"] == "heading":
            out.append(f"【{b['text']}】")
        elif b["type"] in ("paragraph", "quote", "status", "content"):
            out.append(b.get("text", ""))
        elif b["type"] == "list":
            # One list is one block: its items on consecutive lines. A blank line
            # between every item doubled how long an answer looked (2026-10-22).
            out.append("\n".join(f"・{i}" for i in b.get("items", [])))
        elif b["type"] == "source_list":
            labels = [(i.get("label") or i.get("url") or "") if isinstance(i, dict) else str(i)
                      for i in b.get("items", [])]
            out.append("來源：" + "；".join(x for x in labels if x))
        elif b["type"] == "news_list":
            for it in b.get("items", []):
                meta = " · ".join(x for x in [it.get("source"), it.get("date")] if x)
                out.append(f"・{it.get('headline', '')}" + (f"（{meta}）" if meta else ""))
    text = ""
    for p in (p for p in out if p):
        # A heading sits right on top of what it heads.
        text += ("" if not text else "\n" if text.endswith("】") else "\n\n") + p
    return text


def _speakable(blocks: list[dict], persona: Persona) -> str:
    for b in blocks:
        if b["type"] == "paragraph" and not b.get("code"):
            s = response_composer._strip_for_speech(b["text"])
            return response_composer._first_sentences(s, 3)
    # fall back to a heading
    head = next((b for b in blocks if b["type"] == "heading"), None)
    return head["text"] if head else ""


def _article_blocks(article: dict, emoji_level: str) -> list[dict]:
    blocks: list[dict] = []
    title = article.get("title")
    if title:
        blocks.append({"type": "heading", "text": _strip_inline_md(title)})
    body = article.get("body") or ""
    body_blocks = markdown_to_blocks(body, emoji_level=emoji_level)
    # wrap the article body so the frontend can show it as one editable card
    blocks.append({"type": "content", "content_type": article.get("type", "article"),
                   "editable": bool(article.get("editable", True)),
                   "title": _strip_inline_md(title) if title else "",
                   "blocks": body_blocks, "text": _blocks_to_plain(body_blocks)})
    if article.get("hashtags"):
        blocks.append({"type": "list", "items": list(article["hashtags"])})
    return blocks


def _promote_article(blocks: list[dict]) -> list[dict]:
    """Move the first heading + the content following it into a single editable
    `content` card, keeping the leading paragraphs as the assistant message — so
    the article body is visually separated from 小言's own message."""
    idx = next((i for i, b in enumerate(blocks) if b["type"] == "heading"), None)
    if idx is None:
        return blocks
    # the article runs until a trailing status/source block (kept outside the card)
    tail_start = len(blocks)
    for j in range(idx + 1, len(blocks)):
        if blocks[j]["type"] in ("status", "source_list"):
            tail_start = j
            break
    pre = blocks[:idx]
    body_blocks = blocks[idx + 1:tail_start]
    tail = blocks[tail_start:]
    if not body_blocks:
        return blocks
    content = {"type": "content", "content_type": "article", "editable": True,
               "title": blocks[idx]["text"], "blocks": body_blocks,
               "text": _blocks_to_plain(body_blocks)}
    return pre + [content] + tail


def format_reply(text: str, *, article: Optional[dict] = None, status: Optional[str] = None,
                 actions: Optional[list] = None, sources: Optional[list] = None,
                 news: Optional[list] = None,
                 level: str = "normal", persona: Optional[Persona] = None,
                 speakable: Optional[str] = None,
                 promote_article: bool = False) -> dict[str, Any]:
    """Produce the unified presentation payload. `article` separates content from
    the assistant message; `status` is the publish/task status line. When
    promote_article is set and the reply contains a heading, the article body is
    wrapped into a distinct content card."""
    persona = persona or Persona()
    emoji_level = getattr(persona, "emoji_level", "low")
    clean = _clean_preserving_newlines(text or "")
    blocks = markdown_to_blocks(clean, emoji_level=emoji_level)

    if article:
        blocks = blocks + _article_blocks(article, emoji_level)
    elif promote_article:
        blocks = _promote_article(blocks)
    if status:
        blocks.append({"type": "status", "text": _strip_inline_md(status)})
    src_items = _normalize_sources(sources)
    if src_items:
        blocks.append({"type": "source_list", "items": src_items})
    news_items = _normalize_news(news)
    if news_items:
        blocks.append({"type": "news_list", "items": news_items})

    if level == "compact":
        # keep only the first paragraph/heading for a terse reply
        first = next((b for b in blocks if b["type"] in ("paragraph", "heading")), None)
        blocks = [first] if first else blocks[:1]

    display_text = _blocks_to_plain(blocks)
    spk = speakable or _speakable(blocks, persona)
    spk = response_composer._first_sentences(response_composer._strip_for_speech(spk), 3)
    return {
        "display_text": display_text,
        "content_blocks": blocks,
        "speakable_text": spk,
        "actions": actions or [],
        "status_message": status,
        "level": level,
    }
