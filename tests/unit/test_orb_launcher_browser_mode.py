"""End-user orb launchers must respect the saved browser runtime setting."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
LAUNCHERS = ("start-xiaoyan-orb.bat", "啟動小言對話球.bat")


def test_orb_launchers_do_not_force_background_browser():
    for name in LAUNCHERS:
        text = (ROOT / name).read_text(encoding="utf-8", errors="replace").lower()
        assert "xiaoyan_browser_runtime=isolated" not in text, name
