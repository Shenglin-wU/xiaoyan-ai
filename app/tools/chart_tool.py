"""make_chart - a bar, line or pie chart drawn on this computer from numbers the owner gave.

「120、350、80 這三個數字幫我做成長條圖」 (2026-10-25) came back as a PowerPoint deck:
the only chart there was lived inside spreadsheet_analyze, which needs a file. This draws
the picture (app.media.chart_image, Chinese labels in a Windows typeface), saves it where
pictures go and opens it again to prove it is a real image of the asked size.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_KINDS = {"bar": "bar", "長條": "bar", "柱狀": "bar", "line": "line", "折線": "line",
          "pie": "pie", "圓餅": "pie", "圓形": "pie"}


def _available() -> bool:
    try:
        from PIL import Image  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _number(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    text = re.sub(r"[,，\s元%]", "", str(value or ""))
    try:
        return float(text)
    except ValueError:
        return None


def _make(payload: dict) -> ToolResult:
    from app.files import protected_folders, workspace_policy
    from app.files.service import _versioned
    from app.media import chart_image, picture_home

    kind = _KINDS.get(str(payload.get("kind") or "bar").strip().lower(), "bar")
    raw = payload.get("series") or []
    if not raw and payload.get("values") is not None:
        raw = [{"name": str(payload.get("unit") or "數值"), "values": payload.get("values")}]
    series = []
    for item in raw[:6]:
        values = [_number(v) for v in (item.get("values") or [])]
        if not values or any(v is None for v in values):
            return results.fail("bad_numbers", "有數字讀不出來，給我純數字就好（例如 120、350、80）。")
        series.append((str(item.get("name") or "數值"), values))
    if not series:
        return results.fail("no_numbers", "沒有要畫的數字。")
    count = len(series[0][1])
    if any(len(vs) != count for _n, vs in series):
        return results.fail("uneven_series", "每一組數字的個數要一樣，才能畫在同一張圖上。")
    if kind == "pie" and (len(series) > 1 or any(v < 0 for v in series[0][1])):
        return results.fail("pie_needs_one_positive_series", "圓餅圖只能畫一組、而且不能有負數。")
    labels = [str(x) for x in (payload.get("labels") or [])][:count]
    labels += [f"第{i + 1}項" for i in range(len(labels), count)]
    title = str(payload.get("title") or "圖表").strip()[:40] or "圖表"
    name = re.sub(r"[\\/:*?\"<>|]+", "", title) or "圖表"
    wanted = str(payload.get("path") or "").strip()
    if wanted:
        target = Path(wanted)
        if target.is_dir() or not target.suffix:
            target = target / f"{name}.png"
        if not target.is_absolute() or not workspace_policy.can_create_new(str(target)):
            return results.fail("target_not_allowed", f"「{wanted}」不是小言可以存檔的位置。")
        target = target.with_suffix(".png")
    else:
        target = picture_home() / f"{name}.png"
    target = protected_folders.place(_versioned(target) if target.parent.is_dir() else target)
    chart_image.render(kind, labels, series, title, target)
    try:
        from PIL import Image

        with Image.open(target) as img:
            size = img.size
    except Exception as exc:  # noqa: BLE001 - a file that is not a picture is not a chart
        return results.fail("verification_failed", f"圖存了但打不開（{type(exc).__name__}）。")
    word = {"bar": "長條圖", "line": "折線圖", "pie": "圓餅圖"}[kind]
    where = f"{target.parent.name}\\{target.name}"
    return results.ok(
        f"{word}畫好了：{where}（{size[0]}x{size[1]}，{count} 項）。",
        {"local_path": str(target), "mime_type": "image/png", "artifact_type": "image",
         "kind": kind, "labels": labels, "series": [{"name": n, "values": v} for n, v in series]},
        executed=True, verified=True, verification_evidence=["image_read_back", f"size:{size[0]}x{size[1]}"])


def _map(args: dict) -> dict:
    out = {k: args.get(k) for k in ("kind", "labels", "values", "series", "title", "unit", "path")}
    for key in ("labels", "values"):
        if isinstance(out.get(key), str):
            out[key] = [x for x in re.split(r"[、,，\s]+", out[key]) if x]
    return out


register(ToolSpec(
    name="make_chart",
    description=("把使用者給的數字畫成圖表圖片（PNG）：kind 用 bar 長條圖（預設）、line 折線圖、pie 圓餅圖；"
                 "labels 是每一項的名稱，values 是數字（一組），多組就用 series=[{name, values}]。"
                 "使用者說「做成圖表／長條圖／折線圖／圓餅圖」就用這個，不要做成簡報或試算表。"
                 "數字在 Excel／CSV 檔裡就改用 spreadsheet_analyze。"),
    parameters_schema={"type": "object", "properties": {
        "kind": {"type": "string", "description": "bar / line / pie"},
        "labels": {"type": "array", "items": {"type": "string"}},
        "values": {"type": "array", "items": {"type": "number"}},
        "series": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "values": {"type": "array", "items": {"type": "number"}}}}},
        "title": {"type": "string"},
        "unit": {"type": "string", "description": "數字的單位，例如 元、人"},
        "path": {"type": "string", "description": "要存的資料夾或檔名（選填）"}}},
    handler=_make, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="documents",
    capability_category="create",
))
