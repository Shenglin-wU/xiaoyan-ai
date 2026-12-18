"""Capture screenshots of the running new UI (home + settings) for the parity doc.

Usage: start the server, then:  python scripts/capture_ui.py
Saves PNGs to docs/img/.
"""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
IMG = ROOT / "docs" / "img"
BASE = "http://127.0.0.1:8800"


def main() -> None:
    IMG.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 900, "height": 1100})
        page.goto(BASE, wait_until="networkidle")
        page.wait_for_timeout(400)
        page.screenshot(path=str(IMG / "new_home.png"), full_page=True)
        # Open settings.
        page.click("#nav-settings")
        page.wait_for_timeout(600)
        page.screenshot(path=str(IMG / "new_settings.png"), full_page=True)
        browser.close()
    print("saved:", IMG / "new_home.png", IMG / "new_settings.png")


if __name__ == "__main__":
    main()
