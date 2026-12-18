"""Disk and memory sizes match what File Explorer and Task Manager show: Windows calls
1024³ bytes a GB, so a 500,107,862,016-byte drive is 465.8 GB, not 500.1."""
from __future__ import annotations

from collections import namedtuple

from app.system import diagnostics as d


def test_gib_matches_explorer():
    assert d._gib(500_107_862_016) == 465.8
    assert d._gib(16 * 1024 ** 3) == 16.0


def test_storage_reports_windows_gigabytes(monkeypatch):
    Usage = namedtuple("Usage", "total used free")

    class _Fn:
        def __init__(self, result):
            self.result = result
            self.restype = None
            self.argtypes = None

        def __call__(self, *args):
            return self.result

    class _Kernel32:
        GetLogicalDrives = _Fn(1 << 2)        # C: only
        GetDriveTypeW = _Fn(3)                # DRIVE_FIXED

    monkeypatch.setattr(d.ctypes, "WinDLL", lambda *a, **k: _Kernel32())
    monkeypatch.setattr(d.shutil, "disk_usage",
                        lambda root: Usage(500_107_862_016, 450_000_000_000, 50_107_862_016))
    drives = d._read_storage()["drives"]
    assert drives == [{"drive": "C", "total_gb": 465.8, "free_gb": 46.7, "free_percent": 10}]
