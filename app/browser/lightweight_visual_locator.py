"""Lightweight CPU visual locator (開發指令: 低資源本機瀏覽器 §七).

The LAST local tier before a remote Vision API: when no accessibility backend and
no keyboard focus yields candidates, find the regions that LOOK like clickable
video cards using only CPU — NO GPU, NO heavy ML. It downsamples a screenshot to a
coarse brightness grid (via Pillow if present, else built-in Windows .NET
System.Drawing through PowerShell — both CPU, no pip install), finds high-detail
rectangular regions (thumbnails have high local contrast), clusters them into card
regions and returns their centre points as low-confidence candidates.

It does NOT try to understand the whole page — only "which regions look clickable,
which to try first, and (with frame diff) did the click change the screen". Honest
available=False when neither imaging path exists; it never fabricates a region.
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any, Optional

GRID_W = 32                      # columns sampled across the screenshot
_DETAIL_THRESHOLD = 18.0         # min local-contrast for a "detailed" cell
_MIN_REGION_CELLS = 3            # cells that must cluster to count as a card


def _pillow_available() -> bool:
    try:
        import PIL  # type: ignore  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def available() -> bool:
    return _pillow_available() or sys.platform == "win32"


def _grid_via_pillow(path: str):
    from PIL import Image  # type: ignore

    im = Image.open(path).convert("L")
    w, h = im.size
    cols = GRID_W
    rows = max(1, int(cols * h / w))
    small = im.resize((cols, rows))
    px = small.load()
    return [[float(px[x, y]) for x in range(cols)] for y in range(rows)], w, h


def _grid_via_systemdrawing(path: str):
    """Downsample via .NET System.Drawing (CPU, built into Windows)."""
    ps = (
        "$ErrorActionPreference='Stop';Add-Type -AssemblyName System.Drawing;"
        f"$b=New-Object System.Drawing.Bitmap('{path}');"
        f"$cols={GRID_W};$rows=[int]($cols*$b.Height/$b.Width);"
        "$o=New-Object System.Collections.ArrayList;"
        "for($r=0;$r -lt $rows;$r++){{$row=New-Object System.Collections.ArrayList;"
        "for($c=0;$c -lt $cols;$c++){{"
        "$x=[int](($c+0.5)*$b.Width/$cols);$y=[int](($r+0.5)*$b.Height/$rows);"
        "$p=$b.GetPixel([Math]::Min($x,$b.Width-1),[Math]::Min($y,$b.Height-1));"
        "[void]$row.Add([int](0.299*$p.R+0.587*$p.G+0.114*$p.B))}}"
        "[void]$o.Add($row)}}"
        "$res=@{{w=$b.Width;h=$b.Height;grid=$o}};$b.Dispose();"
        "$res|ConvertTo-Json -Depth 4 -Compress"
    )
    proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                          capture_output=True, timeout=30, text=True)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError("systemdrawing_failed")
    data = json.loads(proc.stdout)
    return data["grid"], int(data["w"]), int(data["h"])


def detail_map(grid: list[list[float]]) -> list[list[float]]:
    """Per-cell local contrast (max abs diff to 4-neighbours) — high == detailed."""
    rows, cols = len(grid), len(grid[0]) if grid else 0
    out = [[0.0] * cols for _ in range(rows)]
    for r in range(rows):
        for c in range(cols):
            v = grid[r][c]
            best = 0.0
            for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                rr, cc = r + dr, c + dc
                if 0 <= rr < rows and 0 <= cc < cols:
                    best = max(best, abs(v - grid[rr][cc]))
            out[r][c] = best
    return out


def cluster_regions(detail: list[list[float]], w: int, h: int) -> list[dict]:
    """Group adjacent high-detail cells into card-like regions; return screen-space
    bounds + centre + a coarse confidence. Pure (testable)."""
    rows, cols = len(detail), len(detail[0]) if detail else 0
    if not rows:
        return []
    hot = [[detail[r][c] >= _DETAIL_THRESHOLD for c in range(cols)] for r in range(rows)]
    seen = [[False] * cols for _ in range(rows)]
    cw, ch = w / cols, h / rows
    regions = []
    for r in range(rows):
        for c in range(cols):
            if not hot[r][c] or seen[r][c]:
                continue
            stack = [(r, c)]
            cells = []
            seen[r][c] = True
            while stack:
                cr, cc = stack.pop()
                cells.append((cr, cc))
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1)):
                    rr, ccx = cr + dr, cc + dc
                    if 0 <= rr < rows and 0 <= ccx < cols and hot[rr][ccx] and not seen[rr][ccx]:
                        seen[rr][ccx] = True
                        stack.append((rr, ccx))
            if len(cells) < _MIN_REGION_CELLS:
                continue
            rs = [x[0] for x in cells]
            cs = [x[1] for x in cells]
            x1, y1 = int(min(cs) * cw), int(min(rs) * ch)
            x2, y2 = int((max(cs) + 1) * cw), int((max(rs) + 1) * ch)
            regions.append({
                "bounds": [x1, y1, x2, y2],
                "clickable_point": [int((x1 + x2) / 2), int((y1 + y2) / 2)],
                "confidence": round(min(0.6, len(cells) / (rows * cols) * 6), 3),
                "cells": len(cells),
            })
    regions.sort(key=lambda r: r["cells"], reverse=True)
    return regions


def locate_clickable_regions(screenshot_path: Optional[str] = None) -> dict[str, Any]:
    """Find card-like clickable regions on the current screen. {available, source,
    regions:[{bounds,clickable_point,confidence}], reason}."""
    if not available():
        return {"available": False, "source": "visual", "regions": [],
                "reason": "no_cpu_imaging"}
    path = screenshot_path
    if not path:
        try:
            from app.desktop import service as desktop
            r = desktop.execute("screenshot")
            path = (r.get("data") or {}).get("artifact_path") or r.get("local_path") \
                or r.get("artifact_path")
        except Exception:  # noqa: BLE001
            path = None
    if not path:
        return {"available": False, "source": "visual", "regions": [], "reason": "no_screenshot"}
    try:
        grid, w, h = (_grid_via_pillow(path) if _pillow_available()
                      else _grid_via_systemdrawing(path))
    except Exception as e:  # noqa: BLE001
        return {"available": False, "source": "visual", "regions": [],
                "reason": f"imaging_error:{type(e).__name__}"}
    regions = cluster_regions(detail_map(grid), w, h)
    return {"available": bool(regions), "source": "visual", "regions": regions,
            "reason": "visual_regions" if regions else "no_regions"}
