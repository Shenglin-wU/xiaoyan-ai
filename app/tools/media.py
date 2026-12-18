"""影像工具 — 去背(能力③)。純 Pillow+numpy,不裝重量級 ML 依賴。

`remove_background`:把純色／近純色背景(常見的商品照、去背需求)變透明,輸出 PNG。
方法:從四角取樣背景色,對每個像素算色彩距離,夠接近就設透明。誠實限定:適合乾淨的
純色背景;複雜照片(髮絲、漸層背景)需要 AI 去背模型(較重、之後在使用者在場時再裝)。
影像檔的可讀邊界沿用 read_image 的 uploads/artifacts 界線。
"""
from __future__ import annotations

import time
from pathlib import Path

from app import paths
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    try:
        import numpy  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _out_dir() -> Path:
    d = paths.ARTIFACTS_PATH / "generated"
    d.mkdir(parents=True, exist_ok=True)
    return d


# The boundary of what may be read is read_image's own - the same function, not a copy.
from app.tools.image_read import _resolve_within_allowed  # noqa: E402


# A cut-out is plausible only if SOME of the picture became transparent and SOME
# stayed. 1% removed (a busy photo whose corners matched nothing) and 100% removed
# (an empty or single-colour image) were both reported as a verified cut-out.
MIN_REMOVED_RATIO = 0.03
MAX_REMOVED_RATIO = 0.95


def _open_upright(rp: Path):
    """The picture as it is meant to be seen: a phone photo stores its rotation in
    EXIF, and ignoring it turned a portrait shot into a landscape cut-out."""
    from PIL import Image, ImageOps

    img = Image.open(rp)
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:  # noqa: BLE001 - a broken EXIF block keeps the stored orientation
        pass
    return img.convert("RGBA")


def _removed_ratio(img) -> float:
    """Share of pixels that ended up transparent."""
    import numpy as np

    alpha = np.asarray(img.convert("RGBA"))[..., 3]
    return float((alpha < 128).mean()) if alpha.size else 0.0


def _plausible(ratio: float) -> bool:
    return MIN_REMOVED_RATIO <= ratio <= MAX_REMOVED_RATIO


def _not_separated(ratio: float, method: str) -> ToolResult:
    pct = round(ratio * 100)
    if ratio < MIN_REMOVED_RATIO:
        why = f"只分出約 {pct}% 的背景，幾乎沒有去掉東西"
    else:
        why = f"約 {pct}% 的畫面都被當成背景，主體也被去掉了"
    if method == "solid" and not _ai_available():
        tip = ("背景不是單一顏色，要用 AI 去背；這台電腦還沒裝 AI 去背引擎，"
               "可以用 cutout_engine_install 安裝（約 179 MB，裝一次就好）。")
    elif method == "solid":
        tip = "背景可能不是單一顏色，可以把容忍度調高，或改用 AI 去背。"
    else:
        tip = "這張圖的主體和背景可能太接近。"
    return results.fail("background_not_separated",
                        f"這張圖的背景沒辦法乾淨地分開（{why}），所以沒有產生去背檔。{tip}",
                        data={"removed_ratio": ratio, "method": method})


def _ai_available() -> bool:
    from app.media import ai_cutout

    if ai_cutout.available():
        return True
    try:
        import rembg  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _ai_remove(rp: Path) -> tuple:
    """AI 去背(rembg/U²-Net,onnxruntime):處理髮絲、漸層、複雜背景。
    回 (outpath, evidence) 或 (None, reason)。首次會下載模型(~170MB)。"""
    from app.media import ai_cutout

    try:
        import uuid

        if ai_cutout.available():
            remove, engine = ai_cutout.remove, "ai_isnet"
        else:
            from rembg import remove
            engine = "ai_rembg_u2net"
    except Exception as e:  # noqa: BLE001
        return None, f"ai_import_failed:{type(e).__name__}"
    try:
        src = _open_upright(rp)
        out_img = remove(src)                      # → RGBA,含 alpha 去背
        ratio = _removed_ratio(out_img)
        if not _plausible(ratio):
            return None, f"ai_result_implausible:{ratio:.2f}"
        outpath = _out_dir() / f"{rp.stem}_nobg_ai_{int(time.time())}_{uuid.uuid4().hex[:8]}.png"
        out_img.save(str(outpath))
    except Exception as e:  # noqa: BLE001
        return None, f"ai_run_failed:{type(e).__name__}"
    if not outpath.exists() or outpath.stat().st_size == 0:
        return None, "ai_write_failed"
    return outpath, f"{engine}:{outpath.stat().st_size}bytes;removed_ratio:{ratio:.2f}"


def _remove_background(payload: dict) -> ToolResult:
    try:
        import numpy as np
        from PIL import Image
    except Exception:  # noqa: BLE001
        return results.fail("dependency_missing", "缺少影像處理套件（Pillow/numpy）。")

    path = str(payload.get("path") or "").strip()
    if not path:
        return results.fail("missing_path", "沒有指定要去背的圖片。")
    rp = _resolve_within_allowed(Path(path))
    if rp is None:
        return results.fail("path_not_allowed", "這張圖片不在小言可讀取的資料夾（請先上傳）。")
    try:
        tol = float(payload.get("tolerance") or 40)
    except (TypeError, ValueError):
        tol = 40.0

    # mode: auto(預設)→有 AI 就用 AI、沒有退回純色法;ai→強制 AI;solid→強制純色法
    mode = str(payload.get("mode") or "auto").lower()
    if mode in ("auto", "ai") and _ai_available():
        outpath, ev = _ai_remove(rp)
        if outpath is not None:
            return results.ok(
                f"已用 AI 去背：{outpath.name}（可處理髮絲、漸層等複雜背景，輸出透明 PNG）。",
                {"local_path": str(outpath), "mime_type": "image/png",
                 "artifact_type": "image", "filename": outpath.name, "method": "ai"},
                executed=True, verified=True, verification_evidence=[ev])
        if mode == "ai":       # 強制 AI 卻失敗 → 誠實回報,不悄悄退回
            if ev.startswith("ai_result_implausible:"):
                return _not_separated(float(ev.split(":", 1)[1]), "ai")
            return results.fail("ai_remove_failed", f"AI 去背失敗（{ev}）。")
        # auto 模式 AI 失敗 → 退回純色法(下面)

    try:
        img = _open_upright(rp)
    except Exception:  # noqa: BLE001
        return results.fail("open_failed", "打不開這張圖片。")

    arr = np.array(img)
    h, w = arr.shape[:2]
    rgb = arr[..., :3].astype(np.int16)
    corners = np.stack([arr[0, 0, :3], arr[0, w - 1, :3],
                        arr[h - 1, 0, :3], arr[h - 1, w - 1, :3]]).astype(np.int16)
    bg = np.median(corners, axis=0)
    dist = np.sqrt(((rgb - bg) ** 2).sum(axis=2))
    mask = dist < tol                              # True = 背景 → 透明
    arr[..., 3] = np.where(mask, 0, 255).astype(np.uint8)
    total = h * w
    removed = int(mask.sum())
    ratio = (removed / total) if total else 0.0
    if not _plausible(ratio):
        return _not_separated(ratio, "solid")

    try:
        out = Image.fromarray(arr, "RGBA")
        import uuid
        outpath = _out_dir() / f"{rp.stem}_nobg_{int(time.time())}_{uuid.uuid4().hex[:8]}.png"
        out.save(str(outpath))
    except Exception as e:  # noqa: BLE001
        return results.fail("write_failed", f"存檔失敗：{type(e).__name__}")
    if not outpath.exists() or outpath.stat().st_size == 0:
        return results.fail("write_failed", "檔案未成功寫出。")

    pct = removed * 100 // total
    return results.ok(
        f"已去背：{outpath.name}（移除約 {pct}% 背景像素，輸出透明 PNG）。",
        {"local_path": str(outpath), "mime_type": "image/png", "artifact_type": "image",
         "filename": outpath.name, "removed_ratio": ratio},
        executed=True, verified=True,
        verification_evidence=[f"png_written:{outpath.stat().st_size}bytes",
                               f"removed_ratio:{ratio:.2f}"])


def _m_remove_bg(args: dict) -> dict:
    return {"path": args.get("path", ""), "tolerance": args.get("tolerance"),
            "mode": args.get("mode")}


_SPECS = [
    ToolSpec(
        name="remove_background",
        description=("把圖片背景去掉，輸出透明 PNG。預設用 AI 模型（可處理人像髮絲、漸層、"
                     "複雜背景）；AI 不可用時自動退回純色背景法。適合商品照、大頭貼、去背配圖。"
                     "需要先上傳圖片。"),
        parameters_schema={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "要去背的圖片路徑（使用者上傳的檔案）"},
            "mode": {"type": "string", "enum": ["auto", "ai", "solid"],
                     "description": "auto=有AI用AI否則純色(預設)；ai=強制AI模型；solid=純色背景法"},
            "tolerance": {"type": "number",
                          "description": "純色法的背景判定容忍度，預設 40；背景雜一點可調高"}}},
        handler=_remove_background, capability=_available, payload_mapper=_m_remove_bg,
        risk_level="low", state=STABLE, has_integration_test=True, domain="analysis",
    ),
]

for _spec in _SPECS:
    register(_spec)
