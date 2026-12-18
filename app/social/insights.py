"""How the owner's posts did, read from their own pages and kept to compare with last
week. Numbers only - what anyone visiting the page sees - one line per reading in
DATA_ROOT/social/insights.jsonl."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


def _file() -> Path:
    from app import paths

    folder = paths.DATA_ROOT / "social"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "insights.jsonl"


def record(platform: str, who: str, stats: dict[str, Any]) -> dict[str, Any]:
    row = {"at": time.time(), "platform": platform, "who": who, **stats}
    with _file().open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def previous(platform: str, who: str, *, older_than_s: float = 5 * 86400) -> dict[str, Any] | None:
    """The latest reading at least `older_than_s` old (last week's), if any."""
    path = _file()
    if not path.exists():
        return None
    cutoff = time.time() - older_than_s
    best = None
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except Exception:  # noqa: BLE001 - one bad line does not lose the rest
            continue
        if row.get("platform") == platform and row.get("who") == who and float(row.get("at") or 0) <= cutoff:
            if best is None or row["at"] > best["at"]:
                best = row
    return best


_WORDS = {"likes": "讚", "comments": "留言", "shares": "分享", "views": "觀看", "followers": "粉絲"}


def compare(now: dict[str, Any], before: dict[str, Any] | None) -> str:
    totals = now.get("totals") or {}
    shown = [f"{_WORDS[k]} {v:,}" for k, v in totals.items() if v]
    line = "、".join(shown) if shown else "頁面上讀不到數字"
    if not before:
        return line + "（這是第一次記錄，下週就能比較）"
    diffs = []
    for k, v in totals.items():
        old = int((before.get("totals") or {}).get(k) or 0)
        if v or old:
            d = v - old
            diffs.append(f"{_WORDS[k]} {'+' if d >= 0 else ''}{d:,}")
    return line + ("；和上次比：" + "、".join(diffs) if diffs else "")
