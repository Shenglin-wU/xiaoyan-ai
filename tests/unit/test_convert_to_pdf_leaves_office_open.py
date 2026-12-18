"""convert_to_pdf: a program the owner has open is never closed, and a file is exported by
whichever office suite the computer has.

PowerPoint gives automation the window the owner already has open. The export ended with
``app.Quit()``, so converting any presentation closed the owner's own, unsaved work
included. And with no Microsoft Office (or one too old to write a PDF) the answer was a
dead end, although WPS Office and LibreOffice export the same files.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.files import office_suites
from app.tools import pdf_print


_WHOLE_PDF = b"%PDF-1.4 fake\n%%EOF\n"
_HEADER_ONLY = b"%PDF-1.7\n" + b"x" * 300          # what a failed WPS export leaves


class _Doc:
    def __init__(self, app, dest_writes=True, fail="", with_window=False):
        self.app, self.writes, self.fail, self.closed = app, dest_writes, fail, False
        self.with_window = with_window

    def _export(self, dest):
        if self.fail:
            raise RuntimeError(self.fail)
        if self.app.pdf_needs_window is not None and self.app.pdf_needs_window != self.with_window:
            Path(dest).write_bytes(_HEADER_ONLY)
            raise RuntimeError("server threw an exception")
        if self.writes:
            Path(dest).write_bytes(_WHOLE_PDF)

    def ExportAsFixedFormat(self, a, b):                     # Word: (dest, 17); Excel: (0, dest)
        self._export(a if isinstance(a, str) else b)

    def SaveAs(self, dest, kind):
        self._export(dest)

    def Close(self, *args):
        self.closed = True
        self.app.shelf.Count -= 1


class _Shelf:
    def __init__(self, app, count):
        self.app, self.Count = app, count

    def Item(self, n):
        """What is still open of the files this stand-in was asked to open."""
        still = [d for d in self.app.docs if not d.closed]
        return still[n - 1]

    def Open(self, *args):
        self.app.open_args.append(args)
        if self.app.opens_but_answers_nothing:               # open on its side, no handle here
            self.Count += 1
            self.app.docs.append(_Doc(self.app))
            return None
        if self.app.open_returns_nothing:
            return None
        self.Count += 1
        with_window = bool(args[3]) if len(args) > 3 else False
        self.app.windows.append(with_window)
        self.app.security_at_open.append(getattr(self.app, "AutomationSecurity", None))
        self.app.opened = _Doc(self.app, self.app.writes, self.app.fail, with_window)
        self.app.docs.append(self.app.opened)
        return self.app.opened


class _App:
    def __init__(self, *, open_files=0, visible=False, writes=True, fail="", open_returns_nothing=False,
                 pdf_needs_window=None, opens_but_answers_nothing=False):
        self.Visible, self.DisplayAlerts = visible, 7
        self.AutomationSecurity = 1                           # msoAutomationSecurityLow: all macros run
        self.security_at_open, self.open_args = [], []
        self.opens_but_answers_nothing = opens_but_answers_nothing
        self.writes, self.fail, self.open_returns_nothing = writes, fail, open_returns_nothing
        self.pdf_needs_window = pdf_needs_window             # None: either way writes the PDF
        self.shelf = _Shelf(self, open_files)
        self.Documents = self.Workbooks = self.Presentations = self.shelf
        self.quit_called, self.opened = False, None
        self.windows, self.docs, self.open_at_quit = [], [], None

    def Quit(self):
        self.quit_called = True
        self.open_at_quit = sum(1 for d in self.docs if not d.closed)


class _Client:
    """Stands in for comtypes.client: which programs exist, and the object each one gives."""

    def __init__(self, apps: dict):
        self.apps, self.asked = apps, []

    def CreateObject(self, progid, dynamic=True):
        self.asked.append(progid)
        if progid not in self.apps:
            raise OSError("[WinError -2147221005] Invalid class string")
        return self.apps[progid]


@pytest.fixture(autouse=True)
def _names_say_nothing_about_the_program(monkeypatch):
    """The registry of the computer running the tests is not read (on the owner's, every
    Office name is WPS); a test that is about that says which program is behind a name."""
    monkeypatch.setattr(office_suites, "program_behind", lambda progid: "")


def _files(tmp_path, name="簡報.pptx"):
    src = tmp_path / name
    src.write_bytes(b"x")
    return src, tmp_path / (Path(name).stem + ".pdf")


def test_the_owners_open_powerpoint_is_not_closed(tmp_path):
    src, dest = _files(tmp_path)
    theirs = _App(open_files=2, visible=True)               # two presentations of their own
    why, suite = office_suites._with_a_suite(_Client({"PowerPoint.Application": theirs}), src, dest)
    assert (why, suite) == ("", "Office") and dest.exists()
    assert theirs.opened.closed                               # the copy opened for the export
    assert not theirs.quit_called
    assert theirs.shelf.Count == 2                            # theirs are still open


def test_an_open_program_with_no_file_in_it_is_still_the_owners(tmp_path):
    src, dest = _files(tmp_path)
    theirs = _App(open_files=0, visible=True)               # PowerPoint showing its start window
    office_suites._with_a_suite(_Client({"PowerPoint.Application": theirs}), src, dest)
    assert not theirs.quit_called


def test_a_program_started_for_the_export_is_closed_again(tmp_path):
    src, dest = _files(tmp_path, "通知.docx")
    ours = _App()                                             # hidden, nothing open
    why, suite = office_suites._with_a_suite(_Client({"Word.Application": ours}), src, dest)
    assert (why, suite) == ("", "Office") and ours.quit_called


def test_the_owners_alert_setting_is_put_back(tmp_path):
    src, dest = _files(tmp_path, "表.xlsx")
    theirs = _App(open_files=1, visible=True)
    office_suites._with_a_suite(_Client({"Excel.Application": theirs}), src, dest)
    assert theirs.DisplayAlerts == 7 and not theirs.quit_called


def test_a_program_that_cannot_be_read_is_left_alone(tmp_path):
    class _Unreadable(_App):
        @property
        def Visible(self):
            raise RuntimeError("busy")

        @Visible.setter
        def Visible(self, value):
            pass

    src, dest = _files(tmp_path)
    app = _Unreadable()
    office_suites._with_a_suite(_Client({"PowerPoint.Application": app}), src, dest)
    assert not app.quit_called                                # unsure whose it is: not closed


def test_wps_exports_when_there_is_no_microsoft_office(tmp_path):
    src, dest = _files(tmp_path, "通知.docx")
    client = _Client({"KWPS.Application": _App()})
    why, suite = office_suites._with_a_suite(client, src, dest)
    assert (why, suite) == ("", "WPS") and dest.exists()
    assert client.asked == ["Word.Application", "KWPS.Application"]


@pytest.mark.parametrize("old", [dict(fail="SaveAs"), dict(open_returns_nothing=True), dict(writes=False)])
def test_an_office_that_cannot_write_the_pdf_hands_over_to_wps(tmp_path, old):
    """A Microsoft Office too old to write a PDF: it opens the file and refuses."""
    src, dest = _files(tmp_path)
    client = _Client({"PowerPoint.Application": _App(**old), "KWPP.Application": _App()})
    why, suite = office_suites._with_a_suite(client, src, dest)
    assert (why, suite) == ("", "WPS") and dest.exists()


# ── which program is really behind a name; a presentation's PDF ─────────────
# Measured on the owner's computer, 2026-11-13: there is no Microsoft Office on it. WPS
# is registered under Office's names as well as its own, calls itself 「Microsoft
# PowerPoint 12.0」, writes a presentation's PDF only when the deck is opened with a
# window (and then shows nothing), and left a header-only file plus two hidden wpp.exe
# when asked the way PowerPoint wants.

_WPP = "c:\\program files (x86)\\kingsoft\\wps office\\office6\\wpp.exe"


def _wps_under_both_names(monkeypatch):
    monkeypatch.setattr(office_suites, "program_behind",
                        lambda progid: _WPP if progid in ("PowerPoint.Application", "KWPP.Application") else "")


def test_wps_under_an_office_name_is_called_wps_and_asked_once(tmp_path, monkeypatch):
    _wps_under_both_names(monkeypatch)
    src, dest = _files(tmp_path)
    app = _App(pdf_needs_window=True)
    client = _Client({"PowerPoint.Application": app, "KWPP.Application": app})
    assert office_suites._with_a_suite(client, src, dest) == ("", "WPS")
    assert client.asked == ["PowerPoint.Application"]
    assert app.windows == [True]                              # the way WPS takes, first
    assert dest.read_bytes() == _WHOLE_PDF


def test_wps_that_failed_is_not_started_again_under_its_other_name(tmp_path, monkeypatch):
    _wps_under_both_names(monkeypatch)
    src, dest = _files(tmp_path)
    app = _App(fail="SaveAs")
    client = _Client({"PowerPoint.Application": app, "KWPP.Application": app})
    why, suite = office_suites._with_a_suite(client, src, dest)
    assert suite == "" and why.startswith("office_error")
    assert client.asked == ["PowerPoint.Application"]


def test_powerpoint_is_asked_without_a_window_first(tmp_path):
    src, dest = _files(tmp_path)
    app = _App(pdf_needs_window=False)
    assert office_suites._with_a_suite(_Client({"PowerPoint.Application": app}), src, dest) == ("", "Office")
    assert app.windows == [False]


def test_a_program_that_wants_the_other_way_gets_it_once(tmp_path):
    """An unknown program under PowerPoint's name that writes a PDF only with a window."""
    src, dest = _files(tmp_path)
    app = _App(pdf_needs_window=True)
    assert office_suites._with_a_suite(_Client({"PowerPoint.Application": app}), src, dest) == ("", "Office")
    assert app.windows == [False, True]
    assert dest.read_bytes() == _WHOLE_PDF                    # not the header the first try left
    assert all(d.closed for d in app.docs) and app.open_at_quit == 0


def test_a_modern_copy_is_made_without_a_window(tmp_path):
    src = tmp_path / "舊簡報.ppt"
    src.write_bytes(b"x")
    dest = tmp_path / "舊簡報.pptx"
    app = _App()
    assert office_suites._with_a_suite(_Client({"PowerPoint.Application": app}), src, dest, office_suites.MODERN)[0] == ""
    assert app.windows == [False]


@pytest.mark.parametrize("name", ["簡報.pptx", "通知.docx", "表.xlsx"])
def test_a_failed_export_closes_its_file_before_the_program_is_told_to_quit(tmp_path, name):
    """Told to quit with the file still open, WPS stayed running, hidden."""
    src, dest = _files(tmp_path, name)
    app = _App(fail="SaveAs")
    progid = {"簡": "PowerPoint.Application", "通": "Word.Application", "表": "Excel.Application"}[name[0]]
    why, _ = office_suites._with_a_suite(_Client({progid: app}), src, dest)
    assert why.startswith("office_error")
    assert app.quit_called and app.open_at_quit == 0 and all(d.closed for d in app.docs)


def test_a_header_only_pdf_is_not_a_pdf(tmp_path):
    """The export answered without an error and left a few hundred bytes: not written."""
    src, dest = _files(tmp_path, "通知.docx")

    class _HalfDoc(_Doc):
        def _export(self, dest):
            Path(dest).write_bytes(_HEADER_ONLY)

    class _HalfShelf(_Shelf):
        def Open(self, *args):
            self.Count += 1
            self.app.opened = _HalfDoc(self.app)
            self.app.docs.append(self.app.opened)
            return self.app.opened

    app = _App()
    app.shelf = app.Documents = _HalfShelf(app, 0)
    why, suite = office_suites._with_a_suite(_Client({"Word.Application": app}), src, dest)
    assert (why, suite) == ("office_error:nothing_written", "") and not dest.exists()


def test_the_program_behind_a_name_is_read_without_raising():
    assert office_suites.program_behind("No.Such.Program.Xiaoyan") == ""
    assert office_suites._is_wps(_WPP) and not office_suites._is_wps("c:\\office16\\powerpnt.exe")


def test_the_office_that_failed_is_named_when_nobody_else_is_there(tmp_path):
    src, dest = _files(tmp_path)
    why, suite = office_suites._with_a_suite(_Client({"PowerPoint.Application": _App(fail="SaveAs")}), src, dest)
    assert suite == "" and why.startswith("office_error") and not dest.exists()


def test_nothing_installed_is_said_as_nothing_installed(tmp_path):
    src, dest = _files(tmp_path)
    assert office_suites._with_a_suite(_Client({}), src, dest) == ("office_missing", "")


# ── LibreOffice, and the answer when nothing can ─────────────────────────────

def _fake_soffice(monkeypatch, tmp_path, *, writes=True, what=_WHOLE_PDF, code=None):
    calls = []

    def run(cmd, timeout_s=None):
        calls.append(cmd)
        out = Path(cmd[cmd.index("--outdir") + 1])
        if writes:
            (out / (Path(cmd[-1]).stem + ".pdf")).write_bytes(what)
        return code if code is not None else (0 if writes else 1)

    monkeypatch.setattr(office_suites, "soffice", lambda: "soffice.exe")
    monkeypatch.setattr(office_suites, "_run_quiet", run)
    return calls


def test_libreoffice_exports_with_a_profile_of_its_own(tmp_path, monkeypatch):
    src, dest = _files(tmp_path, "通知.docx")
    calls = _fake_soffice(monkeypatch, tmp_path)
    assert office_suites._libreoffice_convert(src, dest, office_suites.PDF) == ""
    assert dest.read_bytes().startswith(b"%PDF")
    cmd = calls[0]
    assert "--headless" in cmd and cmd[-1] == str(src)
    assert any(part.startswith("-env:UserInstallation=file:") for part in cmd)   # not the owner's open window


def test_libreoffice_that_writes_nothing_is_a_failure(tmp_path, monkeypatch):
    src, dest = _files(tmp_path, "通知.docx")
    _fake_soffice(monkeypatch, tmp_path, writes=False)
    assert office_suites._libreoffice_convert(src, dest, office_suites.PDF).startswith("office_error") and not dest.exists()


def test_libreoffice_that_leaves_half_a_pdf_is_a_failure(tmp_path, monkeypatch):
    src, dest = _files(tmp_path, "通知.docx")
    _fake_soffice(monkeypatch, tmp_path, what=_HEADER_ONLY)
    assert office_suites._libreoffice_convert(src, dest, office_suites.PDF).startswith("office_error") and not dest.exists()


def test_libreoffice_that_does_not_finish_is_a_timeout(tmp_path, monkeypatch):
    src, dest = _files(tmp_path, "通知.docx")
    monkeypatch.setattr(office_suites, "soffice", lambda: "soffice.exe")
    monkeypatch.setattr(office_suites, "_run_quiet", lambda cmd, timeout_s=None: None)
    assert office_suites._libreoffice_convert(src, dest, office_suites.PDF) == "office_timeout"


def test_a_program_that_never_exits_is_given_up_and_its_tree_ended(tmp_path, monkeypatch):
    """soffice.exe only starts soffice.bin: waiting on the launcher's output went on
    waiting for the worker. Nothing is read, and the whole tree is ended."""
    import sys
    import time

    t0 = time.time()
    code = office_suites._run_quiet([sys.executable, "-c", "import time; time.sleep(60)"], timeout_s=1.0)
    assert code is None and time.time() - t0 < 15


def test_libreoffice_takes_over_when_no_suite_answers(tmp_path, monkeypatch):
    src, dest = _files(tmp_path, "通知.docx")
    monkeypatch.setattr(office_suites, "_com_convert", lambda s, d, to: ("office_missing", ""))
    _fake_soffice(monkeypatch, tmp_path)
    assert office_suites.convert(src, dest) == ("", "LibreOffice")


def test_the_owners_office_is_the_failure_reported(tmp_path, monkeypatch):
    src, dest = _files(tmp_path)
    monkeypatch.setattr(office_suites, "_com_convert", lambda s, d, to: ("office_error:could_not_open", ""))
    monkeypatch.setattr(office_suites, "soffice", lambda: "")
    assert office_suites.convert(src, dest) == ("office_error:could_not_open", "")


def _convert(tmp_path, monkeypatch, name="通知.docx"):
    from app.files import workspace_policy

    src, _ = _files(tmp_path, name)
    monkeypatch.setattr(workspace_policy, "can_read", lambda p: True)
    monkeypatch.setattr(workspace_policy, "can_write", lambda p: True)
    return pdf_print._convert({"path": str(src)})


def test_with_nothing_installed_the_reply_names_the_free_way_on(tmp_path, monkeypatch):
    monkeypatch.setattr(office_suites, "_com_convert", lambda s, d, to: ("office_missing", ""))
    monkeypatch.setattr(office_suites, "soffice", lambda: "")
    r = _convert(tmp_path, monkeypatch)
    assert not r.success and r.error_type == "office_unavailable"
    assert "LibreOffice" in r.error_message and "app_install" in r.error_message and "先問" in r.error_message
    assert r.data["needs_program"] == "LibreOffice"


def test_an_old_office_that_failed_is_also_shown_the_way_on(tmp_path, monkeypatch):
    monkeypatch.setattr(office_suites, "_com_convert", lambda s, d, to: ("office_error:could_not_open", ""))
    monkeypatch.setattr(office_suites, "soffice", lambda: "")
    r = _convert(tmp_path, monkeypatch, "簡報.pptx")
    assert not r.success and "app_install" in r.error_message and "could_not_open" in r.error_message


def test_a_copy_made_by_another_suite_says_so(tmp_path, monkeypatch):
    def export(src, dest, to):
        from pypdf import PdfWriter

        w = PdfWriter()
        w.add_blank_page(width=200, height=200)
        with open(dest, "wb") as f:
            w.write(f)
        return "", "WPS"

    monkeypatch.setattr(office_suites, "convert", export)
    r = _convert(tmp_path, monkeypatch)
    assert r.success and r.verified and r.data["via"] == "WPS"
    assert "WPS" in r.summary and "略有不同" in r.summary


def test_the_programs_are_handed_a_copy_never_the_file_itself(tmp_path, monkeypatch):
    """WPS Spreadsheets rewrites four bytes of an .xls it opens read-only (measured on the owner's
    computer); a file the owner has open is locked. The copy keeps the file's name."""
    src = tmp_path / "聯絡表.xls"
    src.write_bytes(b"old binary")
    seen = []

    def com(copy, dest, to):
        seen.append(copy)
        assert copy != src and copy.name == src.name and copy.read_bytes() == b"old binary"
        return "office_missing", ""

    monkeypatch.setattr(office_suites, "_com_convert", com)
    monkeypatch.setattr(office_suites, "_libreoffice_convert", lambda copy, dest, to: seen.append(copy) or "office_missing")
    assert office_suites.convert(src, tmp_path / "out.pdf") == ("office_missing", "")
    assert seen[0] == seen[1] and not seen[0].exists() and not seen[0].parent.exists()
    assert src.read_bytes() == b"old binary"


# ── after the review of 2026-11-13 ───────────────────────────────────────────
# None of this could be seen on the computer the feature was built on (WPS only, no VBA):
# it is what real Microsoft Office does, read from its documentation and built against.

def test_macros_are_off_when_the_file_is_opened_and_the_owners_setting_is_put_back(tmp_path):
    """A program started by automation opens files with every macro enabled; reading an
    old .doc somebody sent would have run its Document_Open."""
    src, dest = _files(tmp_path, "報價單.doc")
    theirs = _App(open_files=1, visible=True)
    assert office_suites._with_a_suite(_Client({"Word.Application": theirs}), src, tmp_path / "報價單.docx",
                                       office_suites.MODERN)[0] == ""
    assert theirs.security_at_open == [3]                    # ForceDisable while the file opens
    assert theirs.AutomationSecurity == 1                     # their own setting afterwards


def test_a_program_without_the_macro_setting_still_converts(tmp_path):
    class _NoSetting(_App):
        @property
        def AutomationSecurity(self):
            raise AttributeError("no such member")

        @AutomationSecurity.setter
        def AutomationSecurity(self, value):
            if getattr(self, "_built", False):
                raise AttributeError("no such member")

    src, dest = _files(tmp_path, "通知.docx")
    app = _NoSetting()
    app._built = True
    assert office_suites._with_a_suite(_Client({"Word.Application": app}), src, dest) == ("", "Office")
    assert app.quit_called


@pytest.mark.parametrize("name, progid, at", [("合約.doc", "Word.Application", 4), ("帳.xls", "Excel.Application", 4)])
def test_a_password_is_given_so_a_protected_file_fails_instead_of_asking(tmp_path, name, progid, at):
    """The question for a password is not silenced by DisplayAlerts: the call waited three
    minutes on a screen nobody sees."""
    src, dest = _files(tmp_path, name)
    app = _App()
    office_suites._with_a_suite(_Client({progid: app}), src, dest)
    assert app.open_args[0][at] == office_suites._NO_PASSWORD
    assert app.open_args[0][2] is True                        # still read-only


def test_a_protected_file_is_said_to_be_protected(tmp_path):
    src, dest = _files(tmp_path, "合約.doc")
    why, _ = office_suites._with_a_suite(_Client({"Word.Application": _App(fail="The password is incorrect.")}), src, dest)
    assert why == "office_error:password_protected"


def test_a_file_the_owner_opened_in_it_meanwhile_is_not_closed(tmp_path):
    """Hidden and empty when the export began; while it ran the owner double-clicked a
    document and Office handed it to this program, which then shows a window."""
    src, dest = _files(tmp_path, "通知.docx")

    class _TakenOver(_Doc):
        def ExportAsFixedFormat(self, a, b):
            super().ExportAsFixedFormat(a, b)
            self.app.Visible = True                           # the owner's file arrived
            self.app.shelf.Count += 1

    class _Sh(_Shelf):
        def Open(self, *args):
            self.app.open_args.append(args)
            self.Count += 1
            self.app.opened = _TakenOver(self.app)
            self.app.docs.append(self.app.opened)
            return self.app.opened

    app = _App()
    app.shelf = app.Documents = _Sh(app, 0)
    assert office_suites._with_a_suite(_Client({"Word.Application": app}), src, dest) == ("", "Office")
    assert not app.quit_called and app.shelf.Count == 1       # theirs is still open
    assert app.DisplayAlerts == 7 and app.AutomationSecurity == 1


@pytest.mark.parametrize("name, progid", [("簡報.pptx", "PowerPoint.Application"), ("通知.docx", "Word.Application")])
def test_a_file_opened_without_a_handle_is_closed_before_the_program_quits(tmp_path, name, progid):
    """An Open that answers nothing may still have opened the file on the program's side;
    told to quit with it open, the program stayed running."""
    src, dest = _files(tmp_path, name)
    app = _App(opens_but_answers_nothing=True)
    why, _ = office_suites._with_a_suite(_Client({progid: app}), src, dest)
    assert why.startswith("office_error")
    assert app.quit_called and app.open_at_quit == 0


def test_a_read_only_file_leaves_no_copy_behind(tmp_path, monkeypatch):
    """The copy kept the read-only mark and could not be removed: a copy of the owner's
    document stayed in the temp folder for good."""
    import os
    import stat

    src = tmp_path / "唯讀合約.doc"
    src.write_bytes(b"old")
    os.chmod(src, stat.S_IREAD)
    seen = []
    monkeypatch.setattr(office_suites, "_com_convert", lambda copy, dest, to: (seen.append(copy), ("office_missing", ""))[1])
    monkeypatch.setattr(office_suites, "soffice", lambda: "")
    try:
        assert office_suites.convert(src, tmp_path / "out.pdf") == ("office_missing", "")
        assert seen and not seen[0].exists() and not seen[0].parent.exists()
    finally:
        os.chmod(src, stat.S_IWRITE)


def test_a_call_that_timed_out_cannot_write_or_remove_the_result_later(tmp_path, monkeypatch):
    """The programs write inside the work folder; only a call that finished in time has
    its file moved to where the result goes."""
    src, dest = _files(tmp_path, "通知.docx")
    places = []

    def timed_out(copy, made, to):
        places.append(made)
        return "office_timeout", ""

    def libre(copy, made, to):
        places.append(made)
        made.write_bytes(_WHOLE_PDF)
        return ""

    monkeypatch.setattr(office_suites, "_com_convert", timed_out)
    monkeypatch.setattr(office_suites, "_libreoffice_convert", libre)
    assert office_suites.convert(src, dest) == ("", "LibreOffice")
    assert dest.read_bytes() == _WHOLE_PDF
    assert all(dest.parent != place.parent for place in places)   # nobody was handed the real place


def test_a_program_that_never_came_back_is_ended_only_while_it_shows_nothing(monkeypatch):
    ended = []
    monkeypatch.setattr(office_suites, "_end_tree", ended.append)
    monkeypatch.setattr(office_suites, "_shows_a_window", lambda pid: pid == 22)
    monkeypatch.setattr(office_suites, "_processes", lambda: {11: ("wps.exe", 848), 22: ("wps.exe", 848)})
    office_suites._end_started({11: "wps.exe", 22: "wps.exe"}, only_hidden=True)
    assert ended == [11]


# --- review before 0.1.94: 「the program this call started」 ---------------------------------

_TABLE = {848: ("svchost.exe", 700), 4000: ("explorer.exe", 1),
          100: ("wps.exe", 4000),             # the owner's, open all along
          200: ("wps.exe", 848),              # started for this call's automation
          300: ("wps.exe", 4000),             # the owner opened it in the same second
          310: ("wps.exe", 300),              # a helper of the owner's
          320: ("et.exe", 848),               # another conversion's program
          330: ("wps.exe", 9999)}             # its parent cannot be told


def test_only_what_the_com_launcher_started_counts_as_ours(monkeypatch):
    """By name alone, a program the owner opened while CreateObject ran was 「started by this
    call」 - and the watcher ends what is in that list."""
    monkeypatch.setattr(office_suites, "_processes", lambda: dict(_TABLE))
    assert office_suites._launched_for_automation("WPS.EXE", {100}) == {200: "wps.exe"}
    assert office_suites._launched_for_automation("", {100}) == {}
    assert office_suites._pids("wps.exe") == {100, 200, 300, 310, 330}


def test_a_number_is_ended_only_while_it_is_still_that_program(monkeypatch):
    """A suite that failed and quit left its process number in the list; minutes later the
    number can belong to anything."""
    ended = []
    monkeypatch.setattr(office_suites, "_end_tree", ended.append)
    monkeypatch.setattr(office_suites, "_shows_a_window", lambda pid: False)
    monkeypatch.setattr(office_suites, "_processes", lambda: {400: ("notepad.exe", 4000), 500: ("wps.exe", 848)})
    office_suites._end_started({400: "winword.exe", 500: "wps.exe", 600: "et.exe"}, only_hidden=False)
    assert ended == [500]


def test_a_program_that_is_done_with_leaves_the_list(tmp_path, monkeypatch):
    src, dest = _files(tmp_path, "通知.docx")
    watch = {"started": {}, "opening": False, "stop": False}
    tables = iter([{100: ("winword.exe", 4000)},                                  # before
                   {100: ("winword.exe", 4000), 200: ("winword.exe", 848), 848: ("svchost.exe", 1)}])
    monkeypatch.setattr(office_suites, "_processes", lambda: next(tables))
    seen = []
    client = _Client({"Word.Application": _App()})
    real_opening = office_suites._opening

    class Opening(real_opening):
        def __enter__(self):
            seen.append(dict(watch["started"]))
            return super().__enter__()

    monkeypatch.setattr(office_suites, "_opening", Opening)
    assert office_suites._one_program(client, "Word.Application", "word", src, dest,
                                      exe="WINWORD.EXE", watch=watch) == ""
    assert seen == [{200: "winword.exe"}] and watch["started"] == {}


def test_a_question_ends_the_program_this_call_started_and_only_it(tmp_path, monkeypatch):
    """The watcher itself, with stand-ins: a window that stays while the file is being
    opened is a question; the program started for this call is ended, the result is
    「asked」, and nobody else's program is touched."""
    import time

    src, dest = _files(tmp_path, "機密.xls")
    ended = []

    def suite(client, s, d, to, *, watch):
        watch["started"][200] = "et.exe"
        watch["opening"] = True
        waited = 0.0
        while not ended and waited < 8:
            time.sleep(0.05)
            waited += 0.05
        return "office_error:COMError", ""

    import gc

    # The conversion thread collects garbage before it closes COM. In the whole suite that
    # collection, on a thread that is not the main one, frees Tk objects other tests left
    # and ends the run (0x80000003); the server process has no Tk.
    monkeypatch.setattr(gc, "collect", lambda *a: 0)
    monkeypatch.setattr(office_suites, "_with_a_suite", suite)
    monkeypatch.setattr(office_suites, "ASKS_AFTER_S", 0.3)
    monkeypatch.setattr(office_suites, "_shows_a_window", lambda pid: True)
    monkeypatch.setattr(office_suites, "_processes",
                        lambda: {200: ("et.exe", 848), 22732: ("et.exe", 4000), 848: ("svchost.exe", 1)})
    monkeypatch.setattr(office_suites, "_end_tree", ended.append)
    assert office_suites._com_convert(src, dest, office_suites.PDF) == (office_suites.ASKED, "")
    assert ended == [200]


@pytest.mark.parametrize("why", ["office_error:asked_a_question", "office_error:password_protected"])
def test_after_a_question_no_other_program_is_started(tmp_path, monkeypatch, why):
    src, dest = _files(tmp_path, "機密.xls")
    asked = []
    monkeypatch.setattr(office_suites, "_com_convert", lambda copy, made, to: (why, ""))
    monkeypatch.setattr(office_suites, "_libreoffice_convert", lambda *a: asked.append(a) or "")
    assert office_suites.convert(src, dest) == (why, "")
    assert not asked and not dest.exists()


def test_libreoffice_after_a_timeout_writes_where_the_abandoned_call_cannot_reach(tmp_path, monkeypatch):
    src, dest = _files(tmp_path, "通知.docx")
    places = []
    monkeypatch.setattr(office_suites, "_com_convert",
                        lambda copy, made, to: places.append(made) or ("office_timeout", ""))

    def libre(copy, made, to):
        places.append(made)
        made.write_bytes(_WHOLE_PDF)
        return ""

    monkeypatch.setattr(office_suites, "_libreoffice_convert", libre)
    assert office_suites.convert(src, dest) == ("", "LibreOffice")
    assert places[0].parent != places[1].parent


def _wrapped(tmp_path, name, *, encrypted):
    f = tmp_path / name
    body = b"\0" * 2000 + ("EncryptedPackage".encode("utf-16-le") if encrypted else b"WordDocument") + b"\0" * 500
    f.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + body)
    return f


def test_a_protected_modern_file_is_known_before_any_program_is_started(tmp_path, monkeypatch):
    """PowerPoint's Open takes no password to fail on, and a PowerPoint the owner has open
    would put the question inside their own window."""
    started = []
    monkeypatch.setattr(office_suites, "_com_convert", lambda *a: started.append(a) or ("", "Office"))
    src = _wrapped(tmp_path, "機密.pptx", encrypted=True)
    assert office_suites.ole_kind(src) == "encrypted"
    assert office_suites.convert(src, tmp_path / "機密.pdf") == (office_suites.PROTECTED, "")
    assert not started
    assert office_suites.ole_kind(_wrapped(tmp_path, "舊的.docx", encrypted=False)) == "old"
    assert office_suites.ole_kind(_wrapped(tmp_path, "舊的.doc", encrypted=True)) == ""     # not a modern name
    plain = tmp_path / "平常.docx"
    plain.write_bytes(b"PK\x03\x04 a zip")
    assert office_suites.ole_kind(plain) == ""


def test_an_old_file_under_a_modern_name_is_opened_as_what_it_is(tmp_path, monkeypatch):
    names = []

    def com(copy, made, to):
        names.append(copy.name)
        made.write_bytes(_WHOLE_PDF)
        return "", "Office"

    monkeypatch.setattr(office_suites, "_com_convert", com)
    src = _wrapped(tmp_path, "合約.docx", encrypted=False)
    assert office_suites.convert(src, tmp_path / "合約.pdf", opened_as=".doc") == ("", "Office")
    assert names == ["合約.doc"]


@pytest.mark.parametrize("command, exe", [
    ('"C:\\Program Files\\Microsoft Office\\root\\Office16\\WINWORD.EXE" /Automation',
     "C:\\Program Files\\Microsoft Office\\root\\Office16\\WINWORD.EXE"),
    ("C:\\PROGRA~2\\Kingsoft\\office6\\wpp.exe /Automation", "C:\\PROGRA~2\\Kingsoft\\office6\\wpp.exe"),
    ("C:\\Program Files\\WPS Office\\office6\\wps.exe -Embedding", "C:\\Program Files\\WPS Office\\office6\\wps.exe"),
    ("C:\\Office\\EXCEL.EXE", "C:\\Office\\EXCEL.EXE"),
])
def test_the_program_file_is_read_from_any_command(command, exe):
    assert office_suites._program_of(command) == exe
