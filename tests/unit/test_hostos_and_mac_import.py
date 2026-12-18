"""跨平台底層:hostos 偵測 + macOS 匯入安全(OS 專屬模組在假裝 Mac 時仍能 import 不崩)。

匯入安全用子行程驗證(patch sys.platform='darwin' + 補上 Mac 專屬的 _scproxy stub),
不污染本測試行程,也不需要真的 Mac。真機行為仍需在 Mac 上驗證。
"""
from __future__ import annotations

import subprocess
import sys
import textwrap

from app import hostos


def test_hostos_detection(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert hostos.name() == "windows" and hostos.is_windows()
    monkeypatch.setattr(sys, "platform", "darwin")
    assert hostos.name() == "macos" and hostos.is_mac()
    monkeypatch.setattr(sys, "platform", "linux")
    assert hostos.name() == "linux" and hostos.is_linux()
    monkeypatch.setattr(sys, "platform", "freebsd12")
    assert hostos.name() == "unknown"


def test_os_modules_import_safe_on_simulated_mac():
    """在假裝的 macOS 下,所有 Windows 專屬模組(orb layered/tray、clipboard、desktop 驅動)
    都要能 import 不丟例外——否則 Mac 上大腦/球根本起不來。"""
    code = textwrap.dedent(
        """
        import sys, types
        sys.platform = 'darwin'
        m = types.ModuleType('_scproxy')          # Mac 原生 stdlib C 模組(Windows 沒有,補 stub)
        m._get_proxy_settings = lambda *a, **k: {}
        m._get_proxies = lambda *a, **k: {}
        sys.modules['_scproxy'] = m
        import importlib
        for name in ['app.hostos','app.orb.layered','app.orb.tray','app.system.clipboard',
                     'app.desktop.drivers.windows_uia','app.desktop.drivers.keyboard',
                     'app.desktop.drivers.mouse','app.desktop.service','app.desktop.worker']:
            importlib.import_module(name)
        from app.orb import layered, tray
        assert layered.available() is False
        assert tray._AVAILABLE is False
        from app import hostos
        assert hostos.is_mac()
        print('MAC_IMPORT_OK')
        """
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert "MAC_IMPORT_OK" in r.stdout, f"stdout={r.stdout}\nstderr={r.stderr}"
