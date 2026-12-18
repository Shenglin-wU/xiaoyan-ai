"""SKILL: file_browse — find / list files in a folder the user named, show the
COMPLETE list, then STOP and wait for the user to pick one before reading it
(Phase 5, the security-first deterministic browse path).

Why deterministic (the point): listing/searching a folder is the most dangerous
read path for prompt injection — a malicious document or web page could otherwise
talk the model into scanning the disk. As a deterministic SKILL its trigger is the
USER's message ONLY; file/web CONTENT never reaches skill dispatch, so injected
instructions can never start a browse. It also (a) renders the FULL list itself
(never a model "還有幾個" summary), (b) filters the blacklist PER NODE (a blocked
child's name is never shown; a recursive search never descends into a blocked dir),
and (c) does NOT auto-read content — it lists, stops, and only reads the one file
the user then names.

Mutual exclusivity: excludes paste/routine/calculate/make_table and read_document
(read_document opens ONE explicit file path; file_browse needs a FOLDER/location and
a browse cue), so the two never compete. Tier-2.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_file_browse"

_BROWSE_CUES = ("列出", "列一下", "列資料夾", "列出資料夾", "有哪些", "有什麼", "裡面有什麼",
                "裡面有哪些", "瀏覽", "資料夾內容", "看一下", "看看", "顯示", "哪些檔",
                "有沒有", "找", "搜尋", "讀資料夾", "開資料夾", "列清單")
_SEARCH_CUES = ("找", "搜尋", "搜", "有沒有")
# File-type words -> a filename substring to match in a search.
_FILETYPE = {"excel": "xls", "試算表": "xls", "xlsx": "xls", "word": "doc", "docx": "doc",
             "pdf": "pdf", "csv": "csv", "簡報": "ppt", "ppt": "ppt", "txt": "txt",
             "文字檔": "txt", "文件檔": "doc"}
# A trailing file extension means the target is a FILE (read_document's job), not a folder.
_FILE_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,6}$")
# How far below the named folder a file-type search looks. Unbounded, 「桌面有哪些 pdf」
# walked every project's site-packages: 53 seconds, 300 hits, mostly not the user's files.
_TYPE_SEARCH_DEPTH = 2


# Ranking, not naming. 「幫我找下載資料夾裡最大的五個檔案」 searched the folder for a
# file called 「五個」 and found none; the listing had no size or date to rank by.
_RANK_WORDS = (("最大", "size", True), ("最小", "size", False), ("最新", "mtime", True),
               ("最近", "mtime", True), ("最舊", "mtime", False), ("最早", "mtime", False))
_NUM = r"([0-9]{1,3}|[一兩二三四五六七八九十])"
_COUNT_AFTER_RE = re.compile(_NUM + r" *(?:個|筆|名|份|張|部|支)")
_TOP_N_RE = re.compile(r"前 *" + _NUM)
_TOP_N_BIG_RE = re.compile(r"前 *" + _NUM + r" *大")
_KIND_EXTS = {
    "photo": (".jpg", ".jpeg", ".png", ".heic", ".gif", ".webp", ".bmp", ".tif", ".tiff"),
    "video": (".mp4", ".mov", ".avi", ".mkv", ".wmv", ".m4v"),
}
_RANK_LABEL = {("size", True): "最大", ("size", False): "最小",
               ("mtime", True): "最新", ("mtime", False): "最舊"}


def _number(raw: str) -> int:
    from app.agent import zh_numbers

    n = zh_numbers.to_int(raw)
    return n if n is not None else 10


def _ranking(message: str) -> Optional[tuple[str, bool, int]]:
    """(key, largest_or_newest_first, how_many) when the user asked for a ranking."""
    m = message or ""
    chosen = next(((w, k, first) for w, k, first in _RANK_WORDS if w in m), None)
    if chosen is None:
        big = _TOP_N_BIG_RE.search(m)
        return ("size", True, max(1, min(_number(big.group(1)), 50))) if big else None
    word, key, first = chosen
    after = m.split(word, 1)[1]
    count = _COUNT_AFTER_RE.search(after) or _TOP_N_RE.search(m)
    # 「最大的檔案」 names one file; only a plural (那些 / 幾個) with no number is a list.
    n = _number(count.group(1)) if count else (10 if re.search(r"那些|幾個|哪些|們", after) else 1)
    return key, first, max(1, min(n, 50))


def _size_label(size: int) -> str:
    for unit, scale in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if size >= scale:
            return f"{size / scale:.1f} {unit}"
    return f"{size} B"


def _ranked(loc: str, message: str, ranking: tuple[str, bool, int]) -> dict:
    from datetime import datetime
    from pathlib import Path

    from app.files import browse

    res = browse.list_folder(loc, max_entries=5000)
    if not res.get("ok"):
        return res
    key, first, n = ranking
    kind = ("photo" if any(w in message for w in ("照片", "相片", "圖片")) else
            "video" if "影片" in message else "")
    suffix = next((ext for word, ext in _FILETYPE.items()
                   if word in message or word in message.lower()), "")
    files = []
    for item in res.get("items", []):
        if item.get("is_dir"):
            continue
        name = item.get("name", "").lower()
        if kind and not name.endswith(_KIND_EXTS[kind]):
            continue
        if suffix and not name.rsplit(".", 1)[-1].startswith(suffix):
            continue
        try:
            st = Path(item["path"]).stat()
        except OSError:
            continue
        files.append({**item, "size": st.st_size, "mtime": st.st_mtime})
    files.sort(key=lambda f: f[key], reverse=first)
    top = files[:n]
    for f in top:
        f["detail"] = (_size_label(f["size"]) if key == "size"
                       else datetime.fromtimestamp(f["mtime"]).strftime("%Y-%m-%d %H:%M"))
    return {**res, "items": top, "count": len(top), "mode": "ranked", "truncated": False,
            "rank": _RANK_LABEL[(key, first)]}


# A date filter is a condition too: 「列出文件資料夾裡超過一年沒動過的檔案」 listed all
# eleven items with no date looked at. file_list reports modified dates; the model
# can filter, this listing cannot.
_CONDITION_RE = re.compile(r"如果|的話|要是|超過.{0,12}就|大於.{0,12}就|小於.{0,12}就|"
                           r"沒(?:動|用|開|改|碰)過|超過.{0,6}(?:年|個月|月|週|天)|"
                           r"(?:一|兩|二|三|半|[0-9]+)(?:年|個月|週|天)(?:前|以前|之前)")


_ASKS_ABOUT_CONTENT_RE = re.compile(
    r"提到|提及|寫到|寫了|內容(?:有|包含|提|是|講|說)|裡面(?:有寫|寫著|提到)|包含.{0,8}(?:字|詞|內容)|講到|說到|出現")


def _has_browse_cue(message: str) -> bool:
    return any(c in (message or "") for c in _BROWSE_CUES)


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    from app.agent.skills import calculate as calc
    from app.agent.skills import make_table as mt
    from app.agent.skills import read_document as rd
    from app.agent.skills import routine_reminder as routine
    from app.agent.skills import style_learning_from_paste as paste
    from app.files import browse

    msg = message or ""
    if paste._eligible(msg, context) or routine._eligible(msg, context):
        return False
    if calc._eligible(msg, context) or mt._eligible(msg, context):
        return False
    if rd._eligible(msg, context):          # an explicit single-file read owns it
        return False
    # A condition is a judgement, not a listing. 「找最大的檔案，如果超過 100MB 就告訴我」
    # came back as a top-10 list with the condition never looked at.
    from app.agent import local_file_intent

    # 「找一下我上週下載的報價單」 listed every 報價單 in Downloads, last week or not.
    if _CONDITION_RE.search(msg) or local_file_intent.SAVED_IN_A_PERIOD.search(msg):
        return False
    # 「有沒有重複的檔案」 asks to compare contents; a listing searched for the word 檔案.
    if "重複" in msg:
        return False
    # A question about what is INSIDE the files is not a listing: 「哪些檔案有提到報價？」
    # came back as the four file names with nothing opened.
    if _ASKS_ABOUT_CONTENT_RE.search(msg):
        return False
    # A virus scan is not a listing: 「掃一下我的下載資料夾有沒有病毒」 searched for a file
    # named 「下載資料夾有沒有病毒」 (2026-11-03). The security words are tool_selection's own.
    from app.agent import tool_selection

    if tool_selection._WORD_EVIDENCE["security"].search(msg):
        return False
    # Nor is a question about what a document says, or a request to index a folder:
    # 「幫我把…資料夾建索引，以後我問家裡的事你就從裡面找」 searched for a file named
    # 「事你就從裡面找」 (2026-10-21). docs_index / docs_search are the model's.
    if local_file_intent.asks_whats_inside(msg):
        return False
    loc = browse.resolve_location(msg)
    if not loc or _FILE_EXT_RE.search(loc):  # need a FOLDER/location, not a file
        return False
    return _has_browse_cue(msg)


_NAME_HOLDS_RE = re.compile(
    r"(?:檔名|名稱|名字)(?:裡面|裡|中|上)?(?:含有|包含|帶有|有|含|帶)\s*[「『\"']?"
    r"([^\s「」『』\"'，,。？?的]{1,24})[」』\"']?")


def _extract_query(message: str) -> Optional[str]:
    """A search keyword (search mode), or None (list mode). Conservative: a file-type
    word maps to its extension; an explicit 「找…的 X」keyword is taken; otherwise list."""
    m = message or ""
    low = m.lower()
    # Naming a file type IS the filter, whether or not a search verb was used.
    # 「桌面有哪些 pdf 檔」 uses a browse cue, not a search cue, so the type word was
    # dropped and all 66 desktop items came back - an unfiltered dump answering a
    # filtered question. The search-cue gate belongs only to the free-text branch
    # below, where guessing a keyword without a search verb would be wrong.
    for kw, ext in _FILETYPE.items():
        if kw in m or kw in low:
            return ext
    # The word a name must hold, said outright: 「列出桌面檔名裡有報價的檔案」 listed all 75
    # things on the Desktop (live, 2026-11-11) - no search verb, so no keyword was taken.
    named = _NAME_HOLDS_RE.search(m)
    if named and len(named.group(1)) >= 2:
        return named.group(1)
    if not any(c in m for c in _SEARCH_CUES):
        return None
    # 「找桌面的 報表」 -> the token after the last 的, minus trailing 檔/檔案
    tail = m.rsplit("的", 1)[-1] if "的" in m else ""
    tail = re.sub(r"(檔案|檔|資料|那些|嗎|\s)+$", "", tail).strip()
    return tail if len(tail) >= 2 else None


def _render(res: dict, query: Optional[str]) -> str:
    from app.files import browse

    items = res.get("items", [])
    where = browse.friendly_label(res.get("path") or res.get("root") or "")
    lines: list[str] = []
    if res.get("mode") == "ranked":
        head = f"{where}裡{res.get('rank', '')}的 {len(items)} 個檔案："
    else:
        head = (f"在{where}搜尋「{query}」，找到 {len(items)} 個："
                if query else f"{where}有 {len(items)} 個項目：")
    lines.append(head)
    # Films and covers 小言 made are named as such: a folder of footage is also where
    # they are saved, and the owner asked 「哪些是你剪好的成品」 (2026-10-21).
    from app.media import edit_history

    ours = edit_history.made_here([it.get("path") for it in items if it.get("path")])
    for i, it in enumerate(items, start=1):
        tag = "[資料夾] " if it.get("is_dir") else ""
        detail = f"（{it['detail']}）" if it.get("detail") else ""
        mine = "（小言剪好的成品）" if it.get("path") in ours else ""
        lines.append(f"{i}. {tag}{it['name']}{detail}{mine}")
    if res.get("hidden_blocked"):
        lines.append(f"（另有 {res['hidden_blocked']} 個系統/隱藏/敏感項目，為安全沒有列出。）")
    if res.get("timed_out"):
        # Said, not hidden: the walk stops after a few seconds, nearest folders first.
        lines.append("（這個資料夾裡面東西很多，我先找了靠近上層的地方；要找更裡面的，跟我說是哪個子資料夾。）")
    elif res.get("truncated"):
        lines.append(f"（項目較多，先列出前 {len(items)} 個。）")
    if ours:
        lines.append(f"標「小言剪好的成品」的 {len(ours)} 個是我做過的，畫面上已經有字幕或標題，"
                     "剪新片時我不會把它們當素材，除非你指定。")
    if items:
        lines.append("要看哪一個，跟我說檔名或第幾個；我看過你指定的才會打開。")
    else:
        lines.append("這裡沒有可顯示的項目。")
    return "\n".join(lines)


def _error_message(error: str, loc: str) -> str:
    return {
        "blocked": f"「{loc}」是系統或敏感資料夾，為了安全我不能瀏覽。一般的位置（桌面、文件、下載、其他磁碟）都可以。",
        "not_found": f"找不到「{loc}」這個資料夾，確認一下路徑或名稱。",
        "not_a_directory": f"「{loc}」是一個檔案，不是資料夾；要讀它的內容直接說「讀 {loc}」。",
        "permission_denied": f"「{loc}」我沒有讀取權限，打不開。",
        "empty_query": "要搜尋的話，告訴我關鍵字或檔案類型（例如 excel、pdf）。",
    }.get(error, f"「{loc}」我打不開。")


def _list_envelope(res: dict, query: Optional[str], conversation_id: str) -> dict:
    from app.agent import progress
    from app.db import database

    from app.agent import persona

    ts = database.get_task_state(conversation_id) or {}
    ts["browse_candidates"] = res["items"]
    ts["browse_root"] = res.get("path") or res.get("root")
    database.save_task_state(conversation_id, ts)
    return {
        "status": progress.DONE,
        "friendly_message": persona.current_address_prefix() + _render(res, query),
        "steps": [], "confirmation": None, "context_update": {},
        "metrics": {"llm_rounds": 0, "tool_calls": 1},
        "meta": {"reason": "file_browse", "tool_loop": False, "mode": res.get("mode"),
                 "count": res.get("count")},
    }


def run(message: str, conversation_id: str) -> Optional[dict]:
    from app.agent import progress
    from app.files import browse

    loc = browse.resolve_location(message or "")
    if not loc:
        return None
    ranking = _ranking(message)
    query = None if ranking else _extract_query(message)
    if ranking:
        res = _ranked(loc, message, ranking)
    elif query and query in set(_FILETYPE.values()):
        # A file type is a suffix, and a person asking what is 「in」 a folder means
        # that folder, not every project tree under it.
        res = browse.search_folder(loc, query, extension=query, max_depth=_TYPE_SEARCH_DEPTH)
    elif query:
        res = browse.search_folder(loc, query)
    else:
        res = browse.list_folder(loc)
    if not res.get("ok"):
        return {"status": progress.PARTIAL,
                "friendly_message": _error_message(res.get("error", ""), loc),
                "steps": [], "confirmation": None, "context_update": {},
                "metrics": {"llm_rounds": 0, "tool_calls": 1},
                "meta": {"reason": "file_browse_failed", "error_type": res.get("error")}}
    return _list_envelope(res, query, conversation_id)


# ── phase 2: the user names one of the listed items -> open it ───────────────
def resolve_selection(message: str, candidates: list[dict]) -> Optional[dict]:
    """Map 「第3個 / 3 / 報表.xlsx」to one of the listed candidates, or None."""
    if not candidates:
        return None
    from app.agent import understanding

    m = (message or "").strip()
    # 「第三個」 is how people say it. This used to match \d+ only, so the digits
    # worked and the words did not - and understanding already had the parser that
    # handles both.
    n = understanding.parse_ordinal(m)
    if n is None:
        bare = re.match(r"^\s*(\d+)\s*[\.、)]?\s*$", m)
        n = int(bare.group(1)) if bare else None
    if n is not None and 1 <= n <= len(candidates):
        return candidates[n - 1]
    # filename match (longest candidate name contained in the message)
    best = None
    for c in candidates:
        name = c.get("name", "")
        if name and name.lower() in m.lower():
            if best is None or len(name) > len(best.get("name", "")):
                best = c
    return best


_INFO_RE = re.compile(r"多大|大小|容量|幾\s*[MKGmkg][Bb]|什麼(檔|類型|格式)|哪(一)?種|是什麼|"
                      r"什麼時候|修改時間|日期")
_OPEN_RE = re.compile(r"打開|開啟|讀|內容|播放")
_KIND_LABEL = {".jpg": "JPG 圖片", ".jpeg": "JPG 圖片", ".png": "PNG 圖片", ".gif": "GIF 圖片",
               ".webp": "WebP 圖片", ".heic": "HEIC 照片", ".pdf": "PDF 文件", ".doc": "Word 文件",
               ".docx": "Word 文件", ".xls": "Excel 試算表", ".xlsx": "Excel 試算表",
               ".csv": "CSV 表格", ".ppt": "PowerPoint 簡報", ".pptx": "PowerPoint 簡報",
               ".txt": "文字檔", ".zip": "壓縮檔", ".rar": "壓縮檔", ".7z": "壓縮檔",
               ".mp4": "影片", ".mov": "影片", ".mp3": "音樂", ".wav": "音訊",
               ".exe": "程式", ".lnk": "捷徑"}


# After a listing, 「把 報價單.xlsx 的 B2 改成 50000」 named a listed file, so it was
# taken as a pick: the file was read out and nothing was changed. Naming a file while
# asking for something to be DONE to it is a task, not a choice from the list.
_ACTS_ON_IT_RE = re.compile(
    r"改成|改為|修改|改名|重新命名|換成|移到|搬到|移動|複製|刪|丟到|轉成|存成|做成|匯出|"
    r"摘要|總結|重點|翻譯|整理|加入|加上|填入|填上|合併|壓縮|解壓|分析|比較|寄給|傳給|上傳|列印|印出")


def acts_on_it(message: str) -> bool:
    """The message asks for something to be done to the file, not just to open it."""
    return bool(_ACTS_ON_IT_RE.search(message or ""))


def asks_about(message: str) -> bool:
    """「第二個是什麼檔案？多大？」 asks ABOUT an item; it opened the item instead."""
    m = message or ""
    return bool(_INFO_RE.search(m)) and not _OPEN_RE.search(m)


def describe_selection(cand: dict, index: int) -> dict:
    """What the listed item is - type, size, last change - without opening it."""
    from datetime import datetime

    from app.agent import persona, progress

    p = Path(cand.get("path", ""))
    try:
        st = p.stat()
    except OSError:
        return {"status": progress.PARTIAL, "friendly_message": f"「{p.name}」已經不在那裡了。",
                "steps": [], "confirmation": None, "context_update": {}, "metrics": {},
                "meta": {"reason": "file_info_failed"}}
    when = datetime.fromtimestamp(st.st_mtime).strftime("%Y/%m/%d %H:%M")
    if p.is_dir():
        try:
            count = sum(1 for _ in p.iterdir())
            what = f"資料夾，裡面有 {count} 個項目"
        except OSError:
            what = "資料夾"
    else:
        kind = _KIND_LABEL.get(p.suffix.lower()) or (
            f"{p.suffix.lstrip('.').upper()} 檔" if p.suffix else "沒有副檔名的檔案")
        what = f"{kind}，大小 {_size_label(st.st_size)}"
    text = f"第 {index} 個「{p.name}」是{what}，最後修改在 {when}。要看內容就說「打開第 {index} 個」。"
    return {"status": progress.DONE, "friendly_message": persona.current_address_prefix() + text,
            "steps": [], "confirmation": None, "context_update": {},
            "metrics": {"llm_rounds": 0, "tool_calls": 0},
            "meta": {"reason": "file_info", "tool_loop": False}}


def open_selection(cand: dict, conversation_id: str, message: str) -> dict:
    """Open the chosen item: re-list a folder, or read a file's content."""
    from app.agent import executor, progress
    from app.agent.skills import read_document as rd
    from app.db import database
    from app.files import browse

    path = cand.get("path", "")
    if cand.get("is_dir"):
        res = browse.list_folder(path)
        if res.get("ok"):
            return _list_envelope(res, None, conversation_id)
        return {"status": progress.PARTIAL, "friendly_message": _error_message(res.get("error", ""), path),
                "steps": [], "confirmation": None, "context_update": {}, "metrics": {},
                "meta": {"reason": "file_browse_failed"}}
    # a file: read it through the qualified tool, then clear the pending browse list
    res = executor.run_tool("file_read_document", {"path": path}, confirmed=False)
    ts = database.get_task_state(conversation_id) or {}
    ts.pop("browse_candidates", None)
    ts.pop("browse_root", None)
    database.save_task_state(conversation_id, ts)
    if not res.success:
        return {"status": progress.PARTIAL, "friendly_message": rd._failure_message(res),
                "steps": [], "confirmation": None, "context_update": {},
                "metrics": {"llm_rounds": 0, "tool_calls": 1},
                "meta": {"reason": "read_document_failed", "error_type": res.error_type,
                         "error_detail": res.error_message}}
    return {"status": progress.DONE, "friendly_message": rd._present(res.data),
            "steps": [], "confirmation": None, "context_update": {},
            "metrics": {"llm_rounds": 0, "tool_calls": 1},
            "meta": {"reason": "read_document", "tool_loop": False,
                     "document": {k: res.data.get(k) for k in
                                  ("kind", "char_count", "row_count", "page_count")}}}


SKILL = SkillSpec(
    name="file_browse",
    intent_description=(
        "使用者要小言『列出/瀏覽/搜尋某個資料夾或位置裡有哪些檔案』(桌面、下載、文件、"
        "某個磁碟或資料夾)。小言完整列出清單後停下,等使用者指名要看哪一個才讀它的內容;"
        "不自動把一堆檔案讀進來。本機操作、不搶電腦。"
    ),
    trigger_examples={
        "positive": ["列出我桌面的檔案", "桌面有哪些檔案", "看一下 D:\\work 裡有什麼",
                     "找我下載資料夾裡的 excel", "列出我的使用者資料夾"],
        "negative": ["幫我讀 C:\\a\\報表.xlsx", "幫我算這幾個的平均 35 42",
                     "幫我寫一篇貼文", "學我這些貼文的風格<貼了多篇>"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=("file_read_document",),
    steps=Steps.deterministic(HANDLER),
    output_contract="file_listing",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=66,
    enabled=True,
    kind="tool",
    tier=2,
    intent_key="file_browse",
    requested_actions=("list_files",),
)
# Eligibility + execution here; the router dispatches `run` (phase 1) on a tier-2 gate
# and a state-gated selection resolver (phase 2). Registered by registry.ensure_loaded().
