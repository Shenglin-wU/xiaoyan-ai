"""Website watchers: 「這個網頁有變就通知我」「有貨了跟我說」「降到 900 以下叫我」.

A watcher is a public page read every so often (web_read: http(s) only, SSRF guard,
size and time caps) and compared with how it read last time - locally, no model per
check, so watching a page all week costs nothing (changedetection.io's idea, Apache-2.0;
nothing copied). It fires on:

  change    the watched part of the page has new lines (lines that are only a time,
            a date or 「3 分鐘前」 do not count: a clock on the page is not news)
  appears   a word shows up that was not there (有貨 / 開賣 / 報名開始)
  below     the first price-like number in the watched part drops under a value
  above     ... goes over a value

The watched part is the lines holding the owner's words (`look_for`), or the whole
page. What fired is said once (notification + voice), then the new reading is the
baseline. A page that cannot be read three checks in a row is paused and said once.
Pages behind a sign-in or drawn by script are refused at creation, honestly.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.routines.watchers")

KINDS = ("change", "appears", "below", "above")
MIN_EVERY_MIN = 15
DEFAULT_EVERY_MIN = 60
MAX_WATCHERS = 30
MAX_LINES = 400
PER_TICK = 3
FAILS_BEFORE_PAUSE = 3
_LOCK = threading.RLock()

# A line that is only a time / date / 「x 分鐘前」 / a view count changes by itself.
_DATE = r"\d{2,4}\s*[/\-.年]\s*\d{1,2}(?:\s*[/\-.月]\s*\d{1,2}\s*日?)?"
_CLOCK = r"(?:[上下]午\s*)?\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AaPp][Mm])?"
_WEEKDAY = r"[（(]?(?:星期|週|周)[一二三四五六日天][)）]?"
_VOLATILE_RE = re.compile(
    rf"^(?:(?=.*\d)(?:{_DATE})?\s*(?:{_WEEKDAY})?\s*(?:{_CLOCK})?\s*(?:{_WEEKDAY})?|"
    r".{0,12}(?:\d+\s*(?:秒|分鐘|小時|天)前|剛剛|昨天|今天)\s*(?:更新|發布|發佈|發表|上傳)?|"
    r"[\d,.\s]*(?:次觀看|觀看次數|views?|人看過|則留言|個讚)[\d,.\s]*)$", re.I)
_PRICE_RE = re.compile(r"(?:NT\$|NTD|\$|＄)?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*(?:元|塊)?")
_PAGE_RE = re.compile(r"https?://|www\.|網址|網頁|頁面|網站|官網|商品頁|這頁|那頁", re.I)
_CHANGE_RE = re.compile(r"變|更新|降價|漲價|有貨|補貨|到貨|開賣|上架|開放報名|釋出|新公告|新文章|新消息|"
                        r"降到|跌到|低於|高於|超過")
_TELL_RE = re.compile(r"通知|告訴我|跟我說|叫我|提醒我|說一聲|講一聲")
_MONITOR_RE = re.compile(r"監看|盯著|盯一下|幫我盯|追蹤.{0,6}(?:價格|網頁|頁面)")


def asks_to_watch(text: str) -> bool:
    """「網頁有變／有貨／降價就通知我」: a watcher, not a reminder routine that would run
    the whole agent every hour."""
    text = text or ""
    if _MONITOR_RE.search(text) and (_PAGE_RE.search(text) or re.search(r"價格|價錢|商品", text)):
        return True
    return bool(_PAGE_RE.search(text) and _CHANGE_RE.search(text) and _TELL_RE.search(text))


def _path() -> Path:
    return paths.DATA_ROOT / "watchers" / "watchers.json"


def _load() -> list[dict]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return [w for w in data if isinstance(w, dict)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(items: list[dict]) -> None:
    from app.files import atomic

    atomic.write_text(_path(), json.dumps(items, ensure_ascii=False, indent=1))


# --- reading the page ------------------------------------------------------------------
def _lines(text: str) -> list[str]:
    out, seen = [], set()
    for raw in (text or "").splitlines():
        line = " ".join(raw.split())[:200]
        if len(line) < 2 or line in seen or _VOLATILE_RE.match(line):
            continue
        seen.add(line)
        out.append(line)
    return out[:MAX_LINES * 4]


def _words(look_for: str) -> list[str]:
    return [w for w in re.split(r"[\s,，、/／]+", look_for or "") if w]


def focus(text: str, look_for: str) -> list[str]:
    """The watched part: lines holding any of the owner's words, with the line after
    (a price often sits on the line under the product name); else the whole page."""
    lines = _lines(text)
    words = _words(look_for)
    if not words:
        return lines[:MAX_LINES]
    out: list[str] = []
    for i, line in enumerate(lines):
        if any(w.lower() in line.lower() for w in words):
            for near in lines[i:i + 2]:
                if near not in out:
                    out.append(near)
    return out[:MAX_LINES]


def number_in(lines: list[str]) -> Optional[float]:
    """The first price-like number in the watched part (a year or a lone digit is not)."""
    for line in lines:
        for m in _PRICE_RE.finditer(line):
            digits = m.group(1).replace(",", "")
            value = float(digits)
            if 1900 <= value <= 2100 and "," not in m.group(1) and not re.search(r"元|\$|＄|NT", m.group(0)):
                continue                       # a year, not a price
            if value >= 10 or re.search(r"元|\$|＄|NT", m.group(0)):
                return value
    return None


def _hash(lines: list[str]) -> str:
    return hashlib.sha1("\n".join(lines).encode("utf-8")).hexdigest()[:16]


def _read(url: str, reader: Optional[Callable] = None) -> dict:
    from app.browser import web_read

    return (reader or web_read.read)(url, timeout=10.0)


# --- making and keeping ----------------------------------------------------------------
def create(url: str, *, look_for: str = "", kind: str = "change", value: Optional[float] = None,
           every_min: int = DEFAULT_EVERY_MIN, name: str = "",
           reader: Optional[Callable] = None) -> dict[str, Any]:
    """Read the page now and keep it as the baseline. {ok, watcher} or {ok: False, reason}."""
    url = (url or "").strip()
    kind = kind if kind in KINDS else "change"
    if kind in ("below", "above") and value is None:
        return {"ok": False, "reason": "no_value"}
    if kind == "appears" and not _words(look_for):
        return {"ok": False, "reason": "no_word"}
    page = _read(url, reader)
    if not page.get("ok") or not (page.get("text") or "").strip():
        return {"ok": False, "reason": "unreadable", "detail": str(page.get("error") or "")}
    part = focus(page["text"], look_for if kind != "appears" else "")
    if kind != "appears" and look_for and not part:
        return {"ok": False, "reason": "not_on_page", "title": page.get("title") or ""}
    number = number_in(part) if kind in ("below", "above") else None
    if kind in ("below", "above") and number is None:
        return {"ok": False, "reason": "no_number", "title": page.get("title") or ""}
    present = kind == "appears" and any(w.lower() in page["text"].lower() for w in _words(look_for))
    w = {"id": f"w{int(time.time() * 1000)}", "url": page.get("final_url") or url,
         "name": (name or page.get("title") or url)[:60], "look_for": look_for[:60], "kind": kind,
         "value": value, "every_min": max(MIN_EVERY_MIN, int(every_min or DEFAULT_EVERY_MIN)),
         "lines": part, "hash": _hash(part), "number": number, "present": present,
         "created_at": time.time(), "last_checked": time.time(), "last_fired": 0.0,
         "fails": 0, "active": True}
    with _LOCK:
        items = [x for x in _load() if not (x.get("url") == w["url"] and x.get("look_for") == w["look_for"]
                                           and x.get("kind") == kind)]
        if len([x for x in items if x.get("active")]) >= MAX_WATCHERS:
            return {"ok": False, "reason": "too_many"}
        items.append(w)
        _save(items)
    return {"ok": True, "watcher": public(w)}


def public(w: dict) -> dict:
    return {"id": w["id"], "name": w.get("name"), "url": w.get("url"), "look_for": w.get("look_for"),
            "kind": w.get("kind"), "value": w.get("value"), "every_min": w.get("every_min"),
            "now": w.get("number") if w.get("kind") in ("below", "above") else
            (w.get("lines") or [])[:3], "active": w.get("active", True)}


def list_watchers() -> list[dict]:
    return [public(w) for w in _load()]


def remove(match: str = "", *, everything: bool = False) -> list[dict]:
    """Remove the watchers whose name / url / words hold `match` (or all). Returns them."""
    match = (match or "").strip().lower()
    with _LOCK:
        items = _load()
        gone = [w for w in items if everything or (match and (
            match in str(w.get("name") or "").lower() or match in str(w.get("url") or "").lower()
            or match in str(w.get("look_for") or "").lower()))]
        if gone:
            _save([w for w in items if w not in gone])
    return [public(w) for w in gone]


# --- checking -------------------------------------------------------------------------
def check(w: dict, *, reader: Optional[Callable] = None, now: Optional[float] = None) -> Optional[str]:
    """Read the page again; update `w` in place. Returns what to tell the owner, or None."""
    w["last_checked"] = now or time.time()
    page = _read(w["url"], reader)
    if not page.get("ok") or not (page.get("text") or "").strip():
        w["fails"] = int(w.get("fails") or 0) + 1
        if w["fails"] >= FAILS_BEFORE_PAUSE:
            w["active"] = False
            return f"「{w['name']}」這個網頁連續 {w['fails']} 次讀不到，我先暫停監看；要再盯的話跟我說。"
        return None
    w["fails"] = 0
    kind, words = w.get("kind"), _words(w.get("look_for") or "")
    if kind == "appears":
        present = any(x.lower() in page["text"].lower() for x in words)
        was = bool(w.get("present"))
        w["present"] = present
        if present and not was:
            line = next((ln for ln in _lines(page["text"]) if any(x.lower() in ln.lower() for x in words)), "")
            return f"「{w['name']}」出現「{w['look_for']}」了" + (f"：{line[:80]}" if line else "") + f"\n{w['url']}"
        return None
    part = focus(page["text"], w.get("look_for") or "")
    if kind in ("below", "above"):
        number = number_in(part)
        if number is None:
            return None
        before = w.get("number")
        w["number"], w["lines"], w["hash"] = number, part, _hash(part)
        limit = float(w.get("value") or 0)
        crossed = number < limit if kind == "below" else number > limit
        was = before is not None and (before < limit if kind == "below" else before > limit)
        if crossed and not was:
            word = "降到" if kind == "below" else "漲到"
            return f"「{w['name']}」{word} {number:,.0f}（你設的是{'低於' if kind == 'below' else '高於'} {limit:,.0f}）\n{w['url']}"
        return None
    digest = _hash(part)
    if digest == w.get("hash"):
        return None
    added = [ln for ln in part if ln not in set(w.get("lines") or [])]
    w["lines"], w["hash"] = part, digest
    if not added:
        return None                          # only lines that went away: nothing new to see
    shown = "；".join(a[:60] for a in added[:3])
    more = f"（還有 {len(added) - 3} 處）" if len(added) > 3 else ""
    return f"「{w['name']}」有更新：{shown}{more}\n{w['url']}"


def due(now: Optional[float] = None) -> list[dict]:
    now = now or time.time()
    return [w for w in _load() if w.get("active", True)
            and now - float(w.get("last_checked") or 0) >= int(w.get("every_min") or DEFAULT_EVERY_MIN) * 60]


def _tell(w: dict, message: str) -> None:
    from app.runtime import notifications

    notifications.add("watch", f"網頁監看：{w.get('name')}", message)
    try:
        from app.orb import voice_out
        from app.voice import runtime as voice_runtime

        if voice_runtime.server_may_speak():
            voice_runtime.wait_until_owner_is_quiet()
            voice_out.speak(message.split("\n")[0], after_current=True)
    except Exception:  # noqa: BLE001 - the notification stands even when nothing speaks
        pass


def run_due(*, now: Optional[float] = None, reader: Optional[Callable] = None,
            tell: Optional[Callable[[dict, str], None]] = None) -> list[str]:
    """Check up to PER_TICK watchers that are due (called by the scheduler tick)."""
    said = []
    for w in due(now)[:PER_TICK]:
        try:
            message = check(w, reader=reader, now=now)
        except Exception as exc:  # noqa: BLE001 - one page never stops the others
            logger.info("watcher %s check failed: %s", w.get("id"), type(exc).__name__)
            continue
        with _LOCK:
            items = _load()
            for i, x in enumerate(items):
                if x.get("id") == w["id"]:
                    if message:
                        w["last_fired"] = time.time()
                    items[i] = w
            _save(items)
        if message:
            (tell or _tell)(w, message)
            said.append(message)
    return said
