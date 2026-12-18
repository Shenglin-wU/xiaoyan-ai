"""What the model is told before it makes a deck: how a deck is made here, and what the
last few looked like so the next one is not the same deck again.

Owner, 2026-11-15: 「我不要模板套進去 我要他自己思考…無數種」, then, on three decks made one
after another on the release that carried the rules only in the tool's description:
「還是很醜 很敷衍 背景很單調 也沒有趨勢圖分析…大部分還是文字」. The installed log showed why:
asked for a deck on the property market 「in a company's style」, the model looked nothing
up, looked for no logo (its first guess at the brand's colour was green), wrote no picture
and went straight to the tool. A rule read in a schema is not a way of working; said in the
prompt, in order, before the first step, it is.

Nothing here chooses a look. It keeps the newest few decks' looks (numbers and words about
the look, and the deck's title) and the logo files the owner has had decks made with.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from app import paths
from app.files import atomic

KEEP = 6
SAID = 4
_PAGE = {"plain": "標題在上", "side": "標題在側欄", "paper": "紙張內頁", "rail": "邊欄", "frame": "細線外框"}
_COVER = {"full": "滿版封面", "split": "色塊分割封面", "poster": "海報大字封面", "frame": "外框置中封面",
          "band": "橫帶封面"}
ASKS_FOR_A_DECK_RE = re.compile(r"簡報|投影片|ppt|powerpoint|slide", re.I)

HOW = (
    "\n\n做簡報的做法（每一份都照這個順序，不要直接跳到 create_presentation）："
    "\n① 內容要有東西：題目講趨勢、市場、分析、比較、成績這類該有數字的事，先用 web_search 查兩三次，"
    "找到可以畫成圖的真實數字（逐年的量、各區的價、各類的占比…），再放進 chart（趨勢用 line、占比用 pie、"
    "比較用 column／bar）並寫 source。沒查就寫的數字，頁面上會被標成「示意」。"
    "\n② 使用者說某品牌或某公司的風格：先用 file_search 找他電腦裡的 logo 圖檔（搜尋「logo」，再看檔名挑對的那一個），"
    "找到就放進 design.logo，顏色會直接取自 logo；找不到再用 web_search 查那個品牌的標準色。不要憑印象猜品牌色。"
    "\n③ 人是看圖的：在 design.cover.picture 寫封面要畫什麼，再挑兩三張投影片寫 picture（章節頁、layout=picture 的圖文頁、"
    "或條列頁旁的插圖），一句畫面描述即可，工具會畫好放進去；design.picture_style 寫整份插圖共同的畫風。"
    "\n④ 整份至少三分之一的內容頁要是圖表、數據、流程、對照、表格或圖片，不要連續三頁都是文字，"
    "也不要每頁都用同一種畫法。整份幾乎都是文字的簡報會被工具退回重做。"
    "\n⑤ 份量要夠：使用者沒說幾頁時，內容頁做 8 到 12 張（他說了幾頁就照他說的），每一張都要有自己的重點，不要三四頁就交差。"
    "\n⑥ 樣子由你為這一份自己想：design 的 concept（為什麼這樣設計）、composition（整體構圖）、colors、fonts、shape 都要寫。")


def _path():
    return paths.DATA_ROOT / "experience" / "deck_looks.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - nothing kept yet, or unreadable: nothing to say
        return {"decks": [], "logos": []}
    if isinstance(data, list):                      # the first shape this file had
        data = {"decks": data, "logos": []}
    return {"decks": [r for r in data.get("decks") or [] if isinstance(r, dict)][-KEEP:],
            "logos": [str(p) for p in data.get("logos") or [] if p][-4:]}


def recent() -> list:
    return _load()["decks"]


def logos() -> list:
    """Logo files the owner has had decks made with, that are still there."""
    out = []
    for p in _load()["logos"]:
        try:
            if Path(p).is_file() and p not in out:
                out.append(p)
        except Exception:  # noqa: BLE001
            pass
    return out


def remember(title: str, look: dict, layouts: list, logo: str = "") -> None:
    """The deck just made: its composition, its main colour, its commonest slide kinds."""
    try:
        kinds: dict = {}
        for name in layouts or []:
            kinds[name] = kinds.get(name, 0) + 1
        row = {"title": str(title or "")[:40], "page": look.get("page"), "cover": look.get("cover"),
               "section": look.get("section"), "primary": look.get("primary"), "font": look.get("font"),
               "kinds": sorted(kinds, key=kinds.get, reverse=True)[:3], "at": int(time.time())}
        kept = _load()
        used = [p for p in kept["logos"] if p != logo] + ([logo] if logo else [])
        atomic.write_text(_path(), json.dumps({"decks": (kept["decks"] + [row])[-KEEP:], "logos": used[-4:]},
                                              ensure_ascii=False))
    except Exception:  # noqa: BLE001 - a note about past decks is never worth a failed deck
        pass


def note() -> str:
    """For the model, when a deck may be made this turn: how to go about it, the logo
    files used before, and the looks of the last decks."""
    said = HOW
    used = logos()
    if used:
        said += "\n使用者之前做簡報用過的 logo 圖檔：" + "、".join(used) + "（同一個品牌就直接用）。"
    rows = recent()[-SAID:]
    if rows:
        said += ("\n最近做過的簡報：" + "；".join(
            f"「{r.get('title')}」{_PAGE.get(r.get('page'), '')}、{_COVER.get(r.get('cover'), '')}"
            + (f"、主色 {r.get('primary')}" if r.get("primary") else "") for r in rows)
            + "。這一份的構圖與配色都不要和它們一樣（使用者指定要一樣、或同一個品牌的顏色除外）。")
    return said
