"""Image AI worker - runs INSIDE the image AI engine environment, not the app.

Self-contained on purpose (the engine has torch / basicsr / gfpgan / realesrgan and
nothing of the app). Prints one JSON line. Ported from the owner's ai_restore.py,
插畫AI放大.py and 插畫AI重建.py:

- face:    GFPGAN restores faces; the rest is enlarged traditionally (fast) or by
           Real-ESRGAN (full). The original and restored face are blended by
           `fidelity` - GFPGAN's own `weight` argument does nothing for this model
           (swallowed by **kwargs), so the blend is done here.
- upscale: Real-ESRGAN x4plus, or the anime 6B model for flat illustrations.
- rebuild: an illustration that was already enlarged by interpolation is shrunk to
           its real resolution first, then redrawn back to size by Real-ESRGAN.

Cut-out PNGs keep their transparency: the alpha is never given to the AI, it is
enlarged conventionally and the colour junk under it cleaned first.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

TRUST, DIRTY = 200, 40
URLS = {
    "x4plus": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth",
    "anime": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth",
    "gfpgan": "https://github.com/TencentARC/GFPGAN/releases/download/v1.3.0/GFPGANv1.4.pth",
}


def _weights(name: str, models: str) -> str:
    from basicsr.utils.download_util import load_file_from_url

    local = os.path.join(models, os.path.basename(URLS[name]))
    if os.path.isfile(local):
        return local
    return load_file_from_url(URLS[name], model_dir=models, progress=False)


def _esrgan(models: str, anime: bool = False):
    from basicsr.archs.rrdbnet_arch import RRDBNet
    from realesrgan import RealESRGANer

    if anime:
        net = RRDBNet(num_in_ch=3, num_out_ch=3, num_feat=64, num_block=6, num_grow_ch=32, scale=4)
        path = _weights("anime", models)
    else:
        net = RRDBNet(num_in_ch=3, num_out_ch=3, num_feat=64, num_block=23, num_grow_ch=32, scale=4)
        path = _weights("x4plus", models)
    # CPU cannot run half precision; tiles keep memory bounded on big pictures.
    return RealESRGANer(scale=4, model_path=path, model=net, tile=400, tile_pad=10,
                        pre_pad=0, half=False)


def _load(path: str):
    import numpy as np
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = None
    img = ImageOps.exif_transpose(Image.open(path))
    if img.mode == "P":
        img = img.convert("RGBA" if "transparency" in img.info else "RGB")
    if img.mode in ("RGBA", "LA"):
        arr = np.asarray(img.convert("RGBA")).astype(np.float32)
        return arr[..., :3], arr[..., 3]
    return np.asarray(img.convert("RGB")).astype(np.float32), None


def _spread_color(rgb, alpha):
    import cv2
    import numpy as np

    solid = (alpha >= TRUST).astype(np.float32)
    if solid.sum() < 10:
        return rgb
    filled, known = rgb.copy(), solid.copy()
    for sigma in (3, 8, 20, 50, 120):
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


def _report(small_rgb, big_rgb):
    """Shrink the result back and compare with the input: how far the AI wandered."""
    import cv2
    import numpy as np

    h, w = small_rgb.shape[:2]
    back = cv2.resize(big_rgb.astype(np.float32), (w, h), interpolation=cv2.INTER_AREA)
    a = small_rgb.astype(np.float32)
    s = max(1, int((h * w / 2e6) ** 0.5))
    aa, bb = a[::s, ::s], back[::s, ::s]
    shift = float(np.abs(aa - bb).mean())
    e1 = cv2.Sobel(aa.mean(2), cv2.CV_32F, 1, 1, ksize=3).ravel()
    e2 = cv2.Sobel(bb.mean(2), cv2.CV_32F, 1, 1, ksize=3).ravel()
    corr = 1.0 if e1.std() < 1e-6 or e2.std() < 1e-6 else float(np.corrcoef(e1, e2)[0, 1])
    return round(shift / 255 * 100, 2), round(corr, 3)


def _true_ratio(rgb):
    """How much of the picture is real: shrink and enlarge again; no loss = padding."""
    import cv2
    import numpy as np

    h, w = rgb.shape[:2]
    y, x = int(h * 0.3), int(w * 0.3)
    c = rgb[y:y + min(1200, h // 3), x:x + min(1200, w // 3)].astype(np.float32)
    for n in (4, 3, 2):
        small = cv2.resize(c, (max(1, c.shape[1] // n), max(1, c.shape[0] // n)),
                           interpolation=cv2.INTER_LANCZOS4)
        back = cv2.resize(small, (c.shape[1], c.shape[0]), interpolation=cv2.INTER_LANCZOS4)
        if np.abs(c - back).mean() < 3.0:
            return 1.0 / n
    return 1.0


def _face(rgb, models: str, opts: dict):
    import cv2
    import numpy as np
    import torch
    from basicsr.utils import img2tensor, tensor2img
    from gfpgan import GFPGANer
    from torchvision.transforms.functional import normalize

    scale = 4 if int(opts.get("scale") or 2) >= 4 else 2
    fidelity = max(0.0, min(1.0, float(opts.get("fidelity", 0.4))))
    full = bool(opts.get("full"))
    r = GFPGANer(model_path=_weights("gfpgan", models), upscale=scale, arch="clean",
                 channel_multiplier=2, bg_upsampler=_esrgan(models) if full else None)
    bgr = cv2.cvtColor(rgb.clip(0, 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
    fh = r.face_helper
    fh.clean_all()
    fh.read_image(bgr)
    fh.get_face_landmarks_5(only_center_face=False, eye_dist_threshold=5)
    fh.align_warp_face()
    for cropped in fh.cropped_faces:
        t = img2tensor(cropped / 255., bgr2rgb=True, float32=True)
        normalize(t, (0.5, 0.5, 0.5), (0.5, 0.5, 0.5), inplace=True)
        try:
            with torch.no_grad():
                out = r.gfpgan(t.unsqueeze(0).to(r.device), return_rgb=False)[0]
            ai = tensor2img(out.squeeze(0), rgb2bgr=True, min_max=(-1, 1)).astype(np.float32)
        except RuntimeError:
            ai = cropped.astype(np.float32)          # keep the original face
        mix = cropped.astype(np.float32) * fidelity + ai * (1 - fidelity)
        fh.add_restored_face(mix.clip(0, 255).astype(np.uint8))
    bg = r.bg_upsampler.enhance(bgr, outscale=r.upscale)[0] if r.bg_upsampler else None
    fh.get_inverse_affine(None)
    out = fh.paste_faces_to_input_image(upsample_img=bg)
    return cv2.cvtColor(out, cv2.COLOR_BGR2RGB), {"faces": len(fh.cropped_faces), "scale": scale,
                                                    "fidelity": fidelity, "full": full}


def _upscale(rgb, models: str, opts: dict):
    import cv2
    import numpy as np

    n = max(1.5, min(8.0, float(opts.get("scale") or 4)))
    anime = bool(opts.get("anime"))
    up = _esrgan(models, anime)
    bgr = cv2.cvtColor(rgb.clip(0, 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
    out = up.enhance(bgr, outscale=n)[0]
    return cv2.cvtColor(out, cv2.COLOR_BGR2RGB), {"scale": n, "anime": anime}


def _rebuild(rgb, models: str, opts: dict):
    import cv2
    import numpy as np

    h, w = rgb.shape[:2]
    ratio = float(opts.get("ratio") or 0) or _true_ratio(rgb)
    # A small, smooth picture looks "padded" to the shrink test; below ~256 px there is
    # too little left to redraw from, so the shortest side never goes under that.
    ratio = min(1.0, max(ratio, 256.0 / max(1, min(h, w))))
    small = rgb
    if ratio < 1.0:
        small = cv2.resize(rgb, (max(1, round(w * ratio)), max(1, round(h * ratio))),
                           interpolation=cv2.INTER_LANCZOS4)
    up = _esrgan(models, bool(opts.get("anime")))
    bgr = cv2.cvtColor(small.clip(0, 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
    out = up.enhance(bgr, outscale=w / float(small.shape[1]))[0]
    out = cv2.cvtColor(out, cv2.COLOR_BGR2RGB)
    if out.shape[:2] != (h, w):
        out = cv2.resize(out, (w, h), interpolation=cv2.INTER_LANCZOS4)
    return out, {"true_ratio": round(ratio, 3)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", required=True, choices=["face", "upscale", "rebuild"])
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--models", required=True)
    ap.add_argument("--options", default="{}")
    args = ap.parse_args()
    started = time.time()
    try:
        import cv2
        import numpy as np
        from PIL import Image

        opts = json.loads(args.options or "{}")
        rgb, alpha = _load(args.input)
        if alpha is not None:
            alpha[alpha < 20] = 0
            rgb = _spread_color(rgb, alpha)
        work = {"face": _face, "upscale": _upscale, "rebuild": _rebuild}[args.task]
        out_rgb, info = work(rgb, args.models, opts)
        oh, ow = out_rgb.shape[:2]
        shift, corr = _report(rgb, out_rgb)
        if alpha is not None:
            a_up = cv2.resize(alpha, (ow, oh), interpolation=cv2.INTER_LANCZOS4)
            result = Image.fromarray(np.dstack([out_rgb, a_up.clip(0, 255)]).astype(np.uint8), "RGBA")
        else:
            result = Image.fromarray(out_rgb.clip(0, 255).astype(np.uint8))
        dpi = int(opts.get("dpi") or 300)
        out = args.output
        if out.lower().endswith((".jpg", ".jpeg")) and result.mode == "RGB":
            result.save(out, dpi=(dpi, dpi), quality=97, subsampling=0)
        else:
            out = os.path.splitext(out)[0] + ".png"
            result.save(out, dpi=(dpi, dpi))
        print(json.dumps({"ok": True, "path": out, "width": ow, "height": oh,
                          "input_width": int(rgb.shape[1]), "input_height": int(rgb.shape[0]),
                          "colour_change_pct": shift, "edge_correlation": corr,
                          "seconds": round(time.time() - started, 1), **info}, ensure_ascii=False))
        return 0
    except Exception as exc:  # noqa: BLE001 - reported, never a fake picture
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"},
                         ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
