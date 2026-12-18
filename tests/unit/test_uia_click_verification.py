"""正常瀏覽器 UIA 點擊後,導覽(換頁+標題更新)可能比單次短 sleep 慢——驗證要在有界時間內
輪詢標題變化,否則「真的點成功並跳轉」會被誤報成未驗證(真機 bug:貓頁點連結跳轉卻 verified=False)。"""
from __future__ import annotations

from app.browser import runtime_router as rr


def _patch(monkeypatch, titles):
    """titles: list of window_title readings verify_foreground returns in sequence."""
    from app.browser import existing_browser_executor as uia_exec
    from app.desktop import input_controller

    seq = list(titles)
    calls = {"n": 0}

    def fake_verify(handle):
        i = min(calls["n"], len(seq) - 1)
        calls["n"] += 1
        return {"window_title": seq[i], "foreground": True}

    monkeypatch.setattr(uia_exec, "verify_foreground", fake_verify)
    monkeypatch.setattr(uia_exec, "focus", lambda *a, **k: {"foreground": True})
    monkeypatch.setattr(input_controller, "click_screen", lambda *a, **k: {"success": True})
    monkeypatch.setattr(rr.time, "sleep", lambda *a, **k: None)
    rr._CANDIDATES.update(by_id={"wc1": {}}, confidence=0.9,
                          needs_clarification=False, query="", source="uia")
    # A candidate is clicked only when what lies on top at its place is that candidate
    # (UIA identity fix, 2026-11-28): here it is.
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(bridge, "what_is_on_top", lambda *a, **k: {"state": "clear"})


def test_click_verified_when_title_changes_after_delay(monkeypatch):
    # first read = before; navigation lands a few polls later. The change is seen (polled, not
    # read once too early) - but a changed screen is not success by itself (G7, 2026-11-30):
    # only the expected result named by the caller confirms it.
    _patch(monkeypatch, ["貓 - 維基百科", "貓 - 維基百科", "貓 - 維基百科", "首頁 - 維基百科"])
    monkeypatch.setattr(rr, "_page_names", lambda handle: frozenset())     # the page itself is readable
    res = rr._click_accessibility_candidate("111", {"clickable_point": [329, 154], "name": "首頁", "bounds": [300, 140, 360, 170],
                                                    "candidate_id": "wc1"}, {})
    assert res["success"] and res["page_changed"] and res["verified"] is False
    assert res["outcome"]["state"] == "state_changed_unconfirmed"
    assert res["verification_evidence"] == ["window_title_changed"]
    _patch(monkeypatch, ["貓 - 維基百科", "貓 - 維基百科", "首頁 - 維基百科"])
    # A link's own result is where it goes: the title it brings, named by the caller.
    res = rr._click_accessibility_candidate("111", {"clickable_point": [329, 154], "name": "首頁", "bounds": [300, 140, 360, 170],
                                                    "candidate_id": "wc1", "role": "link"}, {"expect_text": "首頁 - 維基百科"})
    assert res["verified"] is True and res["outcome"]["state"] == "confirmed_success"


def test_click_unverified_when_no_change(monkeypatch):
    _patch(monkeypatch, ["貓 - 維基百科"])  # title never changes → honest unverified
    res = rr._click_accessibility_candidate("111", {"clickable_point": [329, 154], "name": "首頁", "bounds": [300, 140, 360, 170],
                                                    "candidate_id": "wc1"}, {})
    assert res["success"] and res["verified"] is False
    assert res["verification_evidence"] == []


def test_click_no_point_is_honest(monkeypatch):
    res = rr._click_accessibility_candidate("111", {"candidate_id": "wc1"}, {})
    assert res["success"] is False and res["error_type"] == "no_click_point"


# ---- 2026-11-12: a click's effect is looked for sooner, and a cursor in a field is one ----
def test_clicking_into_a_field_is_verified_by_the_cursor_and_nothing_is_clicked_again(monkeypatch):
    """Clicking a field changes nothing on the page. It read as 「nothing happened」: four
    seconds of waiting, then the recovery ladder clicked again (10-12 s in the installed
    log)."""
    from app.browser import visible_click_recovery as vcr
    from app.browser import windows_uia_bridge as bridge

    _patch(monkeypatch, ["表單 - Google 表單"])
    monkeypatch.setattr(rr, "_page_names", lambda handle: frozenset())
    monkeypatch.setattr(bridge, "focused_value",
                        lambda handle: {"available": True, "editable": True, "role": "edit", "name": "表單標題",
                                        "bounds": [100, 140, 560, 170]})
    monkeypatch.setattr(vcr, "recover", lambda *a, **k: (_ for _ in ()).throw(AssertionError("clicked again")))

    res = rr._click_accessibility_candidate(
        "111", {"clickable_point": [329, 154], "candidate_id": "wc1", "role": "edit", "name": "表單標題",
                "bounds": [100, 140, 560, 170]}, {})

    assert res["success"] and res["verified"] is True
    assert res["verification_evidence"] == ["cursor_in_field"]


def test_a_cursor_in_another_field_is_not_evidence(monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    first, second = [100, 200, 560, 230], [100, 260, 560, 290]
    monkeypatch.setattr(bridge, "focused_value",
                        lambda handle: {"available": True, "editable": True, "role": "edit", "name": "表單說明",
                                        "bounds": first})
    assert not rr._cursor_went_into("111", {"role": "edit", "name": "表單標題", "bounds": first})
    # The same NAME is not the same field: the cursor is still in the first 「問題」, the
    # click on the second did not land - and the next typing would replace the first.
    monkeypatch.setattr(bridge, "focused_value",
                        lambda handle: {"available": True, "editable": True, "role": "edit", "name": "問題",
                                        "bounds": first})
    assert rr._cursor_went_into("111", {"role": "edit", "name": "問題", "bounds": first})
    assert not rr._cursor_went_into("111", {"role": "edit", "name": "問題", "bounds": second})
    assert not rr._cursor_went_into("111", {"role": "edit", "name": "", "bounds": second})    # unnamed: by place too
    assert not rr._cursor_went_into("111", {"role": "edit", "name": "問題"})                  # no place known: no evidence
    monkeypatch.setattr(bridge, "focused_value", lambda handle: {"available": False, "reason": "focus_outside_target"})
    assert not rr._cursor_went_into("111", {"role": "edit", "name": "表單標題", "bounds": first})


def test_with_a_quick_read_the_page_is_looked_at_on_every_wait(monkeypatch):
    """The page was compared three times in four seconds because one look cost seconds."""
    _patch(monkeypatch, ["表單 - Google 表單"])
    looks = {"n": 0}

    def names(handle):
        looks["n"] += 1
        # The dialog is there from the third look on (the first is the 「before」).
        return frozenset({("button", "建立", 1)}) if looks["n"] < 3 else frozenset(
            {("button", "建立", 1), ("dialog", "新增問題", 1), ("edit", "問題", 1), ("button", "取消", 1)})

    monkeypatch.setattr(rr, "_page_names", names)

    res = rr._click_accessibility_candidate("111", {"clickable_point": [329, 154], "candidate_id": "wc1",
                                                    "name": "新增問題", "bounds": [300, 140, 360, 170]}, {})

    assert res["page_changed"] and res["verification_evidence"] == ["page_content_changed"]
    # The dialog opened, but nothing named what success looks like: changed, not confirmed (G7).
    assert res["verified"] is False and res["outcome"]["state"] == "state_changed_unconfirmed"
    assert looks["n"] == 4                     # before, first wait, second wait, and what it shows now



# ---- UIA identity fix (2026-11-28): a candidate is confirmed where it is before the click ----
def test_a_candidate_with_no_name_is_not_clicked(monkeypatch):
    from app.desktop import input_controller

    _patch(monkeypatch, ["首頁"])
    clicks = []
    monkeypatch.setattr(input_controller, "click_screen", lambda *a, **k: clicks.append(a) or {"success": True})
    res = rr._click_accessibility_candidate("111", {"clickable_point": [329, 154], "candidate_id": "wc1",
                                                    "bounds": [300, 140, 360, 170]}, {})
    assert res["success"] is False and res["error_type"] == "target_not_reachable" and clicks == []


def test_a_candidate_covered_or_replaced_is_not_clicked(monkeypatch):
    from app.browser import windows_uia_bridge as bridge
    from app.desktop import input_controller

    _patch(monkeypatch, ["首頁"])
    clicks = []
    monkeypatch.setattr(input_controller, "click_screen", lambda *a, **k: clicks.append(a) or {"success": True})
    monkeypatch.setattr(bridge, "what_is_on_top",
                        lambda *a, **k: {"state": "covered", "by": {"name": "刪除"}})
    res = rr._click_accessibility_candidate("111", {"clickable_point": [329, 154], "candidate_id": "wc1",
                                                    "name": "儲存", "bounds": [300, 140, 360, 170]}, {})
    assert res["success"] is False and res["error_type"] == "target_not_reachable" and clicks == []
