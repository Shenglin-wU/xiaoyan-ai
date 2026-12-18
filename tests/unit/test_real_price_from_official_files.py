"""「查東西他有問題」: 「幫我找湖口鄉成功路周邊的透天成交價」 came back as 「找不到縣市
欄位」, and the fallback answer (「透天總價約 1,600 萬」) came from search snippets.

The official query page keeps its form inside an iframe that needs a debug channel into
the owner's Chrome. The same ministry publishes the transactions as seasonal CSVs, so
the answer comes from those - and says which seasons it read.
"""
from __future__ import annotations

from datetime import date

import pytest

from app.agent import real_price_query, router_real_price as rrp
from app.research import real_price_open_data as rp
from app.research import taiwan_towns

HEADER = ("鄉鎮市區,交易標的,土地位置建物門牌,交易年月日,建物型態,總價元,單價元平方公尺,"
          "建物移轉總面積平方公尺,移轉層次,備註\n英文,en,en,en,en,en,en,en,en,en\n")
ROWS = [
    "湖口鄉,房地(土地+建物),新竹縣湖口鄉成功路454巷45弄20號,1150406,透天厝,19400000,82807,234.4,,",
    "湖口鄉,房地(土地+建物),新竹縣湖口鄉成功路62號,1140831,透天厝,20000000,159339,137.2,,",
    "湖口鄉,房地(土地+建物),新竹縣湖口鄉成功路452號,1150120,透天厝,440000,1651,280.0,,親友間交易",
    "新豐鄉,房地(土地+建物),新竹縣新豐鄉中山路5號,1150301,透天厝,9000000,60000,50.0,,",
]


def _fake_fetch(season, code, kind=rp.SALE):
    assert code == "J", "新竹縣 is the ministry's J file"
    return HEADER + "\n".join(ROWS) + "\n"


def test_the_seasons_asked_for_are_published_ones():
    assert rp.recent_seasons(date(2026, 9, 20), 4) == ["115S2", "115S1", "114S4", "114S3"]
    assert rp.recent_seasons(date(2026, 1, 5), 2) == ["114S3", "114S2"]


def test_a_town_resolves_to_its_county_and_an_ambiguous_one_does_not():
    assert taiwan_towns.county_of("湖口鄉")[0] == "新竹縣"
    assert taiwan_towns.county_of("楊梅區")[0] == "桃園市"
    county, choices = taiwan_towns.county_of("大安區")
    assert county == "" and set(choices) == {"臺北市", "臺中市"}


def test_the_sentence_gives_town_road_and_kind_without_a_county():
    parsed = real_price_query.parse("幫我找湖口鄉成功路周邊的透天成交價")
    assert parsed["district"] == "湖口鄉" and parsed["keyword"] == "成功路"
    assert parsed["building_type"] == "透天"


def test_real_deals_are_read_filtered_and_averaged():
    found = rp.lookup("新竹縣", "湖口鄉", "成功路", ("透天",), seasons=1, fetch=_fake_fetch)
    assert found["ok"] and "成功路454巷45弄20號" in found["deals"][0]["address"]
    stats = found["stats"]
    # three rows match the road; the 親友間交易 one is named and kept out of the averages
    assert stats["count"] == 2 and stats["special_excluded"] == 1
    assert stats["total_median_wan"] == 1970.0
    assert found["deals"][0]["unit_wan_per_ping"] == 27.4   # 82807 元/m² -> 萬/坪


def test_the_reply_carries_the_source_and_the_seasons(monkeypatch):
    monkeypatch.setattr(rp, "_fetch_csv", _fake_fetch)
    trace = {}
    env = rrp.answer_from_open_data("幫我找湖口鄉成功路周邊的透天成交價", "t", trace)
    text = env["friendly_message"]
    assert env["meta"]["reason"] == "real_price_open_data"
    assert "內政部" in text and "115S" in text and "1970 萬" in text
    assert "不是網路估價" in text and "筆不是一般買賣" in text
    assert trace["real_price"]["source"] == "official_open_data"


def test_a_town_in_two_counties_asks_which(monkeypatch):
    monkeypatch.setattr(rp, "_fetch_csv", _fake_fetch)
    env = rrp.answer_from_open_data("查大安區的大樓實價", "t", {})
    assert env["meta"]["reason"] == "real_price_needs_city"
    assert "臺北市" in env["friendly_message"] and "臺中市" in env["friendly_message"]


def test_no_matching_deal_says_so_instead_of_guessing(monkeypatch):
    monkeypatch.setattr(rp, "_fetch_csv", _fake_fetch)
    env = rrp.answer_from_open_data("幫我查新竹縣湖口鄉不存在路的透天成交價", "t", {})
    assert env["meta"]["reason"] == "real_price_open_data_empty"
    assert "沒有" in env["friendly_message"]


def test_a_download_failure_leaves_the_old_path_to_try(monkeypatch):
    def boom(season, code, kind=rp.SALE):
        raise RuntimeError("download_failed_500")
    monkeypatch.setattr(rp, "_fetch_csv", boom)
    assert rrp.answer_from_open_data("幫我查新竹縣湖口鄉成功路的透天成交價", "t", {}) is None


@pytest.mark.parametrize("text", ["今天天氣怎麼樣", "幫我打開實價登錄網站"])
def test_other_sentences_are_not_claimed(text, monkeypatch):
    monkeypatch.setattr(rp, "_fetch_csv", _fake_fetch)
    assert rrp.answer_from_open_data(text, "t", {}) is None
