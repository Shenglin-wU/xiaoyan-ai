"""Picture tools for print: make clear, enlarge to 300 DPI, clean illustrations,
trace to vector, check a print size, and the optional AI engine (faces, enlarging).

Integrated from the owner's photo tools (see app/media/image_enhance.py). Two rules
from there are kept as rules here:

- A picture with words in it never goes through generative AI: the AI tools read
  the picture with Windows OCR first and refuse if there is text, pointing to the
  poster mode, which only steepens edges.
- After a poster is made clearer, the words are read again and compared, so the
  reply can say the wording is unchanged - or which lines read differently.

The original is never changed. Results go into a 「清晰化後」 folder next to the
original when 小言 may create files there, else Pictures\\小言作品, or the path asked for.
"""

from __future__ import annotations

import time
from pathlib import Path

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_KIND_WORDS = {"poster": "海報／文字圖模式（只把邊緣變清楚，不用 AI 生成，字不會被改）",
               "photo": "照片模式（分段放大加銳化）",
               "illustration": "插畫模式（抹平色塊雜訊，不改顏色和造型）"}
_PAPER_CM = {"A5": (14.8, 21.0), "A4": (21.0, 29.7), "A3": (29.7, 42.0), "A2": (42.0, 59.4),
             "A1": (59.4, 84.1), "A0": (84.1, 118.9), "B5": (17.6, 25.0), "B4": (25.0, 35.3)}
_MAX_BATCH = 100


def _available() -> bool:
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _vector_available() -> bool:
    try:
        import vtracer  # noqa: F401
        return _available()
    except Exception:  # noqa: BLE001
        return False


def _number(value, default=None):
    if value in (None, ""):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _images(payload: dict) -> tuple[list[Path], list[str]]:
    """The pictures asked about: files, or every picture in a folder named."""
    from app.media import image_enhance as ie
    from app.media.video_finder import readable

    raw = payload.get("images") or []
    if isinstance(raw, str):
        raw = [raw]
    found, missing = [], []
    for item in raw:
        text = str(item or "").strip().strip('"')
        p = Path(text)
        if not text or not p.is_absolute() or not p.exists() or not readable(p):
            missing.append(text or "（空白）")
            continue
        if p.is_dir():
            found += sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in ie.IMAGE_SUFFIXES
                            and readable(f))
        elif p.suffix.lower() in ie.IMAGE_SUFFIXES:
            found.append(p.resolve())
        else:
            missing.append(f"{p.name}（不是圖片）")
    seen, unique = set(), []
    for p in found:
        if str(p).lower() not in seen:
            seen.add(str(p).lower())
            unique.append(p)
    return unique[:_MAX_BATCH], missing


def _out_path(src: Path, payload: dict, name: str, many: bool) -> Path | None:
    """Where one result goes; None if the place asked for is not allowed."""
    from app.files import workspace_policy
    from app.files.service import _versioned
    from app.agent import safety
    from app.files import protected_folders
    from app.media import picture_home

    wanted = str(payload.get("path") or "").strip()
    if wanted:
        target = Path(wanted)
        if many or target.is_dir() or not target.suffix or wanted.endswith(("\\", "/")):
            target = target / name
        if not target.is_absolute() or not workspace_policy.can_create_new(str(target)):
            return None
        return protected_folders.place(_versioned(target) if target.parent.is_dir() else target)
    beside = src.parent / "清晰化後"
    # A picture sent to 小言 sits in its data folder under AppData, where nobody looks:
    # its result goes to Pictures\小言作品 instead. Windows' ransomware protection may
    # refuse either; protected_folders then uses Downloads\小言作品 and says why.
    if not safety.is_own_output(str(src)) and workspace_policy.can_create_new(str(beside / name)):
        return protected_folders.place(_versioned(beside / name) if beside.is_dir() else beside / name)
    home = picture_home() / name
    return protected_folders.place(_versioned(home) if home.parent.is_dir() else home)


def _moved_note(rows: list, key: str = "redirect") -> str:
    notes = [r[key] for r in rows if r.get(key)]
    return ("\n" + notes[0]) if notes else ""


def _text_check(before, saved: Path) -> str:
    from app.media import ocr

    if before is None:
        return "（這台電腦讀不了圖中文字，沒做文字比對）"
    if not ocr.has_text(before):
        return ""
    after = ocr.read_lines(saved)
    if after is None:
        return "（成品太大，沒做文字比對）"
    cmp = ocr.compare(before, after)
    if cmp["similarity"] >= 0.98:
        return "文字檢查：處理前後讀到的字一樣。"
    if cmp["chars_after"] > cmp["chars_before"] * 1.05 and not cmp["lines_changed"]:
        return "文字檢查：處理後讀得出更多字（原圖太糊，有些字原本讀不出來）。"
    pairs = "；".join(f"原圖讀成「{a}」、成品讀成「{b}」" for a, b in cmp["pairs"][:3] if b)
    pairs = pairs or "；".join(cmp["lines_changed"][:3] or cmp["lines_new"][:3])
    return (f"文字檢查：前後讀到的字不完全一樣（{pairs}）。這個處理只讓邊緣變陡、不會重畫筆畫，"
            "差異多半是原圖太糊時辨識讀錯；請看一下成品確認。")


# ── make clear / enlarge ────────────────────────────────────────────────────

def _image_enhance(payload: dict) -> ToolResult:
    from app.files import protected_folders
    from app.media import image_enhance as ie
    from app.media import ocr

    images, missing = _images(payload)
    if not images:
        return results.fail("no_readable_image", "這些圖我讀不到（不存在、不是圖片，或在系統保護的位置）："
                            + "、".join(missing or ["沒有給圖片"]))
    kind = str(payload.get("kind") or "auto")
    strength = _number(payload.get("strength"), 0.6)
    dpi = int(_number(payload.get("dpi"), ie.DPI) or ie.DPI)
    rows, failed = [], []
    started = time.time()
    for src in images:
        try:
            img, _alpha = ie.load(src)
            lines_before = None
            k = kind
            if kind in ("auto", "poster"):
                lines_before = ocr.read_lines(src)
                if kind == "auto":
                    k = "poster" if ocr.has_text(lines_before) else "photo"
            scale = ie.target_scale(img.size, scale=_number(payload.get("scale")),
                                    long_edge=_number(payload.get("long_edge")),
                                    print_cm=_number(payload.get("print_cm")), dpi=dpi)
            res, info = ie.enhance(src, kind=k, scale=scale, strength=strength,
                                   denoise=int(_number(payload.get("denoise"), 3) or 3))
            tag = {"poster": "清晰", "photo": "清晰", "illustration": "整理"}[k]
            name = f"{src.stem}_{tag}_{res.width}x{res.height}{ie.suffix_for(res, k)}"
            target = _out_path(src, payload, name, len(images) > 1)
            if target is None:
                return results.fail("target_not_allowed",
                                    f"「{payload.get('path')}」不是小言可以存檔的位置，請換一個資料夾。")
            saved = ie.save(res, target, kind=k, dpi=dpi)
            check = _text_check(lines_before, saved) if k == "poster" else ""
            cm = ie.printable_cm(res.size, dpi)
            rows.append({**info, "source": src.name, "path": str(saved), "name": saved.name,
                         "folder": str(saved.parent), "print_cm": cm, "text_check": check,
                         "redirect": protected_folders.note_for(target)})
        except ie.EnhanceError as exc:
            failed.append(f"{src.name}：{exc}")
        except Exception as exc:  # noqa: BLE001 - one bad picture never sinks the batch
            failed.append(f"{src.name}：處理失敗（{type(exc).__name__}）")
    if not rows:
        return results.fail("enhance_failed", "沒有處理成功：" + "；".join(failed))
    lines = []
    for r in rows:
        size = (f"{r['width']}x{r['height']} → {r['new_width']}x{r['new_height']}"
                if r["scale"] != 1 else f"{r['width']}x{r['height']}（尺寸不變）")
        extra = ""
        if r["kind"] == "illustration":
            extra = f"，顏色只變了 {r['colour_change_pct']}%、線條相似度 {r['edge_correlation']}"
        elif r.get("sharpness_before") is not None:
            extra = f"，清晰度 {r['sharpness_before']} → {r['sharpness_after']}"
        if r.get("edge_cleaned"):
            extra += "，去背邊緣的彩色雜訊已清掉"
        lines.append(f"{r['source']}：{size}，{_KIND_WORDS[r['kind']]}{extra}；"
                     f"{dpi} DPI 可印約 {r['print_cm'][0]}x{r['print_cm'][1]} 公分。"
                     f"{r['text_check']}存成 {r['name']}")
    summary = (f"處理好 {len(rows)} 張，存在 {rows[0]['folder']}（原圖沒動）：\n" + "\n".join(lines)
               + _moved_note(rows))
    if failed:
        summary += "\n沒處理成功：" + "；".join(failed)
    if missing:
        summary += "\n讀不到：" + "、".join(missing)
    first = Path(rows[0]["path"])
    mime = "image/jpeg" if first.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    return results.ok(summary, {"results": rows, "failed": failed, "local_path": str(first),
                                "mime_type": mime, "artifact_type": "image", "filename": first.name,
                                "seconds": round(time.time() - started, 1)},
                      executed=True, verified=all(Path(r["path"]).exists() for r in rows),
                      verification_evidence=[f"saved={len(rows)}", "reopened_sizes"])


# ── vector ──────────────────────────────────────────────────────────────────

def _image_vectorize(payload: dict) -> ToolResult:
    import tempfile

    from app.media import image_enhance as ie

    images, missing = _images(payload)
    if not images:
        return results.fail("no_readable_image", "這張圖我讀不到：" + "、".join(missing or ["沒有給圖片"]))
    src = images[0]
    trial = bool(payload.get("trial"))
    try:
        with tempfile.TemporaryDirectory(prefix="xiaoyan_vec_") as tmp:
            source = src
            if trial:
                img, _a = ie.load(src)
                w, h = img.size
                cw, ch = min(600, w), min(600, h)
                source = Path(tmp) / "trial.png"
                img.crop(((w - cw) // 2, (h - ch) // 2, (w - cw) // 2 + cw, (h - ch) // 2 + ch)).save(source)
            name = f"{src.stem}{'_試跑' if trial else ''}_向量.svg"
            target = _out_path(src, payload, name, False)
            if target is None:
                return results.fail("target_not_allowed",
                                    f"「{payload.get('path')}」不是小言可以存檔的位置，請換一個資料夾。")
            made = ie.vectorize(source, target,
                                colors=int(_number(payload.get("colors"), 8) or 8),
                                speckle=int(_number(payload.get("speckle"), 4) or 4),
                                corner=int(_number(payload.get("corner"), 90) or 90),
                                segment=_number(payload.get("segment"), 6.0) or 6.0)
    except ie.EnhanceError as exc:
        return results.fail("vectorize_refused", str(exc))
    except Exception as exc:  # noqa: BLE001
        return results.fail("vectorize_failed", f"轉向量沒有完成（{type(exc).__name__}）。")
    from app.files import protected_folders

    out = Path(made["path"])
    mb = made["bytes"] / 1e6
    summary = (f"轉好了：{out.name}（存在 {out.parent}），{made['paths']} 條路徑，{mb:.1f} MB，"
               "可以放大到任何尺寸都銳利（已補上 viewBox，Illustrator、Canva 都能自由縮放）。")
    if trial:
        summary += "這是只轉中間 600x600 的試跑，看效果滿意再轉整張。"
    if made["photo_like"]:
        summary += ("注意：這張看起來像照片或有很多漸層，轉成向量會變成一圈圈色塊（斷層），"
                    "照片比較適合用 image_enhance 放大。")
    if mb > 40:
        summary += "檔案很大，可以把 colors 調小或 speckle 調大再轉一次。"
    summary += _moved_note([{"redirect": protected_folders.note_for(out)}])
    if not trial and made["width"] * made["height"] < 1_000_000:
        summary += ("原圖像素不多，描出來的線可能有階梯感；先用 image_enhance 插畫模式放大，"
                    "再轉向量會比較圓滑。")
    return results.ok(summary, {**made, "local_path": str(out), "mime_type": "image/svg+xml",
                                "artifact_type": "image", "filename": out.name},
                      executed=True, verified=out.exists() and made["paths"] > 0,
                      verification_evidence=[f"svg_paths={made['paths']}", "viewbox_added"])


# ── print size ──────────────────────────────────────────────────────────────

def _print_size_check(payload: dict) -> ToolResult:
    from app.media import image_enhance as ie

    images, missing = _images(payload)
    if not images:
        return results.fail("no_readable_image", "這些圖我讀不到：" + "、".join(missing or ["沒有給圖片"]))
    paper = str(payload.get("paper") or "").upper().strip()
    width_cm, height_cm = _number(payload.get("width_cm")), _number(payload.get("height_cm"))
    if paper in _PAPER_CM:
        width_cm, height_cm = _PAPER_CM[paper]
    if not width_cm:
        return results.fail("no_print_size", "要印多大？請給寬度（公分）或紙張大小（例如 A3）。")
    rows = []
    for src in images:
        img, _a = ie.load(src)
        w_cm, h_cm = width_cm, height_cm
        # A paper size fits the picture's own orientation.
        if paper in _PAPER_CM and (img.width > img.height) != (w_cm > h_cm):
            w_cm, h_cm = h_cm, w_cm
        check = ie.print_check(img.size, w_cm, h_cm, _number(payload.get("distance_m")))
        rows.append({"name": src.name, "width": img.width, "height": img.height, **check})
    lines = []
    for r in rows:
        verdict = ("夠用" if r["enough"] else
                   f"不夠，要放大約 {r['scale_needed']} 倍（需要 {r['pixels_needed'][0]}x{r['pixels_needed'][1]} 像素）")
        lines.append(f"{r['name']}（{r['width']}x{r['height']}）印 {r['width_cm']}x{r['height_cm']} 公分："
                     f"實際約 {r['actual_dpi']} DPI，這個大小在 {r['distance_m']} 公尺外看需要 "
                     f"{r['needed_dpi']} DPI，{verdict}。")
    summary = "\n".join(lines) + "\n送印前最好先問印刷廠要多少像素或幾比幾的縮小稿。"
    return results.ok(summary, {"checks": rows}, executed=True, verified=True,
                      verification_evidence=["measured_pixels"])


# ── AI (optional engine) ────────────────────────────────────────────────────

_AI_TAG = {"face": "AI修復", "upscale": "AI放大", "rebuild": "AI重建"}


def _engine_missing_text() -> str:
    from app.media import image_ai

    st = image_ai.install_status()
    if st["state"] == "running":
        return (f"圖片 AI 引擎正在安裝（目前：{st.get('step') or '準備中'}），裝好之前還不能用 AI 修復；"
                "不用 AI 的清晰化（image_enhance）現在就能用。")
    failed = f"上次安裝沒成功（{str(st.get('error') or '')[:80]}）。" if st["state"] == "failed" else ""
    return (failed + "圖片 AI 引擎（人臉修復、AI 放大）還沒安裝。它要另外下載約 1 GB、佔約 2 GB 硬碟，"
            "安裝約 5 到 15 分鐘，只在這台電腦上跑、不上傳照片。使用者同意後用 image_ai_engine_install 安裝；"
            "在那之前可以先用 image_enhance（不用 AI）。")


def _image_ai_enhance(payload: dict) -> ToolResult:
    from app.media import image_ai
    from app.media import image_enhance as ie
    from app.media import ocr

    mode = str(payload.get("mode") or "face")
    if mode not in _AI_TAG:
        return results.fail("bad_mode", "mode 只能是 face（人臉修復）、upscale（AI 放大）或 rebuild（插畫重建）。")
    images, missing = _images(payload)
    if not images:
        return results.fail("no_readable_image", "這些圖我讀不到：" + "、".join(missing or ["沒有給圖片"]))
    if not image_ai.available():
        return results.fail("image_ai_engine_not_installed", _engine_missing_text(),
                            data={"engine": image_ai.install_status()})
    # Generative AI redraws strokes: measured, 「全台」 became 「金台」. Only the fast
    # face mode leaves everything but the faces to conventional enlarging.
    redraws_all = mode in ("upscale", "rebuild") or bool(payload.get("full"))
    rows, failed = [], []
    for src in images:
        if redraws_all:
            lines = ocr.read_lines(src)
            if ocr.has_text(lines):
                failed.append(f"{src.name}：圖裡有文字（讀到「{''.join(lines)[:20]}」），AI 會把字改成錯字，"
                              "所以不用 AI；請改用 image_enhance 海報模式")
                continue
        opts = {"scale": _number(payload.get("scale"), 2 if mode == "face" else 4),
                "fidelity": _number(payload.get("fidelity"), 0.4),
                "full": bool(payload.get("full")), "anime": bool(payload.get("anime")),
                "dpi": ie.DPI}
        img, has_a = ie.load(src)
        suffix = ".png" if has_a or mode != "face" else ".jpg"
        name = f"{src.stem}_{_AI_TAG[mode]}{suffix}"
        target = _out_path(src, payload, name, len(images) > 1)
        if target is None:
            return results.fail("target_not_allowed",
                                f"「{payload.get('path')}」不是小言可以存檔的位置，請換一個資料夾。")
        got = image_ai.run(mode, src, target, opts)
        if not got.get("ok"):
            failed.append(f"{src.name}：AI 處理失敗（{str(got.get('error'))[:120]}）")
            continue
        out = Path(got["path"])
        if not out.exists():
            failed.append(f"{src.name}：AI 說做好了但檔案不在")
            continue
        from app.files import protected_folders

        rows.append({**got, "source": src.name, "name": out.name, "folder": str(out.parent),
                     "redirect": protected_folders.note_for(target)})
    if not rows:
        return results.fail("ai_enhance_failed", "沒有處理成功：" + "；".join(failed))
    lines = []
    for r in rows:
        line = (f"{r['source']}：{r['input_width']}x{r['input_height']} → {r['width']}x{r['height']}，"
                f"花了 {r['seconds']} 秒，縮回原尺寸比對：顏色差 {r['colour_change_pct']}%、"
                f"線條相似度 {r['edge_correlation']}。")
        if mode == "face":
            line += (f"偵測到 {r.get('faces', 0)} 張臉，保真度 {r.get('fidelity')}。" if r.get("faces")
                     else "沒偵測到人臉，這張只有放大、沒有臉部修復。")
        if mode == "rebuild" and (r.get("true_ratio") or 1) < 1:
            line += f"先縮到原本的 {r.get('true_ratio')} 倍（多出來的是內插像素）再重畫。"
        lines.append(line + f"存成 {r['name']}")
    summary = (f"AI 處理好 {len(rows)} 張，存在 {rows[0]['folder']}（原圖沒動）：\n" + "\n".join(lines)
               + _moved_note(rows))
    if mode == "face":
        summary += "\nAI 是重新畫出臉部細節，不是找回原本的細節；可能跟本人有細微差異，正式使用前請本人看過。"
    else:
        summary += "\nAI 會重畫線條，造型可能有細微改變。"
    if failed:
        summary += "\n沒處理：" + "；".join(failed)
    first = Path(rows[0]["path"])
    mime = "image/jpeg" if first.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    return results.ok(summary, {"results": rows, "failed": failed, "local_path": str(first),
                                "mime_type": mime, "artifact_type": "image", "filename": first.name},
                      executed=True, verified=True,
                      verification_evidence=[f"saved={len(rows)}", "measured_against_input"])


def _image_ai_engine_status(_payload: dict) -> ToolResult:
    from app.media import image_ai

    st = image_ai.install_status()
    text = {"ready": "圖片 AI 引擎已經裝好，可以用人臉修復和 AI 放大。",
            "running": f"圖片 AI 引擎安裝中（{st.get('step') or '準備中'}）。"}.get(st["state"])
    return results.ok(text or _engine_missing_text(), {"engine": st}, executed=True, verified=True,
                      verification_evidence=["status_file"])


def _image_ai_engine_install(_payload: dict) -> ToolResult:
    from app.media import image_ai

    before = image_ai.install_status()
    if before["state"] == "ready":
        return results.ok("圖片 AI 引擎已經裝好了，不用再裝。", {"engine": before}, executed=False, verified=True)
    if before["state"] == "running":
        return results.ok(f"已經在安裝了（目前：{before.get('step') or '準備中'}）。", {"engine": before},
                          executed=False, verified=True)
    st = image_ai.start_install()
    return results.ok("開始在背景安裝圖片 AI 引擎（下載約 1 GB，約 5 到 15 分鐘）。裝好之前不用 AI 的"
                      "清晰化照常能用；之後問我「圖片 AI 裝好了嗎」就能確認。",
                      {"engine": st}, executed=True, verified=st["state"] in ("running", "ready"),
                      verification_evidence=[f"state={st['state']}"])


# ── mappers / specs ─────────────────────────────────────────────────────────

def _images_arg(args: dict):
    v = args.get("images") or args.get("paths") or args.get("image") or []
    return [v] if isinstance(v, str) else list(v)


def _map(keys):
    def mapper(args: dict) -> dict:
        return {"images": _images_arg(args), **{k: args.get(k) for k in keys}}
    return mapper


_IMAGES = {"type": "array", "items": {"type": "string"},
           "description": "圖片的完整路徑（可以多張，或給一個資料夾處理裡面全部的圖）"}
_SAVE = {"type": "string", "description": "要存的資料夾或檔案完整路徑；不給就存在原圖旁的「清晰化後」資料夾"}

_SPECS = [
    ToolSpec(
        name="image_enhance",
        description=("把糊掉的海報、DM、傳單、照片、插畫變清楚，或放大到可以印刷（實際加像素、標記 300 DPI），"
                     "原圖不動。kind：poster 有文字的圖（只把邊緣變陡，不用 AI 生成，字絕對不會變錯字，"
                     "做完會用文字辨識比對前後）、photo 一般照片／人物（分段放大加銳化，去背 PNG 保留透明背景並"
                     "清掉邊緣彩色雜訊）、illustration 卡通插畫／AI 生圖（抹平色塊斑駁雜訊，不改顏色和造型）、"
                     "auto 自動判斷（讀得到字就當海報）。大小：scale 倍率、long_edge 長邊像素、print_cm 要印的長邊"
                     "公分數（例如印 A3 長邊 42）。strength 清晰度預設 0.6（實測最佳，超過 0.8 文字周圍會出白邊）。"
                     "使用者說「這張好糊」「變清楚」「放大到可以印」「改成 300 DPI」時用這個。"
                     "如果找得到原始設計檔（Canva、Illustrator、PPT），從那裡匯出高解析度永遠比較好，可以提醒使用者。"),
        parameters_schema={"type": "object", "required": ["images"], "properties": {
            "images": _IMAGES,
            "kind": {"type": "string", "enum": ["auto", "poster", "photo", "illustration"]},
            "scale": {"type": "number", "description": "放大倍率 1–12（1 = 尺寸不變只變清楚，預設）"},
            "long_edge": {"type": "integer", "description": "把長邊放大到幾像素"},
            "print_cm": {"type": "number", "description": "要印的長邊公分數，自動算出 300 DPI 需要的像素"},
            "strength": {"type": "number", "description": "清晰度 0–1，預設 0.6"},
            "denoise": {"type": "integer", "description": "插畫去雜訊強度 3 溫和／5 中等／8 強"},
            "dpi": {"type": "integer", "description": "標記的 DPI，預設 300"},
            "path": _SAVE}},
        handler=_image_enhance, capability=_available,
        payload_mapper=_map(("kind", "scale", "long_edge", "print_cm", "strength", "denoise", "dpi", "path")),
        risk_level="low", state=STABLE, has_integration_test=True, domain="files",
        capability_category="file",
    ),
    ToolSpec(
        name="image_vectorize",
        description=("把平塗插畫、Logo、圖示轉成 SVG 向量圖，印任何尺寸都銳利（照片和柔和漸層不適合，會變成一圈圈色塊）。"
                     "colors 色階預設 8（越大顏色越細、檔案越大）、speckle 去掉幾像素以下的碎塊（預設 4）、"
                     "corner 轉角角度（越大越圓滑，預設 90）、segment 最短線段（越大越圓滑，預設 6）。"
                     "大圖可先 trial=true 只轉中間一塊試參數。原圖很小時，先用 image_enhance 插畫模式放大再轉。"),
        parameters_schema={"type": "object", "required": ["images"], "properties": {
            "images": _IMAGES, "colors": {"type": "integer"}, "speckle": {"type": "integer"},
            "corner": {"type": "integer"}, "segment": {"type": "number"},
            "trial": {"type": "boolean", "description": "只轉中間 600x600 試效果"}, "path": _SAVE}},
        handler=_image_vectorize, capability=_vector_available,
        payload_mapper=_map(("colors", "speckle", "corner", "segment", "trial", "path")),
        risk_level="low", state=STABLE, has_integration_test=True, domain="files",
        capability_category="file",
    ),
    ToolSpec(
        name="print_size_check",
        description=("檢查一張圖夠不夠印某個大小：算實際 DPI、依觀看距離需要的 DPI（手拿的印刷品 300，"
                     "大圖輸出、帆布、看板看得越遠需要越少），不夠的話要放大幾倍、需要幾像素。"
                     "給 width_cm（可加 height_cm）或 paper（A5–A0、B4、B5），distance_m 觀看距離可不給。"),
        parameters_schema={"type": "object", "required": ["images"], "properties": {
            "images": _IMAGES, "width_cm": {"type": "number"}, "height_cm": {"type": "number"},
            "paper": {"type": "string", "enum": list(_PAPER_CM)},
            "distance_m": {"type": "number", "description": "觀看距離（公尺）"}}},
        handler=_print_size_check, capability=_available,
        payload_mapper=_map(("width_cm", "height_cm", "paper", "distance_m")),
        risk_level="low", state=STABLE, has_integration_test=True, domain="files",
        capability_category="file",
    ),
    ToolSpec(
        name="image_ai_enhance",
        description=("用 AI 修復照片（在這台電腦上跑，不上傳）：mode=face 人臉修復（GFPGAN，員工照、模糊的人像；"
                     "fidelity 保真度 0–1，預設 0.4，越小 AI 改越多，員工照建議 0.3–0.5；full=true 連身體衣服都用 "
                     "AI 放大，每張約 4 分鐘，預設只修臉約 30 秒；scale 2 或 4）、mode=upscale AI 放大"
                     "（Real-ESRGAN，像素本來就不夠的圖；anime=true 用動漫模型，適合卡通平塗插畫）、"
                     "mode=rebuild 插畫重建（已經被放大過、糊糊的插畫，先縮回真實解析度再重畫）。"
                     "有文字的圖絕對不用 AI（會把字改成錯字），這個工具會先讀圖中文字，有字就拒絕，改用 image_enhance。"
                     "需要先裝圖片 AI 引擎；沒裝時會說明，使用者同意後用 image_ai_engine_install。"
                     "AI 是重畫細節，回覆時要提醒人像正式使用前請本人看過。"),
        parameters_schema={"type": "object", "required": ["images", "mode"], "properties": {
            "images": _IMAGES,
            "mode": {"type": "string", "enum": ["face", "upscale", "rebuild"]},
            "scale": {"type": "number", "description": "face：2 或 4；upscale：1.5–8"},
            "fidelity": {"type": "number", "description": "人臉保真度 0–1，預設 0.4"},
            "full": {"type": "boolean", "description": "face：身體衣服也用 AI 放大（慢很多）"},
            "anime": {"type": "boolean", "description": "用動漫／插畫專用模型"},
            "path": _SAVE}},
        handler=_image_ai_enhance, capability=_available,
        payload_mapper=_map(("mode", "scale", "fidelity", "full", "anime", "path")),
        risk_level="low", state=STABLE, has_integration_test=True, domain="files",
        capability_category="file",
    ),
    ToolSpec(
        name="image_ai_engine_status",
        description="查圖片 AI 引擎（人臉修復、AI 放大）裝好了沒、安裝進度。",
        parameters_schema={"type": "object", "properties": {}},
        handler=_image_ai_engine_status, capability=_available, payload_mapper=lambda a: {},
        risk_level="low", state=STABLE, has_integration_test=True, domain="system",
        capability_category="query",
    ),
    ToolSpec(
        name="image_ai_engine_install",
        description=("在背景安裝圖片 AI 引擎（PyTorch + GFPGAN + Real-ESRGAN，下載約 1 GB、佔約 2 GB 硬碟、"
                     "約 5–15 分鐘）。只在使用者同意安裝後才用；會先請使用者確認。"),
        parameters_schema={"type": "object", "properties": {}},
        handler=_image_ai_engine_install, capability=_available, payload_mapper=lambda a: {},
        risk_level="medium", state=STABLE, has_integration_test=True, domain="system",
        capability_category="system",
    ),
]

for _spec in _SPECS:
    register(_spec)
