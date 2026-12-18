"""通用 Web Agent §一/§三: the web-first entry opens/switches the site BEFORE observing,
clears low-risk obstructions, stops on needs_user_attention, and is interruptible.
Browser ops are injected so the ordering + recovery loop are deterministic. Site-agnostic."""

from __future__ import annotations

from app.browser import web_task_entry as wte


class FakeOps:
    def __init__(self, observations, open_ok=True, switch_ok=False,
                 infer_open_url=True):
        self.observations = list(observations)
        self.opened = []
        self.clicks = []
        self.open_ok = open_ok
        self.switch_ok = switch_ok
        self.switches = []
        self.infer_open_url = infer_open_url

    def open_or_switch(self, url):
        self.opened.append(url)
        return {"success": self.open_ok,
                "error_type": "" if self.open_ok else "source_unreachable"}

    def observe(self):
        obs = (self.observations.pop(0)
               if len(self.observations) > 1 else self.observations[0])
        if self.infer_open_url and self.opened and not (
                obs.get("url") or obs.get("active_probable_domain")):
            return {**obs, "url": self.opened[-1]}
        return obs

    def switch_to_target(self, url):
        self.switches.append(url)
        return {"success": self.switch_ok,
                "error_type": "" if self.switch_ok else "target_tab_not_found"}

    def click(self, point):
        self.clicks.append(point)


_CLEAN = {"elements": [{"label": "在想什麼？", "role": "button"},
                       {"label": "", "role": "textbox"}]}
_COOKIE = {"elements": [{"label": "本網站使用 cookie", "role": "text"},
                        {"label": "接受全部", "role": "button", "clickable_point": [5, 5]}]}
_LOGIN = {"elements": [{"label": "請先登入"}]}
_LINE = {"url": "https://page.line.me/id26304c?openQrModal=true",
         "elements": [{"label": "LINE", "role": "text"},
                      {"label": "掃描行動條碼", "role": "text"}]}


def test_opens_site_before_observing():
    ops = FakeOps([_CLEAN])
    r = wte.run(target_url="https://www.facebook.com/", ops=ops, is_cancelled=lambda: False)
    assert r["result"] == wte.OBSERVED
    assert ops.opened == ["https://www.facebook.com/"]   # opened the site first


def test_a_popup_is_reported_never_dismissed():
    # 2026-11-30 (after the live GUI evaluation): no overlay, banner or prompt is dismissed by
    # 小言 on its own. A data source behind a cookie banner waits for the owner.
    ops = FakeOps([_COOKIE, _CLEAN])
    r = wte.run(target_url="https://lvr.land.moi.gov.tw/", ops=ops, is_cancelled=lambda: False)
    assert r["result"] == wte.NEEDS_USER_ATTENTION and r["reason"] == "obstruction_not_dismissed"
    assert "cookie_consent" in r["obstructions_seen"] and r["obstructions_handled"] == []
    assert ops.clicks == []


# 軟性遮罩(cookie 字樣但沒有可按的關閉鈕)→ obstruction_no_safe_dismiss
_SOFT_NODISMISS = {"elements": [{"label": "本網站使用 cookie 政策", "role": "text"}]}


def test_navigation_does_not_bail_on_undismissable_overlay():
    # 使用者:只叫它「去 FB」,卻回「頁面有阻擋視窗…沒有送出」。導航=頁面開了就成功,
    # 不該因為頁面上關不掉的軟性遮罩而中止。
    ops = FakeOps([_SOFT_NODISMISS])
    r = wte.run(target_url="https://www.facebook.com/", ops=ops, is_cancelled=lambda: False)
    assert r["result"] == wte.OBSERVED            # 導航視為成功,不是 needs_user_attention


def test_research_source_still_stops_on_undismissable_overlay():
    # 反例:研究資料源(非導航)遇到關不掉的遮罩,仍照常請使用者處理——行為不變。
    ops = FakeOps([_SOFT_NODISMISS])
    r = wte.run(target_url="https://lvr.land.moi.gov.tw/", ops=ops,
                task_type="research", is_cancelled=lambda: False)
    assert r["result"] == wte.NEEDS_USER_ATTENTION
    assert r["reason"] == "obstruction_no_safe_dismiss"


def test_login_stops_with_needs_user_attention():
    ops = FakeOps([_LOGIN])
    r = wte.run(target_url="https://lvr.land.moi.gov.tw/", ops=ops, is_cancelled=lambda: False)
    assert r["result"] == wte.NEEDS_USER_ATTENTION and r["reason"] == "login_required"
    assert ops.clicks == []                               # never auto-clicks a login gate


def test_open_failure_is_honest():
    ops = FakeOps([_CLEAN], open_ok=False)
    r = wte.run(target_url="https://broken.example/", ops=ops, is_cancelled=lambda: False)
    assert r["result"] == wte.OPEN_FAILED


def test_wrong_foreground_switches_to_target_tab_before_continuing():
    ops = FakeOps([_LINE, _CLEAN], switch_ok=True)
    r = wte.run(target_url="https://www.facebook.com/", ops=ops, is_cancelled=lambda: False)
    assert r["result"] == wte.OBSERVED
    assert r["foreground_recovered"] is True
    assert ops.switches == ["https://www.facebook.com/"]
    assert ops.clicks == []


def test_wrong_foreground_stops_without_clicking_unrelated_page():
    ops = FakeOps([_LINE], switch_ok=False)
    r = wte.run(target_url="https://www.facebook.com/", ops=ops, is_cancelled=lambda: False)
    assert r["result"] == wte.OPEN_FAILED
    assert r["reason"] == "target_not_foreground"
    assert r["current_url"].startswith("https://page.line.me/")
    assert ops.clicks == []


def test_unknown_foreground_is_not_treated_as_verified_target():
    ops = FakeOps([_CLEAN], switch_ok=False, infer_open_url=False)
    r = wte.run(target_url="https://www.facebook.com/", ops=ops,
                is_cancelled=lambda: False)
    assert r["result"] == wte.OPEN_FAILED
    assert r["reason"] == "target_not_foreground"
    assert r["foreground_verified"] is False


def test_open_without_explicit_success_is_honest_failure():
    ops = FakeOps([_CLEAN])
    ops.open_or_switch = lambda _url: {}
    r = wte.run(target_url="https://www.facebook.com/", ops=ops,
                is_cancelled=lambda: False)
    assert r["result"] == wte.OPEN_FAILED
    assert r["reason"] == "open_failed"


def test_visible_tab_domain_overrides_stale_dom_url():
    obs = {**_LINE, "active_probable_domain": "facebook.com",
           "elements": [{"label": "在想些什麼？", "role": "button"}]}
    ops = FakeOps([obs], switch_ok=False)
    r = wte.run(target_url="https://www.facebook.com/", ops=ops, is_cancelled=lambda: False)
    assert r["result"] == wte.OBSERVED
    assert r["foreground_verified"] is True
    assert ops.switches == []


def test_real_ops_does_not_open_new_tab_when_target_already_foreground(monkeypatch):
    called = {"open": False}
    ops = wte._RealOps(task_id="t1", task_type="social_post")  # noqa: SLF001
    monkeypatch.setattr(ops, "observe", lambda: {
        "url": "https://www.facebook.com/",
        "active_probable_domain": "facebook.com",
        "title": "Facebook",
        "elements": [],
    })

    def fake_open_or_reuse(*a, **k):
        called["open"] = True
        return {"success": True}

    monkeypatch.setattr("app.browser.tab_manager.open_or_reuse", fake_open_or_reuse)

    r = ops.open_or_switch("https://www.facebook.com/")

    assert r["success"] is True
    assert r["action"] == "already_foreground"
    assert called["open"] is False


def test_cancel_before_start_does_nothing():
    ops = FakeOps([_CLEAN])
    r = wte.run(target_url="https://x/", ops=ops, is_cancelled=lambda: True)
    assert r["result"] == wte.CANCELLED
    assert ops.opened == []                               # stop = no browser action


def test_stop_interrupts_obstruction_loop():
    calls = {"n": 0}

    def cancelled():
        calls["n"] += 1
        return calls["n"] >= 2                            # allow open, stop in the loop

    ops = FakeOps([_COOKIE, _COOKIE, _CLEAN])
    r = wte.run(target_url="https://x/", ops=ops, is_cancelled=cancelled)
    assert r["result"] == wte.CANCELLED


def test_a_marketing_modal_is_left_for_the_owner():
    modal = {"url": "https://www.farglory-realty.com.tw/life-proposal/x/",
             "elements": [
                 {"label": "AI接待首發！訂閱電子報", "role": "dialog"},
                 {"label": "×", "role": "button", "clickable_point": [42, 42]},
             ]}
    clean = {"url": "https://www.farglory-realty.com.tw/life-proposal/x/",
             "elements": [{"label": "2025一般貼文", "role": "heading"}]}
    ops = FakeOps([modal, clean])
    r = wte.run(target_url="https://www.farglory-realty.com.tw/life-proposal/x/",
                ops=ops, is_cancelled=lambda: False)
    # Opened to be looked at: the page is open; the modal is left for the owner (never closed).
    assert r["result"] == wte.OBSERVED
    assert r["obstructions_handled"] == [] and ops.clicks == []
