"""File system service — the real handlers behind the file_* tools.

Pure-Python operations (list/read/write/copy/move/rename/info/search) plus a
recycle-bin move implemented via the Win32 shell API (SHFileOperationW with
FOF_ALLOWUNDO) through ctypes — no third-party dependency. Every mutating
operation re-checks the disk afterwards and reports honest evidence.

This module does NOT decide permissions; the executor's safety gate and the
tool handlers (which consult workspace_policy) do. The service assumes a path
that already passed those gates, but still fails safely on real I/O errors.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# Read guards: refuse to slurp huge or binary files into the model.
MAX_READ_BYTES = 200_000
_TEXT_SUFFIXES = {
    ".txt", ".md", ".csv", ".json", ".xml", ".yaml", ".yml", ".ini", ".cfg",
    ".log", ".py", ".js", ".ts", ".html", ".htm", ".css", ".sql", ".bat",
    ".ps1", ".sh", ".toml", ".tsv", ".rst", "",
}


@dataclass
class FileOp:
    ok: bool
    data: dict = field(default_factory=dict)
    error_type: str = ""
    error_message: str = ""
    evidence: list = field(default_factory=list)


def _stat_dict(p: Path) -> dict:
    try:
        st = p.stat()
        return {
            "name": p.name,
            "path": str(p),
            "is_dir": p.is_dir(),
            "size": st.st_size if p.is_file() else None,
            "modified": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        }
    except Exception:  # noqa: BLE001
        return {"name": p.name, "path": str(p), "is_dir": p.is_dir(), "size": None}


def list_dir(path: str, max_entries: int = 500) -> FileOp:
    p = Path(path)
    if not p.exists():
        return FileOp(False, error_type="not_found", error_message="資料夾不存在")
    if not p.is_dir():
        return FileOp(False, error_type="not_a_directory", error_message="這不是資料夾")
    entries = []
    try:
        for child in sorted(p.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower())):
            entries.append(_stat_dict(child))
            if len(entries) >= max_entries:
                break
    except PermissionError:
        return FileOp(False, error_type="permission_denied", error_message="沒有讀取權限")
    return FileOp(True, data={"path": str(p), "entries": entries, "count": len(entries)},
                  evidence=["listed"])


def read_text(path: str, max_bytes: int = MAX_READ_BYTES) -> FileOp:
    """Read a plain-text file, detecting its encoding (see decode_text_bytes)."""
    p = Path(path)
    if not p.exists() or not p.is_file():
        return FileOp(False, error_type="not_found", error_message="檔案不存在")
    if p.suffix.lower() not in _TEXT_SUFFIXES:
        return FileOp(False, error_type="not_text_file",
                      error_message="這不是文字檔，目前只支援讀取純文字內容")
    try:
        size = p.stat().st_size
        if size > max_bytes:
            return FileOp(False, error_type="file_too_large",
                          error_message=f"檔案太大（{size} bytes），請指定較小的檔案")
        text, encoding, certain = decode_text_bytes(p.read_bytes())
    except Exception as e:  # noqa: BLE001
        return FileOp(False, error_type="read_error", error_message=str(e))
    data = {"path": str(p), "content": text, "size": size, "encoding": encoding}
    evidence = ["read", f"encoding:{encoding}"]
    if not certain:
        data["encoding_uncertain"] = True
        data["note"] = ENCODING_UNCERTAIN_NOTE
        evidence.append("encoding_uncertain")
    return FileOp(True, data=data, evidence=evidence)


# ── Text decoding ────────────────────────────────────────────────────────────
# A CSV saved by Excel on zh-TW Windows is cp950 (Big5), not UTF-8. Decoding it as
# UTF-8 with errors="replace" turned every Chinese cell into 「���」 and still
# reported the read as verified. Order: a BOM names the encoding; then strict
# UTF-8; then cp950, with big5hkscs as its superset; then gb18030. Only when
# nothing decodes cleanly is text produced with replacement characters, and it is
# then flagged as uncertain rather than passed off as the file's content.
_FALLBACK_ENCODINGS = ("utf-8", "cp950", "big5hkscs", "gb18030")
ENCODING_UNCERTAIN_NOTE = "無法確定這個檔案的文字編碼，部分文字可能是亂碼，內容不一定可靠。"


def detect_text_encoding(sample: bytes, *, complete: bool = True) -> tuple[str, bool]:
    """(encoding, certain) for `sample`. `complete=False` means the sample is only
    the start of a longer file, so a multi-byte character cut at the end is not a
    decoding failure."""
    import codecs

    boms = ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"),
            (codecs.BOM_UTF16_BE, "utf-16"))
    for bom, enc in boms:
        if sample.startswith(bom):
            try:
                codecs.getincrementaldecoder(enc)("strict").decode(sample, final=complete)
                return enc, True
            except UnicodeDecodeError:
                return enc, False
    for enc in _FALLBACK_ENCODINGS:
        try:
            codecs.getincrementaldecoder(enc)("strict").decode(sample, final=complete)
            return enc, True
        except UnicodeDecodeError:
            continue
    return "utf-8", False


def decode_text_bytes(raw: bytes) -> tuple[str, str, bool]:
    """(text, encoding, certain). `certain` is False when no encoding decoded the
    bytes cleanly and the text holds replacement characters."""
    encoding, certain = detect_text_encoding(raw, complete=True)
    return raw.decode(encoding, errors="replace"), encoding, certain


def _versioned(target: Path) -> Path:
    """Return a non-existing path by appending _1, _2 … (auto-version on collision)."""
    if not target.exists():
        return target
    stem, suffix, parent = target.stem, target.suffix, target.parent
    i = 1
    while True:
        cand = parent / f"{stem}_{i}{suffix}"
        if not cand.exists():
            return cand
        i += 1


def _blocked_by_windows(e: Exception, target: Path) -> bool:
    """Controlled folder access refuses a new file in 文件 / 圖片 / 桌面 as 「not found」
    or 「access denied」 - with the folder plainly there. Measured here: python.exe
    blocked writing 存檔偏好設定.txt into Documents, reported as [Errno 2]."""
    if isinstance(e, PermissionError):
        return True
    return isinstance(e, FileNotFoundError) and target.parent.is_dir()


def _write_error_type(e: Exception, target: Path) -> str:
    return "blocked_by_windows_folder_protection" if _blocked_by_windows(e, target) else "write_error"


def _explain_write_error(e: Exception, target: Path) -> str:
    if _blocked_by_windows(e, target):
        return (f"Windows 擋住了寫入「{target.parent}」（可能是「受控資料夾存取」保護了這個資料夾）。"
                "檔案沒有存進去。可以改存到其他資料夾，或由使用者在 Windows 安全性裡允許小言寫入。")
    return str(e)


def write_text(path: str, content: str, overwrite: bool = False) -> FileOp:
    p = Path(path)
    existed = p.exists()
    target = p
    versioned = False
    if existed and not overwrite:
        target = _versioned(p)       # 覆蓋必須確認 → 預設自動建立新版本
        versioned = True
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content or "", encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        return FileOp(False, error_type=_write_error_type(e, target),
                      error_message=_explain_write_error(e, target))
    from app.files import verification

    ev = verification.verify_written(str(target), len(content or ""))
    if "file_exists" not in ev:
        return FileOp(False, error_type="write_unverified", error_message="寫入後未能確認檔案")
    return FileOp(True, data={"path": str(target), "overwritten": existed and overwrite,
                              "versioned": versioned, "bytes": len((content or "").encode("utf-8"))},
                  evidence=ev)


def make_dir(path: str) -> FileOp:
    p = Path(path)
    try:
        p.mkdir(parents=True, exist_ok=True)
    except Exception as e:  # noqa: BLE001
        return FileOp(False, error_type="mkdir_error", error_message=str(e))
    from app.files import verification

    ev = verification.verify_dir(str(p))
    if not ev:
        return FileOp(False, error_type="mkdir_unverified", error_message="建立後未能確認資料夾")
    return FileOp(True, data={"path": str(p)}, evidence=ev)


def _protected_source(path: str) -> Optional[FileOp]:
    """Last guard before the disk: never move / rename / recycle / copy away a protected
    path or a folder that contains one (the project, its runtime data, their parents).
    The executor's safety gate says the same; this also covers callers that dispatch a
    tool directly."""
    from app.agent import safety  # deferred: safety imports this package lazily too

    if safety.refuses_relocation(path):
        return FileOp(False, error_type="protected_path",
                      error_message="這個位置是受保護的資料（或包含小言自己的程式與資料），我不會搬動、改名或刪除它。")
    return None


def _back_up_replaced(d: Path, overwrite: bool) -> tuple[Optional[str], Optional[FileOp]]:
    """Before an overwrite replaces an existing file, keep a copy in the undo store so
    「復原」 can put it back. The replaced file was otherwise gone for good.
    Returns (backup_path, None), (None, None) when nothing is replaced, or
    (None, failure) when the overwrite must not go ahead."""
    if not (overwrite and d.exists()):
        return None, None
    if d.is_dir():
        return None, FileOp(False, error_type="overwrite_directory_refused",
                            error_message="目的地已經有同名的資料夾，我不會整個覆蓋它；可以換個名稱或放到別的資料夾。")
    from app.files import undo_journal

    try:
        return undo_journal.backup_file(d), None
    except Exception as e:  # noqa: BLE001
        return None, FileOp(False, error_type="backup_failed",
                            error_message=f"覆蓋前沒辦法先備份原本的檔案，所以沒有覆蓋：{e}")


def copy(src: str, dst: str, overwrite: bool = False) -> FileOp:
    s, d = Path(src), Path(dst)
    if not s.exists():
        return FileOp(False, error_type="not_found", error_message="來源不存在")
    blocked = _protected_source(src)
    if blocked:
        return blocked
    if d.is_dir():
        d = d / s.name
    if d.exists() and not overwrite:
        d = _versioned(d)
    backup, refused = _back_up_replaced(d, overwrite)
    if refused:
        return refused
    try:
        if s.is_dir():
            shutil.copytree(s, d, dirs_exist_ok=overwrite)
        else:
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d)
    except Exception as e:  # noqa: BLE001
        return FileOp(False, error_type="copy_error", error_message=str(e))
    from app.files import verification

    ev = verification.verify_copied(str(d))
    if not ev:
        return FileOp(False, error_type="copy_unverified", error_message="複製後未能確認")
    data = {"src": str(s), "dst": str(d)}
    if backup:
        data.update({"replaced": str(d), "replaced_backup": backup})
    return FileOp(True, data=data, evidence=ev)


def move(src: str, dst: str, overwrite: bool = False) -> FileOp:
    s, d = Path(src), Path(dst)
    if not s.exists():
        return FileOp(False, error_type="not_found", error_message="來源不存在")
    blocked = _protected_source(src)
    if blocked:
        return blocked
    if d.is_dir():
        d = d / s.name
    if d.exists() and not overwrite:
        d = _versioned(d)
    backup, refused = _back_up_replaced(d, overwrite)
    if refused:
        return refused
    try:
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(s), str(d))
    except Exception as e:  # noqa: BLE001
        return FileOp(False, error_type="move_error", error_message=str(e))
    from app.files import verification

    ev = verification.verify_moved(str(s), str(d))
    if "destination_exists" not in ev:
        return FileOp(False, error_type="move_unverified", error_message="移動後未能確認")
    data = {"src": str(s), "dst": str(d)}
    if backup:
        data.update({"replaced": str(d), "replaced_backup": backup})
    return FileOp(True, data=data, evidence=ev)


def rename(path: str, new_name: str) -> FileOp:
    p = Path(path)
    if not p.exists():
        return FileOp(False, error_type="not_found", error_message="檔案不存在")
    blocked = _protected_source(path)
    if blocked:
        return blocked
    if "/" in new_name or "\\" in new_name:
        return FileOp(False, error_type="invalid_name",
                      error_message="新名稱不可包含路徑分隔符，請只給檔名")
    d = p.parent / new_name
    if d.exists():
        d = _versioned(d)
    try:
        p.rename(d)
    except Exception as e:  # noqa: BLE001
        return FileOp(False, error_type="rename_error", error_message=str(e))
    from app.files import verification

    ev = verification.verify_moved(str(p), str(d))
    return FileOp(True, data={"src": str(p), "dst": str(d)}, evidence=ev)


def get_info(path: str) -> FileOp:
    p = Path(path)
    if not p.exists():
        return FileOp(False, error_type="not_found", error_message="路徑不存在")
    info = _stat_dict(p)
    info["exists"] = True
    info["writable"] = _is_writable(p)
    if p.is_dir():
        # 「下載資料夾總共佔了多少空間」 came back as the first level only (1.42 GB of
        # files beside 20 folders): a folder's size is everything in it, measured
        # within a time limit and said to be partial when the limit is hit.
        info.update(_folder_size(p))
    return FileOp(True, data=info, evidence=["stat"])


def _folder_size(root: Path, time_budget_s: float = 10.0) -> dict:
    import os
    import time

    started = time.monotonic()
    total, files, partial = 0, 0, False
    by_child: dict[str, int] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ("$RECYCLE.BIN", "System Volume Information")]
        rel = os.path.relpath(dirpath, root)
        child = "" if rel == "." else rel.split(os.sep)[0]
        for name in filenames:
            try:
                size = os.stat(os.path.join(dirpath, name)).st_size
            except OSError:
                continue
            total += size
            files += 1
            if child:
                by_child[child] = by_child.get(child, 0) + size
        if time.monotonic() - started > time_budget_s:
            partial = True
            break
    biggest = sorted(by_child.items(), key=lambda kv: kv[1], reverse=True)[:5]
    return {"total_size": total, "total_size_text": _human_size(total), "file_count": files,
            "size_partial": partial,
            "biggest_subfolders": [{"name": n, "size": v, "size_text": _human_size(v)} for n, v in biggest]}


def _human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def _is_writable(p: Path) -> bool:
    import os

    target = p if p.is_dir() else p.parent
    return os.access(str(target), os.W_OK)


# Directories a person never means when they say 「find my files」, and which are
# where a recursive walk spends nearly all of its time.
_SEARCH_SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv",
    ".pytest_cache", ".mypy_cache", ".cache", "site-packages", "AppData",
    "$RECYCLE.BIN", "System Volume Information",
}
_SEARCH_TIME_BUDGET_S = 8.0
_SEARCH_MAX_SCANNED = 120_000


def search(root: str, query: str, max_results: int = 100, *,
           time_budget_s: float = _SEARCH_TIME_BUDGET_S,
           max_scanned: int = _SEARCH_MAX_SCANNED) -> FileOp:
    """Find files by name, bounded in TIME as well as in hits.

    The hit cap alone was not a bound: a query matching fewer than `max_results`
    files walked the entire tree, which took 181 seconds on a real folder and
    looked to the user like a hang. A cut-short search reports `truncated` so the
    answer can say it only covered part of the tree instead of implying it
    searched everything.
    """
    base = Path(root)
    if not base.exists() or not base.is_dir():
        return FileOp(False, error_type="not_found", error_message="搜尋的起始資料夾不存在")
    q = (query or "").lower()
    if not q:
        return FileOp(False, error_type="empty_query", error_message="請提供搜尋關鍵字")
    hits: list[dict] = []
    scanned = 0
    truncated = False
    deadline = time.monotonic() + max(0.5, float(time_budget_s))
    unreadable = 0

    def _note_error(_exc: OSError) -> None:
        # os.walk swallows scandir errors by default, so a permission-denied subtree
        # was skipped while the result still claimed a complete search.
        nonlocal unreadable
        unreadable += 1

    try:
        for current, dirnames, filenames in os.walk(base, onerror=_note_error):
            skipped = [d for d in dirnames if d in _SEARCH_SKIP_DIRS]
            dirnames[:] = [d for d in dirnames if d not in _SEARCH_SKIP_DIRS]
            if skipped:
                truncated = True
            for name in filenames + dirnames:
                scanned += 1
                if q in name.lower():
                    hits.append(_stat_dict(Path(current) / name))
                # Check the bounds INSIDE the level: one directory holding hundreds
                # of thousands of files would otherwise be walked to the end before
                # the deadline was ever consulted.
                if len(hits) >= max_results or scanned >= max_scanned \
                        or (scanned % 512 == 0 and time.monotonic() > deadline):
                    truncated = True
                    break
            if truncated and (len(hits) >= max_results or scanned >= max_scanned
                              or time.monotonic() > deadline):
                break
    except Exception as e:  # noqa: BLE001
        return FileOp(False, error_type="search_error", error_message=str(e))
    if unreadable:
        truncated = True
    return FileOp(True, data={"root": str(base), "query": query, "matches": hits,
                              "count": len(hits), "scanned": scanned,
                              "unreadable_dirs": unreadable,
                              "truncated": truncated}, evidence=["searched"])


# --- recycle bin (Win32 shell, ctypes; FOF_ALLOWUNDO) ---
def move_to_recycle_bin(path: str) -> FileOp:
    p = Path(path)
    if not p.exists():
        return FileOp(False, error_type="not_found", error_message="檔案不存在")
    if sys.platform != "win32":
        return FileOp(False, error_type="recycle_unsupported",
                      error_message="此平台不支援回收站")
    blocked = _protected_source(path)
    if blocked:
        return blocked
    target = str(p.resolve())
    if not has_recycle_bin(target):
        # A network share, USB stick or card has no Recycle Bin: Windows deletes the
        # file for good while the reply would have said it could be restored.
        return FileOp(False, error_type="no_recycle_bin",
                      error_message="這個位置（網路磁碟、隨身碟或記憶卡）沒有資源回收筒，刪了就救不回來，所以我沒有刪。"
                                    "如果確定不要了，請自己手動刪除。")
    try:
        _shell_recycle(target)
    except Exception as e:  # noqa: BLE001
        return FileOp(False, error_type="recycle_error", error_message=str(e))
    from app.files import verification

    ev = verification.verify_gone(str(p))
    if not ev:
        return FileOp(False, error_type="recycle_unverified",
                      error_message="未能確認檔案已移入回收站")
    return FileOp(True, data={"path": str(p), "recycled": True}, evidence=ev)


_DRIVE_FIXED = 3


def _drive_type(path: str) -> int:
    """GetDriveTypeW of the path's root: 2 removable, 3 fixed, 4 network, 5 CD, 6 RAM."""
    import ctypes

    text = str(path)
    if text.startswith("\\\\"):
        return 4  # a UNC path is a network location
    root = os.path.splitdrive(text)[0]
    if not root:
        return 0
    return int(ctypes.windll.kernel32.GetDriveTypeW(root + "\\"))


def has_recycle_bin(path: str) -> bool:
    """Only a fixed local disk keeps a Recycle Bin for what is deleted from it."""
    try:
        return _drive_type(path) == _DRIVE_FIXED
    except Exception:  # noqa: BLE001 - unknown means we cannot promise it is restorable
        return False


def _shell_recycle(path: str) -> None:
    import ctypes
    from ctypes import wintypes

    FO_DELETE = 0x0003
    FOF_ALLOWUNDO = 0x0040
    FOF_NOCONFIRMATION = 0x0010
    FOF_SILENT = 0x0004
    FOF_NOERRORUI = 0x0400
    # A file too big for the Recycle Bin is otherwise destroyed without a word under
    # FOF_NOCONFIRMATION. This makes Windows ask instead of deleting it for good.
    FOF_WANTNUKEWARNING = 0x4000

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_uint),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    # pFrom must be double-null terminated.
    buf = ctypes.create_unicode_buffer(path + "\0")
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(buf, wintypes.LPCWSTR)
    op.pTo = None
    op.fFlags = (FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
                 | FOF_WANTNUKEWARNING)
    res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if res != 0:
        raise OSError(f"SHFileOperationW failed with code {res}")
    if op.fAnyOperationsAborted:
        raise OSError("刪除被取消了，檔案沒有動")
