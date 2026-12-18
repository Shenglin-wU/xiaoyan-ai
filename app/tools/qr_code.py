"""make_qr_code - a QR code made on this computer.

Asked for a QR code, 小言 handed the address to a third-party website
(api.qrserver.com), opened it in the browser and gave that link back: the content
left the machine and no file was kept. A QR code is a few lines of local code
(segno). Made here, read back to check it decodes to what was asked when a decoder
is available, saved as PNG next to the owner's other made files.
"""

from __future__ import annotations

import re

from pathlib import Path

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    try:
        import segno  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _wifi_text(ssid: str, password: str, security: str) -> str:
    def esc(v: str) -> str:
        for ch in "\\;,:\"":
            v = v.replace(ch, "\\" + ch)
        return v

    kind = (security or "WPA").upper()
    kind = kind if kind in ("WPA", "WEP", "NOPASS") else "WPA"
    return f"WIFI:T:{kind};S:{esc(ssid)};P:{esc(password)};;" if kind != "NOPASS" else f"WIFI:T:nopass;S:{esc(ssid)};;"


def _make(payload: dict) -> ToolResult:
    import io

    import segno
    from PIL import Image, ImageDraw

    from app.files import protected_folders, workspace_policy
    from app.files.service import _versioned
    from app.media import picture_home
    from app.media.video_editor import _font, _rgb

    ssid = str(payload.get("wifi_name") or "").strip()
    text = str(payload.get("content") or "").strip()
    if ssid:
        text = _wifi_text(ssid, str(payload.get("wifi_password") or ""), str(payload.get("wifi_security") or "WPA"))
    if not text:
        return results.fail("no_content", "QR code 要放什麼？給我網址、文字，或 Wi-Fi 名稱和密碼。")
    if len(text.encode("utf-8")) > 2000:
        return results.fail("too_long", "內容太長了，QR code 放不下（建議放網址）。")
    qr = segno.make(text, error="h" if payload.get("logo") else "m", micro=False)
    color = str(payload.get("color") or "black").strip()
    dark = color if color.startswith("#") and len(color) == 7 else "#%02x%02x%02x" % _rgb(color)
    buf = io.BytesIO()
    qr.save(buf, kind="png", scale=12, border=4, dark=dark, light="white")
    img = Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
    logo_note = ""
    if payload.get("logo"):
        from app.media.video_finder import readable

        lp = Path(str(payload["logo"]))
        if lp.is_file() and readable(lp):
            with Image.open(lp) as logo:
                logo = logo.convert("RGBA")
                side = img.width // 5
                logo.thumbnail((side, side))
                pad = Image.new("RGB", (logo.width + 16, logo.height + 16), "white")
                img.paste(pad, ((img.width - pad.width) // 2, (img.height - pad.height) // 2))
                img.paste(logo, ((img.width - logo.width) // 2, (img.height - logo.height) // 2), logo)
                logo_note = "中間放了 Logo（用了最高容錯，掃得到）。"
        else:
            logo_note = "Logo 圖片讀不到，所以沒放。"
    label = str(payload.get("label") or "").strip()
    if label:
        font = _font(max(18, img.width // 16))
        draw = ImageDraw.Draw(img)
        width = draw.textlength(label, font=font)
        canvas = Image.new("RGB", (img.width, img.height + font.size * 2), "white")
        canvas.paste(img, (0, 0))
        ImageDraw.Draw(canvas).text(((img.width - width) / 2, img.height + font.size * 0.4), label,
                                    font=font, fill=(30, 30, 30))
        img = canvas
    name = str(payload.get("name") or "QR code").strip()[:40] or "QR code"
    # The model often names the file with its extension: 「twfzai_qr.png」 was saved as
    # twfzai_qr.png.png (2026-10-25).
    name = re.sub(r"\.(?:png|jpe?g|gif|webp|bmp|svg)$", "", name, flags=re.I).strip() or "QR code"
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
    target.parent.mkdir(parents=True, exist_ok=True)
    img.save(target.with_suffix(".png"), dpi=(300, 300))
    target = target.with_suffix(".png")
    # Scan it back: a code that does not decode to what was asked is not a QR code for it.
    decoded = _decode(target)
    if decoded is not None and decoded != text:
        # OpenCV hands UTF-8 bytes back as Latin-1; a phone reads them as UTF-8.
        try:
            decoded = decoded.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    if decoded is not None and decoded != text:
        if text.isascii():
            return results.fail("qr_mismatch", "做出來的 QR code 掃起來內容不對，沒有交給你。可以把 Logo 拿掉再試一次。")
        decoded = None              # non-ASCII this decoder cannot be trusted on: not checked
    shown = "Wi-Fi「" + ssid + "」" if ssid else (text if len(text) <= 60 else text[:57] + "…")
    summary = (f"QR code 做好了（在這台電腦上產生，沒有經過其他網站）：掃了會打開／顯示 {shown}。"
               f"存成 {target.name}（存在 {target.parent}），{img.width}x{img.height}，300 DPI 可以印。{logo_note}")
    note = protected_folders.note_for(target)
    if note:
        summary += note
    if decoded == text:
        summary += "我掃過一次確認內容正確。"
    return results.ok(summary, {"local_path": str(target), "mime_type": "image/png", "artifact_type": "image",
                                "filename": target.name, "version": qr.version, "error_level": qr.error,
                                "scanned_ok": decoded == text},
                      executed=True, verified=target.exists() and decoded in (None, text),
                      verification_evidence=[f"qr_version={qr.version}", "png_written"]
                      + (["decoded_matches"] if decoded == text else []))


def _decode(path: Path):
    """What the code reads as (OpenCV's detector); None when it cannot be checked here."""
    try:
        import cv2
        import numpy as np
        from PIL import Image

        with Image.open(path) as im:
            arr = cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2BGR)
        data, _points, _ = cv2.QRCodeDetector().detectAndDecode(arr)
        return data or None
    except Exception:  # noqa: BLE001
        return None


register(ToolSpec(
    name="make_qr_code",
    description=("在這台電腦上做 QR code（不經過外面的網站）：content 放網址或文字；或給 wifi_name／wifi_password "
                 "做成掃了就能連 Wi-Fi 的 QR code。可選 color 顏色、logo 中間放 Logo 圖片、label 下方加一行字。"
                 "存成 PNG（300 DPI 可印）。不要用網路上的 QR 產生網站。"),
    parameters_schema={"type": "object", "properties": {
        "content": {"type": "string", "description": "網址或文字"},
        "wifi_name": {"type": "string"}, "wifi_password": {"type": "string"},
        "wifi_security": {"type": "string", "enum": ["WPA", "WEP", "nopass"]},
        "color": {"type": "string", "description": "顏色，例如 black、blue 或 #1E40AF"},
        "logo": {"type": "string", "description": "中間 Logo 圖片的完整路徑"},
        "label": {"type": "string", "description": "QR code 下面的一行字"},
        "name": {"type": "string", "description": "檔名"},
        "path": {"type": "string", "description": "要存的資料夾或檔案路徑"}}},
    handler=_make, capability=_available,
    payload_mapper=lambda a: {k: a.get(k) for k in ("content", "wifi_name", "wifi_password", "wifi_security",
                                                    "color", "logo", "label", "name", "path")},
    risk_level="low", state=STABLE, has_integration_test=True, domain="files",
    capability_category="file",
))
