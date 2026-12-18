"""Typing into fields that expose no ref; not handing the typing back (owner, 2026-10-15).

「幫我設個GOOGLE表單…」 opened a blank form and stayed blank: the title and question boxes
expose no ref, browser_type demanded one, and three replies told the owner to click and
paste it in themselves.
"""

from __future__ import annotations

import pytest

from app.agent import completion_claim
from app.tools import browser as tools
from app.tools import registry


def test_browser_type_no_longer_demands_a_ref():
    registry.ensure_loaded()
    spec = registry.get("browser_type")
    assert spec.parameters_schema["required"] == ["text"]
    assert "游標所在的欄位" in spec.description


def test_without_a_ref_it_types_where_the_cursor_is(monkeypatch):
    seen = {}

    def execute(action, payload, timeout=0):
        seen.update(action=action, payload=payload)
        return {"success": True, "chars": 12, "verified": False,
                "verification": {"verified": False, "reason": "field_exposes_no_value"}}

    monkeypatch.setattr(tools.runtime_router, "execute", execute)
    r = tools._type({"text": "2026 歲末聖誕派對報名表", "target_ref": ""})
    assert seen["action"] == "type" and seen["payload"]["text"] == "2026 歲末聖誕派對報名表"
    assert r.success and r.executed and not r.verified, "typed, honestly unverified"
    assert "看一下畫面" in r.summary


def test_with_a_ref_it_still_fills_that_field(monkeypatch):
    seen = {}
    monkeypatch.setattr(tools.runtime_router, "execute",
                        lambda action, payload, timeout=0: seen.update(action=action) or
                        {"success": True, "actual_value": "x"})
    tools._type({"text": "x", "target_ref": "e12"})
    assert seen["action"] == "act_by_ref"


@pytest.mark.parametrize("reply", [
    "請您直接看 Chrome 畫面，照著以下最簡單的幾步點擊輸入：",
    "您可以直接在畫面中貼上以下為您整理好的內容與欄位：",
    "表單分頁已為您留在螢幕最前方，您可以直接在現有畫面上接著補上小朋友姓名、家長資訊與備註即可。",
    "剩下的欄位請您自行新增。",
])
def test_handing_the_clicking_back_is_caught(reply):
    assert completion_claim.hands_work_back(reply)


@pytest.mark.parametrize("reply", [
    "請先登入你的 Google 帳號，我再繼續。",
    "需要你輸入驗證碼才能繼續。",
    "表單已經建好，網址如下。",
    "你可以自己決定要不要公開。",
    "你可以接著告訴我要不要加上截止日期。",
    "表單已經建好，填表的人可以直接填寫。",
])
def test_the_owners_own_part_is_not_a_hand_back(reply):
    assert not completion_claim.hands_work_back(reply)


def test_the_loop_sends_a_hand_back_back_once():
    from app.agent import loop

    assert 1 <= loop.MAX_HANDBACK_NUDGES <= 2
    assert "browser_type" in loop._HANDBACK_NUDGE and "target_ref" in loop._HANDBACK_NUDGE
