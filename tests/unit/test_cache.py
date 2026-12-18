"""Safe cache (§18) unit tests."""

from app.agent import cache
from app.agent.cache import TTLCache


def test_hit_miss_and_value():
    c = TTLCache(ttl_seconds=100, name="t")
    hit, _ = c.get("k")
    assert hit is False
    c.set("k", "v")
    hit, val = c.get("k")
    assert hit and val == "v"
    assert c.hits == 1 and c.misses == 1


def test_expiry_via_now_override():
    c = TTLCache(ttl_seconds=10, name="t")
    c.set("k", "v", now=0)
    hit, _ = c.get("k", now=5)
    assert hit is True
    hit, _ = c.get("k", now=20)  # past ttl
    assert hit is False


def test_max_entries_eviction():
    c = TTLCache(ttl_seconds=100, max_entries=2, name="t")
    c.set("a", 1, now=0)
    c.set("b", 2, now=0)
    c.set("c", 3, now=0)  # evicts soonest-to-expire
    assert len(c._store) == 2


def test_clear_all_and_stats():
    cache.RESULTS.set("q", [1, 2, 3])
    cleared = cache.clear_all()
    assert "short_term_results" in cleared
    stats = {s["name"] for s in cache.all_stats()}
    assert "tools_schema" in stats and "short_term_results" in stats
