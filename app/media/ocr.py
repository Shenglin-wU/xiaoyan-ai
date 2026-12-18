"""Read the text in a picture with Windows' own OCR (no download, nothing uploaded).

Used as a check, not a source: after a poster is made clearer, the words read from
the result are compared with the words read from the original. Sharpening here never
redraws a stroke, so they should match; if they do not, the person is told which
lines differ instead of being promised the text is intact.

Ported from the owner's ocr.ps1: small text is enlarged before recognition, then
the positions are scaled back.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

_SCRIPT = r"""
param([string]$Image, [string]$Out, [double]$Scale = 2.0)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
Add-Type -AssemblyName System.Drawing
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
[Windows.Media.Ocr.OcrEngine, Windows.Media, ContentType = WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime] | Out-Null
$src = [System.Drawing.Image]::FromFile($Image)
$w = [int]($src.Width * $Scale); $h = [int]($src.Height * $Scale)
$big = New-Object System.Drawing.Bitmap $w, $h
$g = [System.Drawing.Graphics]::FromImage($big)
$g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$g.DrawImage($src, 0, 0, $w, $h)
$tmp = [System.IO.Path]::GetTempFileName() + ".png"
$big.Save($tmp, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $big.Dispose(); $src.Dispose()
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($tmp)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language "zh-Hant-TW"))
if ($null -eq $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if ($null -eq $engine) { throw "no_ocr_language" }
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$lines = @()
foreach ($line in $result.Lines) { $lines += $line.Text }
$stream.Dispose()
Remove-Item $tmp -ErrorAction SilentlyContinue
ConvertTo-Json -InputObject @{ lines = $lines } -Depth 3 | Out-File -FilePath $Out -Encoding utf8
"""

# Windows OCR reads a big poster slowly when it is enlarged; past this it is read as is.
_MAX_ENLARGED_PX = 40_000_000


def available() -> bool:
    return os.name == "nt"


# Windows OCR returns a Chinese line with a space between every two characters
# (「你 的 帳 號 暫 時 受 到 限 制」, measured on real screenshots 2026-11-16 and again
# 2026-11-22): it treats each character as a word. Every rule that looks for a phrase in
# what OCR read then misses it - an account warning on a real screen passed unseen because
# of exactly this. The spaces are taken out where OCR reads, once, for every caller.
_CJK_GAP_RE = re.compile(r"(?<=[　-鿿＀-￯])\s+(?=[　-鿿＀-￯])")


def join_cjk(line: str) -> str:
    """A line as it was written: no space between two Chinese (full-width) characters.
    Spaces between Latin words and numbers stay."""
    return _CJK_GAP_RE.sub("", str(line or "")).strip()


def read_lines(path: Path, *, timeout: float = 90.0) -> Optional[list[str]]:
    """The lines of text Windows OCR reads in the picture; None when OCR is not
    available here (not Windows, no OCR language) or it failed."""
    if not available():
        return None
    from PIL import Image

    try:
        with Image.open(path) as im:
            px = im.width * im.height
    except Exception:  # noqa: BLE001
        return None
    scale = 2.0 if px * 4 <= _MAX_ENLARGED_PX else 1.0
    with tempfile.TemporaryDirectory(prefix="xiaoyan_ocr_") as tmp:
        script = Path(tmp) / "ocr.ps1"
        script.write_text(_SCRIPT, encoding="utf-8-sig")
        out = Path(tmp) / "out.json"
        try:
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            str(script), "-Image", str(Path(path).resolve()), "-Out", str(out),
                            "-Scale", str(scale)],
                           capture_output=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            data = json.loads(out.read_text(encoding="utf-8-sig"))
        except Exception:  # noqa: BLE001 - no OCR is a skipped check, never a fake pass
            return None
    lines = data.get("lines") or []
    if isinstance(lines, str):
        lines = [lines]
    return [join_cjk(x) for x in lines if join_cjk(x)]


def _plain(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def compare(before: list[str], after: list[str]) -> dict:
    """How alike the text read from two pictures is, and the lines that differ."""
    a, b = _plain("".join(before)), _plain("".join(after))
    ratio = difflib.SequenceMatcher(None, a, b).ratio() if (a or b) else 1.0
    gone = [ln for ln in before if _plain(ln) and _plain(ln) not in b]
    new = [ln for ln in after if _plain(ln) and _plain(ln) not in a]
    # Each line that reads differently, beside the line it most resembles in the other
    # picture: a blurred original is often what was misread, and only the pair shows it.
    pairs = []
    for ln in gone:
        best = max(after, key=lambda x: difflib.SequenceMatcher(None, _plain(ln), _plain(x)).ratio(),
                   default="")
        pairs.append((_plain(ln), _plain(best)))
    return {"chars_before": len(a), "chars_after": len(b), "similarity": round(ratio, 3),
            "lines_changed": gone[:5], "lines_new": new[:5], "pairs": pairs[:5]}


def has_text(lines: Optional[list[str]], *, min_chars: int = 4) -> bool:
    """Enough words in a picture to call it a text image (poster, DM, slide)."""
    return bool(lines) and len(_plain("".join(lines))) >= min_chars
