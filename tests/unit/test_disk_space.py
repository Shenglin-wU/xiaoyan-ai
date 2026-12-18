"""disk_space: where the space went, and taking back only what is safe (owner, 2026-11-15:
「電腦空間不夠、變慢」). Everything here runs on folders of the test's own - the real
temporary files, browser caches and Recycle Bin are never touched by a unit test."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from app.agent import safety, tool_selection
from app.system import disk_space as ds
from app.tools import disk_space as tool


def _file(path: Path, size: int, age_days: float = 0.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    if age_days:
        when = time.time() - age_days * 86400
        os.utime(path, (when, when))
    return path


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A pretend computer: temp, Downloads, a browser's cache, 小言's caches, own folders."""
    temp, downloads, own = tmp_path / "Temp", tmp_path / "Downloads", tmp_path / "own"
    cache = tmp_path / "Chrome" / "Default" / "Cache"
    data = tmp_path / "data"
    _file(temp / "old.tmp", 3000, age_days=3)
    _file(temp / "deep" / "old2.tmp", 2000, age_days=5)
    _file(temp / "fresh.tmp", 1000)                     # a program may still be using it
    _file(downloads / "setup_old.exe", 5000, age_days=60)
    _file(downloads / "setup_new.exe", 4000, age_days=2)
    _file(downloads / "合約.pdf", 6000, age_days=90)     # the owner's own file
    _file(cache / "f_0001", 7000)
    _file(data / "tts_cache" / "a.wav", 800)
    _file(data / "artifacts" / "made.pptx", 900)        # not a cache
    _file(own / "影片.mp4", 2 * 1024 * 1024)
    monkeypatch.setattr(ds, "_changed_at", lambda st: st.st_mtime)   # (a test cannot set a creation time)
    monkeypatch.setattr(ds, "_temp_root", lambda: temp)
    monkeypatch.setattr(ds, "_downloads", lambda: downloads)
    monkeypatch.setattr(ds, "_browser_cache_dirs", lambda: {"chrome.exe": [cache]})
    monkeypatch.setattr(ds.paths, "DATA_ROOT", data)
    monkeypatch.setattr(ds, "_owner_folders", lambda: [own, downloads])
    monkeypatch.setattr(ds, "BIG_FILE_BYTES", 1024 * 1024)
    monkeypatch.setattr(ds, "recycle_bin", lambda: {"bytes": 0, "files": 0, "readable": True})
    monkeypatch.setattr(ds, "_running", lambda exe: False)
    recycled = []

    class Moved:
        success = True

    def to_bin(path):
        recycled.append(path)
        Path(path).unlink()
        return Moved()

    monkeypatch.setattr("app.files.service.move_to_recycle_bin", to_bin)
    return {"temp": temp, "downloads": downloads, "cache": cache, "data": data, "own": own, "recycled": recycled}


def test_a_scan_measures_and_changes_nothing(machine):
    r = ds.scan()
    by = {p["kind"]: p for p in r["places"]}
    assert by["temp"]["bytes"] == 5000 and by["temp"]["files"] == 2          # only files a day old or more
    assert by["installers"]["bytes"] == 5000                                  # only the 60-day-old installer
    assert by["browser_cache"]["bytes"] == 7000 and by["browser_cache"]["cleanable"]
    assert by["xiaoyan_cache"]["bytes"] == 800                                # not the artifacts
    assert not by["windows_update"]["cleanable"]
    assert [Path(b["path"]).name for b in r["big_files"]] == ["影片.mp4"]
    assert r["cleanable_bytes"] == 5000 + 5000 + 7000 + 800
    assert (machine["temp"] / "old.tmp").exists() and (machine["downloads"] / "setup_old.exe").exists()


def test_cleaning_takes_back_only_what_was_asked_and_never_the_owners_files(machine):
    ds.scan()
    done = ds.clean(["temp", "installers", "xiaoyan_cache"])
    assert done["temp"]["freed"] == 5000 and (machine["temp"] / "fresh.tmp").exists()
    assert not (machine["temp"] / "deep").exists()                            # emptied folders go too
    assert machine["recycled"] == [str(machine["downloads"] / "setup_old.exe")]
    assert done["installers"]["to_recycle_bin"]
    assert (machine["downloads"] / "setup_new.exe").exists() and (machine["downloads"] / "合約.pdf").exists()
    assert not (machine["data"] / "tts_cache" / "a.wav").exists()
    assert (machine["data"] / "artifacts" / "made.pptx").exists()
    assert (machine["cache"] / "f_0001").exists()                             # not asked for
    assert (machine["own"] / "影片.mp4").exists()


def test_a_browser_that_is_open_keeps_its_cache(machine, monkeypatch):
    monkeypatch.setattr(ds, "_running", lambda exe: True)
    r = ds.scan()
    cache = next(p for p in r["places"] if p["kind"] == "browser_cache")
    assert not cache["cleanable"] and "chrome" in cache["how"]
    done = ds.clean(["browser_cache"])
    assert done["browser_cache"]["left_open"] == ["chrome"] and (machine["cache"] / "f_0001").exists()


def test_a_program_folder_is_not_the_owners_big_file(machine):
    _file(machine["own"] / "proj" / "venv311" / "Lib" / "site-packages" / "torch" / "dnnl.lib", 3 * 1024 * 1024)
    names = [Path(b["path"]).name for b in ds.scan()["big_files"]]
    assert "dnnl.lib" not in names and "影片.mp4" in names


def test_the_tool_says_it_in_plain_words_and_asks_before_cleaning(machine, monkeypatch):
    monkeypatch.setattr(ds, "drives", lambda: [{"drive": "C:", "total": 100 * 2**30, "free": 40 * 2**30,
                                                 "used": 60 * 2**30, "free_percent": 40.0},
                                                {"drive": "D:", "total": 100 * 2**30, "free": 4 * 2**30,
                                                 "used": 96 * 2**30, "free_percent": 4.0}])
    out = tool._run({"action": "scan"})
    assert out.success and "C: 槽還有" in out.summary and "D: 槽快滿了" in out.summary and "file_get_info" in out.summary
    assert "影片.mp4" in out.summary and "不會自動刪" in out.summary
    looking = safety.evaluate("disk_space", {"action": "scan"})
    assert not looking.get("requires_confirmation")
    asking = safety.evaluate("disk_space", {"action": "clean", "kinds": ["temp", "installers"]})
    assert asking.get("requires_confirmation") and "暫存檔" in asking["summary"] and "資源回收筒" in asking["summary"]
    cleaned = tool._run({"action": "clean", "kinds": ["temp"]})
    assert cleaned.success and "暫存檔清出" in cleaned.summary
    assert not tool._run({"action": "clean", "kinds": ["everything"]}).success


@pytest.mark.parametrize("said", ["電腦空間不夠了", "幫我清理電腦", "C槽快滿了怎麼辦", "電腦變慢了", "幫我清一下暫存檔"])
def test_the_words_people_use_bring_the_tool(said):
    assert "system" in tool_selection.select_families(said, {}, "t")
