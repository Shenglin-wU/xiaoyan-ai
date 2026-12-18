"""Long work goes on behind the conversation (owner, 2026-11-12: 「背景子任務」).

A film takes minutes to cut and a new sentence from the owner threw it away. The work
here is a stand-in that takes a moment and listens for a stop exactly as the film tools
do; the job machinery, the cancellation identities and the telling are real.
"""
from __future__ import annotations

import threading
import time
import uuid

import pytest

from app.agent import background_jobs, cancellation, interrupt_controller, progress_bus, turn_context
from app.db import database
from app.runtime import notifications
from app.tools import results


@pytest.fixture(autouse=True)
def quiet_start(monkeypatch):
    monkeypatch.setattr(background_jobs, "STARTS_WITHIN_S", 0.15)
    monkeypatch.setattr(background_jobs, "STOP_WAIT_S", 3.0)
    with background_jobs._LOCK:
        background_jobs._JOBS.clear()
        background_jobs._MOVED.clear()
    yield
    for job in background_jobs.running():
        cancellation.request_cancel(job.cancel_id)
        job.done.wait(3)


def _conv() -> str:
    return "bg-" + uuid.uuid4().hex[:8]


def _work(seconds: float, seen: dict | None = None, *, fail: bool = False):
    def work():
        if seen is not None:
            seen["conversation"] = cancellation.active()
            seen["owner_text"] = turn_context.owner_text()
            seen["thread"] = threading.get_ident()
        if fail:
            return results.fail("file_not_found", "找不到那支影片。")
        end = time.time() + seconds
        while time.time() < end:
            if cancellation.active_cancelled():
                return results.fail("cancelled", "已經停下來了。")
            progress_bus.report("畫面 3/5 段完成")
            time.sleep(0.02)
        return results.ok("影片剪好了：成品.mp4，共 30 秒。", {"seconds": 30}, executed=True, verified=True,
                          verification_evidence=["film_read_back"])
    return work


class Turn:
    """A turn's thread: registered as the conversation's running task, as the loop does."""

    def __init__(self, conv: str, fn):
        self.conv, self.result, self.fn = conv, None, fn
        self.thread = threading.Thread(target=self._run, daemon=True)
        cancellation.start(conv)
        self.generation = cancellation.generation(conv)
        self.thread.start()

    def _run(self):
        cancellation.set_active(self.conv)
        turn_context.set_owner_text("幫我把這支影片剪成 30 秒")
        try:
            self.result = self.fn()
        finally:
            cancellation.finish(self.conv, generation=self.generation)
            cancellation.set_active(None)

    def join(self, timeout=6.0):
        self.thread.join(timeout)
        assert not self.thread.is_alive(), "the turn never came back"
        return self.result


def _told(conv: str) -> list[str]:
    return [m["content"] for m in database.recent_messages(conv, limit=10) if m["role"] == "assistant"]


def _wait(condition, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.03)
    return False


def test_a_film_nobody_interrupts_ends_as_it_always_did():
    conv = _conv()
    seen: dict = {}

    result = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(0.2, seen))).join()

    assert result.success and result.verified and "成品.mp4" in result.summary
    assert seen["conversation"] == conv and seen["owner_text"] == "幫我把這支影片剪成 30 秒"
    assert _told(conv) == [] and background_jobs.running() == []
    assert background_jobs.listing(conv) == []        # answered in its own turn: not 「background work」


def test_without_a_turn_around_it_the_work_simply_runs():
    seen: dict = {}
    result = background_jobs.run("video_edit", "剪影片", _work(0.05, seen))
    assert result.success and seen["thread"] == threading.get_ident()


def test_a_new_request_lets_the_film_go_on_behind_and_its_end_is_told_once():
    conv = _conv()
    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(0.8)))
    assert _wait(lambda: background_jobs.running(conv))

    moved = interrupt_controller.let_running_work_go_on(conv, "幫我查明天台北的天氣")
    cancellation.start(conv)                                # the new turn registers itself
    let_go = turn.join()

    assert moved == "剪影片「尾牙」"
    assert let_go.success and not let_go.verified and let_go.data["background_job"]
    assert "不要說已經完成" in let_go.summary
    assert [j.title for j in background_jobs.running(conv, background_only=True)] == ["剪影片「尾牙」"]
    assert "放到背景" in background_jobs.take_moved_note(conv) and background_jobs.take_moved_note(conv) == ""
    assert _wait(lambda: _told(conv))                        # the film ends behind the new turn
    assert len(_told(conv)) == 1 and "做好了" in _told(conv)[0]
    notices = [n for n in notifications.list_notifications(limit=20) if n.get("conversation_id") == conv]
    assert [n["kind"] for n in notices] == ["task_done"]


@pytest.mark.parametrize("said", ["現在幾點", "謝謝", "幫我寫一封請假信"])
def test_any_other_sentence_lets_the_film_go_on(said):
    """A question is not 「a new task command」, and the cut was stopped 23 s in (live)."""
    conv = _conv()
    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(0.6)))
    assert _wait(lambda: background_jobs.running(conv))

    assert interrupt_controller.let_running_work_go_on(conv, said) == "剪影片「尾牙」"
    cancellation.start(conv)
    assert turn.join().data["background_job"]


def test_a_rewording_with_a_number_of_its_own_is_not_used(monkeypatch, tmp_path):
    from app.agent import memory_digest

    film = tmp_path / "成品.mp4"
    job = background_jobs.Job("video_edit", "剪影片「尾牙」", "c")
    job.state = background_jobs.DONE
    result = results.ok("影片剪好了，共 135 秒，2 個切點。", {"local_path": str(film)}, executed=True, verified=True)

    monkeypatch.setattr(memory_digest, "_ask", lambda prompt: '{"text": "成品.mp4 剪好了，共 135 秒。"}')
    assert background_jobs._say(job, result) == "背景的工作做好了：成品.mp4 剪好了，共 135 秒。"
    monkeypatch.setattr(memory_digest, "_ask", lambda prompt: '{"text": "成品.mp4 剪好了，共 140 秒、3 個轉場。"}')
    assert background_jobs._say(job, result).startswith("背景的「剪影片「尾牙」」做好了，檔案是「成品.mp4」。")
    monkeypatch.setattr(memory_digest, "_ask", lambda prompt: '{"text": "影片剪好了，共 135 秒。"}')   # lost the name
    assert "成品.mp4" in background_jobs._say(job, result)


@pytest.mark.parametrize("said", ["停", "不是 30 秒，是 60 秒", "暫停"])
def test_a_stop_or_a_correction_still_stops_the_film(said):
    conv = _conv()
    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(5.0)))
    assert _wait(lambda: background_jobs.running(conv))

    assert interrupt_controller.let_running_work_go_on(conv, said) == ""
    cancellation.request_cancel(conv)
    result = turn.join()

    assert not result.success and result.error_type == "cancelled"
    assert background_jobs.running(conv) == [] and _told(conv) == []


def test_asked_for_the_background_it_answers_at_once_and_tells_when_done():
    conv = _conv()
    t0 = time.time()

    result = Turn(conv, lambda: background_jobs.run("video_produce", "做影片「台南小吃」", _work(0.7),
                                                    background=True)).join()

    assert time.time() - t0 < 0.6 and result.data["background_job"]
    assert _wait(lambda: _told(conv)) and "台南小吃" in _told(conv)[0]


def test_asked_for_the_background_a_failure_at_the_start_is_the_answer():
    conv = _conv()
    result = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片", _work(0, fail=True),
                                                    background=True)).join()
    assert not result.success and result.error_type == "file_not_found"
    assert _told(conv) == []


def test_a_job_behind_is_stopped_by_name_and_never_stops_the_turn_in_front():
    conv = _conv()
    Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(5.0), background=True)).join()
    assert _wait(lambda: background_jobs.running(conv, background_only=True))
    front = Turn(conv, lambda: (time.sleep(0.3), cancellation.active_cancelled())[1])

    stopped = background_jobs.cancel(conv, match="尾牙")

    assert [s["title"] for s in stopped] == ["剪影片「尾牙」"]
    assert front.join() is False                              # the turn in front was not stopped
    assert _wait(lambda: not background_jobs.running(conv))
    assert _wait(lambda: _told(conv)) and "停下來" in _told(conv)[0]
    assert background_jobs.cancel(conv, match="尾牙") == []


def test_the_turn_in_front_being_taken_over_does_not_stop_the_job_behind():
    conv = _conv()
    Turn(conv, lambda: background_jobs.run("video_edit", "剪影片", _work(0.6), background=True)).join()
    for _ in range(3):                                        # three more turns come and go
        cancellation.start(conv)
        cancellation.request_cancel(conv)
    assert _wait(lambda: _told(conv)) and "做好了" in _told(conv)[0]


def test_a_job_behind_is_not_the_owners_task_in_front():
    conv = _conv()
    Turn(conv, lambda: background_jobs.run("video_edit", "剪影片", _work(0.5), background=True)).join()
    assert _wait(lambda: background_jobs.running(conv, background_only=True))
    assert not any(str(t).startswith("bg:") for t in cancellation.running_tasks())
    assert cancellation.active() is None                      # this thread drives nothing
    assert cancellation.active_cancelled() is False


def test_how_far_it_is_can_be_asked(monkeypatch):
    conv = _conv()
    Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(0.6), background=True)).join()
    assert _wait(lambda: any(j.progress for j in background_jobs.running(conv)))

    note = background_jobs.note_for_turn(conv)
    listed = background_jobs.listing(conv)

    assert "剪影片「尾牙」" in note and "畫面 3/5 段完成" in note and "background_work" in note
    assert listed[0]["state"] == "running" and listed[0]["background"] is True
    assert background_jobs.note_for_turn("another-conversation") == ""


def test_only_so_many_go_on_behind_at_once(monkeypatch):
    monkeypatch.setattr(background_jobs, "MAX_BACKGROUND", 1)
    conv = _conv()
    Turn(conv, lambda: background_jobs.run("video_edit", "第一支", _work(1.5), background=True)).join()
    second = Turn(conv, lambda: background_jobs.run("video_edit", "第二支", _work(5.0)))
    assert _wait(lambda: len(background_jobs.running(conv)) == 2)

    assert interrupt_controller.let_running_work_go_on(conv, "幫我查明天台北的天氣") == ""   # no room behind
    cancellation.request_cancel(conv)

    assert second.join().error_type == "cancelled"


def test_a_restart_that_cut_a_job_off_is_said_once(monkeypatch):
    conv = _conv()
    Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(5.0), background=True)).join()
    assert _wait(lambda: background_jobs.running(conv, background_only=True))
    job = background_jobs.running(conv)[0]
    with background_jobs._LOCK:                               # the process went away with the job in it
        background_jobs._JOBS.clear()

    assert background_jobs.note_interrupted_by_restart() == ["剪影片「尾牙」"]
    assert background_jobs.note_interrupted_by_restart() == []
    notices = [n for n in notifications.list_notifications(limit=20) if n.get("conversation_id") == conv]
    assert len(notices) == 1 and "中斷" in notices[0]["body"]
    cancellation.request_cancel(job.cancel_id)


def test_the_interrupt_channel_says_the_film_goes_on_and_a_bare_stop_stops_it():
    conv = _conv()
    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(5.0)))
    assert _wait(lambda: background_jobs.running(conv))

    out = interrupt_controller.handle(conv, "幫我查明天台北的天氣")

    assert out["type"] == interrupt_controller.NEW_TASK and "放到背景繼續做" in out["reply"]
    assert turn.join().data["background_job"]
    cancellation.finish(conv)                                  # nothing runs in front now
    cancellation.mark(conv, cancellation.COMPLETED)

    stop = interrupt_controller.handle(conv, "停")

    assert stop["handled"] and "背景的「剪影片「尾牙」」我停掉了" in stop["reply"]
    assert _wait(lambda: not background_jobs.running(conv))


# ---- review before 0.1.92 (2026-11-12) -------------------------------------------------
def _reports_only(seconds: float, seen: dict):
    """Work shaped like the real film tools: it never asks whether it was stopped, it only
    says where it is."""
    def work():
        end = time.time() + seconds
        while time.time() < end:
            progress_bus.report(f"剪接輸出中 {int((end - time.time()) * 10)}%")
            time.sleep(0.02)
        seen["finished"] = True
        return results.ok("影片剪好了：成品.mp4。", {"local_path": "C:/x/成品.mp4"}, executed=True, verified=True)
    return work


def test_a_stop_reaches_work_that_only_reports_where_it_is():
    """The film tools read no stop signal: a 「stopped」 cut rendered to the end, was saved,
    and was said to have stopped."""
    conv, seen = _conv(), {}
    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _reports_only(5.0, seen)))
    assert _wait(lambda: background_jobs.running(conv))

    cancellation.request_cancel(conv)
    result = turn.join()

    assert not result.success and result.error_type == "cancelled" and "finished" not in seen
    assert background_jobs.running(conv) == []


def test_a_film_that_finished_anyway_is_told_as_finished_not_as_stopped():
    conv = _conv()

    def deaf():
        time.sleep(0.5)                                       # hears nothing, reports nothing
        return results.ok("影片剪好了：成品.mp4。", {}, executed=True, verified=True)

    Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", deaf, background=True)).join()
    assert _wait(lambda: background_jobs.running(conv, background_only=True))
    job = background_jobs.running(conv)[0]

    background_jobs.cancel(conv)

    assert job.done.wait(3) and job.state == background_jobs.DONE
    assert _wait(lambda: _told(conv)) and "做好了" in _told(conv)[0] and "沒有做完" not in _told(conv)[0]


def test_the_stop_tool_says_when_it_was_too_late(monkeypatch):
    from app.tools import background as background_tool

    conv = _conv()

    def deaf():
        time.sleep(0.4)
        return results.ok("影片剪好了：成品.mp4。", {}, executed=True, verified=True)

    Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", deaf, background=True)).join()
    assert _wait(lambda: background_jobs.running(conv, background_only=True))
    cancellation.set_active(conv)
    try:
        out = background_tool._work({"action": "stop"})       # a model's own word for cancel
        looked = background_tool._work({"action": "whatever"})
    finally:
        cancellation.set_active(None)

    assert out.success and "來不及停" in out.summary and not out.verified
    assert looked.success and looked.error_type != "unknown_action"


def test_a_film_already_told_to_stop_is_not_said_to_go_on_behind():
    conv, seen = _conv(), {}
    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _reports_only(5.0, seen)))
    assert _wait(lambda: background_jobs.running(conv))
    job = background_jobs.running(conv)[0]
    with background_jobs._LOCK:
        job.stop_requested = True                             # 「停」 was said a moment ago

    assert interrupt_controller.let_running_work_go_on(conv, "幫我查明天台北的天氣") == ""
    cancellation.request_cancel(conv)

    assert turn.join().error_type == "cancelled"
    assert background_jobs.take_moved_note(conv) == ""


def test_a_film_that_ended_before_it_was_let_go_is_told_and_never_said_to_be_behind():
    conv = _conv()
    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(0.3)))
    assert _wait(lambda: background_jobs.running(conv))

    assert interrupt_controller.let_running_work_go_on(conv, "現在幾點") == "剪影片「尾牙」"
    turn.join()                                               # it ends by itself; nobody let go

    assert background_jobs.take_moved_note(conv) == ""
    assert _wait(lambda: _told(conv)) and len(_told(conv)) == 1 and "做好了" in _told(conv)[0]


@pytest.mark.parametrize("said,rest", [
    ("停，不要剪了", ""), ("影片不要剪了", ""), ("不用剪了", ""), ("別剪了", ""), ("不剪了", ""),
    ("停止剪輯", ""), ("取消剪片", ""), ("先不要剪", ""), ("那支影片先停", ""),
    ("停，幫我查明天天氣", "幫我查明天天氣"), ("取消，幫我查天氣", "幫我查天氣"),
    ("影片不用剪了啦", ""), ("影片不剪了，幫我查天氣", "幫我查天氣"), ("不用做了", ""), ("先不要做", ""),
])
def test_words_that_stop_the_film_stop_it(said, rest):
    """None of them is on the classifier's stop lists, so each sent the film to the
    background - the opposite of what was said."""
    conv = _conv()
    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(5.0)))
    assert _wait(lambda: background_jobs.running(conv))

    assert interrupt_controller.let_running_work_go_on(conv, said) == ""
    cancellation.start(conv)                                  # the new turn registers itself
    out = interrupt_controller.handle(conv, said, current_generation=cancellation.generation(conv),
                                      task_was_running=True)

    assert out["handled"] and out["type"] == interrupt_controller.CANCEL and "停下來" in out["reply"]
    assert (out.get("rest_text") or "") == rest and bool(out["needs_followup_turn"]) == bool(rest)
    assert turn.join().error_type == "cancelled"
    assert background_jobs.take_moved_note(conv) == "" and _told(conv) == []


@pytest.mark.parametrize("said", [
    "字幕不要做", "封面不用做了", "海報不用做了", "幫我查明天台北的天氣", "算了，還是用中文回答我",
    # The second review: each of these stopped the film.
    "影片不要停", "影片繼續剪不要停", "影片先不要停",            # the opposite was meant
    "影片是不是停了？", "影片怎麼停了",                          # questions
    "幫我把YouTube的影片暫停", "影片暫停", "直播的影片先停",     # something that is playing
    "這段不要剪", "第二段不要剪", "小孩那段不用剪了",            # keep a segment
    "把背景的下載取消", "背景不要了",
    "取消 明天下午的會議", "停止 分享螢幕",                      # a space is not a pause
])
def test_a_part_of_the_film_or_something_else_is_not_the_film(said):
    conv = _conv()
    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(0.6)))
    assert _wait(lambda: background_jobs.running(conv))
    assert not interrupt_controller._means_stop_the_film(conv, said)
    turn.join()


def test_with_no_film_being_cut_the_words_mean_nothing_here():
    conv = _conv()
    assert not interrupt_controller._means_stop_the_film(conv, "不用剪了")
    assert interrupt_controller.recut_with_change(conv, "字幕大一點") == ""


@pytest.mark.parametrize("said", ["字幕大一點", "改成直式的", "不要字幕", "重新剪一次", "再短一點",
                                  "標題改成尾牙精華", "剪成 20 秒就好",
                                  "字幕關掉", "配樂關掉", "配樂小聲一點"])   # the film's own part, not the PC's volume
def test_a_change_to_the_film_being_cut_cuts_it_once_with_the_change(said):
    """Twenty seconds in, the change was a new request: the old cut went on behind and the
    change was made to an older film."""
    conv = _conv()
    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(5.0)))
    assert _wait(lambda: background_jobs.running(conv))

    merged = interrupt_controller.recut_with_change(conv, said)

    assert merged == f"幫我把這支影片剪成 30 秒，{said}"
    assert interrupt_controller.let_running_work_go_on(conv, said) == ""
    cancellation.request_cancel(conv)
    assert turn.join().error_type == "cancelled" and background_jobs.take_moved_note(conv) == ""
    assert interrupt_controller.recut_with_change(conv, said) == ""      # nothing is being cut now


@pytest.mark.parametrize("said", ["再幫我剪另一支旅遊影片", "現在幾點", "提醒我十分鐘後開會", "音樂小聲一點",
                                  "字幕會有嗎", "YouTube播放音樂", "好，播一首音樂", "字幕by索兰威 字幕 by索兰威",
                                  "幫我寫一封感謝客戶的信，簡短一點", "再短一點，大概 50 字",
                                  "剛剛剪好的精選房屋導覽沒有封面，幫我補一張", "幫我做一段 30 秒輕快的背景音樂",
                                  # The second review:
                                  "快一點", "慢一點",                       # 「hurry up」, not a change
                                  "記事本字體調大一點", "把鬧鐘改到十分鐘", "計時器改成5分鐘",
                                  "信的標題改成請假申請", "書的封面換一張"])
def test_another_request_is_not_a_change_to_the_film(said):
    conv = _conv()
    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(0.6)))
    assert _wait(lambda: background_jobs.running(conv))
    assert interrupt_controller.film_change_base(conv, said) == ""
    turn.join()


def test_through_the_interrupt_channel_a_change_is_the_rest_of_the_request():
    conv = _conv()
    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(5.0)))
    assert _wait(lambda: background_jobs.running(conv))

    out = interrupt_controller.handle(conv, "字幕大一點")

    assert out["type"] == interrupt_controller.AMEND
    assert out["merged_text"] == "幫我把這支影片剪成 30 秒，字幕大一點"
    assert turn.join().error_type == "cancelled"
    interrupt_controller._PENDING_AMEND.pop(conv, None)


def test_a_change_to_a_film_still_being_made_behind_is_not_made_to_an_older_one():
    conv = _conv()
    Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(5.0), background=True)).join()
    assert _wait(lambda: background_jobs.running(conv, background_only=True))
    cancellation.set_active(conv)
    try:
        refused = background_jobs.revises_a_film_still_being_made("video_edit", {"revise_last": True})
        fresh = background_jobs.revises_a_film_still_being_made("video_edit", {"clips": ["a.mp4"]})
        other = background_jobs.revises_a_film_still_being_made("video_produce", {"revise_last": True})
    finally:
        cancellation.set_active(None)

    assert refused is not None and refused.error_type == "previous_film_still_running" and "尾牙" in refused.error_message
    assert fresh is None and other is None


def test_a_film_let_go_on_behind_has_made_no_file_yet():
    from app.agent import completion_claim

    assert not completion_claim.step_made_a_file({"success": True, "tool": "video_edit", "background": True})
    assert completion_claim.step_made_a_file({"success": True, "tool": "video_edit"})


def test_a_booked_run_never_leaves_work_behind(monkeypatch):
    from app.runtime import proactive

    monkeypatch.setattr(proactive, "executing_routine", lambda: True)
    conv, seen = _conv(), {}
    cancellation.start(conv)
    cancellation.set_active(conv)
    try:
        result = background_jobs.run("video_edit", "剪影片", _work(0.05, seen), background=True)
    finally:
        cancellation.set_active(None)
        cancellation.finish(conv)
    assert result.success and seen["thread"] == threading.get_ident() and "background_job" not in (result.data or {})


def test_the_owners_words_reach_the_job_thread():
    """The progress listener was named like the owner's 「heard」 note and shadowed it."""
    conv, seen = _conv(), {}
    Turn(conv, lambda: background_jobs.run("video_edit", "剪影片", _work(0.1, seen))).join()
    assert seen["owner_text"] == "幫我把這支影片剪成 30 秒"


# ---- the second review (of the fixes themselves) ---------------------------------------
def test_with_the_film_behind_a_bare_dont_do_it_is_not_about_the_film():
    """做 / 弄 name nothing: they stop only what is being done in front."""
    conv = _conv()
    Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(5.0), background=True)).join()
    assert _wait(lambda: background_jobs.running(conv, background_only=True))

    assert not interrupt_controller._means_stop_the_film(conv, "不用做了", task_running=False)
    assert not interrupt_controller._means_stop_the_film(conv, "先不要做", task_running=False)
    assert interrupt_controller._means_stop_the_film(conv, "影片不要剪了", task_running=False)
    assert interrupt_controller._means_stop_the_film(conv, "背景的影片停掉", task_running=False)


def test_a_film_started_by_a_short_answer_is_not_cut_again_from_that_answer():
    """job.request was 「要」 (the answer to 「要不要另外存專案？」): 「字幕大一點」 became
    「要，字幕大一點」 and the cut was stopped with the real request gone."""
    conv = _conv()
    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", _work(0.6)))
    assert _wait(lambda: background_jobs.running(conv))
    background_jobs.running(conv)[0].request = "要"

    assert interrupt_controller.recut_with_change(conv, "字幕大一點") == ""
    assert not background_jobs.running(conv)[0].stop_requested
    turn.join()


def test_a_film_in_front_that_was_told_to_stop_and_finished_anyway_is_told(tmp_path):
    """The reply said 「我停下來」 and the turn's own result is never shown: the finished
    film was on disk with nobody told. (The film is a real file: a job's end is told only
    with its outputs checked on disk - 2026-12-07.)"""
    conv, seen = _conv(), {}
    film = tmp_path / "成品.mp4"
    film.write_bytes(b"film")

    def deaf():
        time.sleep(0.6)                                       # reports nothing, hears nothing
        seen["finished"] = True
        return results.ok("影片剪好了：成品.mp4。", {"local_path": str(film)}, executed=True, verified=True)

    turn = Turn(conv, lambda: background_jobs.run("video_edit", "剪影片「尾牙」", deaf))
    assert _wait(lambda: background_jobs.running(conv))

    out = interrupt_controller.handle(conv, "影片不要剪了")
    turn.join()

    assert out["handled"] and "停下來" in out["reply"] and seen.get("finished")
    assert _wait(lambda: _told(conv)) and len(_told(conv)) == 1
    assert "來不及停" in _told(conv)[0] and "成品.mp4" in _told(conv)[0]

