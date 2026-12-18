"""The two fixes 小言 can make itself: clearing a stuck print queue, flushing DNS.

The print test never touches a real job. It makes its own, paused, on the virtual
「Microsoft Print to PDF」 printer - nothing can come out of it - and skips if that
queue holds anything else. Clearing needs the user's confirmation; unconfirmed,
the job must still be there.
"""

from __future__ import annotations

import ctypes
import json
import subprocess
import threading
from ctypes import wintypes

import pytest

from app.agent import executor
from app.system import diagnostics
from app.tools import manifest

pytestmark = pytest.mark.skipif(not diagnostics.available(), reason="Windows only")

PDF = "Microsoft Print to PDF"
JOB_CONTROL_PAUSE = 1


class DOC_INFO_1W(ctypes.Structure):
    _fields_ = [("pDocName", wintypes.LPWSTR), ("pOutputFile", wintypes.LPWSTR),
                ("pDatatype", wintypes.LPWSTR)]


def _jobs() -> list[dict]:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "ConvertTo-Json -Compress -InputObject @(Get-PrintJob -PrinterName '" + PDF + "' "
         "-ErrorAction SilentlyContinue | Select-Object Id,DocumentName)"],
        capture_output=True, text=True, encoding="utf-8", timeout=30).stdout.strip()
    data = json.loads(out) if out else []
    return data if isinstance(data, list) else [data]


def _remove(job_id: int) -> None:
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"Remove-PrintJob -PrinterName '{PDF}' -ID {job_id} -ErrorAction SilentlyContinue"],
                   capture_output=True, timeout=30)


@pytest.fixture()
def paused_test_job(tmp_path):
    names = [p.get("Name") for p in diagnostics._as_list(diagnostics._ps_json(
        "ConvertTo-Json -Compress -InputObject @(Get-CimInstance Win32_Printer | Select-Object Name)"))]
    if PDF not in names:
        pytest.skip("no Microsoft Print to PDF printer")
    if _jobs():
        pytest.skip("the PDF printer's queue is not empty; a test never touches real jobs")
    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
    handle = wintypes.HANDLE()
    assert winspool.OpenPrinterW(PDF, ctypes.byref(handle), None)
    doc = DOC_INFO_1W("xiaoyan-queue-test", str(tmp_path / "never.pdf"), "RAW")
    job_id = winspool.StartDocPrinterW(handle, 1, ctypes.byref(doc))
    assert job_id, ctypes.get_last_error()
    winspool.SetJobW(handle, job_id, 0, None, JOB_CONTROL_PAUSE)

    # EndDocPrinter waits for as long as the job is paused - the first version of
    # this test hung on it for four minutes. It runs aside and returns once the job
    # is cancelled, which is exactly what the test does.
    def finish():
        winspool.EndDocPrinter(handle)
        winspool.ClosePrinter(handle)

    closer = threading.Thread(target=finish, daemon=True)
    closer.start()
    try:
        yield job_id
    finally:
        _remove(job_id)
        closer.join(timeout=15)
        assert not any(j.get("Id") == job_id for j in _jobs()), "the test job was left behind"


def test_clearing_a_queue_asks_first_then_empties_it(paused_test_job):
    assert any(j.get("Id") == paused_test_job for j in _jobs()), "the paused test job is not queued"

    pending = executor.run_tool("printer_clear_queue", {"printer": PDF}, confirmed=False)
    assert not pending.success and pending.needs_confirmation
    assert any(j.get("Id") == paused_test_job for j in _jobs()), "unconfirmed, nothing may change"

    r = executor.run_tool("printer_clear_queue", {"printer": PDF}, confirmed=True)
    assert r.success and r.verified, (r.error_type, r.data)
    assert r.data["removed"] >= 1 and r.data["left"] == 0
    assert not _jobs()

    manifest.record([{"tool_name": "printer_clear_queue",
                      "test_name": "test_clearing_a_queue_asks_first_then_empties_it",
                      "passed": True}])


def test_flushing_dns_runs_without_admin():
    r = executor.run_tool("network_flush_dns", {}, confirmed=False)
    assert r.success and r.executed, (r.error_type, r.data)
    manifest.record([{"tool_name": "network_flush_dns",
                      "test_name": "test_flushing_dns_runs_without_admin", "passed": True}])
