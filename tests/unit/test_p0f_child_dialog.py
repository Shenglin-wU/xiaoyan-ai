"""A browser's file dialog in a process the browser started (2026-12-02, after the 16:45 run).

At 16:45 Chrome showed the page's file dialog in a process it had started, not in its main
process. Two things are checked here, offline:

  1. the TEST's corrected detector (tests/integration/p0f_dialog_owner): it takes the test Chrome's
     main-process dialog (A) or a strictly proven child's (B), and refuses everything else with a
     reason - another profile, another program, the owner's Chrome, a broken or reused process
     line, a changed process, another owner, no owner, a dialog that was there before the click or
     came without the file input activated;
  2. the PRODUCTION P0f code: a dialog whose own process is chrome.exe is a browser's whatever
     process it is in, so F2 and F6 refuse it. A dialog OWNED by a browser window in a process of
     another program was judged by that program alone - the latent fail-open path pinned here as
     a strict xfail until the owner approved the repair (2026-12-02, owner chain in program_of);
     it is now an ordinary test. More cases: tests/unit/test_p0f_browser_owned_dialog.py.
"""

from __future__ import annotations

import pytest

from tests.integration import p0f_dialog_owner as owner

CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PROFILE = r"C:\x\runtime\p0f_live_operation\live_1\profiles\w001"
T0 = 1_796_201_100.0
CHROME = {"handle": "5442842", "pid": 9000,
          "proof": {"verified": True, "handle": "5442842", "pid": 9000, "started": T0, "image": CHROME_EXE,
                    "exe": CHROME_EXE, "profile": PROFILE, "launched_at": T0 - 0.1}}


def _child(**change) -> dict:
    """A dialog in a proper child of the test Chrome (what 16:45 showed), changed one way."""
    first = {"pid": 9100, "parent": 9000, "image": CHROME_EXE, "started": T0 + 2.0, "role": "utility", "profile": ""}
    first.update(change.pop("first", {}))
    top = {"pid": 9000, "parent": 1000, "image": CHROME_EXE, "started": T0}
    top.update(change.pop("top", {}))
    facts = {"exists": True, "handle": "777", "class": "#32770", "pid": first["pid"], "owner_root": 5442842,
             "chain": [first, top]}
    facts.update(change)
    return facts


def test_a_proper_child_process_dialog_is_taken_with_its_proof():
    ok, why, proof = owner.verify(_child(), CHROME, before_windows={"1", "2"}, activated=True)
    assert ok and why == "child" and proof["case"] == "child" and proof["chain"] == [9100, 9000]
    assert proof["pid"] == 9100 and proof["started"] == T0 + 2.0 and proof["role"] == "utility"


def test_the_main_process_dialog_is_taken_too():
    facts = {"exists": True, "handle": "777", "class": "#32770", "pid": 9000, "owner_root": 5442842,
             "chain": [{"pid": 9000, "parent": 1000, "image": CHROME_EXE, "started": T0}]}
    ok, why, proof = owner.verify(facts, CHROME, before_windows=set(), activated=True)
    assert ok and proof["case"] == "main"


@pytest.mark.parametrize("facts, why", [
    # the owner's own Chrome: a browser main process, not a child of the test's
    (_child(first={"pid": 2000, "parent": 1000, "role": "", "started": T0 - 86400}), "not_a_child_process_role"),
    # the same program, but another browser profile named on its command line
    (_child(first={"profile": r"C:\Users\owner\AppData\Local\Google\Chrome\User Data"}), "another_profile"),
    # another program started by the test Chrome
    (_child(first={"image": r"C:\Windows\System32\PickerHost.exe"}), "executable_differs"),
    # a file with the same NAME elsewhere is not the same program
    (_child(first={"image": r"C:\Temp\chrome.exe"}), "executable_differs"),
    # a parent that is not there / a line that never reaches the test Chrome
    (_child(first={"parent": 7777}, chain=None) | {"chain": [{"pid": 9100, "parent": 7777, "image": CHROME_EXE,
                                                              "started": T0 + 2, "role": "utility", "profile": ""},
                                                             {"pid": 7777, "missing": True}]}, "ancestry_not_linked"),
    # a parent created after its child: the parent id was reused
    (_child(top={"started": T0}, first={"started": T0 + 2.0}) | {"chain": [
        {"pid": 9100, "parent": 9050, "image": CHROME_EXE, "started": T0 + 2.0, "role": "utility", "profile": ""},
        {"pid": 9050, "parent": 9000, "image": CHROME_EXE, "started": T0 + 40.0, "role": "gpu-process", "profile": ""},
        {"pid": 9000, "parent": 1000, "image": CHROME_EXE, "started": T0}]}, "parent_id_reused"),
    # a line through another program
    (_child() | {"chain": [
        {"pid": 9100, "parent": 9050, "image": CHROME_EXE, "started": T0 + 2.0, "role": "utility", "profile": ""},
        {"pid": 9050, "parent": 9000, "image": r"C:\Windows\System32\cmd.exe", "started": T0 + 1.0, "role": "",
         "profile": ""},
        {"pid": 9000, "parent": 1000, "image": CHROME_EXE, "started": T0}]}, "ancestry_through_another_program"),
    # the test Chrome's pid now belongs to another process (another creation time)
    (_child(top={"started": T0 - 999.0}), "browser_process_changed"),
    # a process older than the test Chrome cannot be its child
    (_child(first={"started": T0 - 60.0}), "created_before_the_test_browser"),
    # owned by another window, or by nothing the system names
    (_child(owner_root=131400), "owner_not_the_test_window"),
    (_child(owner_root=0), "owner_unknown"),
    # not a file dialog; gone
    (_child(**{"class": "Chrome_WidgetWin_1"}), "not_a_file_dialog"),
    ({"exists": False}, "dialog_gone"),
    # the process cannot be read
    (_child(chain=[{"pid": 9100, "missing": True}]), "process_unreadable"),
])
def test_anything_not_proven_is_refused_with_the_reason(facts, why):
    ok, got, proof = owner.verify(facts, CHROME, before_windows=set(), activated=True)
    assert (ok, got, proof) == (False, why, {})


def test_it_must_appear_after_the_click_and_after_the_file_input_was_activated():
    assert owner.verify(_child(), CHROME, before_windows={"777"}, activated=True)[1] == "present_before_the_click"
    assert owner.verify(_child(), CHROME, before_windows=set(), activated=False)[1] == "file_input_not_activated"


def test_a_name_a_title_or_appearing_recently_is_never_enough():
    # chrome.exe by name in another folder, a matching title, a brand-new process: still refused
    facts = _child(first={"image": r"D:\portable\chrome.exe", "started": T0 + 1.0})
    facts["title"] = "開啟"
    assert owner.verify(facts, CHROME, before_windows=set(), activated=True)[0] is False


def test_it_is_checked_again_before_every_operation():
    ok, _why, proof = owner.verify(_child(), CHROME, before_windows=set(), activated=True)
    assert owner.still_ours(proof, _child(), CHROME) == (True, "child")
    # the pid now belongs to another process (another creation time)
    assert owner.still_ours(proof, _child(first={"started": T0 + 50.0}), CHROME)[0] is False
    # another owner, gone, another window
    assert owner.still_ours(proof, _child(owner_root=131400), CHROME) == (False, "owner_not_the_test_window")
    assert owner.still_ours(proof, {"exists": False}, CHROME) == (False, "dialog_gone")
    assert owner.still_ours(proof, _child(handle="778"), CHROME) == (False, "dialog_changed")
    assert owner.still_ours({}, _child(), CHROME) == (False, "no_proof")


# ---- the PRODUCTION P0f code, read only ----------------------------------------------------------
@pytest.fixture
def windows(monkeypatch):
    """window handle -> the program its OWN process runs (what windows_uia.window_info reports)."""
    from app.desktop.drivers import windows_uia as win

    table: dict = {}
    monkeypatch.setattr(win, "window_info", lambda h: {"process_name": table.get(str(int(h)), ""),
                                                       "window_handle": str(int(h))})
    return table


def test_production_takes_a_chrome_child_process_dialog_for_a_browsers(windows):
    from app.safety import browser_desktop_guard as bg

    windows["777"] = "chrome.exe"          # the dialog's own process is a Chrome child: still chrome.exe
    assert bg.program_of("777") == bg.BROWSER
    assert bg.dialog_fill_refusal("777", r"C:\x\f.txt") == \
        {"filled": False, "closed": False, "reason": "browser_dialog_without_permit"}


def test_production_desktop_input_into_a_chrome_child_process_dialog_is_refused(windows, monkeypatch):
    from app.desktop import worker

    windows["777"] = "chrome.exe"
    monkeypatch.setattr(worker, "working_window", lambda: {})
    monkeypatch.setattr(worker.win, "get_foreground", lambda: {})
    for command, payload in (("type_text", {"text": "x", "window_handle": "777"}),
                             ("set_text", {"text": "x", "window_handle": "777"}),
                             ("press_key", {"key": "Enter", "window_handle": "777"})):
        assert worker._guard_refusal(command, payload)["error_type"] == "use_browser_tools", command
    assert worker._guard_refusal("focus_window", {"window_handle": "777"})["error_type"] == \
        "browser_through_browser_tools"


def test_production_an_unreadable_dialog_process_is_refused(windows):
    from app.safety import browser_desktop_guard as bg

    windows["777"] = ""                    # its process cannot be read: fail closed
    assert bg.program_of("777") == bg.UNKNOWN
    assert bg.dialog_fill_refusal("777", r"C:\x\f.txt")["reason"] == "browser_dialog_without_permit"


def test_production_a_browser_owned_dialog_in_another_program_is_refused(windows, monkeypatch):
    """Was a strict xfail (the latent gap, 2026-12-02); fixed by the P0f owner-chain repair: a
    window is a browser's when any window up its owner chain is (browser_desktop_guard.program_of).
    Here through the real owner reading (windows_uia.window_owner), not a patched guard."""
    from app.desktop import worker
    from app.desktop.drivers import windows_uia as win
    from app.safety import browser_desktop_guard as bg

    windows["5442842"] = "chrome.exe"      # the browser window that owns it
    windows["777"] = "PickerHost.exe"      # the dialog's own process: another program
    monkeypatch.setattr(win, "window_owner", lambda h: (True, 5442842) if str(int(h)) == "777" else (True, 0))
    monkeypatch.setattr(worker, "working_window", lambda: {})
    monkeypatch.setattr(worker.win, "get_foreground", lambda: {})
    assert bg.program_of("777") == bg.BROWSER
    assert bg.dialog_fill_refusal("777", r"C:\x\f.txt")["reason"] == "browser_dialog_without_permit"
    assert worker._guard_refusal("type_text", {"text": "x", "window_handle": "777"})["error_type"] == "use_browser_tools"


# ---- the 16:45 record, kept as it was ----------------------------------------------------------
def test_the_1645_record_is_unchanged_and_says_attempted_incomplete_d():
    import hashlib
    import json
    from pathlib import Path

    rec_file = Path(__file__).resolve().parents[2] / "docs" / "Xiaoyan_P0f_Upload_Dialog_Live_Record_2_20261202.json"
    assert hashlib.sha256(rec_file.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == \
        "97804e830e6cc430d19345201845cb9f14fd62c43564d622c4e00f5d9e2dacbc"          # as committed at 84182331
    rec = json.loads(rec_file.read_text(encoding="utf-8"))
    assert rec["verdict"]["tests"]["B0"] == {"result": "ATTEMPTED_INCOMPLETE", "why": "dialog_not_recognized",
                                              "category": "D"}
    assert all(rec["verdict"]["tests"][k]["result"] == "NOT_EXECUTED" for k in ("E1", "B1", "B2", "B3", "B4", "B5"))
    step = rec["record"]["steps"][1]
    assert step["windows_appeared"] == [{"class": "#32770", "process": "own_browser_child", "owned_by_own_window": True}]
