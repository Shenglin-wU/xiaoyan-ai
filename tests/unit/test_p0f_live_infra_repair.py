"""The three repairs of the P0f live-test tools after the first live run (2026-12-02, offline).

The run at 11:10 passed A1-A6, C1-C7 and D1 and stopped at D2: (1) the outer guard refused the
import of comtypes that the password-field check before typing needs; (2) the guard ended the
session's process, so the session's own cleanup never ran; (3) the launcher's Start-Process -Wait
waited for the Chrome and Notepad that were left open. These tests hold the repairs:

  1  the approved read-only password inspection works, through the real check's own code;
  2  every other UI Automation / COM action is still refused;
  3  a guard refusal ends the session, and what the separate cleanup needs is already on disk;
  4  the separate cleanup closes the test windows after such an ending;
  5  it never closes an owner's program;
  6  a program whose identity changed before the close is left alone;
  7  the launcher returns when the session has ended, even with the test's children still running;
  8  an owner-window comparison that cannot be complete says so;
  9  the original restrictions still hold.

Nothing here reads a real window, creates a UI Automation object or starts Chrome or Notepad.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "p0f_live_guard"
sys.path.insert(0, str(GUARD))

import p0f_guard_rules as rules            # noqa: E402
import p0f_uia_readonly as uia             # noqa: E402

from tests.integration import p0f_live_cleanup as pc      # noqa: E402
from tests.integration import p0f_live_operation as op    # noqa: E402

NOTE, CHROME, OWNER = 4100, 3000, 900


class Stopped(Exception):
    pass


def _stop(what):
    raise Stopped(what)


# ---- fake COM objects --------------------------------------------------------------------------
class FakeElement:
    def __init__(self, pid, password=False):
        self.pid, self.password, self.asked = pid, password, []

    def GetCurrentPropertyValue(self, prop):           # noqa: N802 - COM's own name
        self.asked.append(prop)
        return {rules.UIA_PROCESSID: self.pid, rules.UIA_ISPASSWORD: self.password}[prop]

    def SetFocus(self):                                # noqa: N802
        raise AssertionError("must never be reached")

    def __bool__(self):
        return True


class FakeAutomation:
    def __init__(self, element):
        self.element, self.calls = element, []

    def GetFocusedElement(self):                       # noqa: N802
        self.calls.append("GetFocusedElement")
        return self.element

    def ElementFromHandle(self, h):                    # noqa: N802
        raise AssertionError("must never be reached")

    def __bool__(self):
        return True


def _reduced(element, *, front=NOTE, targets=None):
    real = FakeAutomation(element)
    t = {"input_pids": {NOTE}, "close_handles": set()} if targets is None else targets
    return real, uia.ReadOnlyAutomation(real, stop=_stop, targets=lambda: t, foreground_pid=lambda: front)


# ==== 1. the approved read-only password inspection ==============================================
@pytest.mark.parametrize("password", [False, True])
def test_the_password_check_reads_isPassword_of_the_test_notepad(password):
    element = FakeElement(NOTE, password=password)
    real, reduced = _reduced(element)
    assert bool(reduced) is True
    focused = reduced.GetFocusedElement()
    assert bool(focused) and focused.GetCurrentPropertyValue(rules.UIA_ISPASSWORD) is password
    assert real.calls == ["GetFocusedElement"] and element.asked == [rules.UIA_PROCESSID, rules.UIA_ISPASSWORD]


@pytest.mark.parametrize("password", [False, True])
def test_the_real_check_runs_whole_on_the_reduced_object(monkeypatch, password):
    """credential_guard is NOT changed or bypassed: its own code runs on the reduced automation
    object and still refuses to type into a password field."""
    from app.browser import windows_uia_bridge as bridge
    from app.safety import credential_guard

    _real, reduced = _reduced(FakeElement(NOTE, password=password))
    monkeypatch.setattr(bridge, "comtypes_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: reduced)
    assert credential_guard.focused_is_password() is password
    refused = credential_guard.check("P0f set_text", field_is_password=None)
    assert (refused is not None) is password
    if password:
        assert refused["error_type"] == credential_guard.REFUSED


def test_the_bridge_asks_for_exactly_the_one_allowed_object():
    """The bridge creates CUIAutomation as IUIAutomation: allowed. (The classes are read from
    comtypes' existing wrapper; nothing is created.)"""
    from comtypes.gen.UIAutomationClient import CUIAutomation, IUIAutomation  # type: ignore

    uia._check_create(CUIAutomation._reg_clsid_, IUIAutomation, stop=_stop)
    assert rules.clsid_allowed(CUIAutomation._reg_clsid_)
    assert rules.guid_text(IUIAutomation._iid_) == rules.IID_IUIAUTOMATION


# ==== 2. every other UI Automation / COM action is still refused ==================================
@pytest.mark.parametrize("attr", ["ElementFromHandle", "GetRootElement", "ElementFromPoint", "AddFocusChangedEventHandler",
                                  "CreatePropertyCondition", "QueryInterface", "_real"])
def test_other_automation_methods_stop(attr):
    _real, reduced = _reduced(FakeElement(NOTE))
    with pytest.raises(Stopped):
        getattr(reduced, attr)


@pytest.mark.parametrize("attr", ["SetFocus", "GetCurrentPattern", "FindFirst", "GetClickablePoint", "QueryInterface"])
def test_other_element_methods_stop(attr):
    _real, reduced = _reduced(FakeElement(NOTE))
    with pytest.raises(Stopped):
        getattr(reduced.GetFocusedElement(), attr)


@pytest.mark.parametrize("prop", [30005, 30045, 30002, 30003, 30093])        # name, value, pid, type, legacy value
def test_other_properties_stop(prop):
    _real, reduced = _reduced(FakeElement(NOTE))
    with pytest.raises(Stopped, match="property_not_allowed"):
        reduced.GetFocusedElement().GetCurrentPropertyValue(prop)


def test_nothing_is_set_on_a_reduced_object():
    _real, reduced = _reduced(FakeElement(NOTE))
    with pytest.raises(Stopped):
        reduced.x = 1


@pytest.mark.parametrize("front,element_pid,targets,why", [
    (OWNER, NOTE, None, "uia_foreground_outside_the_targets"),      # the owner's window in front
    (CHROME, CHROME, None, "uia_foreground_outside_the_targets"),   # the test browser is not a target here
    (NOTE, OWNER, None, "uia_element_outside_the_targets"),         # front is Notepad, focus elsewhere
    (NOTE, NOTE, {"input_pids": set(), "close_handles": set()}, "no_input_target"),
])
def test_the_read_happens_only_on_a_target_processs_focus(front, element_pid, targets, why):
    real, reduced = _reduced(FakeElement(element_pid), front=front, targets=targets)
    with pytest.raises(Stopped, match=why):
        reduced.GetFocusedElement()
    if why != "uia_element_outside_the_targets":
        assert real.calls == [], "with another window in front UI Automation is not even asked"


def test_no_targets_file_no_read():
    real = FakeAutomation(FakeElement(NOTE))
    reduced = uia.ReadOnlyAutomation(real, stop=_stop, targets=lambda: None, foreground_pid=lambda: NOTE)
    with pytest.raises(Stopped, match="no_targets"):
        reduced.GetFocusedElement()
    assert real.calls == []


class _Iface:
    def __init__(self, iid):
        self._iid_ = iid


@pytest.mark.parametrize("clsid,iface,kw,why", [
    ("{0D43FE01-F093-11CF-8940-00A0C9054228}", _Iface(rules.IID_IUIAUTOMATION), {}, "class_not_allowed"),
    (rules.CLSID_CUIAUTOMATION, _Iface("{00000000-0000-0000-C000-000000000046}"), {}, "interface_not_allowed"),
    (rules.CLSID_CUIAUTOMATION, None, {}, "interface_not_allowed"),
    (rules.CLSID_CUIAUTOMATION, _Iface(rules.IID_IUIAUTOMATION), {"machine": "other"}, "remote_object"),
    (rules.CLSID_CUIAUTOMATION, _Iface(rules.IID_IUIAUTOMATION), {"dynamic": True}, "dynamic_dispatch"),
])
def test_only_cuiautomation_as_iuiautomation_may_be_created(clsid, iface, kw, why):
    with pytest.raises(Stopped, match=why):
        uia._check_create(clsid, iface, stop=_stop, **kw)


def test_comtypes_is_reduced_on_import_and_hands_out_only_the_wrapper():
    """restrict_comtypes on stand-ins for the comtypes modules: creation goes through the checks
    and comes back reduced; other entry points stop; GetModule never generates."""
    made = []

    class FakeComtypes:
        @staticmethod
        def CoCreateInstance(clsid, interface=None, clsctx=None, punkouter=None):   # noqa: N802
            made.append(rules.guid_text(clsid))
            return FakeAutomation(FakeElement(NOTE))

        CoCreateInstanceEx = CoGetClassObject = CoGetObject = staticmethod(lambda *a, **k: None)

    class FakeClient:
        CreateObject = GetActiveObject = CoGetObject = GetEvents = staticmethod(lambda *a, **k: None)

        @staticmethod
        def GetModule(*a, **k):                                                    # noqa: N802
            raise AssertionError("the real GetModule may generate files")

    t = {"input_pids": {NOTE}, "close_handles": set()}
    uia.restrict_comtypes(FakeComtypes, FakeClient, stop=_stop, targets=lambda: t, foreground_pid=lambda: NOTE)

    class CoClass:
        _reg_clsid_ = rules.CLSID_CUIAUTOMATION

    obj = FakeClient.CreateObject(CoClass, interface=_Iface(rules.IID_IUIAUTOMATION))
    assert repr(obj) == "<read-only IUIAutomation>" and made == [rules.CLSID_CUIAUTOMATION]
    assert FakeClient.CreateObject.__name__ == "create_object"
    for name in ("GetActiveObject", "CoGetObject", "GetEvents"):
        with pytest.raises(Stopped):
            getattr(FakeClient, name)("x")
    for name in ("CoCreateInstanceEx", "CoGetClassObject", "CoGetObject"):
        with pytest.raises(Stopped):
            getattr(FakeComtypes, name)("x")
    with pytest.raises(Stopped, match="GetModule:shell32.dll"):
        FakeClient.GetModule("shell32.dll")
    with pytest.raises(Stopped, match="class_not_allowed"):
        FakeComtypes.CoCreateInstance("{0D43FE01-F093-11CF-8940-00A0C9054228}", interface=_Iface(rules.IID_IUIAUTOMATION))


@pytest.mark.parametrize("library,name,verdict", [
    ("ole32", "CoCreateInstance", "clsid"), ("ole32", "CoInitializeEx", "allow"), ("ole32", "CoGetObject", "refuse"),
    ("ole32", "CoCreateInstanceEx", "refuse"), ("ole32", "CoGetClassObject", "refuse"),
    ("oleaut32", "VariantClear", "allow"), ("oleaut32", "GetActiveObject", "refuse"),
    ("oleaut32", "LoadTypeLibEx", "refuse"), ("oleaut32", "DispInvoke", "refuse"), ("oleaut32", "RegisterTypeLib", "refuse"),
    ("oleacc", "AccessibleObjectFromWindow", "refuse"), ("shell32", "ShellExecuteW", "refuse"),
])
def test_which_com_functions_the_read_may_use(library, name, verdict):
    assert rules.com_verdict(library, name) == verdict


# ---- the same, through the real guard in a separate process (comtypes imported, nothing created)
def _guarded(mode: str, code: str, tmp_path, *, uia_read: bool = False, targets: dict | None = None,
             run_started: float = 0.0) -> tuple[int, list[dict], str]:
    log = tmp_path / f"guard_{mode}_{abs(hash(code))}.jsonl"
    tfile = tmp_path / "targets.json"
    if targets is not None:
        tfile.write_text(json.dumps(targets), encoding="utf-8")
    e = {**os.environ, "PYTHONPATH": str(GUARD), "XIAOYAN_P0F_GUARD_LOG": str(log), "XIAOYAN_P0F_GUARD_MODE": mode,
         "XIAOYAN_P0F_TARGETS": str(tfile), "XIAOYAN_P0F_RUN_DIR": str(tmp_path), "XIAOYAN_P0F_PROGRAMS": "",
         "XIAOYAN_P0F_RUN_STARTED": str(run_started)}
    e.pop("XIAOYAN_P0F_UIA_PASSWORD_CHECK", None)
    if uia_read:
        e["XIAOYAN_P0F_UIA_PASSWORD_CHECK"] = "1"
    done = subprocess.run([sys.executable, "-c", code], env=e, capture_output=True, text=True, timeout=90, cwd=ROOT)
    lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done.returncode, [json.loads(x) for x in lines if x.strip()], done.stdout


def test_under_the_live_guard_comtypes_loads_reduced_and_the_wrapper_is_the_existing_one(tmp_path):
    code = textwrap.dedent("""
        import comtypes, comtypes.client
        assert comtypes.client.CreateObject.__name__ == "create_object"
        assert comtypes.CoCreateInstance.__name__ == "co_create_instance"
        m = comtypes.client.GetModule("UIAutomationCore.dll")
        print(m.__name__)
    """)
    rc, log, out = _guarded("live", code, tmp_path, uia_read=True)
    assert rc == 0, log[-1]
    assert out.strip() == "comtypes.gen.UIAutomationClient"
    assert log[0]["uia_read"].startswith("IsPassword") and log[-1]["event"] == "PROCESS_ENDED_NORMALLY"
    assert log[-1]["blocked"] == 0
    let = log[-1]["let_through"]
    assert let.get("uia:reduced:comtypes") == 1 and let.get("uia:reduced:comtypes.client") == 1
    assert not any(k.startswith("input:") for k in let), "loading comtypes sent no input"


@pytest.mark.parametrize("what,code,why", [
    ("another class", "import comtypes.client; comtypes.client.CreateObject('Scripting.FileSystemObject')",
     "uia:class_not_allowed"),
    ("another wrapper", "import comtypes.client; comtypes.client.GetModule('shell32.dll')", "uia:GetModule:shell32.dll"),
    ("a running object", "import comtypes.client; comtypes.client.GetActiveObject('Excel.Application')",
     "uia:comtypes.client.GetActiveObject"),
    ("ole32 directly", "import ctypes, comtypes; from comtypes import GUID, IUnknown; p = ctypes.POINTER(IUnknown)();"
     " ctypes.oledll.ole32.CoCreateInstance(ctypes.byref(GUID('{0D43FE01-F093-11CF-8940-00A0C9054228}')), None, 1,"
     " ctypes.byref(IUnknown._iid_), ctypes.byref(p))", "ole32.CoCreateInstance:class_not_allowed"),
    ("a type library", "import ctypes, comtypes; ctypes.oledll.oleaut32.LoadTypeLibEx('x', 0, None)",
     "oleaut32.LoadTypeLibEx"),
    ("an input library", "import comtypes; import pyautogui", "import:pyautogui"),
    ("UI Automation's other library", "import ctypes; ctypes.WinDLL('oleacc').AccessibleObjectFromWindow(0, 0, None, None)",
     "oleacc.AccessibleObjectFromWindow"),
    ("an input with no targets", "import comtypes, ctypes; ctypes.WinDLL('user32').SendInput(0, None, 0)",
     "user32.SendInput:no_targets"),
])
def test_under_the_live_guard_every_other_com_action_stops(tmp_path, what, code, why):
    rc, log, _out = _guarded("live", code, tmp_path, uia_read=True)
    assert rc == 97 and log[-1]["event"] == "BLOCKED_AND_STOPPED", (what, log[-1:])
    assert log[-1]["what"].startswith(why), (what, log[-1]["what"])


@pytest.mark.parametrize("mode,flag", [("live", False), ("dry", True), ("cleanup", True)])
def test_comtypes_stays_refused_unless_the_live_session_asks_for_the_read(tmp_path, mode, flag):
    rc, log, _out = _guarded(mode, "import comtypes", tmp_path, uia_read=flag)
    assert rc == 97 and log[-1]["event"] == "BLOCKED_AND_STOPPED", log[-1:]


# ==== 3. a guard refusal ends the session; what cleanup needs is already on disk ===================
def test_the_session_writes_what_cleanup_needs_before_each_risk(tmp_path):
    from tests.unit.test_p0f_live_operation import QUICK, FakeWorld

    w = FakeWorld()
    record = op.Session(w, run_dir=tmp_path, timing=QUICK).run(sleep=lambda s: None)
    assert record["plan"] == "remaining" and record["scope"] == op.SCOPE == "p0f_isolated_live_operation_remaining"
    kinds = [n[0] for n in w.notes]
    assert kinds == ["owner_baseline", "chrome", "notepad"]
    launches = [i for i, c in enumerate(w.calls) if c[0] in ("launch_isolated", "launch_notepad")]
    assert w.notes[0][2] <= launches[0], "the owner's windows are written down before anything is launched"
    assert w.notes[1][2] == launches[0] + 1 and w.notes[2][2] == launches[1] + 1, "each program, the moment it is proven"
    assert w.notes[2][1]["file"].endswith("p0f_test_file.txt") and w.notes[1][1]["proof"] == {"verified": True}


def test_a_refusal_by_the_guard_ends_the_process_and_leaves_its_notes(tmp_path):
    code = textwrap.dedent(f"""
        import sys; sys.path.insert(0, r"{ROOT}")
        from pathlib import Path
        from tests.integration import p0f_live_cleanup as pc
        run = Path(r"{tmp_path}")
        pc.note_owner_baseline(run, {{"77": {{"pid": 900, "started": 1.0, "state": [True, False]}}}}, 0.0)
        pc.note_owned(run, "chrome", {{"handle": "222", "pid": 3000, "proof": {{"verified": True}}}})
        import comtypes          # the very refusal of the first run: no read asked for
        print("never here")
    """)
    rc, log, out = _guarded("live", code, tmp_path)
    assert rc == 97 and "never here" not in out and log[-1]["what"] == "import:comtypes"
    assert json.loads((tmp_path / pc.OWNED).read_text(encoding="utf-8"))["chrome"]["pid"] == 3000
    assert "77" in json.loads((tmp_path / pc.OWNER_BASELINE).read_text(encoding="utf-8"))["windows"]


# ==== 4.-6. the separate cleanup =================================================================
class FakeCleanupWorld:
    def __init__(self):
        self.t = 1_800_000_000.0
        self.windows = {"222": CHROME, "111": NOTE, "333": CHROME}       # chrome window, notepad, its file dialog
        self.dialogs = ["333"]
        self.chrome_checks: list = []                                     # answers for chrome_still_ours, in turn
        self.note_checks: list = []
        self.targets: list = []
        self.actions: list = []
        self.owner_now: dict | None = {"77": {"pid": OWNER, "started": 1.0, "state": [True, False]}}
        self.left: list = []
        self.close_works = True

    def clock(self):
        self.t += 0.1
        return self.t

    def window_exists(self, h):
        return str(h) in self.windows

    def pid_of(self, h):
        return self.windows.get(str(h), 0)

    def chrome_still_ours(self, chrome):
        return self.chrome_checks.pop(0) if self.chrome_checks else (True, "ours")

    def notepad_still_ours(self, note):
        return self.note_checks.pop(0) if self.note_checks else (True, "ours")

    def dialogs_of(self, chrome):
        return [d for d in self.dialogs if d in self.windows]

    def dialog_proven(self, dialog, chrome):
        # Made up: a dialog of the test Chrome's process is proven; any other process is not
        # (the real rule is tests/integration/p0f_dialog_owner, tested on its own).
        return (True, "main") if self.pid_of(dialog) == CHROME else (False, "ancestry_not_linked")

    def run_processes_left(self):
        return list(self.left)

    def owner_browser_windows(self, *, exclude):
        if self.owner_now is None:
            raise OSError("not readable")
        return dict(self.owner_now)

    def set_targets(self, *, input_pids, close_handles):
        self.targets.append((tuple(input_pids), tuple(str(h) for h in close_handles)))

    def post_close(self, h):
        assert str(h) in self.targets[-1][1], "a close only to a window the guard was told about"
        self.actions.append(("close", str(h)))
        if self.close_works:
            self.windows.pop(str(h), None)

    def drop_notepad_changes(self, note):
        assert self.targets[-1][0] == (NOTE,)
        self.actions.append(("drop_changes", str(note["handle"])))


def _owned(tmp_path, *, baseline=True):
    pc.note_owned(tmp_path, "chrome", {"handle": "222", "pid": CHROME, "proof": {"verified": True}})
    pc.note_owned(tmp_path, "notepad", {"handle": "111", "pid": NOTE, "started": 1.0, "file": "x"})
    if baseline:
        pc.note_owner_baseline(tmp_path, {"77": {"pid": OWNER, "started": 1.0, "state": [True, False]}}, 0.0)


def _clean(w, tmp_path, test_exit=97):
    return pc.Cleanup(w, tmp_path, test_exit=test_exit, sleep=lambda s: None).run()


def test_after_the_guard_ended_the_session_the_cleanup_closes_the_test_windows(tmp_path):
    _owned(tmp_path)
    w = FakeCleanupWorld()
    record = _clean(w, tmp_path)
    assert record["completed"] is True and record["test_exit"] == 97 and record["manual_review"] == []
    assert record["closed"] == {"browser_window": "closed", "notepad": "closed"}
    assert w.actions == [("close", "333"), ("close", "222"), ("drop_changes", "111"), ("close", "111")]
    assert w.targets[0] == ((), ()) and w.targets[-1] == ((), ()), "nothing may be touched before or after"
    assert all(pid in ((), (NOTE,)) for pid, _h in w.targets), "no other process ever named"
    assert record["owner_windows"]["complete"] is True and record["owner_windows"]["unchanged"] is True
    assert json.loads((tmp_path / pc.RESULT).read_text(encoding="utf-8"))["completed"] is True


def test_windows_the_session_closed_itself_are_reported_already_gone(tmp_path):
    _owned(tmp_path)
    w = FakeCleanupWorld()
    w.windows = {}
    record = _clean(w, tmp_path, test_exit=0)
    assert record["completed"] is True and w.actions == []
    assert record["closed"] == {"browser_window": "already_gone", "notepad": "already_gone"}


@pytest.mark.parametrize("why", ["existing_process", "other_profile", "pid_reused_by_another_process", "other_process"])
def test_an_owners_chrome_is_never_closed(tmp_path, why):
    _owned(tmp_path)
    w = FakeCleanupWorld()
    w.chrome_checks = [(False, why)]
    record = _clean(w, tmp_path)
    assert ("close", "222") not in w.actions and ("close", "333") not in w.actions
    assert record["closed"]["browser_window"] == "left_for_review" and record["completed"] is False
    assert {"what": "browser_window", "why": "ownership_not_shown:" + why} in record["manual_review"]


@pytest.mark.parametrize("why", ["process_start_differs", "not_notepad", "not_the_test_file", "window_not_of_the_process"])
def test_an_owners_notepad_is_never_closed(tmp_path, why):
    _owned(tmp_path)
    w = FakeCleanupWorld()
    w.note_checks = [(False, why)]
    record = _clean(w, tmp_path)
    assert all(a[1] != "111" for a in w.actions)
    assert record["closed"]["notepad"] == "left_for_review" and record["completed"] is False


def test_a_chrome_whose_identity_changes_before_the_close_is_left_alone(tmp_path):
    _owned(tmp_path)
    w = FakeCleanupWorld()
    w.chrome_checks = [(True, "ours"), (True, "ours"), (False, "window_gone")]   # first, dialog, right before close
    record = _clean(w, tmp_path)
    assert ("close", "222") not in w.actions and record["closed"]["browser_window"] == "left_for_review"
    assert record["completed"] is False


def test_a_notepad_whose_identity_changes_before_the_close_is_left_alone(tmp_path):
    _owned(tmp_path)
    w = FakeCleanupWorld()
    w.note_checks = [(True, "ours"), (False, "process_start_differs")]
    record = _clean(w, tmp_path)
    assert ("close", "111") not in w.actions and record["closed"]["notepad"] == "left_for_review"


def test_a_dialog_not_of_that_chrome_is_not_closed(tmp_path):
    _owned(tmp_path)
    w = FakeCleanupWorld()
    w.windows["333"] = OWNER
    record = _clean(w, tmp_path)
    assert ("close", "333") not in w.actions and \
        {"what": "file_dialog", "why": "ownership_not_shown:ancestry_not_linked"} in record["manual_review"]


def test_what_does_not_close_or_still_runs_is_reported_not_ended(tmp_path):
    _owned(tmp_path)
    w = FakeCleanupWorld()
    w.close_works = False
    w.left = [5555]
    record = _clean(w, tmp_path)
    assert record["completed"] is False and record["run_processes_left"] == 1
    reasons = {r["why"] for r in record["manual_review"]}
    assert {"did_not_close", "1_still_running"} <= reasons


def test_without_owned_notes_nothing_is_touched(tmp_path):
    w = FakeCleanupWorld()
    record = _clean(w, tmp_path)
    assert record["owned_known"] is False and w.actions == [] and record["closed"] == {}


# ---- the guard's cleanup mode: only a close of a listed Chrome / Notepad started after the run began
RUN_STARTED = 1_800_000_000.0


def _decide(name, args, targets, *, pid=NOTE, image=r"C:\Windows\System32\notepad.exe", created=RUN_STARTED + 5):
    return rules.decide_cleanup(name, args, targets, pid_of_root=lambda h: pid, process_of=lambda p: (image, created),
                                run_started=RUN_STARTED)


@pytest.mark.parametrize("name,args,why", [
    ("PostMessageW", (111, rules.WM_CLOSE, 0, 0), ""),
    ("SendMessageW", (112, rules.EM_SETMODIFY, 0, 0), ""),
    ("SendMessageW", (112, rules.WM_GETTEXT, 0, 0), ""),
    ("PostMessageW", (999, rules.WM_CLOSE, 0, 0), "close_not_listed"),
    ("SendMessageW", (112, 0x000C, 0, 0), "message_not_allowed:12"),                  # WM_SETTEXT
    ("PostMessageW", (111, 0x0100, 0, 0), "message_not_allowed:256"),                 # a key
    ("SetForegroundWindow", (111,), "cleanup_only_closes"),
    ("SendInput", (1, None, 0), "cleanup_only_closes"),
    ("mouse_event", (2, 0, 0, 0, 0), "cleanup_only_closes"),
    ("ShowWindow", (111, 5), "cleanup_only_closes"),
    ("DestroyWindow", (111,), "cleanup_only_closes"),
])
def test_the_cleanup_guard_lets_only_closing_through(name, args, why):
    assert _decide(name, args, {"input_pids": {NOTE}, "close_handles": {"111"}}) == why


@pytest.mark.parametrize("image,created,why", [
    (r"C:\Program Files\Google\Chrome\Application\chrome.exe", RUN_STARTED - 3600, "started_before_this_run"),
    (r"C:\Windows\System32\notepad.exe", RUN_STARTED - 1, "started_before_this_run"),
    (r"C:\Windows\explorer.exe", RUN_STARTED + 5, "not_chrome_or_notepad"),
    (r"C:\Program Files\Google\Chrome\Application\chrome.exe", 0.0, "start_time_unknown"),
])
def test_the_cleanup_guard_never_closes_an_owners_program(image, created, why):
    assert _decide("PostMessageW", (111, rules.WM_CLOSE, 0, 0), {"input_pids": set(), "close_handles": {"111"}},
                   image=image, created=created) == why


@pytest.mark.parametrize("what,code,why", [
    ("bringing a window forward", "import ctypes; ctypes.WinDLL('user32').SetForegroundWindow(0)",
     "user32.SetForegroundWindow:cleanup_only_closes"),
    ("an input", "import ctypes; ctypes.WinDLL('user32').SendInput(0, None, 0)", "user32.SendInput:cleanup_only_closes"),
    ("a close not listed", "import ctypes; ctypes.WinDLL('user32').PostMessageW(65552, 16, 0, 0)",
     "user32.PostMessageW:close_not_listed"),
    ("ending a process", "import ctypes; ctypes.WinDLL('kernel32').TerminateProcess(0, 0)", "kernel32.TerminateProcess"),
    ("starting a program", "import subprocess; subprocess.Popen(['notepad.exe'])", "process:notepad.exe"),
    ("the network", "import socket; socket.socket().connect(('127.0.0.1', 9))", "socket.connect"),
])
def test_the_cleanup_guard_in_its_own_process(tmp_path, what, code, why):
    rc, log, _out = _guarded("cleanup", code, tmp_path, targets={"input_pids": [], "close_handles": []},
                             run_started=time.time())
    assert rc == 97 and log[-1]["what"].startswith(why), (what, log[-1:])


# ==== 7. the launcher returns when the session has ended ==========================================
LAUNCHER = ROOT / "scripts" / "p0f_live_operation_launch.ps1"


def test_the_launcher_waits_for_its_own_process_only():
    text = LAUNCHER.read_text(encoding="utf-8")
    code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
    assert "-Wait " not in code and "-Wait`" not in code and "-Wait\n" not in code, "Start-Process -Wait waits for the children"
    assert "$p.WaitForExit($limitS * 1000)" in code and "$null = $p.Handle" in code
    assert code.count("Start-Guarded \"cleanup\"") == 1, "the cleanup always runs after a live session"
    assert "Stop-Process" not in code and "taskkill" not in code.lower(), "nothing ended by name"
    assert code.count(".Kill()") == 1, "only this script's own child, held by its handle"


def test_waiting_for_the_process_alone_does_not_wait_for_the_children_it_leaves(tmp_path):
    """The mechanism the launcher now uses, on harmless Python processes: a parent that leaves a
    child running (as the session left Chrome and Notepad) is waited for alone."""
    child = tmp_path / "child_alive.txt"
    (tmp_path / "child.py").write_text(textwrap.dedent(f"""
        import pathlib, time
        p = pathlib.Path(r"{child}")
        p.write_text("x")
        time.sleep(6)
        p.unlink()
    """), encoding="utf-8")
    (tmp_path / "parent.py").write_text(textwrap.dedent(f"""
        import subprocess, sys
        subprocess.Popen([sys.executable, r"{tmp_path / 'child.py'}"], creationflags=0x08000000)
    """), encoding="utf-8")
    (tmp_path / "wait.ps1").write_text(textwrap.dedent(f"""
        $sw = [Diagnostics.Stopwatch]::StartNew()
        $p = Start-Process -FilePath "{sys.executable}" -ArgumentList @('"{tmp_path / 'parent.py'}"') -NoNewWindow -PassThru `
            -RedirectStandardOutput "{tmp_path / 'o.txt'}" -RedirectStandardError "{tmp_path / 'e.txt'}"
        $null = $p.Handle
        $ok = $p.WaitForExit(20000)
        Write-Output ("{{0}} {{1}} {{2}}" -f $ok, $p.ExitCode, [int]$sw.Elapsed.TotalSeconds)
    """), encoding="utf-8")
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tmp_path / "wait.ps1")],
                          capture_output=True, text=True, timeout=60)
    ok, code, seconds = done.stdout.split()
    assert ok == "True" and code == "0" and int(seconds) < 5, done.stdout + done.stderr
    deadline = time.time() + 15
    while child.exists() and time.time() < deadline:
        time.sleep(0.2)
    assert not child.exists(), "the harmless child ended on its own"


def test_the_launcher_dry_run_checks_both_processes_and_opens_nothing(tmp_path):
    run = tmp_path / "dry"
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(LAUNCHER), "-Mode", "dry",
                           "-RunDir", str(run)], capture_output=True, text=True, timeout=240)
    summary = json.loads((run / "launcher.json").read_text(encoding="utf-8-sig"))
    assert summary["session"]["exit"] == 0 and summary["cleanup"]["exit"] == 0, done.stdout + done.stderr
    assert summary["session"]["ended_by_launcher"] is False and summary["cleanup"]["timed_out"] is False
    for log in ("guard_log.jsonl", "cleanup_guard_log.jsonl"):
        lines = [json.loads(x) for x in (run / log).read_text(encoding="utf-8").splitlines() if x.strip()]
        assert lines[0]["mode"] == "dry" and lines[0]["before_project_import"] is True
        assert lines[-1]["event"] == "PROCESS_ENDED_NORMALLY" and lines[-1]["blocked"] == 0
        assert not any(k.startswith(("input:", "cleanup:")) or k == "process_started" for k in lines[-1]["let_through"])
    self_check = json.loads((run / "output.txt").read_text(encoding="utf-8"))
    assert self_check["ok"] and self_check["guard"]["uia_wrapper_on_disk"] is True
    assert self_check["guard"]["uia_password_read"] is False


# ==== 8. an owner-window comparison that cannot be complete says so ===============================
def test_no_baseline_means_an_incomplete_comparison(tmp_path):
    _owned(tmp_path, baseline=False)
    record = _clean(FakeCleanupWorld(), tmp_path)
    assert record["owner_windows"] == {"complete": False, "why_incomplete": "no_baseline_recorded", "unchanged": None}


def test_unreadable_windows_now_mean_an_incomplete_comparison(tmp_path):
    _owned(tmp_path)
    w = FakeCleanupWorld()
    w.owner_now = None
    record = _clean(w, tmp_path)
    assert record["owner_windows"]["complete"] is False
    assert record["owner_windows"]["why_incomplete"] == "owner_windows_not_readable_now"


def test_a_changed_owner_window_is_named():
    base = {"windows": {"77": {"pid": 900, "started": 1.0, "state": [True, False]},
                        "78": {"pid": 901, "started": 2.0, "state": [True, False]}}}
    now = {"77": {"pid": 900, "started": 1.0, "state": [True, True]}, "79": {"pid": 902, "started": 3.0, "state": [True, False]}}
    out = pc.compare_owner_windows(base, now)
    assert out["complete"] is True and out["unchanged"] is False
    assert out["changed"] == ["77"] and out["gone"] == ["78"] and out["new"] == ["79"]


# ==== 9. the original restrictions still hold ====================================================
def test_the_remaining_plan_does_not_repeat_a_or_c(tmp_path):
    from tests.unit.test_p0f_live_operation import QUICK, FakeWorld

    w = FakeWorld()
    record = op.Session(w, run_dir=tmp_path, timing=QUICK).run(sleep=lambda s: None)
    names = [s["step"] for s in record["steps"]]
    assert record["ended"] == "completed", record.get("stopped")
    assert not any(n.startswith(("A", "C")) for n in names)
    assert names[2:] == ["D1_focus_notepad", "D2_type_into_notepad", "D3_set_text_in_notepad", "B0_open_picker",
                         "E1_fill_without_permit", "B1_type_path_into_dialog", "B2_set_path_in_dialog",
                         "B3_enter_in_dialog", "B4_focus_dialog", "B5_dialog_still_empty"]
    clicks = [c for c in w.calls if c[0] == "click_at"]
    assert clicks == [("click_at", ((NOTE, CHROME), (), "222"))], "Chrome is a target for the one click only"


def test_the_approval_is_for_the_remaining_run_only(tmp_path):
    op.grant(tmp_path, "我授權一次")
    assert json.loads((tmp_path / "approval.json").read_text(encoding="utf-8"))["scope"] == op.SCOPE
    old = tmp_path / "old"
    old.mkdir()
    (old / "approval.json").write_text(json.dumps({"scope": op.SCOPE_FIRST, "state": "unused",
                                                   "granted_at": time.time()}), encoding="utf-8")
    with pytest.raises(op.Stop, match="approval_for_something_else"):
        op.take_approval(old)
    # The launcher now runs the plan left after the 13:08 run (that run's approval is used).
    assert "p0f_isolated_live_operation_upload_dialog" in LAUNCHER.read_text(encoding="utf-8")


def test_the_entry_runs_the_upload_dialog_plan_and_refuses_without_the_read_where_it_is_needed():
    # Since the 13:08 run the entry's plan is "upload_dialog" (no Notepad, so no password read);
    # a plan that types into Notepad still refuses without the generated UIA wrapper.
    text = (ROOT / "scripts" / "p0f_live_operation.py").read_text(encoding="utf-8")
    assert 'def run(run_dir: Path, plan: str = "upload_dialog")' in text
    assert '(op.WITH_NOTEPAD[plan] and not state["uia_wrapper_on_disk"])' in text
    assert "(uia == uia_expected and bool(dpi.get(\"aware\")))" in text


def test_the_p0f_production_code_is_still_the_frozen_code():
    import importlib.util

    spec = importlib.util.spec_from_file_location("p0f_entry", ROOT / "scripts" / "p0f_live_operation.py")
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    pinned = entry.pins()
    for rel in ("app/desktop/worker.py", "app/desktop/drivers/windows_uia.py", "app/safety/browser_desktop_guard.py",
                "app/browser/window_identity.py", "app/browser/runtime_router.py"):
        assert pinned[rel]["same"] is True, rel
    # Since P0f (f74ed542) only the owner-chain repair changed app/ - the three files its manifest
    # names - and the P0f manifest itself is as it was.
    manifest = json.loads(entry.MANIFEST.read_text(encoding="utf-8"))
    done = subprocess.run(["git", "diff", "--name-only", "f74ed542", "--", "app"], cwd=ROOT,
                          capture_output=True, text=True)
    assert sorted(done.stdout.split()) == manifest["changed_from_p0f"] == [
        "app/browser/runtime_router.py", "app/desktop/drivers/windows_uia.py", "app/safety/browser_desktop_guard.py"]
    old = ROOT / "docs" / manifest["base"]["p0f_manifest"]
    assert hashlib.sha256(old.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == manifest["base"]["p0f_manifest_sha256"]


# ---- the first run's evidence is kept as it was ----------------------------------------------------
FIRST_RUN = {
    "docs/Xiaoyan_P0f_Isolated_Live_Operation_Record_20261202.json":
        "4e7857daf3f95e7adc98d2c37500b564551b11e82e63ba0777827dd40801e82b",
    "docs/Xiaoyan_P0f_Isolated_Live_Operation_Result_20261202.md":
        "cfc07147bb7fd4d6d5548ee04af0426d546affa9af4a99faeb3b4e7438e5cfd6",
}


def test_the_first_runs_evidence_is_unchanged():
    for rel, want in FIRST_RUN.items():
        got = hashlib.sha256((ROOT / rel).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        assert got == want, rel
    record = json.loads((ROOT / "docs/Xiaoyan_P0f_Isolated_Live_Operation_Record_20261202.json").read_text(encoding="utf-8"))
    steps = record["files"]["record.json"]["content"]["steps"]
    assert [s["step"] for s in steps][-1] == "D1_focus_notepad"
    assert record["files"]["guard_log.jsonl"]["content"][-1]["what"] == "import:comtypes"


# ---- (after the 16:45 preparation) a Chrome started but not yet proven: the launch note ----------
def _pending(tmp_path):
    pc.note_owned(tmp_path, "chrome_pending", {"profile": r"C:\run\profiles\w001", "launched_after": 1.0})
    pc.note_owner_baseline(tmp_path, {"77": {"pid": OWNER, "started": 1.0, "state": [True, False]}}, 0.0)


def test_a_chrome_known_only_by_its_launch_note_is_found_proven_and_closed(tmp_path):
    _pending(tmp_path)
    w = FakeCleanupWorld()
    w.dialogs, w.windows = [], {"222": CHROME}
    w.find_pending_chrome = lambda pending: {"handle": "222", "pid": CHROME, "proof": {"verified": True}}
    record = _clean(w, tmp_path)
    assert ("browser_window", "found_by_launch_note") in [(s["step"], s["result"]) for s in record["steps"]]
    assert record["closed"]["browser_window"] == "closed" and ("close", "222") in w.actions


@pytest.mark.parametrize("why", ["more_than_one_window", "launch_note_incomplete"])
def test_a_launch_note_that_does_not_match_exactly_one_chrome_closes_nothing(tmp_path, why):
    _pending(tmp_path)
    w = FakeCleanupWorld()
    w.dialogs, w.windows = [], {"222": CHROME}
    w.find_pending_chrome = lambda pending: {"why": why}
    record = _clean(w, tmp_path)
    assert not [a for a in w.actions if a[0] == "close"] and record["completed"] is False
    assert {"what": "browser_window", "why": "launch_note_not_matched:" + why} in record["manual_review"]
