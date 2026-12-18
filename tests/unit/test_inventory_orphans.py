"""The orphan list has to be trustworthy, or it will get something deleted.

A worker is launched as a SUBPROCESS by file path — kws_worker, whisper_worker,
melo_worker — so no module imports it and the import graph called it an orphan.
Acting on that would delete the thing that implements the feature. I reasoned about
exactly that earlier in this session before checking, which is what a report is
supposed to prevent.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "arch_inventory", Path("scripts/architecture_inventory.py"))
inventory = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(inventory)


def test_a_subprocess_worker_is_not_an_orphan():
    mods = inventory.all_modules(inventory.APP)
    names = set(mods)
    for worker in ("app.voice.wakeword.kws_worker", "app.voice.stt.whisper_worker"):
        assert worker in names, worker
        assert inventory._reached_without_import(worker, mods, names), worker


def test_a_package_whose_submodules_are_used_is_not_an_orphan():
    mods = inventory.all_modules(inventory.APP)
    names = set(mods)
    reason = inventory._reached_without_import("app.voice.providers", mods, names)
    assert "submodules" in reason


def test_something_genuinely_unreferenced_is_still_reported(tmp_path):
    """The check must not simply say yes to everything."""
    mods = inventory.all_modules(inventory.APP)
    names = set(mods)
    assert inventory._reached_without_import(
        "app.nothing_refers_to_this_module_xyz", mods, names) == ""


def test_the_committed_report_has_no_orphans_left():
    """The dead output layer is gone and the false positives are understood, so a new
    orphan appearing means something real."""
    report = json.loads(Path("reports/architecture_inventory.json").read_text(encoding="utf-8"))
    rows = report if isinstance(report, list) else report.get("modules") or []
    assert [r["module"] for r in rows if r["status"] == "orphan"] == []
