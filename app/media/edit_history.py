"""What each finished edit was made of, so the owner can change any piece of it.

「第二張插圖拿掉」「第三句字幕的燒錄改成備份」「前天剪的那支標題換掉」: a revision
used to know only the LAST edit's request - not what the editor itself decided (the
emoji it added, the subtitles it heard, the hook it chose) and not any earlier film.
Every edit now leaves an entry: the request as it stood, and a numbered sheet of
what is on screen. A revision names numbers from that sheet, or words to fix in the
subtitles, and the request is changed accordingly and edited again.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Optional

HISTORY_MAX = 20
# Revision instructions: they change the request; they are not settings of their own.
# subtitle_fixes is not here: it is both an instruction and a setting the next
# revision must keep (a fix dropped from the record came back wrong next time).
REVISION_KEYS = ("revise_last", "video", "remove_items", "change_items")
_KIND_ZH = {"illustration": "插圖", "emoji": "表情", "broll": "插入畫面", "callout": "大字",
            "list": "條列", "counter": "數字",
            # The numbered sheet read 「5. 0:22 stat「1380萬」」 to the owner.
            "steps": "步驟卡", "compare": "對比卡", "quote": "金句卡", "stat": "數據卡", "chapter": "段落標題卡"}


def _file() -> Path:
    from app import paths

    return paths.DATA_ROOT / "video_edits.json"


def load() -> list[dict]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


_LOCK = threading.Lock()


def record(payload: dict, output: Path, sheet: dict) -> None:
    from app.files import atomic

    # Read, change and save as one step (an edit from the orb and one from the web at
    # the same moment each lost the other's), and the save is whole or nothing.
    with _LOCK:
        entries = [e for e in load() if e.get("output") != str(output)]
        keep = {k: v for k, v in payload.items() if k not in REVISION_KEYS and v not in (None, "", [])}
        entries.append({"output": str(output), "name": Path(output).name, "payload": keep, "sheet": sheet,
                        "at": time.time()})
        try:
            atomic.write_text(_file(), json.dumps(entries[-HISTORY_MAX:], ensure_ascii=False))
        except OSError:
            pass


_MEDIA = (".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".png", ".jpg", ".jpeg")


def _key(path) -> str:
    import os

    try:
        return os.path.normcase(str(Path(str(path)).resolve()))
    except OSError:
        return os.path.normcase(str(path))


def made_here(paths) -> set[str]:
    """Which of these files 小言 made (a finished film, a translated version, a cover).

    A folder of footage is also where the finished films are saved (「存回同一個資料夾」),
    and a finished film has its words burned into the picture: cut again as footage, the
    old subtitles and title come along. Read from the edit history and from the
    artifact index, which registers every file a tool of 小言 wrote. Returns the given
    paths (as given) that are 小言's."""
    wanted = {_key(p): str(p) for p in paths or [] if str(p).lower().endswith(_MEDIA)}
    if not wanted:
        return set()
    ours = {_key(e.get("output")) for e in load() if e.get("output")}
    try:
        from app.artifacts import store

        ours |= {_key(a.get("local_path")) for a in store._load_for_read().values()
                 if isinstance(a, dict) and a.get("local_path")}
    except Exception:  # noqa: BLE001 - an unreadable index marks nothing
        pass
    return {given for key, given in wanted.items() if key in ours}


MADE_NOTE = "（小言剪好的成品，畫面上已經有字幕／標題，不要拿來當素材，除非使用者指定要它）"


def find(hint: str = "") -> Optional[dict]:
    """The edit the owner means: one whose file name holds the words (newest first),
    else the latest."""
    entries = load()
    if not entries:
        return None
    words = [w for w in str(hint or "").replace("，", " ").split() if w]
    if words:
        for e in reversed(entries):
            name = str(e.get("name") or "").casefold()
            if all(w.casefold() in name for w in words):
                return e
        return None
    return entries[-1]


# ── the sheet ───────────────────────────────────────────────────────────────

def _clock(t: float) -> str:
    t = max(0.0, float(t or 0.0))
    return f"{int(t // 60)}:{int(t % 60):02d}"


def sheet(placed_beats: list, heard_lines: list, plan) -> dict:
    beats = []
    for n, b in enumerate(sorted(placed_beats or [], key=lambda x: x.get("start", 0.0)), start=1):
        beats.append({**b, "n": n})
    subtitles = [{"n": i, "start": round(float(ln.get("start", 0.0)), 1), "text": str(ln.get("text") or "")}
                 for i, ln in enumerate(heard_lines or [], start=1)]
    return {"beats": beats, "subtitles": subtitles, "hook": getattr(plan, "hook_text", "") or "",
            "caption_look": getattr(plan, "caption_look", "") or "", "aspect": getattr(plan, "aspect", "")}


def describe(sheet_: dict, *, max_items: int = 12) -> str:
    """The numbered list said in the reply, so 「拿掉第 2 個」 means something."""
    beats = sheet_.get("beats") or []
    if not beats:
        return ""
    bits = []
    for b in beats[:max_items]:
        what = str(b.get("what") or "")
        bits.append(f"{b['n']}. {_clock(b.get('start', 0))} {_KIND_ZH.get(b.get('kind'), b.get('kind'))}"
                    + (f"「{what[:14]}」" if what else ""))
    more = len(beats) - max_items
    return ("畫面上加的東西（要拿掉或改，說號碼就好）：" + "；".join(bits)
            + (f"；還有 {more} 個" if more > 0 else "") + "。")


# ── applying a revision ─────────────────────────────────────────────────────

def apply(entry: dict, changes: dict) -> tuple[dict, list[str]]:
    """The entry's request with this revision applied, and what could not be done."""
    base = dict(entry.get("payload") or {})
    merged = {**base, **{k: v for k, v in changes.items()
                         if k not in REVISION_KEYS and v not in (None, "", [])}}
    problems: list[str] = []
    beats_on_screen = {int(b["n"]): b for b in (entry.get("sheet") or {}).get("beats") or [] if "n" in b}
    storyboard = [dict(b) for b in base.get("storyboard") or [] if isinstance(b, dict)]
    if "storyboard" in changes and changes.get("storyboard"):
        storyboard = [dict(b) for b in changes["storyboard"] if isinstance(b, dict)]
    skip = list(base.get("auto_emoji_skip") or [])
    drop_src: set[int] = set()

    for raw in changes.get("remove_items") or []:
        b = beats_on_screen.get(_int(raw))
        if b is None:
            problems.append(f"沒有第 {raw} 個")
        elif b.get("auto"):
            skip.append(b.get("start", 0.0))
        elif isinstance(b.get("src"), int):
            drop_src.add(b["src"])
    for change in changes.get("change_items") or []:
        if not isinstance(change, dict):
            continue
        b = beats_on_screen.get(_int(change.get("n")))
        if b is None:
            problems.append(f"沒有第 {change.get('n')} 個")
            continue
        fields = {k: change[k] for k in ("text", "emoji", "prompt", "find", "items", "to", "suffix", "kind")
                  if change.get(k) not in (None, "", [])}
        if b.get("auto") or not isinstance(b.get("src"), int) or b["src"] >= len(storyboard):
            # The editor added it; the owner's version takes its place at the same moment.
            skip.append(b.get("start", 0.0))
            storyboard.append({"kind": fields.pop("kind", b.get("kind")), "start": b.get("start", 0.0), **fields})
        else:
            storyboard[b["src"]].update(fields)
    if drop_src:
        storyboard = [b for k, b in enumerate(storyboard) if k not in drop_src]
    if storyboard or "storyboard" in base:
        merged["storyboard"] = storyboard
    if skip:
        merged["auto_emoji_skip"] = sorted(set(round(float(t), 2) for t in skip))
    fixes = list(base.get("subtitle_fixes") or [])
    new_fixes = [{"from": str(f["from"]).strip(), "to": str(f.get("to") or "")}
                 for f in changes.get("subtitle_fixes") or []
                 if isinstance(f, dict) and str(f.get("from") or "").strip()]
    fixes += [f for f in new_fixes if f not in fixes]
    if fixes:
        merged["subtitle_fixes"] = fixes
    # A picture placed 「when 備份 is said」 must follow the word when 備份 becomes 存檔,
    # or it is not found and silently left out.
    if new_fixes and merged.get("storyboard"):
        for b in merged["storyboard"]:
            if isinstance(b.get("at"), str):
                b["at"] = fix_text(b["at"], new_fixes)
            if isinstance(b.get("item_at"), list):
                b["item_at"] = [fix_text(str(q), new_fixes) for q in b["item_at"]]
    return merged, problems


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


# ── fixing what was heard ───────────────────────────────────────────────────

def fix_words(words: list, fixes: list) -> list:
    """Subtitles corrected as the owner said: 「燒錄」 -> 「備份」. Words carry times, so
    the text is laid out a character at a time (each remembering its word), replaced,
    and the new characters share the replaced span's time and its first word. Words
    the fix does not touch come back exactly as they were - where a line breaks
    depends on them."""
    pairs = [(str(f.get("from") or ""), str(f.get("to") or "")) for f in fixes or [] if isinstance(f, dict)]
    pairs = [(a, b) for a, b in pairs if a]
    if not words or not pairs:
        return words
    chars: list[tuple[float, float, str, int]] = []
    for k, (s_, e, w) in enumerate(words):
        text = str(w)
        n = max(1, len(text))
        step = (float(e) - float(s_)) / n
        chars += [(float(s_) + i * step, float(s_) + (i + 1) * step, ch, k) for i, ch in enumerate(text)]
    touched: set[int] = set()
    for old, new in pairs:
        text = "".join(c[2] for c in chars)
        at = text.find(old)
        while at >= 0:
            span = chars[at:at + len(old)]
            s_, e, owner = span[0][0], span[-1][1], span[0][3]
            touched.update(c[3] for c in span)
            step = (e - s_) / max(1, len(new))
            chars[at:at + len(old)] = [(s_ + i * step, s_ + (i + 1) * step, ch, owner)
                                       for i, ch in enumerate(new)]
            text = "".join(c[2] for c in chars)
            at = text.find(old, at + len(new))
    out = []
    for k, (s_, e, w) in enumerate(words):
        if k not in touched:
            out.append((s_, e, w))
            continue
        mine = [c for c in chars if c[3] == k]
        if mine:
            out.append((mine[0][0], mine[-1][1], "".join(c[2] for c in mine)))
    return out


def fix_text(text: str, fixes: list) -> str:
    for f in fixes or []:
        if isinstance(f, dict) and f.get("from"):
            text = str(text).replace(str(f["from"]), str(f.get("to") or ""))
    return text


def what_of(beat: dict) -> str:
    kind = beat.get("kind")
    if kind == "emoji":
        return str(beat.get("emoji") or "")
    if kind in ("callout",):
        return str(beat.get("text") or "")
    if kind == "list":
        return "、".join(str(x) for x in beat.get("items") or [])[:20]
    if kind == "counter":
        return f"{beat.get('to', '')}{beat.get('suffix', '')}"
    if kind == "steps":
        return "、".join(str(x) for x in beat.get("items") or [])[:20]
    if kind == "compare":
        return f"{beat.get('before', '')} → {beat.get('after', '')}"[:24]
    if kind == "stat":
        return f"{beat.get('value', beat.get('to', ''))}{beat.get('unit', beat.get('suffix', ''))}"
    if kind in ("quote", "chapter"):
        return str(beat.get("text") or "")[:20]
    if kind == "broll" and beat.get("path"):
        return Path(str(beat["path"])).name
    return str(beat.get("prompt") or beat.get("text") or beat.get("find") or "")
