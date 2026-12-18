"""Photos of e-invoices (電子發票證明聯) into an expense spreadsheet.

`invoice_to_sheet` reads the two QR codes on each photo (app/agent/einvoice.py), checks
the number against the latest winning numbers when asked, and writes one row per
invoice: 日期 / 發票號碼 / 賣方統編 / 品項 / 金額 / 對獎 / 照片. A new workbook by default;
with `path` the rows are added to that workbook after a journaled backup (safety: an
edit - asked first unless 小言 made the file), and an invoice already in it is skipped.
Photos whose codes cannot be read are named, never guessed.
"""

from __future__ import annotations

from pathlib import Path

from app.files import undo_journal, workspace_policy
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

HEADER = ["日期", "發票號碼", "賣方統編", "品項", "金額", "對獎", "照片"]
_PHOTO_SUFFIXES = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".heic", ".heif")
_MAX_PHOTOS = 200


def _available() -> bool:
    try:
        import cv2  # noqa: F401
        import openpyxl  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def decode_codes(path: Path) -> list[tuple[str, tuple[float, float]]]:
    """Every QR code readable on one photo. Receipt codes are small in a phone photo:
    the photo as it is, then enlarged, then sharpened to black and white."""
    import cv2
    import numpy as np
    from PIL import Image, ImageOps

    try:
        if path.suffix.lower() in (".heic", ".heif"):
            from pillow_heif import register_heif_opener

            register_heif_opener()
        with Image.open(path) as im:
            img = cv2.cvtColor(np.array(ImageOps.exif_transpose(im).convert("RGB")), cv2.COLOR_RGB2BGR)
    except Exception:  # noqa: BLE001 - an unreadable picture has no codes
        return []
    detector = cv2.QRCodeDetector()
    found: list[tuple[str, tuple[float, float]]] = []

    seen: set[str] = set()

    def take(picture, scale: float = 1.0) -> None:
        try:
            ok, decoded, points, _ = detector.detectAndDecodeMulti(picture)
            for d, quad in zip(decoded if ok else [], points if ok and points is not None else []):
                if d and d not in seen:
                    seen.add(d)
                    cx, cy = (float(quad[:, 0].mean()) / scale, float(quad[:, 1].mean()) / scale)
                    found.append((d, (cx, cy)))
        except Exception:  # noqa: BLE001
            pass

    take(img)
    if len(found) < 2:
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        scale = 2 if max(gray.shape) < 2600 else 1
        big = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC) if scale > 1 else gray
        take(big, scale)
        if len(found) < 2:
            take(cv2.adaptiveThreshold(big, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 41, 10),
                 scale)
    return found


def _photos(payload: dict) -> tuple[list[Path], ToolResult | None]:
    out: list[Path] = []
    for p in payload.get("photos") or []:
        out.append(Path(str(p)))
    folder = str(payload.get("photos_folder") or "").strip()
    if folder:
        base = Path(folder)
        if not base.is_dir():
            return [], results.fail("not_found", "這個資料夾不存在。", data={"folder": folder})
        out += sorted(p for p in base.iterdir() if p.suffix.lower() in _PHOTO_SUFFIXES)
    if not out:
        return [], results.fail("no_photos", "要讀哪幾張發票照片？給我照片或放照片的資料夾。")
    for p in out:
        if not workspace_policy.can_read(str(p)):
            return [], results.fail("read_path_blocked", f"「{p.name}」在受保護的位置，我不能讀。")
    return out[:_MAX_PHOTOS], None


# The owner's own sheet may name its columns differently.
_COLUMN_NAMES = {"日期": ("日期", "消費日期", "發票日期", "時間"),
                 "發票號碼": ("發票號碼", "發票", "號碼"),
                 "賣方統編": ("賣方統編", "統編", "統一編號", "店家統編"),
                 "品項": ("品項", "品名", "明細", "內容", "項目"),
                 "金額": ("金額", "總金額", "總計", "合計", "花費", "支出"),
                 "對獎": ("對獎", "中獎"),
                 "照片": ("照片", "來源", "檔案")}


def _columns(ws) -> dict[str, int]:
    """Our fields -> the owner's column numbers, by the header row's names."""
    heads = {str(c.value).strip(): c.column for c in ws[1] if c.value not in (None, "")}
    out: dict[str, int] = {}
    for field, names in _COLUMN_NAMES.items():
        col = next((heads[n] for n in names if n in heads), None)
        if col is not None and col not in out.values():
            out[field] = col
    return out


def _lottery(invoices: list[dict]) -> dict[str, str]:
    """number -> what it won, for the invoices whose period has been drawn."""
    from app.agent import einvoice, invoice_lottery

    try:
        periods = invoice_lottery.fetch()
    except Exception:  # noqa: BLE001 - no numbers is said, not raised
        periods = []
    if not periods:
        return {inv["number"]: "沒能對獎（讀不到財政部號碼）" for inv in invoices}
    out = {}
    for inv in invoices:
        label = einvoice.period_label(inv["roc_date"])
        period = next((p for p in periods if label in p.get("period", "")), None)
        if period is None:
            out[inv["number"]] = "還沒開獎或不在最近兩期"
            continue
        r = invoice_lottery.check(inv["number"][2:], period)
        out[inv["number"]] = f"中 {r['prize']} {r['amount']}" if r.get("won") else "沒中"
    return out


def _to_sheet(payload: dict) -> ToolResult:
    from openpyxl import Workbook, load_workbook

    from app.agent import einvoice
    from app.tools import office

    records = [r for r in (payload.get("invoices") or []) if isinstance(r, dict)]
    invoices, unreadable, seen = [], [], set()
    photos: list[Path] = []
    if records:
        # Invoices the model read out of the owner's e-mail (Gmail): each kept only with a
        # real number, date and amount; the rest are named, never guessed into a row.
        for r in records:
            inv = einvoice.from_record(r)
            if inv is None:
                unreadable.append(str(r.get("number") or r.get("source") or "?")[:40])
            elif inv["number"] not in seen:
                seen.add(inv["number"])
                invoices.append({**inv, "photo": inv["source"] or "信件"})
        if not invoices:
            return results.fail("no_invoice_read", "這些資料裡沒有完整的發票（要有發票號碼、日期和金額）："
                                + "、".join(unreadable[:10]), data={"unreadable": unreadable})
    else:
        photos, err = _photos(payload)
        if err:
            return err
    for i, photo in enumerate(photos, 1):
        try:
            from app.agent import progress_bus

            progress_bus.report(f"讀發票 {i}/{len(photos)}")
        except Exception:  # noqa: BLE001
            pass
        found = einvoice.read(decode_codes(photo))
        if not found:
            unreadable.append(photo.name)
        for inv in found:
            if inv["number"] not in seen:
                seen.add(inv["number"])
                invoices.append({**inv, "photo": photo.name})
    if not invoices:
        return results.fail("no_invoice_read",
                            "這些照片裡讀不到電子發票的 QR Code（要拍到證明聯上左右兩個 QR Code，清楚、不反光）："
                            + "、".join(unreadable[:10]), data={"unreadable_photos": unreadable})
    prizes = _lottery(invoices) if payload.get("check_lottery", True) else {}

    target = str(payload.get("path") or "").strip()
    existing: set[str] = set()
    if target:
        path = Path(target)
        if path.suffix.lower() != ".xlsx" or not path.is_file():
            return results.fail("not_an_xlsx", f"找不到這個 Excel 檔：{path}", data={"path": target})
        if not workspace_policy.can_write(str(path)):
            return results.fail("path_not_in_authorized_workspace", "這個位置不在你授權的工作區內，我不能改它。")
        kept_out = office.drawings_in(path)
        if kept_out:
            return results.fail("workbook_has_drawings",
                                f"「{path.name}」裡有{'、'.join(kept_out)}，用我的方式寫進去會把它們弄丟；"
                                "要我另存一份新的發票記帳表嗎？", data={"path": target})
        wb = load_workbook(str(path))
        ws = next((s for s in wb.worksheets if _columns(s).get("發票號碼")), wb.active)
        columns = _columns(ws)
        if not (columns.get("發票號碼") and columns.get("金額")):
            heads = [str(c.value) for c in ws[1] if c.value not in (None, "")]
            return results.fail("columns_do_not_match",
                                f"「{path.name}」的欄位（{'、'.join(heads[:8]) or '沒有標題列'}）沒有發票號碼或金額，"
                                "我不知道發票該放哪一欄；要我另存一份新的發票記帳表嗎？", data={"path": target})
        for field in HEADER:
            if not columns.get(field):
                # A column the owner's sheet lacks is added at its end, under its own name.
                columns[field] = ws.max_column + 1
                office._put(ws, 1, columns[field], field)
        backup = undo_journal.backup_file(path)
        existing = {str(ws.cell(row=r, column=columns["發票號碼"]).value or "")
                    for r in range(2, ws.max_row + 1)}
    else:
        path = office._office_target({"path": payload.get("save_to") or ""}, "發票記帳", "xlsx")
        from app.agent import safety

        if path is None or safety.is_forbidden_path(str(path)):
            return results.fail("path_not_in_authorized_workspace", "那個位置我不能存檔。")
        wb = Workbook()
        ws = wb.active
        ws.title = "發票記帳"
        for c, h in enumerate(HEADER, 1):
            office._put(ws, 1, c, h)
        ws.freeze_panes = "A2"
        columns = {h: c for c, h in enumerate(HEADER, 1)}
        backup = ""
    new = [inv for inv in invoices if inv["number"] not in existing]
    start = ws.max_row + 1
    for offset, inv in enumerate(new):
        row = {"日期": inv["date"], "發票號碼": inv["number"], "賣方統編": inv["seller"],
               "品項": einvoice.items_text(inv["items"]), "金額": inv["total"],
               "對獎": prizes.get(inv["number"], ""), "照片": inv["photo"]}
        for field, v in row.items():
            col = columns[field]
            if field == "賣方統編":
                # A 統編 is an identifier (12345678): kept as text, never a number.
                cell = ws.cell(row=start + offset, column=col, value=str(v))
                cell.number_format = "@"
            else:
                office._put(ws, start + offset, col, v)
    sheet_name = ws.title
    wb.save(str(path))

    check = load_workbook(str(path), read_only=True)
    number_col = columns["發票號碼"] - 1
    numbers = {str(r[number_col]) for r in check[sheet_name].iter_rows(min_row=2, values_only=True)
               if r and len(r) > number_col and r[number_col]}
    check.close()
    verified = all(inv["number"] in numbers for inv in new)
    if target:
        undo_journal.record("edit_document", backups=[(path, backup)], summary=f"加發票到「{path.name}」")
    else:
        undo_journal.record("create", created=[str(path)])

    total = sum(inv["total"] for inv in new)
    summary = (f"讀到 {len(invoices)} 張發票，" + (f"新加 {len(new)} 張，" if target else "")
               + f"合計 {total:,} 元，存在 {office._where(path)}。")
    if len(new) < len(invoices):
        summary += f"{len(invoices) - len(new)} 張已經在表裡，沒有重複加。"
    won = [f"{n}（{p}）" for n, p in prizes.items() if p.startswith("中")]
    if won:
        summary += "中獎：" + "、".join(won) + "。"
    if unreadable and records:
        summary += f"{len(unreadable)} 筆資料不完整沒有記：{'、'.join(unreadable[:6])}。"
    elif unreadable:
        summary += f"{len(unreadable)} 張照片讀不到 QR Code：{'、'.join(unreadable[:6])}（重拍清楚一點再給我）。"
    rows = [{"date": inv["date"], "number": inv["number"], "seller": inv["seller"],
             "items": einvoice.items_text(inv["items"]), "total": inv["total"],
             "lottery": prizes.get(inv["number"], "")} for inv in invoices]
    return results.ok(summary, {"local_path": str(path), "invoices": rows, "added": len(new),
                                "total": total, "unreadable_photos": unreadable},
                      executed=True, verified=verified,
                      verification_evidence=["workbook_reread"] if verified else ["reread_mismatch"])


def _map(args: dict) -> dict:
    return {"photos": args.get("photos") or [], "photos_folder": args.get("photos_folder") or "",
            "path": args.get("path") or "", "save_to": args.get("save_to") or "",
            "check_lottery": args.get("check_lottery", True), "invoices": args.get("invoices") or []}


register(ToolSpec(
    name="invoice_to_sheet", capability_category="file",
    description=("把電子發票照片（證明聯上的兩個 QR Code）讀成記帳表：每張發票一列，日期、發票號碼、"
                 "賣方統編、品項、金額，並用財政部最新中獎號碼對獎。預設存成新的 Excel；給 path 就加到那個"
                 "Excel（已經有的發票不會重複加）。讀不到的照片會列出來。"
                 "信箱裡的電子發票通知信：先用 gmail_read 讀，再把每張的號碼、日期、金額、賣方統編、品項放進 invoices。"),
    parameters_schema={"type": "object", "properties": {
        "photos": {"type": "array", "items": {"type": "string"}, "description": "發票照片的完整路徑"},
        "photos_folder": {"type": "string", "description": "放發票照片的資料夾（裡面的照片都讀）"},
        "path": {"type": "string", "description": "要加進去的既有記帳 Excel（選填）"},
        "save_to": {"type": "string", "description": "新記帳表要存的資料夾或檔名（選填）"},
        "check_lottery": {"type": "boolean", "description": "要不要順便對獎（預設要）"},
        "invoices": {"type": "array", "description": "從信件讀到的發票（不用照片時）", "items": {
            "type": "object", "properties": {
                "number": {"type": "string", "description": "發票號碼，例如 AB12345678"},
                "date": {"type": "string", "description": "開立日期，例如 2026-10-05 或 115/10/05"},
                "total": {"type": "number"}, "seller": {"type": "string", "description": "賣方統編"},
                "items": {"type": "string"}, "source": {"type": "string", "description": "哪封信（主旨）"}}}}}},
    handler=_to_sheet, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="file",
))
