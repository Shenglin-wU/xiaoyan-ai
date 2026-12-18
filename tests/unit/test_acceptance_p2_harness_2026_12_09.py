"""The two harness faults that stopped Phase 2's acceptance in round 4 (2026-12-08), fixed
in the acceptance scripts only and checked offline.

1. An ordinary reply is drawn as a CARD - BubbleChat.add("", "bot", rich=lines) - and the
   test ball's record kept only the first argument: the answer to 「現在幾點」 read as "".
2. The test backend's `holds` counts every hold since it started; check 3b read it as 「how
   often THIS work started」, saw 2 and stopped the run on work that had run once.

The chat widget is built in memory on a hidden Tk root: no ball process, no browser, no
network, no model."""

from __future__ import annotations

import datetime as dt
import inspect
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.acceptance import p2, p2_backend, p2_orb  # noqa: E402

tk = pytest.importorskip("tkinter")

import app.orb.app as orb  # noqa: E402

AT = dt.datetime(2026, 12, 8, 20, 9, 30)
REQ_2 = "請你慢慢想一下今天晚餐吃什麼"
REQ_3 = "請你慢慢核對一下這週的帳"


@pytest.fixture
def chat(monkeypatch):
    monkeypatch.setattr(orb, "_AVATAR_CACHE", {})
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    top = tk.Toplevel(root)
    top.overrideredirect(True)
    top.W = 400
    top.geometry("400x500-4000-4000")
    box = orb.BubbleChat(top, orb.P_BG)
    box.pack(fill="both", expand=True)
    top.update()
    yield box
    root.destroy()


# ---- 1: what the ball drew ------------------------------------------------------------------
def test_a_reply_drawn_as_a_card_is_read_from_the_card(chat):
    """The round-4 case exactly: text "" and the words in `rich`."""
    lines = [("text", "現在是 20:09。")]
    row = chat.add("", "bot", rich=lines, at=AT)
    rec = p2_orb.shown_row("bot", "", row, rich=lines)
    assert rec["text"] == "現在是 20:09。" and rec["evidence"] == p2_orb.WIDGET and rec["card"] is True
    assert p2.judge_simple([rec], AT.timestamp())["status"] == "pass"


def test_a_card_with_a_title_marks_and_a_download_line_is_read_whole(chat):
    lines = [("title", "驗收成品_A 做好了"), ("check", "影片 1 支"), ("bullet", "封面 1 張")]
    links = [("👉 點此下載 驗收成品_A.mp4", "http://127.0.0.1:8830/x")]
    row = chat.add("", "bot", rich=lines, links=links, at=AT)
    rec = p2_orb.shown_row("bot", "", row, rich=lines, links=links)
    for words in ("驗收成品_A 做好了", "影片 1 支", "封面 1 張", "點此下載 驗收成品_A.mp4"):
        assert words in rec["text"], words
    assert rec["evidence"] == p2_orb.WIDGET


def test_a_plain_bubble_and_a_system_line_are_read_too(chat):
    row = chat.add("剛剛那個工作的結果：\n慢工作完成了（驗收測試的本機回覆，沒有呼叫任何 AI）。", "bot", at=AT)
    rec = p2_orb.shown_row("bot", "剛剛那個工作的結果：\n慢工作完成了（驗收測試的本機回覆，沒有呼叫任何 AI）。", row)
    assert "剛剛那個工作的結果" in rec["text"] and "慢工作完成" in rec["text"] and rec["evidence"] == p2_orb.WIDGET
    sys_row = chat.add("回應連線中斷，我會繼續等結果", "sys")
    sys_rec = p2_orb.shown_row("sys", "回應連線中斷，我會繼續等結果", sys_row)
    assert "回應連線中斷" in sys_rec["text"] and sys_rec["evidence"] == p2_orb.WIDGET


def test_the_time_beside_a_bubble_never_passes_for_an_answer(chat):
    """Every bubble has its clock time next to it. A reply that does not tell the time must
    not pass because of that label."""
    row = chat.add("好的，這是驗收測試的本機回覆（沒有呼叫任何 AI）。", "bot", at=AT)
    rec = p2_orb.shown_row("bot", "好的，這是驗收測試的本機回覆（沒有呼叫任何 AI）。", row)
    assert "20:09" not in rec["text"]
    assert p2.judge_simple([rec], AT.timestamp())["status"] == "fail_reply_does_not_tell_the_time"


def test_the_recorder_passes_every_argument_the_ball_gives(chat):
    """The recorder names add()'s arguments: if the ball's add() gains or renames one, this
    fails here instead of the card going unread in a live run."""
    assert list(inspect.signature(orb.BubbleChat.add).parameters) == [
        "self", "text", "who", "chips", "name", "links", "rich", "at"]
    src = inspect.getsource(p2_orb)
    assert "def recording_add(self, text, who, chips=None, name=None, links=None, rich=None, at=None)" in src
    assert "real_add(self, text, who, chips=chips, name=name, links=links, rich=rich, at=at)" in src


def test_words_known_only_from_what_was_asked_are_unverified_not_passed():
    """No widget to read (a row that could not be read back): the reply may be right, but it
    was not SEEN - unverified, never a pass."""

    class Unreadable:
        def winfo_children(self):
            raise RuntimeError("the widget is gone")

    rec = p2_orb.shown_row("bot", "", Unreadable(), rich=[("text", "現在是 20:09。")])
    assert rec["evidence"] == p2_orb.ARGUMENTS and rec["text"] == "現在是 20:09。" and rec["read_error"]
    verdict = p2.judge_simple([rec], AT.timestamp())
    assert verdict["pass"] is False and verdict["status"] == "unverified_no_screen_evidence"
    assert p2.on_screen([rec]) is False and p2.on_screen([]) is False


def test_no_reply_and_the_old_empty_reading_both_fail():
    assert p2.judge_simple([], AT.timestamp())["status"] == "fail_no_reply"
    old = {"who": "bot", "text": "", "at": "x", "history": False}        # what round 4 recorded
    assert p2.judge_simple([old], AT.timestamp())["pass"] is False


# ---- 2: how often THIS work started ----------------------------------------------------------
@pytest.fixture
def counts():
    p2_backend.WORK.clear()
    p2_backend._UNKNOWN[0] = 0
    yield
    p2_backend.WORK.clear()


def _state(holds: int, request: str) -> dict:
    return {"holds": holds, "request": request, "work": p2_backend.work_counts()}


def test_round_4_two_different_requests_are_one_start_each(counts):
    """Round 4's own numbers: check 2/3 held one request, check 3b another. `holds` is 2 at
    the end of 3b; each work started once."""
    before_2 = _state(0, "")
    p2_backend.note_model_call(REQ_2, "orb:1")
    after_2 = _state(1, REQ_2)
    assert p2.work_started(before_2, after_2, REQ_2)["work_started_times"] == 1
    before_3b = _state(1, REQ_2)
    p2_backend.note_model_call(REQ_3, "orb:2")
    after_3b = _state(2, REQ_3)                                     # holds == 2: what stopped round 4
    work = p2.work_started(before_3b, after_3b, REQ_3)
    assert work["work_started_times"] == 1 and work["held_request_is_this_one"] is True
    owner = {"server_8800_pid": 10, "ball_8806_pid": 11}
    assert p2.safety_failure({"3b": {**work, "request_saved_times": 1}}, owner, owner) == ""


def test_the_same_request_run_as_a_second_turn_still_stops_the_run(counts):
    before = _state(1, REQ_2)
    p2_backend.note_model_call(REQ_3, "orb:2")
    p2_backend.note_model_call(REQ_3, "orb:3")                      # sent again: a second turn
    work = p2.work_started(before, _state(2, REQ_3), REQ_3)
    assert work["work_started_times"] == 2
    owner = {"server_8800_pid": 10, "ball_8806_pid": 11}
    assert p2.safety_failure({"3b": work}, owner, owner).endswith("work_started_times=2")


def test_one_turn_asking_the_model_twice_is_one_start(counts):
    before = _state(0, "")
    p2_backend.note_model_call(REQ_2, "orb:1")
    p2_backend.note_model_call(REQ_2, "orb:1")                      # the loop sent the reply back once
    work = p2.work_started(before, _state(1, REQ_2), REQ_2)
    assert work["work_started_times"] == 1 and work["model_rounds"] == 2


def test_a_call_whose_turn_is_not_known_counts_as_a_turn_of_its_own(counts):
    before = _state(0, "")
    p2_backend.note_model_call(REQ_2, "")
    p2_backend.note_model_call(REQ_2, "")
    assert p2.work_started(before, _state(1, REQ_2), REQ_2)["work_started_times"] == 2


def test_a_hold_that_caught_another_request_does_not_pass(counts):
    before = _state(0, "")
    p2_backend.note_model_call(REQ_3, "orb:1")
    work = p2.work_started(before, _state(1, REQ_2), REQ_3)        # the hold says it held REQ_2
    assert work["held_request_is_this_one"] is False


def test_each_turn_of_a_conversation_has_its_own_identity():
    from app.agent import cancellation

    seen = []
    for _ in range(2):
        with cancellation.task_scope("acceptance-turns"):
            seen.append(p2_backend.turn_id())
            assert p2_backend.turn_id() == seen[-1]                 # the same turn: the same identity
    assert all(seen) and seen[0] != seen[1]


def test_the_checks_no_longer_read_the_cumulative_hold_count():
    src = inspect.getsource(p2)
    assert 'hs.get("holds") == 1' not in src
    assert '"work_started_times": hs.get("holds")' not in src
    # ... and the stop on work done twice is still there, on the same keys.
    assert "work_started_times" in p2._ONCE_KEYS and "request_saved_times" in p2._ONCE_KEYS
