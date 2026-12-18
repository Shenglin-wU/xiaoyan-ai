"""P0 repair (2026-11-30): a task is bound to ONE browser window by its whole identity, the
website account is read off the page, an authorization is bound to platform / account /
action / content / window / scope, and everything is checked again right before the press.

Acceptance cases A1-A26 of docs/Xiaoyan_Browser_Target_Binding_P0_Criteria_20261130.md.
Offline: fake windows, fake processes, fake pages. No browser is started, no input is sent.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from app.agent import cancellation, safety, turn_context
from app.browser import runtime_router as rr
from app.browser import task_binding, uia_commit, window_identity
from app.browser.window_identity import WindowIdentity
from app.safety import action_authorization as aa

FB = "https://www.facebook.com/"
CHROME = r"c:\program files\google\chrome\application\chrome.exe"
POST = "週六下午兩點，光明街社區開放參觀，歡迎預約。"


def composer(account: str = "王經理", text: str = POST, button: str = "發佈") -> list[dict]:
    els = [{"ref": "g1", "role": "button", "name": f"在想些什麼，{account}？", "bounds": [10, 10, 300, 40]}] if account else []
    els += [{"ref": "f1", "role": "edit", "name": "建立貼文", "value": text, "bounds": [10, 50, 600, 200]}]
    if button:
        els += [{"ref": "b1", "role": "button", "name": button, "enabled": True, "bounds": [500, 210, 600, 240],
                 "runtime_id": "42.7.1"}]
    return els


class Desk:
    """Fake browser windows, each with its process and its page."""

    def __init__(self, monkeypatch):
        self.windows: dict[str, dict] = {}
        self.clicks: list[tuple[str, dict]] = []
        self.filled: list[tuple[str, str]] = []
        self.dialogs: list[dict] = []
        self.dialog_owners: dict[str, str] = {}
        monkeypatch.setattr(window_identity, "SYSTEM", SimpleNamespace(window=self._window,
                                                                      process_created=self._created))
        monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
        monkeypatch.setattr(rr.uia, "available", lambda: True)
        monkeypatch.setattr(rr.uia, "find_normal_browser_window", self._first)
        monkeypatch.setattr(rr.uia, "verify_foreground",
                            lambda h: {"foreground": True, "window_title": self._of(h).get("title", "")})
        monkeypatch.setattr(rr.uia, "focus", lambda h, **k: {"foreground": str(h) in self.windows})
        monkeypatch.setattr(rr, "_browser_window_alive",
                            lambda h: {"window_handle": str(h), "browser": "chrome"} if str(h) in self.windows else None)
        monkeypatch.setattr(rr, "_maximize_normal_window", lambda h: {})
        monkeypatch.setattr(rr, "_front_tab_address", lambda h: self._of(h).get("url", ""))
        monkeypatch.setattr(rr, "_read_page_uia", lambda h, p: {"text": self._of(h).get("text", "")})
        monkeypatch.setattr(rr, "_controls_now", self._last_read)
        monkeypatch.setattr(rr, "_controls_read_again", lambda h: self._els(h))
        monkeypatch.setattr(rr, "_observe_page", self._observe)
        monkeypatch.setattr(rr, "_click_target", self._click)
        monkeypatch.setattr(rr, "_cdp_available", lambda: False)
        monkeypatch.setattr(rr, "_dialog_owner", lambda h: self.dialog_owners.get(str(h), ""))
        real = uia_commit.commit
        monkeypatch.setattr(uia_commit, "commit", lambda **kw: real(**{**kw, "sleep": lambda s: None}))
        self.current = ""

    # -- the fake machine
    def add(self, hwnd: str, *, pid: int, created: int = 1000, exe: str = CHROME, url: str = FB,
            account: str = "王經理", text: str = POST, title: str = "Facebook - Google Chrome") -> str:
        self.windows[hwnd] = {"pid": pid, "created": created, "exe": exe, "url": url, "title": title,
                              "elements": composer(account, text), "text": "", "posted": []}
        return hwnd

    def _of(self, h) -> dict:
        return self.windows.get(str(h), {})

    def _els(self, h) -> list[dict]:
        return [dict(e) for e in self._of(h).get("elements", [])]

    def _last_read(self) -> list[dict]:
        """The last read of the page in the window the calling task works in."""
        bound = task_binding.get(task_binding.task_key())
        return self._els(bound.identity.hwnd) if bound is not None else []

    def _window(self, hwnd):
        w = self.windows.get(str(hwnd))
        return None if w is None else {"process_id": w["pid"], "process_path": w["exe"], "title": w["title"]}

    def _created(self, pid):
        return next((w["created"] for w in self.windows.values() if w["pid"] == pid), 0)

    def _first(self):
        return next(({"window_handle": h, "browser": "chrome"} for h in self.windows), None)

    def _observe(self, handle, payload):
        self.current = str(handle)
        return {"success": True, "revision": 1, "source": "test", "groups": {"all": self._els(handle)}}

    def _click(self, handle, payload):
        self.clicks.append((str(handle), dict(payload)))
        w = self._of(handle)
        body = next((e.get("value") for e in w["elements"] if e.get("role") == "edit"), "")
        w["posted"].append(body)
        # the page after a post went out: the button is gone, the box is empty, the words stand in the feed
        w["elements"] = [e for e in w["elements"] if e.get("ref") != "b1"]
        for e in w["elements"]:
            if e.get("role") == "edit":
                e["value"] = ""
        w["text"] = str(body)
        return {"success": True, "executed": True}

    def page(self, hwnd: str, **changes) -> None:
        w = self.windows[hwnd]
        w["elements"] = composer(changes.get("account", "王經理"), changes.get("text", POST),
                                 changes.get("button", "發佈"))


@pytest.fixture
def desk(monkeypatch):
    d = Desk(monkeypatch)
    yield d
    cancellation.set_active(None)


def as_task(name: str, said: str = "幫我在 FB 發這篇") -> str:
    cancellation.set_active(name)
    turn_context.set_owner_text(said)
    return name


def find_button() -> str:
    found = rr.execute("find_primary_commit_action", {})
    assert found["success"], found
    return str(found["candidates"][0]["ref"])


def ask_and_say_yes(task: str, ref: str) -> dict:
    """The safety question for the press, and the owner's yes to it."""
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert verdict["allow"] and verdict["requires_confirmation"], verdict
    assert aa.grant(task, verdict["authorization"], source="owner_confirmation") is not None
    return verdict


def press(ref: str) -> dict:
    return rr.execute("commit_action", {"target_ref": ref})


# ---- R1 / R2: the window ------------------------------------------------------------------
def test_A1_a_consequential_task_never_gets_another_window_when_its_own_closes(desk):
    desk.add("101", pid=11)
    desk.add("202", pid=22, created=2000, account="公司粉專")
    task = as_task("c-a1")
    ref = find_button()                                  # binds 101 and marks the task consequential
    assert task_binding.get(task).identity.hwnd == "101" and task_binding.is_consequential(task)
    ask_and_say_yes(task, ref)
    del desk.windows["101"]                              # the owner closed it
    out = press(ref)
    assert not out["success"] and not desk.clicks
    again = rr._ensure_normal_window()
    assert not again["ok"] and again["reason"] == "bound_window_lost" and again["consequential"]
    assert rr._ensure_normal_window()["reason"] == "bound_window_lost"      # and it stays that way
    assert not desk.clicks, "nothing was pressed in the other window"


def test_A1_a_harmless_task_fails_once_says_so_then_may_use_another_window(desk):
    desk.add("101", pid=11)
    desk.add("202", pid=22, created=2000)
    as_task("c-a1b", "打開 YouTube")
    assert rr._ensure_normal_window()["handle"] == "101"
    del desk.windows["101"]
    lost = rr._ensure_normal_window()
    assert not lost["ok"] and lost["reason"] == "bound_window_lost" and not lost["consequential"]
    assert "沒有自己換到別的視窗" in lost["error_message"]
    assert rr._ensure_normal_window()["handle"] == "202"                    # only after it was said


def test_A2_the_same_handle_with_another_process_start_is_another_window(desk):
    desk.add("101", pid=11, created=1000)
    task = as_task("c-a2")
    find_button()
    desk.windows["101"]["created"] = 5000               # the browser restarted; the number was reused
    assert window_identity.verify(task_binding.get(task).identity) == (False, "process_restarted")
    out = rr._ensure_normal_window()
    assert not out["ok"] and out["why"] == "process_restarted"


@pytest.mark.parametrize("change,why", [({"pid": 99}, "process_changed"),
                                        ({"exe": r"c:\tools\other.exe"}, "executable_changed")])
def test_A2_another_process_or_program_behind_the_handle_is_refused(desk, change, why):
    desk.add("101", pid=11)
    task = as_task("c-a2b")
    find_button()
    desk.windows["101"].update(change)
    if "pid" in change:
        desk.windows["101"]["created"] = 1000
    assert window_identity.verify(task_binding.get(task).identity)[1] == why


def test_A3_a_window_whose_identity_cannot_be_read_gets_no_outward_action(desk):
    desk.add("101", pid=11, created=0)                   # the process's start time cannot be read
    task = as_task("c-a3")
    ref = find_button()
    assert not task_binding.get(task).identity.complete
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert not verdict["allow"] and verdict["reason"] == "window_identity_unverifiable"
    assert not press(ref)["success"] and not desk.clicks


# ---- R3: the account ----------------------------------------------------------------------
def ctx_of(task="t", *, account="王經理", text=POST, url=FB, window=None, inputs=0, title="Facebook"):
    return aa.Context(task=task, window=window or WindowIdentity("101", 11, 1000, CHROME), url=url,
                      elements=composer(account, text), text="", inputs=inputs, title=title)


def test_A4_another_account_on_the_page_is_refused():
    aa.confirm("facebook", "王經理")
    d = aa.decide(ctx_of(account="王小明"), aa.PUBLISH, attended=True, button="發佈")
    assert d["state"] == aa.REFUSE and d["reason"] == "wrong_account" and "王小明" in d["message"]


def test_A5_two_accounts_named_on_the_page_is_refused():
    aa.confirm("facebook", "王經理")
    ctx = ctx_of()
    ctx.elements.append({"role": "button", "name": "在想些什麼，王小明？"})
    assert aa.decide(ctx, aa.PUBLISH, attended=True)["reason"] == "account_conflict"


def test_A6_no_account_on_the_page_and_nobody_there_is_refused():
    aa.confirm("facebook", "王經理")
    d = aa.decide(ctx_of(account=""), aa.PUBLISH, attended=False)
    assert d["state"] == aa.REFUSE and d["reason"] == "account_not_verified"


def test_A7_no_account_known_and_none_on_the_page_asks_for_the_name_not_for_a_yes():
    d = aa.decide(ctx_of(account=""), aa.PUBLISH, attended=True)
    assert d["state"] == aa.REFUSE and d["reason"] == "account_not_named" and "帳號名稱" in d["message"]


def test_the_owner_there_and_one_account_clearly_shown_is_a_question_that_names_it():
    d = aa.decide(ctx_of(account="王經理", title="Facebook - Google Chrome"), aa.PUBLISH, attended=True, button="發佈")
    assert d["state"] == aa.ASK
    for part in ("Facebook", "王經理", POST[:20], "發佈", "Facebook - Google Chrome"):
        assert part in d["summary"], (part, d["summary"])
    assert d["proposal"]["content_hash"] == aa.digest(POST) and d["proposal"]["window"]["created"] == 1000


def test_no_account_shown_is_a_stop_even_with_the_owner_there():
    """Tightened by the P0b criteria (replaces R3.9): what the owner said names who it
    SHOULD be, never who it is. With nothing on the page there is no question to say yes to."""
    aa.confirm("facebook", "王經理")
    d = aa.decide(ctx_of(account=""), aa.PUBLISH, attended=True)
    assert d["state"] == aa.REFUSE and d["reason"] == "account_not_verified"


def test_a_profile_or_an_address_is_never_the_account():
    """Same site, same address, same window: only what the page says decides."""
    aa.confirm("facebook", "王經理")
    aa.approve_content("facebook", POST)            # P0b: unattended needs the approved words too
    personal, company = ctx_of(account="王經理"), ctx_of(account="範例房屋示範店")
    assert aa.decide(personal, aa.PUBLISH, attended=False)["state"] == aa.GRANT
    assert aa.decide(company, aa.PUBLISH, attended=False)["reason"] == "wrong_account"


# ---- R4 / R5: the authorization and the check at the press ----------------------------------
def granted(task="t", **kw):
    aa.confirm("facebook", "王經理")
    d = aa.decide(ctx_of(task, **kw), aa.PUBLISH, attended=True, button="發佈")
    return aa.grant(task, d["proposal"], source="owner_confirmation")


def test_A26_everything_as_agreed_is_pressed_once(desk):
    desk.add("101", pid=11)
    task = as_task("c-a26")
    aa.confirm("facebook", "王經理")
    ref = find_button()
    verdict = ask_and_say_yes(task, ref)
    assert "王經理" in verdict["summary"] and "Facebook" in verdict["summary"]
    out = press(ref)
    assert out["success"] and out["verified"], out
    assert [h for h, _ in desk.clicks] == ["101"] and desk.windows["101"]["posted"] == [POST]
    assert aa.usable(task, aa.PUBLISH) is None, "the authorization was used"


def test_A8_the_account_switched_after_the_button_was_found(desk):
    desk.add("101", pid=11)
    task = as_task("c-a8")
    ref = find_button()
    ask_and_say_yes(task, ref)
    desk.page("101", account="範例房屋示範店")             # the platform switched identity
    out = press(ref)
    assert not out["success"] and out["error_type"] == "wrong_account" and not desk.clicks


def test_A9_the_content_changed_after_the_yes(desk):
    desk.add("101", pid=11)
    task = as_task("c-a9")
    ref = find_button()
    ask_and_say_yes(task, ref)
    desk.page("101", text=POST + " 另加一句沒給你看過的話")
    out = press(ref)
    assert out["error_type"] == "content_changed" and not desk.clicks


def test_A10_any_other_input_after_the_yes_voids_it(desk):
    desk.add("101", pid=11)
    task = as_task("c-a10")
    ref = find_button()
    ask_and_say_yes(task, ref)
    rr._note_task_input(task, "type", {"text": "又多打了字"})
    assert aa.usable(task, aa.PUBLISH) is None
    out = press(ref)
    assert out["error_type"] == "authorization_void" and not desk.clicks


def test_A11_a_yes_is_good_for_one_press():
    auth = granted()
    ok = aa.revalidate(ctx_of(), aa.PUBLISH, attended=True, button="發佈")
    assert ok["ok"]
    aa.spend("t", auth.id)
    again = aa.revalidate(ctx_of(), aa.PUBLISH, attended=True, button="發佈")
    assert not again["ok"] and again["reason"] == "authorization_spent"


def test_A12_a_yes_does_not_last(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(aa, "CLOCK", lambda: now[0])
    granted()
    now[0] += aa.ATTENDED_TTL_S + 1
    assert aa.revalidate(ctx_of(), aa.PUBLISH, attended=True)["reason"] == "authorization_expired"


def test_A13_another_task_cannot_use_or_make_this_tasks_authorization():
    auth = granted("mine")
    assert aa.revalidate(ctx_of("someone-else"), aa.PUBLISH, attended=True)["reason"] == "not_authorized"
    proposal = aa.decide(ctx_of("mine"), aa.PUBLISH, attended=True)["proposal"]
    assert aa.grant("someone-else", proposal, source="owner_confirmation") is None
    assert aa.usable("mine", aa.PUBLISH).id == auth.id


def test_A14_a_yes_to_a_question_that_named_nothing_authorizes_nothing(desk):
    from app.agent import confirmation, loop

    desk.add("101", pid=11)
    task = as_task("c-a14")
    ref = find_button()
    bare = confirmation.Pending(token_hash="t", conversation_id=task, provider_name="p", model="m", messages=[],
                                pending_calls=[{"id": "1", "name": "browser_commit_action",
                                                "arguments": {"target_ref": ref}}],
                                completed_steps=[], summary="要繼續嗎？", risk="high")
    loop._grant_what_was_approved(task, bare)
    assert aa.usable(task, aa.PUBLISH) is None
    out = press(ref)
    assert not out["success"] and out["error_type"] == "not_authorized" and not desk.clicks


def test_a_yes_to_a_question_that_named_everything_is_bound_to_exactly_that(desk):
    from app.agent import confirmation, loop

    desk.add("101", pid=11)
    task = as_task("c-yes")
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    named = confirmation.Pending(token_hash="t", conversation_id=task, provider_name="p", model="m", messages=[],
                                 pending_calls=[{"id": "1", "name": "browser_commit_action",
                                                 "arguments": {"target_ref": ref},
                                                 "authorization": verdict["authorization"]}],
                                 completed_steps=[], summary=verdict["summary"], risk="high")
    task_binding.new_request(task)                      # the answer arrives in a later turn
    aa.new_request(task)
    loop._grant_what_was_approved(task, named)
    auth = aa.usable(task, aa.PUBLISH)
    assert auth and auth.account == "王經理" and auth.platform == "facebook" and auth.button == "發佈"
    assert auth.content_hash == aa.digest(POST) and auth.window["hwnd"] == "101" and auth.scope == "single"
    assert task_binding.get(task).identity.hwnd == "101", "the task is back in the window the question was about"
    assert any(a["name"] == "王經理" for a in aa.confirmed("facebook")), "the named account is now confirmed"
    assert press(ref)["success"] and len(desk.clicks) == 1


def test_the_window_and_the_platform_are_checked_before_the_account():
    granted()
    other = WindowIdentity("101", 11, 7777, CHROME)
    assert aa.revalidate(ctx_of(window=other), aa.PUBLISH, attended=True)["reason"] == "window_changed"
    elsewhere = ctx_of(url="https://www.threads.com/")
    assert aa.revalidate(elsewhere, aa.PUBLISH, attended=True)["reason"] == "platform_changed"
    assert aa.revalidate(ctx_of(), aa.PUBLISH, attended=True, button="刪除")["reason"] == "button_changed"


def test_a_new_request_keeps_no_single_yes_but_keeps_an_approved_reply_list():
    granted("conv")
    aa.grant_reply_list("conv", "facebook", "王經理", ["謝謝！"])
    aa.new_request("conv")
    assert aa.usable("conv", aa.PUBLISH) is None and aa.usable("conv", aa.REPLY) is not None


# ---- R6: booked and unattended jobs -------------------------------------------------------
@pytest.fixture
def unattended(monkeypatch):
    from app.runtime import proactive

    token = proactive._EXECUTING_ROUTINE.set(True)
    yield
    proactive._EXECUTING_ROUTINE.reset(token)


def test_A15_a_booked_post_with_its_account_verified_posts_itself(desk, unattended):
    desk.add("101", pid=11)
    task = as_task("routine-15", "在Facebook發這篇貼文，照下面的原文發，一個字都不要改：\n發文帳號：「王經理」\n\n" + POST)
    aa.approve_content("facebook", POST)            # P0b S7: the words approved at booking
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref}, publish_authorized=True)
    assert verdict["allow"] and not verdict["requires_confirmation"], verdict
    auth = aa.usable(task, aa.PUBLISH)
    assert auth.source == "booked_job" and auth.account == "王經理" and auth.window["pid"] == 11
    assert press(ref)["success"] and len(desk.clicks) == 1


def test_A16_a_booked_post_on_the_wrong_account_is_not_posted_and_says_why(desk, unattended):
    desk.add("101", pid=11, account="範例房屋示範店")
    as_task("routine-16", "在Facebook發這篇貼文：\n發文帳號：「王經理」\n\n" + POST)
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref}, publish_authorized=True)
    assert not verdict["allow"] and verdict["reason"] == "wrong_account" and "範例房屋示範店" in verdict["explanation"]
    out = press(ref)                                     # even if the press were tried anyway
    assert not out["success"] and not desk.clicks


def test_A17_a_booked_post_with_no_confirmed_account_is_not_posted(desk, unattended):
    desk.add("101", pid=11)
    as_task("routine-17", "每天早上九點在 FB 發一篇房地產新聞")
    ref = find_button()
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref}, publish_authorized=True)
    assert not verdict["allow"] and verdict["reason"] == "account_not_verified"
    assert not press(ref)["success"] and not desk.clicks


def test_nobody_there_an_avatar_is_never_enough_however_lately_confirmed():
    """Tightened by the P0b criteria (replaces R6.19, C28): an avatar is on every post of
    that account in anyone's feed. Unattended takes strong evidence only."""
    aa.confirm("threads", "linmgr")                  # confirmed this very moment
    aa.approve_content("threads", POST)
    avatar = aa.Context(task="t", window=WindowIdentity("1", 2, 3, CHROME), url="https://www.threads.com/",
                        elements=[{"role": "image", "name": "linmgr的大頭貼照"},
                                  {"role": "edit", "name": "新串文", "value": POST}])
    alone = aa.decide(avatar, aa.PUBLISH, attended=False)
    assert alone["state"] == aa.REFUSE and alone["reason"] == "account_not_verified"
    asked = aa.decide(avatar, aa.PUBLISH, attended=True)       # with the owner there: asked, and told
    assert asked["state"] == aa.ASK and asked["proposal"]["basis"] == aa.WEAK and "大頭貼" in asked["summary"]


def test_the_booking_question_names_the_account_or_says_it_is_not_confirmed():
    from app.social import schedule

    posts = [{"platform": "facebook", "when": "2026-12-20 09:00", "text": POST}]
    assert "帳號還沒確認" in schedule.summary(posts) and "不會自動發" in schedule.summary(posts)
    aa.confirm("facebook", "王經理")
    assert "帳號「王經理」" in schedule.summary(posts)
    assert "發文帳號：「王經理」" in schedule.instruction_for(posts[0])
    assert aa.intended_account("facebook", schedule.instruction_for(posts[0]))["name"] == "王經理"


# ---- R8: replies, uploads, ordinary clicks, Enter, the deterministic path -------------------
def reply_ctx(task="r", *, account="王經理", text="謝謝！三房那間還在"):
    return aa.Context(task=task, window=WindowIdentity("101", 11, 1000, CHROME), url=FB,
                      elements=[{"role": "button", "name": f"在想些什麼，{account}？"},
                                {"role": "edit", "name": "回覆王小明", "value": text}])


def test_A18_a_reply_on_the_same_platform_as_another_account_is_not_sent():
    aa.grant_reply_list("r", "facebook", "王經理", ["謝謝！三房那間還在"])
    out = aa.revalidate(reply_ctx(account="範例房屋示範店"), aa.REPLY, attended=True)
    assert not out["ok"] and out["reason"] == "wrong_account"


def test_A19_only_the_approved_replies_and_each_once():
    auth = aa.grant_reply_list("r", "facebook", "王經理", ["謝謝！三房那間還在", "不客氣"])
    assert aa.revalidate(reply_ctx(text="順便加我的 LINE"), aa.REPLY, attended=True)["reason"] == "content_not_approved"
    ok = aa.revalidate(reply_ctx(), aa.REPLY, attended=True)
    assert ok["ok"]
    aa.spend("r", auth.id, content="謝謝！三房那間還在")
    assert aa.revalidate(reply_ctx(), aa.REPLY, attended=True)["reason"] == "content_not_approved"
    assert aa.revalidate(reply_ctx(text="不客氣"), aa.REPLY, attended=True)["ok"]


def test_a_reply_list_stays_in_the_window_of_its_first_press():
    aa.grant_reply_list("r", "facebook", "王經理", ["謝謝！三房那間還在", "不客氣"])
    assert aa.revalidate(reply_ctx(), aa.REPLY, attended=True)["ok"]
    moved = reply_ctx(text="不客氣")
    moved.window = WindowIdentity("202", 22, 2000, CHROME)
    assert aa.revalidate(moved, aa.REPLY, attended=True)["reason"] == "window_changed"


def test_a_reply_list_without_an_account_is_not_offered_for_a_yes():
    plan = {"platform": "threads", "replies": [{"to": "a", "text": "謝謝你的留言"}]}
    verdict = safety.evaluate("social_reply_plan", plan)
    assert not verdict["allow"] and verdict["reason"] == "account_not_named"
    assert aa.grant_reply_list("r", "threads", "", ["謝謝你的留言"]) is None


def _upload_setup(desk, tmp_path, task: str) -> str:
    desk.add("101", pid=11)
    as_task(task, "把這支影片上傳到 FB")
    assert rr._ensure_normal_window()["ok"]
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"0" * 4096)
    return str(clip)


def _upload_yes(task: str, path: str) -> None:
    verdict = safety.evaluate("browser_upload_file", {"local_path": path})
    assert verdict["requires_confirmation"] and "clip.mp4" in verdict["summary"] and "王經理" in verdict["summary"]
    assert aa.grant(task, verdict["authorization"], source="owner_confirmation", uses=3, void_on_input=False)


def _file_dialog(monkeypatch, desk, *, pid: int, owner: str = "") -> None:
    from app.desktop import service as desktop
    from app.desktop.drivers import windows_uia as driver

    dialog = {"window_handle": "900", "class_name": "#32770", "title": "開啟", "process_id": pid}
    desk.dialog_owners["900"] = owner
    monkeypatch.setattr(desktop, "execute", lambda cmd, payload=None: {"success": True, "windows": [dialog]})
    monkeypatch.setattr(driver, "fill_file_dialog",
                        lambda handle, path, **k: desk.filled.append((str(handle), path)) or {"filled": True, "closed": True})
    monkeypatch.setattr(rr, "_page_names", lambda h: None)


@pytest.mark.parametrize("pid,owner", [(77, ""), (11, "202")])
def test_A20_a_file_dialog_of_another_program_or_another_window_is_not_filled(desk, tmp_path, monkeypatch, pid, owner):
    path = _upload_setup(desk, tmp_path, "c-a20")
    _upload_yes("c-a20", path)
    _file_dialog(monkeypatch, desk, pid=pid, owner=owner)
    out = rr._upload_image_uia({"local_path": path}, "upload_file")
    assert not out["success"] and out["error_type"] == "file_dialog_not_open" and not desk.filled


def test_an_upload_into_this_tasks_own_window_and_account_goes_in(desk, tmp_path, monkeypatch):
    path = _upload_setup(desk, tmp_path, "c-up")
    _upload_yes("c-up", path)
    _file_dialog(monkeypatch, desk, pid=11, owner="101")
    out = rr._upload_image_uia({"local_path": path}, "upload_file")
    assert out["success"] and desk.filled == [("900", path)]


def test_A21_an_upload_is_not_handed_over_when_the_account_is_not_the_agreed_one(desk, tmp_path, monkeypatch):
    path = _upload_setup(desk, tmp_path, "c-a21")
    _upload_yes("c-a21", path)
    _file_dialog(monkeypatch, desk, pid=11, owner="101")
    desk.page("101", account="範例房屋示範店")
    out = rr._upload_image_uia({"local_path": path}, "upload_file")
    assert not out["success"] and out["error_type"] == "wrong_account" and not desk.filled


def test_an_upload_nobody_agreed_to_and_another_file_than_agreed_are_refused(desk, tmp_path, monkeypatch):
    path = _upload_setup(desk, tmp_path, "c-up2")
    _file_dialog(monkeypatch, desk, pid=11, owner="101")
    assert rr._upload_image_uia({"local_path": path}, "upload_file")["error_type"] == "not_authorized"
    _upload_yes("c-up2", path)
    other = tmp_path / "other.mp4"
    other.write_bytes(b"1" * 4096)
    out = rr._upload_image_uia({"local_path": str(other)}, "upload_file")
    assert out["error_type"] == "content_changed" and not desk.filled


def test_A25_an_ordinary_click_on_a_publish_button_of_a_platform_needs_the_same_authorization(desk, monkeypatch):
    desk.add("101", pid=11)
    task = as_task("c-a25")
    assert rr._ensure_normal_window()["ok"]
    monkeypatch.setattr(rr, "_name_of_target", lambda payload: "發佈")
    out = rr._existing_uia_execute("act_by_ref", {"act": "click", "target_ref": "b1", "revision": 1})
    assert not out["success"] and out["error_type"] == "not_authorized" and not desk.clicks
    # the question for that click names the account, and its yes lets exactly that press through
    monkeypatch.setattr(safety, "_click_target_label", lambda tool, params: "發佈")
    verdict = safety.evaluate("browser_click", {"target_ref": "b1"})
    assert verdict["requires_confirmation"] and "王經理" in verdict["summary"] and verdict["reason"] == "commit_button_click"
    aa.grant(task, verdict["authorization"], source="owner_confirmation")
    assert rr._existing_uia_execute("act_by_ref", {"act": "click", "target_ref": "b1", "revision": 1})["success"]
    assert len(desk.clicks) == 1 and aa.usable(task, aa.PRESS) is None


def test_an_ordinary_click_elsewhere_is_not_held_to_an_account(desk, monkeypatch):
    desk.add("101", pid=11, url="https://forum.example.com/new")
    as_task("c-click")
    assert rr._ensure_normal_window()["ok"]
    monkeypatch.setattr(rr, "_name_of_target", lambda payload: "送出")
    assert rr._outward_click_verdict("101", {"target_ref": "b1"}) is None
    monkeypatch.setattr(rr, "_name_of_target", lambda payload: "下一步")
    desk.windows["101"]["url"] = FB
    assert rr._outward_click_verdict("101", {"target_ref": "b1"}) is None     # not an outward button


def test_enter_in_a_comment_box_of_a_platform_is_a_send(desk, monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    desk.add("101", pid=11)
    as_task("c-enter")
    assert rr._ensure_normal_window()["ok"]
    sent: list[str] = []
    monkeypatch.setattr(rr.uia, "press", lambda key: sent.append(key) or {"success": True})
    focus = {"available": True, "role": "edit", "name": "以王經理的身分留言", "value": "謝謝你的留言"}
    monkeypatch.setattr(bridge, "focused_value", lambda h=None: dict(focus))
    assert rr.enter_would_send("101")["value"] == "謝謝你的留言"
    out = rr.execute("press_key", {"key": "Enter"})
    assert not out["success"] and out["error_type"] == "not_authorized" and not sent
    focus.update(name="搜尋 Facebook", value="房地產")           # a search box is not a send
    assert rr.enter_would_send("101") is None
    assert rr.execute("press_key", {"key": "Enter"})["success"] and sent == ["Enter"]


def test_A24_the_deterministic_publish_path_does_not_click_an_unverified_account(desk, monkeypatch):
    from app.browser import external_commit_executor as ece

    desk.add("101", pid=11, account="王小明")
    as_task("c-a24", "發布")
    assert rr._ensure_normal_window()["ok"]
    aa.confirm("facebook", "王經理")
    ops = ece._RealOps()
    verdict = ops.authorize_press("101", {"label": "發佈"}, POST)
    assert not verdict["ok"] and verdict["reason"] == "wrong_account"

    clicked: list = []
    cand = {"label": "發佈", "enabled": True, "clickable_point": [1, 2], "semantic_type": ece.cc.COMMIT_ACTION}
    stand_in = SimpleNamespace(
        ensure_handle=lambda h: "101", observe=lambda h, p: {"elements": [], "classified": [cand]},
        session_interactive=lambda: True, confirm_target=lambda h, c: True,
        click=lambda point: clicked.append(point), authorize_press=ops.authorize_press)
    monkeypatch.setattr(ece, "best_commit_candidate", lambda obs, profile: cand)
    monkeypatch.setattr(ece.sr, "precommit_check", lambda **k: {"ready": True, "reason": ""})
    rec = ece.commit(content=POST, commit_authorized=True, live_commit_authorized=True, ops=stand_in)
    assert rec["result"] == ece.NEEDS_USER_ATTENTION and rec["reason"] == "wrong_account" and not clicked
    assert "王小明" in rec["message"]


def test_the_deterministic_path_asks_a_named_question_and_presses_on_the_next_go_ahead(desk):
    """P0b: 「發布」 names no account and no window. The first one produces the question that
    names them; only the go-ahead of a LATER request, for exactly that, is pressed on."""
    from app.browser import external_commit_executor as ece

    desk.add("101", pid=11)
    task = as_task("c-det", "發布")
    task_binding.new_request(task)
    assert rr._ensure_normal_window()["ok"]
    first = ece._RealOps().authorize_press("101", {"label": "發佈"}, POST)
    assert not first["ok"] and first["reason"] == "needs_named_confirmation"
    assert "王經理" in first["message"] and "Facebook" in first["message"] and POST[:20] in first["message"]
    same_turn = ece._RealOps().authorize_press("101", {"label": "發佈"}, POST)
    assert not same_turn["ok"], "the same request is not its own answer"
    task_binding.new_request(task)                     # the owner's next message
    aa.new_request(task)
    assert rr._ensure_normal_window()["ok"]
    assert ece._RealOps().authorize_press("101", {"label": "發佈"}, POST)["ok"]


def test_the_deterministic_go_ahead_is_for_exactly_what_the_question_named(desk):
    from app.browser import external_commit_executor as ece

    desk.add("101", pid=11)
    task = as_task("c-det2", "發布")
    task_binding.new_request(task)
    assert rr._ensure_normal_window()["ok"]
    assert ece._RealOps().authorize_press("101", {"label": "發佈"}, POST)["reason"] == "needs_named_confirmation"
    desk.page("101", account="範例房屋示範店")           # the account changed before the go-ahead
    task_binding.new_request(task)
    aa.new_request(task)
    assert rr._ensure_normal_window()["ok"]
    out = ece._RealOps().authorize_press("101", {"label": "發佈"}, POST)
    assert not out["ok"] and out["reason"] == "needs_named_confirmation" and "範例房屋示範店" in out["message"]


def test_mail_is_thrown_away_only_in_the_mailbox_the_yes_named():
    from app.mail import gmail

    class Rt:
        title = "收件匣 - owner@example.com - Gmail - Google Chrome"

        def execute(self, action, payload=None, timeout=0):
            return {"success": True, "title": self.title}

    br = gmail.Browser(Rt(), sleep=lambda s: None)
    assert gmail.account_gate(br, "")["reason"] == "mail_account_not_named"
    assert gmail.account_gate(br, "")["shown"] == "owner@example.com"
    assert gmail.account_gate(br, "work@example.com")["reason"] == "wrong_mail_account"
    assert gmail.account_gate(br, "Owner@Example.com") is None
    Rt.title = "Gmail - Google Chrome"
    assert gmail.account_gate(br, "owner@example.com")["reason"] == "mail_account_unreadable"
    assert "owner@example.com 的 Gmail" in safety.evaluate(
        "gmail_organize", {"query": "category:promotions", "action": "trash", "account": "owner@example.com"})["summary"]


def test_a_site_with_no_account_to_read_asks_and_says_so_and_never_goes_alone():
    form = aa.Context(task="t", window=WindowIdentity("1", 2, 3, CHROME), url="https://forum.example.com/new",
                      elements=[{"role": "edit", "name": "內容", "value": "你好"}])
    d = aa.decide(form, aa.PUBLISH, attended=True, button="送出")
    assert d["state"] == aa.ASK and d["proposal"]["basis"] == aa.UNVERIFIABLE and "沒辦法確認" in d["summary"]
    assert aa.decide(form, aa.PUBLISH, attended=False)["reason"] == "account_not_verified"


def test_stating_an_account_asks_first_and_is_kept():
    from app.tools import social

    verdict = safety.evaluate("social_accounts", {"platform": "threads", "action": "confirm", "name": "linmgr"})
    assert verdict["requires_confirmation"] and "linmgr" in verdict["summary"] and "Threads" in verdict["summary"]
    assert verdict["reason"] in safety.OUTWARD_REASONS, "a phone may not confirm it"
    done = social._accounts({"platform": "threads", "action": "confirm", "name": "linmgr"})
    assert done.success and done.verified and aa.confirmed_recently("threads", "linmgr")
    assert aa.intended_account("threads")["name"] == "linmgr"
    aa.confirm("threads", "second")
    assert aa.intended_account("threads")["why"] == "which_account"


# ---- R7: two tasks at once ------------------------------------------------------------------
def in_another_task(name: str, fn):
    out: dict = {}

    def run():
        cancellation.set_active(name)
        try:
            out["value"] = fn()
        finally:
            cancellation.set_active(None)

    t = threading.Thread(target=run)
    t.start()
    t.join(10)
    return out.get("value")


def test_A22_a_consequential_task_holds_the_browser_against_other_tasks(desk):
    desk.add("101", pid=11)
    task = as_task("c-a22")
    find_button()
    other = in_another_task("c-other", lambda: rr.execute("snapshot", {}))
    assert not other["success"] and other["error_type"] == "browser_in_use_by_another_task"
    assert not in_another_task("c-other", lambda: task_binding.mark_consequential("c-other", "publish"))
    task_binding.release(task)                           # it ended, or waits for the owner's answer
    assert in_another_task("c-other", lambda: rr.execute("snapshot", {}))["success"]


def test_A23_another_task_cannot_change_the_window_a_task_is_bound_to(desk):
    desk.add("101", pid=11)
    desk.add("202", pid=22, created=2000)
    task = as_task("c-a23", "打開 YouTube")
    assert rr._ensure_normal_window()["handle"] == "101"
    in_another_task("c-other", lambda: rr.work_in_window("202"))
    assert task_binding.get(task).identity.hwnd == "101"
    assert rr._ensure_normal_window()["handle"] == "101"
    assert in_another_task("c-other", lambda: rr._ensure_normal_window()["handle"]) == "202"


def test_the_hold_on_the_browser_ends_by_itself_when_its_task_goes_quiet(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(task_binding, "CLOCK", lambda: now[0])
    assert task_binding.mark_consequential("a", "publish")
    assert task_binding.blocked_by("b") == "a"
    now[0] += task_binding.LEASE_IDLE_S + 1
    assert task_binding.blocked_by("b") == "" and task_binding.mark_consequential("b", "publish")


def test_a_jobs_own_pinned_window_is_only_its_own_threads(desk):
    desk.add("101", pid=11)
    rr.work_in_window("101", pinned=True)
    try:
        assert rr._job_window_is_mine()
        other = in_another_task("c-owner", lambda: rr.execute("snapshot", {}))
        assert other["error_type"] == "browser_in_use_by_another_task"
        assert in_another_task("c-owner", lambda: rr._job_window_is_mine()) is False
    finally:
        rr.unpin_window("101")
    assert task_binding.pin_owner() == ""


def test_a_task_is_itself_and_never_the_newest_task_of_another_thread():
    cancellation.set_active("front")
    try:
        assert task_binding.task_key() == "front"
        seen = {}
        t = threading.Thread(target=lambda: seen.update(key=task_binding.task_key(), mine=cancellation.mine()))
        t.start()
        t.join(5)
        assert seen["mine"] is None and seen["key"].startswith("thread:")
    finally:
        cancellation.set_active(None)


# ---- through the real loop: the question, the yes, the press ---------------------------------
def _loop_asks(desk, task: str):
    from app.agent import loop, progress
    from app.agent.providers.base import ProviderResponse, ToolCall
    from app.agent.providers.scripted import ScriptedProvider
    from app.db import database

    database.init_db()
    ref = find_button()                                  # found earlier in this same request
    prov = ScriptedProvider([ProviderResponse(tool_calls=[
        ToolCall("browser_commit_action", {"target_ref": ref}, "c1")])])
    res = loop.run_tool_loop(prov, "幫我在 FB 發這篇", conversation_id=task)
    assert res["status"] == progress.WAITING_CONFIRMATION, res
    return ref, res


def test_through_the_loop_the_question_names_everything_and_the_yes_presses_once(desk):
    from app.agent import confirmation, loop
    from app.agent.providers.base import ProviderResponse
    from app.agent.providers.scripted import ScriptedProvider

    desk.add("101", pid=11)
    task = as_task("c-loop")
    ref, res = _loop_asks(desk, task)
    asked = res["confirmation"]["summary"]
    for part in ("Facebook", "王經理", POST[:20], "發佈"):
        assert part in asked, (part, asked)
    assert not desk.clicks, "nothing is pressed while the question waits"
    assert task_binding.lease_holder() == "", "a turn that waits for the owner does not hold the browser"
    pending = confirmation.by_conversation(task)
    assert pending.pending_calls[0]["authorization"]["account"] == "王經理"
    task_binding.new_request(task)                       # the yes is a later turn
    aa.new_request(task)
    loop.resume_with_confirmation(pending, ScriptedProvider([ProviderResponse(text="發好了。")]), approved=True)
    assert [h for h, _ in desk.clicks] == ["101"] and desk.windows["101"]["posted"] == [POST]
    assert aa.usable(task, aa.PUBLISH) is None


def test_through_the_loop_a_yes_is_not_enough_when_the_account_changed_meanwhile(desk):
    from app.agent import confirmation, loop
    from app.agent.providers.base import ProviderResponse
    from app.agent.providers.scripted import ScriptedProvider

    desk.add("101", pid=11)
    task = as_task("c-loop2")
    _ref, res = _loop_asks(desk, task)
    pending = confirmation.by_conversation(task)
    desk.page("101", account="範例房屋示範店")             # switched while the question waited
    task_binding.new_request(task)
    aa.new_request(task)
    loop.resume_with_confirmation(pending, ScriptedProvider([ProviderResponse(text="沒有發出去。")]), approved=True)
    assert not desk.clicks


def test_through_the_loop_a_yes_is_not_enough_when_the_window_is_another_one_now(desk):
    from app.agent import confirmation, loop
    from app.agent.providers.base import ProviderResponse
    from app.agent.providers.scripted import ScriptedProvider

    desk.add("101", pid=11)
    task = as_task("c-loop3")
    _ref, res = _loop_asks(desk, task)
    pending = confirmation.by_conversation(task)
    del desk.windows["101"]                              # closed while the question waited
    desk.add("202", pid=22, created=2000)                # another window with the same page
    task_binding.new_request(task)
    aa.new_request(task)
    loop.resume_with_confirmation(pending, ScriptedProvider([ProviderResponse(text="沒有發出去。")]), approved=True)
    assert not desk.clicks, "the other window was never pressed"


def test_a_lost_window_is_said_as_that_for_reads_too(desk):
    desk.add("101", pid=11)
    desk.add("202", pid=22, created=2000)
    as_task("c-lost")
    find_button()
    del desk.windows["101"]
    for action in ("snapshot", "read_page", "commit_action", "press_key", "open_url"):
        out = rr.execute(action, {"key": "Enter", "url": "https://example.org/", "target_ref": "b1"})
        assert not out["success"] and out["error_type"] == "bound_window_lost", (action, out)
    assert desk.current != "202", "the other window was not read either"


def test_a_reply_is_what_this_task_typed_and_stands_in_a_field():
    aa.grant_reply_list("r", "facebook", "王經理", ["謝謝！三房那間還在", "不客氣"])
    two = reply_ctx(text="謝謝！三房那間還在")
    two.elements.append({"role": "edit", "name": "回覆陳小姐", "value": "順便加我的 LINE"})
    two.typed = "順便加我的 LINE"                          # the last thing typed is not an approved reply
    assert aa.revalidate(two, aa.REPLY, attended=True)["reason"] == "content_not_approved"
    two.typed = "謝謝！三房那間還在"
    ok = aa.revalidate(two, aa.REPLY, attended=True)
    assert ok["ok"] and ok["content"] == "謝謝！三房那間還在"


def test_an_approved_reply_goes_out_through_the_publish_button_once(desk):
    reply = "謝謝！三房那間還在"
    desk.add("101", pid=11, text=reply)
    task = as_task("c-reply", "幫我回覆留言")
    aa.confirm("facebook", "王經理")
    plan = {"platform": "facebook", "replies": [{"to": "王小明", "text": reply}]}
    # P0d L1.2 (stricter): a list is asked for only by a task that has read the page with
    # the comments - it is approved for that window.
    assert safety.evaluate("social_reply_plan", plan)["reason"] == "no_bound_window"
    assert rr.execute("snapshot", {})["success"]
    verdict = safety.evaluate("social_reply_plan", plan)
    assert verdict["requires_confirmation"] and "用帳號「王經理」" in verdict["summary"]
    assert verdict["reply_window"]["hwnd"] == "101"
    from app.social import replies

    replies.approve(task, "facebook", [{"to": "王小明", "text": reply}], account="王經理")
    ref = find_button()
    rr._note_task_input(task, "type", {"text": reply})
    assert not safety.evaluate("browser_commit_action", {"target_ref": ref})["requires_confirmation"]
    assert press(ref)["success"] and len(desk.clicks) == 1
    desk.page("101", text=reply)                          # the same words again
    again = press(find_button())
    assert not again["success"] and again["error_type"] in ("content_not_approved", "authorization_spent")
    assert len(desk.clicks) == 1


# ---- found in self-review -------------------------------------------------------------------
def test_an_upload_is_checked_before_any_way_of_handing_the_file_over(desk, tmp_path, monkeypatch):
    path = _upload_setup(desk, tmp_path, "c-cdp")
    handed: list = []
    monkeypatch.setattr(rr, "_cdp_available", lambda: True)
    monkeypatch.setattr(rr.worker_service, "execute", lambda *a, **k: handed.append(a) or {"success": True, "executed": True})
    out = rr._upload_image_uia({"local_path": path}, "upload_file")
    assert not out["success"] and out["error_type"] == "not_authorized" and not handed
    _upload_yes("c-cdp", path)
    assert rr._upload_image_uia({"local_path": path}, "upload_file")["success"] and len(handed) == 1


def test_enter_is_a_new_line_in_a_posts_own_composer_and_a_send_in_a_message_box(desk, monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    desk.add("101", pid=11)
    as_task("c-enter2")
    assert rr._ensure_normal_window()["ok"]
    focus = {"available": True, "role": "edit", "name": "建立貼文", "value": "第一行"}
    monkeypatch.setattr(bridge, "focused_value", lambda h=None: dict(focus))
    # Tightened by the P0b criteria (S3.8, C17): Enter in ANY field that holds text may send
    # it - which box sends on Enter cannot be told from its name. Shift+Enter is the new line.
    assert rr.enter_would_send("101")["value"] == "第一行"
    focus["name"] = "傳送訊息給王小明"
    assert rr.enter_would_send("101")["value"] == "第一行"
    assert rr.enter_would_send("101", "shift+enter") is None
    focus["password"] = True
    assert rr.enter_would_send("101") is None


def test_a_name_merely_mentioned_on_a_social_page_is_not_the_signed_in_account():
    feed = [{"role": "link", "name": "王經理"}, {"role": "text", "name": "王經理 分享了一則貼文"}]
    assert aa.account_status(feed, "", "王經理", platform="facebook")["status"] == "unknown"
    assert aa.account_status(feed, "", "王經理", platform="threads")["status"] == "unknown"
    # a platform whose own signs are not known here: the name on a control is weak evidence
    studio = [{"role": "button", "name": "帳戶：王經理的頻道"}]
    assert aa.account_status(studio, "", "王經理的頻道", platform="youtube")["status"] == "weak_ok"
    assert aa.account_status(studio, "", "別人的頻道", platform="youtube")["status"] == "unknown"


def test_the_question_is_built_from_the_page_as_it_is_when_asked(desk):
    desk.add("101", pid=11)
    as_task("c-fresh")
    ref = find_button()
    desk.page("101", account="範例房屋示範店")             # changed after the model's last read
    aa.confirm("facebook", "王經理")
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert not verdict["allow"] and verdict["reason"] == "wrong_account"


def test_while_a_consequential_task_runs_nobody_else_picks_or_sets_a_window(desk):
    desk.add("101", pid=11)
    desk.add("202", pid=22, created=2000)
    as_task("c-hold")
    find_button()
    picked = in_another_task("c-other", rr._ensure_normal_window)
    assert not picked["ok"] and picked["reason"] == "browser_in_use_by_another_task"
    in_another_task("c-other", lambda: rr.work_in_window("202"))
    in_another_task("c-job", lambda: rr.work_in_window("202", pinned=True))
    assert rr._window_we_work_in()["window_handle"] == "101", "the window in use did not move under it"
    assert task_binding.pin_owner() == "" and rr._ensure_normal_window()["handle"] == "101"


def test_a_press_never_falls_through_to_another_way_of_pressing(desk, monkeypatch):
    """No window of its own (none open, or the browser is held): the publish press is not
    handed to the optional debug-port path, which has none of these checks."""
    handed: list = []
    monkeypatch.setattr(rr, "_cdp_available", lambda: True)
    monkeypatch.setattr(rr.worker_service, "execute", lambda *a, **k: handed.append(a) or {"success": True})
    monkeypatch.setattr(rr.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(OSError("no browser here")))
    as_task("c-none")
    for action in ("find_primary_commit_action", "commit_action"):
        out = rr._existing_uia_execute(action, {"target_ref": "b1"})
        assert not out["success"] and not handed, (action, out)
    desk.add("101", pid=11)
    as_task("c-holder")
    find_button()
    blocked = in_another_task("c-waiting", lambda: rr._existing_uia_execute("commit_action", {"target_ref": "b1"}))
    assert blocked["error_type"] == "browser_in_use_by_another_task" and not handed and not desk.clicks


def test_a_yes_to_a_post_as_a_page_does_not_make_the_page_the_owners_own_account():
    page_post = aa.Context(task="t", window=WindowIdentity("101", 11, 1000, CHROME), url=FB,
                           elements=composer("好宅日常"), text="")
    d = aa.decide(page_post, aa.PUBLISH, attended=True, owner_text="用粉絲專頁「好宅日常」發這篇", button="發佈")
    assert d["state"] == aa.ASK and d["proposal"]["account"] == "好宅日常" and d["proposal"]["account_kind"] == "page"
    assert aa.grant("t", d["proposal"], source="owner_confirmation") is not None
    assert aa.confirmed("facebook") == [] and aa.intended_account("facebook")["name"] == ""
    # and a personal post that the owner said yes to does
    d = aa.decide(ctx_of("t2"), aa.PUBLISH, attended=True, button="發佈")
    aa.grant("t2", d["proposal"], source="owner_confirmation")
    assert aa.intended_account("facebook")["name"] == "王經理"
