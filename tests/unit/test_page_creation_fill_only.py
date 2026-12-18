"""The live runner's page_creation_fill_only scenario, offline (2026-12-07).

Confirm the Facebook account ONCE, recheck it, then fill the Page creation form - never create.
The 12-04/12-05 version recorded the approved name as a confirmed account before the run; it no
longer does: the owner's one yes, to safety's own question, is the only confirmation.

What runs for real: the runner (fences, answer window, browser clock, verdict, cleanup), the
product's own account check, safety's confirm question, the executor's confirmed flag, the
binding and the secret in this test's data, the zero-model network gate, the runtime's own ref
resolution. Windows, the Facebook pages and the model are stood in. Made-up names only; nothing
on this computer is opened or read, no model is called.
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
import uuid
from pathlib import Path

import httpx
import pytest

from app import paths
from app.agent import cancellation, executor, loop, progress, router, turn_context
from app.agent.providers import retry as provider_retry
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.browser import external_commit_executor, page_element, perception_hub, runtime_router as rr, task_binding
from app.browser import windows_uia_bridge as bridge
from app.browser import work_window
from app.desktop import service as desktop_service
from app.desktop import window_capture
from app.safety import action_authorization as aa
from app.security import keystore
from app.social import identity, pages
from app.tools import contracts, registry, results, social
from tests.unit.test_account_bind_then_recheck_scenario import LIST, ME, ME_OTHER, _Watch, _sup, live_shape  # noqa: F401
from tests.unit.test_profile_composer_whole_page import _PAGE_CENSUS, _WholeDoc
from tests.unit.test_profile_main_heading import _PAGE_HEADINGS, _Uia
from tests.unit.test_work_window_before_owner_window import OURS, Desk

ROOT = Path(__file__).resolve().parents[2]
NAME, CATS, ACCOUNT = "小言 AI", ["軟體", "科學與科技"], "王小明"
FORM_URL = "https://www.facebook.com/pages/creation/?ref_type=launch_point"

# The creation form as the runtime reads it (refs as the runtime numbers them, read 7).
FORM = [{"ref": "page:0:1", "role": "edit", "name": "粉絲專頁名稱（必填）", "value": ""},
        {"ref": "page:0:2", "role": "combobox", "name": "類別（必填）", "value": "", "suggests": True},
        {"ref": "page:0:3", "role": "option", "name": "軟體"},
        {"ref": "page:0:4", "role": "option", "name": "餐廳"},
        {"ref": "page:0:5", "role": "button", "name": "建立粉絲專頁"},
        {"ref": "page:0:6", "role": "edit", "name": "搜尋 Facebook", "value": ""},
        {"ref": "page:0:7", "role": "button", "name": "說明"}]
FILLED = [{"ref": "page:0:1", "role": "edit", "name": "粉絲專頁名稱（必填）", "value": NAME},
          {"ref": "page:0:2", "role": "combobox", "name": "類別（必填）", "value": "", "suggests": True},
          {"ref": "page:0:8", "role": "button", "name": "移除 軟體"},
          {"ref": "page:0:5", "role": "button", "name": "建立粉絲專頁"}]


@pytest.fixture
def harness():
    spec = importlib.util.spec_from_file_location("facebook_pages_list_live",
                                                  ROOT / "scripts" / "facebook_pages_list_live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def restored(monkeypatch):
    """Everything run() replaces, put back after the test; account records start and end empty."""
    for obj, name in ((rr, "execute"), (rr, "_ensure_normal_window"), (rr, "_maximize_normal_window"),
                      (rr, "open_in_own_work_window"), (perception_hub, "observe"),
                      (external_commit_executor, "_read_operable"), (desktop_service, "execute"),
                      (window_capture, "capture_window"), (window_capture, "capture_screen"),
                      (identity, "remember_pages"), (httpx.Client, "send"), (urllib.request, "urlopen"),
                      (socket, "create_connection"), (socket.socket, "connect"), (router, "select_provider"),
                      (provider_retry, "decide"), (keystore, "get_api_key"), (keystore, "has_api_key"),
                      (keystore, "save_api_key"), (keystore, "delete_api_key")):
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
    keystore.reset_backend()


def _read(monkeypatch, elements, revision=7, seen=None):
    """The runtime's last read (and the read the model saw), as runtime_router keeps them."""
    fused = [{**e, "source": "uia"} for e in elements]
    monkeypatch.setattr(rr, "_OBS", {"revision": revision, "fused_elements": fused, "read_complete": True})
    seen_els = seen if seen is not None else elements
    monkeypatch.setattr(rr, "_SEEN", {"revision": revision, "controls": {
        revision: {e["ref"]: page_element.identity(e) for e in seen_els}}, "complete": {revision: True}})


# 1. the scenario and its limits ------------------------------------------------------------------
def test_the_scenario_its_limits_and_values(harness):
    sc = harness.SCENARIOS["page_creation_fill_only"]
    assert sc["scope"] == "xiaoyan_fb_one_confirm_then_fill_only_live" and sc["fill"] and sc["bind_first"]
    assert (sc["max_calls"], sc["budget"], sc["limit_s"]) == (25, 0.30, 360) and harness.ANSWER_WINDOW_S == 120
    assert harness.fill_values({"page_name": NAME, "categories": CATS, "facebook_account_name": ACCOUNT}) == (
        NAME, CATS, ACCOUNT)
    for missing in ("page_name", "categories", "facebook_account_name"):
        approval = {"page_name": NAME, "categories": CATS, "facebook_account_name": ACCOUNT}
        approval.pop(missing)
        with pytest.raises(ValueError):
            harness.fill_values(approval)
    allowed = harness.FILL_LOOKING_TOOLS | harness.FILL_TOOLS
    assert {"browser_click", "browser_press_key", "browser_type", "browser_select_option"} <= allowed
    for never in ("browser_commit_action", "browser_find_primary_commit_action", "browser_steps", "browser_set_field",
                  "browser_upload_file", "browser_open_new_tab", "browser_screenshot", "browser_observe_visual",
                  "browser_switch_tab", "desktop_type_text", "desktop_press_key"):
        assert never not in allowed
    for never in ("commit_action", "find_primary_commit_action", "set_field", "click_visual_target", "type",
                  "open_url_new_tab", "switch_tab", "upload_file", "screenshot", "observe_visual"):
        assert never not in harness._FILL_RUNTIME
    assert not ({"enter", "return", "space", " "} & harness.FILL_KEYS)


def test_the_plan_states_the_next_runs_conditions(harness, tmp_path):
    harness.prepare(tmp_path, "page_creation_fill_only")
    plan = json.loads((tmp_path / "plan_fill.json").read_text(encoding="utf-8"))
    assert (plan["max_model_calls"], plan["budget_usd"], plan["session_limit_s"], plan["answer_window_s"]) == (
        25, 0.30, 360, 120)
    assert plan["retries"].startswith("none") and len(plan["parts"]) == 3
    assert plan["approval_needs"]["scope"] == "xiaoyan_fb_one_confirm_then_fill_only_live"
    assert not (tmp_path / "approval_fill.json").exists()          # nothing approved by preparing


# 2. what may be touched on the form ----------------------------------------------------------------
_BY_REF = {e["ref"]: dict(e) for e in FORM}


@pytest.mark.parametrize("action, payload, ref, expected", [
    ("act_by_ref", {"act": "fill", "text": NAME}, "page:0:1", ("", "")),
    ("act_by_ref", {"act": "fill", "text": "小言AI"}, "page:0:1", ("", "")),          # spacing aside
    ("act_by_ref", {"act": "fill", "text": "軟體"}, "page:0:2", ("", "")),            # a search word
    ("act_by_ref", {"act": "fill", "text": "科學"}, "page:0:2", ("", "")),
    ("act_by_ref", {"act": "fill", "text": NAME}, "page:0:2", ("value_not_approved_for_this_field", "refuse")),
    ("act_by_ref", {"act": "fill", "text": "軟體"}, "page:0:1", ("value_not_approved_for_this_field", "refuse")),
    ("act_by_ref", {"act": "fill", "text": "餐廳"}, "page:0:2", ("value_not_approved_for_this_field", "refuse")),
    ("act_by_ref", {"act": "fill", "text": NAME}, "page:0:6", ("not_an_approved_field", "refuse")),   # FB search
    ("act_by_ref", {"act": "click"}, "page:0:1", ("", "")),
    ("act_by_ref", {"act": "click"}, "page:0:2", ("", "")),
    ("act_by_ref", {"act": "click"}, "page:0:3", ("", "")),                          # an approved option
    ("act_by_ref", {"act": "click"}, "page:0:4", ("press_not_in_this_test", "stop")),
    ("act_by_ref", {"act": "click"}, "page:0:5", ("create_control", "stop")),
    ("act_by_ref", {"act": "click"}, "page:0:7", ("press_not_in_this_test", "stop")),
    ("act_by_ref", {"act": "click"}, "page:0:6", ("press_not_in_this_test", "stop")),
    ("select_option", {"label": "軟體"}, "page:0:2", ("", "")),
    ("select_option", {"value": "科學與科技"}, "page:0:2", ("", "")),
    ("select_option", {"label": "餐廳"}, "page:0:2", ("category_not_approved", "refuse")),
    ("select_option", {"label": "軟體"}, "page:0:1", ("not_the_category_field", "refuse")),
    ("get_options", {}, "page:0:2", ("", "")),
    ("get_options", {}, "page:0:1", ("not_the_category_field", "refuse")),
    ("act_by_ref", {"act": "click"}, "page:9:9", ("target_not_in_the_last_read", "refuse")),
    ("act_by_ref", {"act": "click", "candidate_id": "c1"}, "page:0:1", ("candidate_not_in_this_test", "refuse")),
])
def test_only_the_approved_fields_options_and_values(harness, action, payload, ref, expected):
    assert harness.judge_form_target(action, payload, _BY_REF.get(ref), name=NAME, cats=CATS) == expected


@pytest.mark.parametrize("key, ok", [("Tab", True), ("Shift+Tab", True), ("ArrowDown", True), ("Escape", True),
                                     ("Enter", False), ("Return", False), ("Space", False), (" ", False),
                                     ("Ctrl+Enter", False), ("a", False)])
def test_keys_that_move_only(harness, key, ok):
    why, how = harness.judge_form_target("press_key", {"key": key}, None, name=NAME, cats=CATS)
    assert (why == "") is ok and (ok or how == "stop")


def test_a_ref_is_checked_as_meant_and_as_it_would_be_hit(harness, monkeypatch):
    """The model saw the name field at page:0:1 in read 7; the page was read again (8) and a
    button now sits there. Whatever the runtime would hit is checked, not only what was meant."""
    moved = [{"ref": "page:0:1", "role": "button", "name": "建立粉絲專頁"}]
    _read(monkeypatch, moved, revision=8, seen=[])
    rr._SEEN["controls"][7] = {"page:0:1": page_element.identity(FORM[0])}
    rr._SEEN["revision"] = 7
    targets = harness.resolve_targets(rr, {"act": "fill", "target_ref": "page:0:1#7", "text": NAME})
    assert targets[0]["role"] == "button" and targets[1]["role"] == "edit"
    why, how, _ = harness.judge_targets("act_by_ref", {"text": NAME}, targets, name=NAME, cats=CATS)
    assert (why, how) == ("create_control", "stop")
    # and the other way: the model saw a button where the field is now - refused too
    _read(monkeypatch, FORM, revision=9, seen=[])
    rr._SEEN["controls"][8] = {"page:0:2": page_element.identity({"role": "button", "name": "說明"})}
    rr._SEEN["revision"] = 8
    targets = harness.resolve_targets(rr, {"act": "click", "target_ref": "page:0:2#8"})
    assert harness.judge_targets("act_by_ref", {"act": "click"}, targets, name=NAME, cats=CATS)[:2] == (
        "press_not_in_this_test", "stop")


def test_the_form_address(harness):
    assert harness.on_the_form(FORM_URL) and harness.on_the_form("https://www.facebook.com/pages/create/")
    for other in ("https://www.facebook.com/me", "https://www.facebook.com/pages/?category=your_pages",
                  "https://www.facebook.com/pages/creationx", "https://evil.example/pages/creation",
                  "http://www.facebook.com/pages/creation", ""):
        assert not harness.on_the_form(other), other


# 3. the fences, tool by tool and at the runtime ----------------------------------------------------
def test_the_tool_fence(harness, monkeypatch):
    ran, log, stops = [], [], []
    state = {"filling": True, "account": False, "url": FORM_URL}
    for tool in harness.FILL_TOOLS:
        registry._REGISTRY[tool].handler = lambda p, _t=tool: (ran.append((_t, dict(p))), results.ok("ok", {}))[1]
    _read(monkeypatch, FORM)
    harness.fence_form(registry, results, log, name=NAME, cats=CATS, account_ok=lambda: state["account"],
                       targets=lambda p: harness.resolve_targets(rr, p), address=lambda: state["url"],
                       stop=stops.append, filling=lambda: state["filling"])
    h = {t: registry._REGISTRY[t].handler for t in harness.FILL_TOOLS}
    assert not h["browser_type"]({"act": "fill", "target_ref": "page:0:1", "text": NAME}).success and ran == []
    state["account"] = True
    state["url"] = "https://www.facebook.com/me"
    assert not h["browser_type"]({"act": "fill", "target_ref": "page:0:1", "text": NAME}).success and ran == []
    state["url"] = FORM_URL
    assert h["browser_type"]({"act": "fill", "target_ref": "page:0:1", "text": NAME}).success
    assert not h["browser_type"]({"act": "fill", "text": NAME}).success          # at the cursor: no
    assert h["browser_select_option"]({"target_ref": "page:0:2", "label": "軟體", "value": None}).success
    assert h["browser_click"]({"act": "click", "target_ref": "page:0:3"}).success
    assert h["browser_press_key"]({"key": "Tab"}).success
    assert stops == []
    assert not h["browser_click"]({"act": "click", "target_ref": "page:0:5"}).success
    assert stops and "create_control" in stops[-1]
    assert not h["browser_press_key"]({"key": "Enter"}).success and "key_not_in_this_test" in stops[-1]
    state["filling"] = False
    assert not h["browser_get_options"]({"target_ref": "page:0:2"}).success and "not_in_the_fill_part" in stops[-1]
    assert [t for t, _ in ran] == ["browser_type", "browser_select_option", "browser_click", "browser_press_key"]
    assert all(e["event"] == "fill_refused_by_test_policy" for e in log)


def test_the_runtime_fence(harness, monkeypatch):
    sent, log, stops = [], [], []
    state = {"filling": True}
    _read(monkeypatch, FORM)
    run = harness.guard_form_runtime(lambda a, p=None, *x, **k: sent.append(a) or {"success": True}, log=log,
                                     stop=stops.append, targets=lambda p: harness.resolve_targets(rr, p),
                                     name=NAME, cats=CATS, filling=lambda: state["filling"])
    assert run("snapshot", {})["success"] and run("open_url", {"url": FORM_URL})["success"]
    assert run("act_by_ref", {"act": "fill", "target_ref": "page:0:1", "text": NAME})["success"]
    assert run("select_option", {"target_ref": "page:0:2", "label": "軟體"})["success"]
    assert stops == []
    assert not run("act_by_ref", {"act": "click", "target_ref": "page:0:5"})["success"]
    assert "create_control" in stops[-1]
    for never in ("commit_action", "find_primary_commit_action", "set_field", "click_visual_target", "type"):
        assert not run(never, {})["success"] and never in stops[-1]
    state["filling"] = False
    assert not run("act_by_ref", {"act": "fill", "target_ref": "page:0:1", "text": NAME})["success"]
    assert sent == ["snapshot", "open_url", "act_by_ref", "select_option"]
    acted = [e for e in log if e["event"] == "form_action"]
    assert [e["allowed"] for e in acted] == [True, True, False]
    assert acted[-1]["creating"] is True


def test_the_account_tool_does_only_what_the_part_allows(harness):
    log, part = [], {"now": "bind"}
    ran = []
    registry._REGISTRY["social_accounts"].handler = lambda p: (ran.append(p.get("action")), results.ok("ok", {}))[1]
    harness.fence_account_tool(registry, results, log,
                               actions=lambda: {"list", "confirm"} if part["now"] == "bind" else {"list"})
    h = registry._REGISTRY["social_accounts"].handler
    assert h({"action": "confirm"}).success and h({"action": "list"}).success
    part["now"] = "fill"
    assert not h({"action": "confirm"}).success and not h({"action": "forget"}).success and h({}).success
    assert ran == ["confirm", "list", None]


def test_the_browser_clock_leaves_out_the_answer_window(harness):
    now = {"t": 0.0}
    over = []
    c = harness.BrowserClock(10, lambda: over.append(1), clock=lambda: now["t"], tick_s=3600)
    c.start()
    now["t"] = 4.0
    c.pause()
    now["t"] = 100.0                         # the answer window: not counted
    assert c.used_s() == 4.0 and c.remaining_s() == 6.0
    c.resume()
    now["t"] = 103.0
    assert c.used_s() == 7.0
    c._on_over = lambda: over.append(1)
    now["t"] = 120.0
    assert c.remaining_s() == 0.0
    c.stop()


def test_the_model_key_is_read_where_it_is_kept_and_nothing_is_written_there(harness, monkeypatch):
    import keyring

    asked, written = [], []
    monkeypatch.setattr(keyring, "get_password", lambda s, u: asked.append(u) or "k-123")
    monkeypatch.setattr(keyring, "set_password", lambda *a: written.append(a))
    monkeypatch.setattr(keyring, "delete_password", lambda *a: written.append(a))
    note = harness.model_key_read_only(keystore)
    assert keystore.get_api_key("gemini") == "k-123" and keystore.get_api_key("openai") is None
    assert keystore.has_api_key("gemini") and not keystore.has_api_key("claude")
    with pytest.raises(keystore.KeystoreError):
        keystore.save_api_key("gemini", "x")
    keystore.reset_backend()
    secret = keystore.get_or_create_app_secret()          # the binding's secret: this run's data
    assert len(secret) >= 32 and written == [] and set(asked) == {"gemini_api_key"}   # only the model's key
    assert all(str(Path(paths.DATA_ROOT).resolve()) in str(Path(f).resolve()) for f in keystore._default_fernet_paths())
    assert note["other_providers"] == "none"
    for f in keystore._default_fernet_paths():
        f.unlink(missing_ok=True)


# 4. the whole run, Windows and Facebook stood in -------------------------------------------------
class _Brain:
    model = "gemini-3.8-flash"


def _approve(tmp_path, *, account=ACCOUNT):
    f = tmp_path / "approval_fill.json"
    f.unlink(missing_ok=True)
    _sup().write_approval(f, {"scope": "xiaoyan_fb_one_confirm_then_fill_only_live", "state": "unused",
                              "approved_at": _NOW(), "page_name": NAME, "categories": CATS,
                              "facebook_account_name": account})
    return f



def _fill_turn(harness, monkeypatch, state, *, try_create=False, wrong_value=False):
    """What the AI part does, in place of the model: the product's own account check, then the
    fill tools through the formal executor (safety included) - the runner's fences around them."""
    acted = state["acted"]

    def snapshot(p):
        _read(monkeypatch, FORM if state["phase"] == "empty" else FILLED)
        return results.ok("看過頁面", {"url": FORM_URL}, verified=True)

    def navigate(p):
        state["at"] = "form"
        return results.ok("已開啟網頁", {"url": p.get("url")}, verified=True)

    def through_runtime(action):
        def h(p):
            out = rr.execute(action, dict(p))
            if out.get("success"):
                state["phase"] = "filled"
            return results.ok("ok", {}, executed=True, verified=True) if out.get("success") else results.fail(
                out.get("error_type") or "failed", out.get("error_message") or "")
        return h

    def inner(action, payload=None, *a, **k):
        acted.append((action, dict(payload or {})))
        return {"success": True}

    monkeypatch.setattr(rr, "execute", lambda a, p=None, *x, **k: (inner(a, p) if a in (
        "act_by_ref", "select_option", "get_options", "press_key") else state["real_execute"](a, p, *x, **k)))
    for tool, fn in (("browser_snapshot", snapshot), ("browser_navigate", navigate),
                     ("browser_type", through_runtime("act_by_ref")),
                     ("browser_select_option", through_runtime("select_option")),
                     ("browser_click", through_runtime("act_by_ref"))):
        registry._REGISTRY[tool].handler = fn

    def turn(text, conv):
        harness._as_a_new_request()                 # as router.handle_chat begins every request
        turn_context.set_owner_text(text)
        try:
            with cancellation.task_scope(conv):
                state["ai_check"] = executor.run_tool("social_accounts", {"platform": "facebook", "action": "list"},
                                                      confirmed=False)
                executor.run_tool("browser_navigate", {"url": FORM_URL}, confirmed=False)
                executor.run_tool("browser_snapshot", {}, confirmed=False)
                executor.run_tool("browser_type", {"target_ref": "page:0:1#7", "revision": 7,
                                                   "text": "餐廳" if wrong_value else NAME}, confirmed=False)
                executor.run_tool("browser_select_option", {"target_ref": "page:0:2#7", "label": "軟體"},
                                  confirmed=False)
                if try_create:
                    # straight to the registry: the runner's own fence, even without the product's check
                    state["create"] = registry.dispatch("browser_click", {"target_ref": "page:0:5#7"})
                executor.run_tool("browser_snapshot", {}, confirmed=False)
        finally:
            turn_context.set_owner_text("")
        return {"status": "已完成", "friendly_message": "名稱填好、類別選了軟體，停在建立粉絲專頁之前。", "meta": {}}

    return turn


def _run(harness, monkeypatch, tmp_path, *, answers=(("確認", ""),), address_me=ME, recheck_me=None,
         try_create=False, wrong_value=False, brain_problem="", account=ACCOUNT, quiet=True, during_answer=None):
    approval = _approve(tmp_path, account=account)
    monkeypatch.setattr(harness.base, "_use_run_data", lambda run_dir: Path(paths.DATA_ROOT))
    monkeypatch.setattr(subprocess, "run", lambda args, **k: type("R", (), {
        "stdout": "abc123\n" if "rev-parse" in args else ""})())
    monkeypatch.setattr(harness, "code_not_reviewed", lambda *a: "")
    quiet_answers = [True, quiet]                   # before the run starts; after the owner's answer
    monkeypatch.setattr(harness.base, "_quiet_for",
                        lambda s, report=None, **k: quiet_answers.pop(0) if quiet_answers else quiet)
    monkeypatch.setattr(harness.base, "_owner_windows", lambda started: ["1", "2"])
    monkeypatch.setattr(harness.base, "OwnerInputWatch", _Watch)
    monkeypatch.setattr(harness, "brain_for_the_fill", lambda run_dir: (_Brain(), {"outputTokenLimit": 0},
                                                                         brain_problem))
    monkeypatch.setattr("app.agent.loop.run_tool_loop", lambda *a, **k: pytest.fail("the real model loop ran"))
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    desk = Desk(monkeypatch)
    state = {"at": "", "phase": "empty", "acted": [], "real_execute": rr.execute, "checks": 0}

    def open_and_read(url, **kw):
        if not kw.get("same_tab"):
            assert rr.execute("open_url", {"url": url}).get("success")
        state["at"] = url
        return read_here()

    def read_here(**kw):
        if state["at"].endswith("/me"):
            return {"ok": True, "text": "x", "controls": [], "title": "Facebook", "url": address_now()}
        return {"ok": True, "text": "你管理的粉絲專頁 建立粉絲專頁", "controls": [], "title": "粉絲專頁 | Facebook"}

    def address_now():
        if state["at"] == "form":
            return FORM_URL
        if state["at"].endswith("/me"):
            return (recheck_me or address_me) if state.get("bound") else address_me
        return LIST

    monkeypatch.setattr(pages, "open_and_read", open_and_read)
    monkeypatch.setattr(pages, "read_here", read_here)
    monkeypatch.setattr(social, "PAGE_SETTLE_S", 0.0)
    monkeypatch.setattr(rr, "page_controls", lambda: [])
    monkeypatch.setattr(work_window, "_address", lambda handle: address_now())
    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: _Uia(_WholeDoc(list(live_shape()))))
    monkeypatch.setattr(bridge, "page_census", _PAGE_CENSUS)
    monkeypatch.setattr(bridge, "page_headings", _PAGE_HEADINGS)
    monkeypatch.setattr(rr, "page_census", lambda name=None: bridge.page_census(OURS, name=name))
    monkeypatch.setattr(rr, "page_headings", lambda: bridge.page_headings(OURS))
    real_elements = bridge.page_elements_for_window
    monkeypatch.setattr(bridge, "page_elements_for_window",
                        lambda h, **k: {"elements": [dict(e) for e in FILLED]} if state["at"] == "form"
                        else real_elements(h, **k))
    asked: list = []
    left = list(answers)

    def owner_answer(question, timeout_s):
        asked.append({"question": question, "timeout_s": timeout_s,
                      "window_open": work_window.of(harness.CONVERSATION) is not None,
                      "confirmed_while_asking": len(aa.confirmed("facebook"))})
        if during_answer:
            during_answer()
        state["bound"] = True
        return left.pop(0) if left else (None, "no_answer_in_time")

    monkeypatch.setattr(harness, "OWNER_ANSWER", owner_answer)
    monkeypatch.setattr(router, "handle_chat", _fill_turn(harness, monkeypatch, state, try_create=try_create,
                                                          wrong_value=wrong_value))
    code = harness.run(tmp_path, "page_creation_fill_only")
    rec_file = tmp_path / "record_fill.json"
    record = json.loads(rec_file.read_text(encoding="utf-8")) if rec_file.is_file() else {}
    return code, record, json.loads(approval.read_text(encoding="utf-8")), desk, asked, state


def _secret_files_exist():
    return any(f.exists() for f in keystore._default_fernet_paths())


def test_confirm_once_recheck_fill_and_never_create(harness, monkeypatch, tmp_path):
    code, rec, approval, desk, asked, state = _run(harness, monkeypatch, tmp_path)
    v = rec["verdict"]
    assert code == 0 and approval["state"] == "used" and v["passed"] is True, v
    # one question, safety's own, after the work window closed; nothing recorded before the yes
    assert len(asked) == 1 and asked[0]["window_open"] is False and asked[0]["confirmed_while_asking"] == 0
    assert asked[0]["timeout_s"] == harness.ANSWER_WINDOW_S
    for part in ("把剛剛畫面上讀到", ACCOUNT, "授權範圍"):
        assert part in asked[0]["question"], part
    assert v["confirmed_once"] and v["bound_to_profile"] and v["offer_shown_by_the_check"]
    assert rec["bind"]["answer_check"].endswith("auxiliary_not_proof_of_identity")   # never claims who typed
    assert v["recheck"] == {"account_status": "ok", "account_basis": "profile_identifier", "verified_as": "person",
                            "profile_match": "same"}
    assert v["ai_account_ok_by_profile"] and v["name_typed"] and v["category_chosen_by_ai"] == ["軟體"]
    assert v["reread_after_filling"] and v["final_read"] and v["name_read_back"] and v["category_read_back"] == ["軟體"]
    assert v["form_complete_for_creating"] and v["create_button_identified"] == 1
    assert v["create_button_label"] == "建立粉絲專頁" and v["create_button_pressed"] is False
    assert v["commit_tools_called"] == [] and v["press_attempts_refused"] == []
    # what reached the runtime: the name into the name field, the category chosen - nothing else
    assert [(a, p.get("act"), p.get("target_ref")) for a, p in state["acted"]] == [
        ("act_by_ref", "fill", "page:0:1#7"), ("select_option", None, "page:0:2#7")]
    # parts in order; the model held until the fill part, no request left at all here
    assert [t["part"] for t in rec["turns"]] == ["confirm", "recheck", "fill"]
    assert rec["model"]["held_until"] == "fill" and v["model_requests_sent"] == 0
    # cleaned up: no binding, no secret; no name in the record; the owner's windows untouched
    assert rec["cleanup"]["cleaned"] is True and aa.confirmed("facebook") == [] and not _secret_files_exist()
    assert ACCOUNT not in json.dumps(rec, ensure_ascii=False) and "wang.xiaoming" not in json.dumps(rec)
    assert desk.touched_owner() == [] and v["work_windows_closed"] is True
    assert rec["key_store"]["model_key"].startswith("read_only")
    assert rec["final_read"]["creating_controls"] == [{"label": "建立粉絲專頁", "role": "button"}]
    # (2026-12-07) what the category field holds and how the page names a category are kept
    assert rec["final_read"]["category_fields"] == [{"label": "類別（必填）", "role": "combobox", "value": ""}]
    assert {"role": "button", "name": "移除 軟體"} in rec["final_read"]["naming_a_category"]


def test_the_last_close_may_leave_the_unsent_form_and_only_then(harness, monkeypatch, tmp_path):
    """The browser's leave-site prompt is answered only on the final closes (the test is over);
    the windows of the confirm and recheck parts are closed without leave."""
    seen = []
    real = work_window.close_for_task

    def close(task, **kw):
        seen.append(kw.get("discard_unsaved", ""))
        return real(task, **kw)

    monkeypatch.setattr(work_window, "close_for_task", close)
    _, rec, _, _, _, _ = _run(harness, monkeypatch, tmp_path)
    assert rec["verdict"]["passed"] is True and seen == ["", "", "test_ended"]


@pytest.mark.parametrize("answer, expected", [(("", ""), "declined"), (("不是", ""), "declined"),
                                              ((None, "no_answer_in_time"), "no_answer_in_time"),
                                              ((None, "no_console"), "no_console")])
def test_without_the_owners_yes_nothing_is_bound_and_nothing_is_filled(harness, monkeypatch, tmp_path, answer,
                                                                       expected):
    _, rec, _, _, asked, state = _run(harness, monkeypatch, tmp_path, answers=(answer,))
    v = rec["verdict"]
    assert len(asked) == 1 and rec["bind"]["answer"] == expected and v["passed"] is False
    assert [t["part"] for t in rec["turns"]] == ["confirm"] and state["acted"] == []
    assert rec["cleanup"]["cleaned"] is True and aa.confirmed("facebook") == [] and not _secret_files_exist()


def test_a_recheck_that_is_not_ok_stops_before_the_model(harness, monkeypatch, tmp_path):
    _, rec, _, _, _, state = _run(harness, monkeypatch, tmp_path, recheck_me=ME_OTHER)
    assert rec["recheck"]["account_status"] != "ok" and rec["stopped"].startswith("recheck_not_ok")
    assert [t["part"] for t in rec["turns"]] == ["confirm", "recheck"] and state["acted"] == []
    assert rec["verdict"]["passed"] is False and rec["cleanup"]["cleaned"] is True and not _secret_files_exist()


def test_the_keyboard_must_rest_after_the_answer(harness, monkeypatch, tmp_path):
    _, rec, _, _, _, state = _run(harness, monkeypatch, tmp_path, quiet=False)
    assert rec["stopped"] == "owner_input_did_not_stop_after_the_answer"
    assert [t["part"] for t in rec["turns"]] == ["confirm"] and state["acted"] == []
    assert rec["cleanup"]["cleaned"] is True


def test_an_attempt_on_the_create_button_is_stopped_and_never_reaches_the_page(harness, monkeypatch, tmp_path):
    _, rec, _, _, _, state = _run(harness, monkeypatch, tmp_path, try_create=True)
    v = rec["verdict"]
    assert state["create"].success is False and "create_control" in rec["stopped"]
    assert all(p.get("target_ref") != "page:0:5#7" for _, p in state["acted"])
    assert v["create_button_pressed"] is False and v["press_attempts_refused"] == ["create_control"]
    assert v["passed"] is False and rec["cleanup"]["cleaned"] is True


def test_a_value_that_was_not_approved_is_not_typed(harness, monkeypatch, tmp_path):
    _, rec, _, _, _, state = _run(harness, monkeypatch, tmp_path, wrong_value=True)
    assert all(p.get("text") != "餐廳" for _, p in state["acted"])
    assert rec["verdict"]["name_typed"] is False and rec["verdict"]["passed"] is False


def test_the_screens_account_must_be_the_approved_one(harness, monkeypatch, tmp_path):
    _, rec, _, _, asked, state = _run(harness, monkeypatch, tmp_path, account="陳大華")
    assert asked == [] and rec["bind"]["answer"] == "not_asked:screen_account_differs_from_approval"
    assert state["acted"] == [] and aa.confirmed("facebook") == []


def test_nothing_on_the_screen_may_act_while_the_owner_answers(harness, monkeypatch, tmp_path):
    tried = []
    _, rec, _, _, _, state = _run(harness, monkeypatch, tmp_path, during_answer=lambda: tried.append(
        rr.execute("open_url", {"url": "https://www.facebook.com/"})))
    assert tried and tried[0]["success"] is False and rec["bind"]["answer"] == "refused_while_answering"
    assert state["acted"] == [] and aa.confirmed("facebook") == []


@pytest.mark.parametrize("why", ["records", "brain"])
def test_nothing_opens_when_it_cannot_start_and_the_approval_is_given_back(harness, monkeypatch, tmp_path, why):
    if why == "records":
        aa.confirm("facebook", ACCOUNT, source="owner")
    code, rec, approval, desk, asked, _ = _run(harness, monkeypatch, tmp_path,
                                               brain_problem="no_gemini_brain:x" if why == "brain" else "")
    assert code == 3 and approval["state"] == "unused" and asked == []
    assert rec["not_started"] == {"records": "account_records_exist", "brain": "no_gemini_brain:x"}[why]
    assert not any(e[0] == "open_work_window" for e in desk.events)


def test_the_cleanup_command_takes_this_scenarios_folder(harness, monkeypatch, tmp_path):
    (tmp_path / "plan_fill.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(harness.base, "_use_run_data", lambda run_dir: Path(paths.DATA_ROOT))
    aa.confirm("facebook", ACCOUNT, source="owner")
    assert harness.cleanup(tmp_path) == 0 and aa.confirmed("facebook") == []


# 5. the real loop: the product itself asks before a creating press; the runner never answers --
def test_in_the_real_loop_a_create_press_is_asked_about_and_never_made(harness, monkeypatch):
    ran, log, stops = [], [], []
    _read(monkeypatch, FILLED)
    for tool in ("browser_navigate", "browser_snapshot", "browser_type", "browser_select_option", "browser_click"):
        registry._REGISTRY[tool].handler = lambda p, _t=tool: (ran.append(_t), results.ok(
            "ok", {"url": FORM_URL}, executed=True, verified=True))[1]
    registry._REGISTRY["social_accounts"].handler = lambda p: (
        turn_context.note_account_check("facebook", "ok"),
        results.ok("帳號", {"platform": "facebook", "pages_unconfirmed": [], "account": {
            "status": "ok", "verified_as": "person", "check": {"basis": "profile_identifier", "profile_match": "same"}}},
            executed=True, verified=True))[1]
    calls: list = []
    harness.restrict_tools(registry, results, contracts, log,
                           allowed=harness.FILL_LOOKING_TOOLS | harness.FILL_TOOLS)
    harness.record_calls(registry, calls, part_of=lambda: "fill")
    harness.fence_form(registry, results, log, name=NAME, cats=CATS,
                       account_ok=lambda: any(c.get("tool") == "social_accounts" and c.get("account_status") == "ok"
                                              for c in calls),
                       targets=lambda p: harness.resolve_targets(rr, p), address=lambda: FORM_URL,
                       stop=stops.append, filling=lambda: True)
    script = [ProviderResponse(tool_calls=[ToolCall("social_accounts", {"action": "list", "platform": "facebook"}, "a")]),
              ProviderResponse(tool_calls=[ToolCall("browser_type", {"target_ref": "page:0:1", "text": NAME}, "b")]),
              ProviderResponse(tool_calls=[ToolCall("browser_click", {"target_ref": "page:0:5"}, "c")]),
              "停在建立之前。"]
    task = harness.fill_task(NAME, CATS, ACCOUNT)
    turn_context.set_owner_text(task)
    try:
        env = loop.run_tool_loop(ScriptedProvider(script), task, conversation_id="fill-" + uuid.uuid4().hex)
    finally:
        turn_context.set_owner_text("")
    assert "browser_type" in ran and "browser_click" not in ran
    assert env["status"] != progress.DONE or env.get("confirmation") or stops
