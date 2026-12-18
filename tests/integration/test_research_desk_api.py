"""Phase 3, M1-M2 through the real server: a source is added, its reading is asked first
naming the address, a collection is asked first naming every site, the collected items
keep their evidence, topics come back with reasons, a rediscovery needs no network, and
a draft is planned from a ready topic. The 「websites」 are local fixtures (fetch.TRANSPORT);
nothing is read from the internet, no AI is called, nothing is published for real."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from app.assignments import engine, store
from app.research.desk import fetch

GOV = "https://www.demo-city.gov.tw/rss.xml"
FEED = ("<?xml version='1.0' encoding='utf-8'?><rss version='2.0'><channel><title>示範市政府</title>"
        "<item><title>節能家電補助延長到年底</title><link>https://www.demo-city.gov.tw/news/1</link>"
        "<pubDate>{d}</pubDate><description>節能家電補助延長到年底，每台最高補助 2000 元。</description></item>"
        "</channel></rss>")


def test_research_desk_through_the_page_api():
    from email.utils import format_datetime

    from app.main import create_app

    asked: list[str] = []

    def transport(url, headers, timeout):
        asked.append(url)
        if url.endswith("/robots.txt"):
            return {"status": 200, "final_url": url, "headers": {}, "body": b"User-agent: *\nAllow: /\n"}
        if url == GOV:
            body = FEED.format(d=format_datetime(engine.now_local() - timedelta(days=1)))
            return {"status": 200, "final_url": url, "headers": {"content-type": "text/xml"}, "body": body.encode("utf-8")}
        return {"status": 404, "final_url": url, "headers": {}, "body": b""}

    fetch.TRANSPORT = transport
    with TestClient(create_app()) as client:
        r = client.post("/api/assignments/say", json={"text": "幫我經營 FB 粉專「省電日常」，每天早上九點發居家節能，給小家庭看"}).json()
        aid = r["assignment"]["id"]
        page = client.get("/assignments").text
        assert "研究台" in page and "規則比對" in page
        # Approving a source is asked first and names the address
        r = client.post(f"/api/assignments/{aid}/research/sources",
                        json={"kind": "feed", "target": GOV, "pillar": "居家節能", "approve": True}).json()
        assert r["needs_confirmation"] and GOV in r["message"] and asked == []
        r = client.post(f"/api/assignments/{aid}/research/sources",
                        json={"kind": "feed", "target": GOV, "pillar": "居家節能", "approve": True, "confirm": True}).json()
        assert r["source"]["approved"]
        # The news must be rechecked within this many hours of going out (freshness); the
        # test collects once and plans days ahead, so the window is wide here.
        client.post(f"/api/assignments/{aid}/research/settings", json={"enabled": True, "recheck_hours": 24 * 10})
        # Collecting is asked first and names every site
        r = client.post(f"/api/assignments/{aid}/research/collect", json={}).json()
        assert r["needs_confirmation"] and "demo-city.gov.tw" in r["message"] and asked == []
        r = client.post(f"/api/assignments/{aid}/research/collect", json={"confirm": True}).json()
        assert r["result"]["run"]["new_items"] == 1 and asked[0].endswith("/robots.txt")
        research = next(a for a in r["overview"]["assignments"] if a["id"] == aid)["research"]
        item = research["items"][0]
        assert item["url"] and item["published_at"] and item["retrieved_at"] and item["excerpt"]
        assert item["reliability_zh"] == "官方來源"
        topic = research["topics"][0]
        assert topic["status"] == "ready" and topic["method"] == "rule" and topic["explain"]["evidence"]
        assert research["runs"][0]["requests"]                   # the exact requests are listed
        # Rediscovery reads nothing
        before = len(asked)
        client.post(f"/api/assignments/{aid}/research/rediscover")
        assert len(asked) == before
        # The calendar is planned without the network; news in a pillar starts as a proposal
        before = len(asked)
        r = client.post(f"/api/assignments/{aid}/calendar/plan", json={}).json()
        research = next(a for a in r["overview"]["assignments"] if a["id"] == aid)["research"]
        assert len(asked) == before and research["calendar"] and research["calendar"][0]["kind"] == "evergreen"
        offered = research["proposals"][0]
        assert offered["kind"] == "news" and offered["score"] > 0
        r = client.post(f"/api/assignments/{aid}/calendar/approve-category", json={"category": offered["category"]}).json()
        research = next(a for a in r["overview"]["assignments"] if a["id"] == aid)["research"]
        assert any(e["kind"] == "news" for e in research["calendar"]) and not research["proposals"]
        # The owner chooses a slot; planning again keeps it
        slot = research["calendar"][-1]["slot"]
        client.post(f"/api/assignments/{aid}/calendar/owner", json={"slot": slot, "text": "社區活動預告"})
        r = client.post(f"/api/assignments/{aid}/calendar/plan", json={}).json()
        cal = next(a for a in r["overview"]["assignments"] if a["id"] == aid)["research"]["calendar"]
        assert next(e for e in cal if e["slot"] == slot)["title"] == "社區活動預告"
        # The day the calendar gave the news: its plan uses the topic and its evidence
        store.update(aid, spec={"writer": "simulated_ai"})
        from datetime import datetime

        news_slot = datetime.fromisoformat(next(e for e in cal if e["kind"] == "news")["slot"])
        at = news_slot - timedelta(minutes=50)
        client.post("/api/assignments/tick", json={"at": at.replace(tzinfo=None).isoformat(timespec="minutes")})
        draft = store.draft_for(aid, news_slot.isoformat())
        assert draft["plan"].get("research") and draft["sources"][0]["url"].startswith("https://www.demo-city.gov.tw/")
        from app.runtime import ai_budget

        assert ai_budget.spent() == {"today": 0.0, "month": 0.0}
