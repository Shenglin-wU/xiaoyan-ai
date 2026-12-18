"""Installer signing: works without the Windows SDK, and is judged by the file itself."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import build_installer as bi  # noqa: E402


def _env(monkeypatch, **values):
    for key in ("WINDOWS_CODESIGN_THUMBPRINT", "WINDOWS_CODESIGN_PFX",
                "WINDOWS_CODESIGN_PFX_PASSWORD", "WINDOWS_CODESIGN_TIMESTAMP"):
        monkeypatch.delenv(key, raising=False)
    for key, value in values.items():
        monkeypatch.setenv(key, value)


def test_nothing_configured_is_said_so(monkeypatch, tmp_path):
    _env(monkeypatch)
    assert bi._sign_installer(tmp_path / "x.exe") == {
        "signed": False, "reason": "codesign_identity_not_configured"}


def test_without_signtool_powershell_signs_and_the_file_is_read_back(monkeypatch, tmp_path):
    _env(monkeypatch, WINDOWS_CODESIGN_THUMBPRINT="ab cd 12")
    monkeypatch.setattr(bi, "_find_signtool", lambda: None)
    calls = []

    def fake_ps(script, env):
        calls.append((script, env))
        if script is bi._PS_VERIFY:
            return 0, {"status": "Valid", "signer": "ABCD12", "subject": "CN=Someone",
                       "timestamped": True}, ""
        return 0, {"status": "Valid"}, ""

    monkeypatch.setattr(bi, "_powershell", fake_ps)
    r = bi._sign_installer(tmp_path / "x.exe")
    assert r["signed"] and r["trusted"] and r["timestamped"] and r["tool"] == "powershell"
    sign_env = calls[0][1]
    assert sign_env["XY_SIGN_THUMB"] == "ABCD12" and sign_env["XY_SIGN_TSA"] == bi._TIMESTAMP_URL
    # The secret travels in the environment, never on the command line.
    assert "XY_SIGN_PFX_PASSWORD" in sign_env and "ABCD12" not in calls[0][0]


def test_a_run_that_leaves_another_signer_is_not_called_signed(monkeypatch, tmp_path):
    _env(monkeypatch, WINDOWS_CODESIGN_THUMBPRINT="ABCD12")
    monkeypatch.setattr(bi, "_find_signtool", lambda: None)
    monkeypatch.setattr(bi, "_powershell", lambda script, env: (
        0, {"status": "Valid", "signer": "FFFF00"} if script is bi._PS_VERIFY else {}, ""))
    assert bi._sign_installer(tmp_path / "x.exe")["signed"] is False
    monkeypatch.setattr(bi, "_powershell", lambda script, env: (0, {}, ""))
    assert bi._sign_installer(tmp_path / "x.exe")["signed"] is False   # nothing on the file
