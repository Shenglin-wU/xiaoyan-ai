"""The first confirmation + automatic re-check live scenario, offline (2026-12-06, plan A of
docs/Xiaoyan_FB_Account_Bind_Recheck_Proposal_20261206.md).

scripts/facebook_pages_list_live.py `account_bind` then `account_recheck`, the whole run() each
time, with Windows stood in (the work window is "opened", nothing real is), the Facebook pages
stood in as Chrome reports them through UIA (the 12-05 live /me shape: two comment boxes naming
the account, a composer naming nobody, two switch buttons, a username address), and the owner's
console answer stood in. What runs for real: the runner's fence, the answer window, the product's
own account check, safety's confirm question, the executor's confirmed flag, the binding in this
test's data, the zero-model network gate. Made-up names only; no model is called.
"""

from __future__ import annotations

def _NOW():  # an approval just given by the owner (the runner refuses an old one)
    import datetime
    return datetime.datetime.now().isoformat(timespec="seconds")


import importlib.util
import json
import socket
import subprocess
import urllib.request
from pathlib import Path

import httpx
import pytest

from app import paths
from app.agent import router, turn_context
from app.browser import external_commit_executor, perception_hub, runtime_router as rr, task_binding, work_window
from app.browser import windows_uia_bridge as bridge
from app.desktop import service as desktop_service
from app.desktop import window_capture
from app.safety import action_authorization as aa
from app.social import identity, pages
from app.tools import registry, social
from tests.unit.test_profile_composer_whole_page import _PAGE_CENSUS, _WholeDoc, _button, _furniture
from tests.unit.test_profile_main_heading import _PAGE_HEADINGS, _El, _heading, _Uia
from tests.unit.test_work_window_before_owner_window import OURS, Desk

ROOT = Path(__file__).resolve().parents[2]
NAME = "王小明"
OTHER = "陳大華"
ME = "https://www.facebook.com/wang.xiaoming.77"
ME_OTHER = "https://www.facebook.com/wang.xiaoming.2024"
LIST = "https://www.facebook.com/pages/?category=your_pages"


@pytest.fixture
def harness():
    spec = importlib.util.spec_from_file_location("facebook_pages_list_live",
                                                  ROOT / "scripts" / "facebook_pages_list_live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def restored(monkeypatch):
    """Everything run() replaces, put back after the test; the account records start and end empty."""
    for obj, name in ((rr, "execute"), (rr, "_ensure_normal_window"), (rr, "_maximize_normal_window"),
                      (rr, "open_in_own_work_window"), (perception_hub, "observe"),
                      (external_commit_executor, "_read_operable"), (desktop_service, "execute"),
                      (window_capture, "capture_window"), (window_capture, "capture_screen"),
                      (identity, "remember_pages"), (httpx.Client, "send"), (urllib.request, "urlopen"),
                      (socket, "create_connection"), (socket.socket, "connect")):
        monkeypatch.setattr(obj, name, getattr(obj, name))
    try:
        from PIL import ImageGrab

        monkeypatch.setattr(ImageGrab, "grab", ImageGrab.grab)
    except Exception:  # noqa: BLE001
        pass
    monkeypatch.setenv("XIAOYAN_FORCE_FERNET", "1")
    registry.ensure_loaded()
    saved = {n: (s.state, s.handler) for n, s in registry._REGISTRY.items()}
    real_dispatch = registry.dispatch
    monkeypatch.setattr(rr, "_LAST_OPEN", {"url": "", "t": 0.0})
    aa.forget_account("facebook")
    aa.reset_for_tests()
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    yield
    for n, (state, handler) in saved.items():
        registry._REGISTRY[n].state, registry._REGISTRY[n].handler = state, handler
    registry.dispatch = real_dispatch
    aa.forget_account("facebook")
    aa.reset_for_tests()
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    turn_context.set_owner_text("")


class _Watch:
    press = False

    def __init__(self, on_input):
        self.on_input, self.failed = on_input, ""

    def start(self):
        if self.press:
            self.on_input("key")
        return True

    def stop(self):
        pass


def comment_box(name, rid):
    return _El(50004, f"以{name}的身分留言", top=1500, rid=rid, offscreen=True)


def live_shape(name=NAME):
    """The 12-05 live /me read: 2 comment boxes naming the account, a composer naming nobody,
    headings with no main one, 2 controls offering to switch."""
    return _furniture() + [comment_box(name, 30), comment_box(name, 31), _button("在想些什麼？", rid=60),
                           _heading("動態", 2, top=700, rid=70), _button("切換身分", top=210, rid=80),
                           _button("切換個人檔案", top=220, rid=81)]



def _sup():
    """The approval writer the live runner uses (scripts/live_supervision.py): UTF-8, read back,
    with the digest a run checks."""
    import importlib.util
    from pathlib import Path as _P

    spec = importlib.util.spec_from_file_location("live_supervision_for_tests",
                                                  _P(__file__).resolve().parents[2] / "scripts" / "live_supervision.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _approve(tmp_path, phase, *, account=NAME):
    scope = {"bind": "xiaoyan_fb_account_bind_live", "recheck": "xiaoyan_fb_account_recheck_live"}[phase]
    f = tmp_path / f"approval_{phase}.json"
    f.unlink(missing_ok=True)
    _sup().write_approval(f, {"scope": scope, "state": "unused", "approved_at": _NOW(), "facebook_account_name": account})
    return f


def _run(harness, monkeypatch, tmp_path, phase, *, elements=None, address=ME, account=NAME, press=False,
         answers=(("確認", ""),), during_answer=None, data_dir=None):
    """run() of one phase, with git, the quiet check, the owner's windows, input and the console
    answer stood in. Returns (code, record, approval, desk, asked)."""
    approval = _approve(tmp_path, phase, account=account)
    monkeypatch.setattr(harness.base, "_use_run_data", lambda run_dir: data_dir or Path(paths.DATA_ROOT))
    monkeypatch.setattr(subprocess, "run", lambda args, **k: type("R", (), {
        "stdout": "abc123\n" if "rev-parse" in args else ""})())
    monkeypatch.setattr(harness, "code_not_reviewed", lambda *a: "")
    monkeypatch.setattr(harness.base, "_quiet_for", lambda s, report=None: True)
    monkeypatch.setattr(harness.base, "_owner_windows", lambda started: ["1", "2"])
    monkeypatch.setattr(harness.base, "OwnerInputWatch", type("W", (_Watch,), {"press": press}))
    monkeypatch.setattr(router, "handle_chat", lambda *a, **k: pytest.fail("the AI loop ran"))
    monkeypatch.setattr("app.agent.loop.run_tool_loop", lambda *a, **k: pytest.fail("the AI loop ran"))
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    desk = Desk(monkeypatch)
    state = {"at": ""}

    def open_and_read(url, **kw):
        if not kw.get("same_tab"):
            opened = rr.execute("open_url", {"url": url})
            assert opened.get("success"), opened
        state["at"] = url
        return read_here()

    def read_here(**kw):
        if state["at"].endswith("/me"):
            return {"ok": True, "text": "x", "controls": [], "title": "Facebook", "url": address}
        return {"ok": True, "text": "你管理的粉絲專頁 建立粉絲專頁", "controls": [], "title": "粉絲專頁 | Facebook"}

    monkeypatch.setattr(pages, "open_and_read", open_and_read)
    monkeypatch.setattr(pages, "read_here", read_here)
    monkeypatch.setattr(social, "PAGE_SETTLE_S", 0.0)
    monkeypatch.setattr(rr, "page_controls", lambda: [])
    monkeypatch.setattr(work_window, "_address", lambda handle: address if state["at"].endswith("/me") else LIST)
    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: _Uia(_WholeDoc(list(elements if elements is not None
                                                                     else live_shape()))))
    monkeypatch.setattr(bridge, "page_census", _PAGE_CENSUS)
    monkeypatch.setattr(bridge, "page_headings", _PAGE_HEADINGS)
    monkeypatch.setattr(rr, "page_census", lambda name=None: bridge.page_census(OURS, name=name))
    monkeypatch.setattr(rr, "page_headings", lambda: bridge.page_headings(OURS))
    asked: list = []
    left = list(answers)

    def owner_answer(question, timeout_s):
        asked.append({"question": question, "timeout_s": timeout_s, "window_open": work_window.of(
            harness.CONVERSATION) is not None, "bound_while_asking": len(aa.confirmed("facebook"))})
        if during_answer:
            during_answer()
        return left.pop(0) if left else (None, "no_answer_in_time")

    monkeypatch.setattr(harness, "OWNER_ANSWER", owner_answer)
    scenario = {"bind": "account_bind", "recheck": "account_recheck"}[phase]
    code = harness.run(tmp_path, scenario)
    rec_file = tmp_path / harness.SCENARIOS[scenario]["record"]
    record = json.loads(rec_file.read_text(encoding="utf-8")) if rec_file.is_file() else {}
    return code, record, json.loads(approval.read_text(encoding="utf-8")), desk, asked


def _as_a_new_process(tmp_path, harness):
    """What a second process starts with: nothing in memory (the stored records stay, as on
    disk), and its own process number."""
    for kept_in_memory in (aa._GRANTED, aa._REQUESTED_PAGE, aa._OFFERED, aa._CANDIDATES):
        kept_in_memory.clear()
    rr._LAST_OPEN.update(url="", t=0.0)          # a new process has opened nothing yet
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    f = tmp_path / harness.SCENARIOS["account_bind"]["record"]
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["process"] = -1
    f.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")


# 1. the whole plan: offered, confirmed in the answer window, bound; checked by itself later; revoked
def test_bind_then_recheck_then_revoke(harness, monkeypatch, tmp_path):
    code, rec, approval, desk, asked = _run(harness, monkeypatch, tmp_path, "bind")
    v = rec["verdict"]
    assert code == 0 and approval["state"] == "used" and v["passed"] is True, v
    assert v["first_check_reason"] == "first_confirmation" and v["confirmed_before_bind"] == 0
    assert v["switch_controls_seen"] == 2 and v["identity_controls_offer_switch"] == 0   # a switch button is not a switch
    assert v["model_requests_sent"] == 0 and v["acted_on_the_page"] == [] and v["form_opened"] is False
    # ONE answer, as the product asks (2026-12-06): safety's own question with account and scope
    assert len(asked) == 1 and asked[0]["window_open"] is False                  # the window closed first
    for part in ("把剛剛畫面上讀到", NAME, "授權範圍", "不代表允許發文"):
        assert part in asked[0]["question"], part
    assert asked[0]["bound_while_asking"] == 0                                   # nothing kept before the yes
    assert asked[0]["timeout_s"] == harness.ANSWER_WINDOW_S
    assert v["questions_asked"] == 1 and v["offer_shown_by_the_check"] is True
    assert "cleanup" not in rec                                                  # phase 1 passed: kept for phase 2
    assert _secret_files_exist()
    rows = aa.confirmed("facebook")
    assert len(rows) == 1 and rows[0]["profile_key"].startswith("p1:")
    assert rec["secret_store"] == {"fernet_forced": True, "in_this_runs_data": True}
    assert NAME not in json.dumps(rec, ensure_ascii=False) and "wang.xiaoming" not in json.dumps(rec)
    assert desk.touched_owner() == [] and ("close", OURS) in desk.events

    _as_a_new_process(tmp_path, harness)
    code, rec, approval, desk, asked = _run(harness, monkeypatch, tmp_path, "recheck")
    v = rec["verdict"]
    assert code == 0 and v["passed"] is True, v
    assert v["checked_by_itself"] and v["new_process"] and v["candidates_in_memory_at_start"] == 0
    assert (v["status"], v["profile_match"], v["basis"], v["verified_as"]) == ("ok", "same", "profile_identifier",
                                                                              "person")
    assert v["listed_bound"] == 1 and v["revoked"] == 1 and v["left_after_revoke"] == 0
    assert asked == [] and v["model_requests_sent"] == 0 and desk.touched_owner() == []
    assert aa.confirmed("facebook") == []
    assert rec["cleanup"]["cleaned"] is True and not _secret_files_exist()       # the test secret is gone too
    assert NAME not in json.dumps(rec, ensure_ascii=False) and "wang.xiaoming" not in json.dumps(rec)


def _secret_files_exist():
    from app.security import keystore

    return any(f.exists() for f in keystore._default_fernet_paths())


# 2. anything but a yes in the console binds nothing; a failed phase 1 cleans up
@pytest.mark.parametrize("answer, expected", [(("", ""), "declined"), (("不是", ""), "declined"),
                                              (("確認這是我的帳號", ""), "declined"),
                                              ((None, "no_answer_in_time"), "no_answer_in_time"),
                                              ((None, "no_console"), "no_console")])
def test_without_the_owners_yes_nothing_is_bound(harness, monkeypatch, tmp_path, answer, expected):
    _, rec, _, _, asked = _run(harness, monkeypatch, tmp_path, "bind", answers=(answer,))
    v = rec["verdict"]
    assert len(asked) == 1 and v["answer"] == expected and v["passed"] is False and v["questions_asked"] == 1
    assert aa.confirmed("facebook") == []
    assert rec["cleanup"]["cleaned"] is True and not _secret_files_exist()


@pytest.mark.parametrize("typed", ["確認", "yes", " YES "])
def test_the_yes_words(harness, typed):
    assert harness.said_yes(typed)
    assert not any(harness.said_yes(t) for t in ("", "確認一下", "好", "y", "no", None))


# 3. the answer window: nothing on the screen may act, and an attempt costs the binding
def test_an_action_during_the_answer_window_is_refused_and_nothing_is_bound(harness, monkeypatch, tmp_path):
    tried = []
    _, rec, _, _, _ = _run(harness, monkeypatch, tmp_path, "bind",
                           during_answer=lambda: tried.append(rr.execute("open_url", {"url": "https://www.facebook.com/"})))
    assert tried and tried[0]["success"] is False
    assert rec["verdict"]["refused_while_answering"] >= 1 and rec["verdict"]["bound_to_profile"] is None
    assert rec["verdict"]["answer"] == "refused_while_answering" and len(tried) == 1   # not asked again
    assert aa.confirmed("facebook") == []


# 4. the owner's input still stops the browser part: nothing asked, nothing bound
def test_a_key_during_the_browser_part_stops_it_and_nobody_is_asked(harness, monkeypatch, tmp_path):
    _, rec, _, desk, asked = _run(harness, monkeypatch, tmp_path, "bind", press=True)
    assert asked == [] and rec["verdict"]["stopped"].startswith("owner_input")
    assert aa.confirmed("facebook") == [] and not any(e[0] == "open_work_window" for e in desk.events)


# 5. the screen's account must be the approved one before the question is even shown
def test_another_account_on_screen_is_not_offered_to_confirm(harness, monkeypatch, tmp_path):
    _, rec, _, _, asked = _run(harness, monkeypatch, tmp_path, "bind", elements=live_shape(OTHER))
    assert asked == [] and rec["verdict"]["answer"] == "not_asked:screen_account_differs_from_approval"
    assert aa.confirmed("facebook") == []


# 6. no reliable acting identity: not offered, not asked
@pytest.mark.parametrize("elements", [
    _furniture() + [comment_box(NAME, 30), _button(f"以{NAME}的身分留言，切換身分", rid=31)],   # the identity itself offers a switch
    _furniture() + [comment_box(NAME, 30), comment_box(OTHER, 31)],                         # two acting identities
    _furniture() + [_button("在想些什麼？", rid=60)],                                          # nobody named as acting
])
def test_an_unreliable_acting_identity_is_never_offered(harness, monkeypatch, tmp_path, elements):
    _, rec, _, _, asked = _run(harness, monkeypatch, tmp_path, "bind", elements=elements)
    assert asked == [] and rec["verdict"]["answer"] == "not_asked:first_check"
    assert aa.confirmed("facebook") == []


# 7. a recheck that fails, is stopped, runs out of time or errs still removes the test binding and secret
def test_a_different_profile_at_recheck_stops_and_cleans_up(harness, monkeypatch, tmp_path):
    _run(harness, monkeypatch, tmp_path, "bind")
    _as_a_new_process(tmp_path, harness)
    _, rec, _, _, _ = _run(harness, monkeypatch, tmp_path, "recheck", address=ME_OTHER)
    v = rec["verdict"]
    assert v["status"] == "mismatch" and v["passed"] is False and v["checked_by_itself"] is False
    assert rec["revoke"]["skipped"] == "recheck_not_ok"
    assert rec["cleanup"]["cleaned"] is True and rec["cleanup"]["accounts_removed"] == 1
    assert aa.confirmed("facebook") == [] and not _secret_files_exist()


@pytest.mark.parametrize("how", ["owner_input", "time_limit", "error"])
def test_a_recheck_that_does_not_finish_cleans_up(harness, monkeypatch, tmp_path, how):
    _run(harness, monkeypatch, tmp_path, "bind")
    assert len(aa.confirmed("facebook")) == 1 and _secret_files_exist()
    _as_a_new_process(tmp_path, harness)
    if how == "time_limit":
        monkeypatch.setitem(harness.SCENARIOS["account_recheck"], "limit_s", 0.0)
        real = harness.check_account_directly

        def slow(*a, **k):
            import time as _t
            _t.sleep(0.3)
            return real(*a, **k)
        monkeypatch.setattr(harness, "check_account_directly", slow)
    if how == "error":
        monkeypatch.setattr(harness, "check_account_directly",
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    _, rec, _, _, _ = _run(harness, monkeypatch, tmp_path, "recheck", press=(how == "owner_input"))
    assert rec["verdict"]["passed"] is False
    assert rec["cleanup"]["cleaned"] is True
    assert aa.confirmed("facebook") == [] and not _secret_files_exist()


# 7b. a phase killed before it cleaned up: the cleanup command, this run's data only
def _plan(tmp_path, harness):
    (tmp_path / harness.SCENARIOS["account_bind"]["plan"]).write_text("{}", encoding="utf-8")


def _no_keyring(monkeypatch):
    """Windows' key store - where a real 小言 keeps its secret - is never read or written."""
    import keyring

    used = []
    for fn in ("get_password", "set_password", "delete_password", "get_credential"):
        monkeypatch.setattr(keyring, fn, lambda *a, _fn=fn, **k: used.append(_fn))
    return used


def test_the_cleanup_command_removes_this_runs_binding_and_secret(harness, monkeypatch, tmp_path):
    used = _no_keyring(monkeypatch)
    _run(harness, monkeypatch, tmp_path, "bind")
    assert len(aa.confirmed("facebook")) == 1 and _secret_files_exist()
    _plan(tmp_path, harness)                                   # phase 2 never ran (killed): clean by hand
    assert harness.cleanup(tmp_path) == 0
    out = json.loads((tmp_path / "cleanup.json").read_text(encoding="utf-8"))
    assert out["cleaned"] is True and out["accounts_removed"] == 1 and out["accounts_left"] == 0
    assert out["secret_files_removed"] >= 1 and out["secret_left"] is False
    assert aa.confirmed("facebook") == [] and not _secret_files_exist()
    assert used == [] and NAME not in json.dumps(out, ensure_ascii=False)


@pytest.mark.parametrize("why", ["no_plan", "other_data", "real_xiaoyan"])
def test_the_cleanup_command_touches_nothing_it_cannot_prove_is_this_runs(harness, monkeypatch, tmp_path, why):
    used = _no_keyring(monkeypatch)
    _run(harness, monkeypatch, tmp_path, "bind")
    if why != "no_plan":
        _plan(tmp_path, harness)
    if why == "other_data":
        monkeypatch.setattr(harness.base, "_use_run_data", lambda run_dir: tmp_path / "elsewhere")
    if why == "real_xiaoyan":
        monkeypatch.setattr(harness, "_the_owners_xiaoyan_data", lambda: [Path(paths.DATA_ROOT).resolve()])
    assert harness.cleanup(tmp_path) != 0
    assert len(aa.confirmed("facebook")) == 1 and _secret_files_exist()   # nothing removed
    assert used == []
    if why != "no_plan":
        out = json.loads((tmp_path / "cleanup.json").read_text(encoding="utf-8"))
        assert out["cleaned"] is False and out["refused"] == {
            "other_data": "data_root_is_not_this_runs", "real_xiaoyan": "a_real_xiaoyan_data_folder"}[why]


def test_no_cleanup_unless_the_secret_was_forced_into_this_runs_data(harness, monkeypatch, tmp_path):
    _run(harness, monkeypatch, tmp_path, "bind")
    monkeypatch.delenv("XIAOYAN_FORCE_FERNET", raising=False)
    out = harness.clean_up_test_binding(paths.DATA_ROOT, "t")
    assert out == {"why": "t", "cleaned": False, "refused": "secret_not_forced_into_this_runs_data"}
    assert len(aa.confirmed("facebook")) == 1


def test_a_real_xiaoyans_data_folder_is_never_this_runs(harness, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    owners = harness._the_owners_xiaoyan_data()
    assert (tmp_path / "local" / "XiaoyanAI" / "data").resolve() in owners
    assert (harness.ROOT / "runtime").resolve() in owners


# 8. the phases keep to their order and to this run's data
def test_the_recheck_refuses_without_a_passed_bind_and_gives_the_approval_back(harness, monkeypatch, tmp_path):
    code, rec, approval, desk, _ = _run(harness, monkeypatch, tmp_path, "recheck")
    assert code == 3 and rec["not_started"] == "bind_phase_did_not_pass" and approval["state"] == "unused"
    assert not any(e[0] == "open_work_window" for e in desk.events)


def test_the_bind_refuses_when_account_records_exist(harness, monkeypatch, tmp_path):
    aa.confirm("facebook", NAME, source="owner")
    code, rec, approval, _, asked = _run(harness, monkeypatch, tmp_path, "bind")
    assert code == 3 and rec["not_started"] == "account_records_exist" and approval["state"] == "unused"
    assert asked == []


def test_a_data_folder_that_is_not_this_runs_stops_before_anything(harness, monkeypatch, tmp_path):
    code, rec, approval, _, _ = _run(harness, monkeypatch, tmp_path, "bind", data_dir=tmp_path / "elsewhere")
    assert code == 3 and rec["not_started"] == "data_root_is_not_this_runs" and approval["state"] == "unused"


def test_the_bind_phase_records_no_name_before_the_owner_says_yes(harness, monkeypatch, tmp_path):
    seen = {}
    _run(harness, monkeypatch, tmp_path, "bind",
         during_answer=lambda: seen.setdefault("confirmed_while_asking", []).append(aa.confirmed("facebook")))
    assert seen["confirmed_while_asking"] == [[]]        # the runner never pre-records the approved name
    assert len(aa.confirmed("facebook")) == 1            # only the owner's yes did


def test_without_a_console_nobody_is_asked(harness, monkeypatch):
    import sys

    monkeypatch.setattr(sys, "stdin", None)
    assert harness.ask_in_console("q", 1) == (None, "no_console")


def test_the_scenarios(harness):
    for name in ("account_bind", "account_recheck"):
        sc = harness.SCENARIOS[name]
        assert (sc["max_calls"], sc["budget"], sc["limit_s"]) == (0, 0.0, 120) and sc["account_only"]
    assert harness.SCENARIOS["account_bind"]["approval"] != harness.SCENARIOS["account_recheck"]["approval"]
    assert harness.ANSWER_WINDOW_S == 120
