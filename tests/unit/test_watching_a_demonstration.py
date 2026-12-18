"""小言 watches a demonstration and keeps the shape of the work, not a recording.

The user asked it to learn by watching them use the computer. What it observes is
deliberately narrow, because everything crossing that screen is theirs: banking,
passwords, client records, private messages. It reads one thing — the foreground
window — and keeps which application, on which document, in what order.

Recording starts only on an explicit instruction. There is no ambient mode: an
assistant that records by default gets exactly one chance to be wrong about it.
"""

from __future__ import annotations

import pytest

from app.desktop import demonstration


def _recorder(script):
    """Drive the recorder over a scripted sequence of (app, title, dwell_seconds)."""
    clock = {"t": 0.0}
    seen = []
    rec = demonstration.Recorder(now=lambda: clock["t"],
                                 look=lambda: seen[-1] if seen else None)
    rec.start()
    for app, title, dwell in script:
        seen.append({"process_name": app, "title": title})
        end = clock["t"] + dwell
        while clock["t"] < end:
            rec.observe()
            clock["t"] += 0.5
        rec.observe()
    return rec


@pytest.mark.parametrize("message", [
    "開始學我操作", "看我做一次", "我示範給你看", "記錄我的操作",
])
def test_recording_starts_only_when_asked(message):
    assert demonstration.asks_to_start(message) is True


@pytest.mark.parametrize("message", [
    "幫我查學區房價",          # 學 appears, and this is not a demonstration
    "我操作不太順",
    "幫我打開 Excel",
    "早安",
])
def test_ordinary_sentences_never_start_a_recording(message):
    assert demonstration.asks_to_start(message) is False


def test_it_says_what_it_is_and_is_not_watching():
    rec = demonstration.Recorder(now=lambda: 0.0, look=lambda: None)
    note = rec.start()["note"]
    # Since 2026-11-07 the steps inside a window are kept (owner asked); it still says
    # what is NOT kept.
    assert "密碼不記" in note and "剪貼簿" in note and "畫面" in note and "按鈕" in note


def test_nothing_is_observed_before_it_is_started():
    looked = []
    rec = demonstration.Recorder(now=lambda: 0.0,
                                 look=lambda: looked.append(1) or {"process_name": "x"})
    rec.observe()
    assert looked == [], "not recording means not looking, not just not storing"
    assert rec.steps == []


def test_the_order_of_the_work_is_what_is_kept():
    rec = _recorder([
        ("chrome.exe", "實價登錄 - Google Chrome", 6),
        ("EXCEL.EXE", "成交比較.xlsx - Excel", 12),
        ("chrome.exe", "實價登錄 - Google Chrome", 4),
    ])
    steps = rec.summary()
    assert [s["app"] for s in steps] == ["chrome.exe", "EXCEL.EXE", "chrome.exe"]


def test_a_window_glanced_at_is_not_a_step():
    rec = _recorder([
        ("chrome.exe", "實價登錄 - Google Chrome", 6),
        ("EXCEL.EXE", "成交比較.xlsx - Excel", 0.4),
        ("WINWORD.EXE", "客戶報告.docx - Word", 9),
    ])
    assert [s["app"] for s in rec.summary()] == ["chrome.exe", "WINWORD.EXE"]


def test_the_summary_reads_like_a_person_describing_the_work():
    rec = _recorder([
        ("EXCEL.EXE", "成交比較.xlsx - Excel", 8),
        ("WINWORD.EXE", "客戶報告.docx - Word", 8),
    ])
    described = rec.describe()
    assert "Excel：成交比較.xlsx" in described
    assert "EXCEL.EXE" not in described, "an executable name is not what a person says"
    assert "步驟，不是畫面" in described


def test_an_apps_own_title_suffix_goes_and_nothing_else_does():
    assert demonstration.document_name("實價登錄 - Google Chrome", "Chrome", "chrome.exe") == "實價登錄"
    assert demonstration.document_name("報表 - 2026年", "Excel", "EXCEL.EXE") == "報表 - 2026年"


def test_a_long_session_cannot_grow_without_bound():
    script = [(f"app{i}.exe", f"視窗 {i}", 2) for i in range(demonstration._MAX_EVENTS + 40)]
    assert len(_recorder(script).steps) == demonstration._MAX_EVENTS
