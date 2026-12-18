"""Everyday file work people ask for by name: zip, unzip, merge PDFs, edit a photo,
sort files into month folders.

A sweep of everyday requests found each of these answered with a question or a
timeout: 「幫我把下載資料夾裡的 zip 解壓縮」 listed the archives and stopped,
「幫我把兩個 PDF 合併成一個」 had no way to do it, 「把一張照片變成黑白」 was promised
by a reply with nothing behind it, and 「把下載資料夾的照片按月份整理好」 timed out
planning 118 separate moves. Each is one call now.

Every result is a NEW file or folder next to the source - nothing is overwritten -
and every path goes through the same workspace policy as the other file tools.
"""

from __future__ import annotations

import shutil
import zipfile
from datetime import datetime
from pathlib import Path

from app.files import workspace_policy
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_MAX_UNZIP_BYTES = 4 * 1024 ** 3
_MAX_UNZIP_FILES = 20000
_UTF8_FLAG = 0x800


def _available() -> bool:
    return True


def _denied(path: str, need: str) -> ToolResult:
    reason = workspace_policy.deny_reason(path, need)
    if reason == "path_not_in_authorized_workspace":
        msg = "這個路徑不在你授權的工作區內，我不能存取。請先到「設定」把資料夾加入工作區。"
    elif reason == "read_path_blocked":
        msg = "這個位置是系統或敏感資料夾，為了安全我不能動它。"
    else:
        msg = "這個工作區的權限不允許這個操作。"
    return results.fail(reason or "denied", msg, data={"path": path})


def free_path(path: Path) -> Path:
    """The path itself, or name_1, name_2 ... - never one that already exists."""
    if not path.exists():
        return path
    for i in range(1, 1000):
        candidate = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise FileExistsError(str(path))


def _paths(payload: dict) -> list[Path]:
    raw = payload.get("paths") or []
    if isinstance(raw, str):
        raw = [raw]
    return [Path(str(p)) for p in raw if str(p).strip()]


# ---------------------------------------------------------------- zip / unzip
def _zip(payload: dict) -> ToolResult:
    sources = _paths(payload)
    if not sources:
        return results.fail("missing_paths", "要壓縮哪些檔案或資料夾？")
    for p in sources:
        if not workspace_policy.can_read(str(p)):
            return _denied(str(p), "read")
        if not p.exists():
            return results.fail("path_not_found", f"找不到：{p}", data={"path": str(p)})
    name = str(payload.get("name") or "").strip() or (sources[0].stem if len(sources) == 1 else "壓縮檔")
    dest = free_path(sources[0].parent / f"{Path(name).stem}.zip")
    if not workspace_policy.can_write(str(dest)):
        return _denied(str(dest), "write")
    from app.agent import safety

    count = 0
    left_out: list[str] = []

    def _refused(f: Path) -> bool:
        # Only the top-level paths used to be checked, so zipping a folder packed its
        # .ssh\id_rsa, .env and *.key along with everything else.
        return safety.is_read_blocked(str(f)) or safety.is_forbidden_path(str(f))

    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as archive:
        for p in sources:
            if p.is_dir():
                for f in sorted(p.rglob("*")):
                    if not f.is_file() or f == dest:
                        continue
                    arcname = str(Path(p.name) / f.relative_to(p))
                    if _refused(f):
                        left_out.append(arcname)
                        continue
                    archive.write(f, arcname=arcname)
                    count += 1
            elif _refused(p):
                left_out.append(p.name)
            else:
                archive.write(p, arcname=p.name)
                count += 1
    with zipfile.ZipFile(dest) as check:
        verified = check.testzip() is None and len(check.namelist()) == count
    summary = f"已把 {count} 個檔案壓縮成：{dest}"
    if left_out:
        summary += (f"。有 {len(left_out)} 個是金鑰、密碼設定或系統檔，為了安全沒有放進去："
                    + "、".join(Path(n).name for n in left_out[:5]))
    return results.ok(summary,
                      {"local_path": str(dest), "mime_type": "application/zip", "count": count,
                       "left_out": left_out},
                      executed=True, verified=verified,
                      verification_evidence=["archive_tested"] if verified else ["archive_mismatch"])


def _member_name(info: zipfile.ZipInfo) -> str:
    """A zip made on a Chinese Windows stores names in the code page, not UTF-8,
    and Python reads them as cp437 - 「照片.jpg」 came out as box-drawing characters."""
    if info.flag_bits & _UTF8_FLAG:
        return info.filename
    raw = info.filename.encode("cp437", errors="replace")
    for codec in ("utf-8", "cp950", "gbk"):
        try:
            return raw.decode(codec)
        except UnicodeDecodeError:
            continue
    return info.filename


def _unzip(payload: dict) -> ToolResult:
    src = Path(str(payload.get("path") or ""))
    if not workspace_policy.can_read(str(src)):
        return _denied(str(src), "read")
    if not src.is_file() or not zipfile.is_zipfile(src):
        return results.fail("not_a_zip", f"這不是可以解開的 zip 檔：{src}", data={"path": str(src)})
    dest = free_path(src.with_suffix(""))
    if not workspace_policy.can_write(str(dest)):
        return _denied(str(dest), "write")
    with zipfile.ZipFile(src) as archive:
        infos = archive.infolist()
        files = [i for i in infos if not i.is_dir()]
        if sum(i.file_size for i in files) > _MAX_UNZIP_BYTES or len(files) > _MAX_UNZIP_FILES:
            return results.fail("archive_too_large", "這個壓縮檔解開後太大，我先不解。",
                                data={"files": len(files)})
        root = dest.resolve()
        plan = []
        for info in infos:
            target = (dest / _member_name(info)).resolve()
            # A member named ../../something would land outside the new folder.
            if target != root and root not in target.parents:
                return results.fail("unsafe_archive", "這個壓縮檔裡有檔案會跑到資料夾外面，為了安全我不解。",
                                    data={"member": info.filename})
            plan.append((info, target))
        dest.mkdir(parents=True)
        for info, target in plan:
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, open(target, "wb") as out:
                shutil.copyfileobj(source, out)
    extracted = sum(1 for f in dest.rglob("*") if f.is_file())
    verified = extracted == len(files)
    return results.ok(f"已解壓縮 {extracted} 個檔案到：{dest}",
                      {"path": str(dest), "count": extracted}, executed=True, verified=verified,
                      verification_evidence=["files_extracted"] if verified else ["count_mismatch"])


# ---------------------------------------------------------------- pdf
def _merge_pdf(payload: dict) -> ToolResult:
    from pypdf import PdfReader, PdfWriter

    sources = _paths(payload)
    if len(sources) < 2:
        return results.fail("need_two_pdfs", "合併至少要兩個 PDF，請告訴我是哪幾個。")
    for p in sources:
        if not workspace_policy.can_read(str(p)):
            return _denied(str(p), "read")
        if not p.is_file() or p.suffix.lower() != ".pdf":
            return results.fail("not_a_pdf", f"這不是 PDF 檔：{p}", data={"path": str(p)})
    name = str(payload.get("name") or "").strip() or f"{sources[0].stem}_合併"
    dest = free_path(sources[0].parent / f"{Path(name).stem}.pdf")
    if not workspace_policy.can_write(str(dest)):
        return _denied(str(dest), "write")
    writer = PdfWriter()
    pages = 0
    for p in sources:
        reader = PdfReader(str(p))
        if reader.is_encrypted:
            return results.fail("pdf_encrypted", f"這個 PDF 有密碼保護，我打不開：{p.name}",
                                data={"path": str(p)})
        for page in reader.pages:
            writer.add_page(page)
            pages += 1
    with open(dest, "wb") as out:
        writer.write(out)
    verified = len(PdfReader(str(dest)).pages) == pages
    return results.ok(f"已把 {len(sources)} 個 PDF（共 {pages} 頁）合併成：{dest}",
                      {"local_path": str(dest), "mime_type": "application/pdf", "pages": pages},
                      executed=True, verified=verified,
                      verification_evidence=["page_count_matches"] if verified else ["page_count_mismatch"])


# ---------------------------------------------------------------- image
_IMAGE_OPS = ("grayscale", "resize", "rotate", "compress", "convert")
_FORMATS = {"png": ".png", "jpg": ".jpg", "jpeg": ".jpg", "webp": ".webp"}


def _image_edit(payload: dict) -> ToolResult:
    from PIL import Image, ImageOps

    try:                                       # iPhone photos (.heic) open like any other
        from pillow_heif import register_heif_opener

        register_heif_opener()
    except Exception:  # noqa: BLE001
        pass

    src = Path(str(payload.get("path") or ""))
    op = str(payload.get("operation") or "")
    if op not in _IMAGE_OPS:
        return results.fail("unknown_operation", "要做哪一種處理：黑白、縮放、旋轉、壓縮或轉格式？")
    if not workspace_policy.can_read(str(src)):
        return _denied(str(src), "read")
    if not src.is_file():
        return results.fail("path_not_found", f"找不到這張圖：{src}", data={"path": str(src)})
    with Image.open(src) as opened:
        img = ImageOps.exif_transpose(opened)
        img.load()
    suffix = src.suffix.lower() if src.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp") else ".png"
    quality = 92
    if op == "grayscale":
        out_img, tag = ImageOps.grayscale(img), "黑白"
    elif op == "resize":
        width = int(payload.get("width") or 0)
        percent = float(payload.get("percent") or 0)
        if width <= 0 and percent <= 0:
            return results.fail("missing_size", "要縮放成多寬（像素），或縮成幾成（百分比）？")
        scale = (width / img.width) if width > 0 else percent / 100.0
        size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
        out_img, tag = img.resize(size, Image.LANCZOS), f"{size[0]}x{size[1]}"
    elif op == "rotate":
        degrees = int(payload.get("degrees") or 90) % 360
        out_img, tag = img.rotate(-degrees, expand=True), f"旋轉{degrees}"
    elif op == "compress":
        quality = max(10, min(95, int(payload.get("quality") or 70)))
        out_img, tag, suffix = img, "壓縮", ".jpg"
    else:
        fmt = _FORMATS.get(str(payload.get("format") or "").lower())
        if not fmt:
            return results.fail("missing_format", "要轉成哪種格式：png、jpg 或 webp？")
        out_img, tag, suffix = img, "轉檔", fmt
    dest = free_path(src.with_name(f"{src.stem}_{tag}{suffix}"))
    if not workspace_policy.can_write(str(dest)):
        return _denied(str(dest), "write")
    if suffix in (".jpg", ".jpeg") and out_img.mode not in ("RGB", "L"):
        out_img = out_img.convert("RGB")
    out_img.save(dest, quality=quality) if suffix in (".jpg", ".jpeg", ".webp") else out_img.save(dest)
    with Image.open(dest) as check:
        checks = {"grayscale": check.mode == "L",
                  "resize": op != "resize" or check.size == out_img.size,
                  "rotate": op != "rotate" or check.size == out_img.size}
        verified = checks["resize"] and checks["rotate"] and (op != "grayscale" or checks["grayscale"])
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp", ".bmp": "image/bmp"}.get(suffix, "image/png")
    return results.ok(f"已處理好（{tag}），另存成：{dest}",
                      {"local_path": str(dest), "mime_type": mime, "size_bytes": dest.stat().st_size},
                      executed=True, verified=verified,
                      verification_evidence=["output_image_checked"] if verified else ["output_mismatch"])


# ---------------------------------------------------------------- iPhone photos to JPG
# Owner, 2026-11-15 (from the pain points found online): 「iPhone 照片傳到電腦打不開，報名系統
# 也不收」 - Apple's .heic opens nowhere an ordinary person uploads to. image_edit converts
# one picture at a time; a phone's photos are a folder of them.
_PHOTO_IN = (".heic", ".heif", ".hif")
MAX_PHOTOS = 500
PHOTOS_BUDGET_S = 240.0


def _heic_files(payload: dict) -> list[Path]:
    paths = [Path(str(p)) for p in (payload.get("paths") or []) if str(p).strip()]
    folder = str(payload.get("folder") or "").strip()
    if folder:
        root = Path(folder)
        if root.is_dir():
            walk = root.rglob("*") if payload.get("subfolders") else root.iterdir()
            paths += sorted(p for p in walk if p.is_file() and p.suffix.lower() in _PHOTO_IN)
    out, seen = [], set()
    for p in paths:
        if p.suffix.lower() in _PHOTO_IN and str(p).lower() not in seen:
            seen.add(str(p).lower())
            out.append(p)
    return out[:MAX_PHOTOS]


def _photos_to_jpg(payload: dict) -> ToolResult:
    import time as _time

    from PIL import Image, ImageOps

    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    except Exception:  # noqa: BLE001
        return results.fail("heic_unsupported", "這台電腦缺少讀 iPhone 照片（HEIC）的元件，沒辦法轉。")
    folder = str(payload.get("folder") or "").strip()
    if folder and not workspace_policy.can_read(folder):
        return _denied(folder, "read")
    photos = _heic_files(payload)
    if not photos:
        where = f"「{folder}」裡" if folder else "給的檔案裡"
        return results.fail("no_heic_photos", f"{where}沒有 iPhone 的 HEIC 照片（.heic），不用轉。")
    out_dir = str(payload.get("output_folder") or "").strip()
    quality = max(60, min(95, int(payload.get("quality") or 90)))
    started = _time.monotonic()
    done, failed, skipped = [], [], 0
    for src in photos:
        if _time.monotonic() - started > PHOTOS_BUDGET_S:
            skipped = len(photos) - len(done) - len(failed)
            break
        try:
            from app.agent import cancellation

            if cancellation.active_cancelled():
                skipped = len(photos) - len(done) - len(failed)
                break
        except Exception:  # noqa: BLE001
            pass
        if not workspace_policy.can_read(str(src)):
            failed.append((src.name, "沒有權限讀"))
            continue
        target_dir = Path(out_dir) if out_dir else src.parent
        dest = free_path(target_dir / f"{src.stem}.jpg")
        if not workspace_policy.can_create_new(str(dest)) and not workspace_policy.can_write(str(dest)):
            failed.append((src.name, "那個資料夾不能存"))
            continue
        try:
            with Image.open(src) as opened:
                exif = opened.info.get("exif")       # the date the photo was taken stays with it
                img = ImageOps.exif_transpose(opened).convert("RGB")
            dest.parent.mkdir(parents=True, exist_ok=True)
            img.save(dest, "JPEG", quality=quality, **({"exif": exif} if exif else {}))
            with Image.open(dest) as check:
                if check.size != img.size:
                    raise ValueError("size_mismatch")
            done.append(str(dest))
        except Exception as e:  # noqa: BLE001 - one broken photo never stops the rest
            failed.append((src.name, type(e).__name__))
    if not done:
        return results.fail("convert_failed", "一張都沒轉成：" + "；".join(f"{n}（{w}）" for n, w in failed[:5]))
    where = out_dir or str(Path(done[0]).parent)
    text = f"已把 {len(done)} 張 iPhone 照片轉成 JPG，存在 {where}（原本的 HEIC 照片都還在，沒動）。"
    if failed:
        text += f"有 {len(failed)} 張沒轉成：" + "、".join(n for n, _w in failed[:5]) + "。"
    if skipped:
        text += f"還有 {skipped} 張這次沒時間轉，再說一次「繼續轉」就會接著做。"
    return results.ok(text, {"converted": done, "failed": [n for n, _w in failed], "skipped": skipped,
                             "local_path": done[0] if len(done) == 1 else "",
                             "mime_type": "image/jpeg" if len(done) == 1 else ""},
                      executed=True, verified=True, verification_evidence=[f"jpg_written:{len(done)}"])


# ---------------------------------------------------------------- organize by month
_KINDS = {
    "photos": {".jpg", ".jpeg", ".png", ".heic", ".gif", ".webp", ".bmp", ".tif", ".tiff"},
    "videos": {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".m4v"},
    "documents": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv"},
    "all": set(),
}


def _taken_month(path: Path) -> str:
    """The month a photo was taken (EXIF), else the month the file last changed."""
    if path.suffix.lower() in (".jpg", ".jpeg", ".tif", ".tiff", ".heic", ".webp"):
        try:
            from PIL import Image

            with Image.open(path) as img:
                exif = img.getexif()
                stamp = exif.get_ifd(0x8769).get(36867) or exif.get(306)
            if stamp:
                return datetime.strptime(str(stamp)[:7], "%Y:%m").strftime("%Y-%m")
        except Exception:  # noqa: BLE001 - no readable date falls back to the file's own
            pass
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m")


def _organize(payload: dict) -> ToolResult:
    folder = Path(str(payload.get("folder") or ""))
    kind = str(payload.get("kind") or "photos")
    if not workspace_policy.can_organize(str(folder)):
        return _denied(str(folder), "move")
    if not folder.is_dir():
        return results.fail("folder_not_found", f"找不到這個資料夾：{folder}", data={"folder": str(folder)})
    extensions = _KINDS.get(kind, _KINDS["photos"])
    files = [f for f in sorted(folder.iterdir())
             if f.is_file() and (not extensions or f.suffix.lower() in extensions)]
    if not files:
        return results.ok("這個資料夾裡沒有要整理的檔案。", {"moved": 0, "folders": {}},
                          executed=True, verified=True, verification_evidence=["nothing_to_move"])
    moved: dict[str, int] = {}
    targets = []
    for f in files:
        month = _taken_month(f)
        (folder / month).mkdir(exist_ok=True)
        target = free_path(folder / month / f.name)
        shutil.move(str(f), str(target))
        targets.append((f, target))
        moved[month] = moved.get(month, 0) + 1
    verified = all(t.exists() and not s.exists() for s, t in targets)
    summary = f"已把 {len(targets)} 個檔案依月份分到 {len(moved)} 個資料夾：" + \
        "、".join(f"{m}（{n}）" for m, n in sorted(moved.items()))
    res = results.ok(summary, {"folder": str(folder), "moved": len(targets), "folders": moved,
                               "moves": [[str(s), str(t)] for s, t in targets]},
                     executed=True, verified=verified,
                     verification_evidence=["files_in_month_folders"] if verified else ["move_incomplete"])
    res.private_keys = ["moves"]  # for the undo journal, not for the model
    return res


def _move_many(payload: dict) -> ToolResult:
    """Many files in one call. Sorting a folder by type was twelve file_move calls:
    no question before any of them (the bulk rule counts one call's paths), the step
    budget spent on the moves, and an undo that had to walk them back one by one."""
    from app.agent import safety
    from app.files import service

    pairs = [(str(m.get("src") or ""), str(m.get("dst") or ""))
             for m in payload.get("moves") or [] if isinstance(m, dict)]
    pairs = [(s, d) for s, d in pairs if s and d]
    if not pairs:
        return results.fail("nothing_to_move", "沒有要搬的檔案。")
    done: list[list[str]] = []
    failed: list[dict] = []
    made: list[str] = []
    for src, dst in pairs:
        if any(safety.is_system_path(p) or safety.is_forbidden_path(p) for p in (src, dst)) \
                or safety.is_protected_ancestor(src):
            failed.append({"file": Path(src).name, "why": "受保護的位置"})
            continue
        if not (workspace_policy.can_organize(src) and workspace_policy.can_organize(dst)):
            failed.append({"file": Path(src).name, "why": "不在你授權整理的資料夾內"})
            continue
        parent = Path(dst).parent
        if not parent.exists():
            parent.mkdir(parents=True)
            made.append(str(parent))
        op = service.move(src, dst, False)
        if op.ok:
            done.append([str(op.data.get("src")), str(op.data.get("dst"))])
        else:
            failed.append({"file": Path(src).name, "why": op.error_message or op.error_type})
    if not done:
        return results.fail("nothing_moved", "一個檔案都沒有搬：" + "、".join(
            f"{f['file']}（{f['why']}）" for f in failed[:3]), data={"failed": failed})
    by_folder: dict[str, int] = {}
    for _src, dst in done:
        by_folder[Path(dst).parent.name] = by_folder.get(Path(dst).parent.name, 0) + 1
    summary = f"已搬好 {len(done)} 個檔案：" + "、".join(f"{k}（{n}）" for k, n in by_folder.items())
    if failed:
        summary += "；沒搬的：" + "、".join(f"{f['file']}（{f['why']}）" for f in failed[:5])
    verified = all(Path(d).exists() and not Path(s).exists() for s, d in done)
    return results.ok(summary + "。說「復原」可以全部放回原位。",
                      {"moves": done, "created_dirs": made, "moved": len(done), "failed": failed},
                      executed=True, verified=verified and not failed,
                      verification_evidence=["files_at_destination"] if verified else ["move_incomplete"])


_DUP_MAX_FILES = 5000


def _file_digest(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _duplicates(payload: dict) -> ToolResult:
    """Files with the same content, whatever they are called. Asked 「有沒有重複的檔案」,
    the folder listing searched for the word 檔案 - no tool compared contents."""
    folder = Path(str(payload.get("folder") or ""))
    if not workspace_policy.can_read(str(folder)):
        return _denied(str(folder), "read")
    if not folder.is_dir():
        return results.fail("folder_not_found", f"找不到這個資料夾：{folder}", data={"folder": str(folder)})
    by_size: dict[int, list[Path]] = {}
    scanned = 0
    walker = folder.rglob("*") if payload.get("include_subfolders", True) else folder.iterdir()
    for p in walker:
        if scanned >= _DUP_MAX_FILES:
            break
        try:
            if p.is_file() and not p.name.startswith("."):
                by_size.setdefault(p.stat().st_size, []).append(p)
                scanned += 1
        except OSError:
            continue
    groups: list[list[str]] = []
    wasted = 0
    for size, same_size in by_size.items():
        if len(same_size) < 2 or size == 0:
            continue
        by_hash: dict[str, list[Path]] = {}
        for p in same_size:
            try:
                by_hash.setdefault(_file_digest(p), []).append(p)
            except OSError:
                continue
        for same in by_hash.values():
            if len(same) > 1:
                same.sort(key=lambda q: (len(q.name), q.name))
                groups.append([str(q) for q in same])
                wasted += size * (len(same) - 1)
    if not groups:
        summary = f"檢查了 {scanned} 個檔案，沒有內容完全相同的檔案。"
    else:
        shown = "；".join(" = ".join(Path(q).name for q in g) for g in groups[:5])
        summary = (f"檢查了 {scanned} 個檔案，找到 {len(groups)} 組內容完全相同的檔案：{shown}"
                   f"（多出來的副本共 {_human_size(wasted)}）。沒有刪除任何檔案。")
    return results.ok(summary, {"folder": str(folder), "scanned": scanned, "groups": groups,
                                "wasted_bytes": wasted, "truncated": scanned >= _DUP_MAX_FILES},
                      executed=True, verified=True, verification_evidence=["content_hash_compared"])


def _human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


# ---------------------------------------------------------------- mappers + specs
def _m_paths(args: dict) -> dict:
    return {"paths": args.get("paths") or [], "name": args.get("name") or ""}


def _m_path(args: dict) -> dict:
    return {"path": args.get("path") or ""}


def _m_image(args: dict) -> dict:
    out = {"path": args.get("path") or "", "operation": args.get("operation") or ""}
    for key in ("width", "percent", "degrees", "quality", "format"):
        if args.get(key) not in (None, ""):
            out[key] = args[key]
    return out


def _m_photos(args: dict) -> dict:
    paths = args.get("paths") or []
    if isinstance(paths, str):
        paths = [paths]
    return {"folder": args.get("folder") or "", "paths": list(paths), "output_folder": args.get("output_folder") or "",
            "subfolders": bool(args.get("subfolders")), "quality": args.get("quality") or 90}


def _m_organize(args: dict) -> dict:
    kind = args.get("kind") if args.get("kind") in _KINDS else "photos"
    return {"folder": args.get("folder") or "", "kind": kind}


_PATHS_SCHEMA = {"type": "array", "items": {"type": "string"}, "description": "完整路徑清單"}


def _m_duplicates(args: dict) -> dict:
    return {"folder": args.get("folder") or "",
            "include_subfolders": args.get("include_subfolders") is not False}


def _m_move_many(args: dict) -> dict:
    return {"moves": [m for m in args.get("moves") or [] if isinstance(m, dict)]}


for _spec in (
    ToolSpec(
        name="file_move_many", capability_category="file",
        description="一次搬移多個檔案（例如把資料夾裡的檔案依類型、依專案分到不同子資料夾）。要搬兩個以上的"
                    "檔案時用這個，一次給完整清單，不要一個一個用 file_move。每一筆給來源完整路徑 src 和"
                    "目的地完整路徑 dst（含檔名）；目的地資料夾不存在會自動建立；同名檔案不覆蓋。"
                    "超過 10 個會先請使用者同意。之後說「復原」可以全部放回。",
        parameters_schema={"type": "object", "required": ["moves"], "properties": {
            "moves": {"type": "array", "description": "要搬的檔案清單", "items": {
                "type": "object", "required": ["src", "dst"], "properties": {
                    "src": {"type": "string", "description": "來源完整路徑"},
                    "dst": {"type": "string", "description": "目的地完整路徑（含檔名）"}}}}}},
        handler=_move_many, capability=_available, payload_mapper=_m_move_many,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_find_duplicates", capability_category="file",
        description="找出一個資料夾（含子資料夾）裡內容完全相同的重複檔案，不管檔名是否一樣；只檢查、不刪除。"
                    "使用者問「有沒有重複的檔案」「哪些照片重複了」時用。",
        parameters_schema={"type": "object", "required": ["folder"], "properties": {
            "folder": {"type": "string", "description": "要檢查的資料夾完整路徑"},
            "include_subfolders": {"type": "boolean", "description": "是否連子資料夾一起檢查（預設是）"}}},
        handler=_duplicates, capability=_available, payload_mapper=_m_duplicates,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_zip", capability_category="file",
        description="把檔案或資料夾壓縮成一個 zip（放在第一個檔案旁邊，不覆蓋既有檔案）。",
        parameters_schema={"type": "object", "required": ["paths"], "properties": {
            "paths": _PATHS_SCHEMA,
            "name": {"type": "string", "description": "zip 檔名（可省略）"}}},
        handler=_zip, capability=_available, payload_mapper=_m_paths,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_unzip", capability_category="file",
        description="把一個 zip 解壓縮到旁邊一個同名的新資料夾（不覆蓋任何檔案，中文檔名會正確顯示）。",
        parameters_schema={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "zip 檔完整路徑"}}},
        handler=_unzip, capability=_available, payload_mapper=_m_path,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="pdf_merge", capability_category="file",
        description="把兩個以上的 PDF 依順序合併成一個新的 PDF（原檔不動）。",
        parameters_schema={"type": "object", "required": ["paths"], "properties": {
            "paths": {**_PATHS_SCHEMA, "description": "要合併的 PDF 完整路徑，依順序"},
            "name": {"type": "string", "description": "合併後的檔名（可省略）"}}},
        handler=_merge_pdf, capability=_available, payload_mapper=_m_paths,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="image_edit", capability_category="file",
        description="處理一張照片並另存新檔（原圖不動）：grayscale 變黑白、resize 縮放（width 像素或 "
                    "percent 百分比）、rotate 旋轉（degrees）、compress 壓縮檔案大小（quality 10-95）、"
                    "convert 轉格式（format: png/jpg/webp）。去背景用 remove_background。",
        parameters_schema={"type": "object", "required": ["path", "operation"], "properties": {
            "path": {"type": "string", "description": "照片完整路徑"},
            "operation": {"type": "string", "enum": list(_IMAGE_OPS)},
            "width": {"type": "integer", "description": "resize：新的寬度（像素）"},
            "percent": {"type": "number", "description": "resize：縮成原本的幾 %"},
            "degrees": {"type": "integer", "description": "rotate：順時針旋轉幾度"},
            "quality": {"type": "integer", "description": "compress：品質 10-95，越小檔案越小"},
            "format": {"type": "string", "enum": ["png", "jpg", "webp"]}}},
        handler=_image_edit, capability=_available, payload_mapper=_m_image,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="photos_to_jpg", capability_category="file",
        description=("把 iPhone 的 HEIC 照片（.heic）整批轉成一般都能開的 JPG（原本的照片不動，拍攝日期跟著保留）。"
                     "給 folder（資料夾，subfolders=true 連子資料夾一起）或 paths（幾個檔案）；"
                     "轉好的 JPG 預設存在原本那個資料夾，給 output_folder 就存到那裡。"
                     "使用者說 iPhone 照片在電腦打不開、上傳不了、要轉成 JPG 時用。"),
        parameters_schema={"type": "object", "properties": {
            "folder": {"type": "string", "description": "照片所在的資料夾完整路徑"},
            "paths": {**_PATHS_SCHEMA, "description": "要轉的照片完整路徑（可以只給 folder）"},
            "subfolders": {"type": "boolean", "description": "連子資料夾裡的照片一起轉"},
            "output_folder": {"type": "string", "description": "轉好的 JPG 存到哪個資料夾（可省略）"},
            "quality": {"type": "integer", "description": "JPG 品質 60-95，預設 90"}}},
        handler=_photos_to_jpg, capability=_available, payload_mapper=_m_photos,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_organize_by_date", capability_category="file",
        description="把一個資料夾裡的照片（或影片、文件）依月份分到 2026-09 這樣的子資料夾，一次完成。"
                    "照片用拍攝日期，其他用檔案修改日期。會先請使用者同意，因為會移動很多檔案。",
        parameters_schema={"type": "object", "required": ["folder"], "properties": {
            "folder": {"type": "string", "description": "要整理的資料夾完整路徑"},
            "kind": {"type": "string", "enum": ["photos", "videos", "documents", "all"],
                     "description": "要整理哪一類檔案（預設 photos）"}}},
        handler=_organize, capability=_available, payload_mapper=_m_organize,
        risk_level="medium", state=STABLE, has_integration_test=True, domain="file",
    ),
):
    register(_spec)
