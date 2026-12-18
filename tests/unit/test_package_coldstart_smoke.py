from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

from scripts import package_coldstart_smoke as smoke


def test_tree_digest_is_stable_and_detects_changes(tmp_path: Path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("one", encoding="utf-8")
    first = smoke._tree_digest(tmp_path)

    assert first == smoke._tree_digest(tmp_path)

    (tmp_path / "app" / "main.py").write_text("two", encoding="utf-8")
    assert smoke._tree_digest(tmp_path) != first


def test_missing_zip_fails_honestly(tmp_path: Path):
    report = smoke.run(tmp_path / "missing.zip")

    assert report == {
        "ok": False,
        "reason": "zip_missing",
        "zip": str((tmp_path / "missing.zip").resolve()),
    }


def test_packaged_understanding_assets_are_required(tmp_path: Path):
    report = smoke._run_packaged_understanding_baseline(tmp_path, tmp_path)

    assert report == {"ok": False, "reason": "packaged_understanding_assets_missing"}


def test_unicode_and_space_path_detection(tmp_path: Path):
    assert smoke._has_unicode_and_space(tmp_path / "中文 使用者 路徑") is True
    assert smoke._has_unicode_and_space(tmp_path / "ascii path") is False
    assert smoke._has_unicode_and_space(tmp_path / "中文路徑") is False


def test_windows_stop_terminates_complete_process_tree(monkeypatch):
    process = Mock()
    process.pid = 4321
    process.poll.return_value = None
    monkeypatch.setattr(smoke.subprocess, "run", Mock())
    monkeypatch.setattr(smoke.time, "sleep", Mock())

    smoke._stop(process, _platform="nt")

    smoke.subprocess.run.assert_called_once()
    command = smoke.subprocess.run.call_args.args[0]
    assert command == ["taskkill", "/PID", "4321", "/T", "/F"]
    process.wait.assert_called_once_with(timeout=8)
    process.terminate.assert_not_called()
