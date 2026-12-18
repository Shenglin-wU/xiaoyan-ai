"""The office suites on this computer, asked to save a file in another format.

Two jobs need it: 「轉成 PDF」 (app/tools/pdf_print.py) and reading a file in an old format
(.doc / .xls / .ppt, app/files/document_reader.py), which is first saved as its modern
twin. The suites, in the order they are tried:

- Microsoft Office through COM (the same export its own 「另存新檔」 uses);
- WPS Office, whose automation answers the same calls under its own names;
- LibreOffice through its command line.

A program that is not there, or that is there and cannot, hands over to the next one.

Which program answers is not what its name says. WPS also registers itself under
Microsoft Office's names: the owner's computer has no Microsoft Office, and
「PowerPoint.Application」 there starts WPS's wpp.exe, which reports itself as
「Microsoft PowerPoint 12.0」 (taken for Office 2007 until 2026-11-13). So the program
behind a name is read from the registry (``program_behind``), the result names the
program that did the work, and one program is not asked twice.

A program the owner has open is never closed, hidden, or left with another alert
setting: real PowerPoint hands automation the window that is already open, and the
export used to end with ``Quit()`` - every presentation in it would have gone with it,
unsaved work included. (WPS starts a hidden program of its own for each request:
measured with the owner's spreadsheet open.)
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

PDF = "pdf"
MODERN = "modern"

WORD = {".doc", ".docx", ".docm", ".rtf", ".odt"}
EXCEL = {".xls", ".xlsx", ".xlsm", ".csv", ".ods"}
SLIDES = {".ppt", ".pps", ".pptx", ".pptm", ".ppsx", ".odp"}

MODERN_SUFFIX = {"word": ".docx", "excel": ".xlsx", "slides": ".pptx"}

_SUITES = (
    ("Office", {"word": "Word.Application", "excel": "Excel.Application",
                "slides": "PowerPoint.Application"}),
    ("WPS", {"word": "KWPS.Application", "excel": "KET.Application",
             "slides": "KWPP.Application"}),
)
_SHELF = {"word": "Documents", "excel": "Workbooks", "slides": "Presentations"}
# The number each program's own SaveAs / export takes for the format.
_FORMAT = {"word": {PDF: 17, MODERN: 12},        # wdExportFormatPDF, wdFormatXMLDocument
           "excel": {PDF: 0, MODERN: 51},        # xlTypePDF, xlOpenXMLWorkbook
           "slides": {PDF: 32, MODERN: 24}}      # ppSaveAsPDF, ppSaveAsOpenXMLPresentation
NOT_INSTALLED = ("office_missing", "no_com")
TIMEOUT_S = 180

# What to tell the model when nothing on the computer can do it: a free program 小言 can
# install after the owner's yes (app_install asks).
WAY_ON = ("LibreOffice 是免費的，裝了就可以：先用 app_find 找「LibreOffice」，"
          "再用 app_install 安裝（安裝前會先問主人），裝好後再做一次。")


def kind_of(ext: str) -> str:
    ext = (ext or "").lower()
    return "word" if ext in WORD else "excel" if ext in EXCEL else "slides" if ext in SLIDES else ""


def convert(src: Path, dest: Path, to: str = PDF, *, opened_as: str = "") -> tuple[str, str]:
    """Save `src` as `dest` (a PDF, or its modern format): ("", the program that did it),
    or (why nobody could, "").

    The failure reported is the first one that was not 「not installed」: that program
    was the owner's own, and what it said is the useful part.

    The programs are handed a COPY (same name, in a temporary folder), never the file
    itself: WPS Spreadsheets rewrites four bytes of an .xls it opens read-only (measured: the
    file's own date stays, its bytes do not), and a file the owner has open is locked.
    The copy is the file's contents only (no read-only mark: such a copy could not be
    removed again and stayed in the temp folder for good).

    The result is made inside that temporary folder and moved to `dest` only when the
    program finished in time: a call that timed out went on in its thread and wrote the
    file after the failure had been reported - or removed one another program had made.

    `opened_as` names the copy with another ending (".doc"): an old-format file under a
    modern name is opened by what it is."""
    import shutil
    import tempfile

    if ole_kind(src) == "encrypted":
        # Known from the file itself: no program is started to put its password question
        # on the screen (PowerPoint's Open takes no password to fail on, and a PowerPoint
        # the owner has open would ask inside their own window).
        return PROTECTED, ""
    _sweep_old_work_folders()
    work = Path(tempfile.mkdtemp(prefix="xiaoyan_office_"))
    try:
        copy = work / (src.stem + opened_as if opened_as else src.name)
        made = work / "out" / dest.name
        try:
            shutil.copyfile(src, copy)
            made.parent.mkdir()
        except OSError as e:
            return f"office_error:{e.strerror or 'could_not_copy'}", ""
        why, suite = _com_convert(copy, made, to)
        if why in (ASKED, PROTECTED):
            return why, ""                    # another program would only ask the same
        first_failure = "" if why in NOT_INSTALLED else why
        if why:
            # A folder of its own: a program that timed out may still be in its call, and
            # what it does to ITS result later must not reach this one.
            made = work / "out_libreoffice" / dest.name
            made.parent.mkdir(exist_ok=True)
            why = _libreoffice_convert(copy, made, to)
            suite = "LibreOffice"
            if why and why != "office_missing" and not first_failure:
                first_failure = why
        if why:
            return first_failure or "office_missing", ""
        try:
            shutil.move(str(made), str(dest))
        except OSError as e:
            return f"office_error:{e.strerror or 'could_not_save'}", ""
        return "", suite
    finally:
        _rmtree(work)


def _rmtree(folder: Path) -> None:
    """A work folder is removed, read-only files in it included."""
    import shutil
    import stat

    def writable_then_again(func, path, _exc):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass

    shutil.rmtree(folder, onerror=writable_then_again)


def _sweep_old_work_folders(older_than_s: float = 3600.0) -> None:
    """What a program that hung kept hold of (its copy of the document) is removed the
    next time anything is converted - a copy of the owner's file is not left for good."""
    import tempfile
    import time

    try:
        now = time.time()
        for folder in Path(tempfile.gettempdir()).glob("xiaoyan_office_*"):
            try:
                if folder.is_dir() and now - folder.stat().st_mtime > older_than_s:
                    _rmtree(folder)
            except OSError:
                continue
    except OSError:
        pass


def has_libreoffice() -> bool:
    return bool(soffice())


def soffice() -> str:
    """LibreOffice's own program, where its installer puts it or says it is."""
    import shutil

    found = shutil.which("soffice.exe") or shutil.which("soffice")
    if found:
        return found
    try:
        import winreg

        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\soffice.exe") as k:
                    path = str(winreg.QueryValue(k, None) or "")
                if path and os.path.isfile(path):
                    return path
            except OSError:
                continue
    except ImportError:
        pass
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        path = os.path.join(base or "", "LibreOffice", "program", "soffice.exe")
        if base and os.path.isfile(path):
            return path
    return ""


def _libreoffice_convert(src: Path, dest: Path, to: str) -> str:
    """Through LibreOffice's command line; "" or why it could not.

    It runs with a profile of its own, in a folder of its own: with the owner's
    LibreOffice already open the plain command hands the job to that window and
    returns at once with nothing written."""
    import shutil
    import tempfile

    exe = soffice()
    if not exe:
        return "office_missing"
    wanted = "pdf" if to == PDF else dest.suffix.lstrip(".").lower()
    work = Path(tempfile.mkdtemp(prefix="xiaoyan_office_"))
    try:
        profile = (work / "profile").as_uri()
        out = work / "out"
        out.mkdir()
        code = _run_quiet([exe, f"-env:UserInstallation={profile}", "--headless", "--norestore",
                           "--convert-to", wanted, "--outdir", str(out), str(src)])
        if code is None:
            return "office_timeout"
        if isinstance(code, str):
            return f"office_error:{code}"
        made = [p for p in out.glob("*." + wanted) if _written(p, to)]
        if not made:
            return f"office_error:libreoffice_exit_{code}"
        try:
            shutil.move(str(made[0]), str(dest))
        except OSError as e:
            return f"office_error:{e.strerror or 'could_not_save'}"
        return ""
    finally:
        _rmtree(work)


def _run_quiet(command: list[str], timeout_s: float | None = None):
    """Run a program with no window and nothing read from it: its exit code, None when it
    did not finish in time, or the words of why it could not be started.

    soffice.exe only starts soffice.bin. Waiting on its output with a timeout ended the
    launcher and then went on waiting for the pipes the worker still held (a stand-in
    returned after 12 s with a 2 s limit); nothing is read here, and on a timeout the
    whole tree is ended."""
    quiet = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=quiet)
    except OSError as e:
        return e.strerror or type(e).__name__
    try:
        return proc.wait(timeout_s if timeout_s is not None else TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _end_tree(proc.pid)
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            pass
        return None


def _end_tree(pid: int) -> None:
    try:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(int(pid))], capture_output=True,
                       timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError, ValueError):
        pass


ASKED = "office_error:asked_a_question"
PROTECTED = "office_error:password_protected"

_OLE_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")
_ENCRYPTED_STREAM = "EncryptedPackage".encode("utf-16-le")
_MODERN_NAMES = (".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm", ".ppsx")


def ole_kind(p: Path) -> str:
    """What a file with a MODERN Office name really is: "" a zip as it should be (or not
    one of those names), "encrypted" a password-protected one (Office wraps it in an OLE
    container with an EncryptedPackage stream), "old" an old-format file somebody renamed
    (.doc saved as .docx: also an OLE container, and it was called password-protected)."""
    if p.suffix.lower() not in _MODERN_NAMES:
        return ""
    try:
        with open(p, "rb") as f:
            if f.read(8) != _OLE_MAGIC:
                return ""
            tail = b""
            for _ in range(256):              # the directory is near the start; 64 MB at most
                block = f.read(256 * 1024)
                if not block:
                    break
                if _ENCRYPTED_STREAM in tail + block:
                    return "encrypted"
                tail = block[-len(_ENCRYPTED_STREAM):]
    except OSError:
        return ""
    return "old"
ASKS_AFTER_S = 2.5                            # a window that stays this long is a question


def _com_convert(src: Path, dest: Path, to: str) -> tuple[str, str]:
    """With Office or WPS through COM: ("", the suite) or (why it could not, "").

    The whole conversation with the program runs in its own short thread: COM is
    opened, every object is dropped, and only then COM is closed. Released after
    CoUninitialize (the document object outliving the call), Windows reported a fatal
    RPC error 0x800706be inside the test process (fresh-env run, 2026-10-19).

    A program that ASKS something while it opens the file is ended at once. Measured on
    WPS (2026-11-13): a password-protected .xls / .ppt put a 「密碼」 window on the
    owner's screen (the password given in the call is ignored there), the call waited
    out its three minutes, and the window stayed. While the file is being opened, a
    window shown by the program this call started can only be such a question - a
    conversion that works shows none (watched every quarter second) - so after
    ASKS_AFTER_S the program is ended and the file is reported as one that asks.
    Only during the opening: later, a window may be a file the owner opened in it.

    A call that does not come back for any other reason is given up after TIMEOUT_S, and
    the program it started is ended if it shows nothing."""
    import threading
    import time

    out = {"why": "office_error:no_result", "suite": ""}
    watch = {"started": {}, "opening": False, "stop": False}

    def work() -> None:
        try:
            import comtypes
            import comtypes.client
        except Exception:  # noqa: BLE001
            out["why"] = "no_com"
            return
        comtypes.CoInitialize()
        try:
            out["why"], out["suite"] = _with_a_suite(comtypes.client, src, dest, to, watch=watch)
        finally:
            import gc

            gc.collect()                      # every COM pointer gone before COM closes
            comtypes.CoUninitialize()

    t = threading.Thread(target=work, name="office-convert", daemon=True)
    t.start()
    deadline = time.monotonic() + TIMEOUT_S
    asking_since = None
    while t.is_alive() and time.monotonic() < deadline:
        t.join(0.4)
        if not t.is_alive():
            break
        if watch["opening"] and any(_shows_a_window(pid) for pid in _with_children(dict(watch["started"]))):
            asking_since = asking_since or time.monotonic()
            if time.monotonic() - asking_since >= ASKS_AFTER_S:
                watch["stop"] = True          # the next suite would only ask the same
                _end_started(dict(watch["started"]), only_hidden=False)
                t.join(15)                    # its call fails now that the program is gone
                return ASKED, ""
        else:
            asking_since = None
    if t.is_alive():
        watch["stop"] = True
        _end_started(dict(watch["started"]), only_hidden=True)
        return "office_timeout", ""
    return out["why"], out["suite"]


def _processes() -> dict[int, tuple[str, int]]:
    """Every running process: pid -> (its program file name in lower case, its parent's
    pid). Empty when it cannot be told."""
    found: dict[int, tuple[str, int]] = {}
    try:
        import ctypes
        from ctypes import wintypes

        class Entry(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                        ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        k.Process32FirstW.argtypes = k.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(Entry))
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        snap = k.CreateToolhelp32Snapshot(0x2, 0)          # TH32CS_SNAPPROCESS
        if not snap or snap == wintypes.HANDLE(-1).value:
            return found
        try:
            entry = Entry()
            entry.dwSize = ctypes.sizeof(Entry)
            more = k.Process32FirstW(snap, ctypes.byref(entry))
            while more:
                found[int(entry.th32ProcessID)] = (entry.szExeFile.lower(), int(entry.th32ParentProcessID))
                more = k.Process32NextW(snap, ctypes.byref(entry))
        finally:
            k.CloseHandle(snap)
    except Exception:  # noqa: BLE001 - not Windows, or the snapshot was refused
        return {}
    return found


def _pids(exe_name: str) -> set[int]:
    """The running processes of one program file name (empty when it cannot be told)."""
    name = (exe_name or "").lower()
    return {pid for pid, (exe, _parent) in _processes().items() if exe == name} if name else set()


_COM_LAUNCHER = "svchost.exe"                 # DcomLaunch starts every automation server


def _launched_for_automation(exe_name: str, before: set[int]) -> dict[int, str]:
    """The processes of this program that Windows' own COM launcher started since `before`
    (pid -> program file name).

    「New since CreateObject」 by name alone also counted the same program the owner
    happened to open in that second, and another conversion's - and the watcher ENDS what
    is in this list. A program started for automation is a child of the COM launcher
    (measured on WPS 10.8: wps.exe, parent svchost.exe); one the owner opens is a child
    of Explorer or of the program's own launcher. One whose parent cannot be told is not
    counted: it is then never ended, which is the safe way to be wrong."""
    name = (exe_name or "").lower()
    if not name:
        return {}
    table = _processes()
    return {pid: name for pid, (exe, parent) in table.items()
            if exe == name and pid not in before and table.get(parent, ("", 0))[0] == _COM_LAUNCHER}


def _with_children(started: dict[int, str]) -> set[int]:
    """The programs this call started and every process they started in turn (a suite whose
    registered program is a launcher asks its question from a child)."""
    table = _processes()
    family = {pid for pid, exe in started.items() if table.get(pid, ("", 0))[0] == exe}
    grew = True
    while grew:
        grew = False
        for pid, (_exe, parent) in table.items():
            if parent in family and pid not in family:
                family.add(pid)
                grew = True
    return family


def _end_started(started: dict[int, str], *, only_hidden: bool) -> None:
    """End the programs this call started. Each only while that number still IS that
    program (a process number is handed out again once its process has gone: a suite
    that failed and quit left its number in the list, and minutes later it could be
    anything). `only_hidden`: a window means somebody is looking at it."""
    table = _processes()
    for pid, exe in started.items():
        if table.get(pid, ("", 0))[0] != exe:
            continue
        if only_hidden and _shows_a_window(pid):
            continue
        _end_tree(pid)


def _shows_a_window(pid: int) -> bool:
    """Does this process have a window on screen (one with a title and a width - what a
    person would see)? True when it cannot be told."""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        seen = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def each(hwnd, _):
            if not user32.IsWindowVisible(hwnd):
                return True
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value != pid or not user32.GetWindowTextLengthW(hwnd):
                return True
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            if rect.right - rect.left > 50:
                seen.append(hwnd)
                return False
            return True

        user32.EnumWindows(each, 0)
        return bool(seen)
    except Exception:  # noqa: BLE001
        return True


def _with_a_suite(client, src: Path, dest: Path, to: str = PDF, *,
                  watch: dict | None = None) -> tuple[str, str]:
    """Each suite in turn until one has written the file: ("", its name) or (why not, "").

    The name is the program that really did it. WPS registers itself under Microsoft
    Office's automation names too (measured on the owner's computer, which has no
    Microsoft Office at all: 「Word.Application」 starts wps.exe and calls itself
    「Microsoft PowerPoint 12.0」), so the name asked for says nothing; and a program
    that has already failed is not started a second time under its other name."""
    kind = kind_of(src.suffix)
    if not kind:
        return "office_error:not_an_office_file", ""
    failure = ""
    asked: set[str] = set()
    for label, names in _SUITES:
        progid = names[kind]
        server = program_behind(progid)
        if server and server in asked:
            continue
        if watch is not None and watch.get("stop"):
            break                             # given up on from outside: nobody else is started
        asked.add(server)
        if _is_wps(server):
            label = "WPS"
        why = _one_program(client, progid, kind, src, dest, to, wps=_is_wps(server),
                           exe=os.path.basename(server), watch=watch)
        if not why and _written(dest, to):
            return "", label
        why = why or "office_error:nothing_written"
        _remove(dest)                         # what a failed export left half written
        if why != "office_missing" and not failure:
            failure = why
    return failure or "office_missing", ""


def program_behind(progid: str) -> str:
    """The program file Windows starts for an automation name ("" when it cannot be told)."""
    try:
        import winreg
    except ImportError:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid + "\\CLSID") as k:
            clsid = str(winreg.QueryValue(k, None) or "")
    except OSError:
        return ""
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, f"CLSID\\{clsid}\\LocalServer32",
                                0, winreg.KEY_READ | view) as k:
                command = str(winreg.QueryValue(k, None) or "")
        except OSError:
            continue
        exe = _program_of(command)
        if exe:
            try:
                return os.path.normcase(os.path.realpath(exe))
            except OSError:
                return os.path.normcase(exe)
    return ""


def _program_of(command: str) -> str:
    """The program file of a LocalServer32 command: quoted or not, whatever follows it
    (/Automation, -Embedding, …)."""
    command = (command or "").strip()
    if command.startswith('"'):
        end = command.find('"', 1)
        return command[1:end] if end > 0 else command[1:]
    at = command.lower().find(".exe")
    return command[:at + 4] if at >= 0 else command.split(" ")[0]


def _is_wps(server: str) -> bool:
    name = os.path.basename(server)
    return name in ("wps.exe", "et.exe", "wpp.exe") or "kingsoft" in server


def _written(path: Path, to: str = MODERN) -> bool:
    """The file is there and whole: a PDF export that failed half way leaves a few
    hundred bytes of header (measured with WPS: 350 and 718 bytes, no end mark)."""
    try:
        if not path.is_file() or path.stat().st_size <= 0:
            return False
        if to != PDF:
            return True
        with open(path, "rb") as f:
            f.seek(max(0, path.stat().st_size - 2048))
            return b"%%EOF" in f.read()
    except OSError:
        return False


def _remove(path: Path) -> None:
    """A half-written file is taken away; the program that wrote it may hold it a moment."""
    import time

    for _ in range(5):
        try:
            path.unlink(missing_ok=True)
            return
        except OSError:
            time.sleep(0.3)


def _started_by_us(app, shelf) -> bool:
    """A program automation has only just started shows no window and holds no file.

    Anything else is the owner's: unsure, it is left open - a hidden program left
    running costs memory, a closed one can cost somebody's unsaved work."""
    try:
        return int(shelf.Count) == 0 and not bool(app.Visible)
    except Exception:  # noqa: BLE001
        return False


def _slides_as(shelf, src: Path, dest: Path, code: int, to: str, wps: bool, watch: dict | None = None):
    """A presentation saved in the other format; returns the open deck (closed by the caller).

    Whether the deck is given a window decides whether a PDF comes out. MEASURED on WPS
    Presentation (2026-11-13): without a window it answers a PDF with 「伺服器丟出一個例外」
    and leaves a header-only file; with one it writes the PDF, and the program itself
    stays invisible, so nothing shows. NOT measured (no Microsoft Office on the computer
    this was built on): real PowerPoint is documented to export without a window and to
    refuse a window while it is hidden. So: the way that program is expected to take
    first, the other way once."""
    ways = [False] if to != PDF else ([True, False] if wps else [False, True])
    last: Exception | None = None
    for with_window in ways:
        doc = None
        try:
            with _opening(watch):
                doc = shelf.Open(str(src), True, False, with_window)   # ReadOnly, Untitled, WithWindow
            if doc is None:                   # an open that answered nothing
                last = RuntimeError("could_not_open")
                continue
            doc.SaveAs(str(dest), code)
            if _written(dest, to):
                return doc
            last = RuntimeError("nothing_written")
        except Exception as e:  # noqa: BLE001
            last = e
        _close(doc, "slides")
        _remove(dest)
    raise last or RuntimeError("could_not_open")


def _close(doc, kind: str) -> None:
    """The file this call opened is closed, whatever happened to the export: a program
    told to quit with a file still open stays running (two hidden wpp.exe were left)."""
    if doc is None:
        return
    try:
        if kind == "word":
            doc.Close(0)
        elif kind == "excel":
            doc.Close(False)
        else:
            doc.Close()
    except Exception:  # noqa: BLE001
        pass


class _opening:
    """While the program is opening the file: the watcher outside reads this mark."""

    def __init__(self, watch: dict | None):
        self.watch = watch

    def __enter__(self):
        if self.watch is not None:
            self.watch["opening"] = True

    def __exit__(self, *exc):
        if self.watch is not None:
            self.watch["opening"] = False
        return False


# Given where a password would go, so a protected file fails at once instead of asking on
# a screen nobody sees (DisplayAlerts does not silence that question).
_NO_PASSWORD = "xiaoyan-has-no-password"
_FORCE_DISABLE_MACROS = 3                     # msoAutomationSecurityForceDisable


def _one_program(client, progid: str, kind: str, src: Path, dest: Path, to: str = PDF,
                 *, wps: bool = False, exe: str = "", watch: dict | None = None) -> str:
    """One program opens the file, saves it in the other format, and closes the file.

    The PROGRAM is closed only when this call started it and it is still nobody else's
    when the export ends; a window the owner has open is never hidden or closed here,
    and its settings are put back.

    Macros never run: a program started by automation opens files with every macro
    ENABLED and no question asked (Office's own default for automation), and the copy
    it is handed no longer carries Windows' 「from the internet」 mark. Reading an old
    .doc / .xls somebody sent would have run its Document_Open."""
    app = doc = shelf = None
    ours = False
    alerts = security = None
    mine: dict[int, str] = {}
    code = _FORMAT[kind][to]
    before = _pids(exe) if watch is not None else set()
    try:
        app = client.CreateObject(progid, dynamic=True)
        if watch is not None:
            mine = _launched_for_automation(exe, before)
            watch["started"].update(mine)
        shelf = getattr(app, _SHELF[kind])
        ours = _started_by_us(app, shelf)
        try:
            security = app.AutomationSecurity
            app.AutomationSecurity = _FORCE_DISABLE_MACROS
        except Exception:  # noqa: BLE001 - a program without the setting (WPS without VBA)
            security = None
        if kind != "slides":                  # a question on screen would hold the export
            try:
                alerts = app.DisplayAlerts
                app.DisplayAlerts = False if kind == "excel" else 0
            except Exception:  # noqa: BLE001
                alerts = None
        if kind == "word":
            # FileName, ConfirmConversions, ReadOnly, AddToRecentFiles, PasswordDocument
            with _opening(watch):
                doc = shelf.Open(str(src), False, True, False, _NO_PASSWORD)
            if to == PDF:
                doc.ExportAsFixedFormat(str(dest), code)
            else:
                doc.SaveAs(str(dest), code)
        elif kind == "excel":
            # Filename, UpdateLinks, ReadOnly, Format (2 = commas, only read for text), Password
            with _opening(watch):
                doc = shelf.Open(str(src), 0, True, 2, _NO_PASSWORD)
            if to == PDF:
                doc.ExportAsFixedFormat(code, str(dest))
            else:
                doc.SaveAs(str(dest), code)
        else:
            doc = _slides_as(shelf, src, dest, code, to, wps, watch)
        return ""
    except OSError as e:
        return "office_missing" if "Invalid class string" in str(e) or "-2147221005" in str(e) else f"office_error:{e}"
    except Exception as e:  # noqa: BLE001
        said = str(e).lower()
        if "password" in said or "密碼" in said or "密码" in said:
            return PROTECTED
        if isinstance(e, RuntimeError):       # our own words for what went wrong
            return f"office_error:{e}"
        return f"office_error:{type(e).__name__}"
    finally:
        _close(doc, kind)
        doc = None
        try:
            if app is not None:
                _leave(app, shelf, kind, ours, alerts, security)
        except Exception:  # noqa: BLE001
            pass
        shelf = app = None
        if watch is not None and not watch.get("stop"):
            for pid in mine:                  # this program is done with: not the next one's
                watch["started"].pop(pid, None)


def _leave(app, shelf, kind: str, ours: bool, alerts, security) -> None:
    """The program is quit, or handed back as it was found.

    Whose it is is asked again NOW: while a hidden program we started was exporting,
    a file the owner double-clicked can be handed to it (Office gives it to the instance
    that is running) - it then shows a window, and quitting it would close their file
    without a question. A program still hidden is still ours; a file left open in it
    (an Open that answered without a handle) is closed first, or it stays running."""
    still_ours = False
    if ours:
        try:
            still_ours = not bool(app.Visible)
        except Exception:  # noqa: BLE001
            still_ours = False
    if still_ours:
        try:
            for _ in range(min(int(shelf.Count), 20)):
                _close(shelf.Item(1), kind)
        except Exception:  # noqa: BLE001
            pass
        app.Quit()
        return
    if security is not None:
        try:
            app.AutomationSecurity = security
        except Exception:  # noqa: BLE001
            pass
    if alerts is not None:
        app.DisplayAlerts = alerts
