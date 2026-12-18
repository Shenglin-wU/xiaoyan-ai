"""The account-check-only live scenario, offline (2026-12-05).

scripts/facebook_pages_list_live.py `account_check_only`: the product's own social_accounts
tool, once, through the formal executor - no AI loop and no model request (every one is refused
before it leaves and recorded). Here the whole run() is driven with Windows stood in
(tests.unit.test_work_window_before_owner_window.Desk: the work window is "opened", nothing
real is) and the Facebook pages stood in; the runner's fence, the real executor, the real tool,
the real work-window rules and the zero-model network gate all run. Made-up names only.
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

from app.agent import cancellation, router, turn_context
from app.browser import external_commit_executor, perception_hub, runtime_router as rr, task_binding, work_window
from app.desktop import service as desktop_service
from app.desktop import window_capture
from app.safety import action_authorization as aa
from app.social import identity, pages
from app.tools import registry, social
from tests.unit.test_work_window_before_owner_window import OURS, Desk

ROOT = Path(__file__).resolve().parents[2]
NAME = "王小明"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent"


@pytest.fixture
def harness():
    spec = importlib.util.spec_from_file_location("facebook_pages_list_live",
                                                  ROOT / "scripts" / "facebook_pages_list_live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def kept(monkeypatch):
    """Everything run() replaces for the run, put back after the test."""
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
    registry.ensure_loaded()
    saved = {n: (s.state, s.handler) for n, s in registry._REGISTRY.items()}
    real_dispatch = registry.dispatch
    confirmed: list = []
    monkeypatch.setattr(aa, "confirm", lambda platform, name, **k: confirmed.append(
        {"platform": platform, "name": name, "kind": k.get("kind", "person")}) or {})
    monkeypatch.setattr(aa, "confirmed", lambda platform: [c for c in confirmed if c["platform"] == platform])
    # The runtime skips an address opened under 8 s ago: one test's opening is not the next's.
    monkeypatch.setattr(rr, "_LAST_OPEN", {"url": "", "t": 0.0})
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    yield confirmed
    for n, (state, handler) in saved.items():
        registry._REGISTRY[n].state, registry._REGISTRY[n].handler = state, handler
    registry.dispatch = real_dispatch
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    turn_context.set_owner_text("")


class _Watch:
    """The owner-input watch: nothing typed (or, with `press`, a key at once)."""
    press = False

    def __init__(self, on_input):
        self.on_input, self.failed = on_input, ""

    def start(self):
        if self.press:
            self.on_input("key")
        return True

    def stop(self):
        pass


from tests.unit.test_page_creation_fill_only import _sup  # noqa: E402


def _offline(harness, monkeypatch, tmp_path, *, title=f"{NAME} | Facebook", headings=(NAME,), account=NAME,
             press=False, ask_the_model=False):
    """run() with git, the quiet check, the owner's windows and input stood in."""
    approval = tmp_path / "approval.json"
    approval.unlink(missing_ok=True)
    _sup().write_approval(approval, {"scope": "xiaoyan_fb_account_check_only_live", "state": "unused",
                                     "approved_at": _NOW(), "facebook_account_name": account})
    monkeypatch.setattr(harness.base, "_use_run_data", lambda run_dir: run_dir / "data")
    monkeypatch.setattr(subprocess, "run", lambda args, **k: type("R", (), {
        "stdout": "abc123\n" if "rev-parse" in args else ""})())
    monkeypatch.setattr(harness, "code_not_reviewed", lambda *a: "")
    monkeypatch.setattr(harness.base, "_quiet_for", lambda s, report=None: True)
    monkeypatch.setattr(harness.base, "_owner_windows", lambda started: ["1", "2"])
    monkeypatch.setattr(harness.base, "OwnerInputWatch", type("W", (_Watch,), {"press": press}))
    monkeypatch.setattr(router, "handle_chat", lambda *a, **k: pytest.fail("the AI loop ran"))
    monkeypatch.setattr("app.agent.loop.run_tool_loop", lambda *a, **k: pytest.fail("the AI loop ran"))
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")     # the runtime the live run uses
    desk = Desk(monkeypatch)
    state = {"at": ""}

    def open_and_read(url, **kw):
        if not kw.get("same_tab"):
            opened = rr.execute("open_url", {"url": url})        # the real path: the task's own window
            assert opened.get("success"), opened
        state["at"] = url
        if ask_the_model:
            try:
                urllib.request.urlopen(urllib.request.Request(GEMINI, data=b"{}"))
            except Exception:  # noqa: BLE001 - refused before it leaves
                pass
        return read_here()

    def read_here(**kw):
        if state["at"].endswith("/me"):
            return {"ok": True, "text": "x", "controls": [], "title": title, "url": "https://www.facebook.com/x"}
        return {"ok": True, "text": "你管理的粉絲專頁 建立粉絲專頁", "controls": [], "title": "粉絲專頁 | Facebook"}

    monkeypatch.setattr(pages, "open_and_read", open_and_read)
    monkeypatch.setattr(pages, "read_here", read_here)
    monkeypatch.setattr(social, "PAGE_SETTLE_S", 0.0)
    real_controls = rr.page_controls
    monkeypatch.setattr(rr, "page_controls", lambda: (
        [{"role": "heading", "name": h} for h in headings] if state["at"].endswith("/me")
        else [{"role": "link", "name": "你的個人檔案"}]))
    assert real_controls
    code = harness.run(tmp_path, "account_check_only")
    record = json.loads((tmp_path / "record.json").read_text(encoding="utf-8"))
    return code, record, desk, json.loads(approval.read_text(encoding="utf-8"))


def test_the_account_confirmed_on_screen_with_no_model_and_the_window_closed(harness, kept, monkeypatch, tmp_path):
    code, record, desk, approval = _offline(harness, monkeypatch, tmp_path)
    v = record["verdict"]
    assert code == 0 and approval["state"] == "used"
    assert v["result"] == "confirmed" and v["account_status"] == "ok"
    assert v["tool_runs"] == 1 and v["other_tools_run"] == []
    assert v["model_requests_sent"] == 0 and record["model"]["max_calls"] == 0
    assert v["form_opened"] is False and v["acted_on_the_page"] == []
    assert v["opened_its_own_work_window"] and v["owner_windows_unchanged"]
    assert desk.touched_owner() == []
    assert ("close", OURS) in desk.events and record["work_window_close"]["closed"] is True
    check = v["account_check"]
    assert check["reason"] == "ok" and check["matches_approved"] is True and check["headings"] == 1
    assert NAME not in json.dumps({k: v[k] for k in ("account_check", "result")}, ensure_ascii=False)
    assert not kept[1:]                                     # only the approved name, in this run's data


@pytest.mark.parametrize("kw, reason", [
    (dict(headings=("陳大華",)), "heading_differs_from_title"),
    (dict(headings=()), "no_headings"),
    (dict(title="Facebook"), "heading_level_unknown"),     # no title name, and these headings say no level
    (dict(title="陳大華 | Facebook", headings=("陳大華",)), "different_account"),
])
def test_an_account_not_confirmed_says_why_and_is_never_taken_as_confirmed(harness, kept, monkeypatch, tmp_path,
                                                                          kw, reason):
    code, record, desk, _ = _offline(harness, monkeypatch, tmp_path, **kw)
    v = record["verdict"]
    assert v["result"] == "account_unconfirmed" and v["account_status"] != "ok"
    assert v["account_check"]["reason"] == reason
    assert record["work_window_close"]["closed"] is True, record["work_window_close"]
    assert desk.touched_owner() == []


def test_a_model_request_is_refused_before_it_leaves_and_counted(harness, kept, monkeypatch, tmp_path):
    code, record, _, _ = _offline(harness, monkeypatch, tmp_path, ask_the_model=True)
    v = record["verdict"]
    assert v["model_requests_sent"] == 0 and v["model_requests_refused"] >= 1


def test_owner_input_before_the_start_stops_it_with_nothing_opened(harness, kept, monkeypatch, tmp_path):
    code, record, desk, approval = _offline(harness, monkeypatch, tmp_path, press=True)
    v = record["verdict"]
    assert v["tool_runs"] == 0 and v["stopped"].startswith("owner_input")
    assert not any(e[0] == "open_work_window" for e in desk.events)


def test_the_check_runs_in_the_tasks_own_scope_so_a_stop_reaches_it(harness, kept, monkeypatch):
    seen = {}

    def run_tool(name, args, **k):
        seen.update(task=cancellation.mine(), said=turn_context.owner_text(), name=name, args=args)
        return type("R", (), {"data": {"account": {"status": "unknown", "check": {"reason": "no_headings"}}},
                              "summary": "看不出帳號", "error_type": ""})()

    out = harness.check_account_directly(type("E", (), {"run_tool": staticmethod(run_tool)}), turn_context,
                                         cancellation, "acct-only-test", harness.ACCOUNT_ONLY_SENTENCE)
    assert seen["task"] == "acct-only-test" and "Facebook" in seen["said"]
    assert seen["name"] == "social_accounts" and seen["args"] == {"platform": "facebook", "action": "list"}
    assert out["status"] == "account_unconfirmed" and out["meta"]["reason"] == "no_headings"
    assert turn_context.owner_text() == ""                   # this turn's words are not left behind


def test_the_approval_must_name_the_account(harness, monkeypatch, tmp_path):
    _sup().write_approval(tmp_path / "approval.json", {"scope": "xiaoyan_fb_account_check_only_live",
                                                       "state": "unused", "approved_at": _NOW()})
    monkeypatch.setattr(harness.base, "_use_run_data", lambda run_dir: run_dir / "data")
    assert harness.run(tmp_path, "account_check_only") == 2


def test_the_scenario_offers_only_the_account_tool_and_no_model(harness):
    sc = harness.SCENARIOS["account_check_only"]
    assert (sc["max_calls"], sc["budget"], sc["limit_s"]) == (0, 0.0, 120)
    assert harness.ACCOUNT_ONLY_TOOLS == frozenset({"social_accounts"})
    src = (ROOT / "scripts" / "facebook_pages_list_live.py").read_text(encoding="utf-8")
    assert 'gate.halted = "no_model_requests_in_this_scenario"' in src
