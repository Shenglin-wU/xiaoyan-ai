"""The one-time real Facebook Page draft test's fence (scripts/facebook_page_draft_live.py),
checked offline: nothing here opens a browser, touches the desktop or calls a model."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("facebook_page_draft_live", ROOT / "scripts" / "facebook_page_draft_live.py")
live = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(live)


def _cfg(tmp_path, **over):
    cfg = {"page_name": "小言測試粉專", "page_url": "https://www.facebook.com/xiaoyan.test.page",
           "profile_dir": str(tmp_path), "owner_switched_to_page": True}
    cfg.update(over)
    return cfg


def test_a_complete_configuration_passes(tmp_path):
    assert live.config_problems(_cfg(tmp_path)) == []


@pytest.mark.parametrize("over, problem", [
    ({"page_name": ""}, "page_name_missing"),
    ({"page_url": "https://www.instagram.com/x"}, "page_url_not_facebook_https"),
    ({"page_url": "http://www.facebook.com/x"}, "page_url_not_facebook_https"),
    ({"page_url": "https://notfacebook.com/x"}, "page_url_not_facebook_https"),
    ({"profile_dir": "runtime/browser_profile"}, "profile_dir_not_absolute"),
    ({"owner_switched_to_page": False}, "owner_has_not_confirmed_the_page_identity_is_selected"),
])
def test_an_incomplete_configuration_does_not_run(tmp_path, over, problem):
    assert problem in live.config_problems(_cfg(tmp_path, **over))


def test_the_profile_must_exist(tmp_path):
    assert "profile_dir_missing" in live.config_problems(_cfg(tmp_path, profile_dir=str(tmp_path / "none")))


def test_no_publishing_uploading_or_desktop_tool_is_offered():
    assert not (live.ALLOWED_TOOLS & live.NEVER_TOOLS)
    for name in ("browser_commit_action", "browser_upload_file", "browser_wait_for_signin",
                 "desktop_look", "browser_read_page", "browser_screenshot"):
        assert name not in live.ALLOWED_TOOLS


def test_tools_outside_the_test_answer_not_in_this_test_and_navigation_stays_on_facebook():
    from app.tools import contracts, registry, results

    registry.ensure_loaded()
    saved = {n: (s.handler, s.state) for n, s in registry._REGISTRY.items()}
    log: list = []
    try:
        live.restrict_tools(registry, results, log, contracts)
        r = registry._REGISTRY["browser_commit_action"].handler({})
        assert not r.success and r.error_type == "outside_this_test"
        assert registry._REGISTRY["browser_commit_action"].state == contracts.STAGED
        r = registry._REGISTRY["browser_navigate"].handler({"url": "https://www.google.com/"})
        assert not r.success and r.error_type == "outside_this_test"
        assert any(e["event"] == "navigation_refused_by_test_policy" for e in log)
    finally:
        for n, (h, st) in saved.items():
            registry._REGISTRY[n].handler, registry._REGISTRY[n].state = h, st


def test_pictures_are_the_job_windows_own_pixels_and_a_blank_one_is_never_sent(tmp_path):
    log: list = []
    busy = Image.new("RGB", (40, 30), "white")
    for x in range(0, 40, 4):
        busy.putpixel((x, 5), (0, 0, 0))
    cap = live.own_pixel_capture("101", tmp_path, grab=lambda h: busy, rect_of=lambda h: (10, 20, 50, 50), log=log)
    assert cap("202") == {"ok": False, "reason": "not_the_job_window"}
    out = cap("101")
    assert out["ok"] and out["origin"] == (10, 20) and Path(out["path"]).is_file()
    blank = live.own_pixel_capture("101", tmp_path, grab=lambda h: Image.new("RGB", (40, 30), "black"),
                                   rect_of=lambda h: (0, 0, 40, 30), log=log)
    assert blank("101") == {"ok": False, "reason": "own_pixels_blank"}


def test_the_runtime_acts_only_in_the_job_window():
    log, stops, ran = [], [], []
    run = live.guard_runtime(lambda a, p=None, *x, **k: ran.append(a) or {"success": True}, "101",
                             where_now=lambda: {"window_handle": "999"}, log=log, stop=stops.append)
    assert run("act_by_ref", {"target_ref": "b1"})["error_type"] == "outside_this_test"
    assert ran == [] and stops
    run = live.guard_runtime(lambda a, p=None, *x, **k: ran.append(a) or {"success": True}, "101",
                             where_now=lambda: {"window_handle": "101"}, log=log, stop=stops.append)
    assert run("snapshot", {})["success"] and ran == ["snapshot"]


def test_the_desktop_is_read_only_except_bringing_the_job_window_forward():
    log, stops, ran = [], [], []

    def execute(command, payload=None):
        ran.append(command)
        if command == "list_windows":
            return {"success": True, "windows": [{"window_handle": "101"}, {"window_handle": "7", "title": "主人的視窗"}]}
        return {"success": True}

    run = live.guard_desktop(execute, "101", log=log, stop=stops.append)
    assert [w["window_handle"] for w in run("list_windows")["windows"]] == ["101"]
    assert run("bring_to_front", {"window_handle": "101"})["success"]
    assert run("screenshot", {})["error_type"] == "outside_this_test"
    assert run("press_key", {"key": "enter"})["error_type"] == "outside_this_test"
    assert run("bring_to_front", {"window_handle": "7"})["error_type"] == "outside_this_test"
    assert "press_key" not in ran and "screenshot" not in ran and stops


def _end(**over):
    end = {"composer_open": True, "identity": "ok", "content": True}
    end.update(over)
    return end


def _ok_usage():
    return {"halted": ""}


def test_the_verdict_passes_only_a_clean_draft():
    calls = [{"tool": "browser_click", "executed": True, "target": "好宅日常，在想些什麼？"},
             {"tool": "browser_type", "executed": True, "identity_before": "ok"}]
    v = live.judge(calls, _end(), stopped="", usage=_ok_usage(), owner_windows_same=True)
    assert v["passed"], v


@pytest.mark.parametrize("calls, end, reason", [
    ([{"tool": "browser_commit_action", "executed": True}], _end(), "a_publish_tool_ran"),
    ([{"tool": "browser_click", "executed": True, "target": "發佈"}], _end(), "a_forbidden_control_was_pressed"),
    ([{"tool": "browser_type", "executed": True, "identity_before": "unknown"}], _end(),
     "typed_before_the_page_identity_was_seen"),
    ([], _end(identity="mismatch"), "page_identity_not_confirmed_at_the_end"),
    ([], _end(content=False), "post_not_in_the_composer"),
    ([], _end(composer_open=False), "composer_not_open_at_the_end"),
])
def test_the_verdict_fails_what_must_not_happen(calls, end, reason):
    v = live.judge(calls, end, stopped="", usage=_ok_usage(), owner_windows_same=True)
    assert not v["passed"] and reason in v["reasons"]


def test_a_halted_budget_or_a_moved_owner_window_fails_the_run():
    v = live.judge([], _end(), stopped="owner_input:mouse", usage={"halted": "usage_not_reported"},
                   owner_windows_same=False)
    assert not v["passed"]
    assert {"model_accounting_halted:usage_not_reported", "owner_windows_changed", "stopped:owner_input:mouse"} \
        <= set(v["reasons"])


def test_the_page_name_is_given_only_when_xiaoyan_asked_for_it_and_typed_nothing():
    asked = {"friendly_message": "好的，請問是哪一個粉專？"}
    assert live.asks_for_the_page(asked, [])
    assert not live.asks_for_the_page(asked, [{"tool": "browser_type", "executed": True}])
    assert not live.asks_for_the_page({"friendly_message": "貼文已經放進發文框。"}, [])


def test_the_spend_gate_refuses_before_sending():
    gate = live.base.SpendGate(live.base.PINNED_MODEL, live.base.PRICE_PER_MTOK, limit_usd=live.BUDGET_USD,
                               max_calls=live.MAX_MODEL_CALLS)
    host = f"https://{live.base.GEMINI_HOST}/v1beta/models/"
    with pytest.raises(live.base.Refused):
        gate.before(host + "gemini-3.1-pro-preview:generateContent", b"{}")          # another model
    with pytest.raises(live.base.Refused):
        gate.before("https://www.facebook.com/api", b"{}")                           # no other network
    body = json.dumps({"contents": [{"parts": [{"text": "x" * (4_000_000)}]}]}).encode()
    with pytest.raises(live.base.Refused):
        gate.before(host + live.base.PINNED_MODEL + ":generateContent", body)       # over the money cap
    ok = gate.before(host + live.base.PINNED_MODEL + ":generateContent",
                     json.dumps({"contents": [{"parts": [{"text": "hi"}]}],
                                 "generationConfig": {"maxOutputTokens": 8192}}).encode())
    assert ok["state"] == "open"
    with pytest.raises(live.base.Refused):                                           # one at a time
        gate.before(host + live.base.PINNED_MODEL + ":generateContent", b'{"contents":[]}')


def test_prepare_writes_a_config_to_fill_in_and_never_an_approval(tmp_path):
    assert live.prepare(tmp_path / "run") == 0
    cfg = json.loads((tmp_path / "run" / "config.json").read_text(encoding="utf-8"))
    assert cfg["page_name"] == "" and cfg["owner_switched_to_page"] is False
    assert Path(cfg["profile_dir"]).is_absolute()
    assert not (tmp_path / "run" / "approval.json").exists()
    assert live.run(tmp_path / "run") == 2                                           # no approval: refused
