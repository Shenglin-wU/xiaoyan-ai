"""Open 小言: get the local environment ready, start the service and the ball.

Run by the bundled, signed pythonw.exe (XiaoyanLauncher.pyw); standard library only.
Replaces LaunchXiaoyan.vbs + StartXiaoyan.ps1 (2026-11-20, see app/bootstrap/__init__).

One launcher at a time: a named lock is taken before anything else and held until the
ball answers. A second click while the first launcher works brings its window forward
and leaves; a click after it finished finds the ball up and only asks it to show itself.
Holding the lock until the ball answers is what keeps a second window away: the old
launcher let go as soon as it had STARTED the ball, and a click in the seconds the ball
took to appear ran the whole preparation again in a second progress window
(owner, 2026-11-20).
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import autostart, procs, user_data
from .progress_window import (IDIGNORE, IDRETRY, MB_ABORTRETRYIGNORE, MB_ICONERROR,
                              MB_ICONWARNING, MB_OK, ProgressWindow, bring_forward, find_existing)

LOCK_NAME = "Local\\XiaoyanAI.Launcher"
HOST = "127.0.0.1"
SERVICE_PORT = 8800
ORB_PORT = 8806
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
BALL_WAIT_S = 45            # how long the window stays for the ball to appear
SERVICE_WAIT_S = 50
PIP_COMMON = ["--disable-pip-version-check", "--no-warn-script-location", "--prefer-binary",
              "--progress-bar", "off", "--retries", "3"]
WINDOW_TITLE = "小言 AI 正在準備"


# ------------------------------------------------------------------ the lock ------------
class InstanceLock:
    """A named Windows mutex; owned by this process until released or it exits."""

    def __init__(self, name: str = LOCK_NAME):
        self.name = name
        self.handle = None
        self.owned = False

    def acquire(self, wait_ms: int = 0) -> bool:
        if sys.platform != "win32":
            self.owned = True
            return True
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.WaitForSingleObject.restype = ctypes.c_uint32
        self._k32 = k32
        self.handle = k32.CreateMutexW(None, False, self.name)
        if not self.handle:
            return False
        result = k32.WaitForSingleObject(self.handle, wait_ms)
        # WAIT_OBJECT_0 or WAIT_ABANDONED (a launcher that ended without letting go)
        self.owned = result in (0, 0x80)
        return self.owned

    def release(self) -> None:
        if self.owned and self.handle:
            self._k32.ReleaseMutex.argtypes = [ctypes.c_void_p]
            self._k32.ReleaseMutex(self.handle)
        self.owned = False


def another_launcher_is_working() -> bool:
    """Called when the lock is taken: bring the working launcher's window forward
    (waiting a moment for it to appear) and say nothing else - no second window."""
    deadline = time.time() + 4.0
    while time.time() < deadline:
        hwnd = find_existing()
        if hwnd:
            bring_forward(hwnd)
            return True
        time.sleep(0.15)
    return False


# ------------------------------------------------------------------ small checks --------
def port_open(port: int, timeout: float = 0.3) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=timeout):
            return True
    except OSError:
        return False


def ask_ball_to_show(timeout: float = 0.3) -> bool:
    try:
        with socket.create_connection((HOST, ORB_PORT), timeout=timeout) as s:
            s.sendall(b"show\n")
        return True
    except OSError:
        return False


def get_json(url: str, timeout: float = 2.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 - local only
            return json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError):
        return None


def healthy(timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{SERVICE_PORT}/healthz", timeout=timeout) as r:  # noqa: S310
            return 200 <= r.status < 500
    except OSError:
        return False


def md5_of(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest().upper()   # noqa: S324 - a change stamp


def _same_path(a, b) -> bool:
    try:
        return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))
    except (TypeError, ValueError):
        return False


class Install:
    """Paths of one install (or a development tree)."""

    def __init__(self, root: Path, packaged: bool):
        self.root = Path(root).resolve()
        self.packaged = packaged
        self.data = Path(os.environ["XIAOYAN_DATA_ROOT"])
        self.logs = self.data / "logs"
        self.setup_log = self.logs / "first-run-setup.log"
        req = self.root / "requirements-runtime.txt"
        self.req = req if req.is_file() else self.root / "requirements.txt"
        self.voice_req = self.root / "requirements-voice.txt"
        self.stamp = self.data / ".req.stamp"
        self.voice_stamp = self.data / ".voice.req.stamp"
        self.voice_model_stamp = self.data / ".voice.model.stamp"
        self.ca_bundle = self.data / "win-ca-bundle.pem"
        self.venv = self.root / ".venv"
        self.venv_python = self.venv / "Scripts" / "python.exe"
        self.python = self.venv_python
        self.pythonw = self.venv / "Scripts" / "pythonw.exe"

    def log(self, text: str) -> None:
        try:
            self.logs.mkdir(parents=True, exist_ok=True)
            with open(self.setup_log, "a", encoding="utf-8") as f:
                f.write(text.rstrip("\n") + "\n")
        except OSError:
            pass

    def note_step(self, text: str) -> None:
        self.log(f"[{datetime.now().strftime('%Y-%m-%dT%H:%M:%S')}] {text}")


def already_open(inst: Install) -> bool:
    """小言 is up and nothing waits to be installed: ask the ball forward, that is all."""
    if not ask_ball_to_show():
        return False
    try:
        if not inst.stamp.is_file() or inst.stamp.read_text(encoding="ascii").strip() != md5_of(inst.req):
            return False                                    # an update's packages are waiting
    except OSError:
        return False
    identity = get_json(f"http://{HOST}:{SERVICE_PORT}/api/status", timeout=3)
    if identity is None:
        # The ball is up but the service did not answer in time: a busy service still
        # listens (leave it to its supervisor); a service that is gone needs the start.
        return port_open(SERVICE_PORT, 0.5)
    try:
        if not (_same_path(identity.get("project_root_hint"), inst.root)
                and _same_path((identity.get("paths") or {}).get("data_root"), inst.data)):
            return False
    except AttributeError:
        return False
    built = inst.root / "build_info.json"
    if built.is_file():
        try:
            version = json.loads(built.read_text(encoding="utf-8")).get("release_version")
        except (OSError, ValueError):
            version = None
        if version and str(identity.get("release_version")) != str(version):
            return False                                    # newer files under an older service
    return True


# ------------------------------------------------------------------ the work ------------
class SetupError(Exception):
    pass


def _activity(out_log: Path) -> str:
    try:
        with open(out_log, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 4000))
            lines = f.read().decode("utf-8", "replace").splitlines()[-8:]
    except OSError:
        return ""
    for line in reversed(lines):
        s = line.strip()
        if s.startswith("Downloading "):
            return "正在下載 " + s.split()[1].split("/")[-1]
        if s.startswith("Collecting "):
            return "正在確認 " + s.split()[1]
        if s.startswith("Installing collected packages"):
            return "正在安裝下載好的套件"
        if s.startswith("Successfully installed"):
            return "套件安裝完成，正在收尾"
    return ""


class Setup:
    def __init__(self, inst: Install, ui: ProgressWindow):
        self.inst = inst
        self.ui = ui
        self.env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")

    # ---- steps ----------------------------------------------------------------------
    def step(self, text: str, percent: float) -> None:
        self.ui.set_step(text, percent)
        self.inst.note_step(text)

    def _wait(self, proc: subprocess.Popen, text: str, out_log: Path | None, timeout_s: int) -> int:
        started = time.time()
        hint = self.ui.detail
        try:
            while proc.poll() is None:
                time.sleep(0.3)
                elapsed = int(time.time() - started)
                if elapsed >= 3:
                    if out_log is not None:
                        act = _activity(out_log)
                        self.ui.set_detail(f"已進行 {elapsed // 60} 分 {elapsed % 60:02d} 秒"
                                           f"{'：' + act if act else ''}。網路慢時這一步會比較久，請不要關閉。")
                    else:
                        self.ui.set_detail(f"正在檢查本機元件（{elapsed} 秒）…")
                if timeout_s and elapsed >= timeout_s:
                    procs.terminate_tree(proc.pid)
                    self.inst.log(f"timeout after {elapsed}s: {text}")
                    raise SetupError(f"步驟逾時：{text}\n\n已經等了 {timeout_s // 60} 分鐘還沒完成，"
                                     "可能是網路太慢或下載來源暫時連不上。請確認網路後重新開啟小言，"
                                     "已下載好的部分會保留，不會從頭再來。")
            return proc.returncode
        finally:
            self.ui.set_detail(hint)

    def run(self, text: str, percent: float, args: list[str], timeout_s: int = 1500) -> None:
        self.step(text, percent)
        self.inst.logs.mkdir(parents=True, exist_ok=True)
        tag = os.urandom(8).hex()
        out_log, err_log = self.inst.logs / f"setup-out-{tag}.log", self.inst.logs / f"setup-err-{tag}.log"
        with open(out_log, "wb") as out, open(err_log, "wb") as err:
            proc = subprocess.Popen(args, cwd=self.inst.root, env=self.env, stdout=out, stderr=err,
                                    stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
            code = self._wait(proc, text, out_log, timeout_s)
        self.inst.log(f"exit={code} args={subprocess.list2cmdline(args)}")
        tail_out = _tail(out_log, 40)
        tail_err = _tail(err_log, 40)
        for t in (tail_out, tail_err):
            if t:
                self.inst.log(t)
        if code != 0:
            tail = _tail(err_log, 14) or _tail(out_log, 14)
            raise SetupError(f"步驟失敗：{text}" + (f"\n\n{tail}" if tail else ""))

    def check(self, args: list[str], timeout_s: int = 300) -> bool:
        try:
            proc = subprocess.Popen(args, cwd=self.inst.root, env=self.env, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                    creationflags=NO_WINDOW)
            return self._wait(proc, "check", None, timeout_s) == 0
        except (OSError, SetupError):
            return False

    def py(self, *args: str) -> list[str]:
        return [str(self.inst.python), "-X", "utf8", *args]

    # ---- python + environment -------------------------------------------------------
    _TK_OK = "import sys, tkinter; sys.exit(0 if (3,11) <= sys.version_info[:2] <= (3,12) else 1)"

    def base_candidates(self) -> list[Path]:
        items = [self.inst.root / "python311" / "python.exe"]
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            items += [Path(local) / "Programs" / "Python" / "Python311" / "python.exe",
                      Path(local) / "Programs" / "Python" / "Python312" / "python.exe"]
        try:
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, r"Software\Python\PythonCore") as core:
                        for i in range(winreg.QueryInfoKey(core)[0]):
                            ver = winreg.EnumKey(core, i)
                            try:
                                with winreg.OpenKey(core, ver + r"\InstallPath") as ip:
                                    root = winreg.QueryValueEx(ip, "")[0]
                                    items.append(Path(root) / "python.exe")
                            except OSError:
                                continue
                except OSError:
                    continue
        except ImportError:
            pass
        base = Path(getattr(sys, "_base_executable", "") or sys.executable)
        items.append(base.with_name("python.exe"))
        seen, out = set(), []
        for p in items:
            key = os.path.normcase(str(p))
            if key not in seen:
                seen.add(key)
                out.append(p)
        return out

    def ensure_python(self) -> None:
        inst = self.inst
        if inst.venv_python.is_file() and self.check(self.py("-c", self._TK_OK)):
            return
        base = next((p for p in self.base_candidates()
                     if p.is_file() and self.check([str(p), "-X", "utf8", "-c", self._TK_OK])), None)
        if base is None:
            # The installer always carries its own Python; nothing is downloaded and run.
            raise SetupError("小言內建的 Python 執行環境無法啟動。\n\n請重新執行小言安裝檔修復，"
                             "或到 twfzai.com 下載最新版安裝。")
        if inst.venv.exists():
            shutil.rmtree(inst.venv, ignore_errors=True)
        # A new environment holds no packages, whatever the stamps of an earlier one say.
        for stamp in (inst.stamp, inst.voice_stamp):
            stamp.unlink(missing_ok=True)
        self.run("建立小言專用 Python 套件環境…", 22, [str(base), "-X", "utf8", "-m", "venv", str(inst.venv)])
        if not self.check(self.py("-c", self._TK_OK)):
            raise SetupError("小言專用 Python 套件環境建立後無法啟動或缺少視窗元件。")

    def ensure_pip(self) -> None:
        if self.check(self.py("-m", "pip", "--version")):
            return
        # pip comes with Python itself (ensurepip); nothing is fetched from the internet.
        self.run("安裝 Python 套件管理器…", 28, self.py("-m", "ensurepip", "--upgrade", "--default-pip"))
        if not self.check(self.py("-m", "pip", "--version")):
            raise SetupError("Python 套件管理器安裝後仍無法啟動。")

    RUNTIME_PACKAGES = ("import fastapi, uvicorn, jinja2, playwright, keyring, cryptography, openpyxl, "
                        "docx, pptx, PIL, numpy, cv2, av")
    RUNTIME_IMPORTS = ("import fastapi, uvicorn, jinja2, playwright, keyring, cryptography; import app.main; "
                       "import app.orb.app; import app.tools.office; import app.tools.media")
    VOICE_IMPORTS = "import numpy, sounddevice, faster_whisper, edge_tts, opencc, pypinyin"

    def ensure_packages(self) -> None:
        inst = self.inst
        self.step("準備網路憑證設定…", 32)
        self.check(self.py(str(inst.root / "scripts" / "win_ca_bundle.py"), str(inst.ca_bundle)))
        if inst.ca_bundle.is_file():
            self.env["PIP_CERT"] = str(inst.ca_bundle)

        self.step("檢查套件版本…", 38)
        want = md5_of(inst.req)
        have = inst.stamp.read_text(encoding="ascii").strip() if inst.stamp.is_file() else ""
        need = have != want
        # The stamp lives in the data folder, which survives an uninstall; the packages do
        # not. Trust the packages themselves (2026-11-03, 「No module named playwright」).
        if not need and not self.check(self.py("-c", self.RUNTIME_PACKAGES)):
            need = True
        if need and have:
            self.ui.set_title("小言更新好了，正在準備新版")
            self.ui.set_detail("更新後第一次啟動要下載新版需要的套件，可能要幾分鐘。"
                               "請不要關閉這個視窗，也不用再開一次小言，好了會自己出現。")
        if not need:
            return
        pip = self.py("-m", "pip", "install", *PIP_COMMON, "--timeout", "60", "-r", str(inst.req))
        try:
            self.run("下載並安裝小言需要的套件…", 46, pip + ["--use-feature=truststore"])
        except SetupError:
            if not self.check(self.py("-c", self.RUNTIME_IMPORTS)):
                self.run("重新嘗試安裝套件…", 50, pip)
            else:
                inst.log("pip install returned a non-zero code, but runtime imports are usable; continuing.")
        if not self.check(self.py("-m", "pip", "check")):
            raise SetupError("Python 套件相依性檢查失敗，請查看詳細紀錄。")
        if not self.check(self.py("-c", self.RUNTIME_IMPORTS)):
            raise SetupError("小言必要套件載入失敗，請查看詳細紀錄。")
        inst.stamp.write_text(want, encoding="ascii")

    def ensure_voice(self) -> None:
        inst = self.inst
        if not inst.voice_req.is_file():
            raise SetupError("找不到語音套件清單 requirements-voice.txt，請重新下載最新版小言安裝檔。")
        self.step("檢查語音套件版本…", 56)
        want = md5_of(inst.voice_req)
        have = inst.voice_stamp.read_text(encoding="ascii").strip() if inst.voice_stamp.is_file() else ""
        need = have != want or not self.check(self.py("-c", self.VOICE_IMPORTS))
        if need:
            pip = self.py("-m", "pip", "install", *PIP_COMMON, "--timeout", "90", "-r", str(inst.voice_req))
            try:
                self.run("下載並安裝小言語音套件…", 60, pip + ["--use-feature=truststore"])
            except SetupError:
                if not self.check(self.py("-c", self.VOICE_IMPORTS)):
                    self.run("重新嘗試安裝語音套件…", 62, pip)
                else:
                    inst.log("voice pip install returned a non-zero code, but voice imports are usable; continuing.")
            if not self.check(self.py("-c", self.VOICE_IMPORTS)):
                raise SetupError("小言語音套件載入失敗，請查看詳細紀錄。")
            inst.voice_stamp.write_text(want, encoding="ascii")

        model = os.environ.get("XIAOYAN_WHISPER_MODEL", "")
        if not model:
            out = subprocess.run(self.py("-c", "from app.voice.stt.model_selection import select_whisper_model; "
                                               "print(select_whisper_model())"),
                                 cwd=inst.root, env=self.env, capture_output=True, text=True,
                                 creationflags=NO_WINDOW, timeout=120)
            lines = [ln.strip() for ln in (out.stdout or "").splitlines() if ln.strip()]
            if out.returncode != 0 or not lines:
                raise SetupError(f"無法依這台電腦的效能選擇語音模型，錯誤碼：{out.returncode}")
            model = lines[-1]
        current = inst.voice_model_stamp.read_text(encoding="ascii").strip() if inst.voice_model_stamp.is_file() else ""
        if current != model:
            self.env["XIAOYAN_MODEL_DOWNLOAD_NAME"] = model
            self.env["XIAOYAN_MODEL_DOWNLOAD_ROOT"] = str(inst.data / "whisper_models")
            code = ("import os, numpy as np; from faster_whisper import WhisperModel as W; "
                    "m=W(os.environ['XIAOYAN_MODEL_DOWNLOAD_NAME'], device='cpu', compute_type='int8', "
                    "download_root=os.environ['XIAOYAN_MODEL_DOWNLOAD_ROOT']); "
                    "list(m.transcribe(np.zeros(1600, dtype=np.float32), language='zh', beam_size=1, "
                    "vad_filter=False)[0]); print('voice model ready and warmed')")
            self.run("下載並準備小言語音辨識模型…", 66, self.py("-c", code), 1800)
            inst.voice_model_stamp.write_text(model, encoding="ascii")

    def ensure_browser_part(self) -> None:
        check = ("from playwright.sync_api import sync_playwright; p=sync_playwright().start(); "
                 "exe=p.chromium.executable_path; p.stop(); import os,sys; sys.exit(0 if os.path.exists(exe) else 1)")
        if not self.check(self.py("-c", check)):
            self.run("下載小言操作網頁需要的瀏覽器元件…", 74, self.py("-m", "playwright", "install", "chromium"))

    # ---- service + ball -------------------------------------------------------------
    def clear_other_service(self) -> None:
        """Something else of ours holds the port (another install, or a service from
        before the supervisor): end it - only when it is plainly 小言."""
        identity = get_json(f"http://{HOST}:{SERVICE_PORT}/api/status", timeout=4)
        if identity is None:
            return                               # busy, or not ours to judge: never end it on a guess
        if _same_path(identity.get("project_root_hint"), self.inst.root) \
                and _same_path((identity.get("paths") or {}).get("data_root"), self.inst.data):
            return
        pid = procs.listening_pid(SERVICE_PORT)
        if not pid:
            return
        table = procs.snapshot()
        target, cur = pid, pid
        for _ in range(8):                       # climb to the supervisor that owns it
            line = procs.command_line(cur)
            if "app.runtime.supervisor" in line:
                target = cur
                break
            parent = table.get(cur, (0, ""))[0]
            if not parent or parent == cur:
                break
            cur = parent
        line = procs.command_line(target)
        ours = ("app.runtime.supervisor" in line or "uvicorn app.main:app" in line) and \
            (str(self.inst.root).lower() in line.lower() or "xiaoyanai" in line.lower())
        if not ours:
            raise SetupError("本機 8800 埠被其他程式占用，為避免誤關程式，小言已停止啟動。")
        self.step("清理舊的小言背景程序…", 82)
        procs.terminate_tree(target)
        time.sleep(0.9)

    def start_service(self) -> None:
        if healthy():
            self.clear_other_service()
        if healthy():
            return
        self.step("啟動小言背景守護服務…", 86)
        running = self.check(self.py("-c", "from app.runtime import service_manager; "
                                           "raise SystemExit(0 if service_manager.is_running() else 1)"))
        if not running:
            logs = self.inst.logs
            with open(logs / "server.log", "ab") as out, open(logs / "server-error.log", "ab") as err:
                subprocess.Popen(self.py("-m", "app.runtime.supervisor"), cwd=self.inst.root, env=self.env,
                                 stdout=out, stderr=err, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        deadline = time.time() + SERVICE_WAIT_S
        while time.time() < deadline:
            if healthy(1.0):
                return
            time.sleep(1.0)
        raise SetupError("小言背景服務啟動逾時，請查看 " + str(self.inst.logs / "server-error.log"))

    def start_ball(self) -> None:
        self.step("開啟小言對話球…", 96)
        if not ask_ball_to_show():
            pyw = self.inst.pythonw if self.inst.pythonw.is_file() else self.inst.python
            subprocess.Popen([str(pyw), "-m", "app.orb"], cwd=self.inst.root, env=self.env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            # The lock is held until the ball answers: before, it was let go the moment the
            # ball was STARTED, and a click while the ball was still coming up got a second
            # progress window (owner, 2026-11-20).
            deadline = time.time() + BALL_WAIT_S
            while time.time() < deadline and not port_open(ORB_PORT, 0.25):
                time.sleep(0.25)
        self.step("完成，正在開啟小言。", 100)
        time.sleep(0.5)

    # ---- all ------------------------------------------------------------------------
    def voice_with_retry(self) -> None:
        while True:
            try:
                self.ensure_voice()
                return
            except SetupError as e:
                self.inst.log(f"voice setup failed: {e}")
                choice = self.ui.message(
                    "語音元件準備失敗。\n\n" + str(e) + "\n\n你可以按「重試」再試一次；如果目前網路較慢或套件來源"
                    "暫時失敗，也可以按「忽略」先進入小言，之後再用「安裝語音引擎」補裝。\n\n詳細紀錄：\n"
                    + str(self.inst.setup_log),
                    "小言 AI 語音準備", MB_ABORTRETRYIGNORE | MB_ICONWARNING)
                if choice == IDRETRY:
                    continue
                if choice == IDIGNORE:
                    self.step("略過語音元件，先開啟小言文字功能…", 68)
                    self.inst.log("voice setup skipped by user; continuing with text mode.")
                    return
                raise

    def all(self) -> bool:
        self.ui.set_detail("第一次啟動需要下載並設定本機環境，請保持網路連線，可能需要幾分鐘。"
                           if not self.inst.stamp.is_file() else "請稍等，馬上就好。")
        try:
            self.step("檢查小言本機執行環境…", 8)
            autostart.install(self.inst.root)
            self.ensure_python()
            self.ensure_pip()
            self.ensure_packages()
            self.voice_with_retry()
            self.ensure_browser_part()
            self.start_service()
            self.start_ball()
            return True
        except Exception as e:  # noqa: BLE001 - every failure is said, never swallowed
            message = str(e) if isinstance(e, SetupError) else f"{type(e).__name__}: {e}"
            self.inst.log("setup failed: " + message)
            self.ui.set_step("準備失敗", 100)
            self.ui.set_detail("詳細紀錄：" + str(self.inst.setup_log))
            self.ui.message(message + "\n\n詳細紀錄：\n" + str(self.inst.setup_log), "小言 AI",
                            MB_OK | MB_ICONERROR)
            return False


def _tail(path: Path, lines: int) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]).strip()
    except OSError:
        return ""


# ------------------------------------------------------------------ demo (tests) --------
def _demo_work(seconds: float, ball_port: int | None) -> Callable[[ProgressWindow], None]:
    def work(ui: ProgressWindow) -> None:
        steps = [("檢查小言本機執行環境…", 8), ("檢查套件版本…", 38), ("啟動小言背景守護服務…", 86),
                 ("開啟小言對話球…", 96)]
        for text, pct in steps:
            ui.set_step(text, pct)
            time.sleep(seconds / len(steps))
        if ball_port:
            deadline = time.time() + BALL_WAIT_S
            while time.time() < deadline and not port_open(ball_port, 0.25):
                time.sleep(0.25)
        ui.set_step("完成，正在開啟小言。", 100)
        time.sleep(0.4)
    return work


# ------------------------------------------------------------------ entry --------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="XiaoyanLauncher")
    ap.add_argument("--packaged", action="store_true")
    ap.add_argument("--autostart", choices=["install", "remove"])
    ap.add_argument("--stop", action="store_true", help="stop the running 小言 (install / uninstall)")
    ap.add_argument("--demo", type=float, help="show the window for N seconds; no setup (tests)")
    ap.add_argument("--demo-ball-port", type=int)
    ap.add_argument("--demo-lock", default=LOCK_NAME + ".demo")
    args = ap.parse_args(argv)
    root = Path(__file__).resolve().parents[2]

    if args.autostart:
        ok = autostart.install(root) if args.autostart == "install" else autostart.remove()
        return 0 if ok else 1
    if args.stop:
        from . import stop
        stop.stop_install(root)
        return 0

    lock = InstanceLock(args.demo_lock if args.demo is not None else LOCK_NAME)
    if not lock.acquire(0):
        another_launcher_is_working()
        return 0
    try:
        icon = root / "app" / "orb" / "orb.ico"
        if args.demo is not None:
            data_env = os.environ.get("XIAOYAN_DATA_ROOT")
            ProgressWindow(icon, Path(data_env) if data_env else None).run(
                _demo_work(args.demo, args.demo_ball_port))
            return 0
        packaged = args.packaged or (root / "python311" / "python.exe").is_file()
        data = user_data.configure(root, packaged)
        inst = Install(root, packaged)
        if already_open(inst):
            return 0
        result = {"ok": False}

        def work(ui: ProgressWindow) -> None:
            result["ok"] = Setup(inst, ui).all()

        ProgressWindow(icon, data).run(work)
        return 0 if result["ok"] else 1
    finally:
        lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
