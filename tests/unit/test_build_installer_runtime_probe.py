from __future__ import annotations

from pathlib import Path

from scripts import build_installer


def test_runtime_user_path_probe_uses_unicode_space_path(monkeypatch, tmp_path: Path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "python.exe").write_bytes(b"python")

    class Completed:
        returncode = 0
        stdout = ""
        stderr = ""

    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        if "venv" in args:
            venv_python = Path(args[-1]) / "Scripts" / "python.exe"
            venv_python.parent.mkdir(parents=True)
            venv_python.write_bytes(b"python")
        return Completed()

    monkeypatch.setattr(build_installer.subprocess, "run", fake_run)

    report = build_installer._probe_staged_runtime_user_path(runtime)

    assert report["ok"] is True
    assert report["unicode_space_path"] is True
    assert report["venv_created"] is True
    assert report["runtime_imports_ok"] is True
    assert len(calls) == 2
    assert "中文 使用者 路徑" in calls[0][1]["cwd"]
