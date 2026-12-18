"""Vision observability — record what 小言's "eyes" actually saw and judged.

At every vision decision point we save the INPUT screenshot, the RAW judgment
(page_type, targets + confidence, per-post text / authored_by_user / truncated /
expand point), and the DECISION taken (clicked here / skipped / judged off-profile /
refused). A human can then replay the screenshot → judgment → decision sequence and
see exactly WHERE vision misread (e.g. someone else's page judged as own, a "see
more" missed) instead of guessing and re-editing code while unit tests stay green.

Generic (every vision op, not FB-specific), purely ADDITIVE (records, never changes
operation logic), and OFF by default (XIAOYAN_VISION_TRACE=1, or the `vision_trace`
DB setting) so normal use costs nothing and doesn't fill the disk.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Optional

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.browser.vision_trace")

_SEQ = {"n": 0}


def enabled() -> bool:
    """On only when explicitly enabled (env wins; else the DB setting; default off)."""
    import os

    v = os.environ.get("XIAOYAN_VISION_TRACE", "").strip().lower()
    if v in ("1", "true", "on", "yes"):
        return True
    if v in ("0", "false", "off", "no"):
        return False
    try:
        from app.db import database

        return bool(database.get_setting("vision_trace", False))
    except Exception:  # noqa: BLE001
        return False


def trace_dir() -> Path:
    d = paths.DATA_ROOT / "vision_trace"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _index_path() -> Path:
    return trace_dir() / "index.jsonl"


def record(stage: str, *, screenshot: Optional[str] = None, result: Any = None,
           decision: Any = None, meta: Any = None) -> Optional[str]:
    """Append one trace entry: a copy of the input screenshot + the raw judgment +
    the decision. No-op (and zero cost) when disabled. Never raises — observability
    must not break the operation it observes."""
    if not enabled():
        return None
    try:
        import datetime

        d = trace_dir()
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        _SEQ["n"] += 1
        eid = f"{ts}_{_SEQ['n']:04d}_{stage}"
        shot_rel = ""
        if screenshot:
            src = Path(screenshot)
            if src.exists():
                dst = d / f"{eid}.png"
                try:
                    shutil.copyfile(src, dst)
                    shot_rel = dst.name
                except Exception:  # noqa: BLE001
                    shot_rel = str(screenshot)
            else:
                shot_rel = str(screenshot)  # reference only (file already gone)
        entry = {"id": eid, "ts": ts, "stage": stage, "screenshot": shot_rel,
                 "result": result if result is not None else {},
                 "decision": decision, "meta": meta if meta is not None else {}}
        with open(_index_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return eid
    except Exception as e:  # noqa: BLE001
        logger.warning("vision_trace record failed: %s", e)
        return None


def timeline(limit: int = 0) -> list[dict]:
    """All trace entries in time order (oldest first). Optionally only the last N."""
    idx = _index_path()
    if not idx.exists():
        return []
    out: list[dict] = []
    try:
        with open(idx, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except Exception:  # noqa: BLE001
                        pass
    except Exception:  # noqa: BLE001
        return []
    out.sort(key=lambda e: e.get("ts", ""))
    return out[-limit:] if limit else out


def clear() -> int:
    """Remove all trace files. Returns how many entries were dropped."""
    d = trace_dir()
    n = len(timeline())
    for p in d.glob("*.png"):
        try:
            p.unlink()
        except Exception:  # noqa: BLE001
            pass
    try:
        _index_path().unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return n
