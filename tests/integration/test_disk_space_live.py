r"""disk_space on this machine, through the real executor: a real read-only scan of the real
drives, temporary files, Recycle Bin, Downloads and browser caches, and a real clean of 小言's
OWN caches in the test's data folder (conftest points DATA_ROOT at a temporary folder) - the
owner's temporary files, browser caches and Recycle Bin are never cleaned by a test."""

from __future__ import annotations

from pathlib import Path

from app import paths
from app.agent import executor
from app.system import disk_space as ds
from app.tools import manifest


def test_a_real_scan_and_cleaning_xiaoyans_own_caches():
    scan = executor.run_tool("disk_space", {"action": "scan"})
    assert scan.success and scan.verified, scan.summary
    assert scan.data["drives"] and "槽還有" in scan.summary
    assert {p["kind"] for p in scan.data["places"]} >= {"temp", "recycle_bin", "installers", "browser_cache",
                                                         "xiaoyan_cache", "windows_update"}
    assert scan.data["seconds"] <= ds.SCAN_BUDGET_S + 15

    own = Path(paths.DATA_ROOT) / "tts_cache"
    own.mkdir(parents=True, exist_ok=True)
    (own / "a.wav").write_bytes(b"x" * 4096)
    asked = executor.run_tool("disk_space", {"action": "clean", "kinds": ["xiaoyan_cache"]})
    assert asked.needs_confirmation and not asked.executed and (own / "a.wav").exists(), asked
    from app.agent import safety

    assert "小言自己的快取" in safety.evaluate("disk_space", {"action": "clean", "kinds": ["xiaoyan_cache"]})["summary"]
    done = executor.run_tool("disk_space", {"action": "clean", "kinds": ["xiaoyan_cache"]}, confirmed=True)
    assert done.success and done.verified and not (own / "a.wav").exists(), done.summary
    manifest.record([{"tool_name": "disk_space", "test_name": "test_a_real_scan_and_cleaning_xiaoyans_own_caches",
                      "passed": True}])
