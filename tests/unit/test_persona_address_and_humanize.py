"""人味:可自訂稱呼(user_title)注入 + 路徑人性化(friendly_label) + 固定字串潤飾。

鎖住的不變式:
  (1) persona.address_prefix 純函式:空→不稱呼;有值→『稱呼，』。
  (2) browse.friendly_label:已知位置講人話(您的桌面 / D 槽 / 使用者資料夾),
      不認得的路徑顯示短路徑(包在「」內),絕不丟冷路徑當開場。
  (3) 稱呼注入確定性 SKILL 的開場——設了帶入、沒設不帶,且**潤飾語氣不改語義**:
      數字/內容/安全訊息/功能結尾一字不少。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agent import persona
from app.agent.skills import calculate as calc
from app.agent.skills import file_browse as fb
from app.db import database
from app.files import browse


# ── (1) address_prefix 純函式 ───────────────────────────────────────────────
@pytest.mark.parametrize("title,expected", [
    ("", ""), (None, ""), ("   ", ""),
    ("小明", "小明，"), (" 老闆 ", "老闆，"), ("王先生", "王先生，"),
])
def test_address_prefix_pure(title, expected):
    assert persona.address_prefix(title) == expected


# ── (2) friendly_label 路徑人性化 ───────────────────────────────────────────
def test_friendly_label_known_locations():
    home = Path.home()
    assert browse.friendly_label(str(home / "Desktop")) == "您的桌面"
    assert browse.friendly_label(str(home / "Downloads")) == "您的下載資料夾"
    assert browse.friendly_label(str(home / "Documents")) == "您的文件資料夾"
    assert browse.friendly_label(str(home)) == "您的使用者資料夾"


def test_friendly_label_drive_and_unknown():
    assert browse.friendly_label("D:\\") == "D 槽"
    assert browse.friendly_label("E:") == "E 槽"
    # an unfamiliar folder is shown as a short path in 「」, never bare
    assert browse.friendly_label("D:\\work\\案子") == "「D:\\work\\案子」"


def test_render_header_uses_friendly_label():
    res = {"path": str(Path.home() / "Desktop"),
           "items": [{"name": "a.txt", "path": "p", "is_dir": False}], "count": 1}
    head = fb._render(res, None)
    assert head.startswith("您的桌面有 1 個項目：")   # warm opener, not a cold path
    assert "要看哪一個" in head                        # function ending preserved


# ── (3) 稱呼注入確定性 SKILL:設了帶入、沒設不帶,語義不變 ───────────────────
@pytest.fixture()
def _db(tmp_path):
    database.init_db()
    # ensure a clean title each test
    database.set_setting("user_title", "")
    yield
    database.set_setting("user_title", "")


def test_calculate_no_title_no_prefix_numbers_intact(_db):
    env = calc.run("這幾筆的總和 10 20 30", "c1")
    msg = env["friendly_message"]
    assert not msg.startswith("，")                   # no dangling prefix when 不稱呼
    assert msg.startswith("這 3 筆")                   # opener as-is
    # numbers untouched (語義不變)
    assert "總和 60" in msg and "平均 20" in msg


def test_calculate_with_title_prepends_and_keeps_numbers(_db):
    database.set_setting("user_title", "老闆")
    env = calc.run("這幾筆的總和 10 20 30", "c1")
    msg = env["friendly_message"]
    assert msg.startswith("老闆，")                    # 設了就帶入
    assert "總和 60" in msg and "平均 20" in msg        # 數字一字不動


def test_file_browse_title_prefix_keeps_safety_and_function_strings(_db, tmp_path):
    database.set_setting("user_title", "小明")
    for i in range(3):
        (tmp_path / f"f{i}.txt").write_text("x", encoding="utf-8")
    (tmp_path / "AppData").mkdir()        # blacklisted -> hidden, must stay reported
    env = fb.run(f"列出 {tmp_path}", "c2")
    msg = env["friendly_message"]
    assert msg.startswith("小明，")                                  # 稱呼帶入
    assert "個系統/隱藏/敏感項目" in msg                              # 安全訊息保留
    assert "要看哪一個" in msg                                        # 功能結尾保留
    for i in range(3):
        assert f"f{i}.txt" in msg                                     # 完整列出不偷懶
