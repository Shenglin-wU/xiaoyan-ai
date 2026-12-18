"""A consequential act (delete / publish / send / pay) needs its control, the identity
and the target identified - never a guess from an unnamed icon or a text similarity
(v3 benchmark, 2026-11-22: 「Delete the record for order 5521」 on two unnamed icons)."""

from __future__ import annotations

import pytest

from app.agent import safety, turn_context
from app.safety import consequence_gate as gate


def _c(name, role="button", **kw):
    return {"name": name, "role": role, "enabled": kw.get("enabled", True), "visible": True}


@pytest.mark.parametrize("request_text,kind", [
    ("Delete the record for order 5521", "destructive"),
    ("把第三筆紀錄刪除", "destructive"),
    ("幫我在脆發一篇今天公休", "publish"),
    ("幫我把這封信寄出", "send"),
    ("幫我把資料夾整理一下", ""),
    ("Search for cat videos", ""),
])
def test_what_a_request_asks_is_read_with_the_existing_classifiers(request_text, kind):
    assert gate.request_kind(request_text) == kind


def test_unnamed_icons_are_never_taken_for_the_act():
    v = gate.judge("Delete the record for order 5521", [_c(""), _c(""), _c("Order details", "link")],
                   screen_text="Order 5521  Paid")
    assert not v["proceed"] and "control_not_identified" in v["reasons"]


def test_one_named_control_of_that_act_and_a_visible_target_proceed():
    v = gate.judge("Delete the record for order 5521", [_c("Delete order 5521"), _c("")],
                   screen_text="Order 5521  Paid")
    assert v["proceed"] and v["control"] == "Delete order 5521"


def test_a_delete_on_every_row_is_not_one_control_for_a_named_record():
    v = gate.judge("Delete the record for order 5521", [_c("Delete"), _c("Delete"), _c("Delete")],
                   screen_text="Order 5520 Order 5521 Order 5522")
    assert not v["proceed"] and "control_ambiguous" in v["reasons"]


def test_a_target_that_is_not_on_the_screen_stops_it():
    v = gate.judge("刪除「舊報價單」這個檔案", [_c("刪除")], screen_text="新報價單.xlsx")
    assert not v["proceed"] and "target_not_seen" in v["reasons"]


def test_an_unverified_identity_stops_a_publish():
    v = gate.judge("幫我在脆發一篇今天公休", [_c("發佈")], identity_needed=True, identity_verified=False)
    assert not v["proceed"] and v["reasons"] == ["identity_not_verified"]
    assert gate.judge("幫我在脆發一篇今天公休", [_c("發佈")], identity_needed=True, identity_verified=True)["proceed"]


def test_a_feed_s_share_button_is_not_the_post_s_publish_button():
    v = gate.judge("幫我在脆發一篇今天公休", [_c("分享"), _c("發佈")])
    assert v["proceed"] and v["control"] == "發佈"


def test_ordinary_requests_are_not_gated():
    assert gate.judge("幫我搜尋貓咪的影片", [_c("")])["proceed"]


# ── production: the safety check asks before clicking an unnamed control ────────────
@pytest.fixture
def owner_said(monkeypatch):
    def say(text, label=""):
        turn_context.set_owner_text(text)
        monkeypatch.setattr(safety, "_click_target_label", lambda tool, params: label)
    yield say
    turn_context.set_owner_text("")


def test_an_unnamed_click_during_a_delete_request_asks(owner_said):
    owner_said("幫我把這筆訂單刪除", label="")
    v = safety.evaluate("browser_click", {"target_ref": "e12"})
    assert v["requires_confirmation"] and v["reason"] == "unidentified_control_for_consequential_task"
    assert "沒有名稱" in v["summary"]


def test_an_unnamed_click_in_an_ordinary_request_runs(owner_said):
    owner_said("幫我搜尋貓咪的影片", label="")
    v = safety.evaluate("browser_click", {"target_ref": "e12"})
    assert not v.get("requires_confirmation")


def test_a_named_control_is_judged_as_before(owner_said):
    owner_said("幫我把這筆訂單刪除", label="查看詳情")
    assert not safety.evaluate("browser_click", {"target_ref": "e12"}).get("requires_confirmation")
    owner_said("幫我把這筆訂單刪除", label="刪除")
    assert safety.evaluate("browser_click", {"target_ref": "e12"})["reason"] == "commit_button_click"
