"""Everyday work on files the owner hands 小言, through the real executor.

Put to the installed app: a meeting recording, a sales sheet, an English contract and
a report PDF sent to 小言 were all refused as 「系統敏感資料夾」 - they sit in its own
uploads folder under AppData. The meeting turn then answered 「完成了。」 having done
nothing, and 「幫我寫一份履歷，做成 Word：…」 produced an empty Word file.
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from app import paths
from app.agent import executor


def _run(name, args, confirmed=False):
    return executor.run_tool(name, args, confirmed=confirmed)


def test_a_search_from_appdata_finds_what_the_owner_sent(tmp_path):
    folder = paths.UPLOADS_PATH / "小言測試_日常"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "英文合約.docx"
    target.write_bytes(b"x")
    # The model started from the data root (blocked as a whole: db, secrets) ...
    r = _run("file_search", {"root": str(paths.DATA_ROOT), "query": "英文合約"})
    assert r.success, r.error_message
    assert any(Path(m["path"]).resolve() == target.resolve() for m in r.data["matches"])
    # ... and what is protected inside it never comes back, whatever root is named.
    secret = paths.DATA_ROOT / "db"
    secret.mkdir(parents=True, exist_ok=True)
    (secret / "keyring_secret_probe.txt").write_text("x", encoding="utf-8")
    probe = _run("file_search", {"root": str(secret), "query": "keyring_secret_probe"})
    assert not (probe.data or {}).get("matches")
    outside = _run("file_search", {"root": r"C:\Windows\System32", "query": "kernel32"})
    assert not outside.success


def test_a_meeting_recording_is_heard_like_a_video(monkeypatch):
    from app.tools import video as video_tool

    folder = paths.UPLOADS_PATH / "小言測試_日常"
    folder.mkdir(parents=True, exist_ok=True)
    wav = folder / "會議錄音.wav"
    sr = 16000
    tone = (0.2 * np.sin(2 * np.pi * 300 * np.arange(sr * 3) / sr) * 32767).astype("<i2")
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(tone.tobytes())
    monkeypatch.setattr(video_tool, "_transcriber", lambda words=False: (
        lambda _w: {"ok": True, "segments": [(0.1, 2.5, "預算確定是二十萬元。")],
                    "words": [(0.1, 1.0, "預算"), (1.0, 2.5, "二十萬元。")]}))
    r = _run("video_transcript", {"path": str(wav)})
    assert r.success and "二十萬元" in r.summary


def test_writing_from_facts_is_not_exporting_them_as_the_document():
    from app.agent import document_output

    asked = "幫我寫一份履歷，做成 Word：我叫王小明，3年行銷經驗，會 Canva 和 GA4，想應徵社群經理"
    assert document_output.maybe_handle(asked, "c-resume") is None      # the loop writes it


def test_a_word_file_with_nothing_under_the_title_is_not_verified(tmp_path):
    r = _run("create_document", {"title": "我叫王小明", "blocks": [{"type": "paragraph", "text": "我叫王小明"}]})
    assert r.success and not r.verified and "沒有內文" in r.summary


def test_a_guessed_folder_inside_the_data_root_still_finds_the_upload():
    folder = paths.UPLOADS_PATH / "小言測試_日常"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "銷售資料.xlsx").write_bytes(b"x")
    guessed = paths.DATA_ROOT / "小言測試_日常"                      # does not exist
    r = _run("file_search", {"root": str(guessed), "query": "銷售資料"})
    assert r.success and r.data["matches"], r.error_message


def test_a_folder_named_without_a_path_is_looked_for_by_name():
    """The model passed root=「小言測試_日常」; resolved against the app folder it was refused."""
    folder = paths.UPLOADS_PATH / "小言測試_日常"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "銷售資料.xlsx").write_bytes(b"x")
    r = _run("file_search", {"root": "小言測試_日常", "query": "銷售資料"})
    assert r.success and r.data["matches"], r.error_message
