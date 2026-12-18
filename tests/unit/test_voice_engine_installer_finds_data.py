"""安裝語音引擎.bat -> scripts/install_voice_engine.ps1 resolves the data folder through
the rule's one owner (app/bootstrap/user_data.py). It asked initialize_user_data.ps1,
which went away with the script-host launcher (2026-11-20), and then stopped with
「XIAOYAN_DATA_ROOT could not be resolved」 - installing the voice engine was broken."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "install_voice_engine.ps1"
GONE = ("LaunchXiaoyan.vbs", "StartXiaoyan.ps1", "manage_autostart.ps1", "initialize_user_data.ps1",
        "啟動小言.vbs")


def test_the_voice_installer_names_no_deleted_launcher_file():
    text = SCRIPT.read_text(encoding="utf-8")
    for name in GONE:
        assert name not in text, name
    assert "app.bootstrap import user_data" in text


def test_nothing_shipped_names_a_deleted_launcher_file():
    """Release lists and launchers; installer.iss may name them only to delete them."""
    shipped = [ROOT / "scripts" / "build_release.py", ROOT / "scripts" / "release_readiness.py",
               ROOT / "scripts" / "build_installer.py", *ROOT.glob("*.bat"), *(ROOT / "scripts").glob("*.ps1")]
    for path in shipped:
        text = path.read_text(encoding="utf-8", errors="replace")
        for name in GONE:
            assert name not in text, f"{path.name} names {name}"
    for line in (ROOT / "scripts" / "installer.iss").read_text(encoding="utf-8").splitlines():
        if any(name in line for name in GONE):
            assert line.startswith("Type: files;") or line.lstrip().startswith((";", "//")), line


@pytest.mark.skipif(shutil.which("powershell") is None, reason="PowerShell is required")
def test_the_data_folder_is_resolved_without_the_old_initializer(tmp_path):
    text = SCRIPT.read_text(encoding="utf-8-sig")
    head = text[:text.index("$dataRoot = ")].replace("$PSScriptRoot", f"'{ROOT / 'scripts'}'")
    probe = tmp_path / "probe.ps1"
    probe.write_bytes(b"\xef\xbb\xbf" + (head + "\r\nWrite-Output \"DATA=$env:XIAOYAN_DATA_ROOT\"\r\n").encode("utf-8"))
    lad = tmp_path / "lad"
    data = lad / "XiaoyanAI" / "data"
    data.mkdir(parents=True)
    (data / ".legacy-install-data-migrated-v1").write_text("x")      # never copy the dev runtime
    env = {k: v for k, v in os.environ.items() if not k.startswith("XIAOYAN_") and k != "PYTEST_CURRENT_TEST"}
    env["LOCALAPPDATA"] = str(lad)
    out = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(probe)],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=90)
    assert out.returncode == 0, out.stderr
    line = [ln for ln in out.stdout.splitlines() if ln.startswith("DATA=")][-1]
    assert Path(line[5:]) == data
