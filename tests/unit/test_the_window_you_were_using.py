"""「我現在最前面的是哪個程式」 is asked in 小言's own panel, which is therefore the
foreground window; the answer was 「a Python window titled tk」. The answer is the
window the owner was using: the next one down that is not 小言's."""
from __future__ import annotations

from app import paths
from app.desktop import worker

OURS = {"title": "tk", "process_name": "pythonw.exe",
        "process_path": str(paths.PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe")}
CHROME = {"title": "Gmail - Google Chrome", "process_name": "chrome.exe",
          "process_path": r"C:\Program Files\Google\Chrome\Application\chrome.exe"}
SOMEONE_ELSES_PYTHON = {"title": "tk", "process_name": "pythonw.exe",
                        "process_path": r"C:\Python311\pythonw.exe"}


def test_only_windows_run_from_our_own_folder_are_ours():
    assert worker.is_xiaoyan_window(OURS)
    assert not worker.is_xiaoyan_window(CHROME)
    assert not worker.is_xiaoyan_window(SOMEONE_ELSES_PYTHON)
    assert not worker.is_xiaoyan_window({"title": "x"})


def test_the_answer_is_the_window_behind_the_panel(monkeypatch):
    monkeypatch.setattr(worker.win, "get_foreground", lambda: dict(OURS))
    monkeypatch.setattr(worker.win, "list_windows", lambda max_windows=40: [dict(OURS), dict(CHROME)])

    r = worker._get_active_window({})

    assert r["success"] and r["title"] == "Gmail - Google Chrome"
    assert r["behind_xiaoyan"] is True


def test_another_foreground_window_is_reported_as_it_is(monkeypatch):
    monkeypatch.setattr(worker.win, "get_foreground", lambda: dict(CHROME))
    r = worker._get_active_window({})
    assert r["title"] == "Gmail - Google Chrome" and not r.get("behind_xiaoyan")
