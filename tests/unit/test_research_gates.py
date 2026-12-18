"""最新新聞查證 + 政策聲明 (任務-FB §七, §八, §十五 D)."""

from datetime import date

from app.research import (freshness_gate as fg, policy_claim_verifier as pv,
                          source_citation as sc)

_TODAY = date(2026, 6, 17)


def _cite(pub, url, when, official=False, title="新聞"):
    return sc.Citation(title=title, publisher=pub, published_at=when, url=url,
                       is_official=official)


# --- freshness gate (§七) ---
def test_latest_request_detection():
    assert fg.is_latest_request("幫我查房地產最新新聞")
    assert fg.is_latest_request("現在的房市狀況")
    assert not fg.is_latest_request("幫我寫一首詩")


def test_latest_needs_live_source():
    # No usable source for a latest-news claim → must look it up, not recall it.
    r = fg.assess([], is_latest=True, today=_TODAY)
    assert r["fresh"] is False and r["needs_live_lookup"] is True
    assert "no_live_source_for_latest_claim" in r["reasons"]


def test_fresh_with_two_recent_sources():
    cites = [_cite("中央社", "https://cna.com.tw/a", "2026-06-10"),
             _cite("財政部", "https://mof.gov.tw/b", "2026-06-15", official=True)]
    r = fg.assess(cites, is_latest=True, today=_TODAY)
    assert r["fresh"] is True and r["needs_live_lookup"] is False
    assert r["official_count"] == 1


def test_stale_sources_flagged():
    cites = [_cite("舊報", "https://old.com/x", "2026-01-01"),
             _cite("舊報2", "https://old.com/y", "2025-12-01")]
    r = fg.assess(cites, is_latest=True, today=_TODAY)
    assert r["stale"] and "some_sources_older_than_window" in r["reasons"]
    assert r["fresh"] is False


def test_missing_date_cannot_confirm_freshness():
    cites = [_cite("A", "https://a.com/1", ""), _cite("B", "https://b.com/2", "")]
    r = fg.assess(cites, is_latest=True, today=_TODAY)
    assert "no_published_date_to_confirm_freshness" in r["reasons"]
    assert r["fresh"] is False


# --- source citation (§七.4-5) ---
def test_citation_completeness_and_block():
    good = _cite("中央社", "https://cna.com.tw/a", "2026-06-10")
    bad = sc.Citation(title="", publisher="", url="")  # no url/source → unusable
    assert good.is_complete() and not bad.is_complete()
    block = sc.format_citation_block([good, bad])
    assert "https://cna.com.tw/a" in block and "中央社" in block
    assert sc.format_citation_block([]) == ""  # never a fake source list


# --- policy claim verifier (§八, §十五 D) ---
def test_proposed_policy_not_safe_as_fact():
    r = pv.classify_claim("新青安2.0 將提高貸款額度",
                          source_text="財政部表示新青安2.0仍在研擬中，尚未定案",
                          is_official_source=True)
    assert r["status"] == pv.PROPOSED
    assert r["safe_to_publish_as_fact"] is False
    assert "規劃" in r["suggested_phrasing"] or "研擬" in r["suggested_phrasing"]


def test_confirmed_official_policy_is_safe():
    r = pv.classify_claim("新青安已開辦",
                          source_text="財政部公布新青安正式上路，已開放申請",
                          is_official_source=True)
    assert r["status"] == pv.CONFIRMED and r["safe_to_publish_as_fact"] is True


def test_confirmed_wording_without_official_source_not_safe():
    r = pv.classify_claim("新青安2.0 正式推出", source_text="", is_official_source=False)
    assert r["safe_to_publish_as_fact"] is False


def test_reported_and_denied():
    rep = pv.classify_claim("利率將調降", source_text="市場傳出央行可能調降", is_official_source=False)
    assert rep["status"] == pv.REPORTED
    den = pv.classify_claim("新青安取消", source_text="財政部澄清並無此事，為不實訊息")
    assert den["status"] == pv.DENIED
