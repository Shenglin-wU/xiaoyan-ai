"""Single parser and bounded search policy for local-file lookup requests.

This module owns the local-vs-web boundary.  It parses intent from components
instead of matching complete command sentences, and it exposes only the normal
user folders plus folders the user explicitly authorized.
"""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path


_LOCAL_SCOPE = re.compile(
    r"(?:我(?:的)?電腦(?:裡面|裡|內部|內|中)?|電腦(?:裡面|裡|內部|內|中)|本機|桌面|下載(?:資料夾)?|"
    r"文件(?:資料夾)?|圖片(?:資料夾)?|照片|相片|影片(?:資料夾)?|資料夾|檔案)",
    re.I,
)
_FIND_ACTION = re.compile(r"(?:幫我|請|麻煩)?\s*(?:找|搜尋|查找)", re.I)
_IMPLICIT_FIND = re.compile(r"(?:應該有|可能有|記得有).{0,80}(?:檔案|文件|圖片|資料夾)", re.I)
_OPEN_ACTION = re.compile(r"(?:並|然後)?\s*(?:打開|開啟|開)", re.I)
# An explicit open. Deliberately not bare 開, which _OPEN_ACTION accepts for stripping
# the query: 「明天要開會，桌面的報告記得帶」 is not a request to open anything.
_OPEN_GATE = re.compile(r"(?:打開|開啟)", re.I)
_FUZZY = re.compile(r"(?:相似|類似|近似|差不多|模糊)", re.I)
# How people say "on the internet". 線上 was missing -- the everyday word for it --
# so 「幫我找一個免費的線上工具」 did not count as the web at all, and the sentence was
# answered by searching the user's folders for a file named after the sentence.
_WEB_SCOPE = re.compile(
    r"(?:網路上|網站上|網頁上|上網|Google|新聞|線上|在網上|網路|網站|網頁|網址|online|"
    # A platform is the web too: 「在 YouTube 找一部教做滷肉飯的影片」 was searched for on
    # disk for 83 seconds because 影片 is also a local folder word.
    r"YouTube|Facebook|Instagram|臉書|抖音|TikTok|Bilibili|Netflix|Spotify|蝦皮|PChome|momo)",
    re.I)

# Things a person looks for that are not files. When the object of 找 is one of
# these, the request is 「find me a way to do this」, and a folder search cannot be
# the answer to it no matter what else the sentence mentions. Same clause, a few
# characters on: the head noun usually carries a modifier -- 去背工具, 剪輯軟體,
# 轉檔網站 -- which a fixed adjective slot did not allow for.
# What a document SAYS, or a request to index documents: this route matches file names
# only, so 「從我桌面的合約資料夾裡找出押金是多少」 searched for a file named 「出押金是多少」.
# docs_search reads the contents (2026-10-21).
_ASKS_WHATS_INSIDE = re.compile(
    r"索引|從(?:裡面|這些|那些|裡頭)[^，。]{0,6}找|是多少|有多少|多少錢|幾(?:號|月|天|年|點|歲|元)|"
    r"什麼時候|何時|哪(?:一)?天|到期|期限|截止|電話|地址|金額|押金|租金|條款|寫(?:了|的|著)?什麼|"
    r"提到|寫到|內容(?:是|有|寫)")
def asks_whats_inside(text: str) -> bool:
    """What a document says (an amount, a date, a phone number), or indexing documents."""
    return bool(_ASKS_WHATS_INSIDE.search(text or ""))


_NOT_A_FILE_OBJECT = re.compile(
    r"(?:找|搜尋|查找)[^，。,.!?！？]{0,12}?"
    r"(?:工具|網站|網頁|方法|辦法|教學|軟體|程式|App|app|APP|服務|平台|外掛|插件)", re.I)

# A file NAME is a local thing wherever it is said. 「幫我找報價單.xlsx」 named no
# folder, so the local route stood down and the web route opened a Google search for
# 「報價單.xlsx」. A file extension, or the owner's own document (我的履歷 / 我上次存的
# 報價單), points at this computer as surely as 桌面 does.
_FILE_EXTENSION = re.compile(
    r"[^\s/]\.(?:xlsx|xlsm|xls|csv|docx|doc|pptx|ppt|pdf|txt|md|rtf|odt|ods|odp|"
    r"jpg|jpeg|png|gif|heic|webp|bmp|mp3|mp4|mov|wav|m4a|zip|rar|7z)(?![A-Za-z0-9])", re.I)
_OWN_DOCUMENT = re.compile(
    r"我(?:的|自己的|上次|之前|前幾天|昨天|剛剛|剛才)(?:存|寫|做|下載|建|傳|掃描)?(?:的|過的|好的)?"
    r"[^，。,.!?！？]{0,8}?"
    r"(?:履歷|報價單|估價單|合約|契約|報告|簡報|發票|收據|報表|企劃書?|提案|講義|筆記|"
    r"清單|名單|表單|證明|掃描檔|草稿|檔案?|文件|存檔)")
_OWNERSHIP_TOKENS = re.compile(
    r"我(?:自己)?的|我(?:上次|之前|前幾天|昨天|剛剛|剛才)(?:存|寫|做|下載|建|傳|掃描)?(?:的|過的|好的)?")

_NAMED_AS_RE = re.compile(r"(?:檔案?|檔按)?\s*(?:名稱|名字|檔名)\s*(?:是|叫做?|為|有)\s*「?([^」\s]+?)」?\s*(?:的)?\s*(?:檔案?)?$")
_GENERIC_TOKENS = re.compile(
    r"(?:幫我|請|麻煩|一下|應該有|應該|裡面|其中|某個|一個|那個|這個|"
    r"我(?:的)?電腦(?:裡面|裡|內部|內|中)?(?:的)?|"
    r"電腦(?:裡面|裡|內部|內|中)(?:的)?|本機|"
    r"桌面(?:資料夾)?|下載(?:資料夾)?|文件(?:資料夾)?|圖片(?:資料夾)?|"
    r"照片|相片|影片(?:資料夾)?|資料夾(?:裡|內|中)?|"
    r"找|搜尋|查找|並打開|然後打開|打開|開啟|"
    r"檔案|文件|圖片|資料|東西|相似的?|類似的?|近似|差不多|模糊|名稱也可以|也可以)",
    re.I,
)

_STANDARD_FOLDERS = ("Desktop", "Downloads", "Documents", "Pictures", "Videos")


@dataclass(frozen=True)
class LocalFileIntent:
    matched: bool
    scope: str = ""
    action: str = ""
    query: str = ""
    fuzzy_match: bool = False
    explicit_locations: tuple[str, ...] = ()

    def public_dict(self) -> dict:
        return asdict(self)


_RANKING = re.compile(r"最(?:大|小|新|舊|近|早|晚|多|少)|前 *[0-9一二三四五六七八九十]+ *(?:個|名|筆|大)|"
                      r"排序|依(?:大小|日期|時間)|按(?:大小|日期|時間)")
# When it was saved is not a name either: 「找一下我上週下載的報價單」 searched for a
# file called 「我上週 的報價單」 for 244 seconds and found none (2026-10-18). The
# model's file tools read dates.
# A period the file was saved in (shared with skills.file_browse, which ranks 「最近」
# itself and so stands down only for a period).
SAVED_IN_A_PERIOD = re.compile(r"(?:上|這|本|前)(?:週|周|星期|禮拜|個月|月)|昨天|前天|今天|今早|"
                               r"(?:幾|[0-9一二三四五六七八九十]+) *(?:天|週|周|個月)(?:前|內)")
_WHEN_SAVED = re.compile(SAVED_IN_A_PERIOD.pattern + r"|剛剛|剛才|最近")


def parse(text: str) -> LocalFileIntent:
    """Parse a local file lookup without relying on complete-sentence rules."""
    raw = (text or "").strip()
    if not raw or _WEB_SCOPE.search(raw):
        return LocalFileIntent(False)
    # Stand down when what is being looked for is a tool or a way, not a file.
    # This route answers without the model (L1), so claiming a turn it does not own
    # means the model never sees it: the sentence that exposed this had 電腦裡 (「電腦裡
    # 沒有剪輯軟體」 -- the thing is ABSENT), 影片 (the subject) and 檔案 (from 「先不要
    # 上傳任何檔案」), every one incidental. Standing down only hands the turn to the
    # model, which has file tools as well as web tools -- a real file lookup loses
    # nothing, a web task stops being answered with a folder search.
    if _NOT_A_FILE_OBJECT.search(raw) or _ASKS_WHATS_INSIDE.search(raw):
        return LocalFileIntent(False)
    # Ranking is not a name. 「幫我找下載資料夾裡最大的五個檔案」 searched for a file
    # CALLED 「裡最大的五個」 for 76 seconds. The model has file_list, which reports
    # size and date, and can rank; this route can only match names.
    if _RANKING.search(raw) or _WHEN_SAVED.search(raw):
        return LocalFileIntent(False)
    # 「找出圖片資料夾裡重複的照片」 compares contents; it searched for a file called
    # 「出 裡重複的」 for 211 seconds. file_find_duplicates is the model's.
    if "重複" in raw:
        return LocalFileIntent(False)
    # Finding is the first half of 「幫我找台南那支影片，剪成直式短影音…」: this route
    # searched Videos for a file named after the whole editing brief and stopped. The
    # model has video_find and video_edit and does both halves.
    from app.agent import understanding as _understanding

    if _understanding._edits_a_video(raw):
        return LocalFileIntent(False)
    names_local =bool(_LOCAL_SCOPE.search(raw) or _FILE_EXTENSION.search(raw)
                       or _OWN_DOCUMENT.search(raw))
    if not (names_local
            and (_FIND_ACTION.search(raw) or _IMPLICIT_FIND.search(raw))):
        return LocalFileIntent(False)

    action = "find_then_open" if _OPEN_ACTION.search(raw) else "find"
    fuzzy = bool(_FUZZY.search(raw))
    locations = tuple(
        folder for folder, words in (
            ("Desktop", ("桌面",)),
            ("Downloads", ("下載",)),
            ("Documents", ("文件",)),
            ("Pictures", ("圖片", "照片", "相片")),
            ("Videos", ("影片",)),
        )
        if any(word in raw for word in words)
    )
    query = _FIND_ACTION.sub(" ", raw, count=1)
    query = _OPEN_ACTION.sub(" ", query)
    query = _OWNERSHIP_TOKENS.sub(" ", query)
    query = _GENERIC_TOKENS.sub(" ", query)
    # The dot of a file name stays: 報價單.xlsx is searched as 報價單.xlsx.
    query = re.sub(r"(?:，|。|、|！|？|,|\.(?![A-Za-z0-9])|!|\?)+", " ", query)
    query = re.sub(r"\s+", " ", query).strip(" '、，。")
    query = re.sub(r"^(?:(?:裡|內|中)?的)\s*", "", query).strip()
    # The name said as 「檔名是 X」「名稱叫 X 的」: only X is searched. 「…一個檔案檔按名稱是
    # 貼紙」 searched for 「檔按名稱是貼紙」 (replay of the owner's requests, 2026-11-07).
    named = _NAMED_AS_RE.search(query)
    if named and named.group(1).strip():
        query = named.group(1).strip()
    return LocalFileIntent(
        True,
        scope="local_files",
        action=action,
        query=query,
        fuzzy_match=fuzzy,
        explicit_locations=locations,
    )


def names_local_scope(text: str) -> bool:
    """Does the sentence point at a place on this computer (下載資料夾, 桌面 …),
    a file by its name (報價單.xlsx), or the owner's own document (我的履歷)?"""
    raw = text or ""
    if _WEB_SCOPE.search(raw):
        return bool(_LOCAL_SCOPE.search(raw))
    return bool(_LOCAL_SCOPE.search(raw) or _FILE_EXTENSION.search(raw)
                or _OWN_DOCUMENT.search(raw))


def names_a_local_open(text: str) -> bool:
    """Is this 打開 / 開啟 aimed at something on this computer?

    A separate question from parse(), on purpose. parse() decides whether the SEARCH
    route may claim a turn, and direct_local_tasks tries that route before its own
    open handlers (_open_path, _open_named_local_item, _open_common_folder). Letting
    打開 into parse() made the search route take 「打開下載資料夾」 and every named-file
    open ahead of the handlers built for them -- six tests failed at once.

    task_complexity asks THIS to keep 「打開電腦裡的成交報表」 model-free (L1), which the
    regex it used to carry did. Same web and not-a-file stand-downs as parse(), so
    「打開一個線上工具」 still reaches the model.
    """
    raw = (text or "").strip()
    if not raw or _WEB_SCOPE.search(raw) or _NOT_A_FILE_OBJECT.search(raw):
        return False
    if _NOT_OPENED_RE.search(raw):
        # 「本機的音量沒有打開」 (heard 「本機電音量沒有打開」) says something is OFF; it is
        # not an order to open a file, and was handed to the file search.
        return False
    return bool(_LOCAL_SCOPE.search(raw) and _OPEN_GATE.search(raw))


_NOT_OPENED_RE = re.compile(r"沒有?(?:打開|開啟|開)|打不開|開不了|開不起來|無法(?:打開|開啟)")


def allowed_search_roots(intent: LocalFileIntent) -> list[Path]:
    """Return bounded roots only: standard user folders + authorized folders."""
    from app.files import known_folders

    standard = [p for rel in _STANDARD_FOLDERS for p in known_folders.all_places(rel)]
    if intent.explicit_locations:
        standard = [p for rel in intent.explicit_locations for p in known_folders.all_places(rel)]

    authorized: list[Path] = []
    try:
        from app.db import database

        for item in database.list_workspaces():
            candidate = Path(str(item.get("path") or "")).expanduser().resolve()
            # Never turn an authorized drive root into an unbounded disk scan.
            if candidate == Path(candidate.anchor):
                continue
            # Pytest workspaces are disposable fixtures, never user-authorized roots.
            # A crashed integration run must not leak them into real local searches.
            lowered_parts = {part.casefold() for part in candidate.parts}
            if "_pytest_tmp" in lowered_parts or any(
                    part.startswith("pytest-") for part in lowered_parts):
                continue
            authorized.append(candidate)
    except Exception:  # noqa: BLE001
        pass

    roots: list[Path] = []
    seen: set[str] = set()
    for root in [*standard, *authorized]:
        try:
            resolved = root.resolve()
        except Exception:  # noqa: BLE001
            continue
        key = os.path.normcase(str(resolved))
        if key in seen or not resolved.is_dir():
            continue
        seen.add(key)
        roots.append(resolved)
    return roots


def _match_score(query: str, name: str, *, fuzzy: bool) -> float:
    q = query.casefold().strip()
    filename = name.casefold().strip()
    stem = Path(name).stem.casefold().strip()
    if filename == q or stem == q:
        return 1.0
    if filename.startswith(q) or stem.startswith(q):
        return 0.94
    if q in filename or q in stem:
        return 0.88
    if not fuzzy:
        return 0.0
    return max(SequenceMatcher(None, q, filename).ratio(),
               SequenceMatcher(None, q, stem).ratio())


def search(intent: LocalFileIntent, *, max_results: int = 40) -> tuple[list[dict], list[Path]]:
    """Search names under bounded roots and return ranked serializable matches."""
    from app.agent import safety

    roots = allowed_search_roots(intent)
    if not intent.query:
        return [], roots
    matches: list[dict] = []
    seen: set[str] = set()
    threshold = 0.66 if intent.fuzzy_match else 0.80
    for root in roots:
        if safety.is_read_blocked(str(root)):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            if safety.is_read_blocked(dirpath):
                dirnames[:] = []
                continue
            dirnames[:] = [
                name for name in dirnames
                if not name.startswith(".")
                and not safety.is_read_blocked(os.path.join(dirpath, name))
            ]
            for name in [*dirnames, *filenames]:
                if name.startswith("."):
                    continue
                score = _match_score(intent.query, name, fuzzy=intent.fuzzy_match)
                if score < threshold:
                    continue
                full = Path(dirpath) / name
                if safety.is_read_blocked(str(full)):
                    continue
                key = os.path.normcase(str(full))
                if key in seen:
                    continue
                seen.add(key)
                matches.append({
                    "name": name,
                    "path": str(full),
                    "is_dir": full.is_dir(),
                    "score": round(score, 4),
                    "root": str(root),
                })
    matches.sort(key=lambda item: (-float(item["score"]), len(str(item["name"])),
                                   str(item["name"]).casefold()))
    return matches[:max_results], roots
