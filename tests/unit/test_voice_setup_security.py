from __future__ import annotations

import importlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def _flags(module_name: str, monkeypatch):
    mod = importlib.import_module(module_name)
    monkeypatch.delenv("XIAOYAN_ALLOW_INSECURE_PIP_TRUSTED_HOST", raising=False)
    default = mod._pip_security_flags()
    monkeypatch.setenv("XIAOYAN_ALLOW_INSECURE_PIP_TRUSTED_HOST", "1")
    allowed = mod._pip_security_flags()
    return default, allowed


def test_voice_engine_setup_scripts_do_not_weaken_pip_tls_by_default(monkeypatch):
    modules = [
        "scripts.setup_whisper_stt",
        "scripts.setup_kws_wakeword",
        "scripts.setup_melotts",
    ]
    for name in modules:
        default, allowed = _flags(name, monkeypatch)
        assert "--trusted-host" not in default
        assert "--trusted-host" in allowed


def test_voice_setup_does_not_embed_user_paths_in_python_code():
    scripts = [ROOT / "app" / "bootstrap" / "launcher.py", ROOT / "scripts" / "install_voice_engine.ps1"]
    for script in scripts:
        text = script.read_text(encoding="utf-8")
        assert "download_root=r'$" not in text
        assert "XIAOYAN_MODEL_DOWNLOAD_NAME" in text
        assert "XIAOYAN_MODEL_DOWNLOAD_ROOT" in text
        assert "os.environ['XIAOYAN_MODEL_DOWNLOAD_ROOT']" in text


def test_first_run_downloads_and_runs_no_installer_of_its_own():
    """The launcher used to fetch python.org's installer and get-pip.py with PowerShell
    and run them - the download-and-execute pattern antivirus programs stop. The
    installer carries Python, and pip comes from Python's own ensurepip."""
    text = (ROOT / "app" / "bootstrap" / "launcher.py").read_text(encoding="utf-8")
    assert "python.org" not in text and "get-pip" not in text and "bootstrap.pypa.io" not in text
    assert '"ensurepip"' in text
