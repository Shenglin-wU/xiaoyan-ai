"""實價登錄 figures are computed from the rows that were asked for, in date order, and
the reply says exactly which seasons it read. A district two cities share is asked
about, and a server error page is never cached as a season file.
"""
from __future__ import annotations

import pytest

from app.agent import router_real_price as rrp
from app.research import real_price_open_data as rp
from app.research import taiwan_towns

# conftest replaces the downloader in every test; these tests stub the HTTP client
# instead, so they keep the real function (captured at import, before the fixture)
_REAL_FETCH = rp._fetch_csv

HEADER = ("鄉鎮市區,交易標的,土地位置建物門牌,交易年月日,建物型態,總價元,單價元平方公尺,"
          "建物移轉總面積平方公尺,移轉層次,備註\n英文,en,en,en,en,en,en,en,en,en\n")


def _csv(rows):
    return HEADER + "\n".join(rows) + "\n"


def _per_ping(wan_per_ping: float) -> int:
    """元/m² for a given 萬/坪."""
    return round(wan_per_ping * 10000 * 0.3025)


ROWS = [
    f"楊梅區,房地(土地+建物),桃園市楊梅區中正路1號,1140301,住宅大樓(11層含以上有電梯),"
    f"12000000,{_per_ping(30)},100,5,",
    f"楊梅區,房地(土地+建物),桃園市楊梅區中正路2號,1141201,華廈(10層含以下有電梯),"
    f"10000000,{_per_ping(28)},100,3,",
    f"楊梅區,房地(土地+建物),桃園市楊梅區中正路3號,1140920,辦公商業大樓,"
    f"50000000,{_per_ping(80)},200,8,",
    f"楊梅區,房地(土地+建物),桃園市楊梅區中正路4號,1140615,透天厝,"
    f"20000000,{_per_ping(51)},150,,",
    f"楊梅區,土地,桃園市楊梅區中正路段100地號,1140710,其他,"
    f"30000000,{_per_ping(92.5)},0,,",
    f"楊梅區,車位,桃園市楊梅區中正路5號,1140801,住宅大樓(11層含以上有電梯),"
    f"1500000,{_per_ping(200)},10,B1,",
]


def _fetch(season, code, kind=rp.SALE):
    return _csv(ROWS)


def test_building_type_is_matched_exactly_not_as_a_substring():
    found = rp.lookup("桃園市", "楊梅區", "中正路", ("住宅大樓", "大樓", "華廈"),
                      seasons=1, fetch=_fetch)
    kinds = {d["kind"] for d in found["deals"]}
    assert "辦公商業大樓" not in kinds
    assert kinds == {"住宅大樓(11層含以上有電梯)", "華廈(10層含以下有電梯)"}


def test_land_and_parking_only_sales_stay_out_of_building_statistics():
    found = rp.lookup("桃園市", "楊梅區", "中正路", ("透天",), seasons=1, fetch=_fetch)
    assert [d["address"] for d in found["deals"]] == ["桃園市楊梅區中正路4號"]
    everything = rp.lookup("桃園市", "楊梅區", "中正路", (), seasons=1, fetch=_fetch)
    targets = {d["address"] for d in everything["deals"]}
    assert "桃園市楊梅區中正路段100地號" not in targets
    assert "桃園市楊梅區中正路5號" not in targets
    assert everything["non_building_excluded"] == 2
    assert everything["stats"]["unit_median"] < 60      # the 92.5 land row no longer drags it


def test_land_is_counted_when_it_is_what_was_asked_for():
    found = rp.lookup("桃園市", "楊梅區", "中正路", ("土地",), seasons=1, fetch=_fetch)
    assert [d["address"] for d in found["deals"]] == ["桃園市楊梅區中正路段100地號"]


def test_deals_are_sorted_by_real_date():
    found = rp.lookup("桃園市", "楊梅區", "中正路", (), seasons=1, fetch=_fetch)
    dates = [d["date"] for d in found["deals"]]
    assert dates == ["2025/12/1", "2025/9/20", "2025/6/15", "2025/3/1"]


def test_written_and_roc_dates_share_one_order():
    assert rp._date_label("1140920") == "2025/9/20"
    assert rp._date_label("2025/9/20") == "2025/9/20"
    assert rp._date_key("2025/12/1") > rp._date_key("2025/9/20")
    assert rp._date_key("114/12/01") > rp._date_key("1140920")


def test_the_reply_names_only_the_seasons_that_were_read(monkeypatch):
    def one_of_four(season, code, kind=rp.SALE):
        if season != rp.recent_seasons()[0]:
            raise RuntimeError("download_failed_500")
        return _csv([r.replace("中正路", "中山路") for r in ROWS])

    monkeypatch.setattr(rp, "_fetch_csv", one_of_four)
    env = rrp.answer_from_open_data("查桃園市楊梅區中正路的大樓實價", "t", {})
    text = env["friendly_message"]
    assert "最近四季" not in text and "四季" not in text
    read = rp.recent_seasons()[0]
    missing = rp.recent_seasons()[1:]
    assert f"1 季（{read}）" in text
    assert all(season in text for season in missing) and "沒下載成功" in text
    assert env["meta"]["seasons_unavailable"] == missing


def test_all_four_seasons_read_still_says_four(monkeypatch):
    monkeypatch.setattr(rp, "_fetch_csv", _fetch)
    env = rrp.answer_from_open_data("查桃園市楊梅區中正路的大樓實價", "t", {})
    assert "最近四季" in env["friendly_message"]
    assert "沒下載成功" not in env["friendly_message"]


@pytest.mark.parametrize("town, counties", [
    ("西區", {"臺中市", "嘉義市"}),
    ("東區", {"臺中市", "臺南市", "新竹市", "嘉義市"}),
    ("北區", {"臺中市", "臺南市", "新竹市"}),
])
def test_a_district_two_cities_share_is_ambiguous(town, counties):
    county, choices = taiwan_towns.county_of(town)
    assert county == "" and set(choices) == counties


def test_the_hsinchu_and_chiayi_districts_exist():
    assert taiwan_towns.county_of("香山區") == ("新竹市", ["新竹市"])
    assert taiwan_towns.is_town("香山區")


def test_an_ambiguous_district_is_asked_about_not_guessed(monkeypatch):
    monkeypatch.setattr(rp, "_fetch_csv", _fetch)
    env = rrp.answer_from_open_data("查西區的大樓實價", "t", {})
    assert env["meta"]["reason"] == "real_price_needs_city"
    assert "嘉義市" in env["friendly_message"] and "臺中市" in env["friendly_message"]


class _Resp:
    def __init__(self, status: int, body: bytes):
        self.status_code, self.content = status, body


class _Client:
    def __init__(self, resp):
        self._resp = resp

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url):
        return self._resp


def test_an_error_page_is_not_cached_as_a_season(monkeypatch, tmp_path):
    from app.providers import http_client_factory

    monkeypatch.setattr(rp, "_cache_dir", lambda: tmp_path)
    page = ("<html><body>系統維護中，請稍後再試" + "。" * 400 + "</body></html>").encode("utf-8")
    monkeypatch.setattr(http_client_factory, "make_httpx_client",
                        lambda **kw: _Client(_Resp(200, page)))
    with pytest.raises(RuntimeError):
        _REAL_FETCH("114S2", "H")
    assert list(tmp_path.iterdir()) == []

    good = ("\ufeff" + _csv(ROWS * 5)).encode("utf-8")
    monkeypatch.setattr(http_client_factory, "make_httpx_client",
                        lambda **kw: _Client(_Resp(200, good)))
    assert "中正路" in _REAL_FETCH("114S2", "H")
    assert len(list(tmp_path.iterdir())) == 1


def test_a_page_already_cached_by_mistake_is_fetched_again(monkeypatch, tmp_path):
    from app.providers import http_client_factory

    monkeypatch.setattr(rp, "_cache_dir", lambda: tmp_path)
    bad = tmp_path / "114S2_H_lvr_land_A.csv"
    bad.write_text("<html>" + "錯誤" * 400 + "</html>", encoding="utf-8")
    good = _csv(ROWS * 5).encode("utf-8")
    monkeypatch.setattr(http_client_factory, "make_httpx_client",
                        lambda **kw: _Client(_Resp(200, good)))
    assert "中正路" in _REAL_FETCH("114S2", "H")
