"""create_image - draw a picture (and set its words) for the owner.

「幫我做一張活動海報：10月25日 社區二手市集，地點中正公園」 was answered 「你想做什麼樣的
圖？」: the only picture-making path was a fixed route with a templated social-graphic
prompt that refuses text. Here the model describes the picture in its own words
(subject, style, mood), the image model draws it WITHOUT words, and the title / date /
place are set in a real font (app/media/poster_layout.py) - so 「中秋快樂」 is spelled
right. With reference pictures it edits or restyles them (「把這張照片背景換成海邊」).

If the image model cannot draw (no key, refused, offline) and there are words to
show, a text card on a plain gradient is made and the reply says so; a picture
without words is reported as not made. Never a fake picture.
"""

from __future__ import annotations

import io
from pathlib import Path

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_SIZES = {"1:1": (1536, 1536), "3:4": (1536, 2048), "4:3": (2048, 1536), "9:16": (1440, 2560),
          "16:9": (2560, 1440), "4:5": (1536, 1920), "2:3": (1536, 2304), "3:2": (2304, 1536)}
_STYLE_WORDS = {
    "photo": "photorealistic photograph, natural light",
    "illustration": "clean modern flat illustration",
    "watercolor": "soft watercolor painting",
    "anime": "Japanese anime illustration style",
    "3d": "3D rendered, soft studio lighting",
    "cartoon": "cute cartoon style, bold outlines",
    "ink": "traditional Chinese ink painting",
    "poster": "eye-catching graphic poster artwork, strong composition",
}
_PALETTE = {"warm": ((255, 214, 165), (214, 90, 49)), "cool": ((191, 219, 254), (30, 64, 175)),
            "green": ((209, 250, 229), (6, 95, 70)), "pink": ((252, 231, 243), (190, 24, 93)),
            "dark": ((55, 65, 81), (17, 24, 39))}


def _available() -> bool:
    try:
        from PIL import Image  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _fit(img, size: tuple[int, int]):
    """Cover the asked shape (centre crop), at the asked size."""
    from PIL import Image

    w, h = size
    scale = max(w / img.width, h / img.height)
    cw, ch = w / scale, h / scale
    left, top = (img.width - cw) / 2, (img.height - ch) / 2
    return img.resize((w, h), Image.LANCZOS, box=(left, top, left + cw, top + ch))


def _references(paths) -> tuple[list, list]:
    from PIL import Image

    from app.media.video_finder import readable

    refs, missing = [], []
    for raw in paths or []:
        p = Path(str(raw or "").strip().strip('"'))
        if not p.is_absolute() or not p.is_file() or not readable(p):
            missing.append(str(raw))
            continue
        with Image.open(p) as im:
            im = im.convert("RGB")
            im.thumbnail((1536, 1536))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=90)
        refs.append({"bytes": buf.getvalue(), "mime": "image/jpeg", "name": p.name})
    return refs, missing


_DRAWING_KEYS = ("prompt", "style", "aspect", "reference_images", "adjust")
_SAVED_KEYS = ("prompt", "style", "aspect", "title", "subtitle", "lines", "text_position", "text_color",
               "text_band", "palette", "name", "path", "text_style", "font", "text_align", "accent_color")


def _last_files():
    from app import paths

    # Under artifacts (小言's own output) so the picture can be handed back as a reference.
    folder = paths.ARTIFACTS_PATH / "image_last"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "args.json", folder / "picture.png"


def _with_last(payload: dict) -> tuple[dict, bool, str]:
    """(args, keep_picture, error): the last picture's choices with this request's
    changes laid over them. Words only -> the same picture, the words set again;
    anything about the drawing -> the last picture edited (same composition)."""
    import json

    args_file, picture = _last_files()
    try:
        last = json.loads(args_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return payload, False, "no_last"
    # A value sent again unchanged is not a change: 「日期改成10月26日」 came with the old
    # prompt repeated, and the picture was redrawn instead of kept.
    changes = {k: v for k, v in payload.items()
               if k != "revise_last" and v not in (None, "", []) and last.get(k) != v}
    merged = {**last, **changes}
    redraw = any(k in changes for k in _DRAWING_KEYS)
    if redraw and picture.is_file():
        adjust = str(changes.get("adjust") or changes.get("prompt") or "").strip()
        merged["prompt"] = (f"Edit the attached picture: {adjust}. Keep the same composition, subjects and layout."
                            if adjust else last.get("prompt", ""))
        merged["reference_images"] = list(changes.get("reference_images") or []) + [str(picture)]
    return merged, (not redraw and picture.is_file()), ""


def _keep_look(look: dict) -> None:
    """The typeface and text style chosen for this picture stay with it, so a later
    「日期改成…」 changes the words, not the design."""
    import json

    args_file, _picture = _last_files()
    try:
        saved = json.loads(args_file.read_text(encoding="utf-8"))
        saved.update({"text_style": look["style"], "font": look["font"], "text_align": look["align"]})
        args_file.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    except (OSError, ValueError):
        pass


def _remember(args: dict, picture_png) -> None:
    import json

    args_file, picture = _last_files()
    try:
        args_file.write_text(json.dumps({k: args.get(k) for k in _SAVED_KEYS if args.get(k) not in (None, "")},
                                        ensure_ascii=False), encoding="utf-8")
        picture_png.save(picture)
    except OSError:
        pass


_STYLE_WORDS_ZH = {"band": "柔和底色", "box": "底框", "shadow": "陰影字", "outline": "描邊字",
                   "accent": "主色色塊", "underline": "主色底線", "plain": "純文字"}
_WHERE_ZH = {"top": "上方", "center": "中間", "bottom": "下方"}


def _text_design(img, payload: dict, key: str) -> dict:
    """How the words sit on THIS picture: what the model chose, else read from the
    picture - the calm part for the words, its own colour for the accent, a style
    that reads on what is behind (light styles on calm areas, a backing on busy ones,
    varied piece to piece) - instead of one band at the bottom of every poster."""
    from app.media import design

    faces = design.faces_in(img)
    calm = design.calm_position(img, faces=faces)
    position = str(payload.get("text_position") or "auto")
    position = design.keep_or_move(img, position, calm, faces) if position in ("top", "center", "bottom") else calm
    style = str(payload.get("text_style") or "")
    if payload.get("text_band") is False and not style:
        style = "outline"
    if style not in ("band", "box", "shadow", "outline", "accent", "underline", "plain"):
        options = (["shadow", "underline", "plain"] if design.busy(img, position) < 0.07
                   else ["band", "box", "accent", "outline"])
        style = options[design.seed(key, img.size) % len(options)]
    font = str(payload.get("font") or "")
    if not font:
        font = design.font_for(str(payload.get("style") or ""), "")
    return {"position": position, "color": str(payload.get("text_color") or "auto"),
            "style": style, "font": design.font_role(font), "align": str(payload.get("text_align") or "center"),
            "accent": str(payload.get("accent_color") or "")}


def _create(payload: dict) -> ToolResult:
    from PIL import Image

    from app.agent.providers import image_gen
    from app.files import protected_folders, workspace_policy
    from app.files.service import _versioned
    from app.media import picture_home, poster_layout

    keep_picture = False
    if payload.get("revise_last"):
        payload, keep_picture, err = _with_last(payload)
        if err:
            return results.fail("no_last_image", "我找不到上一張做的圖，請再說一次要畫什麼。")
    prompt = str(payload.get("prompt") or "").strip()
    title = str(payload.get("title") or "").strip()
    subtitle = str(payload.get("subtitle") or "").strip()
    lines = [str(x) for x in (payload.get("lines") or []) if str(x).strip()]
    # The poster said 「社區二手市集」 twice: the same words came as title and subtitle.
    if subtitle == title:
        subtitle = ""
    lines = [x for x in dict.fromkeys(lines) if x.strip() not in (title, subtitle)]
    if not prompt and not title:
        return results.fail("no_prompt", "要畫什麼？說說畫面內容、風格，或要放在上面的字。")
    aspect = str(payload.get("aspect") or "1:1")
    aspect = aspect if aspect in _SIZES else "1:1"
    size = _SIZES[aspect]
    refs, missing = _references(payload.get("reference_images"))
    if missing:
        return results.fail("no_readable_image", "這些參考圖我讀不到：" + "、".join(missing))
    has_words = bool(title or subtitle or lines)
    style = _STYLE_WORDS.get(str(payload.get("style") or ""), "")
    words_rule = ("Leave calm, uncluttered space for a headline to be added later. Absolutely no text, "
                  "letters, numbers, logos or signs anywhere in the image." if has_words else
                  "No text, letters or watermarks in the image.")
    full = ". ".join(x for x in (prompt, style, words_rule) if x)
    if refs:
        full = ("Use the attached picture(s) as the source. " + full)
    if keep_picture:
        # Only the words changed (「日期改成10月26日」): the same picture, words set again.
        got = {"ok": True, "kept": True}
        img = _fit(Image.open(_last_files()[1]).convert("RGB"), size)
    else:
        got = (image_gen.generate(full, aspect=aspect, references=refs, web_ok=True) if (prompt or refs)
               else {"ok": False, "error": "text_only"})
    drawn_by_ai = bool(got.get("ok"))
    if drawn_by_ai and not keep_picture:
        img = _fit(Image.open(io.BytesIO(got["png"])).convert("RGB"), size)
    if drawn_by_ai:
        _remember(payload, img)                   # the clean picture, before any words
    elif has_words:
        top, bottom = _PALETTE.get(str(payload.get("palette") or ""), _PALETTE["warm"])
        img = poster_layout.gradient(size, top, bottom)
    else:
        why = {"no_gemini_key": "還沒設定 Gemini 金鑰，AI 畫圖不能用",
               }.get(got.get("error"), f"AI 畫圖服務這次沒有畫出來（{got.get('error')}）")
        return results.fail("image_not_drawn", why + "。可以晚點再試，或換個描述。")
    design_note = ""
    if has_words:
        look = _text_design(img, payload, title or subtitle)
        if drawn_by_ai:
            _keep_look(look)
        img = poster_layout.lay_out(img, title=title, subtitle=subtitle, lines=lines, **look)
        design_note = f"（{look['font'] or '黑體'}、{_STYLE_WORDS_ZH.get(look['style'], look['style'])}、放在{_WHERE_ZH.get(look['position'], '')}）"
    name = str(payload.get("name") or title or "小言作品").strip()[:40] or "小言作品"
    for ch in '\\/:*?"<>|':
        name = name.replace(ch, "_")
    wanted = str(payload.get("path") or "").strip()
    if wanted:
        target = Path(wanted)
        if target.is_dir() or not target.suffix:
            target = target / f"{name}.png"
        if not target.is_absolute() or not workspace_policy.can_create_new(str(target)):
            return results.fail("target_not_allowed", f"「{wanted}」不是小言可以存檔的位置。")
    else:
        target = picture_home() / f"{name}.png"
    target = protected_folders.place(_versioned(target) if target.parent.is_dir() else target)
    target = target.with_suffix(".png")
    target.parent.mkdir(parents=True, exist_ok=True)
    img.save(target, dpi=(300, 300))
    if keep_picture:
        how = "沿用上一張的圖，只重排文字"
    elif drawn_by_ai:
        who = f"{got['drawn_by']} " if got.get("drawn_by") else ""
        how = f"{who}AI 依上一張／參考圖修改" if refs else f"{who}AI 畫的圖"
        if got.get("gpt_note"):
            how += f"（{got['gpt_note']}）"
    else:
        how = f"純色漸層底（AI 畫圖這次沒畫出來：{got.get('error')}）"
    words = "、".join(x for x in [title, subtitle] + lines if x)
    summary = (f"圖做好了：{target.name}（存在 {target.parent}），{img.width}x{img.height}，{how}。"
               + (f"上面的字「{words}」是用字型排上去的{design_note}，不會有錯字。" if words else ""))
    note = protected_folders.note_for(target)
    if note:
        summary += note
    if not drawn_by_ai and has_words:
        summary += "要有插圖可以晚點再請我畫一次。"
    return results.ok(summary, {"local_path": str(target), "mime_type": "image/png", "artifact_type": "image",
                                "filename": target.name, "drawn_by_ai": drawn_by_ai, "aspect": aspect},
                      executed=True, verified=target.exists(),
                      verification_evidence=["png_written", "ai_drawn" if drawn_by_ai else "text_card"])


register(ToolSpec(
    name="create_image",
    description=("畫一張新的圖：插畫、照片風格的圖、海報、賀卡、邀請卡、社群貼文圖、封面、DM。"
                 "prompt 用你自己的話詳細描述畫面（主角、場景、構圖、顏色、氣氛，可用英文），style 選風格，"
                 "aspect 選比例（海報、傳單 3:4；IG 貼文 1:1 或 4:5；限動、短影音封面 9:16；橫幅 16:9）。"
                 "圖上要出現的字（標題、日期、地點、電話、祝福語）一律放 title／subtitle／lines，"
                 "不要寫進 prompt——AI 畫字會變錯字，這裡用字型排上去。"
                 "reference_images 給照片路徑，就會照那張圖修改或換風格（例如「把背景換成海邊」「畫成卡通版」）。"
                 "存成 PNG（300 DPI），預設存到「圖片\\小言作品」。"
                 "你是設計師，不要套版：依主題自己選字型、字的樣式、位置、對齊和主色"
                 "（喜帖和電競海報、中秋卡和科技講座，看起來就要不一樣）；沒指定的會從圖本身取色、"
                 "把字放在最空的地方。"
                 "使用者看完說「日期改成…」「標題換成…」「換成藍色系」時用 revise_last=true：只改字就沿用同一張圖、"
                 "只重排文字；要改畫面就把怎麼改寫在 adjust（AI 會照上一張修改，構圖不變）。不要重畫一張全新的。"),
    parameters_schema={"type": "object", "properties": {
        "prompt": {"type": "string", "description": "畫面描述（不含要顯示的字）"},
        "style": {"type": "string", "enum": list(_STYLE_WORDS)},
        "aspect": {"type": "string", "enum": list(_SIZES)},
        "title": {"type": "string", "description": "圖上的大標題"},
        "subtitle": {"type": "string", "description": "副標"},
        "lines": {"type": "array", "items": {"type": "string"}, "description": "細節，例如日期、地點、電話"},
        "text_position": {"type": "string", "enum": ["top", "center", "bottom"],
                          "description": "字的位置（不給就放在畫面最空、不擋主角的地方）"},
        "text_color": {"type": "string", "description": "white/yellow/black/red… 或 #RRGGBB（不給就看背景決定深淺）"},
        "text_align": {"type": "string", "enum": ["left", "center", "right"]},
        "text_style": {"type": "string", "enum": ["band", "box", "shadow", "outline", "accent", "underline", "plain"],
                       "description": "字怎麼襯在圖上：柔和底色、底框、陰影、描邊、標題主色色塊、主色底線、純文字"},
        "font": {"type": "string", "enum": ["黑體", "細黑", "粗黑", "明體", "楷體"],
                 "description": "字型：黑體 現代、細黑 優雅、粗黑 醒目、明體 文藝質感、楷體 傳統手寫感"},
        "accent_color": {"type": "string", "description": "主色 #RRGGBB（不給就從圖裡取）"},
        "text_band": {"type": "boolean", "description": "舊參數：false＝不加底色（改用描邊）"},
        "palette": {"type": "string", "enum": list(_PALETTE), "description": "沒有插圖時的底色"},
        "reference_images": {"type": "array", "items": {"type": "string"}},
        "revise_last": {"type": "boolean",
                        "description": "修改上一張做的圖：只給要改的（例如新的 lines、title），其他沿用"},
        "adjust": {"type": "string", "description": "revise_last 時要怎麼改畫面，例如 recolor in a blue palette"},
        "name": {"type": "string"}, "path": {"type": "string"}}},
    handler=_create, capability=_available,
    payload_mapper=lambda a: {k: a.get(k) for k in ("prompt", "style", "aspect", "title", "subtitle", "lines",
                                                    "text_position", "text_color", "text_band", "palette",
                                                    "text_align", "text_style", "font", "accent_color",
                                                    "reference_images", "revise_last", "adjust", "name", "path")},
    risk_level="low", state=STABLE, has_integration_test=True, domain="files",
    capability_category="file",
))
