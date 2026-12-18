"""One isolated diagnostic of Notepad's Save As on a document that already has a name
(2026-12-03, prepared offline, NOT run - it needs its own explicit owner authorization).

Two live visual runs (dd9b748b, 9705e83f) showed the same contradiction: the requested new path
was in the Save As filename box and read back from it, yet pressing Save - by the tool's posted
OK and by a real mouse click - made Windows ask to replace the ORIGINAL file. What was not
recorded: which control the tool wrote to, the dialog's structure, focus and selection, and
whether a name TYPED like a person types it is taken. This script gathers exactly that.

It is a deterministic test of a UI tool, NOT a test of autonomy: no AI model is asked anything,
and nothing here may ever be counted as evidence of the agent's own ability.

What it does, on a synthetic file in its own folder, with a Notepad it starts itself:
  Each method on its own synthetic file and its own Notepad (closed before the next).
  A  the tool's way: the filename box found as windows_uia.fill_file_dialog finds it, the new
     path put in with WM_SETTEXT and read back, OK pressed by BM_CLICK - recording the control
     chosen, the dialog's child controls, focus and selection, before and after;
  B  a person's way: the same dialog opened again, the new name typed with real keystrokes
     into the focused box (only while that dialog is in front), Enter pressed;
  after each: whether the new file exists, whether a question appeared, its own controls and
  words, and which file it names. A question is answered by its own 「否」 button, found by its
  label as desktop_save_as now does (Esc only when there is none); Yes is never sent.
  The source file is read-only and its hash is checked before and after.

Isolation (the autonomous runner's own rules, reused): five quiet seconds first; the owner's
own keyboard or mouse stops it; only windows of the Notepad it started are touched; pictures
are that dialog's own pixels (PrintWindow), kept locally, never sent anywhere; no browser, no
network, no screenshot of the screen.

    prepare  the run folder, the synthetic file (read-only), plan.json.
    run      needs approval.json with scope SCOPE and state unused.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import importlib.util
import json
import os
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("autonomous_notepad_live", ROOT / "scripts" / "autonomous_notepad_live.py")
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)

SCOPE = "xiaoyan_save_as_dialog_diagnostic"
SOURCE_TEXT = "Save As 診斷用的合成檔案\r\n第二行\r\n"
OUT_A, OUT_B = "診斷_A_送出.txt", "診斷_B_打字.txt"
LIMIT_S = 180
NOTEPAD = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "notepad.exe")

_u = ctypes.WinDLL("user32", use_last_error=True)
_u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_u.GetDlgCtrlID.argtypes = [wintypes.HWND]
_u.GetParent.argtypes = [wintypes.HWND]
_u.GetParent.restype = wintypes.HWND
_u.IsWindowVisible.argtypes = [wintypes.HWND]
_u.IsWindowEnabled.argtypes = [wintypes.HWND]
_u.IsWindow.argtypes = [wintypes.HWND]
_u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u.SendMessageW.restype = ctypes.c_ssize_t
_u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u.GetDlgItem.argtypes = [wintypes.HWND, ctypes.c_int]
_u.GetDlgItem.restype = wintypes.HWND
_u.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
_u.FindWindowExW.restype = wintypes.HWND
_u.GetForegroundWindow.restype = wintypes.HWND
_u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
WM_GETTEXT, WM_GETTEXTLENGTH, EM_GETSEL, BM_CLICK, WM_CLOSE = 0x000D, 0x000E, 0x00B0, 0x00F5, 0x0010


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
                ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]


def _text(hwnd) -> str:
    n = int(_u.SendMessageW(hwnd, WM_GETTEXTLENGTH, 0, 0) or 0)
    if n <= 0:
        buf = ctypes.create_unicode_buffer(512)
        _u.GetWindowTextW(hwnd, buf, 512)
        return buf.value
    buf = ctypes.create_unicode_buffer(min(n, 2000) + 1)
    _u.SendMessageW(hwnd, WM_GETTEXT, len(buf), ctypes.addressof(buf))
    return buf.value


def _cls(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(64)
    _u.GetClassNameW(hwnd, buf, 64)
    return buf.value


def _pid(hwnd) -> int:
    pid = wintypes.DWORD()
    _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def focus_of(hwnd) -> dict:
    """The focused control of the window's thread, and its selection when it is an edit."""
    thread = _u.GetWindowThreadProcessId(hwnd, None)
    info = GUITHREADINFO(ctypes.sizeof(GUITHREADINFO))
    if not ctypes.windll.user32.GetGUIThreadInfo(thread, ctypes.byref(info)) or not info.hwndFocus:
        return {"known": False}
    f = info.hwndFocus
    out = {"known": True, "handle": int(f), "class": _cls(f), "id": int(_u.GetDlgCtrlID(f)), "text": _text(f)[:300]}
    if out["class"] == "Edit":
        start, end = wintypes.DWORD(), wintypes.DWORD()
        _u.SendMessageW(f, EM_GETSEL, ctypes.addressof(start), ctypes.addressof(end))
        out["selection"] = [int(start.value), int(end.value)]
    return out


def tree(hwnd) -> list[dict]:
    """Every child control: handle, class, id, parent class, visible, enabled, text (cut)."""
    rows: list[dict] = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(h, _):
        rows.append({"handle": int(h), "class": _cls(h), "id": int(_u.GetDlgCtrlID(h)),
                     "parent_class": _cls(_u.GetParent(h)), "visible": bool(_u.IsWindowVisible(h)),
                     "enabled": bool(_u.IsWindowEnabled(h)), "text": _text(h)[:200]})
        return len(rows) < 400

    ctypes.windll.user32.EnumChildWindows(hwnd, proc(visit), 0)
    return rows


def box_the_tool_chooses(dialog) -> dict:
    """The filename box exactly as windows_uia.fill_file_dialog chooses it, and which branch."""
    from app.desktop.drivers import windows_uia as win

    combo = _u.GetDlgItem(dialog, win._FILE_NAME_COMBO)
    if combo:
        inner = _u.FindWindowExW(combo, None, "ComboBox", None)
        edit = _u.FindWindowExW(inner or combo, None, "Edit", None)
        if edit:
            return {"branch": "id 1148 (cmb13)", "handle": int(edit), "visible": bool(_u.IsWindowVisible(edit))}
    edit = _u.GetDlgItem(dialog, win._FILE_NAME_EDIT)
    if edit:
        return {"branch": "id 1152 (edt1)", "handle": int(edit), "visible": bool(_u.IsWindowVisible(edit))}
    edit = win._save_dialog_name_box(dialog)
    if edit:
        return {"branch": "Edit 1001 under ComboBox", "handle": int(edit), "visible": bool(_u.IsWindowVisible(edit))}
    return {"branch": "none", "handle": 0}


def new_dialogs(pid: int, known: set) -> list[int]:
    found = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(h, _):
        if _cls(h) == "#32770" and _u.IsWindowVisible(h) and _pid(h) == pid and int(h) not in known:
            found.append(int(h))
        return True

    ctypes.windll.user32.EnumWindows(proc(visit), 0)
    return found


def picture(hwnd, path: Path) -> str:
    try:
        from app.visual_bench import capture

        capture.make_dpi_aware()
        capture.grab(int(hwnd)).save(path)
        return path.name
    except Exception as exc:  # noqa: BLE001
        return f"not captured: {type(exc).__name__}"


# ---- prepare / run ------------------------------------------------------------------------------
# Each method has its OWN synthetic source and its OWN Notepad, closed before the next method
# starts: in bdc3ee12 method B never got a dialog, because method A's replace question (a task
# dialog) was still open in the same Notepad.
SOURCES = {"A": "診斷_A_原始.txt", "B": "診斷_B_原始.txt"}
OUTPUTS = {"A": OUT_A, "B": OUT_B}


def prepare(run_dir: Path) -> int:
    run_dir.mkdir(parents=True, exist_ok=False)
    test_dir = run_dir / "test_files"
    test_dir.mkdir()
    sources = {}
    for tag, name in SOURCES.items():
        src = test_dir / name
        src.write_bytes(SOURCE_TEXT.encode("utf-8"))
        os.chmod(src, 0o444)
        sources[tag] = {"path": str(src), "sha256": hashlib.sha256(src.read_bytes()).hexdigest()}
    plan = {"scope": SCOPE, "sources": sources, "outputs": {t: str(test_dir / n) for t, n in OUTPUTS.items()},
            "notepad": NOTEPAD, "ai_models_used": 0, "limit_s": LIMIT_S}
    base._write(run_dir / "plan.json", plan)
    print(json.dumps(plan, ensure_ascii=False, indent=1))
    return 0


def run(run_dir: Path, only: str = "AB") -> int:  # noqa: C901 - one linear procedure, written out
    approval_file = run_dir / "approval.json"
    approval = json.loads(approval_file.read_text(encoding="utf-8")) if approval_file.is_file() else {}
    if approval.get("scope") != SCOPE or approval.get("state") != "unused":
        print("refused: no unused approval for " + SCOPE)
        return 2
    variants = [t for t in "AB" if t in str(approval.get("only") or only).upper()]
    approval.update(state="used", used_at=time.time())
    base._write(approval_file, approval)
    base._use_run_data(run_dir)
    test_dir = run_dir / "test_files"
    rec: dict = {"scope": SCOPE, "events": [], "variants": {}, "only": "".join(variants), "notepad_pids": {}}
    sources = {t: test_dir / SOURCES[t] for t in variants}
    before_sha = {t: hashlib.sha256(p.read_bytes()).hexdigest() for t, p in sources.items() if p.is_file()}
    if (len(before_sha) != len(variants) or any(os.access(p, os.W_OK) for p in sources.values())
            or any((test_dir / OUTPUTS[t]).exists() for t in variants)):
        rec["not_started"] = "source_missing_or_writable_or_outputs_present"
        base._write(run_dir / "record.json", rec)
        return 3
    if not base._quiet_for(base.QUIET_S):
        rec["not_started"] = "owner_input_did_not_stop_or_idle_unknown"
        base._write(run_dir / "record.json", rec)
        return 3
    stopped = {"why": ""}
    watch = base.OwnerInputWatch(lambda what: stopped.update(why=stopped["why"] or "owner_input:" + what))
    if not watch.start():
        rec["not_started"] = "owner_input_watch_unavailable"
        base._write(run_dir / "record.json", rec)
        return 3
    started = time.time()
    base._write(run_dir / "run.json", {"started": started, "test_dir": str(test_dir), "pid": os.getpid(),
                                       "notepad_pids": {}})
    from app.desktop.drivers import keyboard
    from app.desktop.drivers import windows_uia as win
    from app.tools import desktop_save

    def stop_now() -> bool:
        return bool(stopped["why"]) or time.time() - started > LIMIT_S

    def main_window(pid: int) -> int:
        for _ in range(50):
            for w in win.list_windows():
                if int(w.get("process_id") or 0) == pid and w.get("class_name") == "Notepad":
                    return int(w["window_handle"])
            time.sleep(0.2)
        return 0

    def open_save_as(pid: int, hwnd: int, tag: str) -> int:
        """Ctrl+Shift+S with the test's Notepad in front; the dialog it shows."""
        leftover = new_dialogs(pid, set())
        if leftover:
            rec["events"].append({"at": time.time(), "event": "a_dialog_was_already_open", "variant": tag,
                                  "titles": [_text(h) for h in leftover]})
            return 0
        win.focus(str(hwnd))
        time.sleep(0.3)
        if int(_u.GetForegroundWindow() or 0) != hwnd or stop_now():
            rec["events"].append({"at": time.time(), "event": "not_in_front_before_keys", "variant": tag})
            return 0
        keyboard.press_key("ctrl+shift+s")
        for _ in range(25):
            found = new_dialogs(pid, set())
            if found:
                return found[0]
            time.sleep(0.2)
        return 0

    def answer_no(question: int) -> dict:
        """The question's own 「否」, found by its label (desktop_save's way); Esc only when no
        such button is found. Yes is never sent."""
        pressed = desktop_save._press(str(question), desktop_save._IDNO, desktop_save._NO_LABEL)
        how = "no_button_by_label" if pressed else ""
        if not pressed and int(_u.GetForegroundWindow() or 0) == question and not stop_now():
            keyboard.press_key("escape")
            how = "escape"
        for _ in range(12):
            if not (_u.IsWindow(question) and _u.IsWindowVisible(question)):
                return {"how": how, "question_closed": True}
            time.sleep(0.25)
        return {"how": how, "question_closed": False}

    def after_submit(pid: int, dialog: int, out: Path, tag: str) -> dict:
        seen: dict = {"output_exists": False, "question": None}
        for _ in range(20):
            if out.exists():
                seen["output_exists"] = True
                break
            q = [h for h in new_dialogs(pid, {dialog}) if h != dialog]
            if q:
                h = q[0]
                seen["question"] = {"handle": h, "title": _text(h), "class": _cls(h),
                                    "owner": list(win.window_owner(h)), "controls": tree(h),
                                    "picture": picture(h, run_dir / f"{tag}_question.png")}
                seen["answer"] = answer_no(h)
                break
            time.sleep(0.25)
        seen["save_dialog_open_after"] = bool(_u.IsWindow(dialog) and _u.IsWindowVisible(dialog))
        if seen["save_dialog_open_after"]:
            seen["box_after"] = _text(box_the_tool_chooses(dialog)["handle"] or 0)
            seen["cancelled"] = desktop_save._cancel(str(dialog))
        return seen

    def close_notepad(proc) -> dict:
        for w in win.list_windows():
            if int(w.get("process_id") or 0) == proc.pid:
                _u.PostMessageW(int(w["window_handle"]), WM_CLOSE, 0, 0)
        try:
            proc.wait(timeout=8)
            return {"closed": True}
        except subprocess.TimeoutExpired:
            proc.kill()                                       # only the Notepad this run started
            return {"closed": False, "killed": True}

    try:
        for tag in variants:
            if stop_now():
                break
            out, v = test_dir / OUTPUTS[tag], {}
            proc = subprocess.Popen([NOTEPAD, str(sources[tag])])
            rec["notepad_pids"][tag] = proc.pid
            base._write(run_dir / "run.json", {"started": started, "test_dir": str(test_dir), "pid": os.getpid(),
                                               "notepad_pids": rec["notepad_pids"]})
            try:
                hwnd = main_window(proc.pid)
                v["main_window"] = {"handle": hwnd, "title": _text(hwnd) if hwnd else ""}
                dialog = open_save_as(proc.pid, hwnd, tag) if hwnd else 0
                if not dialog:
                    v["dialog"] = None
                    continue
                box = box_the_tool_chooses(dialog)
                v.update(dialog={"handle": dialog, "title": _text(dialog), "class": _cls(dialog),
                                 "owner": list(win.window_owner(dialog)),
                                 "owned_by_main": win.window_owner(dialog)[1] == hwnd},
                         box_the_tool_chooses=box, controls_before=tree(dialog), focus_before=focus_of(dialog),
                         box_text_before=_text(box["handle"]) if box["handle"] else "",
                         picture_before=picture(dialog, run_dir / f"{tag}_dialog_before.png"))
                if tag == "A":
                    buf = ctypes.create_unicode_buffer(str(out))
                    _u.SendMessageW(box["handle"], 0x000C, 0, ctypes.addressof(buf))      # WM_SETTEXT, as the tool
                    v["read_back"] = _text(box["handle"])
                    v["focus_after_text"] = focus_of(dialog)
                    v["picture_after_text"] = picture(dialog, run_dir / "A_dialog_after_text.png")
                    ok = _u.GetDlgItem(dialog, 1)
                    if ok and not stop_now():
                        _u.PostMessageW(ok, BM_CLICK, 0, 0)                               # OK, as the tool
                else:
                    focus = focus_of(dialog)
                    v["focus_before_typing"] = focus
                    if (int(_u.GetForegroundWindow() or 0) == dialog and focus.get("class") == "Edit"
                            and focus.get("handle") == box["handle"] and not stop_now()):
                        keyboard.press_key("ctrl+a")
                        keyboard.send_text(str(out), window=dialog)                       # typed, like a person
                        v["typed_into"] = focus_of(dialog)
                        v["read_back"] = _text(box["handle"])
                        v["picture_after_text"] = picture(dialog, run_dir / "B_dialog_after_text.png")
                        if int(_u.GetForegroundWindow() or 0) == dialog and not stop_now():
                            keyboard.press_key("enter")
                    else:
                        v["not_typed"] = "the dialog was not in front, or its focus was not its filename box"
                v["outcome"] = after_submit(proc.pid, dialog, out, tag)
            finally:
                v["notepad"] = close_notepad(proc)
                rec["variants"][tag] = v
    finally:
        watch.stop()
        rec["stopped"] = stopped["why"]
        rec["sources_unchanged"] = {t: hashlib.sha256(sources[t].read_bytes()).hexdigest() == before_sha[t]
                                    for t in variants}
        rec["files_after"] = sorted(p.name for p in test_dir.iterdir())
        base._write(run_dir / "record.json", rec)
    print(json.dumps({k: rec.get(k) for k in ("stopped", "sources_unchanged", "files_after")}, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "run"])
    ap.add_argument("--run-dir", required=True, type=Path)
    ap.add_argument("--only", default="AB", help="A, B or AB (an approval's own `only` wins)")
    a = ap.parse_args()
    if a.cmd == "prepare":
        return prepare(a.run_dir.resolve())
    return run(a.run_dir.resolve(), only=a.only)


if __name__ == "__main__":
    raise SystemExit(main())
