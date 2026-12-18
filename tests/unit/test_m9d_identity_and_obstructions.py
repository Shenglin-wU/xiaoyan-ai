"""M9-D follow-up (owner 2026-11-17), offline:

1. An avatar alone is not evidence enough for a post nobody watches. Without a strong sign
   on screen (「以…身分發佈」, 「目前身分：」, the composer's 「在想些什麼，○○？」) the post
   stops before anything is entered and asks the owner - unless the owner presses publish
   (and is told the account was only seen by its avatar) or recently confirmed the account
   (a dated grant, withdrawn by itself the moment the screen names another account).
2. Something on top of a control is found by hit-testing the control's place on screen,
   not by a 「not now」 button or a dialog role: a box with no role and no buttons, an
   invisible layer, words drawn in a canvas. Nothing is clicked through or dismissed."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_m9d_complex_interfaces as m9d  # noqa: E402
import test_visible_publisher as base  # noqa: E402
from test_m9d_complex_interfaces import screen  # noqa: E402,F401 - fixture
from test_visible_publisher import on_screen  # noqa: E402,F401 - fixture

from app.assignments import engine, permissions, store  # noqa: E402
from app.browser import runtime_router, windows_uia_bridge  # noqa: E402
from app.social import recognize, visible_publisher as vp  # noqa: E402

IG, IG_DEST, POST, PAGE, DEST = m9d.IG, m9d.IG_DEST, m9d.POST, m9d.PAGE, m9d.DEST


# ── 1. identity ──────────────────────────────────────────────────────────────────
def test_an_avatar_alone_stops_an_unattended_post_before_anything_is_entered(screen, tmp_path):
    s = screen(m9d.Complex(flow="instagram", identity=IG, avatar=IG))
    out = vp.publish(destination=IG_DEST, text=POST, media=[m9d._media(tmp_path)])
    assert out["status"] == vp.NEEDS_OWNER and out["stage"] == "identity_unconfirmed" and out["handoff"]
    assert out["pause"] == ""                       # not an account problem: nothing is paused
    assert "大頭貼" in out["message"] and "確認" in out["message"]
    assert not {"browser_type", "browser_upload_file", "browser_commit_action"} & set(s.calls) and s.posts == []
    assert out["identity"] == {"strength": "avatar_only", "confirmed_by_owner": False}


def test_a_strong_sign_needs_no_confirmation(screen):
    s = screen(m9d.Complex(identity=PAGE))           # the composer says 「以「…」身分發佈」
    out = vp.publish(destination=DEST, text=POST)
    assert out["status"] == vp.PUBLISHED and s.posts == [POST]


def test_the_owners_recent_confirmation_lets_the_avatar_stand_for_the_account(screen, tmp_path):
    s = screen(m9d.Complex(flow="instagram", identity=IG, avatar=IG))
    out = vp.publish(destination=IG_DEST, text=POST, media=[m9d._media(tmp_path)], identity_confirmed=True)
    assert out["status"] == vp.PUBLISHED and s.posts == [POST]


def test_a_confirmation_never_outweighs_another_account_on_screen(screen, tmp_path):
    other = "someone.else（虛構）"
    s = screen(m9d.Complex(flow="instagram", identity=other, avatar=other))
    out = vp.publish(destination=IG_DEST, text=POST, media=[m9d._media(tmp_path)], identity_confirmed=True)
    assert out["status"] == vp.BLOCKED and s.posts == []
    assert "browser_upload_file" not in s.calls
    # Only another person's avatar: blocked, but it is not proof of another account, so the
    # owner's confirmation is not withdrawn (avatars only confirm, owner 2026-11-18).
    assert not out.get("identity_contradicted")


def test_when_the_owner_presses_an_avatar_is_enough_to_fill_but_the_doubt_is_said():
    state = {"typed": False, "media_left": [], "attached": [], "choices_left": {}, "identity_ok": False,
             "switched": 0, "checked_already": False, "opened_entry": 1, "nexts": 0, "snippet": "x",
             "menu_chosen": 0, "identity_strong": False, "identity_weak": False, "weak_identity_enough": True,
             "identity_confirmed": False}
    els = [{"ref": "av", "role": "link", "name": f"{IG}的大頭貼照", "bounds": [0, 0, 5, 5]},
           {"ref": "b", "role": "edit", "name": "撰寫說明文字…", "bounds": [10, 10, 90, 40]}]
    action = vp._next_action(state, els, "", vp.WORKFLOWS["instagram"], IG)
    assert action["do"] == "type"
    assert vp._identity_summary(state)["strength"] == "avatar_only"
    state["weak_identity_enough"] = False
    state["identity_weak"] = False
    assert vp._next_action(state, els, "", vp.WORKFLOWS["instagram"], IG)["stage"] == "identity_unconfirmed"


def test_the_recognizer_says_an_avatar_is_not_enough_for_an_unattended_post():
    weak = recognize.recognize({"url": "http://127.0.0.1:9/d/ig", "elements": [
        {"role": "link", "name": f"{IG}的大頭貼照"}]}, {"platform": "instagram", "identity": IG})
    strong = recognize.recognize({"url": "http://127.0.0.1:9/d/fb", "text": f"目前身分：{PAGE}"},
                                 {"platform": "facebook", "identity": PAGE})
    assert weak["identity"]["enough_for_unattended_post"] is False
    assert strong["identity"]["enough_for_unattended_post"] is True


def test_an_identity_confirmation_is_the_owners_dated_and_expires():
    a = base._assignment()
    permissions.grant(a["id"], "identity", IG, source="owner")
    assert permissions.identity_confirmed(a["id"], IG, real_platform=True)
    assert not permissions.identity_confirmed(a["id"], "someone.else", real_platform=True)
    later = time.time() + (permissions.IDENTITY_CONFIRM_DAYS + 1) * 86400
    assert not permissions.identity_confirmed(a["id"], IG, now=later)
    b = base._assignment()
    permissions.grant(b["id"], "identity", IG, source="simulation")
    assert permissions.identity_confirmed(b["id"], IG) and not permissions.identity_confirmed(b["id"], IG,
                                                                                              real_platform=True)


def test_another_account_on_screen_withdraws_the_owners_confirmation(on_screen, monkeypatch):
    calls, _, answer = on_screen
    a = base._assignment()
    who = str(a["spec"]["destination"]["name"])
    permissions.grant(a["id"], "identity", who, source="owner")
    seen = {}
    real = vp.publish

    def record(**kw):
        seen["confirmed"] = kw.get("identity_confirmed")
        return real(**kw)

    monkeypatch.setattr(vp, "publish", record)
    answer.update(status=vp.BLOCKED, message="登入的帳號看起來是「別人」", stage="identity", identity_contradicted=True)
    base._ready(a)
    engine.tick(base._day(9, 1))
    assert seen["confirmed"] is True
    assert not permissions.identity_confirmed(a["id"], who)
    g = [x for x in permissions._load(a["id"])["grants"] if x["kind"] == "identity"][0]
    assert g["revoked_by"] == "automatic"


def test_an_unconfirmed_identity_is_held_for_the_owner_without_pausing_the_platform(on_screen):
    from app.social import account_guard

    calls, _, answer = on_screen
    answer.update(status=vp.NEEDS_OWNER, message="畫面上只看得到大頭貼", stage="identity_unconfirmed", pause="",
                  handoff=True)
    a = base._assignment()
    d = base._ready(a)
    engine.tick(base._day(9, 1))
    d = store.get_draft(d["id"])
    assert d["status"] == engine.HELD and d["screen"]["stage"] == "identity_unconfirmed"
    assert not account_guard.paused("facebook")


# ── 2. what lies on top ──────────────────────────────────────────────────────────
BUTTON = [300, 400, 380, 430]


def test_the_hit_test_verdict():
    target = {"name": "發佈", "bounds": BUTTON}
    on_it = [{"name": "", "bounds": [310, 405, 370, 425]}, {"name": "發佈", "bounds": BUTTON},
             {"name": "建立貼文", "bounds": [100, 100, 700, 600]}]
    assert windows_uia_bridge.top_verdict(target["bounds"], "發佈", on_it)["state"] == "clear"
    popup = [{"name": "", "bounds": [150, 300, 650, 600]}, {"name": "系統公告", "bounds": [150, 300, 650, 600]},
             {"name": "好宅日常 - 小言測試社群", "bounds": [0, 0, 1200, 900]}]
    v = windows_uia_bridge.top_verdict(target["bounds"], "發佈", popup)
    assert v["state"] == "covered" and v["by"]["name"] == "系統公告"
    page = [{"name": "好宅日常 - 小言測試社群", "bounds": [0, 0, 1200, 900]}]
    assert windows_uia_bridge.top_verdict(target["bounds"], "發佈", page)["state"] == "covered"
    # another control of the same name elsewhere is not the target
    twin = [{"name": "發佈", "bounds": [300, 500, 380, 530]}]
    assert windows_uia_bridge.top_verdict(target["bounds"], "發佈", twin)["state"] == "covered"
    assert windows_uia_bridge.top_verdict(target["bounds"], "發佈", [])["state"] == "unknown"


@pytest.fixture()
def ours(monkeypatch):
    monkeypatch.setattr(vp._Run, "_alive", lambda self: True)
    monkeypatch.setattr(runtime_router, "_window_we_work_in", lambda: {"window_handle": "7"})
    monkeypatch.setattr(vp._Run, "screen", lambda self, name: "")
    words = {"value": ""}
    monkeypatch.setattr(vp, "_read_area", lambda run, bounds: words["value"])
    monkeypatch.setattr(vp, "_covers_whole_page", lambda by, window: bool(by.get("page")))
    return words


def _hit(monkeypatch, decide):
    seen = []

    def fn(window, target):
        seen.append(str(target.get("name") or ""))
        return decide(str(target.get("name") or ""))

    monkeypatch.setitem(vp.HIT_TEST, "fn", fn)
    return seen


def test_a_box_with_no_role_and_no_buttons_over_the_composer_stops_before_typing(screen, ours, monkeypatch):
    s = screen(m9d.Complex(identity=PAGE))
    ours["value"] = "系統公告：服務更新中，部分功能暫時無法使用。"
    _hit(monkeypatch, lambda name: {"state": "covered", "by": {"name": "", "bounds": [150, 100, 650, 600]}}
         if name == "在想些什麼？" and s.stage >= 1 else {"state": "clear"})
    out = vp.publish(destination=DEST, text=POST, window="7")
    assert out["status"] == vp.BLOCKED and out["stage"] == "obstructed", out["message"]
    assert "系統公告" in out["message"] and "沒有點它" in out["message"]
    assert "browser_type" not in s.calls and "browser_commit_action" not in s.calls and s.posts == []


def test_an_invisible_layer_is_named_as_such(screen, ours, monkeypatch):
    s = screen(m9d.Complex(identity=PAGE))
    _hit(monkeypatch, lambda name: {"state": "covered", "by": {"name": "好宅日常 - 小言測試社群", "page": True,
                                                               "bounds": [0, 0, 1200, 900]}}
         if s.stage >= 1 else {"state": "clear"})
    out = vp.publish(destination=DEST, text=POST, window="7")
    assert out["status"] == vp.BLOCKED and "看不出內容" in out["message"] and "小言測試社群" not in out["message"]


def test_something_over_only_the_publish_button_stops_before_the_press(screen, ours, monkeypatch):
    s = screen(m9d.Complex(identity=PAGE))
    ours["value"] = "限時優惠 立即升級"
    pressed = []
    _hit(monkeypatch, lambda name: {"state": "covered", "by": {"name": "", "bounds": [0, 0, 9, 9]}}
         if name == "發佈" else {"state": "clear"})
    out = vp.publish(destination=DEST, text=POST, window="7", before_press=lambda: pressed.append(1))
    assert out["status"] == vp.BLOCKED and "限時優惠" in out["message"]
    assert pressed == [] and "browser_commit_action" not in s.calls and s.posts == []


def test_the_publish_press_needs_a_known_clear_spot_other_steps_do_not(screen, ours, monkeypatch):
    s = screen(m9d.Complex(identity=PAGE))
    _hit(monkeypatch, lambda name: {"state": "unknown", "reason": "other_window_on_top"})
    out = vp.publish(destination=DEST, text=POST, window="7")
    assert out["status"] == vp.BLOCKED and "另一個程式的視窗" in out["message"]
    assert "browser_type" in s.calls and "browser_commit_action" not in s.calls


def test_a_clear_screen_is_checked_at_every_press_and_publishes(screen, ours, monkeypatch):
    s = screen(m9d.Complex(identity=PAGE))
    checked = _hit(monkeypatch, lambda name: {"state": "clear"})
    out = vp.publish(destination=DEST, text=POST, window="7")
    assert out["status"] == vp.PUBLISHED and s.posts == [POST]
    assert "發佈" in checked and "在想些什麼？" in checked


def test_words_the_page_itself_can_read_are_not_taken_for_the_covers(screen, ours, monkeypatch):
    # Seen through an invisible layer: the composer's own words are on screen, but they
    # are the page's readable text, not what lies on top.
    s = screen(m9d.Complex(identity=PAGE))
    ours["value"] = "發佈"
    _hit(monkeypatch, lambda name: {"state": "covered", "by": {"name": "", "bounds": [0, 0, 9, 9]}}
         if name == "發佈" else {"state": "clear"})
    out = vp.publish(destination=DEST, text=POST, window="7")
    assert out["status"] == vp.BLOCKED and "看不出內容" in out["message"]


def _run_with(els, page_text=""):
    run = vp._Run(None, "t", window="7")
    run.els, run.page_text = els, page_text
    return run


def test_the_covers_words_are_page_text_that_is_itself_on_top(ours, monkeypatch):
    target = {"name": "在想些什麼？", "role": "edit", "bounds": [680, 207, 1236, 320]}
    els = [target,
           {"role": "text", "name": "小言測試社群（本機模擬網站）", "bounds": [580, 107, 916, 128]},   # far: not it
           {"role": "text", "name": "以「王小明」身分發佈", "bounds": [680, 165, 968, 186]},        # under the cover
           {"role": "text", "name": "系統公告：服務更新中", "bounds": [640, 153, 1124, 183]}]      # on top
    _hit(monkeypatch, lambda name: {"state": "clear" if name.startswith("系統公告") else "covered"})
    assert vp._words_on_top(_run_with(els), target) == "系統公告：服務更新中"


def test_words_drawn_in_a_picture_are_read_by_ocr(ours, monkeypatch):
    target = {"name": "發佈", "role": "button", "bounds": [680, 331, 738, 364]}
    _hit(monkeypatch, lambda name: {"state": "covered"})
    ours["value"] = "分享對象：公開\n限時優惠 立即升級"           # the first line is the page's own
    run = _run_with([target], page_text="分享對象：公開\n發佈")
    assert vp._words_on_top(run, target) == "限時優惠 立即升級"


def test_a_control_that_moved_is_used_where_it_is_now_not_called_covered(ours, monkeypatch):
    old = {"ref": "b1", "role": "edit", "name": "有什麼新鮮事？", "bounds": [680, 165, 1236, 278]}
    new = {"ref": "b9", "role": "edit", "name": "有什麼新鮮事？", "bounds": [680, 240, 1236, 353]}
    _hit_by_bounds = {tuple(old["bounds"]): {"state": "covered", "by": {"name": "以「x」身分發佈"}},
                      tuple(new["bounds"]): {"state": "clear"}}
    monkeypatch.setitem(vp.HIT_TEST, "fn", lambda window, t: _hit_by_bounds[tuple(t["bounds"])])
    monkeypatch.setattr(vp, "_same_control_now", lambda run, step, t: {"target": new, "snap": "fresh"})
    run = _run_with([old])
    assert vp._check_reachable(run, "type_post", old) == {"target": new, "snap": "fresh"}
    assert any(s.get("step") == "moved_not_covered" for s in run.steps)
    # still in the same place: it really is covered
    monkeypatch.setattr(vp, "_same_control_now", lambda run, step, t: None)
    with pytest.raises(vp.Obstructed):
        vp._check_reachable(_run_with([old]), "type_post", old)


def test_a_web_dialog_that_reaches_uia_as_a_window_is_seen_as_one():
    state = {"typed": False, "media_left": [], "attached": [], "choices_left": {}, "identity_ok": False,
             "switched": 0, "checked_already": False, "opened_entry": 1, "nexts": 0, "snippet": "x",
             "menu_chosen": 0, "identity_strong": False, "identity_weak": False, "weak_identity_enough": False,
             "identity_confirmed": False}
    els = [{"ref": "w", "role": "window", "name": "建立貼文", "bounds": [100, 100, 700, 600]},
           {"ref": "p", "role": "window", "name": "試用新的專業模式", "bounds": [150, 150, 650, 400]},
           {"ref": "b", "role": "edit", "name": "在想些什麼？", "bounds": [120, 200, 680, 300]}]
    action = vp._next_action(state, els, f"以「{PAGE}」身分發佈", vp.WORKFLOWS["facebook"], PAGE)
    assert action["do"] == "stop" and action["stage"] == "dialog" and "試用新的專業模式" in action["why"]
    assert vp._dialog_box(els[:1] + els[2:]) == [100, 100, 700, 600]
