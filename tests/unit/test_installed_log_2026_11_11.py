"""From the installed copy's own log, read 2026-11-11 (the owner's evening of 11-10).

- 「待機休息」 was written 「再機休息」 by the recogniser, reached the model, and the reply said
  「那我先退到背景待命休息」 while the orb went on listening: nothing had been pressed.
- 「幫我去民生街附近的實價登錄」: the 去 before the street made the parser drop the street,
  nobody asked which city, and the answer was about 新竹's 民生街 for someone in 楊梅.
"""

from __future__ import annotations

import pytest

from app.agent import (completion_claim, standby_intent, tool_selection, understanding,
                       vague_request)
from app.research import tw_places
from app.tools import voice_switch


# ---- standby, as the recogniser writes it ---------------------------------------------

@pytest.mark.parametrize("heard", ["再機休息", "再機", "你先再機", "小言在機", "載機吧", "快點帶機了"])
def test_a_misheard_standby_is_still_standby(heard):
    assert standby_intent.is_standby(heard)


@pytest.mark.parametrize("not_it", [
    "現在機場有誤點嗎",            # holds 在機
    "再機動一點",                  # holds 再機, is no command
    "幫我查載機率是什麼意思",
    "有什麼代誌需要處理",
])
def test_a_sentence_that_merely_holds_those_sounds_is_not(not_it):
    assert not standby_intent.is_standby(not_it)


# ---- the model can really go to standby, and a claim without it is sent back -----------

def test_standby_is_a_switch_the_model_can_press():
    result = voice_switch._switch({"action": "standby"})
    assert result.success and result.verified
    step = {"tool": "voice_switch", "success": True,
            "verification_evidence": list(result.verification_evidence)}
    assert voice_switch.meta_from_steps([step]) == {"enter_standby": True}
    assert "standby" in voice_switch._SPECS[0].parameters_schema["properties"]["action"]["enum"]


@pytest.mark.parametrize("reply", [
    "好的，BOSS，那我先退到背景待命休息。有需要隨時叫我，祝您今晚順心！",
    "好，我先進入待機，叫我的名字就會回來。",
    "那我先待機了。",
])
def test_saying_it_went_to_standby_is_a_claim(reply):
    assert completion_claim.claims_a_voice_switch(reply)


@pytest.mark.parametrize("reply", [
    "好，你去拿資料，我先待命。",                 # waiting for the owner, not standby
    "要我先進入待機嗎？",
    "你只要說「待機」，我就會先休息。",
    "今天辛苦了，早點休息喔。",
])
def test_ordinary_talk_about_resting_is_not(reply):
    assert not completion_claim.claims_a_voice_switch(reply)


def test_a_request_to_rest_brings_the_switch():
    names = set(tool_selection.FAMILIES["lookups"])
    assert "voice_switch" in names
    assert tool_selection._WORD_EVIDENCE["lookups"].search("沒事了你先去休息，明天再說")
    assert tool_selection._WORD_EVIDENCE["lookups"].search("先退下吧")
    assert tool_selection._WORD_EVIDENCE["lookups"].search("你去旁邊待著先不要出聲等我叫你")


# ---- a last clause that says which kind is wanted is a whole sentence ------------------

@pytest.mark.parametrize("whole", [
    "幫我去民生街附近的實價登錄，我只要電梯大樓的",
    "幫我找楊梅的套房 要近火車站的",
    "幫我查台北到高雄的高鐵，不要太早的",
])
def test_saying_which_kind_is_wanted_finishes_the_sentence(whole):
    assert not vague_request.unfinished(whole)


@pytest.mark.parametrize("cut", [
    "幫我把桌面的",
    "查台北的",
    "幫我去民生街附近的實價登錄，我只",
    "我只要電梯大樓，幫我查民生街的",
])
def test_a_sentence_cut_before_its_noun_is_still_asked_about(cut):
    assert vague_request.unfinished(cut)


# ---- a street said after 去 ----------------------------------------------------------------

def test_the_street_after_a_travel_word_is_read():
    got = understanding.extract_address("幫我去民生街附近的實價登錄，我只要電梯大樓的")
    assert got.get("road") == "民生街"
    assert understanding.extract_address("到中山路看房").get("road") == "中山路"
    und = understanding.understand("幫我去民生街附近的實價登錄", {})
    assert "縣市" in (und.get("missing_information") or [])


def test_a_town_heard_before_that_word_is_the_district():
    """區 and 去 sound alike: 「楊梅區民生街」 arrives as 「楊梅去民生街」."""
    got = understanding.extract_address("楊梅去民生街附近的實價登錄")
    assert got.get("district") == "楊梅區" and got.get("road") == "民生街"
    und = understanding.understand("幫我查一下 楊梅去民生街附近的實價登錄", {})
    assert "縣市" not in (und.get("missing_information") or [])
    assert tw_places.town_named("楊梅") == "楊梅區" and tw_places.town_named("楊梅區") == "楊梅區"
    assert tw_places.town_named("台北") == ""                # a county is not a town
    assert tw_places.town_named("從楊梅") == "" and tw_places.town_named("陽梅") == ""


@pytest.mark.parametrize("text", [
    "明天早上要開車去高雄，天氣跟路況要注意什麼",
    "去台中的路上有什麼好吃的",
    "幫我查去公司那條路有沒有塞車",
    "我想去逛街",
    "回去的路上幫我提醒買牛奶",
    "走中山路比較快嗎",
])
def test_the_way_somewhere_is_still_not_a_street(text):
    assert not understanding.extract_address(text).get("road")


# ---- what the independent review found in the four fixes above (2026-11-11) ------------

@pytest.mark.parametrize("text,road", [
    ("幫我查去年民生街的實價登錄", "民生街"),        # 去年 is a time; it had become 「年民生街」
    ("過去三年中山路的成交行情", "中山路"),
    ("往年中正路的房價", "中正路"),
    ("今年中山路房價", "中山路"),
])
def test_a_time_word_before_the_street_is_not_part_of_its_name(text, road):
    assert understanding.extract_address(text).get("road") == road


@pytest.mark.parametrize("text", ["等一下去夜市逛街", "我想去逛街"])
def test_what_one_does_is_not_a_street(text):
    assert not understanding.extract_address(text).get("road")


@pytest.mark.parametrize("text,road", [
    ("查金馬路三段的實價登錄", "金馬路"),        # 馬路 / 上街 are inside real street names
    ("頂上街附近的房價", "頂上街"),
    ("回去中山路的家", "中山路"),
    ("來往中山路的車多嗎", "中山路"),
    ("三個月前民生街的成交", "民生街"),          # 「前民生街」
    ("兩年內民生街的行情", "民生街"),
    ("近年來民生街的房價", "民生街"),
])
def test_real_streets_are_not_lost_and_time_words_do_not_stick_to_them(text, road):
    assert understanding.extract_address(text).get("road") == road


@pytest.mark.parametrize("whole", [
    "幫我找餐廳，要用信用卡可以付的",
    "幫我找筆電，要給小孩寫作業用的",
    "幫我找房子，不要把頂樓加蓋算進去的",
])
def test_a_kind_described_with_a_verb_is_still_a_finished_sentence(whole):
    assert not vague_request.unfinished(whole)


@pytest.mark.parametrize("text", [
    "我要從楊梅去中壢中山路",      # where one starts is not the district
    "從公館去羅斯福路怎麼走",
    "看新屋去中山路",              # a new house, not 新屋區
])
def test_only_a_town_standing_alone_before_that_word_is_the_district(text):
    assert not understanding.extract_address(text).get("district")


@pytest.mark.parametrize("reply", [
    "影片剪好了，我先回到待命，有需要再叫我。",
    "你說待機，我就先進入待機，叫名字才回來。",
    "剛才我先進入待機了，所以沒有回應。",
    "做完之後我先進入待機。",
])
def test_talk_about_standby_is_not_a_claim_of_going_there_now(reply):
    assert not completion_claim.claims_a_voice_switch(reply)


def test_the_microphone_claim_is_as_strict_as_it_was():
    assert completion_claim.claims_a_voice_switch("BOSS，我已經停止語音收音了")
    assert completion_claim.claims_a_voice_switch("剛剛已經幫你關閉麥克風了。")


@pytest.mark.parametrize("cut", [
    "幫我把報告寄出去，要記得附上昨天的",
    "幫我查一下，我想要知道明天台北的",
])
def test_another_thing_to_do_is_not_the_kind_that_is_wanted(cut):
    assert vague_request.unfinished(cut)


def test_a_joined_piece_is_recognised_when_the_saved_sentence_lost_its_fillers():
    from app.agent import interrupt_controller as ic

    assert ic._whole_sentence("楊梅民生街", "呃 楊梅民生街大樓實價登錄") == "呃 楊梅民生街大樓實價登錄"
    assert ic._whole_sentence("發布新德", "房地產新聞") == "發布新德，房地產新聞"
