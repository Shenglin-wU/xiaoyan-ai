"""A mosaic over the faces in a finished film, found by Windows' own face detector.

Nothing is downloaded or uploaded: Windows.Media.FaceAnalysis.FaceDetector ships with
Windows 10/11 and runs here, called once through PowerShell for a batch of sampled
frames (the same bridge as the OCR in app/media/ocr.py). The OpenCV build in the main
environment carries no face model, so it is not used for this.

The film is sampled every 0.2 s; a frame between two samples covers the faces of
both, each box widened, so a face that moves between samples stays covered. What the
detector cannot see - a profile, a face far away, one half hidden - is not covered,
and the result says how many frames had faces rather than promising every face.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

_SCRIPT = r"""
param([string]$List, [string]$Out)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) {
    $task = $asTaskGeneric.MakeGenericMethod($type).Invoke($null, @($op))
    $task.Wait(-1) | Out-Null
    $task.Result
}
[Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics, ContentType = WindowsRuntime] | Out-Null
[Windows.Media.FaceAnalysis.FaceDetector, Windows.Media, ContentType = WindowsRuntime] | Out-Null
$detector = Await ([Windows.Media.FaceAnalysis.FaceDetector]::CreateAsync()) ([Windows.Media.FaceAnalysis.FaceDetector])
$found = @()
foreach ($line in (Get-Content -LiteralPath $List -Encoding UTF8)) {
    $path = [string]$line
    if (-not $path) { continue }
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $gray = [Windows.Graphics.Imaging.SoftwareBitmap]::Convert($bitmap, [Windows.Graphics.Imaging.BitmapPixelFormat]::Gray8)
    $faces = Await ($detector.DetectFacesAsync($gray)) ([System.Collections.Generic.IList[Windows.Media.FaceAnalysis.DetectedFace]])
    $boxes = @()
    foreach ($f in $faces) { $b = $f.FaceBox; $boxes += ,@([int]$b.X, [int]$b.Y, [int]$b.Width, [int]$b.Height) }
    $found += ,@($boxes)
    $stream.Dispose()
}
ConvertTo-Json -InputObject @{ frames = $found } -Depth 5 -Compress | Out-File -FilePath $Out -Encoding utf8
"""

SAMPLE_EVERY = 0.2          # seconds between looks
_DETECT_WIDTH = 960         # samples are looked at this wide (small faces need the pixels)


def available() -> bool:
    return os.name == "nt"


def detect(pictures: list, *, timeout: float = 900.0):
    """Face boxes (x, y, w, h) in each picture (PIL images), or None when Windows'
    detector could not be run here."""
    if not available():
        return None
    with tempfile.TemporaryDirectory(prefix="xiaoyan_faces_") as tmp:
        names = []
        for i, im in enumerate(pictures):
            name = Path(tmp) / f"f{i:05d}.png"
            im.convert("L").save(name)
            names.append(str(name))
        listing = Path(tmp) / "list.txt"
        listing.write_text("\n".join(names), encoding="utf-8")
        script = Path(tmp) / "faces.ps1"
        script.write_text(_SCRIPT, encoding="utf-8-sig")
        out = Path(tmp) / "out.json"
        try:
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                            "-List", str(listing), "-Out", str(out)],
                           capture_output=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            data = json.loads(out.read_text(encoding="utf-8-sig"))
        except Exception:  # noqa: BLE001 - no detector is reported, never a fake pass
            return None
    frames = data.get("frames") or []
    if len(pictures) == 1 and frames and isinstance(frames[0], (int, float)):
        frames = [[frames]]                      # one picture, one face: PowerShell unwrapped it
    out_boxes = []
    for entry in frames:
        boxes = entry or []
        if boxes and isinstance(boxes[0], (int, float)):
            boxes = [boxes]                      # a single face arrives unwrapped
        out_boxes.append([tuple(int(v) for v in b[:4]) for b in boxes if len(b) >= 4])
    if len(out_boxes) != len(pictures):
        return None
    return out_boxes


def pixelate(img, box, *, grow: float = 0.3):
    """A mosaic over `box` (x, y, w, h) of an RGB array, widened by `grow`, in place."""
    import numpy as np

    H, W = img.shape[:2]
    x, y, w, h = box
    x0, y0 = max(0, int(x - w * grow)), max(0, int(y - h * grow * 1.2))
    x1, y1 = min(W, int(x + w * (1 + grow))), min(H, int(y + h * (1 + grow)))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return img
    block = max(6, (x1 - x0) // 9)
    region = img[y0:y1, x0:x1]
    hh, ww = region.shape[:2]
    small = region[:hh - hh % block or hh, :ww - ww % block or ww]
    sh, sw = small.shape[0] // block, small.shape[1] // block
    if sh and sw:
        means = small[:sh * block, :sw * block].reshape(sh, block, sw, block, 3).mean(axis=(1, 3))
        region[:sh * block, :sw * block] = np.repeat(np.repeat(means, block, 0), block, 1).astype(np.uint8)
        if sh * block < hh:
            region[sh * block:, :sw * block] = region[sh * block - 1:sh * block, :sw * block]
        if sw * block < ww:
            region[:, sw * block:] = region[:, sw * block - 1:sw * block]
    return img


def blur_faces(src: Path, dst: Path) -> dict:
    """Write `dst`: `src` with a mosaic over the faces found. The sound is copied as
    is. Returns what was found ({"ok", "samples", "with_faces", "faces"})."""
    import av
    import numpy as np
    from PIL import Image

    src, dst = Path(src), Path(dst)
    with av.open(str(src)) as box:
        vin = box.streams.video[0]
        fps = float(vin.average_rate or 30)
        every = max(1, int(round(SAMPLE_EVERY * fps)))
        samples, sample_frames = [], []
        width = None
        for i, frame in enumerate(box.decode(vin)):
            if i % every:
                continue
            im = frame.to_image()
            width = im.width
            scale = min(1.0, _DETECT_WIDTH / im.width)
            if scale < 1.0:
                im = im.resize((int(im.width * scale), int(im.height * scale)), Image.BILINEAR)
            samples.append(im)
            sample_frames.append(i)
    found = detect(samples) if samples else []
    if found is None:
        import shutil

        shutil.copyfile(src, dst)
        return {"ok": False, "reason": "no_detector", "samples": len(samples)}
    scale = (width or _DETECT_WIDTH) / max(1, samples[0].width) if samples else 1.0
    found = [[tuple(int(round(v * scale)) for v in b) for b in boxes] for boxes in found]

    def boxes_at(i: int):
        j = min(len(sample_frames) - 1, i // every)
        near = list(found[j])
        if j + 1 < len(found):
            near += found[j + 1]
        if j > 0 and i % every == 0:
            near += found[j - 1]
        return near

    with av.open(str(src)) as box, av.open(str(dst), "w") as out:
        vin = box.streams.video[0]
        ain = next((s for s in box.streams if s.type == "audio"), None)
        rate = vin.average_rate or Fraction(30)
        vout = out.add_stream("libx264", rate=rate)
        vout.width, vout.height = vin.codec_context.width, vin.codec_context.height
        vout.pix_fmt = "yuv420p"
        vout.options = {"crf": "21", "preset": "veryfast"}
        aout = out.add_stream_from_template(ain) if ain is not None else None
        k = 0
        streams = [s for s in (vin, ain) if s is not None]
        for packet in box.demux(*streams):
            if packet.stream.type == "audio":
                if packet.dts is None:
                    continue
                packet.stream = aout
                out.mux(packet)
                continue
            for frame in packet.decode():
                near = boxes_at(k)
                if near:
                    img = frame.to_ndarray(format="rgb24")
                    for b in near:
                        pixelate(img, b)
                    vf = av.VideoFrame.from_ndarray(np.ascontiguousarray(img), format="rgb24")
                    vf = vf.reformat(format="yuv420p")
                else:
                    vf = frame
                vf.pts = k
                vf.time_base = Fraction(1, 1) / rate
                for p in vout.encode(vf):
                    out.mux(p)
                k += 1
        for p in vout.encode():
            out.mux(p)
    with_faces = sum(1 for boxes in found if boxes)
    return {"ok": True, "samples": len(found), "with_faces": with_faces,
            "faces": max((len(b) for b in found), default=0)}
