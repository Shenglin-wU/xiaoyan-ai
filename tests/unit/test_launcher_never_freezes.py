"""The launcher (app/bootstrap/launcher.py): never frozen, never twice, says what it does.

「我發現別的電腦從別的版本更新會卡住，停很久」 - steps that waited with no end and no word;
「點了兩次出現兩個進度條」 (owner, 2026-11-20) - the lock was let go as soon as the ball
was STARTED, so a click while it was coming up ran the whole preparation again.
"""
from __future__ import annotations

import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.bootstrap import launcher


class FakeUI:
    def __init__(self):
        self.steps, self.details, self.titles, self.messages = [], [], [], []
        self._detail = ""

    def set_step(self, text, percent):
        self.steps.append((text, percent))

    def set_detail(self, text):
        self._detail = text
        self.details.append(text)

    @property
    def detail(self):
        return self._detail

    def set_title(self, text):
        self.titles.append(text)

    def message(self, text, title="", flags=0):
        self.messages.append(text)
        return launcher.IDIGNORE


@pytest.fixture()
def inst(tmp_path, monkeypatch):
    root, data = tmp_path / "prog", tmp_path / "data"
    root.mkdir()
    data.mkdir()
    (root / "requirements-runtime.txt").write_text("fastapi\n")
    monkeypatch.setenv("XIAOYAN_DATA_ROOT", str(data))
    return launcher.Install(root, packaged=False)


def test_a_step_says_how_long_and_what_it_fetches_and_has_a_limit(inst):
    ui = FakeUI()
    setup = launcher.Setup(inst, ui)
    script = ("import sys,time; print('Collecting fastapi', flush=True); "
              "print('Downloading https://x/numpy-2.2.6-cp311-win_amd64.whl', flush=True); time.sleep(30)")
    t0 = time.time()
    with pytest.raises(launcher.SetupError) as err:
        setup.run("下載並安裝小言需要的套件…", 46, [sys.executable, "-c", script], timeout_s=4)
    assert time.time() - t0 < 12
    assert "步驟逾時" in str(err.value)
    assert any("已進行 0 分" in d and "numpy-2.2.6" in d for d in ui.details)
    assert ui.steps[0] == ("下載並安裝小言需要的套件…", 46)
    assert "下載並安裝小言需要的套件" in inst.setup_log.read_text(encoding="utf-8")


def test_a_failed_step_says_its_last_lines(inst):
    setup = launcher.Setup(inst, FakeUI())
    with pytest.raises(launcher.SetupError) as err:
        setup.run("試一步", 10, [sys.executable, "-c", "import sys; sys.stderr.write('ERROR: no wheel'); sys.exit(3)"])
    assert "no wheel" in str(err.value)


def test_pip_progress_bars_are_off():
    assert launcher.PIP_COMMON[launcher.PIP_COMMON.index("--progress-bar") + 1] == "off"


def test_the_first_start_after_an_update_says_so(inst, monkeypatch):
    ui = FakeUI()
    setup = launcher.Setup(inst, ui)
    inst.stamp.write_text("OLDHASH")
    ran = []
    monkeypatch.setattr(setup, "check", lambda args, timeout_s=300: True)
    monkeypatch.setattr(setup, "run", lambda text, pct, args, timeout_s=1500: ran.append(text))
    setup.ensure_packages()
    assert ui.titles == ["小言更新好了，正在準備新版"]
    assert any("不用再開一次小言" in d for d in ui.details)
    assert ran and inst.stamp.read_text().strip() == launcher.md5_of(inst.req)


def test_the_window_stays_until_the_ball_answers(inst, monkeypatch):
    """The lock is let go only after this returns; it must wait for the ball."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    monkeypatch.setattr(launcher, "ORB_PORT", port)
    started = []
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **k: started.append(a))
    monkeypatch.setattr(launcher, "ask_ball_to_show", lambda timeout=0.3: False)
    threading.Timer(1.5, lambda: srv.listen(4)).start()
    t0 = time.time()
    launcher.Setup(inst, FakeUI()).start_ball()
    srv.close()
    assert started and time.time() - t0 >= 1.4


def test_a_second_launcher_leaves_while_the_first_holds_the_lock(tmp_path):
    name = f"Local\\XiaoyanAI.Test.{time.time_ns()}"
    holder = subprocess.Popen([sys.executable, "-c",
                               "import sys,time; sys.path.insert(0, sys.argv[2]); "
                               "from app.bootstrap.launcher import InstanceLock; "
                               "l=InstanceLock(sys.argv[1]); print(l.acquire(0), flush=True); time.sleep(4)",
                               name, str(Path(launcher.__file__).resolve().parents[2])],
                              stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "True"
        second = launcher.InstanceLock(name)
        assert second.acquire(0) is False
    finally:
        holder.kill()
        holder.wait()
    # A launcher that ended without letting go does not block the next one.
    third = launcher.InstanceLock(name)
    assert third.acquire(500) is True
    third.release()


def test_no_check_or_step_runs_through_a_shell_or_powershell():
    text = Path(launcher.__file__).read_text(encoding="utf-8").lower()
    assert "powershell" not in text.split('"""', 2)[-1]
    assert "shell=true" not in text
