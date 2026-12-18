"""「是否有錯誤?」: 「透天總價約 1,600 萬」 was presented as fact. It came from three
web searches after the official 實價登錄 query had failed, and the reply said so
nowhere and showed no links."""
from __future__ import annotations

from app.agent import router

SEARCHED = [{"tool": "web_search", "success": True}]


def _env(text, steps=None, sources=None):
    e = {"friendly_message": text, "steps": steps if steps is not None else list(SEARCHED)}
    if sources:
        e["sources"] = sources
    router._say_where_the_numbers_came_from(e)
    return e["friendly_message"]


def test_prices_from_a_search_without_links_say_so():
    out = _env("透天總價約在 1,600 萬左右，建坪單價約 20 萬至 28 萬/坪。")
    assert "網路搜尋" in out and "沒有在官方實價登錄頁面上核對過" in out


def test_a_price_that_is_not_property_does_not_name_the_register():
    """A USD rate came back 「沒有在官方實價登錄頁面上核對過」."""
    out = _env("目前 1 美元約合 32.2 元新臺幣。")
    assert "網路搜尋" in out and "實價登錄" not in out and "官方或原始來源" in out


def test_links_are_enough_on_their_own():
    out = _env("透天總價約在 1,600 萬左右。", sources=[{"title": "x", "url": "https://e/1"}])
    assert "網路搜尋" not in out


def test_an_answer_with_no_numbers_is_left_alone():
    assert _env("已經幫你打開搜尋結果了。") == "已經幫你打開搜尋結果了。"


def test_numbers_that_did_not_come_from_a_search_are_left_alone():
    text = "這份報價單的總額是 1,600 萬。"
    assert _env(text, steps=[{"tool": "file_read_document", "success": True}]) == text


def test_the_note_is_not_repeated():
    once = _env("每坪 20 萬。")
    assert _env(once) == once


# ── the local switches are flipped, never merely claimed ──────────────────────
from app.agent import standby_intent, voice_control_intent as vci  # noqa: E402


def test_a_switch_clause_inside_a_longer_sentence_is_found():
    """「關閉你自己的語音常駐，並且，健保費」 reached the model, which answered
    「語音常駐功能已經關閉」 while the microphone stayed on."""
    assert vci.find_clause("關閉你自己的語音常駐，並且，健保費") == (vci.DISABLE, "健保費")
    assert vci.find_clause("幫我關閉語音常駐 然後查天氣") == (vci.DISABLE, "查天氣")
    assert vci.find_clause("幫我查健保費") == (None, "")


def test_a_claim_to_have_turned_listening_off_is_corrected():
    env = {"friendly_message": "BOSS，語音常駐功能確認已關閉。", "meta": {}}
    router._never_claim_a_switch_it_did_not_flip(env)
    assert "更正" in env["friendly_message"]


def test_the_real_switch_is_not_corrected():
    env = {"friendly_message": "好的，麥克風收聽已關閉。",
           "meta": {"voice_input_action": "disable"}}
    router._never_claim_a_switch_it_did_not_flip(env)
    assert "更正" not in env["friendly_message"]


def test_standby_heard_as_the_taiwanese_word_for_a_matter():
    assert standby_intent.is_standby("代誌") and standby_intent.is_standby("帶機")
    assert not standby_intent.is_standby("有什麼代誌需要處理")
