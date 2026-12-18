"""What the owner usually has 小言 open and play, counted as it is done.

小言 learned from corrections, from finished jobs and from what it was told, and
nothing from plain use: the folder it had been asked to open on ten different days
was a stranger on the eleventh, 「打開報價單」 walked the disk again and listed five
files, and 「放音樂」 picked at random for someone who asks for 工作音樂 every time
(told to the owner 2026-11-10: 「不會自己觀察你常用的程式、資料夾、時間」).

Only what 小言 itself was asked to do is counted - the program, file, folder or site
it opened, the kind of music it played - at the one place every tool call passes
(`registry.dispatch`). What the owner does by themselves is never watched. A name and
the days it was used are kept, in this computer's own data folder; never what a file
holds, never a page's address beyond its site, never a protected place.

Used for:
  * `prefer` / `opened_named` - a name that fits several files opens the one the
    owner keeps opening, and one opened before is found without walking the disk;
  * `usual_music` - 「放音樂」 with no kind named plays the kind usually asked for;
  * `loop_note` - 「我常用的那個資料夾」 means something to the model;
  * `listing` / `forget` - shown in 「你學到了什麼」 and taken back there.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.agent.usage_habits")

APP, OPENED, SITE, MUSIC = "app", "opened", "site", "music"
KINDS = (APP, OPENED, SITE, MUSIC)
KEEP_DAYS = 60                  # a day older than this no longer counts
MAX_PER_KIND = 150
USUAL_DAYS = 3                  # used on this many different days = usual
PREFER_DAYS = 2                 # opened on this many days, the others never = the one meant
_SHOWN = 5

_LOCK = threading.RLock()
_LOCAL_HOST_RE = re.compile(r"^(?:localhost|127\.|\[?::1\]?|0\.0\.0\.0|.*\.(?:test|localhost)$)")
_MUSIC_FILLER_RE = re.compile(r"適合|隨機|隨便|一首|一個|一些|一點|來點|來首|幫我|播放|播|的|\s+")
_ASKS_FOR_THE_USUAL_RE = re.compile(r"常用|常開|常去|常聽|平常|通常|慣用|老地方|老樣子|照舊")


def _path() -> Path:
    return paths.DATA_ROOT / "experience" / "usage.json"


def _load() -> dict[str, dict[str, dict]]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if k in KINDS and isinstance(v, dict)}


def _save(data: dict) -> None:
    from app.files import atomic

    atomic.write_text(_path(), json.dumps(data, ensure_ascii=False, indent=1))


def _recent(days: list, today: Optional[date] = None) -> list[str]:
    floor = ((today or date.today()) - timedelta(days=KEEP_DAYS)).isoformat()
    return sorted({str(d) for d in days or [] if str(d) >= floor})


def note(kind: str, key: str, *, label: str = "", path: str = "", is_dir: bool = False,
         today: Optional[date] = None) -> None:
    """One use, today. Never raises: a count must not cost the action it counts."""
    key = " ".join(str(key or "").split())
    if kind not in KINDS or not key:
        return
    try:
        with _LOCK:
            data = _load()
            bucket = data.setdefault(kind, {})
            entry = bucket.get(key) or {"label": label or key, "days": [], "count": 0}
            entry["label"] = label or entry.get("label") or key
            entry["days"] = _recent(list(entry.get("days") or []) + [(today or date.today()).isoformat()],
                                    today)
            entry["count"] = int(entry.get("count") or 0) + 1
            entry["last"] = time.time()
            if path:
                entry["path"], entry["is_dir"] = path, bool(is_dir)
            bucket[key] = entry
            if len(bucket) > MAX_PER_KIND:
                for old in sorted(bucket, key=lambda k: bucket[k].get("last") or 0)[:len(bucket) - MAX_PER_KIND]:
                    bucket.pop(old, None)
            # Nothing older than the keeping time stays in the file: only the entry being
            # counted used to be pruned, so a path opened once stayed for as long as the
            # kind had room (review, 2026-11-11).
            for each in data.values():
                for stale in [k for k, e in each.items() if not _recent(e.get("days") or [], today)]:
                    each.pop(stale, None)
            _save(data)
    except Exception as e:  # noqa: BLE001
        logger.debug("usage not counted: %s", e)


def _site_of(url: str) -> str:
    from urllib.parse import urlparse

    try:
        parsed = urlparse(str(url or "").strip())
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host or _LOCAL_HOST_RE.match(host):
        return ""
    return host[4:] if host.startswith("www.") else host


def _countable_path(raw: str) -> Optional[Path]:
    """A file or folder of the owner's that exists; never a protected place, never
    小言's own program or data folders."""
    from app.agent import safety

    try:
        target = Path(str(raw or "")).expanduser()
        if not str(raw or "").strip() or not target.is_absolute() or not target.exists():
            return None
        if safety.is_read_blocked(str(target)) or safety.is_forbidden_path(str(target)):
            return None
        where = safety.canonicalize(str(target))
        if where is None:
            return None
        # 小言's own program and data are not the owner's things - except what it made for
        # them (reports, pictures), which sits under the data folder on some installs.
        if (any(where == own or safety._inside(where, own) for own in safety._own_folders())
                and not safety.is_own_output(str(target))):
            return None
        return target
    except OSError:
        return None


def note_tool(name: str, arguments: Optional[dict], result: Any) -> None:
    """Called by the registry after every tool call that worked."""
    if name not in ("desktop_open_app", "desktop_open_path", "browser_navigate", "browser_open_new_tab"):
        return
    try:
        # What the OWNER asked to open: not what a booked routine opens by itself every
        # morning (that would make its site 「the usual」 by its own doing).
        from app.runtime import proactive

        if proactive.executing_routine():
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        args = arguments or {}
        if name == "desktop_open_app":
            app_name = " ".join(str(args.get("app_name") or "").split())
            if app_name and len(app_name) <= 40:
                note(APP, app_name.lower(), label=app_name)
        elif name == "desktop_open_path":
            target = _countable_path(args.get("path"))
            if target is not None:
                note(OPENED, os.path.normcase(str(target)), label=target.name or str(target),
                     path=str(target), is_dir=target.is_dir())
        else:
            # Where the browser really is. An open that was not verified (the new tab
            # landed elsewhere, or nothing could be read) counts nothing: the address
            # asked for is not a site that was visited.
            data = getattr(result, "data", None) or {}
            landed = next((str(data[k]) for k in ("actual_url", "landed", "current_url")
                           if isinstance(data, dict) and data.get(k)), "")
            if not landed and getattr(result, "verified", False):
                landed = str((data.get("url") if isinstance(data, dict) else "") or args.get("url") or "")
            site = _site_of(landed)
            if site:
                note(SITE, site, label=site)
    except Exception as e:  # noqa: BLE001
        logger.debug("usage not counted: %s", e)


def _entries(kind: str, today: Optional[date] = None) -> list[dict]:
    """This kind's entries with the days that still count, most-used first."""
    out = []
    for key, entry in (_load().get(kind) or {}).items():
        days = _recent(entry.get("days") or [], today)
        if days:
            out.append({**entry, "key": key, "days": days, "n_days": len(days)})
    return sorted(out, key=lambda e: (-e["n_days"], -(e.get("last") or 0)))


def usual(kind: str, *, min_days: int = USUAL_DAYS, today: Optional[date] = None) -> list[dict]:
    return [e for e in _entries(kind, today) if e["n_days"] >= min_days]


# ── files and folders opened by name ─────────────────────────────────────

def _days_opened(path: str, entries: dict[str, dict]) -> int:
    entry = entries.get(os.path.normcase(os.path.abspath(str(path or ""))))
    return entry["n_days"] if entry else 0


def prefer(candidates: list[dict]) -> tuple[list[dict], Optional[dict]]:
    """(the candidates with the ones opened before first, the one the owner means).

    The one meant: opened on PREFER_DAYS different days while none of the others was
    ever opened. Anything less certain stays a question."""
    entries = {e["key"]: e for e in _entries(OPENED)}
    if not entries or not candidates:
        return list(candidates or []), None
    scored = [(_days_opened(c.get("path"), entries), i, c) for i, c in enumerate(candidates)]
    ordered = [c for _d, _i, c in sorted(scored, key=lambda s: (-s[0], s[1]))]
    opened = [s for s in scored if s[0] > 0]
    meant = opened[0][2] if len(opened) == 1 and opened[0][0] >= PREFER_DAYS else None
    return ordered, meant


def opened_named(query: str) -> list[dict]:
    """Things opened before whose name holds `query` and that are still there, in the
    shape the disk search returns: {name, path, is_dir, root}."""
    q = str(query or "").strip().casefold()
    if not q:
        return []
    out = []
    for entry in _entries(OPENED):
        path = str(entry.get("path") or "")
        name = os.path.basename(path.rstrip("\\/")) or path
        if q in name.casefold() and _countable_path(path) is not None:
            out.append({"name": name, "path": path, "is_dir": os.path.isdir(path),
                        "root": os.path.dirname(path), "opened_before": entry["n_days"]})
    return out


# ── the kind of music usually asked for ──────────────────────────────────

_CLAUSE_END_RE = re.compile(r"[，,。；;！!？?]")


def _kind_said(query: str) -> str:
    """The kind itself: 「適合工作的音樂，小言要長」 names 「適合工作的音樂」."""
    return _CLAUSE_END_RE.split(" ".join(str(query or "").split()), 1)[0].strip()


def _music_key(query: str) -> str:
    """「流行音樂」 and 「流行的歌」 are one kind: 流行."""
    key = _MUSIC_FILLER_RE.sub("", _kind_said(query)).lower()
    bare = re.sub(r"(?:音樂|歌曲|歌)$", "", key)
    # 輕音樂 / 純音樂: what is left (輕) is no name for anything, the whole word is the kind.
    return bare if len(bare) >= 2 else key


# Not a kind anyone likes: something else than before, a surprise, or a song pointed at.
_NOT_A_KIND_RE = re.compile(r"隨機|隨便|隨意|別的|其他|其它|不一樣|不同|沒聽過|重新|換|上次|這|那"
                            # ...a wish or a refusal rather than a kind (「不要工作」「我喜歡」),
                            # and things watched rather than listened to (「讀書會影片」).
                            r"|不要|不想|不用|喜歡|我|你|妳|想聽|想看|影片|直播|新聞|教學|電影|節目|會議|podcast",
                            re.I)
_BARE_MUSIC = frozenset({"音樂", "歌", "歌曲", "bgm", "music", "首歌", "點歌"})


def note_music(query: str, *, today: Optional[date] = None) -> None:
    """A kind (or artist) the owner named and that was played."""
    said, key = _kind_said(query), _music_key(query)
    if 2 <= len(key) <= 12 and key not in _BARE_MUSIC and not _NOT_A_KIND_RE.search(said):
        note(MUSIC, key, label=said[:20], today=today)


def usual_music(today: Optional[date] = None) -> str:
    """What to play when 「放音樂」 names no kind: the kind named on USUAL_DAYS different
    days and on twice as many days as any other. "" when nothing stands out - a kind
    heard wrong once (「這寫的音樂」) or asked for one afternoon never gets there."""
    entries = _entries(MUSIC, today)
    if not entries or entries[0]["n_days"] < USUAL_DAYS:
        return ""
    if len(entries) > 1 and entries[0]["n_days"] < 2 * entries[1]["n_days"]:
        return ""
    return str(entries[0].get("label") or "")


# ── telling the model, showing the owner, taking it back ─────────────────

def _shown(kind: str, *, min_days: int = USUAL_DAYS) -> list[dict]:
    return usual(kind, min_days=min_days)[:_SHOWN]


def loop_note(text: str) -> str:
    """For a request that says 「常用的 / 平常那個 / 老地方」: what those have been."""
    if not asks_for_the_usual(text):
        return ""
    parts = []
    apps = [e["label"] for e in _shown(APP)]
    if apps:
        parts.append("程式：" + "、".join(apps))
    opened = _shown(OPENED)
    folders = [f"{e['label']}（{e.get('path')}）" for e in opened if e.get("is_dir")]
    files = [f"{e['label']}（{e.get('path')}）" for e in opened if not e.get("is_dir")]
    if folders:
        parts.append("資料夾：" + "、".join(folders))
    if files:
        parts.append("檔案：" + "、".join(files))
    sites = [e["label"] for e in _shown(SITE)]
    if sites:
        parts.append("網站：" + "、".join(sites))
    music = usual_music()
    if music:
        parts.append("音樂：" + music)
    if not parts:
        return ""
    return ("\n\n【主人平常叫你開的（依使用天數）】" + "；".join(parts)
            + "。他說「常用的／平常那個／老地方」多半是指這些；對不上就問，不要猜。")


def asks_for_the_usual(text: str) -> bool:
    """「我常用的那個資料夾」 names nothing on disk: it is answered from what is usual."""
    return bool(_ASKS_FOR_THE_USUAL_RE.search(str(text or "")))


def listing() -> list[dict]:
    """What counts as usual, most-used first within each kind: [{kind, label, days, is_dir}]."""
    return [{"kind": kind, "label": str(e.get("label") or e["key"]), "days": e["n_days"],
             "is_dir": bool(e.get("is_dir"))}
            for kind in KINDS for e in usual(kind)]


def forget(match: str = "") -> int:
    """Forget the entries whose name holds `match`; all of them when it is empty."""
    words = str(match or "").strip().casefold()
    removed = 0
    with _LOCK:
        data = _load()
        for kind in list(data):
            for key in list(data[kind]):
                entry = data[kind][key]
                kind_key = _music_key(words) if kind == MUSIC and words else ""
                if (not words or words in key.casefold()
                        or words in str(entry.get("label") or "").casefold()
                        # 「工作音樂」 is the kind kept as 「適合工作的音樂」.
                        or (len(kind_key) >= 2 and kind_key in key.casefold())):
                    data[kind].pop(key)
                    removed += 1
        if removed:
            _save(data)
    return removed
