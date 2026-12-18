"""AI background removal that actually ships: ISNet (general use) through onnxruntime.

The old path imported rembg, which was never in the runtime requirements, so every user
got only the solid-colour method - a person against a room came back with the room. rembg
also pulls scipy / scikit-image. onnxruntime is already in every install (the voice
packages bring it), so only the model is needed: ISNet general-use (Apache-2.0, the file
rembg publishes, MIT), downloaded once after the owner says yes. Pre- and post-processing
follow rembg's DIS session: RGB scaled to 1024x1024, divided by its maximum, minus the
ImageNet mean; the output map min-max normalised and resized back as the alpha channel.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from app import paths

MODEL_NAME = "isnet-general-use"
MODEL_URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx"
SOURCE = "github.com/danielgatis/rembg（ISNet，Apache-2.0）"
MODEL_MB = 179
_SIZE = 1024
_MEAN = (0.485, 0.456, 0.406)
_INSTALL: dict = {"thread": None}
_SESSION: dict = {"s": None}
_LOCK = threading.Lock()


def model_path() -> Path:
    return paths.DATA_ROOT / "image_engines" / "cutout" / f"{MODEL_NAME}.onnx"


def _status_path() -> Path:
    return paths.DATA_ROOT / "image_engines" / "cutout" / "status.json"


def runtime_ok() -> bool:
    import importlib.util

    return importlib.util.find_spec("onnxruntime") is not None


def installed() -> bool:
    p = model_path()
    return p.is_file() and p.stat().st_size > MODEL_MB * 1e6 * 0.8


def available() -> bool:
    return runtime_ok() and installed()


def status() -> dict:
    try:
        return json.loads(_status_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"state": "installed" if installed() else "not_installed"}


def _set_status(**values) -> None:
    from app.files import atomic

    _status_path().parent.mkdir(parents=True, exist_ok=True)
    atomic.write_text(_status_path(), json.dumps({**values, "at": time.time()}, ensure_ascii=False))


def _download(url: str, to: Path, progress: Callable[[int, int], None]) -> None:
    from app.files import download

    download.to_file(url, to, progress, expected_bytes=MODEL_MB * 1_000_000)


def install(*, fetch: Optional[Callable[[str, Path, Callable[[int, int], None]], None]] = None) -> dict:
    """Download and check the model (blocking). {ok, reason?}; nothing half-done is kept."""
    if installed():
        _set_status(state="installed")
        return {"ok": True, "already": True}
    target = model_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="cutout_", suffix=".part", dir=str(target.parent))
    os.close(fd)                     # Windows keeps an open file from being replaced or removed
    tmp = Path(name)

    def progress(done: int, total: int) -> None:
        _set_status(state="downloading", done_mb=round(done / 1e6, 1), total_mb=round(total / 1e6, 1))

    try:
        (fetch or _download)(MODEL_URL, tmp, progress)
        size_mb = tmp.stat().st_size / 1e6
        if size_mb < MODEL_MB * 0.8:
            raise ValueError(f"download too small: {size_mb:.0f} MB")
        if runtime_ok() and fetch is None:
            import onnxruntime as ort

            ort.InferenceSession(str(tmp), providers=["CPUExecutionProvider"])   # opens = usable
        tmp.replace(target)
        _set_status(state="installed")
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001 - said in the status
        _set_status(state="failed", reason=f"{type(exc).__name__}: {exc}"[:200])
        return {"ok": False, "reason": type(exc).__name__}
    finally:
        tmp.unlink(missing_ok=True)


def install_in_background() -> bool:
    t = _INSTALL["thread"]
    if t is not None and t.is_alive():
        return False
    _set_status(state="downloading", done_mb=0, total_mb=MODEL_MB)
    t = threading.Thread(target=install, name="cutout-install", daemon=True)
    _INSTALL["thread"] = t
    t.start()
    return True


def _session():
    with _LOCK:
        if _SESSION["s"] is None:
            import onnxruntime as ort

            _SESSION["s"] = ort.InferenceSession(str(model_path()), providers=["CPUExecutionProvider"])
        return _SESSION["s"]


def mask(img):
    """The foreground as an 8-bit mask the size of `img` (a PIL image)."""
    import numpy as np
    from PIL import Image

    rgb = img.convert("RGB")
    small = np.asarray(rgb.resize((_SIZE, _SIZE), Image.LANCZOS), dtype=np.float32)
    small = small / max(float(small.max()), 1e-6)
    x = np.stack([(small[:, :, c] - _MEAN[c]) for c in range(3)])[None].astype(np.float32)
    sess = _session()
    out = sess.run(None, {sess.get_inputs()[0].name: x})[0][:, 0, :, :]
    lo, hi = float(out.min()), float(out.max())
    pred = (out - lo) / max(hi - lo, 1e-6)
    m = Image.fromarray((np.squeeze(pred) * 255).astype("uint8"), mode="L")
    return m.resize(rgb.size, Image.LANCZOS)


def remove(img):
    """`img` with its background made transparent (RGBA)."""
    out = img.convert("RGBA")
    out.putalpha(mask(img))
    return out
