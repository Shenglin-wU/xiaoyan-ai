"""「幫我找下載資料夾裡最大的五個檔案」 searched for a file named 「五個」.

The browse route listed names only, so it had nothing to rank by and read the count
as a keyword. It now ranks by size or date and says which is which.
"""
from __future__ import annotations

import os
import time

import pytest

from app.agent.skills import file_browse as fb


@pytest.mark.parametrize("text,expected", [
    ("幫我找下載資料夾裡最大的五個檔案", ("size", True, 5)),
    ("桌面最新的一張照片", ("mtime", True, 1)),
    ("下載資料夾最舊的三個檔案", ("mtime", False, 3)),
    ("文件資料夾前 3 大的檔案", ("size", True, 3)),
    ("下載資料夾最大的檔案", ("size", True, 1)),
    ("下載資料夾最大的那些檔案", ("size", True, 10)),
])
def test_the_ranking_is_read(text, expected):
    assert fb._ranking(text) == expected


def test_no_ranking_is_not_invented():
    assert fb._ranking("列出我桌面的檔案") is None
    assert fb._ranking("找我下載資料夾裡的 excel") is None


@pytest.fixture()
def folder(tmp_path, monkeypatch):
    from app.agent import safety

    monkeypatch.setattr(safety, "is_read_blocked", lambda path: False)
    now = time.time()
    for name, size, age_days in (("small.txt", 10, 1), ("big.bin", 5000, 30), ("mid.jpg", 900, 3),
                                 ("new.png", 100, 0)):
        path = tmp_path / name
        path.write_bytes(b"x" * size)
        os.utime(path, (now - age_days * 86400, now - age_days * 86400))
    (tmp_path / "sub").mkdir()
    return tmp_path


def test_ranked_by_size_largest_first(folder):
    res = fb._ranked(str(folder), "最大的兩個檔案", ("size", True, 2))
    assert [i["name"] for i in res["items"]] == ["big.bin", "mid.jpg"]
    assert res["items"][0]["detail"].endswith("KB")


def test_ranked_by_date_and_limited_to_photos(folder):
    res = fb._ranked(str(folder), "最新的一張照片", ("mtime", True, 1))
    assert [i["name"] for i in res["items"]] == ["new.png"]


def test_the_rendered_answer_names_size(folder):
    res = fb._ranked(str(folder), "最大的兩個檔案", ("size", True, 2))
    text = fb._render(res, None)
    assert "最大的 2 個檔案" in text and "big.bin（4.9 KB）" in text
