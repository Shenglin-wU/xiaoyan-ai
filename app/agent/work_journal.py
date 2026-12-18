"""Every piece of work sorted into a lane, recorded, and filed (2026-11-07).

Owner, after reading how a one-person company set up its own agent (each incoming job
goes to one of six lanes, each lane has its own steps, and when it is done the result is
written back and archived): 「分類歸檔的動作也加進去」.

- A lane is a kind of work: 例行工作 / 臨時交辦 / 內容創作 / 客戶接案 / 財務 / 生活 by
  default. The owner can rename, add or remove lanes and give each one its words and its
  own way of working (`how`), kept in `DATA_ROOT/experience/work_lanes.json`.
- A turn is put in a lane by its words (no model call, nothing on the reply's critical
  path). A booked run is always 例行工作. The lane's `how` goes into that turn's prompt.
- A turn that DID something (not only looked) is recorded when it ends: when, the
  request, the lane, how it went, and the files it made
  (`DATA_ROOT/experience/work_journal.json`, newest 2000, written whole or not at all).
- 歸檔 moves the files 小言 made in a period into one folder per lane and month
  (Downloads\\小言作品\\歸檔\\<lane>\\<YYYY-MM>), asked first, undoable with 復原.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from app import paths

logger = logging.getLogger(__name__)

MAX_ENTRIES = 2000
MAX_LANES = 12
ROUTINE_LANE = "例行工作"
DEFAULT_LANE = "臨時交辦"

# Checked in this order: the first lane whose words appear wins. Finance and client work
# come before content because 「幫客戶寫報價單」 is client work, not writing.
DEFAULT_LANES: list[dict[str, Any]] = [
    {"name": "例行工作", "words": ["每天", "每週", "每周", "每個禮拜", "每禮拜", "每月", "例行", "週報", "周報",
                               "月報", "日報", "固定"], "how": ""},
    {"name": "財務", "words": ["記帳", "帳本", "帳單", "發票", "收據", "報帳", "請款", "付款", "繳費", "匯率",
                             "股票", "股價", "薪水", "薪資", "預算", "稅", "貸款", "房貸", "存款", "花費", "支出",
                             "收入", "對帳"], "how": ""},
    {"name": "客戶接案", "words": ["客戶", "報價", "估價", "合約", "契約", "接案", "提案", "案子", "業主", "屋主",
                               "買方", "賣方", "帶看", "物件", "成交", "斡旋", "委託", "廠商", "會議記錄"],
     "how": ""},
    {"name": "內容創作", "words": ["貼文", "發文", "文章", "文案", "部落格", "腳本", "影片", "短影音", "剪輯", "剪",
                               "海報", "封面", "插圖", "做圖", "簡報", "標題", "臉書", "fb", "ig", "脆", "threads",
                               "youtube", "直播", "粉專"], "how": ""},
    {"name": "生活", "words": ["天氣", "音樂", "歌", "餐廳", "吃", "旅遊", "行程", "生日", "家人", "小孩", "老婆",
                             "老公", "爸", "媽", "買", "訂", "看病", "醫院"], "how": ""},
    {"name": DEFAULT_LANE, "words": [], "how": ""},
]

_LOCK = threading.Lock()


def _dir() -> Path:
    return paths.DATA_ROOT / "experience"


def _journal_path() -> Path:
    return _dir() / "work_journal.json"


def _lanes_path() -> Path:
    return _dir() / "work_lanes.json"


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except Exception:  # noqa: BLE001 - a damaged file is read as empty, never a failed turn
        logger.warning("work journal: %s unreadable", path.name)
        return default


def _write_json(path: Path, value) -> None:
    from app.files import atomic

    atomic.write_text(path, json.dumps(value, ensure_ascii=False, indent=1))


# ── lanes ─────────────────────────────────────────────────────────────────

def lanes() -> list[dict[str, Any]]:
    """The owner's lanes, or the defaults. The catch-all lane is always last."""
    kept = _read_json(_lanes_path(), None)
    if not isinstance(kept, list) or not kept:
        return [dict(lane, words=list(lane["words"])) for lane in DEFAULT_LANES]
    out = [lane for lane in kept if isinstance(lane, dict) and str(lane.get("name") or "").strip()]
    if not any(lane["name"] == DEFAULT_LANE for lane in out):
        out.append({"name": DEFAULT_LANE, "words": [], "how": ""})
    return out


def _clean_name(name: str) -> str:
    return re.sub(r"[\\/:*?\"<>|\s]+", "", str(name or ""))[:12]


def set_lane(name: str, *, words: list[str] | None = None, how: str | None = None,
             rename_to: str = "", remove: bool = False) -> dict[str, Any]:
    """Add, change, rename or remove one lane. Returns {"ok", "reason"?, "lanes"}."""
    name = _clean_name(name)
    if not name:
        return {"ok": False, "reason": "no_name"}
    with _LOCK:
        current = lanes()
        found = next((lane for lane in current if lane["name"] == name), None)
        if remove:
            if found is None:
                return {"ok": False, "reason": "not_found", "lanes": current}
            if name == DEFAULT_LANE:
                return {"ok": False, "reason": "keep_default", "lanes": current}
            current = [lane for lane in current if lane["name"] != name]
        else:
            if found is None:
                if len(current) >= MAX_LANES:
                    return {"ok": False, "reason": "too_many", "lanes": current}
                found = {"name": name, "words": [], "how": ""}
                current.insert(max(len(current) - 1, 0), found)     # the catch-all stays last
            if words is not None:
                found["words"] = [w.strip() for w in words if str(w).strip()][:30]
            if how is not None:
                found["how"] = str(how).strip()[:300]
            new_name = _clean_name(rename_to)
            if new_name and new_name != name:
                if any(lane["name"] == new_name for lane in current):
                    return {"ok": False, "reason": "name_taken", "lanes": current}
                if name == DEFAULT_LANE:
                    return {"ok": False, "reason": "keep_default", "lanes": current}
                found["name"] = new_name
        _write_json(_lanes_path(), current)
        return {"ok": True, "lanes": current}


def lane_for(request: str, *, routine: bool = False) -> str:
    """The lane a request belongs to, by its own words. A booked run is routine work."""
    current = lanes()
    if routine and any(lane["name"] == ROUTINE_LANE for lane in current):
        return ROUTINE_LANE
    text = str(request or "").lower()
    for lane in current:
        for word in lane.get("words") or []:
            w = str(word).lower()
            if not w:
                continue
            # A latin word is a word on its own: 「fb」 is not inside 「feedback」.
            if re.fullmatch(r"[a-z0-9]+", w):
                if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", text):
                    return lane["name"]
            elif w in text:
                return lane["name"]
    return DEFAULT_LANE


def how_note(request: str, *, routine: bool = False) -> str:
    """The owner's own way for this lane, for the turn's prompt ("" when none)."""
    name = lane_for(request, routine=routine)
    lane = next((lane for lane in lanes() if lane["name"] == name), None)
    how = str((lane or {}).get("how") or "").strip()
    if not how:
        return ""
    return f"\n\n這件事屬於主人的「{name}」類工作，主人對這類工作的做法：{how}（照這個做，除非這次另有交代）。"


# ── the journal ───────────────────────────────────────────────────────────

def _load() -> list[dict[str, Any]]:
    data = _read_json(_journal_path(), [])
    return data if isinstance(data, list) else []


def record(request: str, *, outcome: str, files: list[str] | None = None, tools: list[str] | None = None,
           routine: bool = False, conversation_id: str = "", at: float | None = None) -> dict[str, Any] | None:
    """Keep one piece of work. Returns the entry, or None when there was nothing to keep."""
    request = re.sub(r"\s+", " ", str(request or "")).strip()
    if not request:
        return None
    try:
        from app.agent import user_memory

        if user_memory._looks_secret(request):          # a request with a secret in it is not kept
            return None
    except Exception:  # noqa: BLE001
        pass
    entry = {"id": uuid.uuid4().hex[:12], "at": float(at if at is not None else time.time()),
             "request": request[:200], "lane": lane_for(request, routine=routine), "outcome": outcome,
             "files": [str(f) for f in dict.fromkeys(files or []) if f][:20],
             "tools": [t for t in dict.fromkeys(tools or []) if t][:12],
             "routine": bool(routine), "conversation_id": conversation_id}
    with _LOCK:
        entries = _load()
        entries.append(entry)
        _write_json(_journal_path(), entries[-MAX_ENTRIES:])
    logger.info("work journal: kept in %s (%d files)", entry["lane"], len(entry["files"]))
    return entry


_PERIODS = ("today", "yesterday", "week", "last_week", "month", "last_month", "all")


def _bounds(period: str, now: dt.datetime | None = None) -> tuple[float, float]:
    now = now or dt.datetime.now()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "today":
        start, end = day, now + dt.timedelta(seconds=1)
    elif period == "yesterday":
        start, end = day - dt.timedelta(days=1), day
    elif period == "week":
        start, end = day - dt.timedelta(days=day.weekday()), now + dt.timedelta(seconds=1)
    elif period == "last_week":
        this_week = day - dt.timedelta(days=day.weekday())
        start, end = this_week - dt.timedelta(days=7), this_week
    elif period == "month":
        start, end = day.replace(day=1), now + dt.timedelta(seconds=1)
    elif period == "last_month":
        first = day.replace(day=1)
        start, end = (first - dt.timedelta(days=1)).replace(day=1), first
    else:
        return 0.0, float("inf")
    return start.timestamp(), end.timestamp()


def entries(period: str = "week", lane: str = "", *, now: dt.datetime | None = None) -> list[dict[str, Any]]:
    start, end = _bounds(period if period in _PERIODS else "week", now)
    lane = _clean_name(lane)
    return [e for e in _load() if start <= float(e.get("at") or 0) < end and (not lane or e.get("lane") == lane)]


def tally(items: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in items:
        out[e.get("lane") or DEFAULT_LANE] = out.get(e.get("lane") or DEFAULT_LANE, 0) + 1
    return out


# ── filing ────────────────────────────────────────────────────────────────

def archive_root() -> Path:
    from app.files import protected_folders

    return protected_folders.fallback_folder() / "歸檔"


def _inside(path: Path, folder: Path) -> bool:
    try:
        return os.path.normcase(str(path.resolve())).startswith(os.path.normcase(str(folder.resolve())) + os.sep)
    except OSError:
        return False


def plan_filing(period: str = "month", lane: str = "", *, now: dt.datetime | None = None) -> list[tuple[str, str]]:
    """(from, to) pairs for the files still where they were made. Nothing is moved here."""
    from app.files.service import _versioned

    root = archive_root()
    pairs: list[tuple[str, str]] = []
    taken: set[str] = set()
    for e in entries(period, lane, now=now):
        month = dt.datetime.fromtimestamp(float(e.get("at") or 0)).strftime("%Y-%m")
        for f in e.get("files") or []:
            source = Path(f)
            key = os.path.normcase(str(source))
            if key in taken or not source.is_file() or _inside(source, root):
                continue
            taken.add(key)
            target = _versioned(root / _clean_name(e.get("lane") or DEFAULT_LANE) / month / source.name)
            while os.path.normcase(str(target)) in {os.path.normcase(b) for _, b in pairs}:
                target = target.with_name(target.stem + "_1" + target.suffix)
            pairs.append((str(source), str(target)))
    return pairs


def file_away(period: str = "month", lane: str = "", *, now: dt.datetime | None = None) -> dict[str, Any]:
    """Move the period's files into the archive, one undo entry for all of them."""
    import shutil

    from app.files import undo_journal

    pairs = plan_filing(period, lane, now=now)
    moved: list[tuple[str, str]] = []
    failed: list[str] = []
    for source, target in pairs:
        try:
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(source, target)
            if Path(target).is_file() and not Path(source).exists():
                moved.append((source, target))
            else:
                failed.append(source)
        except OSError:
            failed.append(source)
    if moved:
        undo_journal.record("move", moves=moved, summary=f"歸檔 {len(moved)} 個檔案")
        where = {os.path.normcase(a): b for a, b in moved}
        with _LOCK:
            kept = _load()
            for e in kept:
                e["files"] = [where.get(os.path.normcase(f), f) for f in e.get("files") or []]
            _write_json(_journal_path(), kept)
    return {"moved": moved, "failed": failed, "root": str(archive_root())}


# ── what the loop calls when a turn ends ──────────────────────────────────

# Steps that only look: reading, searching, listing, checking. A turn of only these did no
# work to keep (a weather question is not a job done).
_LOOKING_RE = re.compile(
    r"snapshot|search|fetch|_read|read_|_list|list_|_info|get_|find|inspect|observe|status|weather|quote|"
    r"exchange_rate|lottery|briefing|_check|check_|analyze|calculate|wait|request_tools|work_journal|"
    r"bring_to_front|focus|screenshot|holidays|fuel_price|earthquake|air_quality|transcript|options",
    re.I)


def did_work(steps: list[dict]) -> bool:
    return any(st.get("success") and not _LOOKING_RE.search(str(st.get("tool") or "")) for st in steps or [])


def note_turn(request: str, result: dict, *, conversation_id: str = "", routine: bool = False) -> None:
    """Record a finished turn in the background (off the reply's path)."""
    from app.agent import progress

    status = result.get("status")
    steps = result.get("steps") or []
    if status not in (progress.DONE, progress.PARTIAL) or result.get("confirmation") or not did_work(steps):
        return
    files = list((result.get("context_update") or {}).get("_made_files") or [])
    tools = [str(st.get("tool")) for st in steps if st.get("success")]
    outcome = "done" if status == progress.DONE else "partial"

    def _keep() -> None:
        try:
            record(request, outcome=outcome, files=files, tools=tools, routine=routine,
                   conversation_id=conversation_id)
        except Exception:  # noqa: BLE001 - a record is never worth a failed turn
            logger.debug("work journal: not kept", exc_info=True)

    threading.Thread(target=_keep, daemon=True, name="xiaoyan-work-journal").start()
