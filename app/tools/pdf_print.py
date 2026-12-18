"""PDF work people ask for by name, and printing.

- convert_to_pdf: Word / Excel / PowerPoint through an office suite already on the
  machine - Microsoft Office, then WPS Office (COM, the same export their own 「另存為
  PDF」 uses), then LibreOffice (its command line) - photos (HEIC too) and plain text
  locally. With none of them it says so, and that LibreOffice is free to install,
  instead of producing a poor copy. A program the owner has open is never closed.
- pdf_tools: split, keep some pages, delete pages, rotate, turn pages into pictures
  (pypdf + pypdfium2). Every result is a NEW file beside the source; nothing is
  overwritten.
- print_file: hands the file to Windows' own 「列印」 for its type and reports whether
  a job reached the printer queue.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

from app.files import office_suites, workspace_policy
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.file_work import _denied, free_path
from app.tools.registry import register
from app.tools.results import ToolResult

_WORD, _EXCEL, _SLIDES = office_suites.WORD, office_suites.EXCEL, office_suites.SLIDES
_IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".heic", ".heif"}
_TEXT = {".txt", ".md"}


def _available() -> bool:
    return True


def _heif() -> None:
    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    except Exception:  # noqa: BLE001 - HEIC simply stays unreadable
        pass


def _dest(src: Path, suffix: str, stem: str = "") -> Path:
    from app.files import protected_folders

    return protected_folders.place(free_path(src.parent / f"{stem or src.stem}{suffix}"))


def _text_pdf(src: Path, dest: Path) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    font = "Helvetica"
    for path in (r"C:\Windows\Fonts\msjh.ttc", r"C:\Windows\Fonts\mingliu.ttc"):
        if os.path.exists(path):
            pdfmetrics.registerFont(TTFont("CJK", path, subfontIndex=0))
            font = "CJK"
            break
    c = canvas.Canvas(str(dest), pagesize=A4)
    width, height = A4
    y = height - 50
    for raw in src.read_text(encoding="utf-8", errors="replace").splitlines() or [""]:
        line = raw
        while True:
            chunk, line = line[:38], line[38:]
            if y < 50:
                c.showPage()
                y = height - 50
            c.setFont(font, 12)
            c.drawString(45, y, chunk)
            y -= 18
            if not line:
                break
    c.save()


def _convert(payload: dict) -> ToolResult:
    sources = [Path(str(p)) for p in (payload.get("paths") or [payload.get("path") or ""]) if str(p)]
    if not sources:
        return results.fail("missing_path", "要把哪個檔案轉成 PDF？")
    for p in sources:
        if not workspace_policy.can_read(str(p)):
            return _denied(str(p), "read")
        if not p.is_file():
            return results.fail("file_not_found", f"找不到這個檔案：{p}", data={"path": str(p)})
    first = sources[0]
    ext = first.suffix.lower()
    name = str(payload.get("name") or "").strip()
    dest = _dest(first, ".pdf", Path(name).stem if name else "")
    if not workspace_policy.can_write(str(dest)) and not dest.parent.name == "小言作品":
        return _denied(str(dest), "write")
    if all(p.suffix.lower() in _IMAGES for p in sources):
        from PIL import Image

        _heif()
        pages = [Image.open(p).convert("RGB") for p in sources]
        pages[0].save(dest, "PDF", save_all=True, append_images=pages[1:], resolution=150)
        how = "pictures"
    elif ext in _TEXT:
        _text_pdf(first, dest)
        how = "text"
    elif ext in _WORD | _EXCEL | _SLIDES:
        why, how = office_suites.convert(first, dest, office_suites.PDF)
        if why:
            # The way on is a free program 小言 can install after a yes - said to the
            # model, which asks through app_install's own question.
            can_install = not office_suites.has_libreoffice()
            if why in (office_suites.ASKED, "office_error:password_protected"):
                # Another program would only ask the same: nothing to install.
                return results.fail("document_protected", (
                    "打開這個檔案時，辦公室軟體要人回答問題才肯開（最常見的是檔案有密碼保護），所以還沒轉成 PDF；"
                    "跳出來的視窗我已經關掉。有密碼的話，請先拿掉密碼另存一份再給我。"), data={"path": str(first)})
            if why in office_suites.NOT_INSTALLED:
                msg = ("這台電腦沒有可以照原樣轉檔的程式（Microsoft Office、WPS Office 或 LibreOffice），"
                       "所以這個檔案還沒轉成 PDF。" + office_suites.WAY_ON)
            elif can_install:
                msg = f"這台電腦的 Office 沒辦法把這個檔案存成 PDF（{why}）。" + office_suites.WAY_ON
            else:
                msg = f"這台電腦上的辦公室軟體都沒辦法把這個檔案存成 PDF（{why}）。"
            return results.fail("office_unavailable", msg,
                                data={"path": str(first), "needs_program": "LibreOffice" if can_install else ""})
    else:
        return results.fail("unsupported_type", f"{ext or '這種'} 檔我還不會轉成 PDF。", data={"path": str(first)})
    from pypdf import PdfReader

    pages = len(PdfReader(str(dest)).pages) if dest.exists() else 0
    if not pages:
        return results.fail("verification_failed", "轉檔後讀不到 PDF 內容。", data={"path": str(dest)})
    from app.files import protected_folders

    note = protected_folders.note_for(dest)
    if how in ("WPS", "LibreOffice"):
        note = (f"這是用 {how} 轉的，版面可能和原本的程式裡看到的略有不同" + (f"。{note}" if note else ""))
    return results.ok(f"已轉成 PDF（{pages} 頁）：{dest}" + (f"。{note}" if note else ""),
                      {"local_path": str(dest), "mime_type": "application/pdf", "pages": pages, "via": how},
                      executed=True, verified=True, verification_evidence=[f"pdf_pages:{pages}"])


def _page_list(spec: str, total: int) -> list[int]:
    """「1,3,5-7」 / 「第2到4頁」 / 「最後一頁」 -> zero-based indexes within the document."""
    s = (spec or "").replace("最後一頁", str(total)).replace("到", "-").replace("~", "-").replace("～", "-")
    out: list[int] = []
    for a, b in re.findall(r"(\d+)\s*(?:-\s*(\d+))?", s):
        lo, hi = int(a), int(b or a)
        for n in range(min(lo, hi), max(lo, hi) + 1):
            if 1 <= n <= total and n - 1 not in out:
                out.append(n - 1)
    return out


def _pdf(payload: dict) -> ToolResult:
    from pypdf import PdfReader, PdfWriter

    src = Path(str(payload.get("path") or ""))
    op = str(payload.get("operation") or "")
    if not workspace_policy.can_read(str(src)):
        return _denied(str(src), "read")
    if not src.is_file() or src.suffix.lower() != ".pdf":
        return results.fail("not_a_pdf", f"這不是 PDF 檔：{src}", data={"path": str(src)})
    reader = PdfReader(str(src))
    if reader.is_encrypted:
        return results.fail("pdf_encrypted", f"這個 PDF 有密碼保護，我打不開：{src.name}")
    total = len(reader.pages)
    chosen = _page_list(str(payload.get("pages") or ""), total)
    made: list[str] = []
    if op == "split":
        for i in range(total):
            w = PdfWriter()
            w.add_page(reader.pages[i])
            d = _dest(src, ".pdf", f"{src.stem}_第{i + 1}頁")
            with open(d, "wb") as f:
                w.write(f)
            made.append(str(d))
    elif op in ("keep", "delete", "rotate"):
        if not chosen and op != "rotate":
            return results.fail("missing_pages", f"要哪幾頁？（這個 PDF 共 {total} 頁）")
        w = PdfWriter()
        degrees = int(payload.get("degrees") or 90)
        for i, page in enumerate(reader.pages):
            if op == "keep" and i not in chosen:
                continue
            if op == "delete" and i in chosen:
                continue
            if op == "rotate" and (not chosen or i in chosen):
                page.rotate(degrees)
            w.add_page(page)
        label = {"keep": "節錄", "delete": "刪頁", "rotate": "旋轉"}[op]
        d = _dest(src, ".pdf", f"{src.stem}_{label}")
        with open(d, "wb") as f:
            w.write(f)
        made.append(str(d))
    elif op == "to_images":
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(str(src))
        for i in (chosen or range(min(total, 50))):
            img = doc[i].render(scale=2).to_pil()
            d = _dest(src, ".png", f"{src.stem}_第{i + 1}頁")
            img.save(d)
            made.append(str(d))
        doc.close()
    elif op == "compress":
        # 「PDF 太大傳不出去」: pictures inside are re-encoded smaller (and shrunk past
        # 2000 px), content streams compressed, repeated objects shared.
        from PIL import Image

        w = PdfWriter(clone_from=reader)
        quality = max(20, min(90, int(payload.get("quality") or 60)))
        for page in w.pages:
            try:
                for img in page.images:
                    pic = img.image
                    if pic.mode not in ("RGB", "L"):
                        pic = pic.convert("RGB")
                    if max(pic.size) > 2000:
                        pic.thumbnail((2000, 2000), Image.LANCZOS)
                    img.replace(pic, quality=quality)
            except Exception:  # noqa: BLE001 - a picture that cannot be re-encoded stays as it was
                pass
            try:
                page.compress_content_streams()
            except Exception:  # noqa: BLE001
                pass
        try:
            w.compress_identical_objects(remove_identicals=True, remove_orphans=True)
        except Exception:  # noqa: BLE001
            pass
        d = _dest(src, ".pdf", f"{src.stem}_壓縮")
        with open(d, "wb") as f:
            w.write(f)
        before, after = src.stat().st_size, d.stat().st_size
        if after >= before:
            d.unlink(missing_ok=True)
            return results.ok(f"這個 PDF 已經很精簡了（{before / 1024 / 1024:.1f} MB），再壓也不會變小，原檔不動。",
                              {"before": before, "after": before}, executed=True, verified=True)
        return results.ok(f"已壓縮：{before / 1024 / 1024:.1f} MB → {after / 1024 / 1024:.1f} MB，新檔 {d.name}（存在 {d.parent}）",
                          {"local_path": str(d), "mime_type": "application/pdf", "before": before, "after": after},
                          executed=True, verified=len(PdfReader(str(d)).pages) == total,
                          verification_evidence=["page_count_kept", f"bytes:{before}->{after}"])
    else:
        return results.fail("unknown_operation", "要拆成單頁、只留某幾頁、刪掉某幾頁、旋轉、壓縮，還是轉成圖片？")
    ok = all(Path(m).exists() for m in made)
    head = Path(made[0]).parent if made else src.parent
    return results.ok(f"完成，做出 {len(made)} 個新檔，存在 {head}：" + "、".join(Path(m).name for m in made[:6])
                      + ("…" if len(made) > 6 else ""),
                      {"local_path": made[0] if made else "", "extra_files": made[1:], "files": made,
                       "mime_type": "image/png" if op == "to_images" else "application/pdf"},
                      executed=True, verified=ok, verification_evidence=[f"files_made:{len(made)}"])


def _queue_jobs() -> int:
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "(Get-Printer | ForEach-Object { Get-PrintJob -PrinterName $_.Name } | Measure-Object).Count"],
                             capture_output=True, text=True, timeout=20,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return int((out.stdout or "0").strip() or 0)
    except Exception:  # noqa: BLE001
        return -1


def _print(payload: dict) -> ToolResult:
    src = Path(str(payload.get("path") or ""))
    if not workspace_policy.can_read(str(src)):
        return _denied(str(src), "read")
    if not src.is_file():
        return results.fail("file_not_found", f"找不到這個檔案：{src}", data={"path": str(src)})
    before = _queue_jobs()
    try:
        os.startfile(str(src), "print")          # the type's own 「列印」, to the default printer
    except OSError as e:
        return results.fail("no_print_handler", f"這種檔案在這台電腦沒有可以列印的程式（{e.strerror or e}）。",
                            data={"path": str(src)})
    seen = False
    for _ in range(20):
        time.sleep(1.0)
        now = _queue_jobs()
        if before >= 0 and now > before:
            seen = True
            break
    return ToolResult(success=True, executed=True, verified=seen,
                      summary=(f"已送到印表機：{src.name}" if seen else
                               f"已把「{src.name}」交給 Windows 列印，但沒看到印表機佇列出現工作；"
                               "如果有跳出列印視窗，按「列印」就會印。"),
                      data={"path": str(src), "queued": seen},
                      verification_evidence=["print_job_queued"] if seen else [])


for _spec in (
    ToolSpec(
        name="convert_to_pdf", capability_category="file",
        description="把檔案轉成 PDF（新檔放在原檔旁邊，原檔不動）：Word、Excel、PowerPoint 用這台電腦的 Office"
                    "（沒有就用 WPS 或 LibreOffice）照原樣轉；照片（含 iPhone 的 HEIC，可多張合成一份）、純文字也可以。",
        parameters_schema={"type": "object", "properties": {
            "path": {"type": "string", "description": "要轉的檔案完整路徑"},
            "paths": {"type": "array", "items": {"type": "string"}, "description": "多張照片合成一份 PDF 時用"},
            "name": {"type": "string", "description": "PDF 檔名（選填）"}}},
        handler=_convert, capability=_available,
        payload_mapper=lambda a: {k: a.get(k) for k in ("path", "paths", "name")},
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="pdf_tools", capability_category="file",
        description="處理一個 PDF（另存新檔，原檔不動）：split 拆成每頁一個檔、keep 只留某幾頁、delete 刪掉某幾頁、"
                    "rotate 旋轉（degrees，預設 90；不給頁數就全部）、to_images 每頁轉成圖片、compress 壓縮檔案大小（quality 20-90）。"
                    "pages 例如「1,3,5-7」。"
                    "合併多個 PDF 用 pdf_merge。",
        parameters_schema={"type": "object", "required": ["path", "operation"], "properties": {
            "path": {"type": "string", "description": "PDF 完整路徑"},
            "operation": {"type": "string", "enum": ["split", "keep", "delete", "rotate", "to_images", "compress"]},
            "quality": {"type": "integer", "description": "compress：圖片品質 20-90，越小檔案越小（預設 60）"},
            "pages": {"type": "string", "description": "頁數，例如 1,3,5-7"},
            "degrees": {"type": "integer", "description": "rotate：順時針幾度（90/180/270）"}}},
        handler=_pdf, capability=_available,
        payload_mapper=lambda a: {k: a.get(k) for k in ("path", "operation", "pages", "degrees", "quality")},
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="print_file", capability_category="system",
        description="把一個檔案（PDF、Word、Excel、照片…）送到預設印表機列印。會先請使用者同意。",
        parameters_schema={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "要列印的檔案完整路徑"}}},
        handler=_print, capability=_available, payload_mapper=lambda a: {"path": a.get("path")},
        risk_level="medium", state=STABLE, has_integration_test=True, domain="system",
    ),
):
    register(_spec)
