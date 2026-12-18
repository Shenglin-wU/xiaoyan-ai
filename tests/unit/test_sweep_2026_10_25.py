"""Found putting thirty everyday requests to 小言 as a new user would (2026-10-25)."""

from __future__ import annotations

import pytest

from app.agent.understanding import extract_address


@pytest.mark.parametrize("said", ["明天早上要開車去高雄，天氣跟路況要注意什麼", "去台中的路況",
                                  "回台南的路上要注意什麼", "走國道一號的路況"])
def test_the_way_somewhere_is_not_a_street(said):
    assert "road" not in extract_address(said)


@pytest.mark.parametrize("said, road", [("中山路怎麼走", "中山路"), ("中山路上那家店", "中山路"),
                                        ("和平東路二段", "和平東路"), ("高雄市中正路", "中正路"),
                                        ("台北市信義區松仁路100號", "松仁路")])
def test_real_streets_still_read(said, road):
    assert extract_address(said).get("road") == road


def test_a_qr_code_with_a_link_is_made_not_read():
    from app.agent.skills import read_webpage as r

    assert not r._eligible("幫我做一個 QR code，內容是 https://twfzai.com")
    assert not r._eligible("把 https://twfzai.com 做成QR碼")
    assert r._eligible("幫我看 https://twfzai.com 的內容")


def test_a_line_message_to_someone_is_writing_not_a_post():
    from app.agent import publish_intent as p

    assert p.classify("幫我寫一段 LINE 訊息跟房東說下個月房租要晚三天繳")["level"] is None
    assert p.classify("幫我寫一篇LINE貼文介紹新店")["intent"] == "social_post_draft"
    assert p.classify("寫LINE群公告說明天停水")["target_platform"] == "line"


def test_the_time_in_another_city_is_computed_here():
    import datetime as dt

    from app.agent import world_time

    summer = dt.datetime(2026, 7, 1, 4, 0, tzinfo=dt.timezone.utc)    # 12:00 in Taipei
    winter = dt.datetime(2026, 12, 1, 4, 0, tzinfo=dt.timezone.utc)
    ny = world_time.now_in("美國紐約", summer)
    assert ny["local_time"] == "2026-07-01 00:00" and ny["hours_from_taiwan"] == -12
    assert ny["daylight_saving"] and "慢 12 小時" in ny["relation"]
    assert world_time.now_in("紐約", winter)["hours_from_taiwan"] == -13
    assert world_time.now_in("東京", summer)["relation"] == "比台灣快 1 小時"
    assert "東岸" in world_time.now_in("美國", summer)["note"]
    assert world_time.now_in("火星") is None


def test_the_date_tool_answers_a_time_question_by_itself():
    from app.agent import executor
    from app.tools import registry

    registry.ensure_loaded()
    r = executor.run_tool("calendar_info", {"places": ["倫敦"]}, confirmed=False)
    assert r.success and r.verified and r.data["answer_ready"] and "倫敦現在是" in r.summary
    assert not executor.run_tool("calendar_info", {"places": ["火星"]}, confirmed=False).success


def test_a_qr_file_name_keeps_one_extension(tmp_path, monkeypatch):
    import app.media
    from app.tools import qr_code

    monkeypatch.setattr(app.media, "picture_home", lambda: tmp_path)
    r = qr_code._make({"content": "https://twfzai.com", "name": "twfzai_qr.png"})
    assert r.success and str(r.data["local_path"]).endswith("twfzai_qr.png")


def test_cancel_the_reminder_just_made():
    from app.agent import routine_intent as r

    assert r.classify("把剛剛那個提醒取消") == {"kind": "disable", "query": "", "latest": True}
    assert r.classify("取消開會的提醒")["query"] == "開會"
    assert r.classify("取消剛剛那篇貼文")["kind"] is None


def test_disable_latest_takes_the_newest_recent_one():
    import datetime as dt

    from app.routines import store

    first = store.create_once(title="倒垃圾", instruction="倒垃圾",
                              run_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1))
    second = store.create_once(title="開會", instruction="開會",
                               run_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1))
    res = store.disable_latest()
    assert res["count"] == 1 and res["disabled"][0]["id"] == second["id"]
    assert store.get_routine(first["id"])["enabled"]


def test_a_named_body_with_a_link_elsewhere_is_strong():
    from app.agent import scam_check

    fake = scam_check.analyse("【台灣電力】您的電費逾期未繳，將於今日停電，請點 https://tw-power.cc 繳費")
    assert fake["risk"] == "high" and "not_the_official_site" in fake["codes"]
    real = scam_check.analyse("台電通知：本月電費帳單已出，可至 https://www.taipower.com.tw 查詢")
    assert "not_the_official_site" not in real["codes"]
    assert "冒用" not in scam_check.summarise(real).split("（")[0]


def test_a_period_not_drawn_yet_is_said(monkeypatch):
    from app.agent import invoice_lottery
    from app.tools import money_tw

    drawn = [{"period": "115年07-08月", "special": "89996565", "grand": "91098182",
              "first": ["54348835"], "claim": ""}]
    monkeypatch.setattr(invoice_lottery, "fetch", lambda *a, **k: drawn)
    _today_is(monkeypatch, 2026, 10, 25)                        # the day this was found
    text = money_tw._invoice({"period": "9-10月"}).summary
    assert "還沒開獎" in text and "11/25" in text
    checked = money_tw._invoice({"period": "9-10月", "numbers": ["12348835"]})
    assert "中獎" not in checked.summary.replace("中獎號碼", "")


def test_the_stock_example_names_one_stock():
    from app.tools import registry

    registry.ensure_loaded()
    desc = registry.get("stock_quote").description
    assert "2317" not in desc and "只放使用者問到的" in desc


def test_a_monthly_payment_is_to_the_dollar():
    from app.agent.skills import loan_calc

    text = loan_calc.run("幫我算房貸：貸款800萬，利率2.1%，30年，每月要繳多少", "c")["friendly_message"]
    assert "每月本息 29,971 元" in text


def test_open_the_news_is_not_a_topic():
    """「幫我打開今天最新的新聞」 listed 「今天「打開」新聞」 (owner's other computer)."""
    from app.agent import router_news as rn

    assert rn._extract_news_topic("幫我打開今天最新的新聞") == ""
    assert rn._extract_news_topic("幫我查今天的科技新聞") == "科技"


def test_a_wish_to_watch_on_youtube_plays():
    """「打開youtube 我想看新聞直播」 reached the model, which ran out of time."""
    from app.agent.skills import youtube_play as y

    assert y.build_target("打開youtube 我想看新聞直播")["query"] == "新聞直播"
    assert y.build_target("幫我打開YOUTUBE 我要看最新新聞")["kind"] == "search"
    assert y.build_target("我要看天氣") is None and y.build_target("打開youtube") is None


def test_live_is_not_play_music():
    from app.orb import app as orb

    assert "新聞直播" in orb._voice_ack_text("打開youtube 我想看新聞直播", "")
    assert "音樂" not in orb._voice_ack_text("打開youtube 我想看新聞直播", "")


def test_a_picture_to_pdf_is_a_file_to_convert():
    """「把 照片.jpg 轉成 PDF」 wrote the request's own words into a PDF."""
    from app.agent import document_output as d

    assert d._names_a_source_file(r"幫我把 C:\Users\me\Documents\照片.jpg 轉成 PDF")
    assert not d._names_a_source_file("把剛剛的內容存成 PDF")


def test_a_shared_path_is_not_the_same_request():
    from app.agent import repetition as r

    d = r"C:\Users\me\Documents\測試資料"
    asks = [f"幫我摘要 {d}\租賃契約.docx 的重點", f"幫我算 {d}\報價單.xlsx 的總金額",
            f"{d} 這個資料夾裡有哪些檔案超過 1MB", f"幫我找 {d} 裡面提到付款的文件"]
    assert not r.find_habit([{"role": "user", "content": a} for a in asks])["found"]


def test_a_question_about_a_trip_does_not_open_the_browser():
    from app.tools import registry

    registry.ensure_loaded()
    assert "不要替他打開瀏覽器" in registry.get("browser_open_prefilled").description
    assert registry.get("make_chart") is not None


def test_the_map_opens_only_when_asked(monkeypatch):
    from app.agent import turn_context
    from app.tools import prefill

    opened = []
    monkeypatch.setattr(prefill, "dispatch", lambda name, args: opened.append(args) or type(
        "R", (), {"success": False, "summary": "", "executed": False, "error_type": "x", "data": {}})())
    turn_context.set_owner_text("台北到高雄開車大概多遠多久")
    r = prefill._open({"kind": "maps_directions", "fields": {"destination": "高雄", "origin": "台北"}})
    assert r.error_type == "not_asked_to_open" and opened == []
    turn_context.set_owner_text("幫我導航到高雄")
    prefill._open({"kind": "maps_directions", "fields": {"destination": "高雄"}})
    assert opened
    turn_context.set_owner_text("")


def test_a_path_or_a_disk_picks_its_tools_without_a_round():
    from app.agent import tool_selection as t

    assert "files" in t.select_families(r"幫我找 C:\Users\me\Documents\資料 裡面提到「付款」的文件")
    assert "system" in t.select_families("我電腦的C槽還剩多少空間")
    assert not t.select_families("我想要多一點生活空間")


def test_saving_is_not_a_mortgage():
    from app.agent.skills import loan_calc

    assert not loan_calc._eligible("每個月存 5000 元，年利率 2%，10 年後有多少")
    assert loan_calc._eligible("1250萬的房子，貸八成、利率2.1%、30年，月付多少？")


def test_the_official_calendar_is_read_and_runs_are_found(monkeypatch):
    import datetime as dt

    from app.agent import tw_calendar as c

    lines = ["西元日期,星期,是否放假,備註"]
    day0 = dt.date(2026, 1, 1)
    for i in range(365):
        d = day0 + dt.timedelta(days=i)
        off = d.weekday() >= 5 or d in (dt.date(2026, 10, 26), dt.date(2026, 12, 25))
        note = {dt.date(2026, 10, 26): "補假", dt.date(2026, 12, 25): "行憲紀念日"}.get(d, "")
        lines.append(f"{d:%Y%m%d},一,{2 if off else 0},{note}")
    days = c.parse_csv(("\n".join(lines)).encode("utf-8-sig"))
    monkeypatch.setattr(c, "year_days", lambda year, **k: days if year == 2026 else None)
    runs = c.long_weekends(dt.date(2026, 10, 25), count=2)
    assert runs[0]["first"] == "2026-10-24" and runs[0]["days"] == 3
    assert runs[1]["first"] == "2026-12-25" and runs[1]["holidays"] == ["行憲紀念日"]


def test_a_working_day_question_picks_the_holiday_tool():
    from app.agent import tool_selection as t

    for said in ("12月25號要上班嗎", "下一個連假是什麼時候", "這週六要補班嗎"):
        assert "lookups" in t.select_families(said), said


def test_pump_prices_are_parsed_and_their_questions_pick_the_tool():
    from app.agent import tool_selection as t
    from app.tools import fuel_price

    rows = "".join(f"<tbTable><產品名稱>{n}</產品名稱><參考牌價>{p}</參考牌價><計價單位>元/ 公升</計價單位>"
                   f"<牌價生效時間>2026-10-26T00:00:00+08:00</牌價生效時間></tbTable>"
                   for n, p in (("92無鉛汽油", "31.2000"), ("95無鉛汽油", "32.7000"),
                                ("98無鉛汽油", "34.7000"), ("超級柴油", "29.9000")))
    xml = f'<?xml version="1.0" encoding="utf-8"?><DataSet xmlns="http://tmtd.cpc.com.tw/">{rows}</DataSet>'
    prices = fuel_price.parse(xml.encode("utf-8"))
    assert prices["95無鉛汽油"] == {"price": 32.7, "unit": "元/公升", "since": "2026-10-26"}
    for said in ("95 現在一公升多少", "加滿 40 公升的 92 要多少錢", "這週油價會漲還是跌"):
        assert "lookups" in t.select_families(said), said
    assert not t.select_families("我 1995 年出生")


def test_content_farms_and_spam_are_not_cited():
    from app.agent import response_formatter as rf
    from app.research import source_quality, web_search

    assert source_quality.low_quality("https://kknews.cc/zh-hk/food/kpgl4b.html")
    assert source_quality.low_quality("https://x.example/a", "每日大賽 - 實時吃瓜爆料平臺 | 黑料每日更新")
    assert not source_quality.low_quality("https://www.cna.com.tw/news/afe/202610250123.aspx", "中油：下週不調整")
    rows = [{"title": "牛肉燉多久", "href": "https://kknews.cc/food/a1.html", "body": ""},
            {"title": "燉牛肉時間", "href": "https://icook.tw/recipes/123456", "body": ""},
            {"title": "牛腩怎麼燉", "href": "https://www.ettoday.net/news/20261001/123456.htm", "body": ""}]
    out = web_search.search("牛肉燉多久", backend=lambda *a: rows)
    assert [r["url"] for r in out["results"]] == [rows[1]["href"], rows[2]["href"]]
    cited = rf._normalize_sources([{"title": "吃瓜", "url": "https://gossip.example/1", "kind": "read"},
                                   {"title": "中油", "url": "https://www.cna.com.tw/news/1.aspx", "kind": "read"}])
    assert [c["label"] for c in cited] == ["中油"]


def test_a_video_shape_and_length_are_not_a_reminder():
    """「幫我做一支大約 2 分鐘的橫式影片（16:9）…」 was booked as a 6 pm reminder:
    16:9 read as a clock and 「大約 2 分鐘的」 as 「in two minutes」 (2026-10-26)."""
    from app.agent import routine_intent as r

    for said in ("幫我做一支大約 2 分鐘的橫式影片（16:9），主題是買房", "幫我做一支16:9的影片",
                 "剪成 9:16 直式"):
        assert r.classify(said).get("kind") is None, said
    for said in ("明天16:30提醒我開會", "下午3:30提醒我", "大約 3 分鐘提醒我關火", "五分鐘後叫我"):
        assert r.classify(said).get("kind") == "create_once", said


def test_a_chinese_film_is_set_in_taiwan_unless_a_place_is_named():
    from types import SimpleNamespace as N

    from app.tools import video_produce as v

    zh = [N(picture="a young couple signing papers", narration="第一次買房最容易踩的三個坑，我們一起來看看")]
    assert "Taiwan" in v._with_place("photorealistic photograph", zh)
    tokyo = [N(picture="Tokyo street at night", narration="東京的夜晚很漂亮喔，大家一起來看看吧")]
    assert "Taiwan" not in v._with_place("photorealistic photograph", tokyo)
    assert v._with_place("", [N(picture="a cafe", narration="Welcome to our cafe")]) == ""


def _today_is(monkeypatch, y, m, d):
    import datetime as _dt

    class _Day(_dt.date):
        @classmethod
        def today(cls):
            return cls(y, m, d)

    monkeypatch.setattr(_dt, "date", _Day)


@pytest.mark.parametrize("today,period,says", [
    ((2027, 1, 10), "11-12月", "還沒開獎，1/25"),              # this year's January draw, not next year's
    ((2027, 1, 30), "11-12月", "不在最近兩期"),                 # drawn already
    ((2027, 1, 10), "9-10月", "不在最近兩期"),                  # last year's, long drawn
    ((2026, 11, 20), "9-10月", "還沒開獎，11/25"),
])
def test_the_period_meant_is_the_latest_that_has_begun(monkeypatch, today, period, says):
    from app.agent import invoice_lottery
    from app.tools import money_tw

    monkeypatch.setattr(invoice_lottery, "fetch", lambda *a, **k: [
        {"period": "115年07-08月", "special": "1", "grand": "2", "first": ["3"], "claim": ""}])
    _today_is(monkeypatch, *today)
    assert says in money_tw._invoice({"period": period}).summary
