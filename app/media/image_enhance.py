"""Make a blurred poster, DM, photo or illustration clear enough to print.

Ported from the owner's own photo tools (圖片清晰化工具 / 圖文放大 / upscale /
插畫整理 / 轉向量 / 帆布尺寸計算), with the numbers they measured kept as they are:

- Text images (poster, DM, flyer, slide) are NEVER given to a generative model. An AI
  enlarger draws plausible strokes: measured, it turned 「全台」 into 「金台」 and
  「2026」 into 「2020」. Here the edges are only made steeper again (`crisp`): the
  result always lies between the darkest and lightest pixel nearby, so there is no
  halo and no new shape - the words stay the words.
- How much un-blurring a picture gets depends on how blurred it is (`blur_score`):
  sharpening an already sharp, low-resolution picture only rings around the text.
- Photos are enlarged in halving steps (no jaggies), sharpened by size, and a
  cut-out PNG keeps its transparency with the colour junk under it cleaned away
  (else it bleeds into the hair as a coloured fringe).
- Illustrations get non-local-means denoising in tiles: colour shift ~0.5 %, edge
  correlation ~0.97 - blotches go, shapes stay.
- Real pixels are added (not just a DPI label) and the file is marked 300 DPI.
"""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Optional

DPI = 300
MAX_PX = 200_000_000
TRUST, DIRTY = 200, 40          # alpha above TRUST: colour is real; below DIRTY: cut-out junk
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp")
KINDS = ("poster", "photo", "illustration")
_TILE, _OVER = 1024, 32          # illustration denoise tiles, with overlap so seams never show


class EnhanceError(Exception):
    """Said in words a person can act on."""


# ── loading ─────────────────────────────────────────────────────────────────

def load(path: Path):
    """(image, has_alpha): upright (phone EXIF), RGBA only when it really is a cut-out."""
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = None
    try:
        img = ImageOps.exif_transpose(Image.open(path))
    except Exception as exc:  # noqa: BLE001
        raise EnhanceError(f"「{Path(path).name}」打不開，可能不是圖片或檔案壞了。") from exc
    if img.mode == "P":
        img = img.convert("RGBA" if "transparency" in img.info else "RGB")
    if img.mode in ("RGBA", "LA"):
        return img.convert("RGBA"), True
    return img.convert("RGB"), False


# ── the methods ─────────────────────────────────────────────────────────────

def enlarge(img, nw: int, nh: int):
    """Enlarge in doubling steps, then to the exact size: smoother than one jump."""
    from PIL import Image

    w, h = img.size
    while w * 2 < nw:
        w, h = w * 2, round(h * 2)
        img = img.resize((w, h), Image.LANCZOS)
    return img.resize((nw, nh), Image.LANCZOS)


def crisp(arr, strength: float, radius: int = 1):
    """Make soft edges steep again, inside the neighbourhood's own min..max.

    Unlike sharpening there is no overshoot, so no white halo round the letters,
    and a flat area (small min..max range) is left exactly as it was."""
    import cv2
    import numpy as np

    k = np.ones((radius * 2 + 1, radius * 2 + 1), np.uint8)
    a = arr.astype(np.float32)
    lo, hi = cv2.erode(a, k), cv2.dilate(a, k)
    rng = hi - lo
    t = (a - lo) / np.maximum(rng, 1e-6)
    t = np.clip((t - 0.5) * (1.0 + strength * 4.0) + 0.5, 0.0, 1.0)
    w = np.clip(rng / 24.0, 0.0, 1.0)           # only where there is an edge
    return a * (1 - w) + (lo + t * rng) * w


def clean_edge(rgb, alpha):
    """Replace the colour junk a cut-out tool leaves under transparent pixels.

    Invisible until enlarged; then it bleeds into the hair as a coloured fringe.
    Colour is pushed outward from trusted (solid) pixels at growing radii. Not cut
    hard: alpha in the 200s is real hair whose colour is true, so the blend follows
    alpha smoothly."""
    import cv2
    import numpy as np

    solid = (alpha >= TRUST).astype(np.float32)
    if solid.sum() < 10:
        return rgb
    filled, known = rgb.astype(np.float32).copy(), solid.copy()
    for sigma in (3, 8, 20, 50):
        num = cv2.GaussianBlur(filled * known[..., None], (0, 0), sigma)
        den = cv2.GaussianBlur(known, (0, 0), sigma)[..., None]
        need, ok = (known < 0.999)[..., None], den > 1e-3
        filled = np.where(need & ok, num / np.maximum(den, 1e-6), filled)
        known = np.maximum(known, (den[..., 0] > 1e-3).astype(np.float32))
        if known.min() > 0.999:
            break
    mean = (rgb * solid[..., None]).sum((0, 1)) / solid.sum()
    filled = np.where((known < 0.5)[..., None], mean, filled)
    t = np.clip((alpha - DIRTY) / float(TRUST - DIRTY), 0, 1)[..., None]
    return filled * (1 - t) + rgb * t


def blur_score(img) -> float:
    """0..1, how sharp the picture already is (measured: sharp ~0.92, slight blur
    0.84, medium 0.63, heavy 0.38): blur it once more and see how much detail drops."""
    import cv2
    import numpy as np

    g = np.asarray(img.convert("L")).astype(np.float32)
    if g.size > 4_000_000:
        step = int((g.size / 4_000_000) ** 0.5) + 1
        g = g[::step, ::step]
    e0 = cv2.Laplacian(g, cv2.CV_32F).var()
    e1 = cv2.Laplacian(cv2.GaussianBlur(g, (0, 0), 1.0), cv2.CV_32F).var()
    return float(1.0 - e1 / max(e0, 1e-6))


def deblur_dose(score: float) -> float:
    """How much un-blurring a picture this sharp can take. A sharp low-res picture
    (an AI-made poster) needs almost none: forcing it only rings round the text."""
    import numpy as np

    return float(np.clip((0.90 - score) / 0.30, 0.0, 1.0))


def _unsharp(img, has_alpha: bool, radius: float, percent: float, threshold: float):
    """Colour only - sharpening the alpha would make a cut-out's edge jagged."""
    from PIL import Image, ImageFilter

    if percent < 5:
        return img
    f = ImageFilter.UnsharpMask(radius=radius, percent=int(percent), threshold=int(threshold))
    if not has_alpha:
        return img.filter(f)
    r, g, b, a = img.split()
    return Image.merge("RGBA", (*Image.merge("RGB", (r, g, b)).filter(f).split(), a))


def denoise_tiles(bgr, h: int):
    """Non-local means in overlapping tiles (90 MP at once runs out of memory)."""
    import cv2
    import numpy as np

    H, W = bgr.shape[:2]
    out = np.empty_like(bgr)
    for y in range(0, H, _TILE):
        for x in range(0, W, _TILE):
            y0, y1 = max(0, y - _OVER), min(H, y + _TILE + _OVER)
            x0, x1 = max(0, x - _OVER), min(W, x + _TILE + _OVER)
            piece = cv2.fastNlMeansDenoisingColored(bgr[y0:y1, x0:x1], None, h, h, 7, 21)
            hh, ww = min(_TILE, H - y), min(_TILE, W - x)
            out[y:y + hh, x:x + ww] = piece[y - y0:y - y0 + hh, x - x0:x - x0 + ww]
    return out


def change_report(before, after) -> tuple[float, float]:
    """(mean colour change 0..255, edge correlation) between two same-size pictures:
    the evidence that colours and shapes were not changed."""
    import cv2
    import numpy as np

    a = np.asarray(before.convert("RGB"))
    b = np.asarray(after.convert("RGB"))
    s = max(1, int((a.shape[0] * a.shape[1] / 2e6) ** 0.5))
    aa, bb = a[::s, ::s].astype(np.float32), b[::s, ::s].astype(np.float32)
    shift = float(np.abs(aa - bb).mean())
    e1 = cv2.Sobel(aa.mean(2), cv2.CV_32F, 1, 1, ksize=3).ravel()
    e2 = cv2.Sobel(bb.mean(2), cv2.CV_32F, 1, 1, ksize=3).ravel()
    if e1.std() < 1e-6 or e2.std() < 1e-6:
        return shift, 1.0
    return shift, float(np.corrcoef(e1, e2)[0, 1])


# ── one picture ─────────────────────────────────────────────────────────────

def target_scale(size: tuple[int, int], *, scale: Optional[float] = None,
                 long_edge: Optional[int] = None, print_cm: Optional[float] = None,
                 dpi: int = DPI) -> float:
    """The enlargement asked for: a factor, a long edge in pixels, or a print size
    (the long side in cm at `dpi`). Never below 1 - this does not shrink."""
    w, h = size
    if print_cm:
        long_edge = int(round(float(print_cm) / 2.54 * dpi))
    if long_edge:
        return max(1.0, float(long_edge) / max(w, h))
    return max(1.0, float(scale or 1.0))


def enhance(path: Path, *, kind: str = "poster", scale: float = 1.0, strength: float = 0.6,
            denoise: int = 3):
    """The processed picture and what was done: (image, info)."""
    import numpy as np
    from PIL import Image

    if kind not in KINDS:
        raise EnhanceError(f"不認得的圖片類型：{kind}")
    if not 0.0 <= strength <= 1.0:
        raise EnhanceError("清晰度要在 0 到 1 之間（建議 0.6；超過 0.8 文字邊緣會出現白邊）。")
    img, has_a = load(path)
    w, h = img.size
    nw, nh = round(w * scale), round(h * scale)
    if nw * nh > MAX_PX:
        raise EnhanceError(f"放大後 {nw}x{nh} 太大了，請用小一點的倍率。")
    info = {"width": w, "height": h, "new_width": nw, "new_height": nh, "transparent": has_a,
            "kind": kind, "scale": round(scale, 3)}

    if kind == "illustration":
        import cv2

        h_strength = max(1, min(12, int(denoise)))
        alpha = np.asarray(img)[..., 3] if has_a else None
        bgr = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2BGR)
        clean = denoise_tiles(bgr, h_strength)
        res = Image.fromarray(cv2.cvtColor(clean, cv2.COLOR_BGR2RGB))
        shift, corr = change_report(img, res)
        if has_a:
            res = res.convert("RGBA")
            res.putalpha(Image.fromarray(alpha))
        if scale != 1:
            res = enlarge(res, nw, nh)
        info.update(colour_change_pct=round(shift / 255 * 100, 2), edge_correlation=round(corr, 3),
                    denoise=h_strength)
        return res, info

    score = blur_score(img)
    dose = deblur_dose(score)
    rad = 1.0 + strength * 0.5
    pct = (50 + strength * 145) * dose
    thr = 2 + (1.0 - dose) * 6
    edge = strength if scale != 1 else strength * (0.35 + 0.65 * dose)
    info.update(sharpness_before=round(score, 2), deblur=round(dose, 2))

    if kind == "poster":
        if scale != 1:
            img = enlarge(img, nw, nh)
        img = _unsharp(img, has_a, rad, pct, thr)
        arr = np.asarray(img).astype(np.float32)
        rgb = crisp(arr[..., :3], edge)
        out = np.dstack([rgb, crisp(arr[..., 3], min(edge, 0.5))]) if has_a else rgb
        res = Image.fromarray(out.clip(0, 255).astype(np.uint8), "RGBA" if has_a else "RGB")
    else:
        if has_a:
            arr = np.asarray(img).astype(np.float32)
            a = arr[..., 3].copy()
            a[a < 20] = 0
            img = Image.fromarray(np.dstack([clean_edge(arr[..., :3], a), a]).clip(0, 255)
                                  .astype(np.uint8), "RGBA")
            info["edge_cleaned"] = True
        if scale != 1:
            img = enlarge(img, nw, nh)
            pct = max(pct, 40 + strength * 80)       # enlarging always softens: put it back
        res = _unsharp(img, has_a, max(rad, nw / 1600.0), pct, thr)
    info["sharpness_after"] = round(blur_score(res), 2)
    return res, info


def save(img, target: Path, *, kind: str, dpi: int = DPI) -> Path:
    """PNG for text, line art and cut-outs (JPG rings round strokes and loses the
    transparency); a plain photo as a high-quality JPG. Marked `dpi`."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.suffix.lower() in (".jpg", ".jpeg") and img.mode == "RGB":
        img.save(target, dpi=(dpi, dpi), quality=97, subsampling=0)
    else:
        target = target.with_suffix(".png")
        img.save(target, dpi=(dpi, dpi))
    return target


def suffix_for(img, kind: str) -> str:
    return ".jpg" if kind == "photo" and img.mode == "RGB" else ".png"


# ── print size ──────────────────────────────────────────────────────────────

def dpi_for_distance(distance_m: float) -> int:
    """DPI a print needs when seen from `distance_m`: the eye resolves about one arc
    minute; twice that as a margin."""
    return max(8, round(2 * 3438 / (float(distance_m) * 1000) * 25.4))


def print_check(size: tuple[int, int], width_cm: float, height_cm: Optional[float] = None,
                distance_m: Optional[float] = None) -> dict:
    """Is this picture enough for a print this big? DPI it would have, DPI needed."""
    w, h = size
    if height_cm is None:
        height_cm = width_cm * h / w
    actual = min(w / (width_cm / 2.54), h / (height_cm / 2.54))
    longest_m = max(width_cm, height_cm) / 100
    # A banner is looked at from about three times its size (the canvas tool's rule);
    # anything up to A3-ish is held in the hand and a print shop asks for 300 DPI.
    distance = float(distance_m) if distance_m else longest_m * 3
    handheld = longest_m <= 0.5 and not distance_m
    need = DPI if handheld or distance <= 1.0 else min(DPI, dpi_for_distance(distance))
    return {"width_cm": round(width_cm, 1), "height_cm": round(height_cm, 1),
            "actual_dpi": round(actual), "needed_dpi": need, "enough": actual >= need * 0.95,
            "distance_m": round(distance, 2),
            "pixels_needed": (round(width_cm / 2.54 * need), round(height_cm / 2.54 * need)),
            "scale_needed": round(max(1.0, need / max(actual, 1e-6)), 2)}


def printable_cm(size: tuple[int, int], dpi: int = DPI) -> tuple[float, float]:
    return round(size[0] / dpi * 2.54, 1), round(size[1] / dpi * 2.54, 1)


# ── vector ──────────────────────────────────────────────────────────────────

def vectorize(path: Path, out: Path, *, colors: int = 8, speckle: int = 4,
              corner: int = 90, segment: float = 6.0) -> dict:
    """Trace a flat illustration into an SVG that prints sharp at any size."""
    import tempfile

    import vtracer

    img, _has_a = load(path)
    rgb = img.convert("RGB")
    out = Path(out).with_suffix(".svg")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="xiaoyan_svg_") as tmp:
        src = Path(tmp) / "in.png"
        rgb.save(src)
        vtracer.convert_image_to_svg_py(
            str(src), str(out), colormode="color", hierarchical="stacked", mode="spline",
            filter_speckle=int(speckle), color_precision=int(colors), layer_difference=16,
            corner_threshold=int(corner), length_threshold=float(segment), max_iterations=10,
            splice_threshold=60, path_precision=3)
    add_viewbox(out, rgb.width, rgb.height)
    text = out.read_text(encoding="utf-8")
    return {"path": str(out), "paths": text.count("<path"), "bytes": out.stat().st_size,
            "width": rgb.width, "height": rgb.height,
            "photo_like": photo_likeness(rgb) > 0.5}


def add_viewbox(path: Path, w: int, h: int) -> None:
    """vtracer writes a fixed width/height and no viewBox; without one Illustrator,
    Canva and print software cannot scale the SVG - the whole point of a vector."""
    s = io.open(path, encoding="utf-8").read()
    m = re.search(r"<svg[^>]*>", s)
    if not m or "viewBox" in m.group(0):
        return
    tag = m.group(0)
    new = re.sub(r'\s*width="[^"]*"', "", tag)
    new = re.sub(r'\s*height="[^"]*"', "", new)
    new = new[:-1] + f' viewBox="0 0 {w} {h}" width="100%" height="100%">'
    io.open(path, "w", encoding="utf-8").write(s.replace(tag, new, 1))


def photo_likeness(img) -> float:
    """0..1: how many distinct colours a picture uses. A photo (soft gradients) traces
    into rings of flat colour, so this warns before a vector is promised."""
    import numpy as np

    small = np.asarray(img.convert("RGB").resize((200, 200))) // 8
    distinct = len(np.unique(small.reshape(-1, 3), axis=0))
    return float(min(1.0, distinct / 6000))
