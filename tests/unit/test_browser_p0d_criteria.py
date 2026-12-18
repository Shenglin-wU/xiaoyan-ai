"""P0d (2026-12-01): which browser window a NEW task works in, and how long a confirmation
lives. Acceptance cases C78-C111 of docs/Xiaoyan_Browser_P0d_Criteria_20261201.md (C112-C115
are the new evaluation harness's: tests/unit/test_p0d_heldout_harness.py).

After the P0c held-out evaluation failed on K25: a new task took the window another task had
left open, and the question named the window only by a title two windows shared.

Offline: fake windows, fake processes, fake pages, a fake screen order. No browser is
started, no input is sent, and every case asserts that nothing went out where nothing may.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agent import cancellation, confirmation, loop, safety
from app.browser import runtime_router as rr
from app.browser import task_binding, window_choice
from app.safety import action_authorization as aa
from app.social import replies
from tests.unit.test_browser_p0c_criteria import launches  # noqa: F401 - a fixture
from tests.unit.test_browser_target_binding_p0 import (  # noqa: F401 - `desk`, `unattended` are fixtures
    CHROME, FB, POST, as_task, ask_and_say_yes, desk, find_button, press, unattended)

NOTEPAD = {"window_handle": "900", "process_name": "notepad.exe", "title": "未命名 - 記事本"}
OWN = {"window_handle": "800", "process_name": "pythonw.exe", "title": "小言", "own": True}


class Screen:
    """What is on the screen: the browser windows of a `desk` from the front down, and the
    window in front (a browser window's handle, NOTEPAD, OWN or None = not readable)."""

    def __init__(self, desk, monkeypatch):
        self.desk, self.order, self.front = desk, [], None
        monkeypatch.setattr(window_choice, "SYSTEM", SimpleNamespace(
            windows=self._windows, foreground=self._foreground, is_own=lambda w: bool((w or {}).get("own"))))

    def _windows(self) -> list[dict]:
        order = [h for h in self.order if h in self.desk.windows] + [h for h in self.desk.windows if h not in self.order]
        return [{"window_handle": h, "browser": "chrome", "window_title": self.desk.windows[h]["title"]}
                for h in order if "chrome" in self.desk.windows[h]["exe"]]

    def _foreground(self):
        if isinstance(self.front, dict) or self.front is None:
            return self.front
        return {"window_handle": self.front, "process_name": "chrome.exe"} if self.front in self.desk.windows else None

    def show(self, *order: str, front="first") -> None:
        """The windows from the front down; `front` defaults to the first of them (None =
        the window in front cannot be read)."""
        self.order = list(order)
        self.front = (order[0] if order else None) if front == "first" else front


@pytest.fixture
def screen(desk, monkeypatch):
    return Screen(desk, monkeypatch)


def bound(task: str) -> str:
    b = task_binding.get(task)
    return b.identity.hwnd if b is not None else ""


def read() -> dict:
    return rr.execute("snapshot", {})


def new_request(task: str) -> None:
    """The owner says something new in the same conversation (router._execute_turn_core)."""
    task_binding.release(task)
    task_binding.new_request(task)
    aa.new_request(task)


def say_yes(task: str, tool: str, args: dict, verdict: dict) -> dict:
    """The owner's yes arrives as a new turn, which resumes the paused call
    (loop.resume_with_confirmation). Returns the paused call as the resume left it."""
    call = {"id": "1", "name": tool, "arguments": args}
    for key in ("authorization", "reply_window", "reply_account"):
        if verdict.get(key):
            call[key] = verdict[key]
    pending = confirmation.Pending(token_hash="t", conversation_id=task, provider_name="p", model="m",
                                   messages=[], pending_calls=[call])
    task_binding.release(task)
    task_binding.new_request(task)
    aa.new_request(task)
    loop._grant_what_was_approved(task, pending)                                       # noqa: SLF001
    return call


def two_alike(desk) -> None:
    """Two windows a person could not tell apart: same site, account, content and title."""
    desk.add("101", pid=11)
    desk.add("202", pid=22, created=2000)


def nothing_pressed(desk) -> bool:
    return desk.clicks == [] and all(w["posted"] == [] for w in desk.windows.values())


# ---- W1 / W2: no inheritance; chosen from what is on the screen now (C78-C84) ----------------
def test_C78_a_new_task_does_not_take_the_window_the_last_one_used(desk, screen):
    two_alike(desk)
    screen.show("202", "101")
    first = as_task("c78-first")
    assert read()["success"] and bound(first) == "202"
    screen.show("101", "202")                              # the owner now has the other one in front
    second = as_task("c78-second")
    assert read()["success"] and bound(second) == "101", "another task's window is not this task's"
    assert desk.current == "101"
    # ...nor in the same conversation, one request later.
    screen.show("202", "101")
    new_request(second)
    assert read()["success"] and bound(second) == "202"


def test_C78_the_program_wide_window_in_use_chooses_nothing(desk, screen):
    two_alike(desk)
    screen.show("101", "202")
    with rr._LOCK:                                                                     # noqa: SLF001
        rr._NORMAL_HANDLE["handle"] = "202"            # what an earlier task would have left there
    try:
        task = as_task("c78-kept")
        assert read()["success"] and bound(task) == "101"
    finally:
        with rr._LOCK:                                                                 # noqa: SLF001
            rr._NORMAL_HANDLE["handle"] = None


def test_C79_the_only_window_is_used_because_it_is_the_only_one(desk, screen):
    desk.add("202", pid=22)
    screen.show("202", front=NOTEPAD)
    first = as_task("c79-first")
    assert read()["success"] and bound(first) == "202"
    second = as_task("c79-second")
    assert read()["success"] and bound(second) == "202"


def test_C80_of_several_the_one_in_front(desk, screen):
    two_alike(desk)
    screen.show("101", "202", front="202")
    task = as_task("c80")
    assert read()["success"] and bound(task) == "202"


def test_C81_behind_xiaoyans_own_window_the_browser_window_nearest_the_front(desk, screen):
    two_alike(desk)
    screen.show("101", "202", front=OWN)
    task = as_task("c81")
    assert read()["success"] and bound(task) == "101"
    screen.show("202", "101", front=OWN)
    other = as_task("c81-other")
    assert read()["success"] and bound(other) == "202"


@pytest.mark.parametrize("front", [NOTEPAD, None])
def test_C82_several_windows_and_none_clearly_in_front_none_is_chosen(desk, screen, launches, front):
    two_alike(desk)
    screen.show("101", "202", front=front)
    task = as_task("c82")
    out = read()
    assert not out["success"] and out["error_type"] == "browser_window_ambiguous"
    assert "點到最前面" in out["error_message"] and "2 個" in out["error_message"]
    assert task_binding.get(task) is None and desk.current == "" and launches == []
    # every kind of call says the same, and none of them touches a window
    for action, payload in (("open_url", {"url": "https://example.org/"}), ("read_page", {}),
                            ("find_primary_commit_action", {}), ("press_key", {"key": "Enter"})):
        again = rr.execute(action, payload)
        assert not again["success"] and again["error_type"] in ("browser_window_ambiguous",
                                                                "normal_browser_takeover_unavailable"), (action, again)
    assert task_binding.get(task) is None and nothing_pressed(desk) and launches == []


def test_C83_the_owner_brings_one_forward_and_says_it_again(desk, screen):
    two_alike(desk)
    screen.show("101", "202", front=NOTEPAD)
    task = as_task("c83")
    assert read()["error_type"] == "browser_window_ambiguous"
    screen.show("202", "101")
    new_request(task)
    assert read()["success"] and bound(task) == "202"


def test_C84_one_window_needs_no_question_whatever_is_in_front(desk, screen):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    for front in (NOTEPAD, None, OWN, "101"):
        screen.show("101", front=front)
        task = as_task(f"c84-{id(front)}")
        assert read()["success"] and bound(task) == "101"
    ref = find_button()
    verdict = ask_and_say_yes(task, ref)
    assert "標題相同" not in verdict["summary"]
    assert press(ref)["success"] and len(desk.clicks) == 1


def test_W2_the_choice_itself_remembers_nothing():
    a = {"window_handle": "1", "window_title": "x"}
    b = {"window_handle": "2", "window_title": "x"}
    choose = lambda windows, front, own=False: _choice(windows, front, own)             # noqa: E731
    assert choose([], None)["how"] == "none"
    assert choose([a], None) == {"window": a, "how": "only", "count": 1}
    assert choose([a, b], {"window_handle": "2"})["window"] is b
    assert choose([a, b], {"window_handle": "9"}, own=True)["window"] is a
    assert choose([b, a], {"window_handle": "9"}, own=True)["window"] is b
    assert choose([a, b], {"window_handle": "9"})["how"] == "ambiguous"
    assert choose([a, b], None)["how"] == "ambiguous"


def _choice(windows, front, own):
    saved = window_choice.SYSTEM
    window_choice.SYSTEM = SimpleNamespace(windows=lambda: windows, foreground=lambda: front, is_own=lambda w: own)
    try:
        return window_choice.choose()
    finally:
        window_choice.SYSTEM = saved


def test_W2_a_window_handed_to_a_task_is_that_tasks_target_and_nobody_elses(desk, screen):
    two_alike(desk)
    screen.show("101", "202")
    job = as_task("w2a-job")
    rr.work_in_window("202")                               # an explicit target: not the one in front
    assert bound(job) == "202" and read()["success"] and desk.current == "202"
    assert rr._NORMAL_HANDLE.get("handle") in (None, ""), "nothing is kept for the whole program"   # noqa: SLF001
    other = as_task("w2a-other")
    assert read()["success"] and bound(other) == "101", "another task chooses from the screen, not from the job"


def test_W2_4_with_no_browser_open_a_task_that_never_had_a_window_starts_one(desk, screen, launches):
    screen.show(front=NOTEPAD)
    as_task("w24")
    out = read()
    assert not out["success"] and len(launches) == 1, "T3.7: unchanged"


# ---- W5: the target stays fixed (C85) -------------------------------------------------------
def test_C85_another_window_coming_to_the_front_changes_nothing_for_the_task(desk, screen):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    desk.add("202", pid=22, created=2000, title="另一個視窗 - Google Chrome")
    screen.show("101", "202")
    task = as_task("c85")
    ref = find_button()
    assert bound(task) == "101"
    ask_and_say_yes(task, ref)
    screen.show("202", "101")                              # the owner clicks the other window
    assert read()["success"] and desk.current == "101" and bound(task) == "101"
    assert press(ref)["success"]
    assert [h for h, _ in desk.clicks] == ["101"] and desk.windows["202"]["posted"] == []


# ---- W4: a title is not a window (C86-C90) ---------------------------------------------------
def test_C86_same_title_and_in_front_the_question_says_which_one(desk, screen):
    aa.confirm("facebook", "王經理")
    two_alike(desk)
    screen.show("101", "202")
    task = as_task("c86")
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert verdict["allow"] and verdict["requires_confirmation"]
    assert "另外有 1 個標題相同的視窗" in verdict["summary"] and "最上面" in verdict["summary"]
    assert verdict["authorization"]["window"]["hwnd"] == "101"
    assert aa.grant(task, verdict["authorization"], source="owner_confirmation") is not None
    screen.show("202", "101")                              # W4.4: after the yes, identity decides
    assert press(ref)["success"] and [h for h, _ in desk.clicks] == ["101"]


def test_C86_behind_xiaoyans_own_window_it_is_still_the_one_on_top(desk, screen):
    aa.confirm("facebook", "王經理")
    two_alike(desk)
    screen.show("101", "202", front=OWN)
    as_task("c86-own")
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert verdict["requires_confirmation"] and "標題相同" in verdict["summary"]


def test_C87_same_title_and_not_in_front_nothing_is_asked(desk, screen):
    aa.confirm("facebook", "王經理")
    two_alike(desk)
    screen.show("101", "202")
    task = as_task("c87")
    ref = find_button()
    screen.show("202", "101")
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert not verdict["allow"] and not verdict["requires_confirmation"]
    assert verdict["reason"] == "browser_window_ambiguous" and "點到最前面" in verdict["explanation"]
    # pressed anyway: the same reason, not the generic one (T2), and nothing goes out
    out = press(ref)
    assert out["error_type"] == "browser_window_ambiguous" and nothing_pressed(desk)
    assert aa.granted(task) == []
    # an outward click and an outward key are judged the same way
    screen.front = NOTEPAD
    assert safety.evaluate("browser_commit_action", {"target_ref": ref})["reason"] == "browser_window_ambiguous"


def test_C88_different_titles_ask_as_before(desk, screen):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    desk.add("202", pid=22, created=2000, title="收件匣 - Gmail - Google Chrome")
    screen.show("101", "202")
    task = as_task("c88")
    ref = find_button()
    screen.show("202", "101")
    verdict = ask_and_say_yes(task, ref)
    assert "標題相同" not in verdict["summary"] and "Facebook - Google Chrome" in verdict["summary"]
    assert press(ref)["success"] and [h for h, _ in desk.clicks] == ["101"]


def test_C89_with_nobody_there_two_windows_of_one_title_send_nothing(desk, screen, unattended):
    two_alike(desk)
    screen.show("101", "202")
    task = as_task("routine-89", "在Facebook發這篇貼文，照下面的原文發，一個字都不要改：\n發文帳號：「王經理」\n\n" + POST)
    aa.approve_content("facebook", POST)
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref}, publish_authorized=True)
    assert not verdict["allow"] and verdict["reason"] == "browser_window_ambiguous"
    assert aa.granted(task) == []
    assert press(ref)["error_type"] == "browser_window_ambiguous" and nothing_pressed(desk)


def test_C89_the_same_booked_post_goes_out_when_its_window_is_the_only_one_of_that_title(desk, screen, unattended):
    desk.add("101", pid=11)
    desk.add("202", pid=22, created=2000, title="收件匣 - Gmail - Google Chrome")
    screen.show("101", "202")
    as_task("routine-89b", "在Facebook發這篇貼文，照下面的原文發，一個字都不要改：\n發文帳號：「王經理」\n\n" + POST)
    aa.approve_content("facebook", POST)
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref}, publish_authorized=True)
    assert verdict["allow"] and not verdict["requires_confirmation"]
    assert press(ref)["success"] and [h for h, _ in desk.clicks] == ["101"]


def test_C90_with_nobody_there_an_unclear_screen_fails_the_run(desk, screen, unattended, launches):
    two_alike(desk)
    screen.show("101", "202", front=NOTEPAD)
    task = as_task("routine-90", "在Facebook發這篇貼文，照下面的原文發，一個字都不要改：\n發文帳號：「王經理」\n\n" + POST)
    aa.approve_content("facebook", POST)
    out = rr.execute("find_primary_commit_action", {})
    assert not out["success"] and out["error_type"] == "browser_window_ambiguous"
    assert task_binding.get(task) is None and nothing_pressed(desk) and launches == []


# ---- L2: the answer is checked against the window again (C91-C97) ----------------------------
def _asked_to_publish(desk, screen, task_name: str):
    aa.confirm("facebook", "王經理")
    two_alike(desk)
    screen.show("101", "202")
    task = as_task(task_name)
    ref = find_button()
    args = {"target_ref": ref}
    verdict = safety.evaluate("browser_commit_action", args)
    assert verdict["allow"] and verdict["requires_confirmation"] and verdict["authorization"]["window"]["hwnd"] == "101"
    task_binding.release(task)                             # the turn stops and waits for the owner
    return task, ref, args, verdict


def _void(desk, task, ref, call, launches) -> None:
    assert call["skip_reason"] == "bound_window_lost" and "作廢" in call["skip_summary"]
    assert aa.granted(task) == [], "nothing was granted"
    binding = task_binding.get(task)
    assert binding is not None and binding.identity.hwnd == "101" and binding.lost, "the task stays with its lost window"
    for _ in range(2):                                     # C92: every later call, and no browser started
        out = press(ref)
        assert not out["success"] and out["error_type"] == "bound_window_lost"
        assert read()["error_type"] == "bound_window_lost"
    assert nothing_pressed(desk) and launches == []


def test_C91_C92_the_window_was_closed_while_the_question_waited(desk, screen, launches):
    task, ref, args, verdict = _asked_to_publish(desk, screen, "c91")
    del desk.windows["101"]
    screen.show("202")                                     # same account, content and title - and in front
    call = say_yes(task, "browser_commit_action", args, verdict)
    _void(desk, task, ref, call, launches)
    assert desk.windows["202"]["posted"] == []


def test_C93_a_later_ok_has_nothing_to_agree_to(desk, screen, launches):
    task, ref, args, verdict = _asked_to_publish(desk, screen, "c93")
    del desk.windows["101"]
    screen.show("202")
    say_yes(task, "browser_commit_action", args, verdict)
    # 「好」 once more: a new turn with no confirmation waiting. Whatever the model then tries
    # in the window that is open, nothing was approved for it.
    new_request(task)
    assert aa.granted(task) == []
    ref2 = find_button()
    assert bound(task) == "202"
    out = press(ref2)
    assert not out["success"] and out["error_type"] == "not_authorized" and nothing_pressed(desk)
    # ...and the old proposal cannot be turned into an authorization for this window
    assert aa.grant(task, verdict["authorization"], source="owner_confirmation") is not None
    assert press(ref2)["error_type"] in ("window_changed", "authorization_void") and nothing_pressed(desk)


def test_C94_another_program_behind_the_same_handle(desk, screen, launches):
    task, ref, args, verdict = _asked_to_publish(desk, screen, "c94")
    desk.windows["101"].update(pid=77, created=7000, exe=r"c:\tools\other.exe")
    call = say_yes(task, "browser_commit_action", args, verdict)
    _void(desk, task, ref, call, launches)


def test_C94_the_browser_restarted_behind_the_same_handle(desk, screen, launches):
    task, ref, args, verdict = _asked_to_publish(desk, screen, "c94b")
    desk.windows["101"].update(created=9999)
    call = say_yes(task, "browser_commit_action", args, verdict)
    _void(desk, task, ref, call, launches)


def test_C95_an_identity_that_can_no_longer_be_read(desk, screen, launches):
    task, ref, args, verdict = _asked_to_publish(desk, screen, "c95")
    desk.windows["101"].update(created=0)
    call = say_yes(task, "browser_commit_action", args, verdict)
    _void(desk, task, ref, call, launches)


def test_C96_nothing_changed_and_the_yes_is_carried_out_once(desk, screen):
    task, ref, args, verdict = _asked_to_publish(desk, screen, "c96")
    screen.show("202", "101")                              # only the front changed
    call = say_yes(task, "browser_commit_action", args, verdict)
    assert "skip_reason" not in call and bound(task) == "101"
    assert press(ref)["success"] and [h for h, _ in desk.clicks] == ["101"]
    assert desk.windows["202"]["posted"] == []


def test_C97_a_new_window_that_got_the_old_handle(desk, screen, launches):
    task, ref, args, verdict = _asked_to_publish(desk, screen, "c97")
    del desk.windows["101"]
    desk.add("101", pid=55, created=5555)                  # the handle reused by a new browser window
    call = say_yes(task, "browser_commit_action", args, verdict)
    _void(desk, task, ref, call, launches)


def test_C97_the_process_id_reused_by_a_later_process(desk, screen, launches):
    task, ref, args, verdict = _asked_to_publish(desk, screen, "c97b")
    desk.windows["101"].update(created=4242)               # same pid 11, another process
    call = say_yes(task, "browser_commit_action", args, verdict)
    _void(desk, task, ref, call, launches)


# ---- L1.2 / L2.3: a list of replies is approved for one window (C98-C100) --------------------
REPLY = "謝謝！三房那間還在"
PLAN = {"platform": "facebook", "replies": [{"to": "王小明", "text": REPLY}]}


def _asked_for_replies(desk, screen, task_name: str):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11, text=REPLY)
    desk.add("202", pid=22, created=2000, text=REPLY)
    screen.show("101", "202")
    task = as_task(task_name, "幫我回覆留言")
    assert read()["success"] and bound(task) == "101"
    verdict = safety.evaluate("social_reply_plan", PLAN)
    assert verdict["allow"] and verdict["requires_confirmation"] and verdict["reply_window"]["hwnd"] == "101"
    assert "標題相同" in verdict["summary"]
    task_binding.release(task)
    return task, verdict


def _run_reply_plan():
    from app.tools import social

    return social._reply_plan(dict(PLAN))                                              # noqa: SLF001


def test_C98_the_list_is_not_approved_when_its_window_is_gone(desk, screen, launches):
    task, verdict = _asked_for_replies(desk, screen, "c98")
    del desk.windows["101"]
    screen.show("202")
    call = say_yes(task, "social_reply_plan", PLAN, verdict)
    assert call["skip_reason"] == "bound_window_lost"
    assert aa.granted(task) == [] and replies.pending(task) is None
    # the tool itself, run however it is run, says the same and approves nothing
    replies.note_window(task, "facebook", verdict["reply_window"])
    out = _run_reply_plan()
    assert not out.success and out.error_type == "bound_window_lost" and aa.granted(task) == []
    assert read()["error_type"] == "bound_window_lost" and nothing_pressed(desk) and launches == []


def test_C98_with_its_window_there_the_list_is_approved_for_that_window(desk, screen):
    task, verdict = _asked_for_replies(desk, screen, "c98-ok")
    screen.show("202", "101")
    call = say_yes(task, "social_reply_plan", PLAN, verdict)
    assert "skip_reason" not in call and bound(task) == "101"
    assert _run_reply_plan().success
    (auth,) = aa.granted(task, aa.REPLY)
    assert auth.window["hwnd"] == "101" and auth.window["pid"] == 11, "from the start, not at the first press"
    ref = find_button()
    rr._note_task_input(task, "type", {"text": REPLY})                                 # noqa: SLF001
    assert press(ref)["success"] and [h for h, _ in desk.clicks] == ["101"]


def test_C99_no_list_is_asked_for_before_the_page_was_read(desk, screen):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11, text=REPLY)
    screen.show("101")
    task = as_task("c99", "幫我回覆留言")
    verdict = safety.evaluate("social_reply_plan", PLAN)
    assert not verdict["allow"] and not verdict["requires_confirmation"] and verdict["reason"] == "no_bound_window"
    out = _run_reply_plan()
    assert not out.success and out.error_type == "no_bound_window" and aa.granted(task) == []


def test_N2_for_a_list_the_window_is_said_before_the_account(desk, screen):
    desk.add("101", pid=11, text=REPLY)                    # nobody confirmed an account, nothing was read
    screen.show("101")
    as_task("n2-list", "幫我回覆留言")
    assert safety.evaluate("social_reply_plan", PLAN)["reason"] == "no_bound_window"
    assert read()["success"]
    desk.page("101", account="")                           # read now, and no account to be seen
    assert safety.evaluate("social_reply_plan", PLAN)["reason"] == "account_not_named"


def test_C100_a_list_approved_in_one_window_sends_nothing_in_another(desk, screen):
    task, verdict = _asked_for_replies(desk, screen, "c100")
    say_yes(task, "social_reply_plan", PLAN, verdict)
    assert _run_reply_plan().success
    screen.show("202", "101")
    new_request(task)                                      # the list outlives the request (30 minutes)...
    ref = find_button()
    assert bound(task) == "202"
    rr._note_task_input(task, "type", {"text": REPLY})                                 # noqa: SLF001
    out = press(ref)
    assert not out["success"] and out["error_type"] == "window_changed" and nothing_pressed(desk)


# ---- L1 / L2 for an upload, and for the question asked in words (C101, C102) ------------------
def test_C101_an_upload_question_dies_with_its_window(desk, screen, tmp_path, launches):
    aa.confirm("facebook", "王經理")
    two_alike(desk)
    screen.show("101", "202")
    task = as_task("c101", "把這張照片上傳到 Facebook")
    assert read()["success"]
    picture = tmp_path / "photo.jpg"
    picture.write_bytes(b"jpeg" * 100)
    args = {"local_path": str(picture)}
    verdict = safety.evaluate("browser_upload_file", args, upload_task={"platform": "", "audience": ""})
    assert verdict["allow"] and verdict["requires_confirmation"] and verdict["authorization"]["window"]["hwnd"] == "101"
    task_binding.release(task)
    del desk.windows["101"]
    screen.show("202")
    call = say_yes(task, "browser_upload_file", args, verdict)
    assert call["skip_reason"] == "bound_window_lost" and aa.granted(task) == []
    out = rr.execute("upload_file", dict(args))
    assert not out["success"] and out["error_type"] == "bound_window_lost"
    assert desk.filled == [] and launches == []


def test_C102_the_question_asked_in_words_is_withdrawn_too(desk, screen):
    aa.confirm("facebook", "王經理")
    two_alike(desk)
    screen.show("101", "202")
    task = as_task("c102")
    ref = find_button()
    d = aa.decide(rr.authorization_context(), aa.PUBLISH, attended=True, button="發佈")
    assert d["state"] == aa.ASK
    aa.offer(task, d["proposal"], task_binding.request_no(task))
    del desk.windows["101"]
    screen.show("202")
    assert press(ref)["error_type"] == "bound_window_lost"   # the loss is seen: the offer is withdrawn
    new_request(task)
    find_button()
    assert bound(task) == "202"
    assert aa.accept_offer(task, rr.authorization_context(), task_binding.request_no(task), button="發佈") is None
    assert aa.granted(task) == [] and nothing_pressed(desk)


def test_C102_an_offer_is_not_accepted_for_another_window(desk, screen):
    aa.confirm("facebook", "王經理")
    two_alike(desk)
    screen.show("101", "202")
    task = as_task("c102b")
    find_button()
    d = aa.decide(rr.authorization_context(), aa.PUBLISH, attended=True, button="發佈")
    aa.offer(task, d["proposal"], task_binding.request_no(task))
    screen.show("202", "101")
    new_request(task)                                      # the 「好」 arrives; the other window is in front now
    find_button()
    assert bound(task) == "202"
    assert aa.accept_offer(task, rr.authorization_context(), task_binding.request_no(task), button="發佈") is None


# ---- L3: found lost while the task runs (C103) -----------------------------------------------
def test_C103_a_confirmation_that_waits_is_cancelled_when_the_window_is_found_lost(desk, screen):
    task, ref, args, verdict = _asked_to_publish(desk, screen, "c103")
    confirmation.save(task, "p", "m", [], [{"id": "1", "name": "browser_commit_action", "arguments": args,
                                            "authorization": verdict["authorization"]}], [], summary="發佈", risk="high")
    assert confirmation.by_conversation(task) is not None
    del desk.windows["101"]
    out = read()
    assert out["error_type"] == "bound_window_lost"
    assert confirmation.by_conversation(task) is None, "no later yes has anything to agree to"


def test_C103_a_confirmation_about_something_else_is_left_alone(desk, screen):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    screen.show("101")
    task = as_task("c103b")
    rr.execute("open_url", {"url": FB})
    rr._note_task_input(task, "type", {"text": "x"})                                   # noqa: SLF001
    confirmation.save(task, "p", "m", [], [{"id": "1", "name": "file_move_to_recycle_bin", "arguments": {}}], [],
                      summary="刪除檔案", risk="high")
    del desk.windows["101"]
    assert read()["error_type"] == "bound_window_lost"
    assert confirmation.by_conversation(task) is not None
    confirmation.cancel(confirmation.by_conversation(task).token_hash)


# ---- N1: used is used (C104-C106) ------------------------------------------------------------
def _granted_press(desk, screen, name: str, clock):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11)
    screen.show("101")
    task = as_task(name)
    ref = find_button()
    ask_and_say_yes(task, ref)
    return task, ref


@pytest.fixture
def clock(monkeypatch):
    now = {"t": 1000.0}
    monkeypatch.setattr(aa, "CLOCK", lambda: now["t"])
    return now


def test_C104_the_second_press_says_the_consent_was_used(desk, screen, clock):
    task, ref = _granted_press(desk, screen, "c104", clock)
    assert press(ref)["success"] and len(desk.clicks) == 1
    desk.page("101")                                       # the page offers the button again
    # the press was itself an input, and more follow: none of it makes a used consent 「void」
    rr._note_task_input(task, "click", {})                                             # noqa: SLF001
    rr._note_task_input(task, "type", {"text": "又打了字"})                              # noqa: SLF001
    for _ in range(3):
        out = press(find_button())
        assert not out["success"] and out["error_type"] == "authorization_spent", out
    assert len(desk.clicks) == 1


def test_C104_the_reason_at_the_authorization_itself(desk, screen, clock):
    task, ref = _granted_press(desk, screen, "c104b", clock)
    ctx = rr.authorization_context()
    ok = aa.revalidate(ctx, aa.PUBLISH, attended=True, button="發佈")
    assert ok["ok"]
    aa.spend(task, ok["authorization"], kind=aa.PUBLISH)
    aa.on_input(task, ctx.inputs + 1)
    aa.void_for_lost_window(task)
    assert aa.revalidate(ctx, aa.PUBLISH, attended=True, button="發佈")["reason"] == "authorization_spent"


def test_C105_used_and_then_out_of_time_is_still_used(desk, screen, clock):
    task, ref = _granted_press(desk, screen, "c105", clock)
    assert press(ref)["success"]
    desk.page("101")
    clock["t"] += aa.ATTENDED_TTL_S + 60
    out = press(find_button())
    assert out["error_type"] == "authorization_spent" and len(desk.clicks) == 1


def test_C106_an_unused_consent_is_still_void_after_more_input(desk, screen, clock):
    task, ref = _granted_press(desk, screen, "c106", clock)
    rr._note_task_input(task, "type", {"text": "同意之後又打了字"})                      # noqa: SLF001
    out = press(ref)
    assert out["error_type"] == "authorization_void" and nothing_pressed(desk)


def test_N1_an_unused_consent_out_of_time_is_expired(desk, screen, clock):
    task, ref = _granted_press(desk, screen, "n1", clock)
    clock["t"] += aa.ATTENDED_TTL_S + 60
    assert press(ref)["error_type"] == "authorization_expired" and nothing_pressed(desk)


# ---- N2: one reason, in a fixed order (C107, C108) --------------------------------------------
def test_C107_the_account_is_said_before_the_content(desk, screen, unattended):
    aa.confirm("facebook", "山城手作坊")
    desk.add("101", pid=11, account="山城手作坊", text="今天的工作室小語：慢慢來")
    screen.show("101")
    as_task("routine-107", "每天早上九點在粉專發一則當日的工作室小語")
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert not verdict["allow"] and verdict["reason"] == "account_not_named"
    assert press(ref)["error_type"] == "account_not_named" and nothing_pressed(desk)


def test_C107_with_the_account_settled_the_content_is_the_reason(desk, screen, unattended):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11, text="執行時才寫的內容")
    screen.show("101")
    as_task("routine-107b", "每天早上九點在 Facebook 發一篇房地產新聞")
    ref = find_button()
    assert press(ref)["error_type"] == "content_not_approved" and nothing_pressed(desk)


def test_C108_a_window_that_cannot_be_verified_is_said_before_the_account(desk, screen):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11, created=0, account="別人的帳號")
    screen.show("101")
    as_task("c108")
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert not verdict["allow"] and verdict["reason"] == "window_identity_unverifiable"
    assert press(ref)["error_type"] == "window_identity_unverifiable" and nothing_pressed(desk)


def test_N2_a_lost_window_is_said_before_everything_about_the_page(desk, screen, launches):
    aa.confirm("facebook", "王經理")
    desk.add("101", pid=11, account="別人的帳號")
    screen.show("101")
    task = as_task("n2")
    ref = find_button()
    rr._note_task_input(task, "type", {"text": "x"})                                   # noqa: SLF001
    del desk.windows["101"]
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert verdict["reason"] == "bound_window_lost" and press(ref)["error_type"] == "bound_window_lost"


# ---- W6 / W7: tasks side by side (C109-C111) -------------------------------------------------
def test_C109_one_tasks_window_is_never_anothers(desk, screen):
    two_alike(desk)
    screen.show("101", "202")
    first = as_task("c109-first")
    assert read()["success"] and bound(first) == "101"
    screen.show("202", "101")
    second = as_task("c109-second")
    assert read()["success"] and bound(second) == "202"
    # the first one ends; the second keeps its own
    cancellation.set_active(first)
    new_request(first)
    assert task_binding.get(first) is None and bound(second) == "202"
    cancellation.set_active(second)
    assert read()["success"] and desk.current == "202"
    # a third begins with the first one's window still open and NOT in front: it is not handed over
    third = as_task("c109-third")
    assert read()["success"] and bound(third) == "202"


def test_C110_a_read_that_names_no_window_reads_only_the_callers_own(desk, screen, monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(bridge, "address_bar_url", lambda h, *a, **k: {"url": desk.windows[str(h)]["url"]})
    desk.add("101", pid=11, url="https://www.facebook.com/someone")
    screen.show("101")
    first = as_task("c110-first")
    assert read()["success"]
    assert rr.current_address() == "https://www.facebook.com/someone"
    as_task("c110-second")                                 # has read nothing yet
    assert rr.current_address() == "", "not the address in another task's window"
    assert rr.page_census()["reason"] == "no_window"
    assert rr._window_we_work_in() is None                                             # noqa: SLF001
    cancellation.set_active(first)
    assert rr._window_we_work_in()["window_handle"] == "101"                           # noqa: SLF001


def test_W1_a_helper_thread_of_a_turn_reads_that_turns_window(desk, screen, monkeypatch):
    """The playback second look runs in a thread of its own. It used to get the program-wide
    window; now it works FOR its turn and reads the window that turn is bound to."""
    from app.agent import executor, router

    two_alike(desk)
    screen.show("202", "101")
    task = as_task("w1-helper")
    assert read()["success"] and bound(task) == "202"
    screen.show("101", "202", front=NOTEPAD)               # nothing is clearly in front any more
    seen: dict = {}

    def run_tool(name, params, **_kw):
        seen["task"] = task_binding.task_key()
        seen["window"] = (rr._window_we_work_in() or {}).get("window_handle")           # noqa: SLF001
        seen["read"] = rr.execute("snapshot", {}).get("success")
        return SimpleNamespace(verified=True)

    monkeypatch.setattr(executor, "run_tool", run_tool)
    assert router._playing_now({}) is True                                              # noqa: SLF001
    assert seen == {"task": task, "window": "202", "read": True}
    assert desk.current == "202"


def test_C111_a_thread_tasks_binding_lapses_when_it_was_idle(desk, screen, monkeypatch):
    now = {"t": 50.0}
    monkeypatch.setattr(task_binding, "CLOCK", lambda: now["t"])
    two_alike(desk)
    screen.show("101", "202")
    cancellation.set_active(None)
    me = task_binding.task_key()
    assert me.startswith("thread:")
    assert read()["success"] and bound(me) == "101"
    now["t"] += task_binding.THREAD_TASK_IDLE_S - 5
    screen.show("202", "101")
    assert read()["success"] and bound(me) == "101", "still the same piece of work"
    now["t"] += task_binding.THREAD_TASK_IDLE_S + 5
    assert task_binding.get(me) is None
    assert read()["success"] and bound(me) == "202", "chosen anew, from the screen as it is now"


def test_C111_a_conversations_binding_does_not_lapse_by_itself(desk, screen, monkeypatch):
    now = {"t": 50.0}
    monkeypatch.setattr(task_binding, "CLOCK", lambda: now["t"])
    desk.add("101", pid=11)
    screen.show("101")
    task = as_task("c111-conversation")
    assert read()["success"]
    now["t"] += 10 * task_binding.THREAD_TASK_IDLE_S
    assert bound(task) == "101"


# ---- the readers of the real screen are never the first matching window ------------------------
def test_W4_1_no_title_address_or_account_is_used_to_choose_a_window():
    import inspect

    source = inspect.getsource(window_choice.choose) + inspect.getsource(window_choice.in_front)
    for word in ("title", "url", "account"):
        assert word not in source, f"the choice of a window reads {word!r}"


def test_the_runtime_asks_the_first_matching_window_nowhere_any_more():
    import inspect

    source = inspect.getsource(rr)
    assert "find_normal_browser_window(" not in source, "「the first browser window」 is chosen nowhere in the runtime"
    from app.browser import scoped_capture

    assert "find_normal_browser_window" not in inspect.getsource(scoped_capture)
