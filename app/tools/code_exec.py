"""程式執行工具 — 讓小言自己寫小工具/腳本並在本機執行(能力④『寫程式並執行』)。

安全設計:
- 高風險(risk_level='high')→ 安全政策要求『每次執行前先請使用者確認』,不會自動亂跑。
- 子行程執行,Python 隔離模式(-I:不吃使用者 site/環境變數),獨立暫存工作目錄,
  逾時強制中止(預設 20s,XIAOYAN_CODE_TIMEOUT 可調)——中止的是【整棵行程樹】,
  腳本自己再開的子行程也一起結束,不會讓逾時變成空話。
- 輸出一律 UTF-8:`-X utf8` 是命令列旗標,-I 照樣生效(PYTHONIOENCODING/PYTHONUTF8
  是環境變數,-I 會忽略),所以繁中/簡體/emoji 都能正確印出、正確讀回。
- 誠實回報:真的把 stdout/stderr/returncode 帶回;程式出錯不假裝成功(returncode!=0
  會如實標示),輸出太長被截掉會明說,讓模型看到錯誤自己修。
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from app import paths
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_TIMEOUT = max(3, int(os.environ.get("XIAOYAN_CODE_TIMEOUT", "20")))

# What the model is shown (characters, from the END of the output - where results
# and tracebacks are) and what is ever held in memory while reading (bytes).
_STDOUT_CHARS = 8000
_STDERR_CHARS = 4000
_CAPTURE_BYTES = 256 * 1024
# After the process ends (or is killed), how long to wait for the pipes to drain.
_DRAIN_GRACE_S = 2.0

_CREATE_NO_WINDOW = 0x08000000
_CREATE_SUSPENDED = 0x00000004


def _available() -> bool:
    return bool(sys.executable)


def _workdir() -> Path:
    d = paths.DATA_ROOT / "workspace" / "code_runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


class _TailCapture:
    """Drain one pipe on a thread, keeping at most `cap` bytes (the latest ones).

    A chatty script can print gigabytes; they are read (so the child never blocks
    on a full pipe) and dropped, never accumulated in the server."""

    def __init__(self, stream, cap: int = _CAPTURE_BYTES):
        self._stream = stream
        self._cap = cap
        self._buf = bytearray()
        self.total = 0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        try:
            fd = self._stream.fileno()
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                self.total += len(chunk)
                self._buf += chunk
                if len(self._buf) > self._cap:
                    del self._buf[: len(self._buf) - self._cap]
        except Exception:  # noqa: BLE001 - a closed pipe just ends the capture
            pass

    @property
    def dropped(self) -> bool:
        return self.total > len(self._buf)

    def text(self) -> str:
        data = bytes(self._buf)
        if self.dropped:
            # The kept tail may start inside a multi-byte character.
            i = 0
            while i < min(3, len(data)) and (data[i] & 0xC0) == 0x80:
                i += 1
            data = data[i:]
        return data.decode("utf-8", errors="replace")


class _WindowsJob:
    """A Windows job object: every process the script starts belongs to it, so a
    timeout ends all of them, not just the first."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k32.CreateJobObjectW.restype = wintypes.HANDLE
        self._k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self._k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self._k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self._k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = self._k32.CreateJobObjectW(None, None)
        if not self.handle:
            raise OSError("CreateJobObject failed")

    def assign(self, process_handle: int) -> bool:
        return bool(self._k32.AssignProcessToJobObject(self.handle, int(process_handle)))

    def terminate(self) -> bool:
        return bool(self._k32.TerminateJobObject(self.handle, 1))

    def close(self) -> None:
        if self.handle:
            self._k32.CloseHandle(self.handle)
            self.handle = None


def _resume(process_handle: int) -> bool:
    import ctypes

    try:
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess.argtypes = [ctypes.c_void_p]
        return ntdll.NtResumeProcess(ctypes.c_void_p(int(process_handle))) == 0
    except Exception:  # noqa: BLE001
        return False


def _start(cmd: list[str], cwd: str):
    """Start the script; returns (process, job-or-None)."""
    if os.name != "nt":
        proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=True)
        return proc, None
    job = None
    try:
        job = _WindowsJob()
    except Exception:  # noqa: BLE001 - fall back to taskkill /T on timeout
        job = None
    flags = _CREATE_NO_WINDOW | (_CREATE_SUSPENDED if job else 0)   # 不彈黑窗
    proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, creationflags=flags)
    if job is not None:
        # Suspended until it is in the job, so it cannot start a child outside it.
        if not job.assign(proc._handle):  # noqa: SLF001
            job.close()
            job = None
        if not _resume(proc._handle):  # noqa: SLF001
            _kill_tree(proc, job)
            raise OSError("could not resume the script process")
    return proc, job


def _kill_tree(proc, job) -> None:
    """End the script and everything it started."""
    if os.name != "nt":
        import signal

        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:  # noqa: BLE001
            proc.kill()
        return
    if job is not None and job.terminate():
        return
    try:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=10, creationflags=_CREATE_NO_WINDOW)
    except Exception:  # noqa: BLE001
        pass
    try:
        proc.kill()
    except Exception:  # noqa: BLE001
        pass


def _run_python(payload: dict) -> ToolResult:
    code = payload.get("code") or ""
    if not code.strip():
        return results.fail("empty_code", "沒有程式碼可執行。")
    timeout = _TIMEOUT
    wd = _workdir()
    script = wd / f"run_{int(time.time() * 1000)}.py"
    try:
        script.write_text(code, encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        return results.fail("write_failed", f"無法寫入暫存腳本：{type(e).__name__}")
    started = time.monotonic()
    job = None
    try:
        try:
            proc, job = _start([sys.executable, "-X", "utf8", "-I", str(script)], str(wd))
        except Exception as e:  # noqa: BLE001
            return results.fail("run_failed", f"執行失敗：{type(e).__name__}")
        out, err = _TailCapture(proc.stdout), _TailCapture(proc.stderr)
        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_tree(proc, job)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        # Stop reading at the deadline: a pipe still held open by something the
        # kill could not reach must not hold the answer hostage.
        for cap in (out, err):
            cap.thread.join(_DRAIN_GRACE_S)
        elapsed = time.monotonic() - started
    finally:
        if job is not None:
            job.close()
        try:
            script.unlink()
        except Exception:  # noqa: BLE001
            pass

    stdout, stderr = out.text(), err.text()
    out_cut = out.dropped or len(stdout) > _STDOUT_CHARS
    err_cut = err.dropped or len(stderr) > _STDERR_CHARS
    stdout, stderr = stdout[-_STDOUT_CHARS:], stderr[-_STDERR_CHARS:]
    data = {"stdout": stdout, "stderr": stderr, "elapsed_s": round(elapsed, 2),
            "stdout_truncated": out_cut, "stderr_truncated": err_cut,
            "stdout_bytes": out.total, "stderr_bytes": err.total}
    cut_note = ""
    if out_cut or err_cut:
        cut_note = (f"輸出太長（共 {out.total + err.total} bytes），只保留最後 "
                    f"{_STDOUT_CHARS} 字的輸出與 {_STDERR_CHARS} 字的錯誤訊息，前面的沒有看到。")
    if timed_out:
        data.update(returncode=None, code_succeeded=False, timed_out=True)
        return results.fail(
            "timeout",
            f"程式執行了 {elapsed:.1f} 秒還沒結束（上限 {timeout} 秒），已中止它和它開啟的程式。"
            + cut_note, data=data)

    ok = proc.returncode == 0
    data.update(returncode=proc.returncode, code_succeeded=ok)
    summary = ("程式執行完成。" if ok else
               f"程式執行結束（exit code {proc.returncode}），有錯誤。") + cut_note
    # 誠實:executed=程式有跑;verified 只在【程式成功完成(exit 0)】時為真——當機/非零結束
    # 不算 verified,絕不把失敗的程式當成功。`verified` 也不代表使用者最終目標達成(那由模型看
    # stdout 判斷)。沙箱邊界:`-I` 隔離 + 暫存工作目錄 + 逾時,但【未封鎖網路/檔案系統】,故此工具
    # 列為高風險、每次執行前需使用者確認。
    return results.ok(summary, data, executed=True, verified=ok,
                      verification_evidence=[f"process_exit:{proc.returncode}"] if ok else [])


def _m_code(args: dict) -> dict:
    return {"code": args.get("code", "")}


_SPECS = [
    ToolSpec(
        name="run_python",
        description=("執行一段 Python 程式碼並回傳輸出（給小言自己寫小工具/自動化用，例如批次"
                     "改檔名、算資料、產檔）。會在本機隔離執行、有逾時保護；每次執行前會先請你確認。"),
        parameters_schema={"type": "object", "required": ["code"], "properties": {
            "code": {"type": "string", "description": "要執行的完整 Python 程式碼"}}},
        handler=_run_python, capability=_available, payload_mapper=_m_code,
        risk_level="high", state=STABLE, has_integration_test=True, domain="system",
    ),
]

for _spec in _SPECS:
    register(_spec)
