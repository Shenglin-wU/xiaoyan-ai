"""Owner, 2026-11-10: 「我還需要他回復對話口語化一點 不要太像機器人」.

Read from the installed replies and from live runs: fixed answers were written like a
report line (「桃園楊梅明天（11/11）：陰，16.7–23.9°C，降雨機率 22%。」, 「1 USD ≈ 32.7809 TWD；
100.00 USD ≈ 3,278.09 TWD（市場參考匯率，更新於 …）」, 「目前卡在：…，尚未取得可驗證的結果。
下一步：…」), and the model wrote 「約 17 至 24 度」「已經幫您…」「重點如下：」."""

from __future__ import annotations

from types import SimpleNamespace

from app.agent import loop, router_real_price, weather_direct
from app.tools import money_tw

_DAYS = [{"date": "2026-11-10", "condition": "晴", "temp_min": 18.2, "temp_max": 26.4, "rain_prob": 10},
         {"date": "2026-11-11", "condition": "陰", "temp_min": 16.7, "temp_max": 23.9, "rain_prob": 22},
         {"date": "2026-11-12", "condition": "陣雨", "temp_min": 17, "temp_max": 17.3, "rain_prob": 80}]


def test_the_weather_is_told_not_listed():
    said = weather_direct._day_summary(_DAYS, location="桃園楊梅", offset=1, fallback="")
    assert said == "桃園楊梅明天（11/11）陰天，大概 17 到 24 度，降雨機率 22%。"
    rainy = weather_direct._day_summary(_DAYS, location="台北", offset=2, fallback="")
    assert "陣雨，17 度左右，降雨機率 80%，出門記得帶傘。" in rainy
    assert "°C" not in said + rainy and "：" not in said + rainy


def test_the_numbers_of_a_forecast_are_all_still_there():
    said = weather_direct._day_summary(_DAYS, location="台北", offset=0, fallback="")
    assert "18" in said and "26" in said and "10%" in said and "晴天" in said


def test_an_exchange_rate_is_said_in_words(monkeypatch):
    import httpx

    reply = SimpleNamespace(json=lambda: {"result": "success", "rates": {"TWD": 32.7809},
                                          "time_last_update_utc": "Tue, 10 Nov 2026 00:02:31 +0000"})
    monkeypatch.setattr(httpx, "get", lambda *a, **k: reply)
    out = money_tw._rate({"from_currency": "美金", "to_currency": "台幣", "amount": 100})
    assert out.success and out.data["converted"] == 3278.09 and out.data["rate"] == 32.7809
    assert out.summary.startswith("100 美金大概是 3,278.09 台幣（1 美金約 32.7809 台幣）。")
    assert "≈" not in out.summary and "UTC" not in out.summary and "銀行實際換的價格會差一點" in out.summary
    bare = money_tw._rate({"from_currency": "USD", "to_currency": "TWD"})
    assert bare.summary.startswith("現在 1 美金大概是 32.7809 台幣。")


def test_a_query_that_stopped_is_told_plainly(monkeypatch):
    src = open(router_real_price.__file__, encoding="utf-8").read()
    assert "目前卡在：" not in src and "您提供的資料" not in src and "尚未取得可驗證的結果" not in src
    assert all("偵測" not in why for why in router_real_price._RP_WHY.values())


def test_the_model_is_told_to_talk_not_to_write_a_report():
    prompt = loop._SYSTEM_PROMPT if hasattr(loop, "_SYSTEM_PROMPT") else open(loop.__file__, encoding="utf-8").read()
    for words in ("說話像人在聊天，不像在寫報告", "稱呼對方用『你』，不用『您』", "先用一句話把答案講出來",
                  "口語只改說法，不改內容"):
        assert words in prompt, words
