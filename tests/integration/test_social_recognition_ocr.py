"""M9-C, the user-guided way: the owner takes a screenshot of the platform themself and
小言 recognises it with Windows' own OCR on this computer - no access to the site at
all, no AI service. The screenshots here are drawn locally (fictional text in the
platforms' wording); real screenshots are the owner's to provide later."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.media import ocr
from app.social import observation

pytestmark = pytest.mark.skipif(not ocr.available(), reason="Windows OCR is not available here")


def _draw(path: Path, lines: list[str]) -> str:
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype("C:/Windows/Fonts/msjh.ttc", 30)
    im = Image.new("RGB", (1100, 90 + 64 * len(lines)), (255, 255, 255))
    d = ImageDraw.Draw(im)
    for i, line in enumerate(lines):
        d.text((50, 40 + 64 * i), line, fill=(20, 20, 20), font=font)
    im.save(path)
    return str(path)


def test_a_sign_in_page_screenshot_is_a_hold_for_the_owner(tmp_path):
    pic = _draw(tmp_path / "fb_login.png", ["facebook", "登入 Facebook", "電子郵件地址或手機號碼", "密碼", "登入",
                                            "忘記密碼？", "建立新帳號"])
    r = observation.recognize_screenshot(pic, {"platform": "facebook", "kind": "page", "identity": "好宅日常"})
    assert r["decision"] == "hold" and r["page_kind"] == "sign_in_wall" and r["source"] == "screenshot"


def test_a_security_check_screenshot_is_a_hold(tmp_path):
    pic = _draw(tmp_path / "fb_check.png", ["facebook", "為了保護你的帳號，我們需要確認是你本人", "繼續"])
    r = observation.recognize_screenshot(pic, {"platform": "facebook", "kind": "page", "identity": "好宅日常"})
    assert r["decision"] == "hold" and any(h.startswith("needs_owner") for h in r["hold_reasons"])


def test_an_instagram_caption_step_is_recognised_from_its_words(tmp_path):
    pic = _draw(tmp_path / "ig_caption.png", ["Instagram", "建立新貼文", "撰寫說明文字", "分享", "返回"])
    r = observation.recognize_screenshot(pic)
    assert r["platform"] == "instagram" and r["composer_stage"] == "caption"
    # a screenshot alone does not say which account is signed in: with one expected, it holds
    held = observation.recognize_screenshot(pic, {"platform": "instagram", "identity": "haozhai.daily"})
    assert held["decision"] == "hold" and "identity_unknown" in held["hold_reasons"]


def test_the_screenshot_is_read_not_kept(tmp_path):
    pic = _draw(tmp_path / "th.png", ["Threads", "有什麼新鮮事？", "為你推薦", "追蹤中"])
    before = sorted(p.name for p in tmp_path.iterdir())
    r = observation.recognize_screenshot(pic)
    assert r["platform"] == "threads"
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    assert "text" not in r and "ocr_lines" not in r
